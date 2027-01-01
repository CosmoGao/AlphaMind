"""研究读取接口。市场、交易日、知识截止点与数据分级共同限定证据范围。"""

import re
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphamind.db.models import DecisionSnapshot, HistorySnapshot
from alphamind.domain.pit import SnapshotConflict
from alphamind.domain.synthetic import digest
from alphamind.sources.common import SourceError
from alphamind.sources.contracts import (
    CURRENCIES,
    HALF_DAY_CLOSE,
    REGULAR_CLOSE,
    ZONES,
    Market,
    instant,
)

from .contracts import FEEDS, Dataset
from .store import Row, group, lock, records, timeline

VERSION = "history-v1"


def parse_cutoff(market: Market, value: str) -> datetime:
    """无偏移表示市场当地时间。夏令时切换时，跳过或重复的当地时刻需显式指定偏移。"""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?", value):
        try:
            local = datetime.fromisoformat(value)
            zone = ZoneInfo(ZONES[market])
            candidates = {local.replace(tzinfo=zone, fold=fold).astimezone(UTC) for fold in (0, 1)}
            if len(candidates) == 1:
                return candidates.pop()
        except (ValueError, OverflowError):
            pass
    else:
        try:
            cutoff = instant(value)
            cutoff.astimezone(ZoneInfo(ZONES[market]))
            return cutoff
        except (SourceError, OverflowError):
            pass
    raise SnapshotConflict("invalid_time", "截止时间无效或处在夏令时切换区间，请核对市场当地时间。")


def _indexed(rows: Sequence[Row], key: str, order: str) -> dict[str, list[Row]]:
    result: dict[str, list[Row]] = defaultdict(list)
    for row in sorted(rows, key=lambda r: r[order]):
        result[row[key]].append(row)
    return result


def _bars(by: dict[str, list[Row]], calendar: dict[str, Row], market: str) -> dict[str, list[Row]]:
    """按各日当时可见的历史映射检查日线。缺日历、证券或半日依据时不作推断。"""
    bars = _indexed(by["daily"], "trade_date", "trade_date")
    result: dict[str, list[Row]] = defaultdict(list)
    for day, active in timeline(by["listing"] + by["daily"]):
        session = calendar.get(day, {}).get("session")
        if session not in ("half", "regular"):
            continue
        close = (HALF_DAY_CLOSE if session == "half" else REGULAR_CLOSE)[market]
        for bar in bars[day]:
            listing = active.get(bar["security_id"])
            published = instant(bar["published_at"]).astimezone(ZoneInfo(ZONES[market]))
            if (
                listing
                and listing["state"] == "active"
                and listing["ticker"] == bar["source_symbol"]
                and (published.date().isoformat() > day or published.time() >= close)
            ):
                # 浏览器以字符串显示大股数，保留原整数供程序计算。
                result[bar["security_id"]].append({**bar, "volume_text": str(bar["volume"])})
    return result


def _batches(rows: list[Row]) -> list[Row]:
    # 仅统计已选版本，避免暴露未来更正、该批原始总行数和其他日期的成分。
    result: dict[int, Row] = {}
    for row in rows:
        bid = row["batch_id"]
        if bid not in result:
            result[bid] = {
                key: row[key] for key in ("batch_id", "kind", "source_key", "grant_id", "layout")
            }
            result[bid].update(selected=0, latest_available_at=row["available_at"])
        batch = result[bid]
        batch["selected"] += 1
        if instant(batch["latest_available_at"]) < instant(row["available_at"]):
            batch["latest_available_at"] = row["available_at"]
    return [result[i] for i in sorted(result)]


