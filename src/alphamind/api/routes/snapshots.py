from typing import Any

from fastapi import APIRouter
from pydantic import AwareDatetime

from alphamind.api.schemas import Database, FreezeRequest
from alphamind.domain import pit, synthetic

router = APIRouter(prefix="/api/v1/snapshots", tags=["合成快照"])


@router.post("/seed")
def seed(db: Database, phase: synthetic.Phase = "initial") -> dict[str, int]:
    return synthetic.seed(db, phase)


@router.post("/verify")
def verify(db: Database) -> dict[str, Any]:
    return pit.verify_pit(db)


@router.post("/freeze")
def freeze(db: Database, body: FreezeRequest) -> dict[str, Any]:
    identifier = pit.freeze(db, body.market, body.cutoff)
    return {"id": identifier, **pit.read_snapshot(db, identifier)}


@router.get("/as-of")
def query(db: Database, market: synthetic.Market, as_of: AwareDatetime) -> dict[str, Any]:
    return pit.as_of(db, market, as_of)


@router.get("/{snapshot_id}")
def read(db: Database, snapshot_id: int) -> dict[str, Any]:
    return pit.read_snapshot(db, snapshot_id)


@router.post("/{snapshot_id}/baseline")
def baseline(db: Database, snapshot_id: int) -> dict[str, Any]:
    return pit.baseline(db, snapshot_id)
