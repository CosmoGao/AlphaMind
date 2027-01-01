"""跨批去重与历史身份核验。导入方一次提交多份文件，冲突时回滚整个保存点。"""

import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import date, datetime
from itertools import groupby
from operator import itemgetter
from typing import Any

from sqlalchemy import ARRAY, Integer, any_, bindparam, case, func, select, text
from sqlalchemy.orm import Session

from alphamind.db.models import HistoryBatch, HistoryRecord
from alphamind.domain.synthetic import digest
from alphamind.sources.common import SourceError
from alphamind.sources.contracts import SEC_ACCESSION, SEC_CIK, Daily, Fact, instant

from .contracts import FEEDS, Access, Dataset, Entry

type Row = dict[str, Any]


def lock(db: Session) -> None:
    db.execute(text("SELECT pg_advisory_xact_lock(1003)"))


def records(
    db: Session,
    dataset: Dataset,
    market: str,
    *,
    day: date | None = None,
    cutoff: datetime | None = None,
    ids: list[int] | None = None,
    kind: str | None = None,
) -> list[Row]:
    """一条语句读一致视图。按 ID 回读不再按时点选版，也不混入后来补录的批次。"""
    r, b = HistoryRecord, HistoryBatch
    stmt = select(r, b).join(b).where(b.data_class == dataset, b.market == market)
    if ids is not None:
        stmt = stmt.where(r.id == any_(bindparam("ids", ids, type_=ARRAY(Integer))))
    else:
        if day is not None:
            stmt = stmt.where(r.effective_date <= day)
        if cutoff is not None:
            stmt = stmt.where(r.available_at <= cutoff, r.published_at <= cutoff)
        if kind:
            stmt = stmt.where(b.kind == kind)
        stmt = stmt.distinct(r.logical_key)
    stmt = stmt.order_by(r.logical_key, r.revision_no.desc())
    result = []
    for record, batch in db.execute(stmt):
        result.append(
            {
                **record.payload,
                "id": record.id,
                "supersedes_id": record.supersedes_id,
                "record_hash": record.record_hash,
                "batch_id": batch.id,
                "grant_id": batch.permissions["evidence_id"],
                "layout": batch.layout,
            }
        )
    return result


def _day(row: Entry) -> date:
    if isinstance(row, Daily):
        return row.trade_date
    if isinstance(row, Fact):
        return row.period_end
    return row.effective_date


def _logical_key(dataset: Dataset, row: Entry) -> str:
    return digest([dataset, row.market, row.kind, row.key])


def accepted_daily_hash(db: Session, dataset: Dataset, row: Daily) -> str | None:
    """只查指定版次，重放原版时不能取同键的最新修订。"""
    return db.scalar(
        select(HistoryRecord.record_hash).where(
            HistoryRecord.logical_key == _logical_key(dataset, row),
            HistoryRecord.revision_no == row.revision_no,
        )
    )


