"""仅执行内置的离线替身进程。"""

import asyncio
import secrets
import tempfile
from uuid import uuid4

from fastapi.testclient import TestClient

from alphamind.llm import runner
from alphamind.llm.adapters.cli_runner import Job


def job(model="fixture-light"):
    return Job(
        request_id=uuid4(),
        runtime_key="demo",
        engine="fixture",
        model=model,
        action="invoke",
        text="合成证据",
    )


def test_isolator_required(monkeypatch, tmp_path):
    monkeypatch.setenv("ALPHAMIND_CLI_ENGINE", "fixture")
    monkeypatch.setattr(runner, "SETPRIV", str(tmp_path / "missing"))
    assert asyncio.run(runner.run(job())) == {"failure": "unavailable"}
    assert not runner._active


def test_runner_boundary(monkeypatch):
    # 主机只测离线替身协议和生命周期，容器内另测完整的内核隔离路径。
    monkeypatch.setattr(runner, "sandbox", lambda folder: [])
    monkeypatch.setenv("ALPHAMIND_CLI_ENGINE", "fixture")
    value = secrets.token_urlsafe()
    monkeypatch.setenv("ALPHAMIND_RUNNER_TOKEN", value)
    request = job().model_dump(mode="json")
    with TestClient(runner.app) as client:
        assert client.post("/jobs", json=request).status_code == 403
        client.headers["Authorization"] = "Bearer " + value
        for data in [
            {"engine": "shell"},
            {"command": value},
            {"tools": True},
            {"model": "-x"},
            {"runtime_key": "../x"},
        ]:
            reply = client.post("/jobs", json=request | data)
            assert reply.status_code == 422 and value not in reply.text
        assert client.post("/jobs", json=request | {"engine": "claude"}).json() == {
            "failure": "unavailable"
        }
        assert client.post("/jobs", json=request | {"action": "probe"}).json()["models"] == [
            "fixture-light",
            "fixture-deep",
        ]
        assert client.post("/jobs", json=request).json() == {"output": "合成研究摘要/fixture-light"}


def test_process_lifetime(monkeypatch, tmp_path):
    monkeypatch.setattr(runner, "sandbox", lambda folder: [])
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setenv("ALPHAMIND_CLI_ENGINE", "fixture")
    monkeypatch.setenv("ALPHAMIND_DB_PASSWORD", secrets.token_hex())
    monkeypatch.setenv("MODEL_DEMO", secrets.token_hex())
    monkeypatch.setattr(runner, "TIMEOUT", 0.4)
    processes = []
    spawn = asyncio.create_subprocess_exec

    async def capture(*args, **kwargs):
        proc = await spawn(*args, **kwargs)
        processes.append(proc)
        return proc

    monkeypatch.setattr(asyncio, "create_subprocess_exec", capture)

    async def verify():
        slow = job("fixture-slow")
        assert await runner.run(slow) == {"failure": "timeout"}
        pending = asyncio.create_task(runner.run(slow))
        await asyncio.sleep(0.05)
        assert await runner.run(job()) == {"failure": "rate_limited"}
        assert await runner.cancel(uuid4()) == {"cancelled": False}
        assert await runner.cancel(slow.request_id) == {"cancelled": True}
        assert await pending == {"failure": "cancelled"}
        assert await runner.run(job()) == {"output": "合成研究摘要/fixture-light"}

    asyncio.run(verify())
    assert len(processes) == 3 and all(p.returncode is not None for p in processes)
    assert not list(tmp_path.iterdir()) and not runner._active


def test_native_command_only(monkeypatch, tmp_path):
    # 仅核验固定参数和凭据映射，不启动原生进程。
    monkeypatch.setenv("ALPHAMIND_CLI_ENGINE", "claude")
    monkeypatch.setattr(runner, "AUTH_DIR", tmp_path)
    binary = tmp_path / "dummy"
    binary.touch()
    monkeypatch.setattr(runner, "BINARY", str(binary))
    for name in ["one", "two"]:
        value = secrets.token_hex()
        (tmp_path / name).write_text(value)
        env = {}
        request = job().model_copy(update={"runtime_key": name, "engine": "claude"})
        argv = runner.command(request, env)
        assert argv[0] == str(binary) and env["ANTHROPIC_API_KEY"] == value
        assert (
            argv[argv.index("--tools") + 1] == ""
            and argv[argv.index("--disallowedTools") + 1] == "*"
        )
        assert (
            "--bare" in argv
            and "--strict-mcp-config" in argv
            and "--no-session-persistence" in argv
        )
        assert value not in argv and request.text not in argv
