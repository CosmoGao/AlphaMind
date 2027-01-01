"""管理员只指定冻结引用。以末日完整清单审计全窗，早期快照逐一核对，不用末日数据选股。"""

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, TypeAdapter
from sqlalchemy.orm import Session

from alphamind.domain.history import query
from alphamind.domain.history import store as history
from alphamind.domain.history.contracts import FEEDS, Access
from alphamind.domain.synthetic import digest
from alphamind.sources.audit import Audit, audit
from alphamind.sources.common import SourceError
from alphamind.sources.contracts import Market, StrictModel, instant
from alphamind.sources.fees import FeeGrant
from alphamind.sources.files import read_object

from . import from_history, run
from .store import Row, save, summary

Hash = Annotated[str, Field(pattern="^[a-f0-9]{64}$")]
Identifier = Annotated[int, Field(ge=1, le=2**31 - 1)]


class Reference(StrictModel):
    id: Identifier
    snapshot_digest: Hash


class Replay(StrictModel):
    data_class: Literal["verified_real"] = "verified_real"
    market: Market
    snapshots: list[Reference] = Field(default_factory=list, max_length=5000)
    fee_digest: Hash | None = None


class Blocked(ValueError):
    def __init__(self) -> None:
        super().__init__("实源准入失败，请核对授权、年度覆盖、逐日快照、日历计划和费表摘要。")


def check(report: Row, request: Replay) -> None:
    if (
        report.get("eligible_for_real_experiment") is not True
        or report.get("blocking_reasons") != []
        or not report.get("verified_real_batches")
        or not request.fee_digest
        or report.get("fee_digest") != request.fee_digest
        or report.get("snapshot_digest") != request.snapshots[-1].snapshot_digest
        or not report.get("batch_refs")
    ):
        raise Blocked
    kinds = {*FEEDS, "fee"}
    grants = report["permissions"]
    if {g["kind"] for g in grants} != kinds:
        raise Blocked
    for grant in grants:
        if grant["market"] != request.market:
            raise Blocked
        model = FeeGrant if grant["kind"] == "fee" else Access
        model.model_validate(grant).check("verified_real")
    covered = set()
    for row in report["coverage"]:
        if (
            row["market"] != request.market
            or not row["control_id"]
            or row["expected"] != row["actual"]
            or row["valid"] != row["actual"]
            or row["permissions"] != [g for g in grants if g["kind"] == row["kind"]]
        ):
            raise Blocked
        covered.add((row["year"], row["stratum"], row["kind"]))
    if not all(
        (y, s, k) in covered
        for y in range(2019, 2026)
        for s in ("listed", "delisted")
        for k in kinds
    ):
        raise Blocked


def _plans(db: Session, root: Path, market: Market) -> dict[str, list[Row]]:
    path = root / "plans.json"
    if not path.exists():
        return {}
    refs = TypeAdapter(dict[Hash, list[Identifier]]).validate_python(read_object(path), strict=True)
    plans = {}
    for fingerprint, ids in refs.items():
        rows = history.records(db, "verified_real", market, ids=ids)
        if len(rows) != len(ids):
            raise Blocked
        plans[fingerprint] = rows
    return plans


def _replay(db: Session, request: Replay, root: Path) -> Row:
    terminal = request.snapshots[-1]
    fees = root / "fees.json"
    report = audit(db=db, snapshot_id=terminal.id, fees=fees, controls=root / "controls.json")
    check(report, request)
    by_day: dict[str, str] = {}
    terminal_view = query.read_snapshot(db, terminal.id)
    # 绑定二次读取的实际费表及授权，防止审计与回放之间文件被替换。
    loaded = Audit(cutoff=instant(terminal_view["cutoff"]))
    loaded.read_fees(fees, "verified_real")
    rows = [f.model_dump(mode="json") for f in loaded.fees]
    if (
        not rows
        or digest(rows) != request.fee_digest
        or loaded.grants != [g for g in report["permissions"] if g["kind"] == "fee"]
    ):
        raise Blocked

    def views() -> Iterator[Row]:
        for ref in request.snapshots:
            view = terminal_view if ref == terminal else query.read_snapshot(db, ref.id)
            if (
                view["snapshot_digest"] != ref.snapshot_digest
                or view["market"] != request.market
                or view["data_class"] != "verified_real"
            ):
                raise Blocked
            by_day[view["trade_date"]] = f"{ref.id}:{ref.snapshot_digest}"
            yield {**view, "id": ref.id}

    data = from_history(
        views(), rows, audit=report, calendar_plans=_plans(db, root, request.market)
    )
    if not set(data.batches).issubset(report["batch_refs"]):
        raise Blocked
    evidence = {
        "by_day": by_day,
        "fee_digest": report["fee_digest"],
        "snapshot_digest": report["snapshot_digest"],
        "coverage_digest": digest(report["coverage"]),
        "permissions": report["permissions"],
    }
    return summary(db, save(db, run(data), evidence=evidence))


def replay(db: Session, request: Replay) -> Row:
    directory = os.getenv("ALPHAMIND_BACKTEST_INPUTS")
    if not directory or not request.snapshots or not request.fee_digest:
        raise Blocked
    try:
        return _replay(db, request, Path(directory))
    except (ValueError, SourceError, ArithmeticError, OSError, LookupError):
        raise Blocked from None
