"""在隔离事务内覆盖旧库、无损往返和拒绝有损降级。"""

import secrets
from uuid import uuid4

import pytest
from alembic.config import Config
from sqlalchemy import text

from alembic import command
from alphamind.llm import service
from alphamind.llm.contracts import Route, Runtime
from alphamind.llm.router import register, switch

ROOT = "/api/v1/models"
TASK = "industry_analysis"
MODELS = {"light_model_id": "light", "reasoning_model_id": "deep"}


@pytest.fixture
def migration(db):
    cfg = Config("alembic.ini")
    cfg.attributes["connection"] = db.connection()
    return cfg


def test_legacy_upgrade_and_roundtrip(migration, db, client):
    command.downgrade(migration, "0001")
    db.execute(
        text("""
        INSERT INTO model_runtimes
            (runtime_key, display_name, runtime_type, credential_configured, light_model_id,
             reasoning_model_id, catalog_models_json, is_global_default, is_enabled, config_version)
        VALUES ('legacy', '模拟', 'mock_local', false, 'light', 'deep', '[]', true, true, 7)
    """)
    )
    log_id = db.scalar(
        text("""
        INSERT INTO model_invocation_logs
            (task_type, research_run_ref, runtime_id, runtime_key_snapshot, runtime_type_snapshot,
             model_tier, resolved_model_id, runtime_config_version, route_config_version, status,
             latency_ms, prompt_tokens, completion_tokens)
        SELECT 'industry_analysis', 'legacy', id, runtime_key, runtime_type,
               'reasoning', 'deep', 7, 0, 'unavailable', 0, 0, 0 FROM model_runtimes
        RETURNING id
    """)
    )
    command.upgrade(migration, "head")
    command.downgrade(migration, "0001")
    command.upgrade(migration, "head")
    command.check(migration)
    assert client.get(f"{ROOT}/runtimes").json()[0]["config_version"] == 7
    log = client.get(f"{ROOT}/logs").json()[0]
    assert log["id"] == log_id and log["request_id"] is None
    assert client.post(f"{ROOT}/retry/{TASK}/{log_id}").status_code == 409


def test_request_and_evidence_survive_refused_downgrade(migration, db, client):
    register(db, Runtime(runtime_key="local", is_global_default=True, **MODELS))
    register(
        db,
        Runtime(
            runtime_key="remote",
            runtime_type="openai_http",
            base_url="https://models.example/v1",
            **MODELS,
        ),
    )
    switch(db, TASK, Route(runtime_key="remote"))
    request_id = uuid4()
    evidence = "模拟的行业证据"
    failed = service.invoke(db, TASK, evidence=evidence, request_id=request_id)
    assert failed.status == "unavailable" and failed.signal is None
    switch(db, TASK, Route(runtime_key="local"))

    def check_replay():
        retry = client.post(f"{ROOT}/retry/{TASK}/{failed.invocation_id}")
        reuse = client.post(
            f"{ROOT}/invoke/{TASK}", json={}, headers={"X-Request-ID": str(request_id)}
        )
        assert (retry.status_code, reuse.status_code) == (409, 409)
        (log,) = client.get(f"{ROOT}/logs").json()
        assert log["request_id"] == str(request_id) and log["requires_evidence"]
        return log

    before = check_replay()
    with pytest.raises(RuntimeError, match="拒绝有损降级"):
        command.downgrade(migration, "0001")
    command.upgrade(migration, "head")
    command.check(migration)
    assert check_replay() == before
    retry = service.invoke(db, TASK, evidence=evidence, retry_of=failed.invocation_id)
    assert retry.status == "succeeded" and retry.runtime_key == "local"


@pytest.mark.parametrize("transport", ["openai_http", "cli_runner"])
def test_refuse_credential_or_engine_loss(migration, db, monkeypatch, transport):
    monkeypatch.setenv("ALPHAMIND_MODEL_KEY", secrets.token_hex(32))
    settings = (
        {"api_key": secrets.token_hex(), "base_url": "https://models.example/v1"}
        if transport == "openai_http"
        else {"cli_engine": "fixture"}
    )
    row = register(db, Runtime(runtime_key="demo", runtime_type=transport, **MODELS, **settings))
    before = (row.config_version, row.encrypted_key, row.cli_engine)
    with pytest.raises(RuntimeError, match="拒绝有损降级"):
        command.downgrade(migration, "0001")
    db.refresh(row)
    assert (row.config_version, row.encrypted_key, row.cli_engine) == before
