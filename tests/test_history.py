"""三地同一发行人、隔离的授权文件替身和补导后的冻结结果。"""

import json
from datetime import date

import pytest
from alembic.config import Config
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from alembic import command
from alphamind.db.models import HistoryBatch, HistoryRecord
from alphamind.domain.history import demo, query
from alphamind.domain.history.ingest import import_local
from alphamind.sources.common import SourceError
from alphamind.sources.contracts import CURRENCIES, ZONES
from alphamind.sources.examples import example
from tests.test_sources import projected

ROOT = "/api/v1/history"
PARAMS = {
    "market": "HK",
    "trade_date": "2024-03-15",
    "cutoff": "2024-04-02T05:30",
    "data_class": "synthetic",
}


def fetch(client, **params):
    response = client.get(ROOT + "/as-of", params=PARAMS | params)
    assert response.status_code == 200, response.text
    return response.json()


def main_item(result):
    return next(i for i in result["items"] if i["issuer_id"] == "SYN-ISSUER")


def revenue(item):
    return next(f for f in item["facts"] if f["metric_code"] == "revenue")


def test_demo_three_markets_and_listing_history(client, db):
    assert "missing_listing" in fetch(client)["gaps"]
    assert client.post(ROOT + "/freeze", json=PARAMS).status_code == 409
    first = client.post(ROOT + "/demo").json()
    assert first["inserted"] > 0
    assert client.post(ROOT + "/demo").json() == {"inserted": 0, "duplicates": first["inserted"]}
    assert db.scalar(select(func.count()).select_from(HistoryBatch)) == 18
    ids = set()
    for market in demo.MARKETS:
        result = fetch(client, market=market)
        assert result["timezone"] == ZONES[market]
        assert result["coverage"] == {
            "listed": 3,
            "active": 2,
            "daily": 2,
            "industry": 2,
            "fact": 2,
            "action": 1,
        }
        item = main_item(result)
        ids.add(item["security_id"])
        assert item["industry"]["industry"] == "制造"
        assert item["bar"]["currency"] == CURRENCIES[market]
        assert len(item["bars"]) == 3
        assert [a["action_type"] for a in item["actions"]] == ["dividend", "split"]
        assert revenue(item)["currency"] == ("USD" if market == "US" else "CNY")
        old = next(row for row in result["items"] if row["ticker"] == "OLD")
        assert old["bar"] is None and "suspended" in old["gaps"] and old["industry"] is None
        prior = fetch(client, market=market, trade_date="2024-03-13")
        assert main_item(prior)["ticker"] == "FORMER"
        assert main_item(prior)["industry"]["industry"] == "材料"
        assert main_item(prior)["actions"] == []
        assert (
            next(i for i in prior["items"] if i["ticker"] == "PEER")["listing"]["state"]
            == "suspended"
        )
        later = fetch(client, market=market, trade_date="2024-03-18")
        assert later["coverage"]["listed"] == 2 and later["coverage"]["daily"] == 0
        assert later["delisted"][0]["ticker"] == "OLD"
        assert main_item(later)["bar"] is None
        closed = fetch(client, market=market, trade_date="2024-03-16")
        assert closed["items"] == [] and "market_closed" in closed["gaps"]
        assert fetch(client, market=market, data_class="verified_real")["items"] == []
    assert len(ids) == 3


