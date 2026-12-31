"""按可用时间选版。冻结引用与重算路径隔离，摘要只依赖稳定业务内容。"""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session

from alphamind import __version__
from alphamind.db.models import (
    BaselineRun,
    DecisionSnapshot,
    FundamentalFact,
    MarketBar,
    ModelRuntime,
    Security,
    SnapshotItem,
)

from .synthetic import T1, T2, digest, missing_phase, seed

UNIVERSE = "synthetic-v1"


def _item(
    security: Security, bar: MarketBar | None, facts: list[FundamentalFact]
) -> dict[str, Any]:
    fingerprint = digest(
        [
            security.market,
            security.exchange_code,
            security.ticker,
            security.listed_at,
            security.currency,
            security.lot_size,
            bar.record_hash if bar else None,
            [f.record_hash for f in facts],
        ]
    )
    return {
        "security_id": security.id,
        "issuer_id": security.issuer_id,
        "ticker": security.ticker,
        "currency": security.currency,
        "lot_size": security.lot_size,
        "latest_bar_id": bar.id if bar else None,
        "close": str(bar.close) if bar else None,
        "facts": [
            {
                "id": f.id,
                "metric": f.metric_code,
                "period": f.fiscal_period,
                "value": str(f.metric_value),
                "currency": f.currency,
                "revision_no": f.revision_no,
                "supersedes_id": f.supersedes_id,
                "available_at": f.available_at.isoformat(),
            }
            for f in facts
        ],
        "item_digest": fingerprint,
    }


def as_of(db: Session, market: str, cutoff: datetime) -> dict[str, Any]:
    if cutoff.tzinfo is None:
        raise ValueError("截止点必须带时区")
    cutoff = cutoff.astimezone(UTC)
    universe = (
        select(Security)
        .where(
            Security.market == market,
            Security.listed_at <= cutoff,
            or_(Security.delisted_at.is_(None), Security.delisted_at > cutoff),
        )
        .order_by(Security.exchange_code, Security.ticker, Security.listed_at)
    )
    items = []
    for security in db.scalars(universe):
        bar = db.scalar(
            select(MarketBar)
            .where(
                MarketBar.security_id == security.id,
                MarketBar.available_at <= cutoff,
                MarketBar.trade_date <= cutoff.date(),
            )
            .order_by(
                MarketBar.trade_date.desc(), MarketBar.source_id, MarketBar.revision_no.desc()
            )
            .limit(1)
        )
        # 先过滤截止时间，再在同一来源、指标和报告期内取最新修订。
        key = (
            FundamentalFact.source_id,
            FundamentalFact.metric_code,
            FundamentalFact.fiscal_period,
        )
        facts = db.scalars(
            select(FundamentalFact)
            .where(
                FundamentalFact.issuer_id == security.issuer_id,
                FundamentalFact.available_at <= cutoff,
            )
            .distinct(*key)
            .order_by(*key, FundamentalFact.revision_no.desc())
        ).all()
        items.append(_item(security, bar, list(facts)))
    return {
        "market": market,
        "cutoff": cutoff.isoformat(),
        "items": items,
        "snapshot_digest": digest([UNIVERSE, market, cutoff, [i["item_digest"] for i in items]]),
    }


def read_snapshot(db: Session, snapshot_id: int) -> dict[str, Any]:
    snapshot = db.get(DecisionSnapshot, snapshot_id)
    if not snapshot or snapshot.universe_definition_version != UNIVERSE:
        raise ValueError("快照不存在")
    items = []
    for row in db.scalars(
        select(SnapshotItem).filter_by(snapshot_id=snapshot_id).order_by(SnapshotItem.id)
    ):
        security = db.get_one(Security, row.security_id)
        bar = db.get_one(MarketBar, row.latest_bar_id) if row.latest_bar_id else None
        facts = [db.get_one(FundamentalFact, i) for i in row.selected_fundamental_ids]
        item = _item(security, bar, facts)
        if item["item_digest"] != row.item_digest or row.issuer_id != security.issuer_id:
            raise RuntimeError("快照项校验失败")
        items.append(item)
    if len(items) != snapshot.item_count or snapshot.snapshot_digest != digest(
        [
            snapshot.universe_definition_version,
            snapshot.market,
            snapshot.decision_cutoff_at,
            [i["item_digest"] for i in items],
        ]
    ):
        raise RuntimeError("快照完整性校验失败")
    return {
        "market": snapshot.market,
        "cutoff": snapshot.decision_cutoff_at.isoformat(),
        "items": items,
        "snapshot_digest": snapshot.snapshot_digest,
    }


class SnapshotConflict(ValueError):
    """只包含可直接展示的合成数据诊断。"""

    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code


