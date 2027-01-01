"""只在临时目录和隔离事务中模拟已核准的权限与输入，不接触供应商。"""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from alphamind.db.models import HistoryRecord
from alphamind.domain.history.demo import MARKETS, seed_history
from alphamind.domain.history.ingest import Ledger, import_local, read_source
from alphamind.domain.history.query import freeze, read_snapshot
from alphamind.domain.history.store import append_batch
from alphamind.domain.synthetic import digest
from alphamind.sources.__main__ import main
from alphamind.sources.audit import audit
from alphamind.sources.common import SourceError
from alphamind.sources.contracts import Daily, Grant
from alphamind.sources.examples import example
from alphamind.sources.fees import Fee, freeze_fees
from alphamind.sources.files import read_for_storage, synthetic_batch

DAY = date(2024, 3, 18)
ORIGINAL = "0000000000-24-000001"
AMENDMENT = "0000000000-24-000002"


def write(path, obj):
    path.write_text(json.dumps(obj), encoding="utf-8")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def grant(kind):
    return {
        "source_key": "local-fixture",
        "market": "US",
        "kind": kind,
        "data_class": "verified_real",
        "evidence_id": "test-rights-" + kind,
        "can_validate": True,
        "can_retain": True,
        "can_derive": True,
        "can_display": True,
    }


def evidence(day, version=1):
    return {
        "published_at": day + "T21:00:00Z",
        "available_at": day + "T21:30:00Z",
        "collected_at": day + "T22:00:00Z",
        "revision_no": version,
        "supersedes": None if version == 1 else "v1",
        "source_version": f"v{version}",
        "evidence_id": "test-only",
    }


def filing(year=2023, amended=False):
    day = f"{year + 1}-03-0{8 if amended else 1}"
    row = evidence(day, 2 if amended else 1)
    row.pop("source_version")
    return row | {
        "issuer_id": "SYN-ISSUER",
        "adsh": AMENDMENT if amended else f"0000000000-{(year + 1) % 100:02d}-000001",
        "supersedes": ORIGINAL if amended else None,
        "cik": "123",
        "sic": "1234" if amended else "123",
        "fp": "FY",
        "fy": year,
        "form": "10-K/A" if amended else "10-K",
        "period": f"{year}1231",
        "period_start": f"{year}-01-01",
        "period_end": f"{year}-12-31",
        "filed": day.replace("-", ""),
        "accepted": day + "T20:00:00Z",
    }


def numbers(sub):
    return [
        {
            "adsh": sub["adsh"],
            "ddate": sub["period"],
            "version": "us-gaap/2023",
            "tag": tag,
            "coreg": "",
            "segments": "",
            "qtrs": qtrs,
            "value": value,
            "uom": "USD",
        }
        for tag, qtrs, value in [
            ("NetIncomeLoss", 4, "-1.25" if sub["revision_no"] == 2 else "2"),
            ("Assets", 0, "40.10"),
            ("Revenues", 4, "100"),
            ("NetCashProvidedByUsedInOperatingActivities", 4, "12"),
            ("Liabilities", 0, "10"),
        ]
    ]


def envelope(kind, records, layout="standard"):
    return {
        "schema_version": "v1",
        "source_key": "local-fixture",
        "market": "US",
        "kind": kind,
        "timezone": "America/New_York",
        "layout": layout,
        "row_count": len(records),
        "records": records,
    }


def fsds(subs):
    num = [n for sub in subs for n in numbers(sub)]
    return envelope("fact", subs, "sec_fsds") | {"num": num[::-1], "num_count": len(num)}


def fee(side="buy"):
    return {
        "schema_version": "fee-v1",
        "market": "US",
        "currency": "USD",
        "side": side,
        "effective_date": "2019-01-01",
        "valid_until": "2024-05-28",
        "commission_rate": "0.0000000001",
        "commission_per_share": "0",
        "min_commission": "0",
        "fixed_fee": "1.00",
        "stamp_duty_rate": "0",
        "exchange_regulatory_rate": "0",
        "slippage_bps": "5",
        "settlement_days": "2",
        "sellable_after_days": "0",
        "source_version": "test-fee",
        "evidence_id": "test-fee-proof",
        "published_at": "2018-11-01T00:00:00Z",
        "available_at": "2018-11-01T00:30:00Z",
    }


