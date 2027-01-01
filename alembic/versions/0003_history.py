"""本地历史批次、修订链与冻结的证据清单。"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0003"
down_revision = "0002"


def upgrade():
    op.create_table(
        "history_batches",
        sa.Column("market", sa.String(), nullable=False),
        sa.Column("data_class", sa.String(), nullable=False),
        sa.Column("source_key", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("layout", sa.String(), nullable=False),
        sa.Column("permissions", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("batch_digest", sa.String(length=64), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("inserted", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "(data_class = 'synthetic' AND source_key = 'synthetic') OR (data_class = 'verified_real' AND source_key LIKE 'local-%')"
        ),
        sa.CheckConstraint("kind IN ('calendar','listing','industry','daily','fact','action')"),
        sa.CheckConstraint("market IN ('HK','CN_A','US')"),
        sa.CheckConstraint(
            'permissions @> \'{"can_validate": true, "can_retain": true,\n                "can_display": true, "can_derive": true}\'::jsonb'
        ),
        sa.CheckConstraint("row_count > 0 AND inserted > 0 AND inserted <= row_count"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("batch_digest"),
    )
    op.create_index(
        "ix_history_scope", "history_batches", ["data_class", "market", "kind"], unique=False
    )
    op.create_table(
        "history_records",
        sa.Column("batch_id", sa.Integer(), nullable=False),
        sa.Column("effective_date", sa.Date(), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("collected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("logical_key", sa.String(length=64), nullable=False),
        sa.Column("record_hash", sa.String(length=64), nullable=False),
        sa.Column("revision_no", sa.Integer(), nullable=False),
        sa.Column("supersedes_id", sa.Integer(), nullable=True),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "(revision_no = 1 AND supersedes_id IS NULL) OR (revision_no > 1 AND supersedes_id IS NOT NULL)"
        ),
        sa.CheckConstraint("published_at <= available_at AND published_at <= collected_at"),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["history_batches.id"],
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_id"],
            ["history_records.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("logical_key", "revision_no"),
        sa.UniqueConstraint("record_hash"),
        sa.UniqueConstraint("supersedes_id"),
    )
    op.create_index(
        "ix_history_cutoff",
        "history_records",
        ["batch_id", "effective_date", "available_at"],
        unique=False,
    )
    op.create_table(
        "history_snapshots",
        sa.Column("snapshot_id", sa.Integer(), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("record_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.CheckConstraint("jsonb_typeof(record_ids) = 'array'"),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["decision_snapshots.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("snapshot_id"),
    )

    for table in ("history_batches", "history_records", "history_snapshots"):
        op.execute(
            f"CREATE TRIGGER immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION reject_history_change()"
        )


def downgrade():
    op.execute(
        "LOCK TABLE history_batches, history_records, history_snapshots IN ACCESS EXCLUSIVE MODE"
    )
    if op.get_bind().scalar(
        sa.text("""
        SELECT EXISTS (SELECT 1 FROM history_batches)
            OR EXISTS (SELECT 1 FROM history_snapshots)
    """)
    ):
        raise RuntimeError("拒绝有损降级。请使用独立卷恢复导入历史前的备份。")
    op.drop_table("history_snapshots")
    op.drop_index("ix_history_cutoff", table_name="history_records")
    op.drop_table("history_records")
    op.drop_index("ix_history_scope", table_name="history_batches")
    op.drop_table("history_batches")
