"""管理员回测目录和按需下钻。HTTP 不接受文件、凭据或外部审计结果。"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request

from alphamind.api.routes.history import TradeDay
from alphamind.api.routes.models import admin
from alphamind.api.schemas import Database
from alphamind.domain.backtest import store
from alphamind.domain.backtest.replay import Blocked, Replay, replay
from alphamind.domain.history.contracts import Dataset
from alphamind.sources.contracts import Market, StrictModel

router = APIRouter(prefix="/api/v1/backtest", tags=["回测对照"], dependencies=[Depends(admin)])
Key = Annotated[int, Path(ge=1, le=2**31 - 1)]
Cost = Annotated[int, Query(ge=1, le=2)]
Page = Annotated[int, Query(ge=1, le=1000000)]
Size = Annotated[int, Query(ge=1, le=100)]
type Group = Literal["price_only", "price_plus_fundamental", "price_plus_industry", "combined"]
type Status = Literal["filled", "partial", "rejected", "unfilled"]


class Demo(StrictModel):
    missing_liquidation: bool = False
    data_class: Dataset = "synthetic"


@router.post("/demo")
def demo(
    db: Database,
    request: Request,
    body: Demo | None = None,
    missing_liquidation: bool | None = None,
    data_class: Dataset = "synthetic",
) -> store.Row:
    if data_class != "synthetic" or (body and body.data_class != "synthetic"):
        raise HTTPException(409, "合成入口禁止指定实源，请使用审计回放。")
    if set(request.query_params) - {"missing_liquidation", "data_class"} or (
        body and missing_liquidation is not None
    ):
        raise HTTPException(422, "请只指定一次合成选项。")
    return store.demo(db, body.missing_liquidation if body else bool(missing_liquidation))


@router.post("/replay")
def replay_experiment(db: Database, body: Replay) -> store.Row:
    try:
        return replay(db, body)
    except Blocked as exc:
        raise HTTPException(409, str(exc)) from None


@router.get("")
def catalog(
    db: Database,
    data_class: Dataset | None = None,
    market: Market | None = None,
    page: Page = 1,
    page_size: Size = 25,
) -> store.Row:
    return store.catalog(db, data_class, market, page, page_size)


@router.get("/{key}")
def summary(db: Database, key: Key) -> store.Row:
    return store.summary(db, key)


@router.get("/{key}/series")
def series(db: Database, key: Key, cost_multiplier: Cost = 1) -> store.Row:
    return store.series(db, key, cost_multiplier)


@router.get("/{key}/holdings")
def holdings(
    db: Database, key: Key, group: Group, cost_multiplier: Cost = 1, day: TradeDay | None = None
) -> store.Row:
    return store.holdings(db, key, group, cost_multiplier, day)


@router.get("/{key}/orders")
def orders(
    db: Database,
    key: Key,
    group: Group,
    cost_multiplier: Cost = 1,
    day: TradeDay | None = None,
    status: Status | None = None,
    reason: Annotated[str | None, Query(pattern="^[a-z_]{1,40}$")] = None,
    page: Page = 1,
    page_size: Size = 25,
) -> store.Row:
    return store.orders(db, key, group, cost_multiplier, day, status, reason, page, page_size)


@router.get("/{key}/decisions")
def decisions(db: Database, key: Key, page: Page = 1, page_size: Size = 10) -> store.Row:
    return store.decisions(db, key, page, page_size)


@router.get("/{key}/decisions/{day}")
def decision(db: Database, key: Key, day: TradeDay) -> store.Row:
    return store.decision(db, key, day)
