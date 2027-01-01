"""以冻结视图为唯一输入，覆盖三地、跨期、重做、审计、模型隔离及迁移。"""

from datetime import date
from uuid import uuid4

import pytest
from alembic.config import Config
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from alembic import command
from alphamind.db.models import InvocationLog
from alphamind.domain.history import demo, query
from alphamind.domain.history.ingest import import_local
from alphamind.domain.research import service
from alphamind.domain.research.metrics import calculate
from alphamind.llm.adapters.mock_runtime import MockRuntime
from alphamind.llm.contracts import GatewayError, Route, Runtime
from alphamind.llm.router import register, switch
from alphamind.sources.contracts import instant
from tests.test_history import local_files, main_item

ROOT = "/api/v1/history/research"


def subject(db, market="HK", day=15, cutoff="2024-04-02T05:30", dataset="synthetic"):
    identifier = query.freeze(
        db, dataset, market, date(2024, 3, day), query.parse_cutoff(market, cutoff)
    )
    return {"snapshot_id": identifier, "security_id": f"SYN-LISTING-{market}"}


def create(client, params):
    response = client.post(ROOT, json=params)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def metrics(card):
    return {m["code"]: m for section in card["sections"].values() for m in section["metrics"]}


def values(card):
    return {key: m["value"] for key, m in metrics(card).items()}


@pytest.mark.parametrize("market", demo.MARKETS)
def test_same_snapshot_revisions_and_scope(client, db, market):
    demo.seed_history(db)
    params = subject(db, market)
    assert client.get(ROOT, params=params).json() == []
    first = create(client, params)
    assert first["signal"] is None and not first["signal_emitted"] and not first["explanations"]
    assert first["issuer_id"] == "SYN-ISSUER" and first["market"] == market
    assert first["data_class"] == "synthetic" and first["version"] == 1
    assert set(first["sections"]) == {"industry", "stock", "fundamentals"}
    assert values(first)["sector"] == "制造 · SYN-v1"
    assert (
        values(first).items()
        >= {
            "members": "2",
            "coverage": "100",
            "breadth": "100",
            "peers": "1",
            "peer_median": "82",
            "peer_difference": "41.50",
            "revenue": "123.50",
            "net_income": "12",
            "operating_cash_flow": "9",
            "assets": "140",
            "liabilities": "60",
            "debt_ratio": "42.857143",
            "margin": "9.716599",
            "cash_margin": "7.287449",
            "dividend_yield": "1",
            "pe": None,
            "close": "2.5",
            "volume": "100",
            "trend": "400",
            "volatility": "35.355339",
        }.items()
    )
    for section in first["sections"].values():
        assert all(section[k] for k in ("inference", "counter", "invalid_if"))
        for m in section["metrics"]:
            assert m["formula"]
            assert m["gap"] if m["value"] is None else m["record_ids"]
            for rid in m["record_ids"]:
                r = first["evidence"][str(rid)]
                assert r["id"] == rid and r["market"] == market
                assert r["evidence_id"] and r["record_hash"] and r["source_key"] == "synthetic"
                assert (
                    instant(r["published_at"])
                    <= instant(r["available_at"])
                    <= instant(first["cutoff"])
                )
    demo.seed_history(db, "later")
    after = create(client, subject(db, market))
    assert values(after)["close"] == "2.7" and values(after)["revenue"] == "120"
    assert (
        after["supersedes_id"] == first["id"] and after["result_digest"] != first["result_digest"]
    )
    repeat = create(client, params)
    assert repeat["version"] == 3 and repeat["supersedes_id"] == after["id"]
    assert (
        repeat["sections"] == first["sections"]
        and repeat["result_digest"] == first["result_digest"]
    )
    assert client.get(f"{ROOT}/{first['id']}").json() == first
    assert [x["version"] for x in client.get(ROOT, params=params).json()] == [3, 2, 1]
    early = create(client, subject(db, market, cutoff="2024-04-01T21:29:59.999999Z"))
    assert early["sections"] == first["sections"]
    assert all(r["revision_no"] == 1 for r in early["evidence"].values())
    prior = create(client, subject(db, market, day=13))
    assert values(prior)["sector"] == "材料 · SYN-v1"
    assert values(prior)["trend"] is values(prior)["volatility"] is values(prior)["breadth"] is None
    assert prior["ticker"] == "FORMER"
    assert client.get(ROOT, params=subject(db, "US" if market == "HK" else "HK")).json() == []


