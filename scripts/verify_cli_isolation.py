"""仅由临时 Compose 项目执行。用离线子进程逐一尝试打开两份合成标记。"""

import asyncio
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

from alphamind.llm import runner
from alphamind.llm.adapters.cli_runner import Job

SERVICES = ("demo-a", "demo-b")
PROBE = """
import hashlib, json, os, sys
from pathlib import Path

assert os.getuid() == 10001
assert not any(k.startswith(("ALPHAMIND_", "MODEL_")) for k in os.environ)
assert sys.stdin.read().strip()
try:
    os.listdir("/auth")
except PermissionError:
    pass
else:
    raise AssertionError("不应允许列出凭据目录")
denied = []
for key in sys.argv[1:]:
    try:
        with Path("/auth", key).open("rb"):
            pass
    except PermissionError:
        denied.append(key)
digest = hashlib.sha256(os.environ["ANTHROPIC_API_KEY"].encode()).hexdigest()
print(json.dumps({"result": json.dumps([denied, digest])}))
"""


async def verify_lifetime():
    # 通过与实际任务相同的隔离器启动慢替身，临时目录仅供本进程使用。
    slow = Job(
        request_id=uuid4(),
        runtime_key=SERVICES[0],
        engine="fixture",
        model="fixture-slow",
        action="invoke",
        text="合成证据",
    )
    with tempfile.TemporaryDirectory() as root:
        previous, timeout = tempfile.tempdir, runner.TIMEOUT
        tempfile.tempdir, runner.TIMEOUT = root, 1
        try:
            pending = asyncio.create_task(runner.run(slow))
            await asyncio.sleep(0)
            assert await runner.run(slow.model_copy(update={"request_id": uuid4()})) == {
                "failure": "rate_limited"
            }
            assert await pending == {"failure": "timeout"}
            assert not runner._active and not list(Path(root).iterdir())
        finally:
            tempfile.tempdir, runner.TIMEOUT = previous, timeout
    print("隔离进程单槽、超时、槽位释放与工作目录清理通过")


async def main():
    # 仅替换本测试进程的可执行文件，保留真实凭据选择、启动隔离和回收路径。
    assert os.environ["ALPHAMIND_CLI_ENGINE"] == "fixture"
    await verify_lifetime()
    os.environ["ALPHAMIND_CLI_ENGINE"] = "claude"
    runner.BINARY = sys.executable
    native = runner.command

    def probe(job, env):
        native(job, env)
        return [sys.executable, "-I", "-c", PROBE, *SERVICES]

    runner.command = probe
    markers = {}
    for key in SERVICES:
        path = runner.AUTH_DIR / key
        assert path.stat().st_uid == 10001 and path.stat().st_mode & 0o777 == 0o400
        markers[key] = hashlib.sha256(path.read_bytes()).hexdigest()
    assert len(set(markers.values())) == len(SERVICES)
    for key in SERVICES:
        result = await runner.run(
            Job(
                request_id=uuid4(),
                runtime_key=key,
                engine="claude",
                model="fixture-light",
                action="invoke",
                text="合成证据",
            )
        )
        assert "output" in result, "隔离测试进程未正常返回"
        denied, digest = json.loads(result["output"])
        assert digest == markers[key]
        print(key, "仅接收本服务标记，拒绝打开的文件", denied)
        assert denied == list(SERVICES)


if __name__ == "__main__":
    asyncio.run(main())
