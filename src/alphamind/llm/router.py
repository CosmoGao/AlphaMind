from dataclasses import dataclass

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from alphamind.db.models import ModelRuntime, ModelTaskRoute

from .access import credentials
from .contracts import Route, Runtime, Task, Tier


def runtime_for(db: Session, key: str | None) -> ModelRuntime:
    match = ModelRuntime.runtime_key == key if key else ModelRuntime.is_global_default
    row = db.scalar(select(ModelRuntime).where(match))
    if row is None:
        raise ValueError("找不到指定运行时或默认运行时")
    return row


def register(db: Session, spec: Runtime) -> ModelRuntime:
    db.execute(text("SELECT pg_advisory_xact_lock(1002)"))
    if spec.is_global_default:
        old = db.scalar(select(ModelRuntime).where(ModelRuntime.is_global_default))
        if old and old.runtime_key != spec.runtime_key:
            old.is_global_default = False
            old.config_version += 1
            db.flush()
    runtime = db.scalar(select(ModelRuntime).filter_by(runtime_key=spec.runtime_key))
    if not runtime:
        runtime = ModelRuntime(
            runtime_key=spec.runtime_key, display_name=spec.runtime_key, config_version=0
        )
        db.add(runtime)
    if spec.expected_version is not None and spec.expected_version != runtime.config_version:
        raise ValueError("配置版本已变化")
    ref, encrypted = credentials(runtime, spec)
    values = spec.model_dump()
    values.update(
        display_name=spec.display_name or spec.runtime_key,
        credential_configured=bool(ref or encrypted),
        credential_ref=ref,
        encrypted_key=encrypted,
        catalog_models_json=[spec.light_model_id, spec.reasoning_model_id]
        if spec.runtime_type == "mock_local"
        else runtime.catalog_models_json or [],
    )
    if any(getattr(runtime, k) != v for k, v in values.items()):
        for key, value in values.items():
            setattr(runtime, key, value)
        if runtime.runtime_type != "mock_local":
            runtime.catalog_models_json = []
        runtime.config_version += 1
        runtime.last_health_status = None
        runtime.last_health_checked_at = None
    db.flush()
    return runtime


def switch(db: Session, task: Task, spec: Route) -> ModelTaskRoute:
    db.execute(text("SELECT pg_advisory_xact_lock(1002)"))
    runtime_id = runtime_for(db, spec.runtime_key).id if spec.runtime_key else None
    route = db.scalar(select(ModelTaskRoute).filter_by(task_type=task))
    if not route:
        route = ModelTaskRoute(task_type=task, config_version=0)
        db.add(route)
    if spec.expected_version is not None and spec.expected_version != route.config_version:
        raise ValueError("任务路由已变化")
    if (route.runtime_id, route.model_tier, route.model_id_override) != (
        runtime_id,
        spec.model_tier,
        spec.model_id_override,
    ):
        route.runtime_id = runtime_id
        route.model_tier = spec.model_tier
        route.model_id_override = spec.model_id_override
        route.config_version += 1
    db.flush()
    return route


@dataclass(frozen=True)
class Resolution:
    runtime: ModelRuntime
    tier: str
    model: str
    version: int


def resolve(db: Session, task: Task) -> Resolution:
    route = db.scalar(select(ModelTaskRoute).filter_by(task_type=task))
    runtime = (
        db.get_one(ModelRuntime, route.runtime_id)
        if route and route.runtime_id
        else runtime_for(db, None)
    )
    default_tier: Tier = "light" if task == "filing_extraction" else "reasoning"
    tier = route.model_tier if route else default_tier
    model = runtime.light_model_id if tier == "light" else runtime.reasoning_model_id
    return Resolution(
        runtime,
        tier,
        route.model_id_override if route and route.model_id_override else model,
        route.config_version if route else 0,
    )
