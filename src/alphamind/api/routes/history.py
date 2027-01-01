"""只允许查询、冻结和内置合成导入。授权文件及台账不经 HTTP 传递。"""

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from alphamind.api.routes.models import admin
from alphamind.api.schemas import Database
from alphamind.domain.history import demo, query, store
from alphamind.domain.history.contracts import Dataset
from alphamind.sources.contracts import Market

router = APIRouter(prefix="/api/v1/history", tags=["历史数据中心"], dependencies=[Depends(admin)])


def day_format(value: object) -> object:
    if not isinstance(value, str) or len(value) != 10 or value[4] != "-" or value[7] != "-":
        raise ValueError("请使用当地日期 YYYY-MM-DD")
    return value


TradeDay = Annotated[date, BeforeValidator(day_format)]


class Freeze(BaseModel):
    model_config = ConfigDict(extra="forbid")
    market: Market
    data_class: Dataset
    trade_date: TradeDay
    cutoff: str
    expected_digest: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


@router.post("/demo")
def demo_batches(db: Database, phase: demo.Phase = "initial") -> dict[str, int]:
    return demo.seed_history(db, phase)


@router.get("/as-of")
def as_of(
    db: Database,
    market: Market,
    trade_date: TradeDay,
    cutoff: str,
    data_class: Dataset = "synthetic",
) -> dict[str, Any]:
    return query.as_of(db, data_class, market, trade_date, query.parse_cutoff(market, cutoff))


@router.post("/freeze")
def freeze(db: Database, body: Freeze) -> dict[str, Any]:
    identifier = query.freeze(
        db,
        body.data_class,
        body.market,
        body.trade_date,
        query.parse_cutoff(body.market, body.cutoff),
        body.expected_digest,
    )
    return {"id": identifier, **query.read_snapshot(db, identifier)}


@router.get("/snapshots/{snapshot_id}")
def read(db: Database, snapshot_id: Annotated[int, Path(ge=1, le=2**31 - 1)]) -> dict[str, Any]:
    return {"id": snapshot_id, **query.read_snapshot(db, snapshot_id)}


@router.get("/coverage")
def coverage(
    db: Database, market: Market, trade_date: TradeDay, cutoff: str, data_class: Dataset
) -> dict[str, str]:
    instant = query.parse_cutoff(market, cutoff)
    query.validate_cutoff(market, trade_date, instant)
    return store.availability(db, data_class, market, trade_date, instant)
