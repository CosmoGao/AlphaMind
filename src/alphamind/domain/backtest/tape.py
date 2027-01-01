"""先过滤两个可见时刻，再按逻辑键选版。只读行情与排名、成交、标签分开。"""

from bisect import bisect_right
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from functools import cached_property

from alphamind.sources.contracts import CURRENCIES, full_year, us_annual_form

from .contracts import Action, Bar, Fact, Fee, Industry, Inputs, Listing, Session, Side, Version


def index[T: Version, K](rows: Iterable[T], key: Callable[[T], K]) -> dict[K, list[T]]:
    by: dict[K, list[T]] = defaultdict(list)
    seen: set[tuple[K, int]] = set()
    for r in rows:
        k = key(r)
        if (k, r.revision_no) in seen:
            raise ValueError("version_conflict")
        seen.add((k, r.revision_no))
        by[k].append(r)
    return dict(by)


@dataclass(frozen=True)
class Frame:
    session: Session
    cutoff: datetime
    listings: dict[str, Listing]
    sectors: dict[str, str]
    bars: dict[str, Bar]
    actions: dict[str, list[Action]]
    fees: dict[Side, Fee]
    open_listings: dict[str, Listing]
    open_sectors: dict[str, str]


class Tape:
    def __init__(self, data: Inputs):
        if data.data_class != "synthetic" and (
            data.data_class != "verified_real"
            or not data.eligible_for_real_experiment
            or data.blocking_reasons
            or not data.snapshots
            or not data.batches
        ):
            raise ValueError("real_experiment_blocked")
        self.data = data
        self.market = data.market
        # 日历是事先公布的交易计划。历史开收市用当日开盘前确认的版次。
        calendar = index(data.calendar, lambda r: r.day)
        self.calendar = calendar
        self.sessions: list[Session] = []
        self.days: list[date] = []
        for d, versions in sorted(calendar.items()):
            opening = versions[0].instant(self.market, opening=True)
            session = self.latest(versions, opening)
            if session is None:
                raise ValueError("unverified_calendar")
            if session.session != "closed":
                if session.settlement_days is None or session.settlement_days < 0:
                    raise ValueError("missing_settlement")
                self.sessions.append(session)
                self.days.append(d)
        if not self.days:
            raise ValueError("empty_calendar")
        self.openings = {r.day: r.instant(self.market, opening=True) for r in self.sessions}
        self.listings = index(data.listings, lambda r: (r.security_id, r.effective_date))
        self.industries = index(data.industries, lambda r: (r.security_id, r.effective_date))
        self.cutoffs = {r.day: r.cutoff(self.market) for r in self.sessions}
        self.industry_gaps: dict[str, list[datetime]] = defaultdict(list)
        for day, sid in sorted(data.industry_gaps):
            self.industry_gaps[sid].append(self.cutoffs[day])
        self.quotes = index(data.bars, lambda r: (r.security_id, r.day))
        self.events = index(data.actions, lambda r: (r.security_id, r.action_id))
        facts = index(data.facts, lambda r: (r.issuer_id, r.metric, r.period_start, r.period_end))
        self.by_issuer: dict[str, list[list[Fact]]] = defaultdict(list)
        for (issuer, _, _, _), chain in facts.items():
            self.by_issuer[issuer].append(chain)
        self.by_security: dict[str, list[tuple[date, list[Listing]]]] = defaultdict(list)
        for (sid, effective), events in sorted(self.listings.items(), reverse=True):
            self.by_security[sid].append((effective, events))
        self.fees = index(data.fees, lambda r: (r.side, r.effective_date))
        for f in data.fees:
            if (
                f.market != self.market
                or f.currency != CURRENCIES[self.market]
                or f.schema_version != "fee-v1"
                or f.side not in ("buy", "sell")
                or not f.evidence_id
                or type(f.settlement_days) is not int
                or type(f.sellable_after_days) is not int
                or f.slippage_bps != 5
                or min(f.settlement_days, f.sellable_after_days) < 0
                or min(
                    f.commission_rate,
                    f.commission_per_share,
                    f.min_commission,
                    f.fixed_fee,
                    f.stamp_duty_rate,
                    f.exchange_regulatory_rate,
                    f.slippage_bps,
                )
                < 0
            ):
                raise ValueError("invalid_fee")
        if any(row.lot_size <= 0 for row in data.listings):
            raise ValueError("invalid_lot")
        if any(a.ratio <= 0 or a.amount < 0 or a.payment_date < a.ex_date for a in data.actions):
            raise ValueError("invalid_action")
        self.ids = sorted({s for s, _ in self.listings})
        self._frames: dict[int, Frame] = {}

    def instant(self, when: date | datetime) -> datetime:
        if isinstance(when, datetime):
            return when
        pos = bisect_right(self.days, when)
        return (
            self.sessions[pos].instant(self.market)
            if pos < len(self.days)
            else datetime.max.replace(tzinfo=UTC)
        )

    def visible(self, r: Version, cutoff: datetime) -> bool:
        return self.instant(r.published_at) <= cutoff and self.instant(r.available_at) <= cutoff

    def latest[T: Version](self, versions: Iterable[T], cutoff: datetime) -> T | None:
        return max(
            (r for r in versions if self.visible(r, cutoff)),
            key=lambda r: r.revision_no,
            default=None,
        )

    def current[T: Listing | Industry](
        self, rows: dict[tuple[str, date], list[T]], day: date, cutoff: datetime
    ) -> dict[str, T]:
        result: dict[str, T] = {}
        for (s, effective), versions in rows.items():
            if (
                effective <= day
                and (s not in result or result[s].effective_date < effective)
                and (row := self.latest(versions, cutoff))
            ):
                result[s] = row
        return dict(sorted(result.items()))

    def sectors(self, day: date, cutoff: datetime) -> dict[str, str]:
        result = {}
        for s, row in self.current(self.industries, day, cutoff).items():
            # 只看当时已确认的最后一次缺口。此前可见的旧版不能在下次开盘复活。
            gaps = self.industry_gaps.get(s, [])
            pos = bisect_right(gaps, cutoff)
            if pos and self.visible(row, gaps[pos - 1]):
                continue
            code = row.sector_code
            if (
                code
                and code.isascii()
                and len(code) == 2
                and code.isdigit()
                and row.taxonomy
                and (not row.valid_until or row.valid_until > day)
            ):
                result[s] = code
        return result

    def fee(self, session: Session, side: Side, cutoff: datetime) -> Fee:
        rates = [
            rate
            for (direction, d), versions in self.fees.items()
            if direction == side and d <= session.day and (rate := self.latest(versions, cutoff))
        ]
        f = max(rates, key=lambda r: r.effective_date, default=None)
        if f is None or (f.valid_until and session.day >= f.valid_until):
            raise ValueError("missing_fee")
        if f.settlement_days != session.settlement_days:
            raise ValueError("settlement_mismatch")
        return f

    def quote(self, s: str, i: int, cutoff: datetime) -> Bar | None:
        day = self.days[i]
        versions = self.quotes.get((s, day))
        if versions:
            for effective, events in self.by_security[s]:
                if effective <= day and (row := self.latest(events, cutoff)):
                    if row.state == "active":
                        return self.latest(versions, cutoff)
                    break
        return None

    def actions(self, day: date, cutoff: datetime) -> dict[str, list[Action]]:
        result: dict[str, list[Action]] = defaultdict(list)
        for versions in self.events.values():
            a = self.latest(versions, cutoff)
            if a and a.effective_date <= day and a.ex_date <= day:
                result[a.security_id].append(a)
        for rows in result.values():
            rows.sort(key=lambda a: (a.ex_date, a.action_id))
        return dict(result)

    def entitlements(self, day: date, cutoff: datetime) -> tuple[list[Action], list[str]]:
        """每个行动只在首次满足除权条件时入账，事后更正不重放旧交易。"""
        due = []
        gaps = []
        for (sid, key), versions in self.events.items():
            known = self.latest(versions, cutoff)
            if not known or known.effective_date > day:
                continue
            applied = None
            for a in versions:
                if not (a.effective_date <= a.ex_date <= day and a.ex_date in self.openings):
                    continue
                if (applied is None or a.ex_date < applied.ex_date) and self.latest(
                    versions, self.openings[a.ex_date]
                ) == a:
                    applied = a
            if applied and applied.ex_date == day:
                due.append(applied)
            if (applied and applied != known) or (
                not applied and self.days[0] <= known.ex_date <= day
            ):
                gaps.append("late_action:" + sid + ":" + key)
        return sorted(due, key=lambda a: (a.security_id, a.action_id)), gaps

    def frame(self, i: int) -> Frame:
        if i not in self._frames:
            session = self.sessions[i]
            day = session.day
            opening = session.instant(self.market, opening=True)
            cutoff = session.cutoff(self.market)
            listings = self.current(self.listings, day, cutoff)
            bars = {
                s: b
                for s, r in listings.items()
                if r.state == "active" and (b := self.quote(s, i, cutoff))
            }
            self._frames[i] = Frame(
                session,
                cutoff,
                listings,
                self.sectors(day, cutoff),
                bars,
                self.actions(day, cutoff),
                {
                    "buy": self.fee(session, "buy", opening),
                    "sell": self.fee(session, "sell", opening),
                },
                self.current(self.listings, day, opening),
                self.sectors(day, opening),
            )
        return self._frames[i]

    def history(self, s: str, i: int, cutoff: datetime) -> list[tuple[int, Bar]]:
        """最近二十个有效日。向前查找可跨停牌日，成交额筛选另限最近二十个交易日。"""
        rows = []
        for j in range(i, -1, -1):
            b = self.quote(s, j, cutoff)
            if b and b.volume > 0 and b.close > 0:
                rows.append((j, b))
                if len(rows) == 20:
                    break
        return rows

    def adv_limit(self, s: str, i: int) -> int:
        rows = self.history(s, i, self.frame(i).cutoff)
        return sum(b.volume for _, b in rows) // 2000 if len(rows) == 20 else 0

    def fundamental(self, issuer: str, day: date, cutoff: datetime) -> Fraction | None:
        facts: dict[date, list[Fact]] = defaultdict(list)
        for versions in self.by_issuer[issuer]:
            f = self.latest(versions, cutoff)
            if not f or f.period_end > day or f.fiscal_period != "FY":
                continue
            facts[f.period_end].append(f)
        if not facts:
            return None
        # 先锁定最新可见财年，再核对两项各自的最新版。缺项、歧义或更正未齐均不回退。
        latest = facts[max(facts)]
        if len(latest) != 2:
            return None
        fy = {f.metric: f for f in latest}
        income, assets = fy.get("net_income"), fy.get("assets")
        if (
            not income
            or not assets
            or income.source_version != assets.source_version
            or income.revision_no != assets.revision_no
            or income.source_key != assets.source_key
            or income.fiscal_year != assets.fiscal_year
            or income.form_type != assets.form_type
            or (self.market == "US" and income.form_type != us_annual_form(income.revision_no))
            or income.currency != assets.currency
            or assets.value <= 0
            or income.consolidation_scope != "consolidated"
            or assets.consolidation_scope != "consolidated"
            or income.period_start is None
            or assets.period_start is not None
            or not full_year(income.period_start, income.period_end)
        ):
            return None
        return Fraction(income.value) / Fraction(assets.value)

    @cached_property
    def weeks(self) -> list[int]:
        result: list[int] = []
        # M1 的实际日历按生效日截断。计划单独选版，不能延长交易或评分窗口。
        plans = index(self.data.calendar_plans, lambda r: r.day)
        for i, day in enumerate(self.days):
            # 周末判断只看当天截止时的计划。后来的复市或休市只影响实际成交日。
            if result and self.days[result[-1]].isocalendar()[:2] == day.isocalendar()[:2]:
                continue
            cutoff = self.cutoffs[day]
            for offset in range(1, 5 - day.weekday()):
                later = day + timedelta(days=offset)
                if self.data.snapshots:
                    visible = (p for p in plans.get(later, []) if p.frozen_at <= cutoff)
                    planned: Session | None = self.latest(visible, cutoff)
                else:
                    planned = self.latest(self.calendar.get(later, []), cutoff)
                if not planned or planned.session != "closed":
                    break
            else:
                result.append(i)
        return result


def total_return(
    start_price: Decimal, end_price: Decimal, start: date, end: date, actions: Iterable[Action]
) -> Fraction:
    """持有一股，现金不再投资。同日分派按拆分前股数计。"""
    shares = Fraction(1)
    cash = Fraction(0)
    for a in sorted(actions, key=lambda a: (a.ex_date, a.amount == 0, a.action_id)):
        if start < a.ex_date <= end:
            cash += shares * Fraction(a.amount)
            shares *= Fraction(a.ratio)
    return (shares * Fraction(end_price) + cash) / Fraction(start_price) - 1
