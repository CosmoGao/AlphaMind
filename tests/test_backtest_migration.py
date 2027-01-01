import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from alphamind.db.base import Base


def test_immutable_tables(db):
    tables = [name for name in Base.metadata.tables if name.startswith("backtest_")]
    assert len(tables) == 5
    for table in tables:
        for statement in ("DELETE FROM {}", "UPDATE {} SET id=id", "TRUNCATE {} CASCADE"):
            with pytest.raises(DBAPIError) as exc, db.begin_nested():
                db.execute(text(statement.format(table)))
            assert exc.value.orig.sqlstate == "P0001"


def test_roundtrip_and_refusal(db):
    from datetime import date

    from alembic.config import Config

    from alembic import command
    from alphamind.domain.backtest import run, store, synthetic

    cfg = Config("alembic.ini")
    cfg.attributes["connection"] = db.connection()
    command.downgrade(cfg, "0004")
    command.upgrade(cfg, "head")
    command.check(cfg)
    report = run(synthetic(start=date(2020, 1, 1), end=date(2020, 1, 10), size=2))
    key = store.save(db, report)
    with pytest.raises(RuntimeError, match="拒绝有损降级"):
        command.downgrade(cfg, "0004")
    command.check(cfg)
    assert store.summary(db, key)["result_digest"] == report["result_digest"]
