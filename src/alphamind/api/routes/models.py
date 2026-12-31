from typing import Any

from fastapi import APIRouter
from sqlalchemy import select

from alphamind.api.schemas import Database, InvokeRequest
from alphamind.db.models import InvocationLog, ModelRuntime
from alphamind.llm import router as routing
from alphamind.llm import service
from alphamind.llm.contracts import Result, Route, Runtime, Task

router = APIRouter(prefix="/api/v1/models", tags=["离线模型"])


def summary(row: ModelRuntime) -> dict[str, Any]:
    return {
        "runtime_key": row.runtime_key,
        "runtime_type": row.runtime_type,
        "config_version": row.config_version,
        "credential_configured": row.credential_configured,
        "is_global_default": row.is_global_default,
        "is_enabled": row.is_enabled,
        "light_model_id": row.light_model_id,
        "reasoning_model_id": row.reasoning_model_id,
    }


@router.post("/verify")
def verify(db: Database) -> dict[str, Any]:
    return service.verify_models(db)


@router.put("/runtimes")
def register(db: Database, body: Runtime) -> dict[str, Any]:
    return summary(routing.register(db, body))


@router.get("/runtimes")
def runtimes(db: Database) -> list[dict[str, Any]]:
    return [summary(row) for row in db.scalars(select(ModelRuntime).order_by(ModelRuntime.id))]


@router.post("/runtimes/{key}/probe")
def probe(db: Database, key: str) -> dict[str, Any]:
    return service.probe(db, key)


@router.put("/routes/{task}")
def switch(db: Database, task: Task, body: Route) -> dict[str, int]:
    return {"config_version": routing.switch(db, task, body).config_version}


@router.post("/invoke/{task}")
def invoke(db: Database, task: Task, body: InvokeRequest) -> Result:
    return service.invoke(db, task, simulation=body, snapshot_id=body.snapshot_id)


@router.post("/retry/{task}/{invocation_id}")
def retry(db: Database, task: Task, invocation_id: int) -> Result:
    return service.invoke(db, task, retry_of=invocation_id)


@router.get("/logs")
def logs(db: Database) -> list[dict[str, Any]]:
    rows = db.scalars(select(InvocationLog).order_by(InvocationLog.id.desc()).limit(100))
    return [
        {
            "id": r.id,
            "task_type": r.task_type,
            "research_run_ref": r.research_run_ref,
            "decision_snapshot_id": r.decision_snapshot_id,
            "runtime_key_snapshot": r.runtime_key_snapshot,
            "runtime_type_snapshot": r.runtime_type_snapshot,
            "resolved_model_id": r.resolved_model_id,
            "model_tier": r.model_tier,
            "runtime_config_version": r.runtime_config_version,
            "route_config_version": r.route_config_version,
            "status": r.status,
            "error_code": r.error_code,
            "error_message_sanitized": r.error_message_sanitized,
            "retry_of_invocation_id": r.retry_of_invocation_id,
            "latency_ms": r.latency_ms,
            "created_at": r.created_at,
        }
        for r in rows
    ]