def test_gaps_auth_and_input(db, client):
    demo.seed_history(db)
    params = subject(db)
    old = create(client, params | {"security_id": "SYN-OLD-HK"})
    assert "停牌" in metrics(old)["close"]["gap"]
    assert all(
        values(old)[key] is None for key in ("sector", "members", "volume", "margin", "peers")
    )
    for field in ("price", "cutoff", "model", "snapshot_digest"):
        assert client.post(ROOT, json=params | {field: "extra"}).status_code == 422
    assert client.post(ROOT, json=params | {"security_id": "SYN-LISTING-US"}).status_code == 409
    assert client.get(ROOT + "/2147483647").status_code == 409
    assert client.post(ROOT, json=params | {"snapshot_id": 2147483647}).status_code == 409
    client.headers.clear()
    for path, method in (("", "get"), ("", "post"), ("/1", "get"), ("/1/explain/stock", "post")):
        assert client.request(method, ROOT + path).status_code == 403


def test_metrics_stop_at_incomparable_records(db):
    demo.seed_history(db)
    view = query.read_snapshot(db, subject(db)["snapshot_id"])
    item = main_item(view)
    facts = {f["metric_code"]: f for f in item["facts"]}
    facts["assets"]["value"] = "0"
    facts["revenue"]["value"] = "-1"
    facts["operating_cash_flow"]["currency"] = "USD"
    item["facts"].append(facts["net_income"] | {"period_start": "2023-10-01", "value": "33"})
    item["actions"][0]["currency"] = "USD"
    item["bar"].update(volume=2**63 - 1, volume_text=str(2**63 - 1))
    view["sessions"].pop(1)
    peer = next(i for i in view["items"] if i["ticker"] == "PEER")
    peer["facts"][0]["currency"] = "USD"
    card = calculate(view, item)
    assert values(card)["net_income"] == "12" and values(card)["observations"] == "1"
    assert values(card)["volume"] == "9223372036854775807"
    for code in ("debt_ratio", "cash_margin", "margin", "dividend_yield", "peer_median", "trend"):
        assert metrics(card)[code]["gap"] and values(card)[code] is None
    peer["industry"]["taxonomy"] = "different"
    item["actions"][0].update(currency="HKD", ex_date="2024-03-15")
    item["facts"].append(
        facts["net_income"] | {"period_end": "2024-03-01", "period_start": "2024-01-01"}
    )
    other = calculate(view, item)
    assert values(other)["members"] == "1" and values(other)["revenue"] is None
    assert "同日" in metrics(other)["dividend_yield"]["gap"]


def test_local_authorization_and_no_egress(db, client, tmp_path, monkeypatch):
    local_files(tmp_path)
    import_local(db, tmp_path / "ledger")
    demo.seed_history(db)
    real = subject(db, dataset="verified_real")
    card = create(client, real)
    assert card["data_class"] == "verified_real"
    assert client.get(ROOT, params=subject(db)).json() == []
    monkeypatch.setattr(service.gateway, "invoke", lambda *a, **k: pytest.fail("不得外发"))
    assert client.post(f"{ROOT}/{card['id']}/explain/industry", json={}).status_code == 409


def runtime(db, key="first", enabled=True):
    register(
        db,
        Runtime(
            runtime_key=key,
            light_model_id="light",
            reasoning_model_id="deep",
            is_enabled=enabled,
            is_global_default=key == "first",
        ),
    )


def test_independent_routes_and_missing_models(db, client):
    demo.seed_history(db)
    params = subject(db)
    first = create(client, params)
    path = f"{ROOT}/{first['id']}/explain/"
    note = client.post(path + "industry", json={}).json()["explanations"][-1]
    assert note["status"] == "unconfigured" and note["invocation_id"] is None
    runtime(db)
    runtime(db, "second")
    for key, expected in (("industry", "deep"), ("stock", "deep"), ("fundamentals", "light")):
        card = client.post(path + key, json={"previous_attempt": int(key == "industry")}).json()
        note = card["explanations"][-1]
        assert note["route"]["runtime"] == "first" and note["route"]["model"] == expected
        assert note["status"] == "succeeded" and note["metric_code"] in metrics(card)
        assert note["generated_at"] and note["explanation"] and note["route"]["input_digest"]
        assert client.post(path + key, json={}).status_code == 409
    switch(db, "industry_analysis", Route(runtime_key="second", model_id_override="another"))
    new = create(client, params)
    assert new["result_digest"] == first["result_digest"]
    path = f"{ROOT}/{new['id']}/explain/"
    industry = client.post(path + "industry", json={}).json()["explanations"][-1]
    stock = client.post(path + "stock", json={}).json()["explanations"][-1]
    assert industry["route"]["runtime"] == "second" and industry["route"]["model"] == "another"
    assert stock["route"] == card["explanations"][2]["route"]
    runtime(db, "second", False)
    runtime(db, "first", False)
    again = create(client, params)
    assert again["sections"] == first["sections"]
    failed = client.post(f"{ROOT}/{again['id']}/explain/industry", json={}).json()
    assert failed["explanations"][-1]["status"] == "unavailable" and not failed["signal_emitted"]
    assert client.get(f"{ROOT}/{first['id']}").json() == card


