"""不可变的单市场实验输入。金额以本币主单位表示，证券标识不随代码变更。"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo

from alphamind.sources.contracts import HALF_DAY_CLOSE, REGULAR_CLOSE, ZONES, Market

type Side = Literal["buy", "sell"]
type DataClass = Literal["synthetic", "verified_real"]
ZERO = Decimal(0)
INITIAL = Decimal(1_000_000)
GROUPS = ("price_only", "price_plus_fundamental", "price_plus_industry", "combined")
VERSION = "experiment-v1"


@dataclass(frozen=True, kw_only=True)
class Version:
    published_at: datetime | date
    available_at: datetime | date
    source_version: str
    revision_no: int = 1

    def __post_init__(self) -> None:
        for at in (self.published_at, self.available_at):
            if isinstance(at, datetime) and at.utcoffset() is None:
                raise ValueError("timezone_required")
        if self.revision_no < 1 or not self.source_version:
            raise ValueError("missing_version")


@dataclass(frozen=True)
class Session(Version):
    day: date
    session: Literal["regular", "half", "closed"]
    settlement_days: int | None

    def instant(self, market: Market, *, opening: bool = False) -> datetime:
        if opening:
            t = time(9, 30)
        else:
            t = (HALF_DAY_CLOSE if self.session == "half" else REGULAR_CLOSE)[market]
        return datetime.combine(self.day, t, ZoneInfo(ZONES[market])).astimezone(UTC)

    def cutoff(self, market: Market) -> datetime:
        return self.instant(market) + timedelta(hours=2)


@dataclass(frozen=True, kw_only=True)
class PlannedSession(Session):
    """冻结时可见的后续日历证据，仅用于判断当周最后交易日。"""

    frozen_at: datetime
    snapshot_ref: str
    batch_ref: str
    record_id: int
    record_hash: str
    collected_at: datetime


@dataclass(frozen=True)
class Listing(Version):
    security_id: str
    issuer_id: str
    effective_date: date
    state: Literal["active", "suspended", "delisted"]
    exchange: str
    lot_size: int
    listing_date: date | None
    security_type: str | None
    is_primary_listing: bool | None
    settlement_amount: Decimal | None = None
    settlement_date: date | None = None

    @property
    def settled_terms(self) -> bool:
        return (
            self.settlement_amount is not None
            and self.settlement_amount >= 0
            and self.settlement_date is not None
            and self.settlement_date >= self.effective_date
        )


@dataclass(frozen=True)
class Industry(Version):
    security_id: str
    effective_date: date
    sector_code: str | None
    taxonomy: str
    valid_until: date | None = None


@dataclass(frozen=True)
class Bar(Version):
    security_id: str
    day: date
    open: Decimal
    close: Decimal
    volume: int
    open_tradable: bool | None
    halted_at_open: bool = False
    limit_up_open: bool = False
    limit_down_open: bool = False

    def rejection(self, side: Side) -> str | None:
        if self.halted_at_open:
            return "halted"
        if self.limit_up_open and side == "buy":
            return "limit_up"
        if self.limit_down_open and side == "sell":
            return "limit_down"
        if self.open_tradable is not True or self.open <= 0:
            return "unverified_open"
        return None


@dataclass(frozen=True)
class Fact(Version):
    issuer_id: str
    metric: Literal["net_income", "assets"]
    period_start: date | None
    period_end: date
    value: Decimal
    currency: str
    fiscal_period: str | None
    consolidation_scope: str | None
    source_key: str | None = None
    fiscal_year: int | None = None
    form_type: str | None = None


@dataclass(frozen=True)
class Action(Version):
    security_id: str
    action_id: str
    effective_date: date
    ex_date: date
    payment_date: date
    ratio: Decimal = Decimal(1)
    amount: Decimal = ZERO


@dataclass(frozen=True)
class Fee(Version):
    market: Market
    currency: str
    side: Side
    effective_date: date
    valid_until: date | None
    commission_rate: Decimal
    commission_per_share: Decimal
    min_commission: Decimal
    fixed_fee: Decimal
    stamp_duty_rate: Decimal
    exchange_regulatory_rate: Decimal
    slippage_bps: Decimal
    settlement_days: int
    sellable_after_days: int
    evidence_id: str
    schema_version: Literal["fee-v1"] = "fee-v1"


@dataclass(frozen=True)
class Inputs:
    market: Market
    calendar: tuple[Session, ...]
    listings: tuple[Listing, ...]
    industries: tuple[Industry, ...]
    bars: tuple[Bar, ...]
    facts: tuple[Fact, ...]
    actions: tuple[Action, ...]
    fees: tuple[Fee, ...]
    batches: tuple[str, ...]
    snapshots: tuple[str, ...] = ()
    data_class: DataClass = "synthetic"
    eligible_for_real_experiment: bool = False
    blocking_reasons: tuple[str, ...] = ("no_verified_real_batches",)
    industry_gaps: tuple[tuple[date, str], ...] = ()
    calendar_plans: tuple[PlannedSession, ...] = ()
