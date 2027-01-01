"""对已选版的库存计数。退市分类仅用于审计，绝不能反向参与历史选池。"""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from itertools import chain, pairwise
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field

from alphamind.domain.history.contracts import FEEDS
from alphamind.domain.history.store import Row, group, timeline

from .contracts import (
    CURRENCIES,
    HALF_DAY_CLOSE,
    REGULAR_CLOSE,
    ZONES,
    Identifier,
    Market,
    StrictModel,
    full_year,
    instant,
    us_annual_form,
)
from .fees import Fee


class Control(StrictModel):
    """从独立核对的年度名册和行动目录取得。不能用收到的行数自证完整。"""

    market: Market
    year: int = Field(ge=1, le=9999)
    stratum: Literal["listed", "delisted"]
    securities: int = Field(ge=0)
    actions: int = Field(ge=0)
    evidence_id: Identifier


@dataclass
class Count:
    expected: int = 0
    actual: int = 0
    valid: int = 0
    start: str | None = None
    end: str | None = None

    def add(self, day: str, present: bool, valid: bool, end: str | None = None) -> None:
        self.expected += 1
        if present:
            self.actual += 1
            self.valid += int(valid)
            self.start = min(day, self.start or day)
            self.end = max(end or day, self.end or day)

    def report(self) -> Row:
        return {
            "start": self.start,
            "end": self.end,
            "expected": self.expected,
            "actual": self.actual,
            "valid": self.valid,
            "missing_rate": max(0, self.expected - self.actual) / self.expected
            if self.expected
            else None,
        }


def _decision(market: str, day: str, session: str) -> datetime:
    close = (HALF_DAY_CLOSE if session == "half" else REGULAR_CLOSE)[market]
    return datetime.combine(date.fromisoformat(day), close, ZoneInfo(ZONES[market])) + timedelta(
        hours=2
    )


def _annual(rows: list[Row], cutoff: datetime) -> bool:
    # 同一报告期、同一申报版，两张表不能分别择优。仅比较已标准化的主币单位。
    pairs: dict[tuple[object, ...], set[str]] = defaultdict(set)
    for row in rows:
        if (
            instant(row["available_at"]) > cutoff
            or row.get("fiscal_period") != "FY"
            or row["metric_code"] not in ("net_income", "assets")
        ):
            continue
        key = tuple(
            row.get(k)
            for k in (
                "period_end",
                "currency",
                "fiscal_year",
                "form_type",
                "source_key",
                "source_version",
                "revision_no",
            )
        )
        pair = pairs[key]
        form = row.get("form_type")
        if (
            not form
            or not row.get("fiscal_year")
            or row.get("consolidation_scope") != "consolidated"
            or (row["market"] == "US" and form != us_annual_form(row["revision_no"]))
            or form.upper() in {"10-Q", "10-Q/A", "Q1", "Q2", "Q3", "Q4"}
        ):
            continue
        if row["metric_code"] == "assets":
            if Decimal(row["value"]) > 0:
                pair.add("assets")
        elif full_year(
            date.fromisoformat(row["period_start"]), date.fromisoformat(row["period_end"])
        ):
            pair.add("net_income")
    # 最新年度只有一项时，不退回到更早的完整年度。
    if not pairs:
        return False
    latest = max(str(key[0]) for key in pairs)
    return all(
        {"assets", "net_income"} <= metrics for key, metrics in pairs.items() if key[0] == latest
    )


def _listing_complete(row: Row) -> bool:
    return all(
        row.get(k) is not None for k in ("security_type", "is_primary_listing", "listing_date")
    )


def _settlement_gap(row: Row, previous: list[Row], calendar: dict[str, Row]) -> str | None:
    def visible(event: Row, day: str) -> bool:
        cutoff = _decision(row["market"], day, calendar.get(day, {}).get("session", "regular"))
        return instant(event["published_at"]) <= cutoff and instant(event["available_at"]) <= cutoff

    # 先核生效日已知的退出，再核到账时的清算条款。更正不得事后推迟已过的到账日。
    day = row["effective_date"]
    versions = sorted([*previous, row], key=lambda r: r["revision_no"])
    exit_event = next((r for r in reversed(versions) if visible(r, day)), None)
    if not exit_event or exit_event["state"] != "delisted":
        return "unavailable_exit"
    payment = row["settlement_date"]
    if (
        row.get("settlement_amount") is None
        or row.get("settlement_currency") != row["currency"]
        or not payment
        or payment < day
    ):
        return "missing_settlement"
    if not visible(row, payment):
        return "unavailable_settlement"
    for prior, revision in pairwise(versions):
        if prior["settlement_date"] and not visible(revision, prior["settlement_date"]):
            return "unavailable_settlement"
    return None


