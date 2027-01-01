"""只追加存储。图表与目录只读取投影，明细由数据库按日、按页截取。"""

from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction
from typing import Any

from sqlalchemy import func, insert, select, text
from sqlalchemy.orm import Session

from alphamind.db.models import BacktestArmRun as Arm
from alphamind.db.models import BacktestDay as Day
from alphamind.db.models import BacktestDecision as Decision
from alphamind.db.models import BacktestExperiment as Experiment
from alphamind.db.models import BacktestOrder as Order

from .contracts import GROUPS
from .engine import run
from .synthetic import synthetic


class NotFound(LookupError):
    pass


type Row = dict[str, Any]
SERIES = ("day", "nav", "drawdown", "attribution")
HEADER = (
    "id",
    "experiment_id",
    "data_class",
    "market",
    "is_valid",
    "result_digest",
    "eligible_for_real_experiment",
    "created_at",
)


def _arm_summary(arm: Row, base: Row) -> Row:
    stats = arm["oos"]
    result = {k: v for k, v in arm.items() if k not in ("weekly", "daily", "orders")}
    with localcontext() as ctx:
        ctx.prec = 50
        for key in ("sharpe", "drawdown"):
            a, b = stats[key], base[key]
            result[key + "_delta"] = str(Decimal(a) - Decimal(b)) if None not in (a, b) else None
        result["positive_years"] = sum(
            Decimal(value) > Decimal(base["yearly"][year])
            for year, value in stats["yearly"].items()
            if year in base["yearly"]
        )
        # 超长有理数只在服务端做除法。原分数保留，供复核。
        if arm["mean_turnover"] is not None:
            q = Fraction(arm["mean_turnover"])
            result["turnover_decimal"] = str(Decimal(q.numerator) / q.denominator)
    return {
        **result,
        "days": len(arm["daily"]),
        "weeks": len(arm["weekly"]),
        "order_count": len(arm["orders"]),
    }


def _store_arm(db: Session, experiment: int, arm: Row, base: Row) -> None:
    item = Arm(
        experiment_db_id=experiment,
        strategy_arm=arm["group"],
        cost_multiplier=arm["cost_multiplier"],
        input_digest=arm["input_digest"],
        summary_json=_arm_summary(arm, base),
        weekly_json=arm["weekly"],
    )
    db.add(item)
    db.flush()
    if arm["daily"]:
        db.execute(
            insert(Day),
            [
                {
                    "arm_id": item.id,
                    "day": date.fromisoformat(d["day"]),
                    "series_json": {k: d[k] for k in SERIES},
                    "holdings_json": {k: v for k, v in d.items() if k not in SERIES},
                }
                for d in arm["daily"]
            ],
        )
    orders = []
    for i, order in enumerate(arm["orders"]):
        fill = order["fill"]
        status = "rejected" if not fill["filled"] else "partial" if fill["unfilled"] else "filled"
        orders.append(
            {
                "arm_id": item.id,
                "order_index": i,
                "day": date.fromisoformat(order["day"]),
                "status": status,
                "order_json": order,
            }
        )
    if orders:
        db.execute(insert(Order), orders)


def save(db: Session, report: Row, *, evidence: Row | None = None) -> int:
    db.execute(text("SELECT pg_advisory_xact_lock(1005)"))
    existing = db.scalar(select(Experiment).filter_by(experiment_id=report["experiment_id"]))
    if existing:
        if existing.result_digest != report["result_digest"]:
            raise ValueError("experiment_conflict")
        return existing.id

    manifest = {k: v for k, v in report.items() if k not in ("runs", "decisions")}
    if report["data_class"] == "verified_real":
        if not evidence or report["blocking_reasons"] or not report["eligible_for_real_experiment"]:
            raise ValueError("real_experiment_blocked")
        manifest["audit"] = evidence
    row = Experiment(
        experiment_id=report["experiment_id"],
        data_class=report["data_class"],
        market=report["config"]["market"],
        config_hash=report["config_hash"],
        input_digest=report["input_digest"],
        result_digest=report["result_digest"],
        eligible_for_real_experiment=report["eligible_for_real_experiment"],
        model_enabled=report["config"]["model_enabled"],
        is_valid=report["verdict"]["valid"],
        manifest_json=manifest,
    )
    db.add(row)
    db.flush()
    bases = {a["cost_multiplier"]: a["oos"] for a in report["runs"] if a["group"] == GROUPS[0]}
    for arm in report["runs"]:
        _store_arm(db, row.id, arm, bases[arm["cost_multiplier"]])
    if report["decisions"]:
        db.execute(
            insert(Decision),
            [
                {
                    "experiment_db_id": row.id,
                    "decision_index": i,
                    "day": date.fromisoformat(d["day"]),
                    "decision_json": d,
                }
                for i, d in enumerate(report["decisions"])
            ],
        )
    return row.id


def demo(db: Session, missing_liquidation: bool = False) -> Row:
    report = run(synthetic(missing_liquidation=missing_liquidation))
    return summary(db, save(db, report))