def test_late_revision_preserves_frozen_and_cutoff(client, db):
    demo.seed_history(db)
    old = client.post(ROOT + "/freeze", json=PARAMS).json()
    assert old == client.post(ROOT + "/freeze", json=PARAMS).json()
    assert old["id"] > 0
    assert client.post(ROOT + "/demo?phase=later").json()["inserted"] == 6
    assert client.post(ROOT + "/demo?phase=later").json()["inserted"] == 0
    assert old == client.get(f"{ROOT}/snapshots/{old['id']}").json()
    assert old == {"id": old["id"], **query.read_snapshot(db, old["id"])}
    assert client.get(f"/api/v1/snapshots/{old['id']}").status_code == 409
    assert client.post(f"/api/v1/snapshots/{old['id']}/baseline").status_code == 409
    stale = client.post(ROOT + "/freeze", json=PARAMS | {"expected_digest": old["snapshot_digest"]})
    assert stale.json()["code"] == "snapshot_conflict"
    new = client.post(ROOT + "/freeze", json=PARAMS).json()
    assert new["id"] != old["id"] and new["snapshot_digest"] != old["snapshot_digest"]
    for market, local in (
        ("HK", "2024-04-02T05"),
        ("CN_A", "2024-04-02T05"),
        ("US", "2024-04-01T17"),
    ):
        early = main_item(fetch(client, market=market, cutoff=local + ":29:59.999999"))
        ready = main_item(fetch(client, market=market, cutoff=local + ":30"))
        assert early["bar"]["close"] == "2.5" and ready["bar"]["close"] == "2.7"
        assert early["bar"]["id"] == ready["bar"]["supersedes_id"]
        assert revenue(early)["revision_no"] == 1 and revenue(ready)["revision_no"] == 2
        assert revenue(early)["id"] == revenue(ready)["supersedes_id"]
        assert revenue(ready)["record_hash"]
        assert ready == main_item(fetch(client, market=market, cutoff="2024-04-01T21:30:00Z"))
    before = main_item(fetch(client, cutoff="2024-03-16T05:15"))
    assert before["bar"] is None and not before["facts"]


@pytest.mark.parametrize(
    "cutoff", ["2024-03-10T02:30", "2024-11-03T01:30", "invalid", "2024-03-15T03:00:00Z"]
)
def test_market_local_cutoff(client, cutoff):
    for path in ("/as-of", "/coverage"):
        r = client.get(ROOT + path, params=PARAMS | {"market": "US", "cutoff": cutoff})
        assert r.status_code == 409 and r.json()["code"] in ("invalid_time", "invalid_cutoff")


@pytest.mark.parametrize("market", demo.MARKETS)
def test_cutoff_at_market_midnight(client, market):
    midnight = "2024-03-15T04:00:00Z" if market == "US" else "2024-03-14T16:00:00Z"
    for path in ("/as-of", "/coverage"):
        params = PARAMS | {"market": market, "cutoff": "2024-03-01T09:00"}
        error = client.get(ROOT + path, params=params)
        assert error.status_code == 409 and error.json()["code"] == "invalid_cutoff"
        assert client.get(ROOT + path, params=params | {"cutoff": midnight}).status_code == 200


def test_auth_and_dataset(client):
    response = client.get(ROOT + "/as-of", params=PARAMS | {"data_class": "probe_only"})
    assert response.status_code == 422 and response.headers["cache-control"] == "no-store"
    assert (
        client.get(ROOT + "/as-of", params=PARAMS | {"trade_date": "20240315"}).status_code == 422
    )
    assert client.post(ROOT + "/freeze", json=PARAMS | {"trade_date": 0}).status_code == 422
    client.headers.clear()
    for method, path in (
        ("get", "as-of"),
        ("get", "snapshots/1"),
        ("post", "freeze"),
        ("post", "demo"),
    ):
        assert client.request(method, f"{ROOT}/{path}").status_code == 403


def local_files(folder, market="HK"):
    """隔离库的权限替身。用纯合成值模拟已复核的台账，不使用任何实源。"""
    inputs = {}
    files = []
    for kind, rows in demo.references(market).items():
        inputs[kind] = {
            "schema_version": "v1",
            "kind": kind,
            "market": market,
            "timezone": ZONES[market],
            "layout": "standard",
            "row_count": len(rows),
            "records": rows,
        }
    for kind in ("daily", "fact"):
        inputs[kind] = example(market, kind)
    for kind, payload in inputs.items():
        payload["source_key"] = "local-test"
        grant = {
            "source_key": "local-test",
            "data_class": "verified_real",
            "kind": kind,
            "market": market,
            "evidence_id": "permission-test",
            "can_validate": True,
            "can_retain": True,
            "can_derive": True,
            "can_display": True,
        }
        files.append({"file": kind, "grant": grant})
        write(folder / kind, payload)
    write(folder / "ledger", {"files": files})
    return inputs, files


