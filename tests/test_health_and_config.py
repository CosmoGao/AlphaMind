import logging
import secrets

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError

from alphamind.api.routes import health
from alphamind.config import SecretRedactor, Settings


def test_probes(client):
    assert client.get("/healthz").json() == {"alive": True}
    assert client.get("/readyz").json() == {
        "ready": True,
        "reason": "ok",
        "actual": ["0002"],
        "expected": "0002",
    }
    assert client.get("/").json()["synthetic_only"]
    assert client.get("/docs").is_success
    assert "/api/v1/models/verify" in client.get("/openapi.json").json()["paths"]


@pytest.mark.parametrize("mode", ["invalid_config", "database_unavailable", "schema_mismatch"])
def test_not_ready(client, monkeypatch, mode):
    def broken():
        if mode == "invalid_config":
            Settings(_env_file=None, db_password="short")
        raise OperationalError(None, None, Exception("private"))

    if mode == "schema_mismatch":
        monkeypatch.setattr(health.MigrationContext, "get_current_heads", lambda _: ("older",))
    else:
        monkeypatch.setattr(health, "engine", broken)
    reply = client.get("/readyz")
    assert reply.status_code == 503 and reply.json()["reason"] == mode
    assert "private" not in reply.text
    assert client.get("/healthz").status_code == 200


def test_secret_protection():
    secret = secrets.token_hex(24)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, db_password="replace-me")
    settings = Settings(_env_file=None, db_password=secret)
    assert secret not in repr(settings) + str(settings.url())
    record = logging.makeLogRecord(
        {"msg": "Authorization: Bearer %s api_key=%s password=%s", "args": (secret, secret, secret)}
    )
    SecretRedactor().filter(record)
    assert secret not in record.getMessage()