def append_batch(
    db: Session,
    access: Access,
    dataset: Dataset,
    layout: str,
    rows: Sequence[Entry],
) -> dict[str, int]:
    access.check(dataset)
    keyed = []
    for row in rows:
        if (row.source_key, row.market, row.kind) != (
            access.source_key,
            access.market,
            access.kind,
        ):
            raise SourceError("scope_mismatch")
        # 同一明确口径的事实只接受一条权威来源链。不同来源争用同键时拒绝静默覆盖。
        key = _logical_key(dataset, row)
        keyed.append((key, row.revision_no, row))
    keyed.sort(key=lambda item: item[:2])
    existing = {
        (r.logical_key, r.revision_no): r
        for r in db.scalars(
            select(HistoryRecord).where(HistoryRecord.logical_key.in_({k for k, _, _ in keyed}))
        )
    }
    new = []
    for key, rev, row in keyed:
        prior = existing.get((key, rev))
        if prior and prior.record_hash != row.record_hash:
            raise SourceError("version_conflict")
        if not prior:
            new.append((key, rev, row))
    counts = {"inserted": len(new), "duplicates": len(rows) - len(new)}
    if not new:
        return counts
    batch = HistoryBatch(
        data_class=dataset,
        market=access.market,
        kind=access.kind,
        source_key=access.source_key,
        permissions=access.model_dump(),
        layout=layout,
        batch_digest=digest([r.record_hash for _, _, r in keyed]),
        row_count=len(rows),
        inserted=len(new),
    )
    db.add(batch)
    db.flush()
    # 按版次批量写入，先拿到上一版的数据库 ID。
    versions: dict[int, list[tuple[str, Entry]]] = defaultdict(list)
    for key, rev, row in new:
        versions[rev].append((key, row))
    for rev in sorted(versions):
        for key, row in versions[rev]:
            prev = existing.get((key, rev - 1))
            payload = row.model_dump(mode="json", exclude={"record_hash"})
            if rev > 1 and (
                not prev
                or prev.payload["source_version"] != row.supersedes
                or prev.payload.get("issuer_id") != payload.get("issuer_id")
            ):
                raise SourceError("invalid_revision")
            record = HistoryRecord(
                logical_key=key,
                revision_no=rev,
                supersedes_id=prev.id if prev else None,
                effective_date=_day(row),
                record_hash=row.record_hash,
                batch_id=batch.id,
                published_at=row.published_at,
                available_at=row.available_at,
                collected_at=row.collected_at,
                payload=payload,
            )
            db.add(record)
            existing[key, rev] = record
        db.flush()
    return counts


def group(rows: Iterable[Row]) -> dict[str, list[Row]]:
    grouped: dict[str, list[Row]] = defaultdict(list)
    for row in rows:
        grouped[row["kind"]].append(row)
    return grouped


def timeline(rows: Sequence[Row]) -> Iterable[tuple[str, dict[str, Row]]]:
    """同日先释放旧代码再应用变更，允许退市后复用代码。"""
    events: dict[str, list[Row]] = defaultdict(list)
    for row in rows:
        events[row.get("trade_date") or row["effective_date"]].append(row)
    active: dict[str, Row] = {}
    symbols: dict[str, str] = {}
    for day in sorted(events):
        changes = [r for r in events[day] if r["kind"] == "listing"]
        for row in changes:
            if old := active.pop(row["security_id"], None):
                del symbols[old["ticker"]]
        for row in changes:
            if row["state"] == "delisted":
                continue
            if row["ticker"] in symbols:
                raise SourceError("ticker_conflict")
            active[row["security_id"]] = row
            symbols[row["ticker"]] = row["security_id"]
        yield day, active


FILING_FIELDS = (
    "form_type",
    "fiscal_year",
    "fiscal_period",
    "filed_date",
    "accepted_at",
    "period_end",
)