def fixture(root, full=False):
    start, end = (date(2019, 1, 1), date(2025, 3, 5)) if full else (date(2024, 3, 13), DAY)
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    common = evidence("2018-11-01")
    calendars = [
        common
        | {
            "effective_date": str(d),
            "session": "regular" if d.weekday() < 5 else "closed",
            "settlement_days": 2 if str(d) < "2024-05-28" else 1,
        }
        for d in days
    ]
    listing, daily, industry = [], [], []
    original, amended = filing(), filing(amended=True)
    filings = [amended, original]
    if full:
        filings.extend(filing(y) for y in [2018, 2019, 2020, 2021, 2022, 2024])
    for security in ("SYN-A", "SYN-B"):
        listed = common | {
            "issuer_id": "SYN-ISSUER",
            "security_id": security,
            "ticker": security,
            "lot_size": 1,
            "exchange": "TEST",
            "currency": "USD",
            "state": "active",
            "security_type": "common_stock",
            "is_primary_listing": True,
            "listing_date": str(start),
            "effective_date": str(start),
        }
        listing.append(listed)
        if security == "SYN-B":
            listing.append(listed | {"effective_date": "2024-03-15", "state": "suspended"})
            listing.append(
                listed
                | {
                    "effective_date": "2024-03-18",
                    "state": "delisted",
                    "last_trade_date": "2024-03-14",
                    "settlement_amount": "0",
                    "settlement_date": "2024-03-20",
                    "settlement_currency": "USD",
                    "delisting_reason": "closure",
                }
            )
        for d in days:
            if d.weekday() >= 5 or (security == "SYN-B" and str(d) >= "2024-03-15"):
                continue
            daily.append(
                example("US", "daily")["records"][0]
                | evidence(str(d))
                | {
                    "security_id": security,
                    "source_symbol": security,
                    "trade_date": str(d),
                    "open_tradable": True,
                    "halted_at_open": False,
                    "limit_up_open": False,
                    "limit_down_open": False,
                }
            )
        industry.extend(
            sub | {"security_id": security, "effective_date": "2024-03-08"}
            for sub in [amended, original]
        )
        if full:
            earlier = filing(2017)
            industry.append(earlier | {"security_id": security, "effective_date": str(start)})
    action = common | {
        "issuer_id": "SYN-ISSUER",
        "security_id": "SYN-A",
        "effective_date": "2024-03-14",
        "ex_date": "2024-03-14",
        "record_date": "2024-03-15",
        "payment_date": "2024-03-18",
    }
    dividend = action | {
        "action_type": "dividend",
        "amount": "0.1",
        "currency": "USD",
        "action_id": "dist",
    }
    split = action | {"action_type": "split", "ratio": "2", "action_id": "split"}
    events = [
        dividend,
        split,
        dividend | evidence("2024-03-12", 2) | {"amount": "0.25"},
        split | evidence("2024-03-12", 2) | {"ratio": "3"},
    ]
    files = []
    for payload in (
        envelope("daily", daily),
        envelope("listing", listing),
        fsds(filings),
        envelope("calendar", calendars),
        envelope("industry", industry, "sec_sic"),
        envelope("action", events),
    ):
        kind = payload["kind"]
        write(root / kind, payload)
        files.append({"file": kind, "grant": grant(kind)})
    write(root / "ledger.json", {"files": files})
    fees = [fee(side) for side in ("buy", "sell")]
    if full:
        fees.extend(
            fee(side)
            | {"effective_date": "2024-05-28", "valid_until": None, "settlement_days": "1"}
            for side in ("buy", "sell")
        )
    write(root / "costs", {"source_key": "local-fixture", "row_count": len(fees), "records": fees})
    write(root / "fee-ledger", {"files": [{"file": "costs", "grant": grant("fee")}]})
    write(
        root / "controls",
        {
            "years": [
                {
                    "market": "US",
                    "year": y,
                    "stratum": s,
                    "evidence_id": "test-index",
                    "actions": 2 if y == 2024 and s == "listed" else 0,
                    "securities": (2 if y < 2024 else 1) if s == "listed" else int(y == 2024),
                }
                for y in range(start.year, end.year + 1)
                for s in ["listed", "delisted"]
            ]
        },
    )
    return {
        "ledger": root / "ledger.json",
        "fees": root / "fee-ledger",
        "controls": root / "controls",
    }


def codes(report):
    assert report["eligible_for_real_experiment"] is False
    return {r["code"] for r in report["blocking_reasons"]}


def count(report, kind, layer="listed", year=2024):
    return next(
        c
        for c in report["coverage"]
        if c["kind"] == kind and c["stratum"] == layer and c["year"] == year
    )


