from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, Created, Digest, Updated

MARKETS = "market IN ('HK','CN_A','US')"
TASKS = (
    "task_type IN ('filing_extraction','industry_analysis','stock_analysis','post_mortem_review')"
)
TIERS = "model_tier IN ('light','reasoning')"


class Issuer(Base):
    __tablename__ = "issuers"
    issuer_code: Mapped[str] = mapped_column(unique=True)
    legal_name: Mapped[str]
    domicile_country: Mapped[str] = mapped_column(sa.String(2))
    sector_code: Mapped[str]
    reporting_currency: Mapped[str] = mapped_column(sa.String(3))
    created_at: Mapped[Created]
    updated_at: Mapped[Updated]


class Security(Base):
    __tablename__ = "securities"
    __table_args__ = (
        sa.UniqueConstraint("market", "exchange_code", "ticker", "listed_at"),
        sa.CheckConstraint(MARKETS),
        sa.CheckConstraint("listing_status IN ('active','suspended','delisted')"),
        sa.CheckConstraint("lot_size > 0 AND (delisted_at IS NULL OR delisted_at >= listed_at)"),
    )
    issuer_id: Mapped[int] = mapped_column(sa.ForeignKey("issuers.id"), index=True)
    market: Mapped[str]
    exchange_code: Mapped[str]
    ticker: Mapped[str]
    currency: Mapped[str] = mapped_column(sa.String(3))
    lot_size: Mapped[int]
    listing_status: Mapped[str]
    listed_at: Mapped[datetime]
    delisted_at: Mapped[datetime | None]
    created_at: Mapped[Created]


class DataSource(Base):
    __tablename__ = "data_sources"
    __table_args__ = (
        sa.CheckConstraint(MARKETS),
        sa.CheckConstraint("source_type IN ('synthetic','exchange','vendor','filing')"),
    )
    source_key: Mapped[str] = mapped_column(unique=True)
    source_type: Mapped[str]
    market: Mapped[str]
    license_status: Mapped[str]
    description: Mapped[str]
    created_at: Mapped[Created]


class IngestionRun(Base):
    __tablename__ = "ingestion_runs"
    __table_args__ = (
        sa.CheckConstraint("rows_inserted >= 0 AND rows_skipped_duplicate >= 0"),
        sa.CheckConstraint("status IN ('running','succeeded','failed')"),
    )
    source_id: Mapped[int] = mapped_column(sa.ForeignKey("data_sources.id"), index=True)
    idempotency_key: Mapped[str] = mapped_column(unique=True)
    payload_sha256: Mapped[Digest]
    status: Mapped[str]
    rows_inserted: Mapped[int]
    rows_skipped_duplicate: Mapped[int]
    started_at: Mapped[Created]
    finished_at: Mapped[datetime | None]


class Revision:
    source_id: Mapped[int] = mapped_column(sa.ForeignKey("data_sources.id"), index=True)
    ingestion_run_id: Mapped[int] = mapped_column(sa.ForeignKey("ingestion_runs.id"), index=True)
    published_at: Mapped[datetime]
    available_at: Mapped[datetime]
    revision_no: Mapped[int]
    record_hash: Mapped[Digest] = mapped_column(unique=True)


def revision_constraints(table: str, owner: str, *key: str) -> tuple[sa.schema.SchemaItem, ...]:
    return (
        sa.UniqueConstraint(owner, "source_id", *key, "revision_no"),
        sa.CheckConstraint("available_at >= published_at"),
        sa.CheckConstraint(
            "(revision_no = 1 AND supersedes_id IS NULL) OR (revision_no > 1 AND supersedes_id IS NOT NULL)"
        ),
        sa.Index(f"ix_{table}_cutoff", owner, "available_at"),
    )