def _aggregate(rows: list[Row], dataset: Dataset, market: str, day: date, cutoff: datetime) -> Row:
    by = group(rows)
    target = day.isoformat()
    calendar = {r["effective_date"]: r for r in by["calendar"]}
    session = calendar.get(target)
    gaps = [f"missing_{kind}" for kind in FEEDS if not by[kind]]
    if not session:
        gaps.append("missing_session")
    elif session["session"] == "closed":
        gaps.append("market_closed")
    bars = _bars(by, calendar, market)
    if sum(map(len, bars.values())) < len(by["daily"]):
        gaps.append("unverified_daily")
    actions = _indexed(by["action"], "security_id", "effective_date")
    industries = _indexed(by["industry"], "security_id", "effective_date")
    facts = _indexed(by["fact"], "issuer_id", "period_end")
    listings = _indexed(by["listing"], "security_id", "effective_date")
    items = []
    delisted = []
    for security, history in listings.items():
        listing = history[-1]
        if listing["state"] == "delisted":
            delisted.append(listing)
            continue
        if not session or session["session"] == "closed":
            continue
        issuer = listing["issuer_id"]
        industry = industries[security][-1] if industries[security] else None
        if industry and industry["valid_until"] and industry["valid_until"] <= target:
            industry = None
        bar = (
            bars[security][-1]
            if bars[security] and bars[security][-1]["trade_date"] == target
            else None
        )
        missing = []
        if not industry or not industry["industry"]:
            missing.append("missing_industry")
        if not bar:
            missing.append("suspended" if listing["state"] == "suspended" else "missing_daily")
        if not facts[issuer]:
            missing.append("missing_fact")
        if not actions[security]:
            missing.append("missing_action")
        items.append(
            {
                "security_id": security,
                "issuer_id": issuer,
                "ticker": listing["ticker"],
                "listing": listing,
                "listing_history": history,
                "industry": industry,
                "bar": bar,
                "bars": bars[security],
                "facts": facts[issuer],
                "actions": actions[security],
                "gaps": missing,
            }
        )
    items.sort(key=lambda item: (item["ticker"], item["security_id"]))
    if session and session["session"] != "closed" and not items:
        gaps.append("empty_universe")
    coverage = {
        "listed": len(items),
        "active": sum(i["listing"]["state"] == "active" for i in items),
        "daily": sum(i["bar"] is not None for i in items),
        "fact": sum(bool(i["facts"]) for i in items),
        "industry": sum(bool(i["industry"] and i["industry"]["industry"]) for i in items),
        "action": sum(bool(i["actions"]) for i in items),
    }
    zone = ZONES[market]
    result: Row = {
        "version": VERSION,
        "market": market,
        "data_class": dataset,
        "trade_date": target,
        "cutoff": cutoff.astimezone(UTC).isoformat(),
        "local_cutoff": cutoff.astimezone(ZoneInfo(zone)).isoformat(),
        "timezone": zone,
        "currency": CURRENCIES[market],
        "adjustment": "raw",
        "volume_unit": "shares",
        "calendar": session,
        "sessions": [calendar[d] for d in sorted(calendar)],
        "items": items,
        "delisted": delisted,
        "coverage": coverage,
        "gaps": gaps,
        "visible_records": {kind: len(by[kind]) for kind in FEEDS},
        "batches": _batches(rows),
    }
    # 按逻辑键排序的版本摘要可跨空库复现，不依赖自增编号或拆批方式。
    result["snapshot_digest"] = digest(
        [VERSION, dataset, market, target, result["cutoff"], [r["record_hash"] for r in rows]]
    )
    return result


def validate_cutoff(market: Market, day: date, cutoff: datetime) -> None:
    if cutoff.utcoffset() is None or day > cutoff.astimezone(ZoneInfo(ZONES[market])).date():
        raise SnapshotConflict("invalid_cutoff", "截止时间须不早于市场当地交易日。")


def _query(
    db: Session, dataset: Dataset, market: Market, day: date, cutoff: datetime
) -> tuple[Row, list[int]]:
    validate_cutoff(market, day, cutoff)
    rows = records(db, dataset, market, day=day, cutoff=cutoff)
    return _aggregate(rows, dataset, market, day, cutoff), [r["id"] for r in rows]


def as_of(db: Session, dataset: Dataset, market: Market, day: date, cutoff: datetime) -> Row:
    return _query(db, dataset, market, day, cutoff)[0]


def freeze(
    db: Session,
    dataset: Dataset,
    market: Market,
    day: date,
    cutoff: datetime,
    expected_digest: str | None = None,
) -> int:
    lock(db)
    result, ids = _query(db, dataset, market, day, cutoff)
    if not result["items"]:
        raise SnapshotConflict("empty_universe", "当日缺少可见交易日历或成分，无法冻结空股票池。")
    fingerprint = result["snapshot_digest"]
    if expected_digest is not None and expected_digest != fingerprint:
        raise SnapshotConflict("snapshot_conflict", "证据已变化，请重新查询后再冻结。")
    key = digest([VERSION, fingerprint])
    existing = db.scalar(select(DecisionSnapshot).filter_by(snapshot_key=key))
    if existing:
        return existing.id
    snapshot = DecisionSnapshot(
        market=market,
        decision_cutoff_at=cutoff,
        universe_definition_version=VERSION,
        snapshot_digest=fingerprint,
        snapshot_key=key,
        is_synthetic=dataset == "synthetic",
        item_count=len(result["items"]),
    )
    db.add(snapshot)
    db.flush()
    db.add(HistorySnapshot(snapshot_id=snapshot.id, trade_date=day, record_ids=ids))
    db.flush()
    return snapshot.id


def read_snapshot(db: Session, snapshot_id: int) -> dict[str, Any]:
    """只按冻结清单重组，返回含证据、币种、修订和缺口的全市场视图。"""
    return snapshot_evidence(db, snapshot_id)[0]


def snapshot_evidence(db: Session, snapshot_id: int) -> tuple[Row, list[Row]]:
    """审计也需清单内已退市证券的历版状态、行业和日线，不能只遍历当日成分。"""
    snapshot = db.get(DecisionSnapshot, snapshot_id)
    manifest = db.scalar(select(HistorySnapshot).filter_by(snapshot_id=snapshot_id))
    if not snapshot or snapshot.universe_definition_version != VERSION or not manifest:
        raise SnapshotConflict("unknown_snapshot", "未找到数据中心快照，请核对编号。")
    dataset: Dataset = "synthetic" if snapshot.is_synthetic else "verified_real"
    rows = records(db, dataset, snapshot.market, ids=manifest.record_ids)
    result = _aggregate(
        rows, dataset, snapshot.market, manifest.trade_date, snapshot.decision_cutoff_at
    )
    if (
        [r["id"] for r in rows] != manifest.record_ids
        or result["snapshot_digest"] != snapshot.snapshot_digest
        or len(result["items"]) != snapshot.item_count
    ):
        raise SnapshotConflict("digest_mismatch", "冻结记录校验失败，请核查历史库。")
    return result, rows