def test_import_replay_revision_and_audit(db, tmp_path, capsys):
    args = fixture(tmp_path)
    ledger = args["ledger"]
    first = import_local(db, ledger)
    assert all(item["inserted"] for item in first)
    assert not any(item["inserted"] for item in import_local(db, ledger))
    early = freeze(db, "verified_real", "US", DAY, datetime(2024, 3, 18, 22, tzinfo=UTC))
    # 原版和修订在同批，提前的可见窗口另测。这里核对冻结时的最高版本。
    view = read_snapshot(db, early)
    assert freeze(db, "verified_real", "US", DAY, datetime(2024, 3, 18, 22, tzinfo=UTC)) == early
    assert view["delisted"][0]["settlement_amount"] == "0"
    (item,) = view["items"]
    assert item["industry"]["sector_code"] == "12"
    assert item["industry"]["industry_code"] == "1234"
    assert item["bar"]["open_tradable"] is True
    assert item["listing"]["security_type"] == "common_stock"
    assert {a["action_id"]: a["revision_no"] for a in item["actions"]} == {"dist": 2, "split": 2}
    facts = {f["metric_code"]: f for f in item["facts"]}
    assert len(facts) == 5 and all(f["supersedes_id"] for f in item["facts"])
    assert facts["net_income"]["value"] == "-1.25"
    assert facts["assets"]["period_start"] is None
    assert facts["assets"]["source_version"] == AMENDMENT
    assert facts["assets"]["form_type"] == "10-K/A"
    report = audit(**args)
    assert codes(report) == {"incomplete_experiment_window"}
    assert report["verified_real_batches"] == 6
    assert len(report["coverage"]) == 14
    assert count(report, "daily", "delisted")["expected"] == 2
    assert count(report, "daily")["expected"] == 4
    assert count(report, "action")["valid"] == 2
    assert count(report, "fee")["valid"] == 8
    assert count(report, "fact", "delisted")["valid"] == 1
    frozen = audit(db=db, snapshot_id=early, fees=args["fees"], controls=args["controls"])
    assert frozen["snapshot_digest"] == view["snapshot_digest"]
    assert frozen["records_digest"] == report["records_digest"]
    assert frozen["fee_digest"] == report["fee_digest"]
    assert frozen["coverage"] == report["coverage"]
    assert read_snapshot(db, early) == view
    assert (
        main(
            [
                "audit",
                "--ledger",
                str(tmp_path),
                "--fees",
                str(args["fees"]),
                "--controls",
                str(args["controls"]),
            ]
        )
        == 1
    )
    assert json.loads(capsys.readouterr().out) == report


def test_full_years_simulated_grants(tmp_path):
    args = fixture(tmp_path, True)
    report = audit(**args)
    assert report["blocking_reasons"] == []
    assert report["eligible_for_real_experiment"]
    assert len(report["coverage"]) == 7 * 14
    assert count(report, "listing", year=2023)["valid"] == 2
    assert count(report, "listing", "delisted")["valid"] == 1
    assert count(report, "fee", year=2025)["actual"] >= 80
    daily = read(tmp_path / "daily")
    daily["records"] = [
        r
        for r in daily["records"]
        if not (r["security_id"] == "SYN-B" and r["trade_date"] == "2024-03-13")
    ]
    daily["row_count"] -= 1
    write(tmp_path / "daily", daily)
    gap = audit(**args)
    assert "coverage_gap" in codes(gap)
    assert count(gap, "daily", year=2023)["missing_rate"] == 0
    partial = count(gap, "daily", "delisted")
    assert partial["actual"] == partial["expected"] - 1
    assert partial["missing_rate"] == 1 / partial["expected"]


def test_fsds_cutoff_and_join(tmp_path):
    batch = fsds([filing(amended=True), filing()])
    write(tmp_path / "facts", batch)
    parsed = read_for_storage(tmp_path / "facts", Grant(**grant("fact")))
    for minute, amount in [(29, "2"), (30, "-1.25")]:
        rows = parsed.as_of(datetime(2024, 3, 8, 21, minute, tzinfo=UTC))
        assert len(rows) == 5
        net = next(r for r in rows if r.metric_code == "net_income")
        assert net.value == Decimal(amount)
        assert net.accepted_at < net.published_at and net.source_symbol == "0000000123"


@pytest.mark.parametrize(
    "part,change,reason",
    [
        ("records", {"form": "10-K/A"}, "invalid_revision"),
        ("records", {"fp": "Q4"}, "invalid_columns"),
        ("records", {"form": "10-Q"}, "invalid_columns"),
        ("records", {"published_at": "2024-03-01T20:00:00Z"}, "invalid_time"),
        ("records", {"available_at": "2024-03-01T20:00:00Z"}, "invalid_time"),
        ("records", {"published_at": "2024-03-01T00:00:00Z"}, "invalid_time"),
        ("records", {"period_end": "2023-12-30"}, "invalid_period"),
        ("records", {"period_start": "2023-12-30"}, "invalid_period"),
        ("records", {"period_start": "2022-12-31"}, "invalid_period"),
        ("num", {"adsh": AMENDMENT}, "invalid_columns"),
        ("num", {"tag": "Assets", "qtrs": 0}, "duplicate_record"),
        ("num", {"qtrs": 1}, "invalid_period"),
        ("num", {"uom": "CNY"}, "currency_mismatch"),
        ("num", {"ddate": "20221231"}, "invalid_period"),
        ("num", {"segments": "division"}, "invalid_columns"),
        ("num", {"coreg": "affiliate"}, "invalid_columns"),
        ("num", {"version": "custom"}, "invalid_columns"),
    ],
)
def test_invalid_projection(tmp_path, part, change, reason):
    batch = fsds([filing()])
    batch[part][-1].update(change)
    write(tmp_path / "facts", batch)
    with pytest.raises(SourceError, match=reason):
        read_for_storage(tmp_path / "facts", Grant(**grant("fact")))


