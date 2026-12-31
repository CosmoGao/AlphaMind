import secrets
import socket
from ipaddress import ip_address

import pytest
from sqlalchemy import select

from alphamind.db.models import InvocationLog, ModelRuntime
from alphamind.llm import service
from alphamind.llm.adapters.http_openai import validate_endpoint, validate_resolved
from alphamind.llm.adapters.mock_runtime import MockRuntime
from alphamind.llm.contracts import Runtime, Simulation
from alphamind.llm.router import register

API = "/api/v1/models"


def spec(key):
    return {
        "runtime_key": key,
        "light_model_id": key + "-light",
        "reasoning_model_id": key + "-deep",
    }


def test_contract(client):
    a, b = "mock-runtime-a", "mock-runtime-b"
    for key in (a, b):
        config = dict(**spec(key), is_global_default=key == a)
        assert client.put(API + "/runtimes", json=config).json()["config_version"] == 1
        assert client.post(API + f"/runtimes/{key}/probe").json() == {
            "connected": True,
            "models": [key + "-light", key + "-deep"],
            "manual_supported": True,
        }
    stock = "stock_analysis"
    industry = "industry_analysis"

    def route(task, **kwargs):
        return client.put(API + "/routes/" + task, json=kwargs)

    def invoke(task, **kwargs):
        return client.post(API + "/invoke/" + task, json=kwargs).json()

    assert invoke("filing_extraction")["model_id"] == a + "-light"
    assert invoke("post_mortem_review")["model_id"] == a + "-deep"
    assert route(stock, runtime_key=b).status_code == 200
    assert route(industry, model_tier="reasoning").status_code == 200
    assert route(industry, model_id_override=" ").status_code == 422
    first = invoke(industry)
    control = invoke(stock)
    assert first["model_id"] == a + "-deep" and control["model_id"] == b + "-light"
    assert first["status"] == control["status"] == "succeeded"
    assert route(industry, runtime_key=b, model_id_override="custom/one").is_success
    second = invoke(industry)
    repeat = invoke(stock)
    assert second["runtime_key"] == b and second["model_id"] == "custom/one"
    assert second["route_version"] == first["route_version"] + 1 and second["runtime_version"] == 1
    for field in control:
        if field != "invocation_id":
            assert control[field] == repeat[field]
    logs = {row["id"]: row for row in client.get(API + "/logs").json()}
    for row in (first, second, control, repeat):
        log = logs[row["invocation_id"]]
        assert log["runtime_key_snapshot"] == row["runtime_key"]
        assert log["resolved_model_id"] == row["model_id"]
        assert log["runtime_config_version"] == row["runtime_version"]
        assert log["route_config_version"] == row["route_version"]
    assert (
        client.put(API + "/runtimes", json=dict(**spec(b), is_enabled=False)).json()[
            "config_version"
        ]
        == 2
    )
    assert invoke(stock)["status"] == "unavailable"


@pytest.mark.parametrize("failure", ["rate_limited", "unavailable", "timeout"])
def test_retry_lineage(client, failure):
    for key in ["demo-a", "demo-b"]:
        client.put(API + "/runtimes", json=dict(**spec(key), is_global_default=key == "demo-a"))
    task = "industry_analysis"
    client.post("/api/v1/snapshots/seed")
    snapshot = client.post(
        "/api/v1/snapshots/freeze", json={"market": "US", "cutoff": "2025-04-05T00:00:00Z"}
    ).json()
    failed = client.post(
        API + "/invoke/" + task,
        json={"snapshot_id": snapshot["id"], "fault": failure, "delay_ms": 5},
    ).json()
    assert failed["status"] == failure and failed["retryable"] and failed["output"] is None
    assert failed["signal"] is None and failed["signal_emitted"] is False
    previous = failed["invocation_id"]
    assert client.post(API + f"/retry/stock_analysis/{previous}").status_code == 409
    client.put(API + "/routes/" + task, json={"runtime_key": "demo-b"})
    retry = client.post(API + f"/retry/{task}/{previous}").json()
    assert retry["status"] == "succeeded" and retry["runtime_key"] == "demo-b"
    assert client.post(API + f"/retry/{task}/{retry['invocation_id']}").status_code == 409
    new, old = client.get(API + "/logs").json()
    assert new["retry_of_invocation_id"] == old["id"] == previous
    assert new["research_run_ref"] == old["research_run_ref"]
    assert new["decision_snapshot_id"] == old["decision_snapshot_id"] == snapshot["id"]
    assert old["error_code"] == failure and old["latency_ms"] >= 5


