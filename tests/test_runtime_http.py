"""一次性 TLS 端点，无外网、代理、供应商或固定测试口令。"""

import asyncio
import json
import secrets
import socket
import ssl
import threading
import time
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

import httpcore2
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import select

from alphamind.db.models import ModelRuntime
from alphamind.llm import service
from alphamind.llm.access import read_key
from alphamind.llm.adapters import http_openai
from alphamind.llm.contracts import Runtime
from alphamind.llm.router import register

API = "/api/v1/models"
URL = "https://models.example/v1"


def spec(key):
    return {
        "runtime_key": key,
        "display_name": "合成 " + key,
        "runtime_type": "openai_http",
        "base_url": URL,
        "light_model_id": "light",
        "reasoning_model_id": "deep",
        "is_global_default": key == "alpha",
    }


@pytest.fixture
def endpoint(monkeypatch, tmp_path):
    host = "models.example"
    seen = []
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, host)])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(datetime.now(UTC) - timedelta(minutes=1))
        .not_valid_after(datetime.now(UTC) + timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), critical=False)
        .sign(key, hashes.SHA256())
    )
    pem = serialization.Encoding.PEM
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    file = tmp_path / "ephemeral"
    file.write_bytes(
        key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        + cert.public_bytes(pem)
    )
    server_context.load_cert_chain(file)
    tls = ssl.create_default_context(cadata=cert.public_bytes(pem).decode())
    monkeypatch.setattr(httpcore2, "default_ssl_context", lambda **_: tls)

    class Fake(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            assert self.headers["Host"] == host
            secret = self.headers["Authorization"].split()[1]
            body = (
                json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.command == "POST"
                else {}
            )
            seen.append((self.path, secret, body))
            status = 200
            if self.path == "/v1/models":
                result = {"data": [{"id": "a"}, {"id": "a"}, {"id": "bad id"}, {"id": "b"}]}
            else:
                assert self.path == "/v1/chat/completions"
                model = body["model"]
                status = {"quota": 429, "down": 503, "move": 302}.get(model, 200)
                if model == "slow":
                    time.sleep(0.5)
                    return
                content = {"echo": secret, "empty": "   ", "large": "x" * 300000}.get(
                    model, "测试摘要"
                )
                result = (
                    {"choices": [{"message": {"content": content}}]}
                    if status == 200
                    else {"error": secret}
                )
            self.send_response(status)
            if status == 302:
                self.send_header("Location", "/other")
            self.end_headers()
            self.wfile.write(json.dumps(result).encode())

        do_POST = do_GET

    async def local(name):
        assert name == host
        return f"127.0.0.1:{server.server_port}"

    monkeypatch.setattr(http_openai, "destination", local)
    monkeypatch.setenv("ALPHAMIND_HTTP_TARGETS", f"alpha={URL},beta={URL}")
    monkeypatch.setenv("ALPHAMIND_MODEL_KEY", secrets.token_hex(32))
    with ThreadingHTTPServer(("127.0.0.1", 0), Fake) as server:
        server.socket = server_context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield seen
        finally:
            server.shutdown()
            thread.join()


def test_admin(client, monkeypatch):
    assert "frame-ancestors 'none'" in client.get("/admin/").headers["content-security-policy"]
    assert client.get("/admin/models.js").status_code == 200
    monkeypatch.delenv("ALPHAMIND_ADMIN_TOKEN")
    for method, path in [
        ("GET", "runtimes"),
        ("GET", "logs"),
        ("GET", "routes"),
        ("PUT", "runtimes"),
        ("POST", "verify"),
        ("POST", "runtimes/a/probe"),
        ("POST", "invoke/stock_analysis"),
        ("POST", "cancel/" + str(uuid4())),
    ]:
        assert client.request(method, API + "/" + path).status_code == 403
    monkeypatch.setenv("ALPHAMIND_ADMIN_TOKEN", secrets.token_hex(32))
    assert client.get(API + "/logs").status_code == 403
    client.headers.clear()
    assert client.get(API + "/logs").status_code == 403


def test_credentials_and_isolation(endpoint, client, db, caplog):
    a, b = secrets.token_urlsafe(), secrets.token_urlsafe()
    for key, value in [("alpha", a), ("beta", b)]:
        data = spec(key) | {"api_key": value}
        for _ in range(2):
            response = client.put(API + "/runtimes", json=data)
            assert value not in response.text and response.json()["config_version"] == 1
        assert client.post(API + f"/runtimes/{key}/probe").json()["models"] == ["a", "b"]
        assert endpoint[-1][1] == value
        assert client.put(API + "/runtimes", json=spec(key)).json()["catalog"] == ["a", "b"]
    row = db.scalar(select(ModelRuntime).filter_by(runtime_key="alpha"))
    assert read_key(row) == a and a.encode() not in row.encrypted_key
    assert (
        client.put(
            API + "/runtimes", json=spec("alpha") | {"base_url": "https://other.example"}
        ).status_code
        == 409
    )
    assert (
        client.put(API + "/runtimes", json=spec("alpha") | {"expected_version": 0}).status_code
        == 409
    )
    assert client.put(API + "/routes/stock_analysis", json={"runtime_key": "alpha"}).is_success
    task = "industry_analysis"
    for key, secret in [("alpha", a), ("beta", b)]:
        assert client.put(
            API + "/routes/" + task, json={"runtime_key": key, "model_id_override": "hand"}
        ).is_success
        headers = {"X-Request-ID": str(uuid4())}
        result = client.post(API + "/invoke/" + task, json={}, headers=headers).json()
        assert result["output"] == "测试摘要" and result["runtime_key"] == key
        assert endpoint[-1][1] == secret and endpoint[-1][2]["model"] == "hand"
        size = len(endpoint)
        assert client.post(API + "/invoke/" + task, json={}, headers=headers).status_code == 409
        assert len(endpoint) == size
        assert client.post(API + "/invoke/stock_analysis", json={}).json()["runtime_key"] == "alpha"
        assert endpoint[-1][1] == a
    for key in (a, b):
        assert (
            key
            not in client.get(API + "/logs").text + client.get(API + "/runtimes").text + caplog.text
        )
    assert not client.put(API + "/runtimes", json=spec("alpha") | {"clear_key": True}).json()[
        "credential_configured"
    ]


def test_failures(endpoint, client, monkeypatch, caplog):
    secret = secrets.token_urlsafe()
    monkeypatch.setattr(http_openai, "_TIMEOUT", 0.25)
    assert client.put(API + "/runtimes", json=spec("alpha") | {"api_key": secret}).is_success
    for model, status in [
        ("quota", "rate_limited"),
        ("down", "unavailable"),
        ("move", "unavailable"),
        ("large", "error"),
        ("empty", "error"),
        ("echo", "error"),
        ("slow", "timeout"),
    ]:
        client.put(API + "/routes/stock_analysis", json={"model_id_override": model})
        result = client.post(API + "/invoke/stock_analysis", json={}).json()
        assert result["status"] == status
        assert not result["signal_emitted"] and result["output"] is None
    assert len(endpoint) == 7
    assert secret not in client.get(API + "/logs").text + caplog.text
    assert client.post("/api/v1/snapshots/verify").is_success


def test_dns_pin(monkeypatch):
    def resolve(*args):
        return [(0, 0, 0, "", (ip, 443)) for ip in addresses]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    addresses = ["1.1.1.1"]
    assert asyncio.run(http_openai.destination("models.example")) == "1.1.1.1"
    addresses.append("127.0.0.1")
    with pytest.raises(ValueError):
        asyncio.run(http_openai.destination("models.example"))


def test_research_retry(db):
    register(db, Runtime(**spec("alpha"), is_enabled=False))
    task = "stock_analysis"
    old = service.invoke(db, task, evidence="合成证据")
    with pytest.raises(ValueError):
        service.invoke(db, task, retry_of=old.invocation_id, evidence="别的输入")
    new = service.invoke(db, task, retry_of=old.invocation_id, evidence="合成证据")
    assert new.status == "unavailable"
    with pytest.raises(ValueError):
        service.invoke(db, task, retry_of=old.invocation_id, evidence="合成证据")


def test_request_in_flight(pg):
    from sqlalchemy.orm import Session

    request_id = uuid4()
    with Session(pg) as first, Session(pg) as second:
        service.claim(first, request_id, None)
        with pytest.raises(ValueError):
            service.claim(second, request_id, None)
        first.rollback()
        service.claim(second, request_id, None)


def test_credential_permission_and_rotation(client, monkeypatch, endpoint):
    value = secrets.token_hex(24)
    spec_a = spec("alpha")
    monkeypatch.delenv("ALPHAMIND_MODEL_KEY")
    assert client.put(API + "/runtimes", json=spec_a | {"api_key": value}).status_code == 409
    assert client.get(API + "/runtimes").json() == []
    monkeypatch.setenv("ALPHAMIND_MODEL_KEY", secrets.token_hex(32))
    monkeypatch.setenv("ALPHAMIND_HTTP_TARGETS", f"beta={URL}")
    assert client.put(API + "/runtimes", json=spec_a | {"api_key": value}).is_success
    assert not client.post(API + "/runtimes/alpha/probe").json()["connected"]
    monkeypatch.setenv("ALPHAMIND_HTTP_TARGETS", f"alpha={URL}")
    monkeypatch.setenv("ALPHAMIND_MODEL_KEY", secrets.token_hex(32))
    assert not client.post(API + "/runtimes/alpha/probe").json()["connected"]
    assert not endpoint
    fresh = secrets.token_hex(24)
    assert (
        client.put(API + "/runtimes", json=spec_a | {"api_key": fresh}).json()["config_version"]
        == 2
    )
    assert client.post(API + "/runtimes/alpha/probe").json()["connected"]
    assert endpoint[-1][1] == fresh
    response = client.put(API + "/runtimes", json=spec_a | {"api_key": fresh, "clear_key": True})
    assert response.status_code == 422 and fresh not in response.text
