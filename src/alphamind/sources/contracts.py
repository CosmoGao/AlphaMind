"""按来源、市场和数据类型隔离一批记录。所有时间在边界转为 UTC。"""

import hashlib
import json
import re
from calendar import isleap
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Annotated, Literal, Self, TypeVar
from zoneinfo import ZoneInfo

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, computed_field, model_validator

from .common import SourceError

type Market = Literal["US", "HK", "CN_A"]
type Kind = Literal["daily", "fact"]
type DataClass = Literal["verified_real", "probe_only", "synthetic", "pending_authorization"]
ZONES = {"US": "America/New_York", "HK": "Asia/Hong_Kong", "CN_A": "Asia/Shanghai"}
CURRENCIES = {"US": "USD", "HK": "HKD", "CN_A": "CNY"}
# 常规日线的最早公开边界。港股收市竞价取随机收市窗口的末端。
REGULAR_CLOSE = {"US": time(16), "HK": time(16, 10), "CN_A": time(15)}
HALF_DAY_CLOSE = {"US": time(13), "HK": time(12, 10)}
SEC_CIK = r"^[0-9]{10}$"
SEC_ACCESSION = r"^[0-9]{10}-[0-9]{2}-[0-9]{6}$"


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
# 仅扩展列在未提供时从标准载荷和 record_hash 一并省略。v1 的空值仍参与摘要。
T = TypeVar("T")
Extension = Annotated[T | None, Field(exclude_if=lambda value: value is None)]


