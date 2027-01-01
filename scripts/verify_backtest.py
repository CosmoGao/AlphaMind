"""仅在临时项目运行。检查切换留痕、禁用全部运行时后的重算和保卷回读。"""

import json
import os
import subprocess
import sys
import tempfile
from time import monotonic
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from alphamind.config import engine
from alphamind.db.models import InvocationLog, ModelRuntime

client = build_opener(ProxyHandler({}))


def api(path="", body=None):
    req = Request(
        "http://127.0.0.1:8000/api/v1/backtest" + path,
        data=None if body is None else json.dumps(body).encode(),
        headers={
            "Authorization": "Bearer " + os.environ["ALPHAMIND_ADMIN_TOKEN"],
            "Content-Type": "application/json",
        },
    )
    start = monotonic()
    with client.open(req, timeout=150) as response:
        assert response.headers["Cache-Control"] == "no-store"
        assert "default-src 'self'" in response.headers["Content-Security-Policy"]
        payload = response.read()
    print(path or "目录", len(payload), "字节", round(monotonic() - start, 3), "秒")
    if "series" not in path:
        assert len(payload) < 300000
    return json.loads(payload)


def enabled(db):
    return db.scalar(select(func.count()).select_from(ModelRuntime).where(ModelRuntime.is_enabled))


def calls(db):
    return db.scalar(select(func.count()).select_from(InvocationLog))


def write():
    with Session(engine()) as db:
        assert enabled(db)
        count = calls(db)
        logs = db.scalars(select(InvocationLog).order_by(InvocationLog.id).limit(4)).all()
        a, b, changed, control = logs
        assert all(
            r.status == "succeeded" and r.runtime_type_snapshot == "mock_local" for r in logs
        )
        assert a.task_type == changed.task_type == "industry_analysis"
        assert a.runtime_key_snapshot == "mock-runtime-a"
        assert changed.runtime_key_snapshot == b.runtime_key_snapshot == "mock-runtime-b"
        assert changed.route_config_version > a.route_config_version
        assert b.task_type == control.task_type == "stock_analysis"
        for field in (
            "runtime_key_snapshot",
            "resolved_model_id",
            "runtime_config_version",
            "route_config_version",
        ):
            assert getattr(b, field) == getattr(control, field)
    for body in (
        {"market": "US"},
        {
            "market": "US",
            "snapshots": [{"id": 1, "snapshot_digest": "a" * 64}],
            "fee_digest": "b" * 64,
        },
    ):
        try:
            api("/replay", body)
        except HTTPError as error:
            assert error.code == 409
        else:
            raise AssertionError("实源门禁未生效")
    with tempfile.NamedTemporaryFile() as refs:
        refs.write(json.dumps(body).encode())
        refs.flush()
        rejected = subprocess.run(
            ["alphamind", "backtest-replay", "--references", refs.name],
            capture_output=True,
            check=False,
        )
        assert rejected.returncode == 1 and "授权" in rejected.stderr.decode()
    print("实源缺授权或快照，HTTP 409、CLI 退出 1")
    first = api("/demo", {})
    assert first["is_valid"] and not first["eligible_for_real_experiment"]
    assert first["commit"] and first["lock_digest"]
    with Session(engine()) as db, db.begin():
        for runtime in db.scalars(select(ModelRuntime)):
            runtime.is_enabled = False
    repeat = json.loads(subprocess.check_output(["alphamind", "backtest-demo"], timeout=150))
    assert repeat == first
    with Session(engine()) as db:
        assert not enabled(db) and calls(db) == count
    print("双模拟服务切换隔离，全部停用后重算一致，新增调用 0", repeat["result_digest"])


if sys.argv[1] == "write":
    write()
with Session(engine()) as db:
    assert not enabled(db)
(row,) = api()["items"]
key = "/" + str(row["id"])
result = api(key)
assert result["result_digest"] == row["result_digest"] and len(result["runs"]) == 8
assert result["sample"]["weeks"] == 261 and sum(r["order_count"] for r in result["runs"]) == 42087
assert all(r["days"] == 1305 and r["turnover_decimal"] for r in result["runs"])
for cost in (1, 2):
    groups = api(key + "/series?cost_multiplier=" + str(cost))["groups"]
    assert len(groups) == 4 and all(len(days) == 1305 for days in groups.values())
    assert all("positions" not in day for day in groups["combined"])
    query = f"?group=combined&cost_multiplier={cost}"
    assert api(key + "/holdings" + query)["nav"] == groups["combined"][-1]["nav"]
    assert api(key + "/orders" + query + "&status=rejected")["total"] > 0
week = api(key + "/decisions?page_size=1")["items"][0]["day"]
assert api(key + "/decisions/" + week)["factors"]
print("全窗摘要与分页回读成功", result["result_digest"])
