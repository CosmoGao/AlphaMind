"""仅在临时库使用缩短的合成窗口。全窗通过隔离 Compose 另验。"""

from datetime import date
from fractions import Fraction

import pytest

from alphamind.cli import status
from alphamind.domain.backtest import store, synthetic
from alphamind.domain.backtest.replay import Blocked, Reference, Replay, check
from alphamind.domain.history.contracts import FEEDS
from alphamind.sources.common import SourceError

ROOT = "/api/v1/backtest"


def test_private(client):
    for method, path in [
        ("post", "/demo"),
        ("post", "/replay"),
        ("get", ""),
        ("get", "/1"),
        ("get", "/1/series"),
        ("get", "/1/holdings"),
        ("get", "/1/orders"),
        ("get", "/1/decisions"),
        ("get", "/1/decisions/2020-01-03"),
    ]:
        res = client.request(method, ROOT + path, headers={"Authorization": "Bearer invalid"})
        assert res.status_code == 403
        assert res.headers["cache-control"] == "no-store"
        assert res.headers["referrer-policy"] == "no-referrer"
        assert res.headers["x-content-type-options"] == "nosniff"
        assert "default-src 'self'" in res.headers["content-security-policy"]
    assert client.get(ROOT + "/1").status_code == 404
    for path in ("series?cost_multiplier=3", "orders?group=unknown", "decisions?page_size=101"):
        assert client.get(ROOT + "/1/" + path).status_code == 422


def test_demo_pages(client, monkeypatch, db):
    monkeypatch.setattr(
        store,
        "synthetic",
        lambda **kw: synthetic(start=date(2019, 6, 3), end=date(2020, 5, 1), size=15, **kw),
    )
    result = client.post(ROOT + "/demo").json()
    key = result["id"]
    url = f"{ROOT}/{key}"
    assert result == client.get(url).json()
    assert result["data_class"] == "synthetic" and not result["eligible_for_real_experiment"]
    assert len(result["runs"]) == 8 and "decisions" not in result
    assert all("daily" not in a and "orders" not in a for a in result["runs"])
    assert client.get(ROOT + "?market=US").json()["total"] == 1
    assert client.get(ROOT + "?data_class=verified_real").json()["items"] == []
    first = status(db)
    assert client.post(ROOT + "/demo").json() == result
    assert first == status(db)
    with pytest.raises(ValueError, match="experiment_conflict"):
        store.save(db, dict(result, result_digest="a" * 64))
    series = client.get(url + "/series?cost_multiplier=2").json()["groups"]
    assert len(series) == 4 and all("positions" not in p for p in series["combined"])
    query = "?group=combined&cost_multiplier=2"
    last = client.get(url + "/holdings" + query).json()
    assert last["nav"] == series["combined"][-1]["nav"] and last["weights"]
    assert client.get(url + "/holdings" + query + "&day=2019-01-01").status_code == 404
    orders = url + "/orders" + query + "&page_size=1"
    a, b = [client.get(orders + f"&page={i}").json() for i in (1, 2)]
    assert a["total"] > 1 and len(a["items"]) == 1 and a["items"] != b["items"]
    for state in ("filled", "partial", "rejected"):
        assert all(
            r["status"] == state for r in client.get(orders + "&status=" + state).json()["items"]
        )
    rejected = client.get(orders + "&status=rejected").json()["items"][0]
    reason = rejected["fill"]["reasons"][0]
    filtered = client.get(orders + "&reason=" + reason).json()
    assert filtered["total"] and reason in filtered["items"][0]["fill"]["reasons"]
    decisions = client.get(url + "/decisions?page_size=2").json()
    assert decisions["total"] == result["sample"]["weeks"]
    d = client.get(url + "/decisions/" + decisions["items"][0]["day"]).json()
    assert d["evidence"]["fee_digest"] == result["fee_digest"]
    assert d["factors"]
    for s, score in d["rankings"]["combined"]:
        assert Fraction(score) == sum(map(Fraction, d["factors"][s].values())) / 3


def test_no_real_bypass(client, monkeypatch, tmp_path):
    monkeypatch.setenv("ALPHAMIND_BACKTEST_INPUTS", str(tmp_path))
    request = {"market": "US", "data_class": "verified_real"}
    assert client.post(ROOT + "/demo?data_class=verified_real").status_code == 409
    assert client.post(ROOT + "/demo", json={"data_class": "verified_real"}).status_code == 409
    assert client.post(ROOT + "/demo", json={"path": "x"}).status_code == 422
    assert client.post(ROOT + "/replay", json=request).status_code == 409
    request.update(snapshots=[{"id": 1, "snapshot_digest": "a" * 64}], fee_digest="b" * 64)
    assert client.post(ROOT + "/replay", json=request).status_code == 409
    for key in ("eligible_for_real_experiment", "fees", "audit", "path"):
        assert client.post(ROOT + "/replay", json={**request, key: True}).status_code == 422
    assert client.get(ROOT).json()["total"] == 0