def write(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")


def assert_rejected(db, path, reason):
    def counts():
        return tuple(
            db.scalar(select(func.count()).select_from(table))
            for table in (HistoryBatch, HistoryRecord)
        )

    before = counts()
    with pytest.raises(SourceError, match=reason):
        import_local(db, path)
    assert counts() == before


@pytest.mark.parametrize("market", demo.MARKETS)
def test_authorized_files(db, tmp_path, market):
    inputs, _ = local_files(tmp_path, market)
    inputs["daily"]["records"][0]["open"] = "2.1234567891"
    write(tmp_path / "daily", inputs["daily"])
    path = tmp_path / "ledger"
    assert all(r["inserted"] > 0 for r in import_local(db, path))
    assert all(r["inserted"] == 0 for r in import_local(db, path))
    args = (market, date(2024, 3, 15), query.parse_cutoff(market, "2024-03-16T22:00"))
    sid = query.freeze(db, "verified_real", *args)
    result = query.read_snapshot(db, sid)
    assert result == query.as_of(db, "verified_real", *args)
    assert main_item(result)["bar"]["open"] == "2.1234567891"
    assert main_item(result)["bar"]["grant_id"] == "permission-test"
    assert not query.as_of(db, "synthetic", *args)["items"]
    demo.seed_history(db, "later")
    assert result == query.read_snapshot(db, sid)
    for dataset in ("verified_real", "synthetic"):
        for cutoff, revision in (("21:29:59.999999", 1), ("21:30:00", 2)):
            instant = query.parse_cutoff(market, f"2024-04-01T{cutoff}Z")
            scope = (dataset, market, date(2024, 3, 15), instant)
            frozen = query.freeze(db, *scope)
            assert frozen == query.freeze(db, *scope)
            data = query.read_snapshot(db, frozen)
            assert data == query.as_of(db, *scope)
            item = main_item(data)
            assert item["bar"]["revision_no"] == revenue(item)["revision_no"] == revision
            assert all(
                (b["source_key"] == "synthetic") == (dataset == "synthetic")
                for b in data["batches"]
            )


@pytest.mark.parametrize(
    ("field", "value"),
    [("data_class", x) for x in ("probe_only", "pending_authorization", "synthetic")]
    + [(k, False) for k in ("can_retain", "can_validate", "can_derive", "can_display")]
    + [("source_key", "probe")],
)
def test_refuse_before_read(db, tmp_path, field, value):
    _, files = local_files(tmp_path)
    files[-1]["grant"][field] = value
    files[0]["file"] = "missing"
    write(tmp_path / "ledger", {"files": files})
    with pytest.raises(SourceError, match="permission_denied"):
        import_local(db, tmp_path / "ledger")
    assert not db.scalar(select(HistoryBatch))


@pytest.mark.parametrize(
    "problem", ["ticker", "ownership", "scope", "closed", "self_grant", "chain"]
)
def test_atomic_rollback(db, tmp_path, problem):
    inputs, _ = local_files(tmp_path)
    if problem == "ticker":
        inputs["listing"]["records"][0]["ticker"] = "PEER"
    elif problem == "ownership":
        inputs["industry"]["records"][0]["issuer_id"] = "someone-else"
    elif problem == "scope":
        inputs["daily"]["market"] = "US"
    elif problem == "closed":
        inputs["calendar"]["records"][2]["session"] = "closed"
    elif problem == "self_grant":
        inputs["action"]["can_retain"] = True
    else:
        inputs["action"]["records"][1]["revision_no"] = 2
    for key, payload in inputs.items():
        write(tmp_path / key, payload)
    with pytest.raises(SourceError):
        import_local(db, tmp_path / "ledger")
    assert not db.scalar(select(HistoryBatch)) and not db.scalar(select(HistoryRecord))


def test_reference_correction_and_version_conflict(db, tmp_path):
    inputs, _ = local_files(tmp_path)
    path = tmp_path / "ledger"
    import_local(db, path)
    args = ("verified_real", "HK", date(2024, 3, 15))
    cutoff = query.parse_cutoff("HK", "2024-04-02T05:30")
    frozen = query.freeze(db, *args, cutoff)
    for kind, change, index in (
        ("industry", {"industry": "设备"}, 1),
        ("action", {"amount": "0.12"}, 0),
    ):
        payload = inputs[kind]
        payload["records"].append(
            payload["records"][index]
            | change
            | {
                "published_at": "2024-04-01T20:00:00Z",
                "available_at": "2024-04-01T21:30:00Z",
                "collected_at": "2024-04-02T01:00:00Z",
                "source_version": "v2",
                "supersedes": "v1",
                "revision_no": 2,
            }
        )
        payload["row_count"] += 1
        write(tmp_path / kind, payload)
    correct = inputs["fact"]["records"][1]["value"]
    inputs["fact"]["records"][1]["value"] = "222"
    write(tmp_path / "fact", inputs["fact"])
    with pytest.raises(SourceError, match="version_conflict"):
        import_local(db, path)
    initial = query.read_snapshot(db, frozen)
    assert initial == query.as_of(db, *args, cutoff)
    inputs["fact"]["records"][1]["value"] = correct
    write(tmp_path / "fact", inputs["fact"])
    assert sum(r["inserted"] for r in import_local(db, path)) == 2
    latest = main_item(query.as_of(db, *args, cutoff))
    assert latest["industry"]["industry"] == "设备" and latest["actions"][0]["amount"] == "0.12"
    assert (
        main_item(query.as_of(db, *args, query.parse_cutoff("HK", "2024-04-02T05:29")))["industry"][
            "industry"
        ]
        == "制造"
    )
    assert query.read_snapshot(db, frozen) == initial


def test_immutable_and_migration(db):
    cfg = Config("alembic.ini")
    cfg.attributes["connection"] = db.connection()
    command.downgrade(cfg, "0002")
    command.upgrade(cfg, "head")
    command.check(cfg)
    demo.seed_history(db)
    for table in ("history_batches", "history_records", "history_snapshots"):
        for prefix in ("DELETE FROM", "TRUNCATE", "UPDATE"):
            suffix = " SET id=id" if prefix == "UPDATE" else ""
            with pytest.raises(DBAPIError), db.begin_nested():
                db.execute(text(f"{prefix} {table}{suffix}"))
    with pytest.raises(RuntimeError, match="拒绝有损降级"):
        command.downgrade(cfg, "0002")
    command.check(cfg)


def test_stable_across_reimport_and_batch_boundaries(db):
    args = ("synthetic", "HK", date(2024, 3, 15), query.parse_cutoff("HK", "2024-04-02T05:30"))
    with db.begin_nested() as sandbox:
        demo.seed_history(db)
        demo.seed_history(db, "later")
        split = query.as_of(db, *args)
        sandbox.rollback()
    demo.seed_history(db, "later")
    combined = query.as_of(db, *args)
    assert split["batches"] != combined["batches"]
    assert split["snapshot_digest"] == combined["snapshot_digest"]
    assert main_item(split)["bar"]["id"] != main_item(combined)["bar"]["id"]


def test_local_calendar_availability_and_half_day(db, tmp_path):
    inputs, _ = local_files(tmp_path)
    bar = inputs["daily"]["records"][0]
    bar.update(published_at="2024-03-15T04:10:00Z", available_at="2024-03-15T04:15:00Z")
    write(tmp_path / "daily", inputs["daily"])
    path = tmp_path / "ledger"
    with pytest.raises(SourceError, match="before_close"):
        import_local(db, path)
    inputs["calendar"]["records"][2].update(session="half", available_at="2024-03-15T04:30:00Z")
    write(tmp_path / "calendar", inputs["calendar"])
    import_local(db, path)
    args = ("verified_real", "HK", date(2024, 3, 15))
    blocked = query.as_of(db, *args, query.parse_cutoff("HK", "2024-03-15T12:29:59"))
    assert not blocked["items"] and "missing_session" in blocked["gaps"]
    opened = query.as_of(db, *args, query.parse_cutoff("HK", "2024-03-15T12:30"))
    assert opened["calendar"]["session"] == "half" and main_item(opened)["bar"]["close"] == "2.5"


def test_replay_after_half_day_correction(db, tmp_path):
    inputs, files = local_files(tmp_path)
    ledger = tmp_path / "ledger"
    calendar, daily = inputs["calendar"], inputs["daily"]
    session = calendar["records"][2]
    session["session"] = "half"
    write(tmp_path / "calendar", calendar)
    original, correction = daily["records"]
    original.update(published_at="2024-03-15T04:10:00Z", available_at="2024-03-15T04:15:00Z")
    write(tmp_path / "daily", daily | {"records": [original], "row_count": 1})
    import_local(db, ledger)
    args = ("verified_real", "HK", date(2024, 3, 15))
    sid = query.freeze(db, *args, query.parse_cutoff("HK", "2024-03-15T12:15"))
    frozen = query.read_snapshot(db, sid)
    assert main_item(frozen)["bar"]["close"] == "2.5"

    revised = session | {
        "session": "regular",
        "revision_no": 2,
        "source_version": "v2",
        "supersedes": "v1",
        "published_at": "2024-03-16T00:00:00Z",
        "available_at": "2024-03-16T00:00:00Z",
        "collected_at": "2024-03-16T00:00:00Z",
    }
    write(tmp_path / "revision", calendar | {"records": [session, revised], "row_count": 2})
    write(tmp_path / "update", {"files": [files[0] | {"file": "revision"}]})
    assert import_local(db, tmp_path / "update")[0]["inserted"] == 1
    later = query.parse_cutoff("HK", "2024-04-02T05:30")
    assert main_item(query.as_of(db, *args, later))["bar"] is None
    assert all(r["inserted"] == 0 for r in import_local(db, ledger))

    # 同日另一证券、新修订均须遵循最新收市时刻，旧版也不能趁重送改价。
    peer = original | {
        "issuer_id": "SYN-PEER",
        "security_id": "SYN-PEER-HK",
        "source_symbol": "PEER",
    }
    early = correction | {"published_at": "2024-03-15T08:09:59Z"}
    for row in (peer, early):
        write(tmp_path / "daily", daily | {"records": [original, row]})
        assert_rejected(db, ledger, "before_close")
    write(tmp_path / "daily", daily | {"records": [original | {"close": "2.6"}, correction]})
    assert_rejected(db, ledger, "version_conflict")

    write(tmp_path / "daily", daily)
    assert sum(r["inserted"] for r in import_local(db, ledger)) == 1
    assert all(r["inserted"] == 0 for r in import_local(db, ledger))
    bar = main_item(query.as_of(db, *args, later))["bar"]
    assert bar["close"] == "2.7" and bar["supersedes_id"] == main_item(frozen)["bar"]["id"]
    db.expire_all()
    assert query.read_snapshot(db, sid) == frozen


@pytest.mark.parametrize("market", demo.MARKETS)
@pytest.mark.parametrize("first", [None, "daily", "exit"])
def test_last_trade_date_conflict(db, tmp_path, market, first):
    inputs, files = local_files(tmp_path, market)
    ledger = tmp_path / "ledger"
    listing = inputs["listing"]
    if first == "daily":
        import_local(db, ledger)
    listing["records"].append(
        listing["records"][1]
        | {"state": "delisted", "effective_date": "2024-03-18", "last_trade_date": "2024-03-14"}
    )
    listing["row_count"] += 1
    write(tmp_path / "listing", listing)
    if first == "exit":
        write(tmp_path / "prior", {"files": [f for f in files if f["file"] != "daily"]})
        import_local(db, tmp_path / "prior")
    assert_rejected(db, ledger, "listing_conflict")


@pytest.mark.parametrize("market", demo.MARKETS)
def test_delisting_visibility_and_ticker_reuse(db, tmp_path, market):
    inputs, _ = local_files(tmp_path, market)
    listing = inputs["listing"]
    active = listing["records"][1]
    listing["records"].extend(
        [
            active | {"effective_date": "2024-03-18", "security_id": "SYN-SECOND", "ticker": "OLD"},
            active
            | {
                "state": "delisted",
                "effective_date": "2024-03-18",
                "last_trade_date": "2024-03-15",
                "published_at": "2024-03-18T21:00:00Z",
                "available_at": "2024-03-18T21:30:00Z",
                "collected_at": "2024-03-18T22:00:00Z",
            },
        ]
    )
    listing["row_count"] += 2
    write(tmp_path / "listing", listing)
    import_local(db, tmp_path / "ledger")
    args = ("verified_real", market)
    known = query.parse_cutoff(market, "2024-03-18T21:30:00Z")
    # 已公布但尚未生效，以及已生效但还不可用，均不能回写退市。
    prior = query.freeze(db, *args, date(2024, 3, 15), known)
    earlier = query.read_snapshot(db, prior)
    assert main_item(earlier)["bar"]["trade_date"] == "2024-03-15"
    assert next(i for i in earlier["items"] if i["ticker"] == "OLD")["issuer_id"] == "SYN-OLD"
    day = date(2024, 3, 18)
    pending = query.parse_cutoff(market, "2024-03-18T21:29:59Z")
    sid = query.freeze(db, *args, day, pending)
    pair = [i for i in query.read_snapshot(db, sid)["items"] if i["issuer_id"] == "SYN-ISSUER"]
    assert len(pair) == 2 and pair[0]["facts"] == pair[1]["facts"]
    assert all(i["bar"] is None for i in pair) and sum(bool(i["bars"]) for i in pair) == 1
    after = query.as_of(db, *args, day, known)
    assert main_item(after)["ticker"] == "OLD"
    assert any(i["security_id"] == active["security_id"] for i in after["delisted"])


def test_no_lookahead_for_code_and_classification(db, tmp_path):
    inputs, _ = local_files(tmp_path)
    for kind in ("listing", "industry"):
        inputs[kind]["records"][1].update(available_at="2024-03-20T00:00:00Z")
        write(tmp_path / kind, inputs[kind])
    import_local(db, tmp_path / "ledger")
    args = ("verified_real", "HK", date(2024, 3, 15))
    before = query.as_of(db, *args, query.parse_cutoff("HK", "2024-03-20T07:59"))
    assert main_item(before)["ticker"] == "FORMER"
    assert main_item(before)["industry"]["industry"] == "材料"
    assert main_item(before)["bar"] is None and "unverified_daily" in before["gaps"]
    after = query.as_of(db, *args, query.parse_cutoff("HK", "2024-03-20T08:00"))
    assert main_item(after)["ticker"] == "SYN-HK"
    assert main_item(after)["bar"]["source_symbol"] == "SYN-HK"
    assert main_item(after)["industry"]["industry"] == "制造"


def test_cross_batch_fact_owner(db, tmp_path):
    inputs, files = local_files(tmp_path)
    path = tmp_path / "ledger"
    import_local(db, path)
    for fact in inputs["fact"]["records"]:
        fact["issuer_id"] = "SYN-PEER"
    write(tmp_path / "fact", inputs["fact"])
    write(path, {"files": files[-1:]})
    assert_rejected(db, path, "identity_conflict")


@pytest.mark.parametrize("sec_first", [True, False])
@pytest.mark.parametrize("same_period", [True, False])
def test_mixed_fact_layout_owner(db, tmp_path, sec_first, same_period):
    inputs, files = local_files(tmp_path, "US")
    sec = projected("US", "fact")
    fields = sec["records"][0]["fields"]
    other = inputs["fact"]["records"][0] | {
        "issuer_id": "SYN-PEER",
        "source_symbol": fields["cik"],
        "source_version": fields["accn"],
    }
    if not same_period:
        other.update(period_start="2022-01-01", period_end="2022-12-31", source_version="prior")
    standard = inputs["fact"] | {"row_count": 1, "records": [other]}
    first, second = (sec, standard) if sec_first else (standard, sec)
    path = tmp_path / "ledger"
    write(tmp_path / "fact", first)
    import_local(db, path)
    write(tmp_path / "fact", second)
    write(path, {"files": files[-1:]})
    assert_rejected(db, path, "identity_conflict")


@pytest.mark.parametrize("sec", [True, False])
def test_fact_owner_after_standard_revision(db, tmp_path, sec):
    inputs, files = local_files(tmp_path, "US")
    report = projected("US", "fact")
    fields = report["records"][0]["fields"]
    standard = inputs["fact"]
    original, revision = standard["records"]
    original["source_symbol"] = revision["source_symbol"] = fields["cik"]
    if sec:
        original["source_version"] = revision["supersedes"] = fields["accn"]
    ledger = tmp_path / "ledger"
    write(tmp_path / "fact", standard)
    import_local(db, ledger)
    write(ledger, {"files": files[-1:]})
    if sec:
        # 标准布局已存同版，SEC 原版仅判重，不产生新批次。
        write(tmp_path / "fact", report)
        assert import_local(db, ledger)[0]["inserted"] == 0
    other = original | {
        "issuer_id": "SYN-PEER",
        "period_start": "2022-01-01",
        "period_end": "2022-12-31",
        "source_version": "prior",
    }
    write(tmp_path / "fact", standard | {"records": [other], "row_count": 1})
    if sec:
        assert_rejected(db, ledger, "identity_conflict")
    else:
        assert import_local(db, ledger)[0]["inserted"] == 1


def test_cli_file_import(db, tmp_path, monkeypatch, capsys):
    import sys
    from contextlib import nullcontext

    from alphamind import cli

    _, files = local_files(tmp_path)
    monkeypatch.setattr(cli, "engine", lambda: None)
    monkeypatch.setattr(cli, "Session", lambda _: nullcontext(db))
    monkeypatch.setattr(
        sys, "argv", ["alphamind", "history-import", "--ledger", str(tmp_path / "ledger")]
    )
    cli.main()
    imported = json.loads(capsys.readouterr().out)
    assert len(imported) == 6 and all(b["inserted"] for b in imported)
    db.rollback()
    files[0]["grant"]["can_display"] = False
    write(tmp_path / "ledger", {"files": files})
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 1 and capsys.readouterr().err == "permission_denied\n"


def test_admin_diagnosis_separate_from_evidence(client):
    route = ROOT + "/coverage"
    assert set(client.get(route, params=PARAMS).json().values()) == {"missing_batch"}
    client.post(ROOT + "/demo")
    early = PARAMS | {"cutoff": "2024-03-16T05:15"}
    assert client.get(route, params=early).json()["daily"] == "not_available"
    later = PARAMS | {"trade_date": "2024-03-18"}
    assert client.get(route, params=later).json()["daily"] == "missing_date"
    assert client.get(route, params=PARAMS).json()["daily"] == "visible"
    assert "not_available" not in json.dumps(fetch(client, **early))
    assert (
        client.get(route, params=PARAMS | {"data_class": "verified_real"}).json()["daily"]
        == "missing_batch"
    )
    client.headers.clear()
    assert client.get(route, params=PARAMS).status_code == 403