def _checked_inputs(
    db: Session, market: str, cutoff: datetime, existing: DecisionSnapshot | None
) -> dict[str, Any]:
    phase = missing_phase(db, market, cutoff)
    if phase:
        raise SnapshotConflict(
            "missing_batch",
            f"该截止点缺少合成批次，请先调用 POST /api/v1/snapshots/seed?phase={phase} 再重试。",
        )
    data = as_of(db, market, cutoff)
    if existing and existing.snapshot_digest != data["snapshot_digest"]:
        raise SnapshotConflict(
            "snapshot_conflict",
            "已冻结的快照与截止点重查摘要不一致，原记录已保留。"
            f"请用 GET /api/v1/snapshots/{existing.id} 回读旧版，"
            "用 GET /api/v1/snapshots/as-of 核对补导结果，"
            "在独立空库重新冻结或运行 bash scripts/verify_compose_e2e.sh 验证。",
        )
    return data


def freeze(db: Session, market: str, cutoff: datetime) -> int:
    if cutoff.tzinfo is None:
        raise ValueError("截止点必须带时区")
    db.execute(text("SELECT pg_advisory_xact_lock(1001)"))
    key = digest([UNIVERSE, market, cutoff.astimezone(UTC)])
    existing = db.scalar(select(DecisionSnapshot).filter_by(snapshot_key=key))
    data = _checked_inputs(db, market, cutoff, existing)
    if existing:
        return existing.id
    if not data["items"]:
        raise ValueError("股票池为空，请先导入合成数据")
    snapshot = DecisionSnapshot(
        snapshot_key=key,
        market=market,
        decision_cutoff_at=cutoff,
        universe_definition_version=UNIVERSE,
        item_count=len(data["items"]),
        snapshot_digest=data["snapshot_digest"],
        is_synthetic=True,
    )
    db.add(snapshot)
    db.flush()
    for item in data["items"]:
        db.add(
            SnapshotItem(
                snapshot_id=snapshot.id,
                security_id=item["security_id"],
                issuer_id=item["issuer_id"],
                latest_bar_id=item["latest_bar_id"],
                selected_fundamental_ids=[f["id"] for f in item["facts"]],
                item_digest=item["item_digest"],
            )
        )
    db.flush()
    return snapshot.id


def baseline(db: Session, snapshot_id: int) -> dict[str, Any]:
    data = read_snapshot(db, snapshot_id)
    # 旧版提前冻结的记录仍可审计，但不可据此生成新的基线。
    snapshot = db.get_one(DecisionSnapshot, snapshot_id)
    _checked_inputs(db, snapshot.market, snapshot.decision_cutoff_at, snapshot)
    scores = {}
    for item in data["items"]:
        if item["latest_bar_id"] is None or not item["facts"]:
            continue
        bar = db.get_one(MarketBar, item["latest_bar_id"])
        facts = [db.get_one(FundamentalFact, f["id"]) for f in item["facts"]]
        latest = max(facts, key=lambda f: f.period_end)
        # 两个独立分量，仅验证合成输入的确定性。
        scores[item["ticker"]] = {
            "price": str(bar.close / bar.open - 1),
            "fundamental": str(latest.metric_value),
        }
    if not scores:
        raise ValueError("快照缺少基线输入")
    config = digest(["price_plus_fundamental", "demo-v1", False])
    result = digest([data["snapshot_digest"], __version__, config, scores])
    db.add(
        BaselineRun(
            run_key=uuid4().hex,
            decision_snapshot_id=snapshot_id,
            strategy_arm="price_plus_fundamental",
            model_enabled=False,
            code_version=__version__,
            config_hash=config,
            status="succeeded",
            result_digest=result,
            metrics_json=scores,
        )
    )
    db.flush()
    return {"result_digest": result, "scores": scores, "model_enabled": False}


def verify_pit(db: Session) -> dict[str, Any]:
    seed(db)
    old_id = freeze(db, "HK", T1)
    first = read_snapshot(db, old_id)
    seed(db, "later")
    new_id = freeze(db, "HK", T2)
    later = read_snapshot(db, new_id)
    before = first["items"][0]["facts"]
    after = later["items"][0]["facts"]
    dual = as_of(db, "CN_A", T1)["items"][0]
    if not (
        first == read_snapshot(db, old_id) == as_of(db, "HK", T1)
        and len(before) == 1
        and before[0]["revision_no"] == 1
        and dual["facts"] == before
        and len(after) == 2
        and after[0]["revision_no"] == 2
        and after[0]["supersedes_id"] == before[0]["id"]
        and before[0]["value"] != after[0]["value"]
    ):
        raise RuntimeError("截止点或修订链校验失败")
    # 在保存点内停用运行时，验证完成后恢复原配置。
    guard = db.begin_nested()
    for runtime in db.scalars(select(ModelRuntime).where(ModelRuntime.is_enabled)):
        runtime.is_enabled = False
    db.flush()
    disabled = baseline(db, old_id)
    if disabled != baseline(db, old_id):
        raise RuntimeError("关模型基线计算不可复现")
    guard.rollback()
    if disabled != baseline(db, old_id) or disabled != baseline(db, old_id):
        raise RuntimeError("基线计算不可复现")
    return {
        "t1": first["snapshot_digest"],
        "t2": later["snapshot_digest"],
        "old_unchanged": True,
        "revision_chain": [1, 2],
        "models_off_digest": disabled["result_digest"],
    }
