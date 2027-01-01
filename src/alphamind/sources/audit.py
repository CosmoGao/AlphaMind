"""离线审计台账或冻结清单。仅返回来源依据、摘要、汇总和固定错误分类。"""

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from pydantic import Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from alphamind.db.models import HistoryBatch
from alphamind.domain.history.contracts import Access, Calendar, Dataset, Entry
from alphamind.domain.history.ingest import Ledger, read_source
from alphamind.domain.history.query import snapshot_evidence
from alphamind.domain.history.store import Row, validate_rows
from alphamind.domain.pit import SnapshotConflict
from alphamind.domain.synthetic import digest

from .common import SourceError
from .contracts import SEC_ACCESSION, SEC_CIK, Fact, StrictModel, instant
from .coverage import Control, measure
from .fees import Fee, FeeFile, FeeGrant, freeze_fees
from .files import read_object


class FeeSource(StrictModel):
    file: str
    grant: FeeGrant


class FeeLedger(StrictModel):
    files: list[FeeSource] = Field(min_length=1, max_length=100)


class Controls(StrictModel):
    years: list[Control]


@dataclass
class Audit:
    grants: list[Row] = field(default_factory=list)
    reasons: list[Row] = field(default_factory=list)
    coverage: list[Row] = field(default_factory=list)
    rows: list[Row] = field(default_factory=list)
    batches: int = 0
    snapshot_digest: str | None = None
    fees: tuple[Fee, ...] = ()
    cutoff: datetime | None = None

    def check(self, grant: Access | FeeGrant, dataset: Dataset) -> None:
        self.grants.append(grant.model_dump())
        if grant.data_class != "verified_real":
            self.reasons.append(
                {
                    "code": "not_verified_real",
                    "kind": grant.kind,
                    "market": grant.market,
                    "data_class": grant.data_class,
                }
            )
        grant.check(dataset)

    def report(self) -> Row:
        reasons = self.reasons.copy()
        if not self.batches:
            reasons.append({"code": "no_verified_real_batches"})
        return {
            "verified_real_batches": self.batches,
            "eligible_for_real_experiment": not reasons,
            "blocking_reasons": reasons,
            "permissions": self.grants,
            "coverage": self.coverage,
            "snapshot_digest": self.snapshot_digest,
            "records_digest": digest(sorted(r["record_hash"] for r in self.rows))
            if self.rows
            else None,
            "fee_digest": digest([f.model_dump(mode="json") for f in self.fees])
            if self.fees
            else None,
        }

    def load_ledger(self, path: Path) -> set[tuple[str, str]]:
        if path.is_dir():
            path = path / "ledger.json"
        ledger = Ledger.model_validate(read_object(path))
        for source in ledger.files:
            self.check(source.grant, "verified_real")
        # 按逻辑键、版本去重，保存全部历版的摘要以发现跨文件冲突。
        seen: dict[tuple[object, ...], str] = {}
        latest: dict[tuple[object, ...], Entry] = {}
        ciks: set[tuple[str, str]] = set()
        batches = 0
        for source in sorted(ledger.files, key=lambda item: item.grant.kind != "calendar"):
            grant = source.grant
            halves: frozenset[date] = frozenset()
            if grant.kind == "daily":
                halves = frozenset(
                    r.effective_date
                    for r in latest.values()
                    if isinstance(r, Calendar) and r.market == grant.market and r.session == "half"
                )
            _, batch = read_source(path.parent / source.file, grant, halves)
            new = False
            for row in batch:
                key = row.market, row.kind, *row.key
                version = *key, row.revision_no
                if version in seen:
                    if seen[version] != row.record_hash:
                        raise SourceError("version_conflict")
                    continue
                seen[version] = row.record_hash
                if (
                    isinstance(row, Fact)
                    and row.market == "US"
                    and re.fullmatch(SEC_CIK, row.source_symbol)
                    and re.fullmatch(SEC_ACCESSION, row.source_version)
                ):
                    ciks.add((row.source_key, row.source_symbol))
                new = True
                if key not in latest or latest[key].revision_no < row.revision_no:
                    latest[key] = row
            batches += int(new)
        self.batches = batches
        self.rows = [r.model_dump(mode="json") for r in latest.values()]
        return ciks

    def snapshot(self, db: Session, snapshot_id: int) -> Dataset:
        view, self.rows = snapshot_evidence(db, snapshot_id)
        self.snapshot_digest = view["snapshot_digest"]
        self.cutoff = instant(view["cutoff"])
        dataset: Dataset = view["data_class"]
        ids = {r["batch_id"] for r in self.rows}
        for batch in db.scalars(
            select(HistoryBatch).where(HistoryBatch.id.in_(ids)).order_by(HistoryBatch.id)
        ):
            grant = Access.model_validate(batch.permissions)
            if (grant.market, grant.kind, grant.source_key) != (
                batch.market,
                batch.kind,
                batch.source_key,
            ):
                raise SourceError("scope_mismatch")
            self.check(grant, dataset)
            self.batches += int(dataset == "verified_real")
        return dataset

    def read_fees(self, path: Path, dataset: Dataset) -> None:
        ledger = FeeLedger.model_validate(read_object(path))
        for item in ledger.files:
            self.check(item.grant, dataset)
        rows: list[Fee] = []
        for item in ledger.files:
            file = FeeFile.model_validate(read_object(path.parent / item.file))
            rows.extend(
                f
                for f in file.freeze(item.grant)
                if not self.cutoff or f.available_at <= self.cutoff
            )
        self.fees = freeze_fees(rows)


def audit(
    *,
    ledger: Path | None = None,
    fees: Path | None = None,
    controls: Path | None = None,
    db: Session | None = None,
    snapshot_id: int | None = None,
) -> Row:
    result = Audit()
    try:
        ciks: set[tuple[str, str]] = set()
        dataset: Dataset = "verified_real"
        if ledger is not None and snapshot_id is None:
            ciks = result.load_ledger(ledger)
        elif snapshot_id is not None and db is not None and ledger is None:
            dataset = result.snapshot(db, snapshot_id)
        else:
            raise SourceError("missing_input")
        markets = sorted({r["market"] for r in result.rows})
        if fees:
            result.read_fees(fees, dataset)
            if any(f.market not in markets for f in result.fees):
                raise SourceError("scope_mismatch")
        totals = Controls.model_validate(read_object(controls)).years if controls else []
        if len({(c.market, c.year, c.stratum) for c in totals}) != len(totals):
            raise SourceError("duplicate_control")
        for market in markets:
            rows = [r for r in result.rows if r["market"] == market]
            try:
                validate_rows(rows, ciks if market == "US" else set())
            except SourceError as exc:
                result.reasons.append({"code": str(exc), "market": market})
            result.coverage.extend(
                measure(
                    market,
                    rows,
                    tuple(f for f in result.fees if f.market == market),
                    [c for c in totals if c.market == market],
                    [g for g in result.grants if g["market"] == market],
                    result.reasons,
                )
            )
    except SnapshotConflict as exc:
        result.reasons.append({"code": exc.code})
    except SourceError as exc:
        result.reasons.append({"code": str(exc)})
    except ValidationError as exc:
        missing_time = any({"published_at", "available_at"} & set(e["loc"]) for e in exc.errors())
        result.reasons.append({"code": "invalid_time" if missing_time else "invalid_columns"})
    except OverflowError:
        result.reasons.append({"code": "invalid_time"})
    return result.report()
