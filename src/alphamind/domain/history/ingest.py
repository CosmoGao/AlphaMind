"""仅限本机管理员的离线导入。台账是独立受信输入，文件和 Web 请求均不能自授权限。"""

from datetime import date
from pathlib import Path
from typing import Any

from pydantic import Field, ValidationError
from sqlalchemy.orm import Session

from alphamind.sources.common import SourceError
from alphamind.sources.contracts import AcceptedHash, Grant, StrictModel
from alphamind.sources.files import read_for_storage, read_object

from .contracts import Access, Entry, Envelope
from .store import accepted_daily_hash, append_batch, lock, records, validate_market


class SourceFile(StrictModel):
    file: str
    grant: Access


class Ledger(StrictModel):
    files: list[SourceFile] = Field(min_length=1, max_length=100)


def read_source(
    source: Path,
    grant: Access,
    halves: frozenset[date],
    accepted_hash: AcceptedHash | None = None,
) -> tuple[str, tuple[Entry, ...]]:
    """导入和离线审计共用同一文件解析、权限及版本校验。"""
    grant.check("verified_real")
    if grant.kind in ("daily", "fact"):
        batch = read_for_storage(
            source,
            Grant.model_validate(grant.model_dump()),
            half_days=halves,
            accepted_hash=accepted_hash,
        )
        return batch.layout, batch.records
    envelope = Envelope.model_validate(read_object(source))
    return envelope.layout, tuple(envelope.normalize(grant))


def import_local(db: Session, path: Path) -> list[dict[str, Any]]:
    try:
        ledger = Ledger.model_validate(read_object(path))
        for item in ledger.files:
            item.grant.check("verified_real")
        results = []
        with db.begin_nested():
            lock(db)
            # 可信日历独立授权，日线文件不能自报半日市。
            for item in sorted(ledger.files, key=lambda f: f.grant.kind != "calendar"):
                grant = item.grant
                source = path.parent / item.file
                halves: frozenset[date] = frozenset()
                if grant.kind == "daily":
                    halves = frozenset(
                        date.fromisoformat(row["effective_date"])
                        for row in records(db, "verified_real", grant.market, kind="calendar")
                        if row["session"] == "half"
                    )
                layout, rows = read_source(
                    source,
                    grant,
                    halves,
                    accepted_hash=lambda row: accepted_daily_hash(db, "verified_real", row),
                )
                counts = append_batch(db, grant, "verified_real", layout, rows)
                results.append({"market": grant.market, "kind": grant.kind, **counts})
            for market in {item.grant.market for item in ledger.files}:
                validate_market(db, "verified_real", market)
        return results
    except (ValidationError, OverflowError):
        raise SourceError("invalid_columns") from None