class StrictModel(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid", hide_input_in_errors=True)


class Scope(StrictModel):
    source_key: Identifier
    market: Market
    kind: Kind


class Permissions(StrictModel):
    """由外部已复核的权限台账提供，文件没有声明权限的入口。"""

    evidence_id: Identifier
    data_class: DataClass = "pending_authorization"
    can_auto_access: bool = False
    can_validate: bool = False
    can_retain: bool = False
    can_derive: bool = False
    can_display: bool = False
    can_redistribute: bool = False


class LocalGrant(Permissions):
    source_key: Identifier
    market: Market

    def check(self, dataset: Literal["verified_real", "synthetic"]) -> None:
        allowed = (
            self.source_key == "synthetic"
            if dataset == "synthetic"
            else self.source_key.startswith("local-") and len(self.source_key) > 6
        )
        if not (
            allowed
            and self.data_class == dataset
            and self.can_validate
            and self.can_retain
            and self.can_display
            and self.can_derive
        ):
            raise SourceError("permission_denied")


class Grant(Permissions, Scope):
    pass


def canonical_decimal(value: Decimal) -> str:
    """摘要使用定点十进制，消除小数尾零和负零，不经浮点或上下文舍入。"""
    if not value:
        return "0"
    digits = format(value, "f")
    return digits.rstrip("0").rstrip(".") if "." in digits else digits


def _canonical(value: object) -> str:
    if isinstance(value, Decimal):
        return canonical_decimal(value)
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError("unsupported_value")


class Version(StrictModel):
    published_at: Instant
    available_at: Instant
    collected_at: Instant
    evidence_id: Identifier
    revision_no: int = Field(ge=1)
    source_version: Identifier
    supersedes: Identifier | None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def record_hash(self) -> str:
        """以标准化版本内容判重，同一版本的再次采集不改变摘要。"""
        fields = self.model_dump(exclude={"record_hash", "collected_at"})
        body = json.dumps({"v1": fields}, sort_keys=True, separators=(",", ":"), default=_canonical)
        return hashlib.sha256(body.encode("utf-8")).hexdigest()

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


class Revision(Version, Scope):
    issuer_id: Identifier
    source_symbol: Identifier
    currency: Literal["USD", "CNY", "HKD"]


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
    open_tradable: Extension[bool] = None
    halted_at_open: Extension[bool] = None
    limit_up_open: Extension[bool] = None
    limit_down_open: Extension[bool] = None

    @property
    def key(self) -> tuple[object, ...]:
        return self.security_id, self.trade_date

    @model_validator(mode="after")
    def check_prices(self) -> Self:
        if (self.halted_at_open and self.open_tradable) or (
            self.limit_up_open and self.limit_down_open
        ):
            raise SourceError("invalid_open")
        if not (0 < self.low <= self.high and self.open > 0 and self.close > 0):
            raise SourceError("invalid_price")
        if self.range_session == "full" and not (
            self.low <= self.open <= self.high and self.low <= self.close <= self.high
        ):
            raise SourceError("invalid_price")
        return self


class SecIdentity(StrictModel):
    """标准化后的 SUB 身份。保留显式空 SIC，与没有 SUB 证据区分。"""

    cik: str = Field(pattern=SEC_CIK)
    sic: str | None = Field(pattern=r"^[0-9]{4}$")


class FilingFields(StrictModel):
    """财报与历史行业共用的申报原件字段，独立于各来源的可用时点。"""

    fiscal_year: Extension[Annotated[int, Field(ge=1000, le=9999)]] = None
    fiscal_period: Extension[Identifier] = None
    form_type: Extension[Annotated[str, Field(pattern=r"^[A-Za-z0-9./_-]{1,32}$")]] = None
    filed_date: Extension[Day] = None
    accepted_at: Extension[Instant] = None
    sec_sub: Extension[SecIdentity] = None


def us_annual_form(revision_no: int) -> str:
    """美股年报首版与后续更正使用不同表单，标为 FY 不能替代表单核验。"""
    return "10-K" if revision_no == 1 else "10-K/A"


def full_year(start: date, end: date) -> bool:
    """原件起止均含当日，支持公历年度和按周结账的 52/53 周年度。"""
    february = start.year if start.month <= 2 else start.year + 1
    return (end - start).days + 1 in (52 * 7, 53 * 7, 365 + isleap(february))


class Fact(Revision, FilingFields):
    metric_code: Literal["revenue", "net_income", "operating_cash_flow", "liabilities", "assets"]
    period_start: Day | None
    period_end: Day
    unit: Literal["currency"]
    value: Amount
    consolidation_scope: Extension[Identifier] = None

    @property
    def key(self) -> tuple[object, ...]:
        return self.issuer_id, self.metric_code, self.period_start, self.period_end

    @model_validator(mode="after")
    def check_period(self) -> Self:
        if self.sec_sub and (
            self.market != "US"
            or not re.fullmatch(SEC_ACCESSION, self.source_version)
            or self.source_symbol != self.sec_sub.cik
        ):
            raise SourceError("identity_conflict")
        if self.accepted_at and self.accepted_at >= self.published_at:
            raise SourceError("invalid_time")
        if self.form_type == "10-K/A" and self.revision_no == 1:
            raise SourceError("invalid_revision")
        if self.metric_code in ("assets", "liabilities"):
            if self.period_start is not None:
                raise SourceError("invalid_period")
        elif self.period_start is None or self.period_start > self.period_end:
            raise SourceError("invalid_period")
        return self


type Record = Daily | Fact
type AcceptedHash = Callable[[Daily], str | None]


def validate_records(
    scope: Scope,
    records: tuple[Record, ...],
    half_days: frozenset[date],
    accepted_hash: AcceptedHash | None = None,
) -> tuple[Record, ...]:
    zone = ZoneInfo(ZONES[scope.market])
    owners: dict[str, str] = {}
    # 在单一来源、市场和类型内，独立检查来源标识到内部对象的映射。
    source_owners: dict[tuple[object, ...], str] = {}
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
            source_key: tuple[object, ...] = (row.source_symbol, day)
            owner = row.security_id
        else:
            day = row.period_end
            source_key = (row.source_symbol, row.metric_code, row.period_start, day)
            owner = row.issuer_id
        if source_owners.setdefault(source_key, owner) != owner:
            raise SourceError("identity_conflict")
        published = row.published_at.astimezone(zone)
        if day > published.date():
            raise SourceError("invalid_date")
        if isinstance(row, Daily) and day == published.date():
            close = REGULAR_CLOSE[scope.market]
            if day in half_days:
                close = HALF_DAY_CLOSE.get(scope.market, close)
            if published.time() < close:
                # 日历更正后，只有已入库且内容未变的旧版可以随完整修订链重送。
                prior_hash = accepted_hash(row) if accepted_hash else None
                if prior_hash is None:
                    raise SourceError("before_close")
                if prior_hash != row.record_hash:
                    raise SourceError("version_conflict")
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