@pytest.mark.parametrize("missing", ["NetIncomeLoss", "Assets", "nonpositive"])
def test_annual_pair_is_required_for_each_version(tmp_path, db, missing):
    args = fixture(tmp_path)
    batch = read(tmp_path / "fact")
    if missing == "nonpositive":
        next(n for n in batch["num"] if n["tag"] == "Assets")["value"] = "0"
    else:
        batch["num"].remove(
            next(n for n in batch["num"] if n["tag"] == missing and n["adsh"] == AMENDMENT)
        )
        batch["num_count"] -= 1
    write(tmp_path / "fact", batch)
    assert "missing_annual_pair" in codes(audit(**args))
    with pytest.raises(SourceError, match="missing_annual_pair"):
        import_local(db, args["ledger"])
    assert not db.scalar(select(HistoryRecord.id))


@pytest.mark.parametrize("right", ["can_validate", "can_retain", "can_derive", "can_display"])
@pytest.mark.parametrize("target", ["ledger", "fees"])
def test_grant_before_open(tmp_path, db, target, right):
    args = fixture(tmp_path)
    ledger = read(args[target])
    ledger["files"][-1]["grant"][right] = False
    ledger["files"][0]["file"] = "not-to-be-read"
    write(args[target], ledger)
    assert "permission_denied" in codes(audit(**args))
    if target == "ledger":
        with pytest.raises(SourceError, match="permission_denied"):
            import_local(db, args["ledger"])


@pytest.mark.parametrize("target", ["fact", "industry", "calendar", "daily", "costs"])
@pytest.mark.parametrize("time_field", ["published_at", "available_at"])
def test_no_implicit_time(tmp_path, target, time_field):
    args = fixture(tmp_path)
    payload = read(tmp_path / target)
    payload["records"][0].pop(time_field)
    write(tmp_path / target, payload)
    assert "invalid_time" in codes(audit(**args))


@pytest.mark.parametrize("key", ["settlement_amount", "settlement_date", "settlement_currency"])
def test_missing_settlement(tmp_path, key):
    args = fixture(tmp_path)
    payload = read(tmp_path / "listing")
    payload["records"][-1].pop(key)
    write(tmp_path / "listing", payload)
    report = audit(**args)
    assert "missing_settlement" in codes(report)
    assert count(report, "listing", "delisted")["valid"] == 0


@pytest.mark.parametrize(
    "kind,index,change,code",
    [
        ("listing", 0, {"settlement_amount": "0"}, "invalid_listing"),
        ("listing", -1, {"settlement_amount": "-1"}, "invalid_delisting"),
        ("daily", 0, {"halted_at_open": True}, "invalid_open"),
        ("daily", 0, {"limit_up_open": True, "limit_down_open": True}, "invalid_open"),
        ("action", -1, {"supersedes": "wrong"}, "invalid_revision"),
        ("action", -2, {"currency": "HKD"}, "invalid_revision"),
        ("industry", -1, {"effective_date": "2000-01-01"}, "invalid_industry"),
        ("industry", -1, {"sic": None}, "invalid_industry"),
    ],
)
def test_invalid_history_fields(tmp_path, kind, index, change, code):
    args = fixture(tmp_path)
    payload = read(tmp_path / kind)
    payload["records"][index].update(change)
    write(tmp_path / kind, payload)
    assert code in codes(audit(**args))


def test_empty_and_unauthorized_inputs(tmp_path, capsys):
    assert main(["audit"]) == 1
    empty = json.loads(capsys.readouterr().out)
    assert "no_verified_real_batches" in codes(empty)
    args = fixture(tmp_path)
    for classification in ["pending_authorization", "probe_only", "synthetic"]:
        data = read(args["ledger"])
        data["files"][0]["grant"]["data_class"] = classification
        write(args["ledger"], data)
        assert {"not_verified_real", "permission_denied", "no_verified_real_batches"} <= codes(
            audit(**args)
        )


def test_missing_and_partial_evidence(tmp_path):
    args = fixture(tmp_path)
    assert "unverified_population" in codes(audit(ledger=tmp_path))
    assert "missing_fee" in codes(audit(ledger=tmp_path))
    costs = read(tmp_path / "costs")
    costs["records"][0]["valid_until"] = "2024-03-15"
    costs["records"][1]["settlement_days"] = "1"
    write(tmp_path / "costs", costs)
    control = read(args["controls"])
    control["years"][0].update(actions=4, securities=2)
    write(args["controls"], control)
    report = audit(**args)
    assert "coverage_gap" in codes(report)
    assert count(report, "action")["missing_rate"] == 0.5
    assert count(report, "listing")["missing_rate"] == 0.5
    record = count(report, "fee")
    assert (record["expected"], record["actual"], record["valid"]) == (8, 6, 2)
    assert record["permissions"][0]["can_redistribute"] is False
    assert record["permissions"][0]["can_auto_access"] is False
    assert record["permissions"][0]["evidence_id"] == "test-rights-fee"
    ledger = read(args["ledger"])
    ledger["files"] = [x for x in ledger["files"] if x["grant"]["kind"] != "industry"]
    write(args["ledger"], ledger)
    assert "missing_industry" in codes(audit(**args))