def catalog(
    db: Session,
    data_class: str | None = None,
    market: str | None = None,
    page: int = 1,
    page_size: int = 25,
) -> Row:
    query = select(*(getattr(Experiment, k) for k in HEADER))
    if market:
        query = query.where(Experiment.market == market)
    if data_class:
        query = query.where(Experiment.data_class == data_class)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    items = db.execute(
        query.order_by(Experiment.id.desc()).offset((page - 1) * page_size).limit(page_size)
    ).mappings()
    return {"total": total, "page": page, "page_size": page_size, "items": [dict(r) for r in items]}


def summary(db: Session, key: int) -> Row:
    row = db.get(Experiment, key)
    if not row:
        raise NotFound
    runs = db.scalars(select(Arm.summary_json).where(Arm.experiment_db_id == key).order_by(Arm.id))
    manifest = row.manifest_json.copy()
    plans = manifest.pop("calendar_plans")
    return {
        **manifest,
        "id": key,
        "market": row.market,
        "is_valid": row.is_valid,
        "calendar_plan_count": len(plans),
        "runs": list(runs),
    }


def series(db: Session, key: int, cost: int) -> Row:
    stmt = (
        select(Arm.strategy_arm, Day.series_json)
        .join(Day)
        .where(Arm.experiment_db_id == key, Arm.cost_multiplier == cost)
        .order_by(Arm.id, Day.day)
    )
    groups: dict[str, list[Row]] = {}
    for group, point in db.execute(stmt):
        groups.setdefault(group, []).append(point)
    if not groups:
        raise NotFound
    return {"cost_multiplier": cost, "groups": groups}


def _arm(db: Session, key: int, group: str, cost: int) -> int:
    arm = db.scalar(
        select(Arm.id).filter_by(experiment_db_id=key, strategy_arm=group, cost_multiplier=cost)
    )
    if arm is None:
        raise NotFound
    return arm


def holdings(db: Session, key: int, group: str, cost: int, day: date | None) -> Row:
    query = select(Day).where(Day.arm_id == _arm(db, key, group, cost))
    if day:
        query = query.where(Day.day == day)
    row = db.scalar(query.order_by(Day.day.desc()).limit(1))
    if not row:
        raise NotFound
    result = {**row.series_json, **row.holdings_json}
    with localcontext() as ctx:
        ctx.prec = 50
        result["weights"] = {
            s: str(Decimal(v) / Decimal(result["nav"]))
            for s, v in result["position_values"].items()
        }
    return result


def orders(
    db: Session,
    key: int,
    group: str,
    cost: int,
    day: date | None,
    status: str | None,
    reason: str | None,
    page: int,
    page_size: int,
) -> Row:
    query = select(Order).where(Order.arm_id == _arm(db, key, group, cost))
    if reason:
        query = query.where(Order.order_json["fill"]["reasons"].contains([reason]))
    if status == "unfilled":
        query = query.where(Order.status != "filled")
    elif status:
        query = query.where(Order.status == status)
    if day:
        query = query.where(Order.day == day)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.scalars(
        query.order_by(Order.order_index.desc()).offset((page - 1) * page_size).limit(page_size)
    )
    return {
        "page": page,
        "page_size": page_size,
        "total": total,
        "items": [{**r.order_json, "status": r.status} for r in rows],
    }


def decisions(db: Session, key: int, page: int, page_size: int) -> Row:
    query = select(Decision).where(Decision.experiment_db_id == key)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    if not total and not db.get(Experiment, key):
        raise NotFound
    rows = db.scalars(
        query.order_by(Decision.decision_index.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return {
        "page": page,
        "page_size": page_size,
        "total": total,
        "items": [r.decision_json for r in rows],
    }


def decision(db: Session, key: int, day: date) -> Row:
    d = db.scalar(select(Decision.decision_json).filter_by(experiment_db_id=key, day=day))
    experiment = db.get(Experiment, key)
    if not d or not experiment:
        raise NotFound
    # 由三组已冻结分数反解百分位，避免在前端二次排名或提前舍入。
    p, pf, pi = (dict(d["rankings"][g]) for g in GROUPS[:3])
    factors = {
        s: {
            "P": p[s],
            "F": str(2 * Fraction(pf[s]) - Fraction(p[s])),
            "I": str(2 * Fraction(pi[s]) - Fraction(p[s])),
        }
        for s in p
    }
    manifest = experiment.manifest_json
    evidence = {
        k: manifest[k]
        for k in (
            "batches",
            "fee_digest",
            "calendar_plans_digest",
            "calendar_digest",
            "industry_digest",
            "commit",
            "lock_digest",
        )
    }
    ref = manifest.get("audit", {}).get("by_day", {}).get(d["day"])
    evidence["snapshot"] = ref
    evidence["calendar_plans"] = [r for r in manifest["calendar_plans"] if r["snapshot_ref"] == ref]
    return {**d, "factors": factors, "evidence": evidence}
