"""校验与留存走不同入口。只在完整批次校验通过后一次性交付。"""

import re
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import Field, ValidationError

from .common import SourceError, decode_object
from .contracts import (
    SEC_ACCESSION,
    SEC_CIK,
    ZONES,
    AcceptedHash,
    Batch,
    Daily,
    Fact,
    Grant,
    Kind,
    Market,
    Record,
    Scope,
    validate_records,
)
from .examples import example
from .fsds import project_facts
from .probe import PRICE_FIELDS, VOLUME

MAX_FILE_BYTES = 8 * 1024 * 1024


class _BaseEnvelope(Scope):
    schema_version: Literal["v1"]
    timezone: str
    row_count: int = Field(ge=1, le=10000)
    records: list[dict[str, object]]


class _FsdsEnvelope(_BaseEnvelope):
    layout: Literal["sec_fsds"]
    num_count: int = Field(ge=1, le=10000)
    num: list[dict[str, object]]


class _Envelope(_BaseEnvelope):
    layout: Literal[
        "standard", "alpha_daily", "sec_revenues", "daily", "hk_daily", "income", "hk_income"
    ]


def _vendor_date(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch("[0-9]{8}", value):
        raise SourceError("invalid_date")
    return f"{value[:4]}-{value[4:6]}-{value[6:]}"


def _shares(value: object, multiplier: int) -> int:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,19}(?:\.[0-9]{1,6})?", value):
        raise SourceError("invalid_volume")
    volume = Decimal(value) * multiplier
    if volume != int(volume):
        raise SourceError("invalid_volume")
    return int(volume)


def _project_fields(batch: _Envelope, row: dict[str, object]) -> dict[str, object]:
    """仅映射已授权本地选列，时点、版本、标识和单位依据由导入方另附。"""
    if batch.layout == "standard":
        return row
    meta = row.copy()
    fields = meta.pop("fields", None)
    if not isinstance(fields, dict):
        raise SourceError("invalid_columns")
    if batch.market == "US":
        mapped = _us_fields(batch, fields)
        if fields.get("form") in ("10-K/A", "10-Q/A") and meta.get("revision_no") == 1:
            raise SourceError("invalid_revision")
    else:
        mapped = _asia_fields(batch, fields)
    if meta.keys() & mapped.keys():
        raise SourceError("invalid_columns")
    return meta | mapped


def _us_fields(batch: _Envelope, fields: dict[str, object]) -> dict[str, object]:
    if batch.layout == "alpha_daily" and batch.kind == "daily":
        if fields.keys() != {*PRICE_FIELDS, VOLUME}:
            raise SourceError("invalid_columns")
        return {
            "currency": "USD",
            "range_session": "full",
            "adjustment": "raw",
            "open": fields[PRICE_FIELDS[0]],
            "high": fields[PRICE_FIELDS[1]],
            "low": fields[PRICE_FIELDS[2]],
            "close": fields[PRICE_FIELDS[3]],
            "volume": _shares(fields[VOLUME], 1),
        }
    if batch.layout != "sec_revenues" or batch.kind != "fact":
        raise SourceError("market_mismatch")
    # 限单一 US-GAAP 概念，不拼接相近标签。申报日不推算为历史传播时间。
    if (
        fields.keys() != {"cik", "taxonomy", "tag", "unit", "start", "end", "val", "accn", "form"}
        or fields["taxonomy"] != "us-gaap"
        or fields["tag"] != "Revenues"
        or fields["unit"] != "USD"
        or fields["form"] not in ("10-K", "10-K/A", "10-Q", "10-Q/A")
        or not isinstance(fields["cik"], str)
        or not re.fullmatch(SEC_CIK, fields["cik"])
        or not isinstance(fields["accn"], str)
        or not re.fullmatch(SEC_ACCESSION, fields["accn"])
    ):
        raise SourceError("invalid_columns")
    return {
        "source_symbol": fields["cik"],
        "source_version": fields["accn"],
        "period_start": fields["start"],
        "period_end": fields["end"],
        "metric_code": "revenue",
        "value": fields["val"],
        "currency": "USD",
        "unit": "currency",
    }


def _asia_fields(batch: _Envelope, fields: dict[str, object]) -> dict[str, object]:
    hk = batch.market == "HK"
    daily = batch.kind == "daily"
    expected = ("hk_" if hk else "") + ("daily" if daily else "income")
    if batch.layout != expected:
        raise SourceError("market_mismatch")
    symbol = fields.get("ts_code")
    pattern = r"[0-9]{5}\.HK" if hk else r"[0-9]{6}\.(SH|SZ|BJ)"
    if not isinstance(symbol, str) or not re.fullmatch(pattern, symbol):
        raise SourceError("market_mismatch")
    mapped: dict[str, object] = {"source_symbol": symbol}
    if daily:
        if fields.keys() != {"ts_code", "trade_date", "open", "high", "low", "close", "vol"}:
            raise SourceError("invalid_columns")
        mapped.update(
            trade_date=_vendor_date(fields["trade_date"]),
            open=fields["open"],
            high=fields["high"],
            low=fields["low"],
            close=fields["close"],
            volume=_shares(fields["vol"], 1 if hk else 100),
            currency="HKD" if hk else "CNY",
            range_session="continuous" if hk else "full",
            adjustment="raw",
        )
    else:
        if hk:
            if (
                fields.keys() != {"ts_code", "end_date", "ind_name", "ind_value"}
                or fields["ind_name"] != "营业额"
            ):
                raise SourceError("invalid_columns")
            value = fields["ind_value"]
        else:
            if (
                fields.keys() != {"ts_code", "end_date", "report_type", "revenue"}
                or fields["report_type"] != "1"
            ):
                raise SourceError("invalid_columns")
            value = fields["revenue"]
        mapped.update(
            period_end=_vendor_date(fields["end_date"]),
            metric_code="revenue",
            currency="CNY",
            unit="currency",
            value=value,
        )
    return mapped