class MarketBar(Revision, Base):
    __tablename__ = "market_bars"
    __table_args__ = (
        *revision_constraints(__tablename__, "security_id", "trade_date"),
        sa.CheckConstraint("volume >= 0 AND turnover >= 0 AND adj_factor > 0"),
        sa.CheckConstraint(
            "low > 0 AND low <= least(open, close) AND high >= greatest(open, close)"
        ),
    )
    security_id: Mapped[int] = mapped_column(sa.ForeignKey("securities.id"))
    trade_date: Mapped[date]
    open: Mapped[Decimal]
    high: Mapped[Decimal]
    low: Mapped[Decimal]
    close: Mapped[Decimal]
    adj_factor: Mapped[Decimal]
    turnover: Mapped[Decimal]
    volume: Mapped[int] = mapped_column(sa.BigInteger)
    is_tradable: Mapped[bool]
    supersedes_id: Mapped[int | None] = mapped_column(sa.ForeignKey("market_bars.id"), unique=True)


class FundamentalFact(Revision, Base):
    __tablename__ = "fundamental_facts"
    __table_args__ = revision_constraints(
        __tablename__, "issuer_id", "metric_code", "fiscal_period"
    )
    issuer_id: Mapped[int] = mapped_column(sa.ForeignKey("issuers.id"))
    metric_code: Mapped[str]
    fiscal_period: Mapped[str]
    period_end: Mapped[date]
    metric_value: Mapped[Decimal]
    currency: Mapped[str] = mapped_column(sa.String(3))
    unit: Mapped[str]
    supersedes_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("fundamental_facts.id"), unique=True
    )


class CorporateAction(Revision, Base):
    __tablename__ = "corporate_actions"
    __table_args__ = revision_constraints(__tablename__, "security_id", "action_type", "ex_date")
    security_id: Mapped[int] = mapped_column(sa.ForeignKey("securities.id"))
    action_type: Mapped[str]
    ex_date: Mapped[date]
    ratio_or_amount: Mapped[Decimal]
    currency: Mapped[str] = mapped_column(sa.String(3))
    supersedes_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("corporate_actions.id"), unique=True
    )


class DecisionSnapshot(Base):
    __tablename__ = "decision_snapshots"
    __table_args__ = (
        sa.CheckConstraint(MARKETS),
        sa.CheckConstraint("item_count > 0"),
        sa.Index("ix_snapshot_market_cutoff", "market", "decision_cutoff_at"),
    )
    snapshot_key: Mapped[str] = mapped_column(unique=True)
    market: Mapped[str]
    decision_cutoff_at: Mapped[datetime]
    universe_definition_version: Mapped[str]
    item_count: Mapped[int]
    snapshot_digest: Mapped[Digest]
    is_synthetic: Mapped[bool]
    created_at: Mapped[Created]


class SnapshotItem(Base):
    __tablename__ = "decision_snapshot_items"
    __table_args__ = (
        sa.UniqueConstraint("snapshot_id", "security_id"),
        sa.CheckConstraint("jsonb_typeof(selected_fundamental_ids) = 'array'"),
    )
    snapshot_id: Mapped[int] = mapped_column(sa.ForeignKey("decision_snapshots.id"))
    security_id: Mapped[int] = mapped_column(sa.ForeignKey("securities.id"), index=True)
    issuer_id: Mapped[int] = mapped_column(sa.ForeignKey("issuers.id"), index=True)
    latest_bar_id: Mapped[int | None] = mapped_column(sa.ForeignKey("market_bars.id"))
    selected_fundamental_ids: Mapped[list[int]] = mapped_column(JSONB)
    item_digest: Mapped[Digest]


class BaselineRun(Base):
    __tablename__ = "baseline_runs"
    __table_args__ = (
        sa.CheckConstraint(
            "strategy_arm IN ('price_only','price_plus_fundamental','price_plus_industry','combined')"
        ),
        sa.CheckConstraint("status IN ('succeeded','failed')"),
    )
    run_key: Mapped[str] = mapped_column(unique=True)
    decision_snapshot_id: Mapped[int] = mapped_column(
        sa.ForeignKey("decision_snapshots.id"), index=True
    )
    strategy_arm: Mapped[str]
    model_enabled: Mapped[bool]
    code_version: Mapped[str]
    config_hash: Mapped[Digest]
    status: Mapped[str]
    result_digest: Mapped[Digest]
    metrics_json: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[Created]