def test_untrusted_exceptions_never_returned(db, monkeypatch):
    secret = secrets.token_urlsafe()

    def fail(*args):
        raise RuntimeError(secret)

    monkeypatch.setattr(MockRuntime, "invoke", fail)
    register(db, Runtime(**spec("mock"), is_global_default=True))
    result = service.invoke(db, "filing_extraction", simulation=Simulation())
    log = db.get_one(InvocationLog, result.invocation_id)
    assert (
        log.status == "error"
        and secret not in log.error_message_sanitized + result.model_dump_json()
    )
    assert not result.signal_emitted and result.signal is None


@pytest.mark.parametrize(
    "url",
    [
        "http://api.example",
        "https://127.0.0.1",
        "https://[::1]",
        "https://2130706433",
        "https://0x7f000001",
        "https://localhost",
        "https://user@api.example/v1",
        "https://api.example?private",
        "https://api.example:81",
        "https://api.example/../",
        "https://api.example/#",
    ],
)
def test_reject_unsafe_endpoints(url):
    with pytest.raises(ValueError):
        validate_endpoint(url)


def test_resolved():
    validate_resolved(["1.1.1.1"])
    for address in ["::1", "::ffff:127.0.0.1", "127.0.0.1", str(ip_address(0xA9FEA9FE))]:
        with pytest.raises(ValueError):
            validate_resolved(["1.1.1.1", address])


def test_no_transport_or_credential_echo(client, monkeypatch, db):
    calls = []
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args: calls.append(args))
    config = dict(
        **spec("demo"),
        runtime_type="openai_http",
        is_global_default=True,
        base_url="https://api.example/v1",
    )
    secret = secrets.token_urlsafe()
    invalid = client.put(API + "/runtimes", json={**config, "credential_ref": secret})
    assert invalid.status_code == 422 and secret not in invalid.text
    ref = "env:MODEL_DEMO"
    saved = client.put(API + "/runtimes", json={**config, "credential_ref": ref})
    assert saved.json()["credential_configured"]
    assert ref not in saved.text + client.get(API + "/runtimes").text
    assert db.scalar(select(ModelRuntime.credential_ref)) == ref
    assert not client.post(API + "/runtimes/demo/probe").json()["connected"]
    assert client.post(API + "/invoke/stock_analysis", json={}).json()["status"] == "unavailable"
    client.put(
        API + "/runtimes",
        json={**spec("runner"), "is_global_default": True, "runtime_type": "cli_runner"},
    )
    assert client.post(API + "/invoke/stock_analysis", json={}).json()["status"] == "unavailable"
    assert not calls


def test_verification_preserves_custom_settings(client):
    assert client.post(API + "/verify").is_success
    assert client.post(API + "/verify").is_success
    assert client.put(
        API + "/routes/industry_analysis", json={"model_id_override": "custom"}
    ).is_success
    assert client.post(API + "/verify").status_code == 409
    assert client.post(API + "/invoke/industry_analysis", json={}).json()["model_id"] == "custom"
    config = dict(**spec("other"), is_global_default=True)
    assert client.put(API + "/runtimes", json=config).is_success
    assert client.post(API + "/verify").status_code == 409
    assert client.post(API + "/invoke/filing_extraction", json={}).json()["runtime_key"] == "other"