def test_gate_binds_scope_and_freeze():
    request = Replay(
        market="US", snapshots=[Reference(id=1, snapshot_digest="a" * 64)], fee_digest="b" * 64
    )
    grants = [
        {
            "kind": k,
            "market": "US",
            "source_key": "local-test",
            "data_class": "verified_real",
            "can_validate": True,
            "can_display": True,
            "can_derive": True,
            "can_retain": True,
            "evidence_id": "test",
        }
        for k in (*FEEDS, "fee")
    ]
    coverage = [
        {
            "market": "US",
            "year": y,
            "stratum": s,
            "kind": g["kind"],
            "control_id": "test",
            "permissions": [g],
            "expected": 1,
            "actual": 1,
            "valid": 1,
        }
        for y in range(2019, 2026)
        for s in ("listed", "delisted")
        for g in grants
    ]
    report = {
        "eligible_for_real_experiment": True,
        "blocking_reasons": [],
        "verified_real_batches": 6,
        "batch_refs": ["local-test:1:test"],
        "permissions": grants,
        "coverage": coverage,
        "fee_digest": "b" * 64,
        "snapshot_digest": "a" * 64,
    }
    check(report, request)
    for field, value in [
        ("eligible_for_real_experiment", 1),
        ("blocking_reasons", ["missing_fee"]),
        ("coverage", coverage[:-1]),
        ("batch_refs", []),
        ("fee_digest", "a" * 64),
        ("snapshot_digest", "b" * 64),
        ("permissions", grants[:-1]),
    ]:
        with pytest.raises(Blocked):
            check({**report, field: value}, request)
    grants[0]["market"] = "HK"
    with pytest.raises(Blocked):
        check(report, request)
    grants[0].update(market="US", can_retain=False)
    with pytest.raises(SourceError):
        check(report, request)


def test_replay_frozen_references(db, client, monkeypatch, tmp_path):
    """用四日虚构台账验证接缝。仅替换全窗覆盖计数，不替换权限、快照、费表或引擎。"""
    from datetime import UTC, datetime

    from alphamind.domain.history import query
    from alphamind.domain.history.ingest import import_local
    from alphamind.sources import audit as source
    from tests.test_m15_sources import fixture

    files = fixture(tmp_path)
    import_local(db, files["ledger"])
    fees, controls = tmp_path / "fees.json", tmp_path / "controls.json"
    files["fees"].rename(fees)
    files["controls"].rename(controls)
    monkeypatch.setenv("ALPHAMIND_BACKTEST_INPUTS", str(tmp_path))
    refs = []
    for d in (13, 14, 15, 18):
        key = query.freeze(
            db, "verified_real", "US", date(2024, 3, d), datetime(2024, 3, d, 22, tzinfo=UTC)
        )
        refs.append({"id": key, "snapshot_digest": query.read_snapshot(db, key)["snapshot_digest"]})
    real_audit = source.audit(db=db, snapshot_id=key, fees=fees, controls=controls)
    payload = {"market": "US", "snapshots": refs, "fee_digest": real_audit["fee_digest"]}
    assert client.post(ROOT + "/replay", json=payload).status_code == 409

    def simulated_counts(market, rows, fees, controls, grants, reasons, previous):
        return [{**r, "year": y} for y in range(2019, 2026) for r in real_audit["coverage"]]

    monkeypatch.setattr(source, "measure", simulated_counts)
    for changed in [refs[1:], refs[::-1], [{**refs[0], "snapshot_digest": "e" * 64}, *refs[1:]]]:
        assert (
            client.post(ROOT + "/replay", json={**payload, "snapshots": changed}).status_code == 409
        )
    assert (
        client.post(ROOT + "/replay", json={**payload, "fee_digest": "e" * 64}).status_code == 409
    )
    assert client.get(ROOT).json()["total"] == 0
    result = client.post(ROOT + "/replay", json=payload)
    assert result.status_code == 200
    summary = result.json()
    assert summary["data_class"] == "verified_real" and not summary["is_valid"]
    assert summary["audit"]["fee_digest"] == payload["fee_digest"]
    assert client.get(ROOT + "?data_class=synthetic").json()["total"] == 0
    detail = client.get(ROOT + f"/{summary['id']}/decisions/2024-03-15").json()
    assert detail["evidence"]["snapshot"] == summary["snapshots"][2]
