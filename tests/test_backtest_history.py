"""只读接缝测试。旧快照不能推断交收，补齐字段的合成副本可直接回放。"""

from copy import deepcopy
from datetime import date

import pytest

from alphamind.domain.backtest import from_history, run
from alphamind.domain.backtest.history import fee_v1
from alphamind.domain.backtest.tape import Tape
from alphamind.domain.history import demo, query


def fee(side):
    return {
        "market": "US",
        "currency": "USD",
        "schema_version": "fee-v1",
        "side": side,
        "effective_date": "2024-01-01",
        "valid_until": None,
        "commission_rate": "0.0002",
        "commission_per_share": "0",
        "min_commission": "2",
        "fixed_fee": "0",
        "stamp_duty_rate": "0",
        "exchange_regulatory_rate": "0",
        "slippage_bps": "5",
        "settlement_days": 2,
        "sellable_after_days": 0,
        "evidence_id": "test",
        "source_version": "test-v1",
        "published_at": "2023-01-01T00:00:00Z",
        "available_at": "2023-01-02T00:00:00Z",
    }


@pytest.fixture
def views(db):
    demo.seed_history(db)
    ids = [
        query.freeze(
            db, "synthetic", "US", date.fromisoformat(day), query.parse_cutoff("US", day + "T18:00")
        )
        for day in demo.DAYS
    ]
    return [{"id": i, **query.read_snapshot(db, i)} for i in ids]


def test_snapshot_reads(db, views):
    fees = [fee("buy"), fee("sell")]
    raw = from_history(views, fees)
    assert len(raw.snapshots) == 4 and len(raw.batches) == 6 and len(raw.actions) == 2
    assert all(row.open_tradable is None for row in raw.bars)
    with pytest.raises(ValueError, match="missing_settlement"):
        run(raw)
    demo.seed_history(db, "later")
    assert (
        from_history(({"id": v["id"], **query.read_snapshot(db, v["id"])} for v in views), fees)
        == raw
    )
    expanded = deepcopy(views)
    for view in expanded:
        for r in view["sessions"]:
            r["settlement_days"] = 2
        for r in view["delisted"]:
            r.update(settlement_amount="0", settlement_currency="USD", settlement_date="2024-03-18")
        for item in view["items"]:
            for listing in item["listing_history"]:
                listing.update(
                    security_type="common_stock", listing_date="2024-03-13", is_primary_listing=True
                )
            for fact in item["facts"]:
                fact.update(fiscal_period="FY", consolidation_scope="consolidated")
            for bar in item["bars"]:
                bar["open_tradable"] = True
            if item["industry"]:
                item["industry"].update(industry_code="2010")
    saved = deepcopy(expanded)
    data = from_history(expanded, fees)
    assert expanded == saved
    tape = Tape(data)
    assert tape.frame(2).sectors["SYN-LISTING-US"] == "20"
    assert tape.frame(3).listings["SYN-OLD-US"].settled_terms
    assert data.bars and all(b.open_tradable for b in data.bars)
    report = run(data)
    assert len(report["runs"]) == 8 and not report["verdict"]["valid"]
    assert all(r["unfilled_rate"] is None and not r["orders"] for r in report["runs"])


def test_reject_mixed_and_non_visible(views):
    with pytest.raises(ValueError, match="snapshot_mismatch"):
        from_history([views[0], dict(views[1], data_class="verified_real")], [])
    with pytest.raises(ValueError, match="real_experiment_blocked"):
        from_history(
            [dict(v, data_class="verified_real") for v in views],
            [],
            audit={"eligible_for_real_experiment": False, "blocking_reasons": ["no_permissions"]},
        )
    with pytest.raises(ValueError, match="unordered_snapshot"):
        from_history(reversed(views), [])
    views[0]["sessions"][0]["published_at"] = "2024-06-01T00:00:00Z"
    with pytest.raises(ValueError, match="lookahead"):
        from_history(views, [])


def test_fee_contract_and_revision(views):
    f = fee("buy")
    assert fee_v1(f).slippage_bps == 5
    with pytest.raises(ValueError, match="invalid_fee"):
        fee_v1(dict(f, fixed_fee=1.0))
    with pytest.raises(ValueError, match="missing_settlement"):
        fee_v1(dict(f, settlement_days=None))
    for view in views:
        for r in view["sessions"]:
            r["settlement_days"] = 2
    correction = dict(f, revision_no=2, fixed_fee="2", available_at="2024-03-14T20:00:00Z")
    tape = Tape(from_history(views, [f, correction, fee("sell")]))
    assert tape.frame(1).fees["buy"].fixed_fee == 0
    assert tape.frame(2).fees["buy"].fixed_fee == 2


@pytest.mark.parametrize("side", ["buy", "sell"])
def test_frozen_fee_day_strings(side):
    wire = dict(fee(side), settlement_days="2", sellable_after_days="0")
    assert fee_v1(wire) == fee_v1(fee(side))
    for field in ("settlement_days", "sellable_after_days"):
        for invalid in (None, "", " 2", "2.0", "-1", "+1", "２", "100000", True, 2.5, -1, 100000):
            with pytest.raises(ValueError, match="missing_settlement"):
                fee_v1({**wire, field: invalid})


def test_reject_wrong_cutoff_even_when_next_view_has_the_bar(db, views):
    day = demo.DAYS[0]
    for hour in ["17:00", "18:01"]:
        key = query.freeze(
            db,
            "synthetic",
            "US",
            date.fromisoformat(day),
            query.parse_cutoff("US", day + "T" + hour),
        )
        with pytest.raises(ValueError, match="snapshot_cutoff_mismatch"):
            from_history([query.read_snapshot(db, key), views[1]], [])


def test_explicit_industry_gap_blocks_old_row_at_cutoff(views):
    sid = "SYN-LISTING-US"
    for view in views:
        for session in view["sessions"]:
            session["settlement_days"] = 2
        item = next(i for i in view["items"] if i["security_id"] == sid)
        if view == views[1]:
            item["industry"] = None
            item["gaps"].append("missing_industry")
        else:
            item["industry"]["sector_code"] = "20" if view == views[0] else "30"
    tape = Tape(from_history(views, [fee("buy"), fee("sell")]))
    assert tape.frame(0).sectors[sid] == "20"
    assert sid not in tape.frame(1).sectors
    assert tape.frame(2).sectors[sid] == "30"
