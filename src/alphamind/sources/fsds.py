"""获准的 SEC 季度包选列。SUB 补充独立证据，NUM 与 SUB 只按申报编号关联。"""

import re
from collections import defaultdict
from datetime import time
from typing import Annotated, Literal, Self
from zoneinfo import ZoneInfo

from pydantic import BeforeValidator, Field, model_validator

from .common import SourceError
from .contracts import (
    SEC_ACCESSION,
    ZONES,
    Amount,
    Day,
    Fact,
    Identifier,
    Instant,
    StrictModel,
    Version,
    full_year,
)

TAGS = {
    "NetIncomeLoss": ("net_income", 4),
    "Assets": ("assets", 0),
    "Revenues": ("revenue", 4),
    "NetCashProvidedByUsedInOperatingActivities": ("operating_cash_flow", 4),
    "Liabilities": ("liabilities", 0),
}


def _compact_date(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch("[0-9]{8}", value):
        raise SourceError("invalid_date")
    return f"{value[:4]}-{value[4:6]}-{value[6:]}"


CompactDate = Annotated[Day, BeforeValidator(_compact_date)]
Accession = Annotated[str, Field(pattern=SEC_ACCESSION)]
NEW_YORK = ZoneInfo(ZONES["US"])


class Submission(Version):
    source_version: Accession = Field(alias="adsh")
    issuer_id: Identifier
    cik: str = Field(pattern=r"^[0-9]{1,10}$")
    sic: str | None = Field(pattern=r"^[0-9]{1,4}$")
    form: Literal["10-K", "10-K/A"]
    fp: Literal["FY"]
    fy: int = Field(ge=1000, le=9999)
    filed: CompactDate
    accepted: Instant
    period: CompactDate
    period_start: Day
    period_end: Day

    @model_validator(mode="after")
    def check_submission(self) -> Self:
        if (self.form == "10-K") != (self.revision_no == 1):
            raise SourceError("invalid_revision")
        # period/ddate 是按月末取整的日期。只接纳已按原件核对、无需取整的子集。
        if (
            self.period != self.period_end
            or self.period_end > self.filed
            or not full_year(self.period_start, self.period_end)
        ):
            raise SourceError("invalid_period")
        if (
            self.accepted >= self.published_at
            or self.period_end > self.accepted.astimezone(NEW_YORK).date()
        ):
            raise SourceError("invalid_time")
        for stamp in (self.published_at, self.available_at):
            for local in (stamp, stamp.astimezone(NEW_YORK)):
                if local.date() == self.filed and local.time() == time.min:
                    raise SourceError("invalid_time")
        return self

    def evidence(self, *, point_in_time: bool = False) -> dict[str, object]:
        # period 已核与原件期末一致。两种投影保留同一份 SUB 证据，时点项单独置空期初。
        return self.model_dump(mode="json", include=set(Version.model_fields) | {"issuer_id"}) | {
            "sec_sub": {"cik": self.cik.zfill(10), "sic": self.sic.zfill(4) if self.sic else None},
            "form_type": self.form,
            "fiscal_year": self.fy,
            "fiscal_period": self.fp,
            "filed_date": self.filed.isoformat(),
            "accepted_at": self.accepted.isoformat(),
            "period_start": None if point_in_time else self.period_start.isoformat(),
            "period_end": self.period_end.isoformat(),
        }


class SicSubmission(Submission):
    security_id: Identifier
    effective_date: Day

    def industry(self) -> dict[str, object]:
        if not self.sic or not int(self.sic):
            raise SourceError("invalid_industry")
        if (
            self.revision_no == 1
            and self.effective_date < self.published_at.astimezone(NEW_YORK).date()
        ):
            raise SourceError("invalid_industry")
        code = self.sic.zfill(4)
        return self.evidence() | {
            "security_id": self.security_id,
            "effective_date": self.effective_date.isoformat(),
            "taxonomy": "SEC-SIC",
            "industry": f"SIC {code}",
            "industry_code": code,
            "sector_code": code[:2],
        }


class Number(StrictModel):
    adsh: Accession
    tag: str
    version: str = Field(pattern=r"^us-gaap/[0-9]{4}(-[0-9]{2}-[0-9]{2})?$")
    ddate: CompactDate
    qtrs: int
    uom: Literal["USD", "HKD", "CNY"]
    segments: Literal[""] | None
    coreg: Literal[""] | None
    value: Amount


def project_facts(
    records: list[dict[str, object]], numbers: list[dict[str, object]], scope: dict[str, str]
) -> list[Fact]:
    """输入为逐版、逐报告期选列。并列、孤立或缺失的 NUM 不自动猜选。"""
    sub: dict[str, Submission] = {}
    for raw in records:
        filing = Submission.model_validate(raw)
        if filing.source_version in sub:
            raise SourceError("duplicate_record")
        sub[filing.source_version] = filing

    grouped: dict[str, dict[str, Number]] = defaultdict(dict)
    for raw in numbers:
        n = Number.model_validate(raw)
        if n.adsh not in sub or n.tag not in TAGS:
            raise SourceError("invalid_columns")
        metric, quarters = TAGS[n.tag]
        if n.ddate != sub[n.adsh].period_end or n.qtrs != quarters:
            raise SourceError("invalid_period")
        if metric in grouped[n.adsh]:
            raise SourceError("duplicate_record")
        grouped[n.adsh][metric] = n

    facts = []
    for adsh, filing in sub.items():
        values = grouped[adsh]
        if "net_income" not in values or "assets" not in values or values["assets"].value <= 0:
            raise SourceError("missing_annual_pair")
        if len({num.uom for num in values.values()}) != 1:
            raise SourceError("currency_mismatch")
        if filing.supersedes:
            prior = sub.get(filing.supersedes)
            if not prior or prior.fy != filing.fy or prior.accepted >= filing.accepted:
                raise SourceError("invalid_revision")
        for metric, num in values.items():
            facts.append(
                Fact.model_validate(
                    scope
                    | filing.evidence(point_in_time=num.qtrs == 0)
                    | {
                        "source_symbol": filing.cik.zfill(10),
                        "metric_code": metric,
                        "currency": num.uom,
                        "value": format(num.value, "f"),
                        "unit": "currency",
                        "consolidation_scope": "consolidated",
                    }
                )
            )
    return facts
