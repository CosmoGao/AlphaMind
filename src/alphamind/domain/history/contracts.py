"""市场日历、上市状态事件、行业和公司行动。所有区间按当地日期左闭右开。"""

from typing import Literal, Self, get_args

from pydantic import Field, model_validator

from alphamind.sources.common import SourceError
from alphamind.sources.contracts import (
    CURRENCIES,
    HALF_DAY_CLOSE,
    ZONES,
    Amount,
    Day,
    Identifier,
    Kind,
    Market,
    Permissions,
    Record,
    StrictModel,
    Version,
)

type Dataset = Literal["synthetic", "verified_real"]
type ReferenceKind = Literal["calendar", "listing", "industry", "action"]
type Feed = Kind | ReferenceKind
FEEDS = (*get_args(ReferenceKind.__value__), *get_args(Kind.__value__))


class Access(Permissions):
    source_key: Identifier
    market: Market
    kind: Feed

    def check(self, dataset: Dataset) -> None:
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


class Reference(Version):
    source_key: Identifier
    market: Market
    effective_date: Day


class Calendar(Reference):
    kind: Literal["calendar"]
    session: Literal["regular", "half", "closed"]

    @property
    def key(self) -> tuple[object, ...]:
        return (self.effective_date,)

    @model_validator(mode="after")
    def check_session(self) -> Self:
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

    @model_validator(mode="after")
    def check_listing(self) -> Self:
        if self.currency != CURRENCIES[self.market]:
            raise SourceError("market_mismatch")
        if self.state == "delisted":
            if self.last_trade_date is None or self.last_trade_date >= self.effective_date:
                raise SourceError("invalid_delisting")
            if self.settlement_date and self.settlement_date < self.last_trade_date:
                raise SourceError("invalid_delisting")
        elif self.last_trade_date or self.settlement_date or self.successor_id:
            raise SourceError("invalid_listing")
        return self


class Industry(SecurityEvent):
    kind: Literal["industry"]
    taxonomy: Identifier
    industry: str | None = Field(pattern=r"^[\w .&/()-]{1,80}$")
    valid_until: Day | None = None

    @model_validator(mode="after")
    def check_interval(self) -> Self:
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
    layout: Literal["standard"]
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
                    isinstance(row, Action)
                    and isinstance(prior, Action)
                    and row.action_type != prior.action_type
                )
            ):
                raise SourceError("invalid_revision")
            seen.add((row.key, row.source_version))
            previous[row.key] = row
        return rows
