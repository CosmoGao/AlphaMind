"""管理端凭据、固定引擎、请求去重与研究输入校验。"""

import sqlalchemy as sa

from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade():
    op.add_column("model_runtimes", sa.Column("encrypted_key", sa.LargeBinary()))
    op.add_column("model_runtimes", sa.Column("cli_engine", sa.String()))
    op.drop_constraint("model_runtimes_check", "model_runtimes", type_="check")
    op.create_check_constraint(
        "ck_model_credential",
        "model_runtimes",
        "num_nonnulls(credential_ref, encrypted_key) = credential_configured::int",
    )
    op.create_check_constraint(
        "ck_cli_engine",
        "model_runtimes",
        "cli_engine IS NULL OR (runtime_type = 'cli_runner' AND cli_engine IN ('fixture','claude'))",
    )
    op.add_column("model_invocation_logs", sa.Column("request_id", sa.Uuid()))
    op.create_unique_constraint("uq_model_request", "model_invocation_logs", ["request_id"])
    op.add_column("model_invocation_logs", sa.Column("input_digest", sa.String(64)))
    op.add_column("model_invocation_logs", sa.Column("cli_engine_snapshot", sa.String()))


def downgrade():
    # 检查与删列处于同一事务，禁止在两者之间新增请求或写入凭据。
    op.execute("LOCK TABLE model_runtimes, model_invocation_logs IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(
        sa.text("""
            SELECT EXISTS (
                SELECT 1 FROM model_invocation_logs
                WHERE request_id IS NOT NULL OR input_digest IS NOT NULL
                    OR cli_engine_snapshot IS NOT NULL
            ) OR EXISTS (
                SELECT 1 FROM model_runtimes
                WHERE encrypted_key IS NOT NULL OR cli_engine IS NOT NULL
            )
        """)
    ):
        raise RuntimeError(
            "拒绝有损降级。0001 无法保留调用元数据、密文或引擎，请在独立卷恢复升级前备份。"
        )
    op.drop_constraint("uq_model_request", "model_invocation_logs", type_="unique")
    for name in ("request_id", "input_digest", "cli_engine_snapshot"):
        op.drop_column("model_invocation_logs", name)
    op.drop_constraint("ck_cli_engine", "model_runtimes", type_="check")
    op.drop_constraint("ck_model_credential", "model_runtimes", type_="check")
    op.drop_column("model_runtimes", "cli_engine")
    op.drop_column("model_runtimes", "encrypted_key")
    op.create_check_constraint(
        "model_runtimes_check",
        "model_runtimes",
        "credential_configured = (credential_ref IS NOT NULL)",
    )
