"""同一快照的三张研究卡与独立解释记录。"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0004"
down_revision = "0003"


def upgrade():
    op.create_table(
        "research_cards",
        sa.Column("snapshot_id", sa.Integer(), nullable=False),
        sa.Column("data_class", sa.String(), nullable=False),
        sa.Column("market", sa.String(), nullable=False),
        sa.Column("security_id", sa.String(), nullable=False),
        sa.Column("issuer_id", sa.String(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("supersedes_id", sa.Integer(), nullable=True),
        sa.Column("research_version", sa.String(), nullable=False),
        sa.Column("result_digest", sa.String(length=64), nullable=False),
        sa.Column("document", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.CheckConstraint("data_class IN ('synthetic','verified_real')"),
        sa.CheckConstraint("jsonb_typeof(document) = 'object'"),
        sa.CheckConstraint("market IN ('HK','CN_A','US')"),
        sa.CheckConstraint(
            "(version = 1 AND supersedes_id IS NULL) OR (version > 1 AND supersedes_id IS NOT NULL)"
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["history_snapshots.snapshot_id"],
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_id"],
            ["research_cards.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("data_class", "market", "security_id", "version"),
        sa.UniqueConstraint("supersedes_id"),
    )
    op.create_index(
        op.f("ix_research_cards_snapshot_id"), "research_cards", ["snapshot_id"], unique=False
    )
    op.create_table(
        "research_explanations",
        sa.Column("card_id", sa.Integer(), nullable=False),
        sa.Column("section", sa.String(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("invocation_id", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("explanation", sa.String(), nullable=True),
        sa.Column("metric_code", sa.String(), nullable=True),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.CheckConstraint("section IN ('industry','fundamentals','stock')"),
        sa.CheckConstraint("attempt > 0"),
        sa.ForeignKeyConstraint(
            ["card_id"],
            ["research_cards.id"],
        ),
        sa.ForeignKeyConstraint(
            ["invocation_id"],
            ["model_invocation_logs.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("card_id", "section", "attempt"),
        sa.UniqueConstraint("invocation_id"),
    )

    for table in ("research_cards", "research_explanations"):
        op.execute(
            f"CREATE TRIGGER immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION reject_history_change()"
        )


def downgrade():
    op.execute("LOCK TABLE research_cards, research_explanations IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM research_cards)")):
        raise RuntimeError("拒绝有损降级。请使用独立卷恢复生成研究卡前的备份。")
    op.drop_table("research_explanations")
    op.drop_index(op.f("ix_research_cards_snapshot_id"), table_name="research_cards")
    op.drop_table("research_cards")
