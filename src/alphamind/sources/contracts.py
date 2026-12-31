"""按来源、市场和数据类型隔离一批记录。所有时间在边界转为 UTC。"""

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Literal, Self
from zoneinfo import ZoneInfo

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from .common import SourceError

type Market = Literal["US", "HK", "CN_A"]
type Kind = Literal["daily", "fact"]
ZONES = {"US": "America/New_York", "HK": "Asia/Hong_Kong", "CN_A": "Asia/Shanghai"}
CURRENCIES = {"US": "USD", "HK": "HKD", "CN_A": "CNY"}


def instant(value: object) -> datetime:
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?"
        r"(?:Z|[+-](?:(?:0[0-9]|1[0-3]):[0-5][0-9]|14:00))",
        value,
    ):
        raise SourceError("invalid_time")
    try:
        if value.endswith("-00:00"):
            raise SourceError("invalid_time")
        return datetime.fromisoformat(value).astimezone(UTC)
    except (ValueError, OverflowError):
        raise SourceError("invalid_time") from None


def _date(value: object) -> date:
    if not isinstance(value, str):
        raise SourceError("invalid_date")
    try:
        day = date.fromisoformat(value)
    except ValueError:
        raise SourceError("invalid_date") from None
    if day.isoformat() != value:
        raise SourceError("invalid_date")
    return day


def _amount(value: object) -> Decimal:
    if not isinstance(value, str) or not re.fullmatch(r"-?[0-9]{1,24}(?:\.[0-9]{1,10})?", value):
        raise SourceError("invalid_amount")
    return Decimal(value)


Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,95}$")]
Instant = Annotated[datetime, BeforeValidator(instant)]
Day = Annotated[date, BeforeValidator(_date)]
Amount = Annotated[Decimal, BeforeValidator(_amount)]


class StrictModel(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid", hide_input_in_errors=True)


class Scope(StrictModel):
    source_key: Identifier
    market: Market
    kind: Kind


class Grant(Scope):
    """由外部已复核的权限台账提供，文件没有声明权限的入口。"""

    evidence_id: Identifier
    can_validate: bool = False
    can_retain: bool = False
    can_derive: bool = False
    can_display: bool = False
    can_redistribute: bool = False


class Revision(StrictModel):
    issuer_id: Identifier
    source_symbol: Identifier
    currency: Literal["USD", "CNY", "HKD"]
    published_at: Instant
    available_at: Instant
    collected_at: Instant
    evidence_id: Identifier
    revision_no: int = Field(ge=1)
    source_version: Identifier
    supersedes: Identifier | None

    @model_validator(mode="after")
    def check_revision(self) -> Self:
        if (self.revision_no == 1) != (self.supersedes is None):
            raise SourceError("invalid_revision")
        now = datetime.now(UTC)
        if not (
            self.published_at <= self.available_at <= now
            and self.published_at <= self.collected_at <= now
        ):
            raise SourceError("invalid_time")
        return self


class Daily(Revision):
    security_id: Identifier
    trade_date: Day
    adjustment: Literal["raw"]
    range_session: Literal["full", "continuous"]
    open: Amount
    high: Amount
    low: Amount
    close: Amount
    volume: int = Field(ge=0, le=2**63 - 1)

    @property
    def key(self) -> tuple[object, ...]:
        return self.security_id, self.trade_date

    @model_validator(mode="after")
    def check_prices(self) -> Self:
        if not (0 < self.low <= self.high and self.open > 0 and self.close > 0):
            raise SourceError("invalid_price")
        if self.range_session == "full" and not (
            self.low <= self.open <= self.high and self.low <= self.close <= self.high
        ):
            raise SourceError("invalid_price")
        return self


class Fact(Revision):
    metric_code: Literal["revenue", "net_income", "operating_cash_flow", "liabilities", "assets"]
    period_start: Day | None
    period_end: Day
    unit: Literal["currency"]
    value: Amount

    @property
    def key(self) -> tuple[object, ...]:
        return self.issuer_id, self.metric_code, self.period_start, self.period_end

    @model_validator(mode="after")
    def check_period(self) -> Self:
        if self.metric_code in ("assets", "liabilities"):
            if self.period_start is not None:
                raise SourceError("invalid_period")
        elif self.period_start is None or self.period_start > self.period_end:
            raise SourceError("invalid_period")
        return self


type Record = Daily | Fact


def validate_records(scope: Scope, records: tuple[Record, ...]) -> tuple[Record, ...]:
    zone = ZoneInfo(ZONES[scope.market])
    owners: dict[str, str] = {}
    previous: dict[tuple[object, ...], Record] = {}
    seen: set[tuple[object, ...]] = set()
    ordered = tuple(sorted(records, key=lambda r: (r.key, r.revision_no)))
    for row in ordered:
        if isinstance(row, Daily):
            if row.currency != CURRENCIES[scope.market] or (
                row.range_session == "continuous" and scope.market != "HK"
            ):
                raise SourceError("market_mismatch")
            if owners.setdefault(row.security_id, row.issuer_id) != row.issuer_id:
                raise SourceError("identity_conflict")
            day = row.trade_date
        else:
            day = row.period_end
        if day > row.published_at.astimezone(zone).date():
            raise SourceError("invalid_date")
        prior = previous.get(row.key)
        version = (*row.key, row.source_version)
        if version in seen or (prior and prior.revision_no == row.revision_no):
            raise SourceError("duplicate_record")
        if row.revision_no != (prior.revision_no + 1 if prior else 1) or (
            prior
            and (
                row.supersedes != prior.source_version
                or row.published_at < prior.published_at
                or row.available_at < prior.available_at
                or row.currency != prior.currency
                or row.source_symbol != prior.source_symbol
                or (
                    isinstance(row, Daily)
                    and isinstance(prior, Daily)
                    and row.range_session != prior.range_session
                )
            )
        ):
            raise SourceError("invalid_revision")
        previous[row.key] = row
        seen.add(version)
    return ordered


@dataclass(frozen=True)
class Batch:
    grant: Grant
    timezone: str
    layout: str
    records: tuple[Record, ...]

    def as_of(self, cutoff: datetime) -> tuple[Record, ...]:
        """完整链先筛公开和可用时间。补采时间不反推历史可用时间。"""
        if cutoff.utcoffset() is None:
            raise SourceError("invalid_time")
        cutoff = cutoff.astimezone(UTC)
        latest: dict[tuple[object, ...], Record] = {}
        for row in self.records:
            if row.published_at <= cutoff and row.available_at <= cutoff:
                latest[row.key] = row
        return tuple(latest.values())