def _sessions(
    market: str, day: str, calendar: Row | None, fees: tuple[Fee, ...], stats: dict[str, Count]
) -> None:
    opened = calendar is not None and calendar["session"] != "closed"
    cycle = calendar.get("settlement_days") if calendar else None
    local = date.fromisoformat(day)
    opening = datetime.combine(local, time(9, 30), ZoneInfo(ZONES[market]))
    stats["calendar"].add(
        day,
        calendar is not None,
        calendar is not None
        and instant(calendar["available_at"]) <= opening
        and (not opened or cycle is not None),
    )
    if not opened:
        return
    for side in ("buy", "sell"):
        fee = next(
            (
                f
                for f in fees
                if f.side == side
                and f.effective_date <= local
                and (not f.valid_until or local < f.valid_until)
            ),
            None,
        )
        stats["fee"].add(
            day,
            fee is not None,
            fee is not None and fee.available_at <= opening and int(fee.settlement_days) == cycle,
        )


type Counters = dict[tuple[int, str], dict[str, Count]]


def measure(
    market: str,
    rows: list[Row],
    fees: tuple[Fee, ...],
    controls: list[Control],
    grants: list[Row],
    reasons: list[Row],
    previous_listings: list[Row],
) -> list[Row]:
    by = group(rows)
    for kind in FEEDS:
        if not by[kind]:
            reasons.append({"code": f"missing_{kind}", "market": market})
    if not fees:
        reasons.append({"code": "missing_fee", "market": market})

    calendar = {r["effective_date"]: r for r in by["calendar"]}
    bars = {(r["security_id"], r["trade_date"]): r for r in by["daily"]}
    dates = sorted(set(calendar) | {d for _, d in bars})
    if not dates:
        dates = sorted({r["effective_date"] for r in by["listing"]})
    if not dates:
        return []
    start, end = date.fromisoformat(dates[0]), date.fromisoformat(dates[-1])
    sessions = [d for d, r in calendar.items() if r["session"] != "closed"]
    if (
        start > date(2019, 1, 1)
        or sum(d > "2024-12-31" for d in sessions) < 40
        or not set(range(2019, 2025)) <= {int(d[:4]) for d in sessions}
    ):
        reasons.append({"code": "incomplete_experiment_window", "market": market})
    exits = {
        (r["security_id"], r["effective_date"][:4])
        for r in by["listing"]
        if r["state"] == "delisted" and dates[0] <= r["effective_date"] <= dates[-1]
    }
    if not exits:
        reasons.append({"code": "no_delisted_sample", "market": market})
    predecessors: dict[tuple[str, str], list[Row]] = defaultdict(list)
    for r in previous_listings:
        predecessors[r["security_id"], r["effective_date"]].append(r)
    invalid_exits = set()
    for r in by["listing"]:
        key = r["security_id"], r["effective_date"]
        if r["state"] != "delisted" or not dates[0] <= r["effective_date"] <= dates[-1]:
            continue
        if gap := _settlement_gap(r, predecessors[key], calendar):
            invalid_exits.add(key)
            reasons.append(
                {
                    "code": gap,
                    "market": market,
                    "year": int(r["effective_date"][:4]),
                    "evidence_id": r["evidence_id"],
                }
            )
    years = range(start.year, end.year + 1)
    strata = ("listed", "delisted")
    stats = {(y, s): {k: Count() for k in (*FEEDS, "fee")} for y in years for s in strata}

    # 日历用自然日连续性核对。未知日不能推成休市。交易日按生效状态生成日线分母。
    for offset in range((end - start).days + 1):
        day = (start + timedelta(days=offset)).isoformat()
        for s in strata:
            _sessions(market, day, calendar.get(day), fees, stats[int(day[:4]), s])
    _securities(market, by, stats, exits, calendar, bars, dates, invalid_exits)
    return _report(market, stats, controls, grants, reasons)


def _membership(by: dict[str, list[Row]]) -> Iterable[tuple[str, dict[str, Row], dict[str, Row]]]:
    """已知上市、尚无首条状态的区间单独计缺，不能推定为停牌或正常交易。"""
    first: dict[str, Row] = {}
    for row in sorted(by["listing"], key=lambda r: r["effective_date"]):
        first.setdefault(row["security_id"], row)
    pending = sorted(
        (
            r
            for r in first.values()
            if r.get("listing_date") and r["listing_date"] < r["effective_date"]
        ),
        key=lambda r: r["listing_date"],
        reverse=True,
    )
    unknown: dict[str, Row] = {}
    events = by["listing"] + by["industry"] + by["calendar"]
    for day, active in timeline(events):
        while pending and pending[-1]["listing_date"] <= day:
            row = pending.pop()
            unknown[row["security_id"]] = row
        unknown = {s: r for s, r in unknown.items() if day < r["effective_date"]}
        yield day, active, unknown