def validate_filings(
    rows: Iterable[Row], *, require_evidence: bool = False
) -> set[tuple[str, str]]:
    """按申报而非证券核对历版 SUB。一份申报可用于多个证券、指标和来源。"""
    filings: dict[str, Row] = defaultdict(dict)
    owners: dict[str, str] = {}
    symbols = set()
    for row in rows:
        if row["kind"] not in ("fact", "industry") or row["market"] != "US":
            continue
        adsh = row["source_version"]
        if not re.fullmatch(SEC_ACCESSION, adsh):
            continue
        sub = row.get("sec_sub")
        issuer = row["issuer_id"]
        identity = {"issuer_id": issuer}
        # 旧投影缺少原件字段仍能回读，不能据此通过实证审计。
        if (
            require_evidence
            and not sub
            and (row.get("layout") == "sec_fsds" or row.get("taxonomy") == "SEC-SIC")
        ):
            raise SourceError("missing_sec_identity")
        if sub:
            if require_evidence and (
                any(row.get(k) is None for k in FILING_FIELDS)
                or (row["kind"] == "industry" and not row.get("period_start"))
            ):
                raise SourceError("missing_filing_evidence")
            identity.update(sub)
        elif row["kind"] == "fact" and re.fullmatch(SEC_CIK, row["source_symbol"]):
            # M1 的标准布局和 sec_revenues 不含 SIC，仍按 CIK 核对归属。
            identity["cik"] = row["source_symbol"]
        elif row.get("taxonomy") == "SEC-SIC":
            if code := row.get("industry_code"):
                identity["sic"] = code
        else:
            continue
        filing = filings[adsh]
        for name, value in identity.items():
            if filing.setdefault(name, value) != value:
                raise SourceError("identity_conflict")
        if cik := identity.get("cik"):
            if owners.setdefault(cik, issuer) != issuer:
                raise SourceError("identity_conflict")
            symbols.add((row["source_key"], cik))
        # 旧版营收可能是申报内的比较期，只有原件或年度选列才声明本期。
        if sub or row.get("fiscal_period") == "FY":
            for name in (*FILING_FIELDS, "period_start", "revision_no", "supersedes"):
                field = row.get(name)
                # 期末资产等时点项没有期初，由同版流量项和行业投影交叉核对。
                if field is not None and filing.setdefault(name, field) != field:
                    raise SourceError("filing_conflict")
    return symbols


def _filings(db: Session, dataset: Dataset) -> Iterable[Row]:
    # 在同一导入保存点检查存量与新增申报，不能让更正版遮蔽原版冲突。
    r, b = HistoryRecord, HistoryBatch
    return db.scalars(
        select(r.payload)
        .join(b)
        .where(
            b.data_class == dataset,
            b.market == "US",
            b.kind.in_(("fact", "industry")),
            r.payload["source_version"].as_string().regexp_match(SEC_ACCESSION),
        )
    )


def _validate_facts(facts: list[Row], issuers: set[str], ciks: set[tuple[str, str]]) -> None:
    owners: dict[tuple[object, ...], str] = {}
    for fact in facts:
        issuer = fact["issuer_id"]
        symbol = fact["source_key"], fact["source_symbol"]
        key = (*symbol, fact["metric_code"], fact["period_start"], fact["period_end"])
        if (
            issuer not in issuers
            or owners.setdefault(key, issuer) != issuer
            or (symbol in ciks and owners.setdefault(symbol, issuer) != issuer)
        ):
            raise SourceError("identity_conflict")


def validate_market(db: Session, dataset: Dataset, market: str) -> None:
    """来源适配器验证单文件。此处验证跨文件、跨期、跨批关系。"""
    ciks = validate_filings(_filings(db, dataset)) if market == "US" else set()
    validate_rows(records(db, dataset, market), ciks)
    r, b = HistoryRecord, HistoryBatch
    versions = (
        select(r.available_at, r.payload)
        .join(b)
        .where(b.data_class == dataset, b.market == market, b.kind.in_(("listing", "daily")))
        .order_by(r.available_at)
    )
    validate_listing_history(db.execute(versions).tuples())


def validate_rows(rows: list[Row], ciks: set[tuple[str, str]]) -> None:
    by = group(rows)
    owners: dict[str, str] = {}
    calendar = {r["effective_date"]: r["session"] for r in by["calendar"]}
    for r in by["listing"]:
        if owners.setdefault(r["security_id"], r["issuer_id"]) != r["issuer_id"]:
            raise SourceError("identity_conflict")
    for r in by["industry"] + by["action"] + by["daily"]:
        if owners.get(r["security_id"]) != r["issuer_id"]:
            raise SourceError("identity_conflict")
    _validate_facts(by["fact"], set(owners.values()), ciks)
    _validate_timeline(by["listing"], by["daily"], calendar)


