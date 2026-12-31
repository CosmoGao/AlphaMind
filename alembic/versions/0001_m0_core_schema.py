"""m0_core_schema"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0001"
down_revision = None


def upgrade():
    op.create_table(
        "data_sources",
        sa.Column("source_key", sa.String(), nullable=False),
        sa.Column("source_type", sa.String(), nullable=False),
        sa.Column("market", sa.String(), nullable=False),
        sa.Column("license_status", sa.String(), nullable=False),
        sa.Column("description", sa.String(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.CheckConstraint("market IN ('HK','CN_A','US')"),
        sa.CheckConstraint("source_type IN ('synthetic','exchange','vendor','filing')"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source_key"),
    )
    op.create_table(
        "decision_snapshots",
        sa.Column("snapshot_key", sa.String(), nullable=False),
        sa.Column("market", sa.String(), nullable=False),
        sa.Column("decision_cutoff_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("universe_definition_version", sa.String(), nullable=False),
        sa.Column("item_count", sa.Integer(), nullable=False),
        sa.CheckConstraint("item_count > 0"),
        sa.Column("snapshot_digest", sa.String(length=64), nullable=False),
        sa.Column("is_synthetic", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.CheckConstraint("market IN ('HK','CN_A','US')"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("snapshot_key"),
    )
    op.create_index(
        "ix_snapshot_market_cutoff",
        "decision_snapshots",
        ["market", "decision_cutoff_at"],
        unique=False,
    )
    op.create_table(
        "issuers",
        sa.Column("issuer_code", sa.String(), nullable=False),
        sa.Column("legal_name", sa.String(), nullable=False),
        sa.Column("domicile_country", sa.String(length=2), nullable=False),
        sa.Column("sector_code", sa.String(), nullable=False),
        sa.Column("reporting_currency", sa.String(length=3), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("issuer_code"),
    )
    op.create_table(
        "model_runtimes",
        sa.Column("runtime_key", sa.String(), nullable=False),
        sa.Column("display_name", sa.String(), nullable=False),
        sa.Column("runtime_type", sa.String(), nullable=False),
        sa.Column("base_url", sa.String(), nullable=True),
        sa.Column("credential_ref", sa.String(), nullable=True),
        sa.Column("credential_configured", sa.Boolean(), nullable=False),
        sa.Column("light_model_id", sa.String(), nullable=False),
        sa.Column("reasoning_model_id", sa.String(), nullable=False),
        sa.Column("catalog_models_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("is_global_default", sa.Boolean(), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), nullable=False),
        sa.Column("config_version", sa.Integer(), nullable=False),
        sa.Column("last_health_status", sa.String(), nullable=True),
        sa.Column("last_health_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.CheckConstraint("credential_ref ~ '^env:[A-Z][A-Z0-9_]{0,63}$'"),
        sa.CheckConstraint("runtime_type IN ('openai_http','cli_runner','mock_local')"),
        sa.CheckConstraint("config_version > 0"),
        sa.CheckConstraint("credential_configured = (credential_ref IS NOT NULL)"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("runtime_key"),
    )
    op.create_index(
        "uq_global_default",
        "model_runtimes",
        ["is_global_default"],
        unique=True,
        postgresql_where=sa.text("is_global_default"),
    )
    op.create_table(
        "baseline_runs",
        sa.Column("run_key", sa.String(), nullable=False),
        sa.Column("decision_snapshot_id", sa.Integer(), nullable=False),
        sa.Column("strategy_arm", sa.String(), nullable=False),
        sa.Column("model_enabled", sa.Boolean(), nullable=False),
        sa.Column("code_version", sa.String(), nullable=False),
        sa.Column("config_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("result_digest", sa.String(length=64), nullable=False),
        sa.Column("metrics_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.CheckConstraint("status IN ('succeeded','failed')"),
        sa.CheckConstraint(
            "strategy_arm IN ('price_only','price_plus_fundamental','price_plus_industry','combined')"
        ),
        sa.ForeignKeyConstraint(
            ["decision_snapshot_id"],
            ["decision_snapshots.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_key"),
    )
    op.create_index(
        op.f("ix_baseline_runs_decision_snapshot_id"),
        "baseline_runs",
        ["decision_snapshot_id"],
        unique=False,
    )
    op.create_table(
        "ingestion_runs",
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(), nullable=False),
        sa.Column("payload_sha256", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("rows_inserted", sa.Integer(), nullable=False),
        sa.Column("rows_skipped_duplicate", sa.Integer(), nullable=False),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.CheckConstraint("status IN ('running','succeeded','failed')"),
        sa.CheckConstraint("rows_inserted >= 0 AND rows_skipped_duplicate >= 0"),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["data_sources.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
    )
    op.create_index(
        op.f("ix_ingestion_runs_source_id"), "ingestion_runs", ["source_id"], unique=False
    )
    op.create_table(
        "model_invocation_logs",
        sa.Column("task_type", sa.String(), nullable=False),
        sa.Column("research_run_ref", sa.String(), nullable=False),
        sa.Column("decision_snapshot_id", sa.Integer(), nullable=True),
        sa.Column("runtime_id", sa.Integer(), nullable=False),
        sa.Column("runtime_key_snapshot", sa.String(), nullable=False),
        sa.Column("runtime_type_snapshot", sa.String(), nullable=False),
        sa.Column("model_tier", sa.String(), nullable=False),
        sa.Column("resolved_model_id", sa.String(), nullable=False),
        sa.Column("runtime_config_version", sa.Integer(), nullable=False),
        sa.Column("route_config_version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("error_code", sa.String(), nullable=True),
        sa.Column("error_message_sanitized", sa.String(), nullable=True),
        sa.Column("retry_of_invocation_id", sa.Integer(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False),
        sa.Column("completion_tokens", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.CheckConstraint("model_tier IN ('light','reasoning')"),
        sa.CheckConstraint(
            "status IN ('succeeded','rate_limited','unavailable','timeout','error')"
        ),
        sa.CheckConstraint(
            "task_type IN ('filing_extraction','industry_analysis','stock_analysis','post_mortem_review')"
        ),
        sa.CheckConstraint("latency_ms >= 0 AND prompt_tokens >= 0 AND completion_tokens >= 0"),
        sa.ForeignKeyConstraint(
            ["decision_snapshot_id"],
            ["decision_snapshots.id"],
        ),
        sa.ForeignKeyConstraint(
            ["retry_of_invocation_id"],
            ["model_invocation_logs.id"],
        ),
        sa.ForeignKeyConstraint(
            ["runtime_id"],
            ["model_runtimes.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_model_invocation_logs_decision_snapshot_id"),
        "model_invocation_logs",
        ["decision_snapshot_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_model_invocation_logs_research_run_ref"),
        "model_invocation_logs",
        ["research_run_ref"],
        unique=False,
    )
    op.create_index(
        op.f("ix_model_invocation_logs_retry_of_invocation_id"),
        "model_invocation_logs",
        ["retry_of_invocation_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_model_invocation_logs_runtime_id"),
        "model_invocation_logs",
        ["runtime_id"],
        unique=False,
    )
    op.create_table(
        "model_task_routes",
        sa.Column("task_type", sa.String(), nullable=False),
        sa.Column("runtime_id", sa.Integer(), nullable=True),
        sa.Column("model_tier", sa.String(), nullable=False),
        sa.Column("model_id_override", sa.String(), nullable=True),
        sa.Column("config_version", sa.Integer(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.CheckConstraint("model_tier IN ('light','reasoning')"),
        sa.CheckConstraint(
            "task_type IN ('filing_extraction','industry_analysis','stock_analysis','post_mortem_review')"
        ),
        sa.CheckConstraint("config_version > 0"),
        sa.ForeignKeyConstraint(
            ["runtime_id"],
            ["model_runtimes.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("task_type"),
    )
    op.create_index(
        op.f("ix_model_task_routes_runtime_id"), "model_task_routes", ["runtime_id"], unique=False
    )
    op.create_table(
        "securities",
        sa.Column("issuer_id", sa.Integer(), nullable=False),
        sa.Column("market", sa.String(), nullable=False),
        sa.Column("exchange_code", sa.String(), nullable=False),
        sa.Column("ticker", sa.String(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("lot_size", sa.Integer(), nullable=False),
        sa.Column("listing_status", sa.String(), nullable=False),
        sa.Column("listed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("delisted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.CheckConstraint("listing_status IN ('active','suspended','delisted')"),
        sa.CheckConstraint("market IN ('HK','CN_A','US')"),
        sa.CheckConstraint("lot_size > 0 AND (delisted_at IS NULL OR delisted_at >= listed_at)"),
        sa.ForeignKeyConstraint(
            ["issuer_id"],
            ["issuers.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("market", "exchange_code", "ticker", "listed_at"),
    )
    op.create_index(op.f("ix_securities_issuer_id"), "securities", ["issuer_id"], unique=False)
    op.create_table(
        "corporate_actions",
        sa.Column("security_id", sa.Integer(), nullable=False),
        sa.Column("action_type", sa.String(), nullable=False),
        sa.Column("ex_date", sa.Date(), nullable=False),
        sa.Column("ratio_or_amount", sa.Numeric(precision=28, scale=8), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("supersedes_id", sa.Integer(), nullable=True),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("ingestion_run_id", sa.Integer(), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revision_no", sa.Integer(), nullable=False),
        sa.Column("record_hash", sa.String(length=64), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "(revision_no = 1 AND supersedes_id IS NULL) OR (revision_no > 1 AND supersedes_id IS NOT NULL)"
        ),
        sa.CheckConstraint("available_at >= published_at"),
        sa.ForeignKeyConstraint(
            ["ingestion_run_id"],
            ["ingestion_runs.id"],
        ),
        sa.ForeignKeyConstraint(
            ["security_id"],
            ["securities.id"],
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["data_sources.id"],
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_id"],
            ["corporate_actions.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("record_hash"),
        sa.UniqueConstraint("security_id", "source_id", "action_type", "ex_date", "revision_no"),
        sa.UniqueConstraint("supersedes_id"),
    )
    op.create_index(
        "ix_corporate_actions_cutoff",
        "corporate_actions",
        ["security_id", "available_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_corporate_actions_ingestion_run_id"),
        "corporate_actions",
        ["ingestion_run_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_corporate_actions_source_id"), "corporate_actions", ["source_id"], unique=False
    )
    op.create_table(
        "fundamental_facts",
        sa.Column("issuer_id", sa.Integer(), nullable=False),
        sa.Column("metric_code", sa.String(), nullable=False),
        sa.Column("fiscal_period", sa.String(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("metric_value", sa.Numeric(precision=28, scale=8), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("unit", sa.String(), nullable=False),
        sa.Column("supersedes_id", sa.Integer(), nullable=True),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("ingestion_run_id", sa.Integer(), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revision_no", sa.Integer(), nullable=False),
        sa.Column("record_hash", sa.String(length=64), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "(revision_no = 1 AND supersedes_id IS NULL) OR (revision_no > 1 AND supersedes_id IS NOT NULL)"
        ),
        sa.CheckConstraint("available_at >= published_at"),
        sa.ForeignKeyConstraint(
            ["ingestion_run_id"],
            ["ingestion_runs.id"],
        ),
        sa.ForeignKeyConstraint(
            ["issuer_id"],
            ["issuers.id"],
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["data_sources.id"],
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_id"],
            ["fundamental_facts.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "issuer_id", "source_id", "metric_code", "fiscal_period", "revision_no"
        ),
        sa.UniqueConstraint("record_hash"),
        sa.UniqueConstraint("supersedes_id"),
    )
    op.create_index(
        "ix_fundamental_facts_cutoff",
        "fundamental_facts",
        ["issuer_id", "available_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_fundamental_facts_ingestion_run_id"),
        "fundamental_facts",
        ["ingestion_run_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_fundamental_facts_source_id"), "fundamental_facts", ["source_id"], unique=False
    )
    op.create_table(
        "market_bars",
        sa.Column("security_id", sa.Integer(), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("open", sa.Numeric(precision=28, scale=8), nullable=False),
        sa.Column("high", sa.Numeric(precision=28, scale=8), nullable=False),
        sa.Column("low", sa.Numeric(precision=28, scale=8), nullable=False),
        sa.Column("close", sa.Numeric(precision=28, scale=8), nullable=False),
        sa.Column("adj_factor", sa.Numeric(precision=28, scale=8), nullable=False),
        sa.Column("turnover", sa.Numeric(precision=28, scale=8), nullable=False),
        sa.Column("volume", sa.BigInteger(), nullable=False),
        sa.Column("is_tradable", sa.Boolean(), nullable=False),
        sa.Column("supersedes_id", sa.Integer(), nullable=True),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("ingestion_run_id", sa.Integer(), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revision_no", sa.Integer(), nullable=False),
        sa.Column("record_hash", sa.String(length=64), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "(revision_no = 1 AND supersedes_id IS NULL) OR (revision_no > 1 AND supersedes_id IS NOT NULL)"
        ),
        sa.CheckConstraint("available_at >= published_at"),
        sa.CheckConstraint(
            "low > 0 AND low <= least(open, close) AND high >= greatest(open, close)"
        ),
        sa.CheckConstraint("volume >= 0 AND turnover >= 0 AND adj_factor > 0"),
        sa.ForeignKeyConstraint(
            ["ingestion_run_id"],
            ["ingestion_runs.id"],
        ),
        sa.ForeignKeyConstraint(
            ["security_id"],
            ["securities.id"],
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["data_sources.id"],
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_id"],
            ["market_bars.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("record_hash"),
        sa.UniqueConstraint("security_id", "source_id", "trade_date", "revision_no"),
        sa.UniqueConstraint("supersedes_id"),
    )
    op.create_index(
        "ix_market_bars_cutoff", "market_bars", ["security_id", "available_at"], unique=False
    )
    op.create_index(
        op.f("ix_market_bars_ingestion_run_id"), "market_bars", ["ingestion_run_id"], unique=False
    )
    op.create_index(op.f("ix_market_bars_source_id"), "market_bars", ["source_id"], unique=False)
    op.create_table(
        "decision_snapshot_items",
        sa.Column("snapshot_id", sa.Integer(), nullable=False),
        sa.Column("security_id", sa.Integer(), nullable=False),
        sa.Column("issuer_id", sa.Integer(), nullable=False),
        sa.Column("latest_bar_id", sa.Integer(), nullable=True),
        sa.Column(
            "selected_fundamental_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("item_digest", sa.String(length=64), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.CheckConstraint("jsonb_typeof(selected_fundamental_ids) = 'array'"),
        sa.ForeignKeyConstraint(
            ["issuer_id"],
            ["issuers.id"],
        ),
        sa.ForeignKeyConstraint(
            ["latest_bar_id"],
            ["market_bars.id"],
        ),
        sa.ForeignKeyConstraint(
            ["security_id"],
            ["securities.id"],
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["decision_snapshots.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("snapshot_id", "security_id"),
    )
    op.create_index(
        op.f("ix_decision_snapshot_items_issuer_id"),
        "decision_snapshot_items",
        ["issuer_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_decision_snapshot_items_security_id"),
        "decision_snapshot_items",
        ["security_id"],
        unique=False,
    )

    # 表头中的项数随摘要冻结，阻止用新证券向旧快照追加行。
    op.execute("""
        CREATE FUNCTION check_snapshot_size() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF (SELECT count(*) FROM decision_snapshot_items WHERE snapshot_id = NEW.snapshot_id)
               > (SELECT item_count FROM decision_snapshots WHERE id = NEW.snapshot_id) THEN
                RAISE EXCEPTION 'immutable history: snapshot full';
            END IF;
            RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER snapshot_size AFTER INSERT ON decision_snapshot_items
        FOR EACH ROW EXECUTE FUNCTION check_snapshot_size()
    """)
    op.execute("""
        CREATE FUNCTION reject_history_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'immutable history: %', TG_TABLE_NAME;
        END $$
    """)
    for table in (
        "market_bars",
        "fundamental_facts",
        "corporate_actions",
        "decision_snapshots",
        "decision_snapshot_items",
        "baseline_runs",
        "model_invocation_logs",
    ):
        op.execute(
            f"CREATE TRIGGER immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION reject_history_change()"
        )


def downgrade():
    op.drop_index(
        op.f("ix_decision_snapshot_items_security_id"), table_name="decision_snapshot_items"
    )
    op.drop_index(
        op.f("ix_decision_snapshot_items_issuer_id"), table_name="decision_snapshot_items"
    )
    op.drop_table("decision_snapshot_items")
    op.drop_index(op.f("ix_market_bars_source_id"), table_name="market_bars")
    op.drop_index(op.f("ix_market_bars_ingestion_run_id"), table_name="market_bars")
    op.drop_index("ix_market_bars_cutoff", table_name="market_bars")
    op.drop_table("market_bars")
    op.drop_index(op.f("ix_fundamental_facts_source_id"), table_name="fundamental_facts")
    op.drop_index(op.f("ix_fundamental_facts_ingestion_run_id"), table_name="fundamental_facts")
    op.drop_index("ix_fundamental_facts_cutoff", table_name="fundamental_facts")
    op.drop_table("fundamental_facts")
    op.drop_index(op.f("ix_corporate_actions_source_id"), table_name="corporate_actions")
    op.drop_index(op.f("ix_corporate_actions_ingestion_run_id"), table_name="corporate_actions")
    op.drop_index("ix_corporate_actions_cutoff", table_name="corporate_actions")
    op.drop_table("corporate_actions")
    op.drop_index(op.f("ix_securities_issuer_id"), table_name="securities")
    op.drop_table("securities")
    op.drop_index(op.f("ix_model_task_routes_runtime_id"), table_name="model_task_routes")
    op.drop_table("model_task_routes")
    op.drop_index(op.f("ix_model_invocation_logs_runtime_id"), table_name="model_invocation_logs")
    op.drop_index(
        op.f("ix_model_invocation_logs_retry_of_invocation_id"), table_name="model_invocation_logs"
    )
    op.drop_index(
        op.f("ix_model_invocation_logs_research_run_ref"), table_name="model_invocation_logs"
    )
    op.drop_index(
        op.f("ix_model_invocation_logs_decision_snapshot_id"), table_name="model_invocation_logs"
    )
    op.drop_table("model_invocation_logs")
    op.drop_index(op.f("ix_ingestion_runs_source_id"), table_name="ingestion_runs")
    op.drop_table("ingestion_runs")
    op.drop_index(op.f("ix_baseline_runs_decision_snapshot_id"), table_name="baseline_runs")
    op.drop_table("baseline_runs")
    op.drop_index(
        "uq_global_default",
        table_name="model_runtimes",
        postgresql_where=sa.text("is_global_default"),
    )
    op.drop_table("model_runtimes")
    op.drop_table("issuers")
    op.drop_index("ix_snapshot_market_cutoff", table_name="decision_snapshots")
    op.drop_table("decision_snapshots")
    op.drop_table("data_sources")
    op.execute("DROP FUNCTION check_snapshot_size()")
    op.execute("DROP FUNCTION reject_history_change()")
