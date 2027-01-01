"""只读接缝测试。旧快照不能推断交收，补齐字段的合成副本可直接回放。"""

from copy import deepcopy
from datetime import date

import pytest

from alphamind.domain.backtest import from_history, run
from alphamind.domain.backtest.history import fee_v1
from alphamind.domain.backtest.tape import Tape
from alphamind.domain.history import demo, query, store
from alphamind.domain.history.contracts import Calendar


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


def freeze_day(db, day):
    key = query.freeze(
        db, "synthetic", "US", date.fromisoformat(day), query.parse_cutoff("US", day + "T18:00")
    )
    return {"id": key, **query.read_snapshot(db, key)}


@pytest.fixture
def views(db):
    demo.seed_history(db)
    return [freeze_day(db, day) for day in demo.DAYS]


def replay(views):
    for view in views:
        for session in view["sessions"]:
            session["settlement_days"] = 2
    return Tape(from_history(views, [fee("buy"), fee("sell")]))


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
        item = next(i for i in view["items"] if i["security_id"] == sid)
        if view == views[1]:
            item["industry"] = None
            item["gaps"].append("missing_industry")
        else:
            item["industry"]["sector_code"] = "20" if view == views[0] else "30"
    tape = replay(views)
    assert tape.frame(0).sectors[sid] == "20"
    assert sid not in tape.frame(1).sectors
    assert tape.frame(2).sectors[sid] == "30"


def test_backfilled_early_close_keeps_friday_frame_and_decision(db, views):
    friday, monday = demo.DAYS[2:]
    original = replay(views[:3])
    decision = run(original.data)["decisions"][0]
    assert decision["cutoff"] == "2024-03-15T22:00:00+00:00"
    assert len(original.frame(2).bars) == 2
    correction = Calendar.model_validate(
        dict(
            demo.references("US")["calendar"][2],
            kind="calendar",
            source_key="synthetic",
            market="US",
            session="half",
            revision_no=2,
            source_version="v2",
            supersedes="v1",
            published_at="2024-03-12T12:00:00Z",
            available_at="2024-03-12T13:00:00Z",
            collected_at=monday + "T12:00:00Z",
        )
    )
    store.append_batch(db, demo._access("US", "calendar"), "synthetic", "standard", [correction])
    store.validate_market(db, "synthetic", "US")
    later = freeze_day(db, monday)
    amended = next(s for s in later["sessions"] if s["effective_date"] == friday)
    assert amended["session"] == "half"
    extended = replay([*views[:3], later])
    assert extended.frame(2) == original.frame(2)
    assert run(extended.data)["decisions"][0] == decision


def test_reject_calendar_conflicting_with_frozen_cutoff(views):
    friday = views[2]
    friday["sessions"] = [
        dict(s, session="half") if s["effective_date"] == friday["trade_date"] else s
        for s in friday["sessions"]
    ]
    with pytest.raises(ValueError, match="snapshot_cutoff_mismatch"):
        replay(views)


@pytest.mark.parametrize("backfill", [False, True])
def test_missing_friday_plan_cannot_create_a_thursday_decision(views, backfill):
    # 周四没有周五计划。周一仅补齐休市记录或仍缺日历，都不能倒推周四调仓。
    monday = views[-1]
    friday = next(s for s in monday["sessions"] if s["effective_date"] == demo.DAYS[2])
    if backfill:
        friday["session"] = "closed"
    else:
        monday["sessions"].remove(friday)
    assert replay(views[:2]).weeks == replay([*views[:2], monday]).weeks == []


@pytest.mark.parametrize("available", [None, "13:30", "13:31"])
def test_industry_gap_persists_until_same_code_is_confirmed(views, available):
    sid = "SYN-PEER-US"
    for i, view in enumerate(views):
        item = next(x for x in view["items"] if x["security_id"] == sid)
        if i == 0:
            item["industry"]["sector_code"] = "20"
        elif i == 1 or available is None:
            item["industry"] = None
            item["gaps"].append("missing_industry")
        else:
            item["industry"].update(
                effective_date=demo.DAYS[2],
                record_hash="new-industry",
                sector_code="20",
                published_at="2024-03-15T12:00:00Z",
                available_at=f"2024-03-15T{available}:00Z",
            )
    tape = replay(views)
    assert tape.frame(1).open_sectors[sid] == "20"
    assert sid not in tape.frame(1).sectors
    assert tape.frame(2).open_sectors.get(sid) == ("20" if available == "13:30" else None)
    expected = "20" if available else None
    assert tape.frame(2).sectors.get(sid) == expected
    assert tape.frame(3).open_sectors.get(sid) == expected
    assert tape.frame(3).sectors.get(sid) == expected