class ModelRuntime(Base):
    __tablename__ = "model_runtimes"
    __table_args__ = (
        sa.CheckConstraint("runtime_type IN ('openai_http','cli_runner','mock_local')"),
        sa.CheckConstraint("config_version > 0"),
        sa.CheckConstraint(
            "num_nonnulls(credential_ref, encrypted_key) = credential_configured::int",
            name="ck_model_credential",
        ),
        sa.CheckConstraint(
            "cli_engine IS NULL OR (runtime_type = 'cli_runner' AND cli_engine IN ('fixture','claude'))",
            name="ck_cli_engine",
        ),
        sa.CheckConstraint("credential_ref ~ '^env:[A-Z][A-Z0-9_]{0,63}$'"),
        sa.Index(
            "uq_global_default",
            "is_global_default",
            unique=True,
            postgresql_where=sa.text("is_global_default"),
        ),
    )
    runtime_key: Mapped[str] = mapped_column(unique=True)
    display_name: Mapped[str]
    runtime_type: Mapped[str]
    base_url: Mapped[str | None]
    credential_ref: Mapped[str | None]
    credential_configured: Mapped[bool]
    encrypted_key: Mapped[bytes | None]
    cli_engine: Mapped[str | None]
    light_model_id: Mapped[str]
    reasoning_model_id: Mapped[str]
    catalog_models_json: Mapped[list[str]] = mapped_column(JSONB)
    is_global_default: Mapped[bool]
    is_enabled: Mapped[bool]
    config_version: Mapped[int]
    last_health_status: Mapped[str | None]
    last_health_checked_at: Mapped[datetime | None]
    created_at: Mapped[Created]
    updated_at: Mapped[Updated]


class ModelTaskRoute(Base):
    __tablename__ = "model_task_routes"
    __table_args__ = (
        sa.CheckConstraint(TASKS),
        sa.CheckConstraint(TIERS),
        sa.CheckConstraint("config_version > 0"),
    )
    task_type: Mapped[str] = mapped_column(unique=True)
    runtime_id: Mapped[int | None] = mapped_column(sa.ForeignKey("model_runtimes.id"), index=True)
    model_tier: Mapped[str]
    model_id_override: Mapped[str | None]
    config_version: Mapped[int]
    updated_at: Mapped[Updated]


class InvocationLog(Base):
    __tablename__ = "model_invocation_logs"
    __table_args__ = (
        sa.CheckConstraint(TASKS),
        sa.CheckConstraint(TIERS),
        sa.CheckConstraint(
            "status IN ('succeeded','rate_limited','unavailable','timeout','error')"
        ),
        sa.UniqueConstraint("request_id", name="uq_model_request"),
        sa.CheckConstraint("latency_ms >= 0 AND prompt_tokens >= 0 AND completion_tokens >= 0"),
    )
    task_type: Mapped[str]
    request_id: Mapped[UUID | None]
    input_digest: Mapped[Digest | None]
    cli_engine_snapshot: Mapped[str | None]
    research_run_ref: Mapped[str] = mapped_column(index=True)
    decision_snapshot_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("decision_snapshots.id"), index=True
    )
    runtime_id: Mapped[int] = mapped_column(sa.ForeignKey("model_runtimes.id"), index=True)
    runtime_key_snapshot: Mapped[str]
    runtime_type_snapshot: Mapped[str]
    model_tier: Mapped[str]
    resolved_model_id: Mapped[str]
    runtime_config_version: Mapped[int]
    route_config_version: Mapped[int]
    status: Mapped[str]
    error_code: Mapped[str | None]
    error_message_sanitized: Mapped[str | None]
    retry_of_invocation_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("model_invocation_logs.id"), index=True
    )
    latency_ms: Mapped[int]
    prompt_tokens: Mapped[int]
    completion_tokens: Mapped[int]
    created_at: Mapped[Created]