def test_immutable_fee_schedule():
    parsed = Fee.model_validate(fee())
    assert parsed.commission_rate == Decimal("0.0000000001")
    assert Fee.model_validate(parsed.model_dump(mode="json")) == parsed
    with pytest.raises(ValidationError):
        parsed.side = "sell"
    with pytest.raises(SourceError, match="overlapping_fees"):
        freeze_fees([parsed, parsed])
    for change in [
        {"schema_version": "v1"},
        {"currency": "HKD"},
        {"side": "both"},
        {"fixed_fee": 0},
        {"fixed_fee": "-1"},
        {"settlement_days": 1},
        {"sellable_after_days": "-1"},
        {"commission_rate": "1e-9"},
        {"valid_until": "2019-01-01"},
        {"available_at": "2018-10-31T23:59:59Z"},
    ]:
        with pytest.raises((ValidationError, SourceError)):
            Fee.model_validate(fee() | change)


def test_legacy_hash_and_snapshot_golden(db):
    # 在未改动的 M1 基线隔离库上提取。排序汇总覆盖每一条已落库的原版和更正。
    for phase, records_hash, snapshots in [
        (
            "initial",
            "4791489baf82f223645b49f11414769de1affeded4bb8851bc43f0f281dc7ccd",
            [
                "3b93278d73a1ffd1f535a0db160444bcc4459e968f0423cafdc481ffdc67843f",
                "510fdc9d82cf9f5195dad0e1def527bd2c9235630ed3e02c5389ede55b026634",
                "9a3e32ee5c100ca5741fffe1d5651d1f3991b3453308f1b634d97ac4fec05f6e",
            ],
        ),
        (
            "later",
            "a8f60ef7072c3152eba6e93930fc44828a028797b25a98fbd2a931856dd108bc",
            [
                "92967ef6b7f6f3d3182ea01bde67b822f716690c64efd56682fe9d5de2434db0",
                "7c991efee6de5f1a727a2acfcdb1b0ce75921cb0d56858aaf1d0a5b2ae684157",
                "695f601542cc0b229c49ef7318bbc3b402b90908ad83b04fb38af777e26f8607",
            ],
        ),
    ]:
        seed_history(db, phase)
        assert digest(sorted(db.scalars(select(HistoryRecord.record_hash)))) == records_hash
        for market, expected in zip(MARKETS, snapshots, strict=True):
            sid = freeze(db, "synthetic", market, DAY, datetime(2024, 4, 2, tzinfo=UTC))
            assert read_snapshot(db, sid)["snapshot_digest"] == expected
            report = audit(db=db, snapshot_id=sid)
            assert report["snapshot_digest"] == expected
            assert report["verified_real_batches"] == 0
            assert {"no_verified_real_batches", "not_verified_real", "missing_settlement"} <= codes(
                report
            )
            assert count(report, "listing", "delisted")["actual"] == 1


def test_false_is_not_missing():
    original = synthetic_batch("US", "daily").records[0]
    raw = original.model_dump(mode="json", exclude={"record_hash"})
    assert Daily.model_validate(raw | {"open_tradable": None}).record_hash == original.record_hash
    assert Daily.model_validate(raw | {"open_tradable": False}).record_hash != original.record_hash


@pytest.mark.parametrize("kind", ["industry", "daily", "action", "fact", "calendar", "costs"])
def test_late_evidence_is_not_valid_coverage(tmp_path, kind):
    args = fixture(tmp_path)
    source = read(tmp_path / kind)
    source["records"][-1 if kind == "action" else 0]["available_at"] = "2024-03-19T00:00:00Z"
    write(tmp_path / kind, source)
    report = audit(**args)
    assert "incomplete_experiment_window" in codes(report)
    row = count(report, "fee" if kind == "costs" else kind)
    assert row["valid"] < row["actual"]


def test_read_only_snapshot_cli(pg, monkeypatch, capsys):
    from alphamind import config

    monkeypatch.setattr(config, "engine", lambda: pg)
    assert main(["audit", "--snapshot", "-1"]) == 1
    assert "unknown_snapshot" in codes(json.loads(capsys.readouterr().out))


def test_original_snapshot_survives_correction(db, tmp_path):
    args = fixture(tmp_path)
    amended = read(tmp_path / "fact")
    write(tmp_path / "fact", fsds([filing()]))
    from alphamind.domain.history.query import as_of

    cutoff = datetime(2024, 3, 18, 22, tzinfo=UTC)
    import_local(db, args["ledger"])
    original = freeze(db, "verified_real", "US", DAY, cutoff)
    before = audit(db=db, snapshot_id=original)
    write(tmp_path / "fact", amended)
    import_local(db, args["ledger"])
    revised = freeze(db, "verified_real", "US", DAY, cutoff)
    assert revised != original
    assert before == audit(db=db, snapshot_id=original)
    assert as_of(db, "verified_real", "US", DAY, cutoff) == read_snapshot(db, revised)
    for snapshot_id, version in [(original, ORIGINAL), (revised, AMENDMENT)]:
        assert {
            r["source_version"] for r in read_snapshot(db, snapshot_id)["items"][0]["facts"]
        } == {version}


