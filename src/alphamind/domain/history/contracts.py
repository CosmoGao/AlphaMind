"""市场日历、上市状态事件、行业和公司行动。所有区间按当地日期左闭右开。"""

import re
from typing import Literal, Self, get_args

from pydantic import Field, model_validator

from alphamind.sources.common import SourceError
from alphamind.sources.contracts import (
    CURRENCIES,
    HALF_DAY_CLOSE,
    SEC_ACCESSION,
    ZONES,
    Amount,
    Day,
    Extension,
    FilingFields,
    Identifier,
    Kind,
    LocalGrant,
    Market,
    Record,
    StrictModel,
    Version,
)
from alphamind.sources.fsds import SicSubmission

type Dataset = Literal["synthetic", "verified_real"]
type ReferenceKind = Literal["calendar", "listing", "industry", "action"]
type Feed = Kind | ReferenceKind
FEEDS = (*get_args(ReferenceKind.__value__), *get_args(Kind.__value__))


class Access(LocalGrant):
    kind: Feed


class Reference(Version):
    source_key: Identifier
    market: Market
    effective_date: Day


class Calendar(Reference):
    kind: Literal["calendar"]
    session: Literal["regular", "half", "closed"]
    settlement_days: Extension[int] = None

    @property
    def key(self) -> tuple[object, ...]:
        return (self.effective_date,)

    @model_validator(mode="after")
    def check_session(self) -> Self:
        if self.settlement_days is not None and self.settlement_days < 0:
            raise SourceError("invalid_calendar")
        if self.session == "half" and self.market not in HALF_DAY_CLOSE:
            raise SourceError("invalid_calendar")
        return self


class SecurityEvent(Reference):
    security_id: Identifier
    issuer_id: Identifier

    @property
    def key(self) -> tuple[object, ...]:
        return self.security_id, self.effective_date


class Listing(SecurityEvent):
    kind: Literal["listing"]
    ticker: Identifier
    exchange: Identifier
    lot_size: int = Field(gt=0, le=2**31 - 1)
    currency: Literal["USD", "CNY", "HKD"]
    state: Literal["active", "suspended", "delisted"]
    last_trade_date: Day | None = None
    settlement_date: Day | None = None
    successor_id: Identifier | None = None
    security_type: Extension[
        Literal["common_stock", "etf", "fund", "preferred", "adr", "other"]
    ] = None
    is_primary_listing: Extension[bool] = None
    listing_date: Extension[Day] = None
    settlement_amount: Extension[Amount] = None
    settlement_currency: Extension[Literal["USD", "CNY", "HKD"]] = None
    delisting_reason: Extension[Identifier] = None

    @model_validator(mode="after")
    def check_listing(self) -> Self:
        if self.listing_date and self.listing_date > self.effective_date:
            raise SourceError("invalid_listing")
        if self.currency != CURRENCIES[self.market]:
            raise SourceError("market_mismatch")
        if self.state == "delisted":
            if self.last_trade_date is None or self.last_trade_date >= self.effective_date:
                raise SourceError("invalid_delisting")
            if self.settlement_date and self.settlement_date < self.last_trade_date:
                raise SourceError("invalid_delisting")
            if self.settlement_amount is not None and self.settlement_amount < 0:
                raise SourceError("invalid_delisting")
        elif (
            self.last_trade_date
            or self.settlement_date
            or self.successor_id
            or self.settlement_amount is not None
            or self.settlement_currency
            or self.delisting_reason
        ):
            raise SourceError("invalid_listing")
        return self