class HistoryBatch(Base):
    """已获本地研究、留存与展示授权的批次。仅保存权限位及证据编号。"""

    __tablename__ = "history_batches"
    __table_args__ = (
        sa.CheckConstraint(MARKETS),
        sa.CheckConstraint(
            "(data_class = 'synthetic' AND source_key = 'synthetic') OR "
            "(data_class = 'verified_real' AND source_key LIKE 'local-%')"
        ),
        sa.CheckConstraint("kind IN ('calendar','listing','industry','daily','fact','action')"),
        sa.CheckConstraint(
            """permissions @> '{"can_validate": true, "can_retain": true,
                "can_display": true, "can_derive": true}'::jsonb"""
        ),
        sa.CheckConstraint("row_count > 0 AND inserted > 0 AND inserted <= row_count"),
        sa.Index("ix_history_scope", "data_class", "market", "kind"),
    )
    market: Mapped[str]
    data_class: Mapped[str]
    source_key: Mapped[str]
    kind: Mapped[str]
    layout: Mapped[str]
    permissions: Mapped[dict[str, Any]] = mapped_column(JSONB)
    batch_digest: Mapped[Digest] = mapped_column(unique=True)
    row_count: Mapped[int]
    inserted: Mapped[int]
    created_at: Mapped[Created]


class HistoryRecord(Base):
    """时间与链独立索引。标准载荷保留十进制字符串、原始单位与证据。"""

    __tablename__ = "history_records"
    __table_args__ = (
        sa.UniqueConstraint("logical_key", "revision_no"),
        sa.CheckConstraint("published_at <= available_at AND published_at <= collected_at"),
        sa.CheckConstraint(
            "(revision_no = 1 AND supersedes_id IS NULL) OR "
            "(revision_no > 1 AND supersedes_id IS NOT NULL)"
        ),
        sa.Index("ix_history_cutoff", "batch_id", "effective_date", "available_at"),
    )
    batch_id: Mapped[int] = mapped_column(sa.ForeignKey("history_batches.id"))
    effective_date: Mapped[date]
    published_at: Mapped[datetime]
    available_at: Mapped[datetime]
    collected_at: Mapped[datetime]
    logical_key: Mapped[Digest]
    record_hash: Mapped[Digest] = mapped_column(unique=True)
    revision_no: Mapped[int]
    supersedes_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("history_records.id"), unique=True
    )
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)


class HistorySnapshot(Base):
    __tablename__ = "history_snapshots"
    __table_args__ = (sa.CheckConstraint("jsonb_typeof(record_ids) = 'array'"),)
    snapshot_id: Mapped[int] = mapped_column(sa.ForeignKey("decision_snapshots.id"), unique=True)
    trade_date: Mapped[date]
    record_ids: Mapped[list[int]] = mapped_column(JSONB)


class ResearchCard(Base):
    """三张卡共用一个不可变版本。主体采用历史库的外部标识。"""

    __tablename__ = "research_cards"
    __table_args__ = (
        sa.UniqueConstraint("data_class", "market", "security_id", "version"),
        sa.CheckConstraint(MARKETS),
        sa.CheckConstraint("data_class IN ('synthetic','verified_real')"),
        sa.CheckConstraint(
            "(version = 1 AND supersedes_id IS NULL) OR (version > 1 AND supersedes_id IS NOT NULL)"
        ),
        sa.CheckConstraint("jsonb_typeof(document) = 'object'"),
    )
    snapshot_id: Mapped[int] = mapped_column(
        sa.ForeignKey("history_snapshots.snapshot_id"), index=True
    )
    data_class: Mapped[str]
    market: Mapped[str]
    security_id: Mapped[str]
    issuer_id: Mapped[str]
    version: Mapped[int]
    supersedes_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("research_cards.id"), unique=True
    )
    research_version: Mapped[str]
    result_digest: Mapped[Digest]
    document: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[Created]