def test_revenue_only_is_not_an_annual_pair(tmp_path):
    args = fixture(tmp_path)
    legacy = example("US", "fact")
    legacy["source_key"] = "local-fixture"
    write(tmp_path / "fact", legacy)
    result = audit(**args)
    assert "missing_annual_pair" in codes(result)
    assert count(result, "fact")["valid"] == 0


def test_exit_after_audit_window_does_not_reclassify(tmp_path):
    args = fixture(tmp_path)
    listings = read(tmp_path / "listing")
    listings["records"][-1].update(effective_date="2024-04-01", settlement_date="2024-04-03")
    write(tmp_path / "listing", listings)
    result = audit(**args)
    assert "no_delisted_sample" in codes(result)
    assert count(result, "listing", "listed")["actual"] == 2
    assert count(result, "listing", "delisted")["actual"] == 0


@pytest.mark.parametrize(
    "indices,change,reason",
    [
        ([0], {"sic": "9876"}, "identity_conflict"),
        ([1, 3], {"sic": "9876"}, "identity_conflict"),
        ([0, 1, 2, 3], {"cik": "999"}, "identity_conflict"),
        ([1], {"issuer_id": "SYN-OTHER"}, "invalid_revision"),
        ([0], {"cik": "999"}, "invalid_revision"),
    ],
)
def test_sub_identity_before_selection_and_atomic_import(tmp_path, db, indices, change, reason):
    args = fixture(tmp_path)
    industry = read(tmp_path / "industry")
    for i in indices:
        industry["records"][i].update(change)
    write(tmp_path / "industry", industry)
    assert reason in codes(audit(**args))
    with pytest.raises(SourceError, match=reason):
        import_local(db, args["ledger"])
    assert db.scalar(select(HistoryRecord.id)) is None


def test_sub_cross_batch_original_and_replay(tmp_path, db):
    args = fixture(tmp_path)
    files = read(args["ledger"])["files"]
    prior = [item for item in files if item["file"] != "industry"]
    extra = [item for item in files if item["file"] == "industry"]
    write(args["ledger"], {"files": prior})
    import_local(db, args["ledger"])
    write(args["ledger"], {"files": extra})
    rows = read(tmp_path / "industry")["records"]
    # 财报和行业的最高版一致，冲突只发生在更正前的申报。
    for row in rows[1::2]:
        row["sic"] = "9999"
    write(tmp_path / "industry", envelope("industry", rows, "sec_sic"))
    with pytest.raises(SourceError, match="identity_conflict"):
        import_local(db, args["ledger"])
    for row in rows[1::2]:
        row["sic"] = "0123"
    write(tmp_path / "industry", envelope("industry", rows, "sec_sic"))
    assert import_local(db, args["ledger"])[0]["inserted"] == 4
    sid = freeze(db, "verified_real", "US", DAY, datetime(2024, 3, 18, 22, tzinfo=UTC))
    original = read_snapshot(db, sid)
    assert original["items"][0]["industry"]["sec_sub"] == {"cik": "0000000123", "sic": "1234"}
    for row in rows:
        row["cik"] = "0000000123"
    write(tmp_path / "industry", envelope("industry", rows, "sec_sic"))
    assert import_local(db, args["ledger"])[0]["duplicates"] == 4
    for row in rows:
        row["cik"] = "999"
    write(tmp_path / "industry", envelope("industry", rows, "sec_sic"))
    with pytest.raises(SourceError, match="version_conflict"):
        import_local(db, args["ledger"])
    assert read_snapshot(db, sid) == original


def test_listing_prefix_counts_all_open_days(tmp_path):
    args = fixture(tmp_path, full=True)
    listings = read(tmp_path / "listing")
    listings["records"][0]["effective_date"] = "2019-12-31"
    write(tmp_path / "listing", listings)
    bars = [
        r
        for r in read(tmp_path / "daily")["records"]
        if r["security_id"] != "SYN-A" or r["trade_date"] >= "2019-12-31"
    ]
    write(tmp_path / "daily", envelope("daily", bars))
    report = audit(**args)
    assert "coverage_gap" in codes(report)
    assert count(report, "listing", year=2019)["valid"] == 1
    assert count(report, "industry", year=2019)["expected"] == 522
    daily = count(report, "daily", year=2019)
    assert (daily["actual"], daily["expected"], daily["missing_rate"]) == (262, 522, 260 / 522)


def test_exit_evidence_required_on_effective_date(tmp_path, db):
    args = fixture(tmp_path)
    listings = read(tmp_path / "listing")
    listings["records"][-1].update(evidence("2024-03-19"))
    write(tmp_path / "listing", listings)
    report = audit(**args)
    assert "unavailable_exit" in codes(report)
    assert count(report, "listing", "delisted")["valid"] == 0
    import_local(db, args.pop("ledger"))
    early = freeze(db, "verified_real", "US", DAY, datetime(2024, 3, 18, 22, tzinfo=UTC))
    assert not read_snapshot(db, early)["delisted"]
    late = freeze(db, "verified_real", "US", DAY, datetime(2024, 3, 20, 22, tzinfo=UTC))
    assert audit(db=db, snapshot_id=late, **args)["coverage"] == report["coverage"]