@pytest.mark.parametrize(
    "fault", ["rate_limited", "timeout", "unavailable", "empty", "future", "error"]
)
def test_unsupported_text_and_retry(db, client, monkeypatch, fault):
    demo.seed_history(db)
    runtime(db)
    card = create(client, subject(db))
    path = f"{ROOT}/{card['id']}/explain/industry"

    def failing(*args):
        if fault == "future":
            return "未来消息，买入"
        if fault == "empty":
            return " "
        raise GatewayError(fault)

    request_id = {"X-Request-ID": str(uuid4())}
    with monkeypatch.context() as ctx:
        ctx.setattr(MockRuntime, "invoke", failing)
        failed = client.post(path, json={}, headers=request_id).json()
    note = failed["explanations"][-1]
    assert failed["sections"] == card["sections"] and not failed["signal_emitted"]
    assert failed["signal"] is None and note["explanation"] is None
    assert note["status"] == {"future": "unsupported_output", "empty": "error"}.get(fault, fault)
    assert "未来消息" not in str(failed)
    log = db.get(InvocationLog, note["invocation_id"])
    assert log.decision_snapshot_id == card["snapshot_id"] and log.input_digest
    runtime(db, "second")
    switch(db, "industry_analysis", Route(runtime_key="second"))
    assert client.post(path, json={"previous_attempt": 1}, headers=request_id).status_code == 409
    response = client.post(path, json={"previous_attempt": 1})
    if note["retryable"]:
        retry = response.json()["explanations"][-1]
        assert retry["status"] == "succeeded" and retry["route"]["runtime"] == "second"
        assert (
            retry["route"]["retry_of"] == log.id
            and retry["route"]["input_digest"] == log.input_digest
        )
    else:
        assert response.status_code == 409


def test_migration(db):
    cfg = Config("alembic.ini")
    cfg.attributes["connection"] = db.connection()
    command.downgrade(cfg, "0003")
    demo.seed_history(db)
    args = subject(db)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "0003")
    command.upgrade(cfg, "head")
    command.check(cfg)
    card = service.generate(db, **args)
    runtime(db)
    result = service.explain(db, card["id"], "industry", uuid4(), 0)
    for table in ("research_cards", "research_explanations"):
        for stmt in ("UPDATE {} SET id=id", "DELETE FROM {}", "TRUNCATE {}"):
            with pytest.raises(DBAPIError), db.begin_nested():
                db.execute(text(stmt.format(table)))
    with pytest.raises(RuntimeError, match="拒绝有损降级"):
        command.downgrade(cfg, "0003")
    command.check(cfg)
    assert service.read(db, card["id"]) == result
    assert db.scalar(select(InvocationLog.decision_snapshot_id)) == args["snapshot_id"]


def test_growth_breadth_periods_and_issuer_deduplication(db):
    demo.seed_history(db)
    view = query.read_snapshot(db, subject(db)["snapshot_id"])
    item = main_item(view)
    peer = next(i for i in view["items"] if i["ticker"] == "PEER")
    for issuer in (item, peer):
        revenue = next(f for f in issuer["facts"] if f["metric_code"] == "revenue")
        issuer["facts"].append(
            revenue
            | {
                "period_start": "2022-01-01",
                "period_end": "2022-12-31",
                "value": "100",
                "id": revenue["id"] + 1000,
            }
        )
    view["items"].append(peer | {"security_id": "other-share-class"})
    card = values(calculate(view, item))
    assert card["members"] == "3" and card["peers"] == "1"
    assert card["growth_breadth"] == "50"
    peer["facts"][-1]["period_start"] = "2022-02-01"
    assert values(calculate(view, item))["growth_breadth"] is None


def test_retry_after_default_removed(db, client):
    demo.seed_history(db)
    runtime(db, enabled=False)
    card = create(client, subject(db))
    path = f"{ROOT}/{card['id']}/explain/stock"
    failed = client.post(path, json={}).json()["explanations"][-1]
    register(db, Runtime(runtime_key="first", light_model_id="light", reasoning_model_id="deep"))
    missing = client.post(path, json={"previous_attempt": 1}).json()["explanations"][-1]
    assert missing["status"] == "unconfigured" and missing["invocation_id"] is None
    runtime(db)
    retry = client.post(path, json={"previous_attempt": 2}).json()["explanations"][-1]
    assert retry["status"] == "succeeded" and retry["route"]["retry_of"] == failed["invocation_id"]
