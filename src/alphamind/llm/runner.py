"""仅供独立容器启动。单工作进程、一个执行槽，探针和推理共用。"""

import asyncio
import json
import os
import signal
import sys
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import TypeAdapter

from .access import authorized
from .adapters.cli_runner import Job
from .contracts import GatewayError, ModelId

TIMEOUT = 60
MAX_OUTPUT = 65536
AUTH_DIR = Path("/auth")
SETPRIV = "/usr/bin/setpriv"
FIXTURE = Path(__file__).with_name("runner_fixture.py")
BINARY = "/usr/local/bin/claude"


def check(authorization: Annotated[str | None, Header()] = None) -> None:
    scheme, _, value = (authorization or "").partition(" ")
    if scheme != "Bearer" or not authorized("RUNNER_TOKEN", value):
        raise HTTPException(403)


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, dependencies=[Depends(check)])
_active: dict[UUID, asyncio.Event] = {}


@app.exception_handler(RequestValidationError)
async def invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse({"failure": "error"}, 422)


def command(job: Job, env: dict[str, str]) -> list[str]:
    if job.engine != os.getenv("ALPHAMIND_CLI_ENGINE"):
        raise GatewayError("unavailable")
    if job.engine == "fixture":
        return [sys.executable, "-I", str(FIXTURE), job.model]
    key = AUTH_DIR / job.runtime_key
    if not key.is_file() or key.is_symlink():
        raise GatewayError("unavailable")
    value = key.read_text().strip()
    if not value or not Path(BINARY).is_file():
        raise GatewayError("unavailable")
    env["ANTHROPIC_API_KEY"] = value
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    return [
        BINARY,
        "--bare",
        "-p",
        "--tools",
        "",
        "--disallowedTools",
        "*",
        "--strict-mcp-config",
        "--mcp-config",
        '{"mcpServers":{}}',
        "--no-session-persistence",
        "--max-turns",
        "1",
        "--output-format",
        "json",
        "--model",
        job.model,
    ]


def sandbox(folder: str) -> list[str]:
    # 由内核限制子进程及其后代。凭据卷、父进程文件和其他任务目录均不放行。
    # 只有受信任的 Runner 选择并读取密钥，隔离器缺失或规则加载失败时不重试。
    return [
        SETPRIV,
        "--no-new-privs",
        "--landlock-access",
        "fs:read-file,read-dir,execute",
        "--landlock-rule",
        "path-beneath:read-file,read-dir,execute:/usr",
        "--landlock-rule",
        "path-beneath:read-file,read-dir:/etc",
        "--landlock-rule",
        "path-beneath:read-file,read-dir:/dev",
        "--landlock-rule",
        f"path-beneath:read-file,read-dir:{folder}",
        "--landlock-rule",
        f"path-beneath:read-file,read-dir:{sys.prefix}",
        "--",
    ]


async def communicate(proc: asyncio.subprocess.Process, text: str) -> bytes:
    assert proc.stdin and proc.stdout
    proc.stdin.write(text.encode())
    await proc.stdin.drain()
    proc.stdin.close()
    raw = bytearray()
    while block := await proc.stdout.read(8192):
        raw.extend(block)
        if len(raw) > MAX_OUTPUT:
            raise GatewayError("error")
    if await proc.wait():
        raise GatewayError("unavailable")
    return bytes(raw)


async def execute(job: Job, stop: asyncio.Event) -> str:
    with TemporaryDirectory() as folder:
        work = Path(folder) / "work"
        home = Path(folder) / "profile"
        for directory in (work, home):
            directory.mkdir(mode=0o700)
        env = {
            "HOME": str(home),
            "TMPDIR": folder,
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "LANG": "C.UTF-8",
        }
        argv = command(job, env)
        proc = await asyncio.create_subprocess_exec(
            *sandbox(folder),
            *argv,
            close_fds=True,
            cwd=work,
            env=env,
            start_new_session=True,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        output = asyncio.create_task(communicate(proc, job.text))
        cancelled = asyncio.create_task(stop.wait())
        try:
            done, _ = await asyncio.wait(
                [cancelled, output], timeout=TIMEOUT, return_when=asyncio.FIRST_COMPLETED
            )
            if cancelled in done:
                raise GatewayError("cancelled")
            if not done:
                raise GatewayError("timeout")
            reply = json.loads(output.result())
            result = reply.get("result")
            if (
                reply.get("is_error")
                or not isinstance(result, str)
                or not result.strip()
                or ("ANTHROPIC_API_KEY" in env and env["ANTHROPIC_API_KEY"] in result)
            ):
                raise GatewayError("error")
            return result.strip()
        finally:
            with suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            for future in (output, cancelled):
                future.cancel()
            await asyncio.gather(output, cancelled, return_exceptions=True)
            # 输出越界时仍须排空管道，避免进程退出后阻塞 wait。
            if proc.stdout:
                await proc.stdout.read()
            await proc.wait()


@app.post("/jobs")
async def run(job: Job) -> dict[str, Any]:
    if _active:
        return {"failure": "rate_limited"}
    stop = _active[job.request_id] = asyncio.Event()
    try:
        text = await execute(job, stop)
        if job.action == "probe":
            if job.engine == "fixture":
                return {"models": ["fixture-light", "fixture-deep"]}
            catalog = os.getenv("ALPHAMIND_CLI_MODELS", "")
            return {
                "models": TypeAdapter(list[ModelId]).validate_python(
                    catalog.split(",") if catalog else []
                )
            }
        return {"output": text}
    except GatewayError as exc:
        return {"failure": exc.code}
    except Exception:  # noqa: BLE001
        return {"failure": "unavailable"}
    finally:
        del _active[job.request_id]


@app.post("/cancel/{request_id}")
async def cancel(request_id: UUID) -> dict[str, bool]:
    event = _active.get(request_id)
    if event:
        event.set()
    return {"cancelled": event is not None}