def test_settlement_revisions_use_only_frozen_predecessors(tmp_path, db):
    args = fixture(tmp_path)
    rows = read(tmp_path / "listing")["records"]
    # 先有退出依据，到账前修订金额。到账后又补录延期，不能追溯放行。
    rows.append(rows[-1] | evidence("2024-03-19", 2) | {"settlement_amount": "1"})
    write(tmp_path / "listing", envelope("listing", rows))
    import_local(db, args["ledger"])
    cutoff = datetime(2024, 3, 22, 22, tzinfo=UTC)
    first = freeze(db, "verified_real", "US", DAY, cutoff)
    before = audit(db=db, snapshot_id=first, fees=args["fees"], controls=args["controls"])
    assert count(before, "listing", "delisted")["valid"] == 1
    assert before["predecessors_digest"] == audit(**args)["predecessors_digest"]
    rows.append(
        rows[-1] | evidence("2024-03-21", 3) | {"supersedes": "v2", "settlement_date": "2024-03-25"}
    )
    write(tmp_path / "listing", envelope("listing", rows))
    assert "unavailable_settlement" in codes(audit(**args))
    import_local(db, args.pop("ledger"))
    after = freeze(db, "verified_real", "US", DAY, cutoff)
    assert "unavailable_settlement" in codes(audit(db=db, snapshot_id=after, **args))
    assert audit(db=db, snapshot_id=first, **args) == before


@pytest.mark.parametrize("form,short", [("10-Q", False), ("10-K", True)])
def test_standard_fy_requires_annual_form_and_duration(tmp_path, form, short):
    args = fixture(tmp_path)
    rows = []
    for fact in read_for_storage(tmp_path / "fact", Grant(**grant("fact"))).records:
        if fact.revision_no == 1:
            row = fact.model_dump(
                mode="json", exclude={"record_hash", "kind", "market", "source_key"}
            )
            row["form_type"] = form
            if short and row["period_start"]:
                row["period_start"] = "2023-10-01"
            rows.append(row)
    write(tmp_path / "fact", envelope("fact", rows))
    report = audit(**args)
    assert "missing_annual_pair" in codes(report)
    assert count(report, "fact")["valid"] == 0


@pytest.mark.parametrize(
    "change",
    [
        {"accepted": "2024-03-01T20:15:00Z"},
        {"filed": "20240302"},
        {"period_start": "2023-01-02"},
        {"period_start": "2022-12-01", "period_end": "2023-11-30", "period": "20231130"},
        {"fy": 2022},
    ],
)
def test_filing_evidence_conflict_and_replay(tmp_path, db, change):
    args = fixture(tmp_path)
    path = tmp_path / "industry"
    original = read(path)
    rows = read(path)["records"]
    # 时间只改原版，最新行业仍与财报一致。期间变更同步修改整条行业链。
    for row in rows:
        if row["adsh"] == ORIGINAL or "period_start" in change or "fy" in change:
            row.update(change)
    write(path, envelope("industry", rows, "sec_sic"))
    assert "filing_conflict" in codes(audit(**args))
    with pytest.raises(SourceError, match="filing_conflict"):
        import_local(db, args["ledger"])
    assert db.scalar(select(HistoryRecord.id)) is None

    write(path, original)
    import_local(db, args["ledger"])
    write(path, envelope("industry", rows, "sec_sic"))
    write(args["ledger"], {"files": [{"file": "industry", "grant": grant("industry")}]})
    with pytest.raises(SourceError, match="version_conflict"):
        import_local(db, args["ledger"])


def test_same_accession_across_files_and_transactions(tmp_path, db):
    args = fixture(tmp_path)
    ledger = read(args["ledger"])
    extra = {"file": "other", "grant": grant("fact")}
    write(tmp_path / "other", fsds([filing(2022) | {"adsh": ORIGINAL}]))
    write(args["ledger"], {"files": [extra, *ledger["files"]]})
    assert "filing_conflict" in codes(audit(**args))
    with pytest.raises(SourceError, match="filing_conflict"):
        import_local(db, args["ledger"])
    assert db.scalar(select(HistoryRecord.id)) is None
    write(args["ledger"], ledger)
    import_local(db, args["ledger"])
    sid = freeze(db, "verified_real", "US", DAY, datetime(2024, 3, 18, 22, tzinfo=UTC))
    original = read_snapshot(db, sid)
    before = set(db.scalars(select(HistoryRecord.record_hash)))
    write(args["ledger"], {"files": [extra]})
    with pytest.raises(SourceError, match="filing_conflict"):
        import_local(db, args["ledger"])
    assert set(db.scalars(select(HistoryRecord.record_hash))) == before
    assert read_snapshot(db, sid) == original