def _normalize(
    payload: dict[str, object],
    grant: Grant,
    half_days: frozenset[date] = frozenset(),
    accepted_hash: AcceptedHash | None = None,
) -> Batch:
    try:
        batch = (
            _FsdsEnvelope.model_validate(payload)
            if payload.get("layout") == "sec_fsds"
            else _Envelope.model_validate(payload)
        )
        if (batch.source_key, batch.market, batch.kind) != (
            grant.source_key,
            grant.market,
            grant.kind,
        ):
            raise SourceError("scope_mismatch")
        if batch.timezone != ZONES[batch.market]:
            raise SourceError("market_mismatch")
        if batch.row_count != len(batch.records):
            raise SourceError("count_mismatch")
        model = Daily if batch.kind == "daily" else Fact
        scope = {"source_key": batch.source_key, "market": batch.market, "kind": batch.kind}
        rows: list[Record] = []
        if isinstance(batch, _FsdsEnvelope):
            if batch.market != "US" or batch.kind != "fact":
                raise SourceError("market_mismatch")
            if batch.num_count != len(batch.num):
                raise SourceError("count_mismatch")
            rows.extend(project_facts(batch.records, batch.num, scope))
        else:
            for row in batch.records:
                if scope.keys() & row.keys():
                    raise SourceError("invalid_columns")
                rows.append(model.model_validate(scope | _project_fields(batch, row)))
        cik_owners: dict[str, str] = {}
        for record in rows:
            # 同一 CIK 跨报告期仍指向同一申报人。交易代码可能复用，不能套用此规则。
            if (
                batch.layout in ("sec_revenues", "sec_fsds")
                and cik_owners.setdefault(record.source_symbol, record.issuer_id)
                != record.issuer_id
            ):
                raise SourceError("identity_conflict")
        validated = validate_records(batch, tuple(rows), half_days, accepted_hash)
    except ValidationError as exc:
        if any({"published_at", "available_at"} & set(e["loc"]) for e in exc.errors()):
            raise SourceError("invalid_time") from None
        raise SourceError("invalid_columns") from None
    except OverflowError:
        raise SourceError("invalid_time") from None
    return Batch(grant, batch.timezone, batch.layout, validated)


def _read(
    path: Path, grant: Grant, half_days: frozenset[date], accepted_hash: AcceptedHash | None = None
) -> Batch:
    synthetic = grant.source_key == "synthetic" and grant.data_class == "synthetic"
    local = grant.source_key.startswith("local-") and grant.data_class in (
        "verified_real",
        "pending_authorization",
    )
    if not grant.can_validate or not (synthetic or local):
        raise SourceError("access_denied")
    return _normalize(read_object(path), grant, half_days, accepted_hash)


def read_object(path: Path) -> dict[str, object]:
    try:
        if not path.is_file():
            raise SourceError("file_error")
        with path.open("rb") as file:
            body = file.read(MAX_FILE_BYTES + 1)
    except (OSError, ValueError):
        raise SourceError("file_error") from None
    if len(body) > MAX_FILE_BYTES:
        raise SourceError("file_too_large")
    return decode_object(body)


def synthetic_batch(market: Market, kind: Kind) -> Batch:
    grant = Grant(
        source_key="synthetic",
        market=market,
        kind=kind,
        evidence_id="built-in",
        data_class="synthetic",
        can_validate=True,
    )
    return _normalize(example(market, kind), grant)


def read_for_storage(
    path: Path,
    grant: Grant,
    *,
    half_days: frozenset[date] = frozenset(),
    accepted_hash: AcceptedHash | None = None,
) -> Batch:
    """仅返回获准留存的本地标准记录，不执行任何数据库写入。"""
    if (
        grant.data_class != "verified_real"
        or not grant.can_retain
        or not grant.source_key.startswith("local-")
    ):
        raise SourceError("retention_denied")
    return _read(path, grant, half_days, accepted_hash)


def summary(batch: Batch, cutoff: datetime | None = None) -> dict[str, object]:
    result: dict[str, object] = {
        "mode": "synthetic" if batch.grant.source_key == "synthetic" else "local_check",
        "data_class": batch.grant.data_class,
        "market": batch.grant.market,
        "kind": batch.grant.kind,
        "rows": len(batch.records),
        "revisions": sum(r.revision_no > 1 for r in batch.records),
        "retain": False,
    }
    if cutoff is not None:
        visible = batch.as_of(cutoff)
        result["visible"] = len(visible)
        result["visible_revisions"] = sum(row.revision_no > 1 for row in visible)
    return result


def check_file(
    path: Path,
    grant: Grant,
    cutoff: datetime | None = None,
    *,
    half_days: frozenset[date] = frozenset(),
) -> dict[str, object]:
    return summary(_read(path, grant, half_days), cutoff)
