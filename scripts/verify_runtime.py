"""由隔离验收脚本在应用容器内执行，仅访问回环接口与本项目测试库。"""

import json
import os
import secrets
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphamind.config import engine
from alphamind.db.models import ModelRuntime
from alphamind.llm.access import read_key
from alphamind.llm.service import invoke


def api(path, body=None, method="POST", request_id=None):
    client = build_opener(ProxyHandler({}))
    req = Request(
        "http://127.0.0.1:8000/api/v1/models/" + path,
        json.dumps(body).encode() if body is not None else None,
        method=method,
        headers={
            "Authorization": "Bearer " + os.environ["ALPHAMIND_ADMIN_TOKEN"],
            "Content-Type": "application/json",
            "X-Request-ID": str(request_id or uuid4()),
        },
    )
    with client.open(req, timeout=10) as response:
        return json.load(response)


def main():
    assert not os.getenv("ALPHAMIND_HTTP_TARGETS")
    if sys.argv[1] == "write":
        spec = {
            "runtime_key": "runner",
            "runtime_type": "cli_runner",
            "cli_engine": "fixture",
            "light_model_id": "fixture-light",
            "reasoning_model_id": "fixture-deep",
        }
        api("runtimes", spec, "PUT")
        assert api("runtimes/runner/probe")["models"] == ["fixture-light", "fixture-deep"]
        route = "routes/industry_analysis"
        invoke_path = "invoke/industry_analysis"
        api(route, {"runtime_key": "runner", "model_id_override": "fixture-slow"}, "PUT")
        ident = uuid4()
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(api, invoke_path, {}, "POST", ident)
            for _ in range(30):
                time.sleep(0.1)
                if api("cancel/" + str(ident))["cancelled"]:
                    break
            assert pending.result()["status"] == "cancelled"
        api(route, {"runtime_key": "runner"}, "PUT")
        assert api(invoke_path, {})["status"] == "succeeded"
        key = secrets.token_hex(24)
        response = api(
            "runtimes",
            spec
            | {
                "runtime_key": "locked",
                "runtime_type": "openai_http",
                "cli_engine": None,
                "api_key": key,
                "base_url": "https://models.example/v1",
            },
            "PUT",
        )
        assert response["credential_configured"] and key not in str(response)
        assert not api("runtimes/locked/probe")["connected"]
        api(route, {"runtime_key": "locked"}, "PUT")
        with Session(engine()) as db, db.begin():
            failure = invoke(db, "industry_analysis", evidence="合成行业证据")
            assert failure.status == "unavailable" and failure.signal is None
        api(route, {"runtime_key": "mock-runtime-a"}, "PUT")
    with Session(engine()) as db:
        row = db.scalar(select(ModelRuntime).filter_by(runtime_key="locked"))
        assert row and len(read_key(row)) == 48
    assert api("routes", method="GET")["industry_analysis"]["runtime_key"] == "mock-runtime-a"
    # 研究卡另有快照关联的调用。此处按原验证范围核对独立运行时探测。
    failed, success, *_ = [
        row for row in api("logs", method="GET") if row["decision_snapshot_id"] is None
    ]
    assert success["runtime_key_snapshot"] == "runner"
    assert failed["requires_evidence"] and failed["request_id"]
    for path, ident in [
        (f"retry/industry_analysis/{failed['id']}", None),
        ("invoke/industry_analysis", failed["request_id"]),
    ]:
        try:
            api(path, {}, request_id=ident)
        except HTTPError as exc:
            assert exc.code == 409
        else:
            raise AssertionError("未阻止缺少证据或重复提交的请求")
    print("无证据重试与 UUID 重放均返回 409")
    print("独立执行器、调用记录、路由与密钥回读正常")


if __name__ == "__main__":
    main()