def _securities(
    market: str,
    by: dict[str, list[Row]],
    stats: Counters,
    exits: set[tuple[str, str]],
    calendar: dict[str, Row],
    bars: dict[tuple[str, str], Row],
    dates: list[str],
    invalid_exits: set[tuple[str, str]],
) -> None:
    def bucket(security: str, day: str) -> dict[str, Count]:
        label = "delisted" if (security, day[:4]) in exits else "listed"
        return stats[int(day[:4]), label]

    industries: dict[str, Row] = {}
    changes: dict[str, list[Row]] = defaultdict(list)
    for r in by["industry"]:
        changes[r["effective_date"]].append(r)
    members: dict[tuple[int, str], Row] = {}
    for day, active, unknown in _membership(by):
        for r in changes[day]:
            industries[r["security_id"]] = r
        session = calendar.get(day)
        if not session or session["session"] == "closed":
            continue
        cutoff = _decision(market, day, session["session"])
        for security, listing in chain(active.items(), unknown.items()):
            known = security in active
            counts = bucket(security, day)
            member = members.setdefault(
                (int(day[:4]), security),
                {
                    "start": day,
                    "issuer": listing["issuer_id"],
                    "complete": True,
                    "observed": False,
                },
            )
            if known and not member["observed"]:
                member["start"] = day
                member["observed"] = True
            member["complete"] &= (
                known and _listing_complete(listing) and instant(listing["available_at"]) <= cutoff
            )
            member["end"] = day
            industry = industries.get(security)
            present = bool(
                industry
                and industry["industry"]
                and (not industry["valid_until"] or day < industry["valid_until"])
            )
            counts["industry"].add(
                day,
                present,
                bool(
                    industry
                    and industry.get("sector_code")
                    and industry.get("industry_code")
                    and instant(industry["available_at"]) <= cutoff
                ),
            )
            if not known or listing["state"] == "active":
                bar = bars.get((security, day))
                counts["daily"].add(
                    day,
                    bar is not None,
                    bar is not None
                    and known
                    and bar.get("open_tradable") is not None
                    and instant(bar["available_at"]) <= cutoff,
                )
    for r in by["listing"]:
        day = r["effective_date"]
        if r["state"] == "delisted" and dates[0] <= day <= dates[-1]:
            m = members.setdefault(
                (int(day[:4]), r["security_id"]),
                {
                    "start": day,
                    "end": day,
                    "issuer": r["issuer_id"],
                    "complete": True,
                },
            )
            if not m.get("observed"):
                m.update(start=day, end=day, observed=True)
            m["complete"] &= _listing_complete(r) and (r["security_id"], day) not in invalid_exits

    annual: dict[str, list[Row]] = defaultdict(list)
    for r in by["fact"]:
        annual[r["issuer_id"]].append(r)
    for (year, security), member in members.items():
        counts = bucket(security, member["start"])
        counts["listing"].add(
            member["start"], member["observed"], member["complete"], member["end"]
        )
        reports = [
            f
            for f in annual[member["issuer"]]
            if int(f["period_end"][:4]) in (year - 1, year) and f["period_end"] <= member["end"]
        ]
        last = member["end"]
        session = calendar.get(last, {}).get("session", "regular")
        counts["fact"].add(last, bool(reports), _annual(reports, _decision(market, last, session)))

    for r in by["action"]:
        day = r["ex_date"]
        if dates[0] <= day <= dates[-1]:
            valid = (
                r["effective_date"] <= day
                and r["payment_date"] >= day
                and r.get("currency") in (None, CURRENCIES[market])
                and day in calendar
                and calendar[day]["session"] != "closed"
                and instant(r["available_at"])
                <= datetime.combine(date.fromisoformat(day), time(9, 30), ZoneInfo(ZONES[market]))
            )
            bucket(r["security_id"], day)["action"].add(day, True, valid)


def _report(
    market: str, stats: Counters, controls: list[Control], grants: list[Row], reasons: list[Row]
) -> list[Row]:
    totals: dict[tuple[int, str], Control] = {(c.year, c.stratum): c for c in controls}
    result = []
    for (year, label), counts in stats.items():
        key = {"market": market, "year": year, "stratum": label}
        control = totals.get((year, label))
        if control:
            counts["listing"].expected = control.securities
            counts["action"].expected = control.actions
        else:
            reasons.append({"code": "unverified_population", **key})
        if label == "listed" and not counts["listing"].actual:
            reasons.append({"code": "empty_universe", **key})
        for kind, counter in counts.items():
            if counter.valid != counter.actual or counter.actual != counter.expected:
                reasons.append(
                    {
                        "code": {
                            "fact": "missing_annual_pair",
                            "industry": "missing_industry",
                            "fee": "missing_or_invalid_fee",
                        }.get(kind, "coverage_gap"),
                        "kind": kind,
                        **key,
                    }
                )
            result.append(
                {
                    **key,
                    "kind": kind,
                    **counter.report(),
                    "permissions": [g for g in grants if g["kind"] == kind],
                    "control_id": control.evidence_id if control else None,
                }
            )
    return result
