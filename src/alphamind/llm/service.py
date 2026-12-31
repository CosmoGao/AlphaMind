from datetime import UTC, datetime
from time import monotonic
from typing import Any
from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from alphamind.db.models import DecisionSnapshot, InvocationLog, ModelRuntime, ModelTaskRoute

from .adapters.cli_runner import CliRunner
from .adapters.http_openai import OpenAIHTTP
from .adapters.mock_runtime import MockRuntime
from .contracts import Adapter, Failure, GatewayError, Result, Route, Runtime, Simulation, Task
from .router import register, resolve, runtime_for, switch


def adapter(runtime: ModelRuntime, simulation: Simulation | None = None) -> Adapter:
    match runtime.runtime_type:
        case "mock_local":
            return MockRuntime(runtime.catalog_models_json, simulation)
        case "openai_http":
            return OpenAIHTTP(runtime.base_url or "")
        case "cli_runner":
            return CliRunner()
        case _:
            raise GatewayError("unavailable")


def probe(db: Session, key: str) -> dict[str, Any]:
    runtime = runtime_for(db, key)
    client = adapter(runtime)
    healthy = runtime.is_enabled and client.test_connection()
    runtime.last_health_status = "healthy" if healthy else "unavailable"
    runtime.last_health_checked_at = datetime.now(UTC)
    return {
        "connected": healthy,
        "models": client.list_models() if healthy else [],
        "manual_supported": True,
    }


def invoke(
    db: Session,
    task: Task,
    *,
    snapshot_id: int | None = None,
    simulation: Simulation | None = None,
    retry_of: int | None = None,
) -> Result:
    ref = uuid4().hex
    if retry_of is not None:
        old = db.get(InvocationLog, retry_of)
        if (
            not old
            or old.task_type != task
            or old.status not in ("rate_limited", "unavailable", "timeout")
        ):
            raise ValueError("只允许重试同任务的临时故障")
        ref = old.research_run_ref
        snapshot_id = old.decision_snapshot_id
    if snapshot_id is not None and not db.get(DecisionSnapshot, snapshot_id):
        raise ValueError("快照不存在")
    route = resolve(db, task)
    runtime = route.runtime
    start = monotonic()
    output = None
    failure: Failure | None = None
    try:
        if not runtime.is_enabled:
            raise GatewayError("unavailable")
        output = adapter(runtime, simulation).invoke(route.model, task)
        if not output:
            raise GatewayError("error")
    except GatewayError as exc:
        failure = exc.code
    except TimeoutError:
        failure = "timeout"
    except Exception:  # noqa: BLE001
        # 禁止把上游异常文本、请求或鉴权头写入审计记录。
        failure = "error"
    log = InvocationLog(
        task_type=task,
        research_run_ref=ref,
        decision_snapshot_id=snapshot_id,
        runtime_id=runtime.id,
        runtime_key_snapshot=runtime.runtime_key,
        runtime_type_snapshot=runtime.runtime_type,
        model_tier=route.tier,
        resolved_model_id=route.model,
        runtime_config_version=runtime.config_version,
        route_config_version=route.version,
        status=failure or "succeeded",
        error_code=failure,
        error_message_sanitized="研究任务未完成" if failure else None,
        retry_of_invocation_id=retry_of,
        latency_ms=int((monotonic() - start) * 1000),
        prompt_tokens=0,
        completion_tokens=0,
    )
    db.add(log)
    db.flush()
    return Result(
        invocation_id=log.id,
        runtime_key=log.runtime_key_snapshot,
        model_id=log.resolved_model_id,
        runtime_version=log.runtime_config_version,
        route_version=log.route_config_version,
        status=log.status,
        retryable=failure in ("rate_limited", "unavailable", "timeout"),
        output=None if failure else output,
    )


def verify_models(db: Session) -> dict[str, Any]:
    a, b = "mock-runtime-a", "mock-runtime-b"
    # 演示只可写入空库或相同的演示配置，保留其他用户设置。
    db.execute(text("SELECT pg_advisory_xact_lock(1002)"))
    existing = {r.runtime_key: r for r in db.scalars(select(ModelRuntime))}
    for key, row in existing.items():
        if (
            key not in (a, b)
            or row.runtime_type != "mock_local"
            or not row.is_enabled
            or row.is_global_default != (key == a)
            or row.light_model_id != f"{key}-light"
            or row.reasoning_model_id != f"{key}-deep"
        ):
            raise ValueError("自定义配置请使用独立演示库验证")
    for route in db.scalars(select(ModelTaskRoute)):
        previous = existing.get(
            {"industry_analysis": a, "stock_analysis": b}.get(route.task_type, "")
        )
        if (
            not previous
            or route.runtime_id != previous.id
            or route.model_tier != "light"
            or route.model_id_override is not None
        ):
            raise ValueError("自定义路由请使用独立演示库验证")
    for key in (a, b):
        spec = Runtime(
            runtime_key=key,
            light_model_id=f"{key}-light",
            reasoning_model_id=f"{key}-deep",
            is_global_default=key == a,
        )
        register(db, spec)
        health = probe(db, key)
        if not health["connected"] or spec.light_model_id not in health["models"]:
            raise RuntimeError("模拟连接或目录异常")
    industry: Task = "industry_analysis"
    stock: Task = "stock_analysis"
    switch(db, industry, Route(model_tier="reasoning"))
    switch(db, stock, Route(runtime_key=b))
    original = invoke(db, industry)
    control = invoke(db, stock)
    switch(db, industry, Route(runtime_key=b, model_id_override="manual-demo"))
    changed = invoke(db, industry)
    repeat = invoke(db, stock)
    if not (
        all(r.status == "succeeded" for r in (original, control, changed, repeat))
        and original.runtime_key == a
        and original.model_id == f"{a}-deep"
        and changed.runtime_key == b
        and changed.model_id == "manual-demo"
        and changed.route_version > original.route_version
        and control.runtime_key == b
        and control.model_dump(exclude={"invocation_id"})
        == repeat.model_dump(exclude={"invocation_id"})
    ):
        raise RuntimeError("路由切换影响了其他任务")
    retries = []
    for fault in ("rate_limited", "unavailable"):
        switch(db, industry, Route(runtime_key=b, model_id_override="manual-demo"))
        failed = invoke(db, industry, simulation=Simulation(fault=fault))
        if (
            failed.status != fault
            or not failed.retryable
            or failed.signal is not None
            or failed.signal_emitted
        ):
            raise RuntimeError("故障分类或零信号护栏异常")
        switch(db, industry, Route(runtime_key=a))
        success = invoke(db, industry, retry_of=failed.invocation_id)
        log = db.get_one(InvocationLog, success.invocation_id)
        if (
            success.status != "succeeded"
            or success.runtime_key != a
            or log.retry_of_invocation_id != failed.invocation_id
        ):
            raise RuntimeError("重试留痕异常")
        retries.append([fault, failed.invocation_id, success.invocation_id])
    return {
        "switched": [original.runtime_key, changed.runtime_key],
        "versions": [original.route_version, changed.route_version],
        "control_unchanged": True,
        "signal_emitted": False,
        "retries": retries,
    }
