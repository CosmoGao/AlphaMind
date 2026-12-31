from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select

from alphamind.api.schemas import Database, InvokeRequest
from alphamind.db.models import InvocationLog, ModelRuntime, ModelTaskRoute
from alphamind.llm import router as routing
from alphamind.llm import service
from alphamind.llm.access import allowed, authorized
from alphamind.llm.adapters.cli_runner import cancel
from alphamind.llm.contracts import Result, Route, Runtime, Task


def admin(
    auth: Annotated[HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))],
) -> None:
    if not auth or not authorized("ADMIN_TOKEN", auth.credentials):
        raise HTTPException(403, "需要管理员令牌")


RequestId = Annotated[UUID | None, Header(alias="X-Request-ID")]
router = APIRouter(prefix="/api/v1/models", tags=["模型管理"], dependencies=[Depends(admin)])


@router.get("/routes")
def routes(db: Database) -> dict[str, Any]:
    pairs = db.execute(select(ModelTaskRoute, ModelRuntime.runtime_key).outerjoin(ModelRuntime))
    return {
        row.task_type: {
            "runtime_key": key,
            "model_tier": row.model_tier,
            "model_id_override": row.model_id_override,
            "config_version": row.config_version,
        }
        for row, key in pairs
    }


@router.post("/cancel/{request_id}")
def stop(request_id: UUID) -> dict[str, bool]:
    try:
        return {"cancelled": cancel(request_id)}
    except Exception:  # noqa: BLE001
        raise HTTPException(503, "执行器不可用") from None


def summary(row: ModelRuntime) -> dict[str, Any]:
    return {
        "runtime_key": row.runtime_key,
        "display_name": row.display_name,
        "base_url": row.base_url,
        "cli_engine": row.cli_engine,
        "http_allowed": allowed(row.runtime_key, row.base_url) if row.base_url else False,
        "catalog": row.catalog_models_json,
        "last_health_status": row.last_health_status,
        "last_health_checked_at": row.last_health_checked_at,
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
def probe(db: Database, key: str, request_id: RequestId = None) -> dict[str, Any]:
    return service.probe(db, key, request_id)


@router.put("/routes/{task}")
def switch(db: Database, task: Task, body: Route) -> dict[str, int]:
    return {"config_version": routing.switch(db, task, body).config_version}


@router.post("/invoke/{task}")
def invoke(db: Database, task: Task, body: InvokeRequest, request_id: RequestId = None) -> Result:
    return service.invoke(
        db, task, simulation=body, snapshot_id=body.snapshot_id, request_id=request_id
    )


@router.post("/retry/{task}/{invocation_id}")
def retry(db: Database, task: Task, invocation_id: int, request_id: RequestId = None) -> Result:
    return service.invoke(db, task, retry_of=invocation_id, request_id=request_id)


@router.get("/logs")
def logs(db: Database) -> list[dict[str, Any]]:
    rows = db.scalars(select(InvocationLog).order_by(InvocationLog.id.desc()).limit(100))
    return [
        {
            "id": r.id,
            "request_id": r.request_id,
            "cli_engine_snapshot": r.cli_engine_snapshot,
            "requires_evidence": r.input_digest is not None,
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
