"""沿用数据中心权限和缓存边界。请求只能指定快照及证券，不接收事实或提示词。"""

from typing import Annotated, Any
from uuid import uuid4

from fastapi import APIRouter, Depends, Path
from pydantic import Field

from alphamind.api.routes.models import RequestId, admin
from alphamind.api.schemas import Database
from alphamind.domain.research import service
from alphamind.llm.contracts import Request
from alphamind.sources.contracts import Identifier

router = APIRouter(
    prefix="/api/v1/history/research", tags=["研究工作台"], dependencies=[Depends(admin)]
)
CardId = Annotated[int, Path(ge=1, le=2**31 - 1)]
SnapshotId = Annotated[int, Field(ge=1, le=2**31 - 1)]


class Subject(Request):
    snapshot_id: SnapshotId = Field(strict=True)
    security_id: Identifier


class Explain(Request):
    previous_attempt: int = Field(default=0, strict=True, ge=0, le=2**31 - 2)


@router.post("")
def create(db: Database, body: Subject) -> dict[str, Any]:
    return service.generate(db, body.snapshot_id, body.security_id)


@router.get("")
def versions(
    db: Database, snapshot_id: SnapshotId, security_id: Identifier
) -> list[dict[str, Any]]:
    return service.versions(db, snapshot_id, security_id)


@router.get("/{card_id}")
def read(db: Database, card_id: CardId) -> dict[str, Any]:
    return service.read(db, card_id)


@router.post("/{card_id}/explain/{section}")
def explain(
    db: Database,
    card_id: CardId,
    section: service.Section,
    body: Explain,
    request_id: RequestId = None,
) -> dict[str, Any]:
    return service.explain(db, card_id, section, request_id or uuid4(), body.previous_attempt)