class ResearchExplanation(Base):
    """解释在数值提交后独立追加。调用失败也保留审计链接。"""

    __tablename__ = "research_explanations"
    __table_args__ = (
        sa.UniqueConstraint("card_id", "section", "attempt"),
        sa.CheckConstraint("section IN ('industry','fundamentals','stock')"),
        sa.CheckConstraint("attempt > 0"),
    )
    card_id: Mapped[int] = mapped_column(sa.ForeignKey("research_cards.id"))
    section: Mapped[str]
    attempt: Mapped[int]
    invocation_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("model_invocation_logs.id"), unique=True
    )
    status: Mapped[str]
    explanation: Mapped[str | None]
    metric_code: Mapped[str | None]
    generated_at: Mapped[datetime]


class BacktestExperiment(Base):
    __tablename__ = "backtest_experiments"
    __table_args__ = (
        sa.CheckConstraint(MARKETS),
        sa.CheckConstraint("experiment_id ~ '^[0-9a-f]{64}$'"),
        sa.CheckConstraint("data_class IN ('synthetic','verified_real')"),
        sa.CheckConstraint("NOT eligible_for_real_experiment OR data_class = 'verified_real'"),
        sa.CheckConstraint("data_class <> 'verified_real' OR eligible_for_real_experiment"),
        sa.CheckConstraint("NOT model_enabled"),
    )
    experiment_id: Mapped[Digest] = mapped_column(unique=True)
    data_class: Mapped[str]
    market: Mapped[str]
    config_hash: Mapped[Digest]
    input_digest: Mapped[Digest]
    result_digest: Mapped[Digest]
    eligible_for_real_experiment: Mapped[bool]
    is_valid: Mapped[bool]
    model_enabled: Mapped[bool]
    manifest_json: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[Created]


class BacktestArmRun(Base):
    __tablename__ = "backtest_arm_runs"
    __table_args__ = (
        sa.UniqueConstraint("experiment_db_id", "strategy_arm", "cost_multiplier"),
        sa.CheckConstraint("cost_multiplier IN (1,2)"),
        sa.CheckConstraint(
            "strategy_arm IN ('price_only','price_plus_fundamental','price_plus_industry','combined')"
        ),
    )
    experiment_db_id: Mapped[int] = mapped_column(sa.ForeignKey("backtest_experiments.id"))
    strategy_arm: Mapped[str]
    cost_multiplier: Mapped[int]
    input_digest: Mapped[Digest]
    summary_json: Mapped[dict[str, Any]] = mapped_column(JSONB)
    weekly_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, deferred=True)


class BacktestDay(Base):
    __tablename__ = "backtest_days"
    __table_args__ = (sa.UniqueConstraint("arm_id", "day"),)
    arm_id: Mapped[int] = mapped_column(sa.ForeignKey("backtest_arm_runs.id"))
    day: Mapped[date]
    series_json: Mapped[dict[str, Any]] = mapped_column(JSONB)
    holdings_json: Mapped[dict[str, Any]] = mapped_column(JSONB)


class BacktestOrder(Base):
    __tablename__ = "backtest_orders"
    __table_args__ = (
        sa.UniqueConstraint("arm_id", "order_index"),
        sa.Index("ix_backtest_orders_status", "arm_id", "status", "order_index"),
        sa.CheckConstraint("status IN ('filled','partial','rejected')"),
    )
    arm_id: Mapped[int] = mapped_column(sa.ForeignKey("backtest_arm_runs.id"))
    order_index: Mapped[int]
    day: Mapped[date]
    status: Mapped[str]
    order_json: Mapped[dict[str, Any]] = mapped_column(JSONB)


class BacktestDecision(Base):
    __tablename__ = "backtest_decisions"
    __table_args__ = (
        sa.UniqueConstraint("experiment_db_id", "decision_index"),
        sa.UniqueConstraint("experiment_db_id", "day"),
    )
    experiment_db_id: Mapped[int] = mapped_column(sa.ForeignKey("backtest_experiments.id"))
    decision_index: Mapped[int]
    day: Mapped[date]
    decision_json: Mapped[dict[str, Any]] = mapped_column(JSONB)