def listing_versions(rows: Iterable[Row]) -> list[tuple[datetime, Row]]:
    """文件和冻结清单按实际时刻排序，等价时区必须落在同一组。"""
    return sorted(
        ((instant(r["available_at"]), r) for r in rows if r["kind"] in ("listing", "daily")),
        key=itemgetter(0),
    )


def validate_listing_history(versions: Iterable[tuple[datetime, Row]]) -> None:
    """按可用时刻升序重放单个市场的名册和日线，不让更正掩盖曾经可见的冲突。"""
    listings: dict[str, dict[str, Row]] = defaultdict(dict)
    daily: dict[str, dict[str, Row]] = defaultdict(dict)
    # 契约与表约束均保证公布时间不晚于可用时间。
    for _, changes in groupby(versions, key=itemgetter(0)):
        changed_listings: set[str] = set()
        changed_bars: dict[str, dict[str, Row]] = defaultdict(dict)
        # 同一时刻的记录共同生效，先按逻辑键选最高版，再检查整组。
        for _, row in changes:
            security = row["security_id"]
            is_listing = row["kind"] == "listing"
            key = row["effective_date"] if is_listing else row["trade_date"]
            current = (listings if is_listing else daily)[security]
            if key in current and current[key]["revision_no"] >= row["revision_no"]:
                continue
            current[key] = row
            if is_listing:
                changed_listings.add(security)
            else:
                changed_bars[security][key] = row

        # 上市事件变化可能影响别的证券的代码占用，以及本证券已见的所有日线。
        # 只有日线更新时，只需核对新增或修订的日线，避免逐日重扫全部行情。
        for security in changed_listings:
            changed_bars[security] = daily[security]
        affected = changed_bars.keys() & listings.keys()
        scope = listings.keys() if changed_listings else affected
        _validate_timeline(
            [event for s in scope for event in listings[s].values()],
            [bar for s in affected for bar in changed_bars[s].values()],
        )


def _validate_timeline(
    listings: list[Row], daily: list[Row], calendar: dict[str, str] | None = None
) -> None:
    bars: dict[str, list[Row]] = defaultdict(list)
    for bar in daily:
        bars[bar["trade_date"]].append(bar)
    exits: dict[str, list[Row]] = defaultdict(list)
    for event in listings:
        if event["state"] == "delisted":
            exits[event["effective_date"]].append(event)
    # 用完整时间线核对每段上市期。更名、停复牌不重置最后一根日线。
    last_bar: dict[str, str] = {}
    for day, active in timeline(listings + daily):
        for event in exits[day]:
            last = last_bar.pop(event["security_id"], None)
            if last is not None and last > event["last_trade_date"]:
                raise SourceError("listing_conflict")
        for bar in bars[day]:
            if calendar is not None and calendar.get(day) not in ("regular", "half"):
                raise SourceError("missing_session")
            listing = active.get(bar["security_id"])
            if (
                not listing
                or listing["state"] != "active"
                or listing["ticker"] != bar["source_symbol"]
            ):
                raise SourceError("listing_conflict")
            last_bar[bar["security_id"]] = day


def availability(
    db: Session, dataset: Dataset, market: str, day: date, cutoff: datetime
) -> dict[str, str]:
    """仅供当前库的导入诊断。只返回类别，不将当前库存或未发布行带进研究视图。"""
    r, b = HistoryRecord, HistoryBatch
    in_range = case(
        (b.kind.in_(("daily", "calendar")), r.effective_date == day), else_=r.effective_date <= day
    )
    query = (
        select(
            b.kind,
            func.bool_or(in_range),
            func.bool_or(in_range & (r.published_at <= cutoff) & (r.available_at <= cutoff)),
        )
        .join_from(b, r)
        .where(b.market == market, b.data_class == dataset)
        .group_by(b.kind)
    )
    status = {k: "missing_batch" for k in FEEDS}
    for kind, matched, visible in db.execute(query):
        status[kind] = "visible" if visible else "not_available" if matched else "missing_date"
    return status