def test_independent_availability_and_equivalent_receipt_time(tmp_path, db):
    args = fixture(tmp_path)
    facts = read(tmp_path / "fact")
    facts["records"][0]["available_at"] = "2024-03-19T00:00:00Z"
    write(tmp_path / "fact", facts)
    import_local(db, args["ledger"])
    industry = read(tmp_path / "industry")
    for row in industry["records"]:
        if row["adsh"] == AMENDMENT:
            row["accepted"] = "2024-03-08T15:00:00-05:00"
    write(tmp_path / "industry", industry)
    assert not any(batch["inserted"] for batch in import_local(db, args["ledger"]))
    assert "filing_conflict" not in codes(audit(**args))
    sid = freeze(db, "verified_real", "US", DAY, datetime(2024, 3, 18, 22, tzinfo=UTC))
    (item,) = read_snapshot(db, sid)["items"]
    assert {r["source_version"] for r in item["facts"]} == {ORIGINAL}
    event = item["industry"]
    assert event["source_version"] == AMENDMENT
    assert event["accepted_at"] == "2024-03-08T20:00:00Z"
    assert event["filed_date"] == "2024-03-08"
    assert (event["period_start"], event["period_end"]) == ("2023-01-01", "2023-12-31")


@pytest.mark.parametrize(
    "omitted,reason",
    [("sec_sub", "missing_sec_identity"), ("filed_date", "missing_filing_evidence")],
)
def test_older_industry_projection_readable_but_ineligible(tmp_path, db, omitted, reason):
    args = fixture(tmp_path)
    source = next(
        item
        for item in Ledger.model_validate(read(args["ledger"])).files
        if item.grant.kind == "industry"
    )
    path = tmp_path / source.file
    _, records = read_source(path, source.grant, frozenset())
    rows = [
        r.model_dump(mode="json", exclude={"source_key", "market", "kind", "record_hash", omitted})
        for r in records
    ]
    write(path, envelope("industry", rows))
    assert reason in codes(audit(**args))
    import_local(db, args.pop("ledger"))
    sid = freeze(db, "verified_real", "US", DAY, datetime(2024, 3, 18, 22, tzinfo=UTC))
    snapshot = read_snapshot(db, sid)
    assert reason in codes(audit(db=db, snapshot_id=sid, **args))
    assert read_snapshot(db, sid) == snapshot


@pytest.mark.parametrize(
    "available,conflict",
    [("2024-03-19T21:29:59.999999Z", True), ("2024-03-19T17:30:00-04:00", False)],
)
def test_earlier_bar_and_exit_visible_together(tmp_path, db, available, conflict):
    args = fixture(tmp_path)
    listings = read(tmp_path / "listing")["records"]
    exit_event = listings[-1]
    listings.append(exit_event | evidence("2024-03-19", 2))
    exit_event.update(evidence("2024-03-15"), last_trade_date="2024-03-13")
    write(tmp_path / "listing", envelope("listing", listings))
    bars = read(tmp_path / "daily")["records"]
    bar = next(r for r in bars if r["security_id"] == "SYN-B" and r["trade_date"] == "2024-03-14")
    # 日线更正晚于退市更正，只有回放两边的前驱才能发现冲突。
    bar["available_at"] = available
    bars.append(bar | evidence("2024-03-20", 2))
    write(tmp_path / "daily", envelope("daily", bars))
    report = audit(**args)
    assert ("listing_conflict" in codes(report)) == conflict
    if conflict:
        with pytest.raises(SourceError, match="listing_conflict"):
            import_local(db, args["ledger"])
        assert db.scalar(select(HistoryRecord.id)) is None
    else:
        import_local(db, args.pop("ledger"))
        sid = freeze(db, "verified_real", "US", DAY, datetime(2024, 3, 21, 22, tzinfo=UTC))
        frozen = audit(db=db, snapshot_id=sid, **args)
        assert frozen["predecessors_digest"] == report["predecessors_digest"]
        assert "listing_conflict" not in codes(frozen)


@pytest.mark.parametrize("conflict", ["listing_conflict", "filing_conflict"])
def test_audit_rechecks_existing_frozen_predecessors(tmp_path, db, conflict):
    args = fixture(tmp_path)
    if conflict == "filing_conflict":
        industry = read(tmp_path / "industry")
        industry["records"][1]["accepted"] = "2024-03-01T20:15:00Z"
        write(tmp_path / "industry", industry)
    else:
        listings = read(tmp_path / "listing")["records"]
        listings.append(listings[-1] | evidence("2024-03-19", 2))
        listings[-2].update(evidence("2024-03-15"), last_trade_date="2024-03-13")
        write(tmp_path / "listing", envelope("listing", listings))
    # 模拟旧库存，仅在隔离事务中逐批写入，避免由新版跨批检查提前拒收。
    for item in Ledger.model_validate(read(args.pop("ledger"))).files:
        layout, rows = read_source(tmp_path / item.file, item.grant, frozenset())
        append_batch(db, item.grant, "verified_real", layout, rows)
    sid = freeze(db, "verified_real", "US", DAY, datetime(2024, 3, 21, 22, tzinfo=UTC))
    view = read_snapshot(db, sid)
    assert conflict in codes(audit(db=db, snapshot_id=sid, **args))
    assert read_snapshot(db, sid) == view