class Industry(SecurityEvent, FilingFields):
    kind: Literal["industry"]
    taxonomy: Identifier
    industry: str | None = Field(pattern=r"^[\w .&/()-]{1,80}$")
    valid_until: Day | None = None
    industry_code: Extension[Identifier] = None
    sector_code: Extension[Identifier] = None
    period_start: Extension[Day] = None
    period_end: Extension[Day] = None

    def check_filing_revision(self, prior: "Industry") -> None:
        if not self.sec_sub or not prior.sec_sub:
            return
        if (
            self.sec_sub.cik != prior.sec_sub.cik
            or self.fiscal_year != prior.fiscal_year
            or self.period_start != prior.period_start
            or self.period_end != prior.period_end
            or (self.accepted_at and prior.accepted_at and self.accepted_at <= prior.accepted_at)
        ):
            raise SourceError("invalid_revision")

    @model_validator(mode="after")
    def check_interval(self) -> Self:
        if self.accepted_at and self.accepted_at >= self.published_at:
            raise SourceError("invalid_time")
        if self.sec_sub and (
            self.taxonomy != "SEC-SIC"
            or not re.fullmatch(SEC_ACCESSION, self.source_version)
            or not self.sec_sub.sic
            or self.industry_code != self.sec_sub.sic
        ):
            raise SourceError("identity_conflict")
        if (
            self.taxonomy == "SEC-SIC"
            and self.industry_code is not None
            and (
                self.market != "US"
                or len(self.industry_code) != 4
                or not self.industry_code.isdecimal()
                or self.sector_code != self.industry_code[:2]
            )
        ):
            raise SourceError("invalid_industry")
        if (self.valid_until and self.valid_until <= self.effective_date) or (
            self.industry is not None and not self.industry.strip()
        ):
            raise SourceError("invalid_industry")
        return self


class Action(SecurityEvent):
    kind: Literal["action"]
    action_id: Identifier
    action_type: Literal["dividend", "split"]
    ex_date: Day
    record_date: Day
    payment_date: Day
    amount: Amount | None = None
    currency: Literal["USD", "CNY", "HKD"] | None = None
    ratio: Amount | None = None

    @property
    def key(self) -> tuple[object, ...]:
        return self.security_id, self.action_id

    @model_validator(mode="after")
    def check_action(self) -> Self:
        if self.payment_date < self.record_date:
            raise SourceError("invalid_action")
        if self.action_type == "split":
            if not self.ratio or self.ratio <= 0 or self.amount is not None or self.currency:
                raise SourceError("invalid_action")
        elif not self.amount or self.amount <= 0 or not self.currency or self.ratio is not None:
            raise SourceError("invalid_action")
        return self


type Event = Calendar | Listing | Industry | Action
type Entry = Record | Event


class Envelope(StrictModel):
    schema_version: Literal["v1"]
    source_key: Identifier
    market: Market
    timezone: str
    kind: ReferenceKind
    layout: Literal["standard", "sec_sic"]
    row_count: int = Field(ge=1, le=10000)
    records: list[dict[str, object]]

    def normalize(self, access: Access) -> list[Event]:
        scope = {"source_key": self.source_key, "market": self.market, "kind": self.kind}
        if scope != access.model_dump(include=set(scope)) or self.timezone != ZONES[self.market]:
            raise SourceError("scope_mismatch")
        if len(self.records) != self.row_count:
            raise SourceError("count_mismatch")
        models: dict[str, type[Event]] = {
            "calendar": Calendar,
            "listing": Listing,
            "industry": Industry,
            "action": Action,
        }
        model = models[self.kind]
        rows: list[Event] = []
        for raw in self.records:
            if self.layout == "sec_sic":
                if self.market != "US" or self.kind != "industry":
                    raise SourceError("market_mismatch")
                raw = SicSubmission.model_validate(raw).industry()
            if raw.keys() & scope.keys():
                raise SourceError("invalid_columns")
            rows.append(model.model_validate(scope | raw))
        previous: dict[tuple[object, ...], Event] = {}
        seen = set()
        for row in sorted(rows, key=lambda r: r.revision_no):
            prior = previous.get(row.key)
            if (row.key, row.source_version) in seen or row.revision_no != (
                prior.revision_no + 1 if prior else 1
            ):
                raise SourceError("invalid_revision")
            if prior and (
                row.supersedes != prior.source_version
                or row.published_at < prior.published_at
                or row.available_at < prior.available_at
                or row.effective_date != prior.effective_date
                or (
                    isinstance(row, SecurityEvent)
                    and isinstance(prior, SecurityEvent)
                    and row.issuer_id != prior.issuer_id
                )
                or (
                    isinstance(row, Action)
                    and isinstance(prior, Action)
                    and (row.action_type != prior.action_type or row.currency != prior.currency)
                )
            ):
                raise SourceError("invalid_revision")
            if isinstance(row, Industry) and isinstance(prior, Industry):
                row.check_filing_revision(prior)
            seen.add((row.key, row.source_version))
            previous[row.key] = row
        return rows
