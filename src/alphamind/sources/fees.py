"""独立冻结的本币费表。文件不授予权限，费率不从缺省值推断。"""

from datetime import UTC, datetime
from itertools import pairwise
from typing import Annotated, Literal, Self

from pydantic import Field, PlainSerializer, model_validator

from .common import SourceError
from .contracts import (
    CURRENCIES,
    Amount,
    Day,
    Identifier,
    Instant,
    LocalGrant,
    Market,
    StrictModel,
    canonical_decimal,
)

Days = Annotated[str, Field(pattern=r"^[0-9]{1,5}$")]
Charge = Annotated[Amount, Field(ge=0), PlainSerializer(canonical_decimal, when_used="json")]


class Fee(StrictModel):
    schema_version: Literal["fee-v1"]
    market: Market
    currency: Literal["USD", "CNY", "HKD"]
    side: Literal["buy", "sell"]
    effective_date: Day
    valid_until: Day | None
    commission_rate: Charge
    commission_per_share: Charge
    min_commission: Charge
    fixed_fee: Charge
    stamp_duty_rate: Charge
    exchange_regulatory_rate: Charge
    slippage_bps: Charge
    settlement_days: Days
    sellable_after_days: Days
    evidence_id: Identifier
    source_version: Identifier
    published_at: Instant
    available_at: Instant

    @model_validator(mode="after")
    def check_fee(self) -> Self:
        if self.currency != CURRENCIES[self.market]:
            raise SourceError("market_mismatch")
        if not self.published_at <= self.available_at <= datetime.now(UTC):
            raise SourceError("invalid_time")
        if self.valid_until is not None and self.valid_until <= self.effective_date:
            raise SourceError("invalid_fee_interval")
        return self


class FeeGrant(LocalGrant):
    kind: Literal["fee"]


class FeeFile(StrictModel):
    source_key: Identifier
    row_count: int = Field(ge=1, le=10000)
    records: list[Fee]

    def freeze(self, grant: FeeGrant) -> tuple[Fee, ...]:
        if self.source_key != grant.source_key or any(
            f.market != grant.market for f in self.records
        ):
            raise SourceError("scope_mismatch")
        if len(self.records) != self.row_count:
            raise SourceError("count_mismatch")
        return freeze_fees(self.records)


def freeze_fees(rows: list[Fee]) -> tuple[Fee, ...]:
    """同一市场、方向的生效区间左闭右开。不允许重叠或同日多版。"""
    ordered = sorted(rows, key=lambda f: (f.market, f.side, f.effective_date))
    for prior, row in pairwise(ordered):
        if (prior.market, prior.side) == (row.market, row.side) and (
            prior.valid_until is None or prior.valid_until > row.effective_date
        ):
            raise SourceError("overlapping_fees")
    return tuple(ordered)
