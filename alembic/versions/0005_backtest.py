"""冻结回测清单、四组双成本账本和共同决策。"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0005"
down_revision = "0004"

TABLES = (
    "backtest_experiments",
    "backtest_arm_runs",
    "backtest_decisions",
    "backtest_days",
    "backtest_orders",
)


def upgrade():
    op.execute("SELECT pg_advisory_xact_lock(1005)")
    op.create_table(
        "backtest_experiments",
        sa.Column("experiment_id", sa.String(length=64), nullable=False),
        sa.Column("data_class", sa.String(), nullable=False),
        sa.Column("market", sa.String(), nullable=False),
        sa.Column("config_hash", sa.String(length=64), nullable=False),
        sa.Column("input_digest", sa.String(length=64), nullable=False),
        sa.Column("result_digest", sa.String(length=64), nullable=False),
        sa.Column("eligible_for_real_experiment", sa.Boolean(), nullable=False),
        sa.Column("is_valid", sa.Boolean(), nullable=False),
        sa.Column("model_enabled", sa.Boolean(), nullable=False),
        sa.Column("manifest_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.CheckConstraint("NOT eligible_for_real_experiment OR data_class = 'verified_real'"),
        sa.CheckConstraint("data_class <> 'verified_real' OR eligible_for_real_experiment"),
        sa.CheckConstraint("data_class IN ('synthetic','verified_real')"),
        sa.CheckConstraint("experiment_id ~ '^[0-9a-f]{64}$'"),
        sa.CheckConstraint("market IN ('HK','CN_A','US')"),
        sa.CheckConstraint("NOT model_enabled"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("experiment_id"),
    )
    op.create_table(
        "backtest_arm_runs",
        sa.Column("experiment_db_id", sa.Integer(), nullable=False),
        sa.Column("strategy_arm", sa.String(), nullable=False),
        sa.Column("cost_multiplier", sa.Integer(), nullable=False),
        sa.Column("input_digest", sa.String(length=64), nullable=False),
        sa.Column("summary_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("weekly_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "strategy_arm IN ('price_only','price_plus_fundamental','price_plus_industry','combined')"
        ),
        sa.CheckConstraint("cost_multiplier IN (1,2)"),
        sa.ForeignKeyConstraint(
            ["experiment_db_id"],
            ["backtest_experiments.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("experiment_db_id", "strategy_arm", "cost_multiplier"),
    )
    op.create_table(
        "backtest_decisions",
        sa.Column("experiment_db_id", sa.Integer(), nullable=False),
        sa.Column("decision_index", sa.Integer(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("decision_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["experiment_db_id"],
            ["backtest_experiments.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("experiment_db_id", "day"),
        sa.UniqueConstraint("experiment_db_id", "decision_index"),
    )
    op.create_table(
        "backtest_days",
        sa.Column("arm_id", sa.Integer(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("series_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("holdings_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["arm_id"],
            ["backtest_arm_runs.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("arm_id", "day"),
    )
    op.create_table(
        "backtest_orders",
        sa.Column("arm_id", sa.Integer(), nullable=False),
        sa.Column("order_index", sa.Integer(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("order_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.CheckConstraint("status IN ('filled','partial','rejected')"),
        sa.ForeignKeyConstraint(
            ["arm_id"],
            ["backtest_arm_runs.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("arm_id", "order_index"),
    )
    op.create_index(
        "ix_backtest_orders_status",
        "backtest_orders",
        ["arm_id", "status", "order_index"],
        unique=False,
    )

    for table in TABLES:
        op.execute(
            f"CREATE TRIGGER immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION reject_history_change()"
        )


def downgrade():
    op.execute("SELECT pg_advisory_xact_lock(1005)")
    op.execute(f"LOCK TABLE {', '.join(TABLES)} IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM backtest_experiments)")):
        raise RuntimeError("拒绝有损降级。请使用独立卷恢复回测前备份。")
    op.drop_index("ix_backtest_orders_status", table_name="backtest_orders")
    op.drop_table("backtest_orders")
    op.drop_table("backtest_days")
    op.drop_table("backtest_decisions")
    op.drop_table("backtest_arm_runs")
    op.drop_table("backtest_experiments")
