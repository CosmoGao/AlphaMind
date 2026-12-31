"""纯合成批次。跨市场的两种证券共享发行人的报告。"""

import hashlib
import json
from datetime import UTC, date, datetime
from typing import Any, Literal

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from alphamind.db.models import (
    CorporateAction,
    DataSource,
    FundamentalFact,
    IngestionRun,
    Issuer,
    MarketBar,
    Security,
)

Market = Literal["HK", "US", "CN_A"]
Phase = Literal["initial", "later"]
T1 = datetime(2025, 4, 4, 22, tzinfo=UTC)
QUARTER_AVAILABLE_AT = datetime(2025, 5, 2, 10, tzinfo=UTC)
T2 = datetime(2025, 5, 2, 22, tzinfo=UTC)
LISTINGS = (
    ("HK", "SYN-DUAL", "HKD", 200, 12),
    ("CN_A", "SYN-DUAL", "CNY", 100, 18),
    ("US", "SYN-US", "USD", 1, 24),
)


def digest(value: object) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str, allow_nan=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def _batch_key(market: str, phase: Phase) -> str:
    return f"demo-{market}-{phase}-v1"


def missing_phase(db: Session, market: str, cutoff: datetime) -> Phase | None:
    # A 股和港股共享发行人，两期财报都随香港批次导入。
    initial = {_batch_key(market, "initial")}
    if market == "CN_A" and cutoff >= T1:
        initial.add(_batch_key("HK", "initial"))
    later = _batch_key("HK", "later")
    completed = set(
        db.scalars(
            select(IngestionRun.idempotency_key).where(
                IngestionRun.idempotency_key.in_(initial | {later}),
                IngestionRun.status == "succeeded",
            )
        )
    )
    if not initial.issubset(completed):
        return "initial"
    if market in ("HK", "CN_A") and cutoff >= QUARTER_AVAILABLE_AT and later not in completed:
        return "later"
    return None


def _batch(market: str, close: int, phase: Phase, trading_currency: str) -> list[dict[str, Any]]:
    currency = "USD" if market == "US" else "CNY"

    def metric(
        period: str, end: date, value: int, revision: int, available: datetime
    ) -> dict[str, Any]:
        return {
            "kind": "metric",
            "metric_code": "demo_income",
            "fiscal_period": period,
            "period_end": end,
            "metric_value": value,
            "currency": currency,
            "unit": "unit",
            "revision_no": revision,
            "published_at": datetime(available.year, available.month, 1, tzinfo=UTC),
            "available_at": available,
        }

    if phase == "later":
        return [
            metric("2025Q1", date(2025, 3, 31), 80, 1, QUARTER_AVAILABLE_AT),
            metric("2024FY", date(2024, 12, 31), 125, 2, T2),
        ]
    times = {
        "revision_no": 1,
        "published_at": T1.replace(hour=20),
        "available_at": T1.replace(hour=21),
    }
    rows = [
        dict(
            kind="bar",
            trade_date=T1.date(),
            open=close - 1,
            high=close + 1,
            low=close - 2,
            close=close,
            adj_factor=1,
            volume=1000,
            turnover=1000 * close,
            is_tradable=True,
            **times,
        ),
        dict(
            kind="action",
            action_type="split",
            ex_date=date(2025, 4, 8),
            ratio_or_amount=2,
            currency=trading_currency,
            **times,
        ),
    ]
    if market != "CN_A":
        rows.append(metric("2024FY", date(2024, 12, 31), 100, 1, T1))
    return rows


def _insert(
    db: Session, run: IngestionRun, security: Security, row: dict[str, Any], record_hash: str
) -> None:
    values = {k: v for k, v in row.items() if k != "kind"}
    values.update(source_id=run.source_id, ingestion_run_id=run.id, record_hash=record_hash)
    if row["kind"] == "metric":
        if row["revision_no"] > 1:
            previous = db.scalars(
                select(FundamentalFact).filter_by(
                    issuer_id=security.issuer_id,
                    source_id=run.source_id,
                    metric_code=row["metric_code"],
                    fiscal_period=row["fiscal_period"],
                    revision_no=row["revision_no"] - 1,
                )
            ).one()
            values["supersedes_id"] = previous.id
        db.add(FundamentalFact(issuer_id=security.issuer_id, **values))
    elif row["kind"] == "bar":
        db.add(MarketBar(security_id=security.id, **values))
    else:
        db.add(CorporateAction(security_id=security.id, **values))


def seed(db: Session, phase: Phase = "initial") -> dict[str, int]:
    # 串行处理小型演示批次，避免并发首导创建重复维度行。
    db.execute(text("SELECT pg_advisory_xact_lock(1001)"))
    inserted = skipped = 0
    for market, code, currency, lot, close in LISTINGS:
        if phase == "later" and market != "HK":
            continue
        source_key = f"demo-{market}"
        rows = _batch(market, close, phase, currency)
        payload = digest([source_key, rows])
        key = _batch_key(market, phase)
        run = db.scalar(select(IngestionRun).filter_by(idempotency_key=key))
        if run:
            if run.payload_sha256 != payload:
                raise ValueError("批次内容已变化，需分配新版本")
            skipped += len(rows)
            run.rows_skipped_duplicate += len(rows)
            continue
        source = db.scalar(select(DataSource).filter_by(source_key=source_key))
        if not source:
            if phase == "later":
                raise ValueError("请先导入初始批次")
            source = DataSource(
                source_key=source_key,
                market=market,
                source_type="synthetic",
                license_status="synthetic",
                description="工程验证",
            )
            db.add(source)
            db.flush()
        issuer = db.scalar(select(Issuer).filter_by(issuer_code=code))
        if not issuer:
            issuer = Issuer(
                issuer_code=code,
                legal_name=code,
                sector_code="DEMO",
                reporting_currency="USD" if market == "US" else "CNY",
                domicile_country="ZZ",
            )
            db.add(issuer)
            db.flush()
        ticker = f"{code}-{market}"
        security = db.scalar(select(Security).filter_by(ticker=ticker, market=market))
        if not security:
            security = Security(
                issuer_id=issuer.id,
                ticker=ticker,
                market=market,
                exchange_code="SYN",
                currency=currency,
                lot_size=lot,
                listing_status="active",
                listed_at=datetime(2020, 1, 1, tzinfo=UTC),
            )
            db.add(security)
        run = IngestionRun(
            source_id=source.id,
            idempotency_key=key,
            payload_sha256=payload,
            status="running",
            rows_inserted=0,
            rows_skipped_duplicate=0,
        )
        db.add(run)
        db.flush()
        for row in rows:
            _insert(db, run, security, row, digest([source_key, ticker, row]))
        inserted += len(rows)
        run.status = "succeeded"
        run.rows_inserted = len(rows)
        db.flush()
        run.finished_at = datetime.now(UTC)
    db.flush()
    return {"rows_inserted": inserted, "rows_skipped_duplicate": skipped}
