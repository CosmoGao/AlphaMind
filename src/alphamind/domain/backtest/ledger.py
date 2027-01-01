"""每日清算、估值、委托、到期可用余额及被动超限审计。"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal as D
from fractions import Fraction as Q
from typing import Any

from .attribution import Performance, reference, segment
from .contracts import INITIAL, ZERO, Listing, Side
from .execution import Capacity, Fill, execute
from .ranking import Decision, Weights, targets, turnover
from .tape import Frame, Tape


@dataclass(frozen=True)
class Prices:
    opening: dict[str, D]
    closing: dict[str, D]
    ratios: dict[str, D]
    dividends: dict[str, list[tuple[date, D]]]
    exits: dict[str, Listing]
    stale: set[str]
    overnight: dict[str, D]
    intraday: dict[str, D]
    gaps: tuple[str, ...]


def prices(tape: Tape, i: int, previous: dict[str, D], pool: dict[str, str]) -> Prices:
    frame = tape.frame(i)
    day = frame.session.day
    opening = {}
    closing = {}
    ratios: dict[str, D] = {}
    dividends: dict[str, list[tuple[date, D]]] = defaultdict(list)
    exits = {}
    stale = set()
    overnight = {}
    intraday = {}
    due, gaps = tape.entitlements(day, frame.cutoff)
    for action in due:
        sid = action.security_id
        ratios[sid] = ratios.get(sid, D(1)) * action.ratio
        if action.amount:
            dividends[sid].append((action.payment_date, action.amount))
    for s, row in frame.listings.items():
        old = previous.get(s)
        ratio = ratios.get(s, D(1))
        fallback = old / ratio if old else None
        bar = frame.bars.get(s)
        listed = frame.open_listings.get(s)
        if row.state == "delisted" and not row.settled_terms:
            gaps.append("missing_liquidation:" + s)
        if row.state == "delisted" and row.revision_no > 1:
            versions = tape.listings[s, row.effective_date]
            prior = tape.latest(versions, tape.cutoffs[tape.days[i - 1]]) if i else None
            # 已入可用现金的清算款不倒扣，迟到更正须另行核销。
            if (
                prior and prior != row and prior.settlement_date and prior.settlement_date < day
            ) or (
                listed
                and listed != row
                and listed.settlement_date
                and listed.settlement_date <= day
            ):
                gaps.append("late_liquidation:" + s)
        if listed and listed.state == "delisted":
            if listed.settled_terms:
                exits[s] = listed
                if old is not None and s in pool and listed.settlement_amount is not None:
                    overnight[s] = (
                        listed.settlement_amount * ratio + sum((a for _, a in dividends[s]), ZERO)
                    ) / old - 1
                continue
            if row.settled_terms:
                gaps.append("missing_liquidation:" + s)
        elif row.state == "delisted":
            gaps.append("late_delisting:" + s)
        if bar and bar.open > 0 and not bar.halted_at_open and bar.open_tradable is True:
            opening[s] = bar.open
        elif fallback:
            opening[s] = fallback
        if bar and bar.close > 0 and bar.volume > 0:
            closing[s] = bar.close
        elif fallback:
            closing[s] = fallback
            stale.add(s)
        if s in pool and old and s in opening and s in closing:
            overnight[s] = (opening[s] * ratio + sum((a for _, a in dividends[s]), ZERO)) / old - 1
            intraday[s] = closing[s] / opening[s] - 1
    return Prices(
        opening,
        closing,
        ratios,
        dict(dividends),
        exits,
        stale,
        reference(overnight, pool),
        reference(intraday, frame.open_sectors),
        tuple(gaps),
    )


def exposures(values: dict[str, D], sectors: dict[str, str]) -> dict[str, D]:
    result: dict[str, D] = defaultdict(D)
    for s, v in values.items():
        result[sectors.get(s, "unknown")] += v
    return dict(result)


def breaches(values: dict[str, D], sectors: dict[str, str], nav: D) -> dict[str, D]:
    return {
        **{"security:" + s: v / nav for s, v in values.items() if v * 20 > nav},
        **{"sector:" + k: v / nav for k, v in exposures(values, sectors).items() if v * 4 > nav},
    }


@dataclass(frozen=True)
class Pending:
    decision: Decision
    differences: Weights
    closes: dict[str, D]
    limits: dict[str, int]


@dataclass(frozen=True)
class Claim:
    shares: D
    amount: D
    due: date | None


@dataclass
class Book:
    group: str
    mult: int
    cash: D = INITIAL
    nav: D = INITIAL
    positions: dict[str, D] = field(default_factory=dict)
    locked: list[tuple[int, str, D]] = field(default_factory=list)
    proceeds: list[tuple[int, D]] = field(default_factory=list)
    dividends: list[tuple[date, str, str, D]] = field(default_factory=list)
    claims: dict[tuple[str, date], Claim] = field(default_factory=dict)
    pending: Pending | None = None
    daily: list[dict[str, Any]] = field(default_factory=list)
    orders: list[dict[str, Any]] = field(default_factory=list)
    weekly: list[dict[str, Any]] = field(default_factory=list)
    requested: D = ZERO
    unfilled: D = ZERO
    peak: D = INITIAL

    @property
    def payouts(self) -> list[tuple[date | None, str, str, D]]:
        return [
            *self.dividends,
            *((c.due, "liquidation", sid, c.amount) for (sid, _), c in self.claims.items()),
        ]

    def revalue(self, tape: Tape, day: date, at: datetime) -> D:
        """保留退出时的股数，用同一退市事件的可见条款重估，只有已核实款项能到账。"""
        change = ZERO
        for key, claim in list(self.claims.items()):
            row = tape.latest(tape.listings[key], at)
            if not row or row.state != "delisted" or not row.settled_terms:
                self.claims[key] = Claim(claim.shares, claim.amount, None)
                continue
            assert row.settlement_amount is not None and row.settlement_date
            amount = claim.shares * row.settlement_amount
            change += amount - claim.amount
            if row.settlement_date <= day:
                self.cash += amount
                del self.claims[key]
            else:
                self.claims[key] = Claim(claim.shares, amount, row.settlement_date)
        return change

    def plan(self, tape: Tape, d: Decision, closes: dict[str, D]) -> None:
        frame = tape.frame(d.index)
        before = {s: Q(q * closes[s]) / Q(self.nav) for s, q in self.positions.items()}
        desired = targets(d.scores[self.group], frame.sectors, before)
        differences = {
            s: (w - before.get(s, Q())) * Q(self.nav) / Q(closes[s]) for s, w in desired.items()
        }
        self.pending = Pending(
            d,
            differences,
            closes,
            {s: tape.adv_limit(s, d.index) for s in differences},
        )
        self.weekly.append(
            {
                "cutoff": frame.cutoff,
                "before": before,
                "target": desired,
                "cash_weight": 1 - sum(desired.values(), Q()),
                "turnover": turnover(before, desired),
                "executed_turnover": None,
            }
        )

    def settle(self, i: int, day: date, px: Prices) -> None:
        self.cash += sum((v for due, v in self.proceeds if due <= i), ZERO)
        self.proceeds = [p for p in self.proceeds if p[0] > i]
        self.locked = [
            (due, s, n * px.ratios.get(s, D(1)))
            for due, s, n in self.locked
            if due > i and s not in px.exits
        ]
        for s, q in list(self.positions.items()):
            for due, amount in px.dividends.get(s, ()):
                self.dividends.append((due, "dividend", s, amount * q))
            self.positions[s] *= px.ratios.get(s, D(1))
            if row := px.exits.get(s):
                assert row.settlement_date and row.settlement_amount is not None
                shares = self.positions.pop(s)
                self.claims[s, row.effective_date] = Claim(
                    shares, shares * row.settlement_amount, row.settlement_date
                )
        self.cash += sum((v for due, _, _, v in self.dividends if due <= day), ZERO)
        self.dividends = [p for p in self.dividends if p[0] > day]

    def _preview(
        self, plan: Pending, frame: Frame, px: Prices, opening_nav: D, reserve: D
    ) -> tuple[list[tuple[str, Side, Fill]], D, bool]:
        """按原顺序模拟整批订单，只在复核通过后写一次账本。"""
        cash = self.cash
        fees = ZERO
        values = {k: q * px.opening[k] for k, q in self.positions.items()}
        bought = set()
        orders: list[tuple[str, Side, Fill]] = []
        ranks = plan.decision.scores[self.group]
        sides: tuple[Side, ...] = ("sell", "buy")
        for side in sides:
            fee = frame.fees[side]
            for s in sorted(plan.differences, key=lambda s: (-ranks.get(s, Q()), s)):
                delta = plan.differences[s]
                if (delta > 0) != (side == "buy"):
                    continue
                ratio = px.ratios.get(s, D(1))
                n = int(abs(delta) * Q(ratio))
                if n == 0:
                    continue
                held = self.positions.get(s, ZERO)
                sellable = int(held - sum((q for _, sid, q in self.locked if sid == s), ZERO))
                capacity = None
                if side == "buy":
                    sector = frame.open_sectors.get(s)
                    used = exposures(values, frame.open_sectors)
                    free = (opening_nav - fees) / 4 - used.get(sector, ZERO) if sector else ZERO
                    capacity = Capacity(
                        (opening_nav - fees) / 20 - values.get(s, ZERO), free, reserve - fees
                    )
                fill = execute(
                    requested=n,
                    bar=frame.bars.get(s),
                    listing=frame.open_listings.get(s),
                    cash=cash,
                    adv_limit=plan.limits[s],
                    fee=fee,
                    mult=self.mult,
                    sellable=sellable,
                    capacity=capacity,
                )
                orders.append((s, side, fill))
                cash = fill.cash
                fees += fill.costs.total_cost
                if fill.price is not None:
                    signed = fill.filled if side == "buy" else -fill.filled
                    values[s] = values.get(s, ZERO) + fill.price * signed
                    if side == "buy":
                        bought.add(s)
        net = opening_nav - fees
        totals = exposures(values, frame.open_sectors)
        valid = all(
            values[s] * 20 <= net and totals[frame.open_sectors[s]] * 4 <= net for s in bought
        )
        return orders, fees, valid

    def trade(self, i: int, frame: Frame, px: Prices, opening_nav: D) -> D:
        plan = self.pending
        if plan is None:
            return ZERO
        # 后续费用会压低先成交标的的权重分母。若超限，以本轮总费用作为下轮
        # 最低预留，重新分配全部整手。预留严格递增，可能的整手组合有限。
        reserve = ZERO
        while True:
            orders, fees, valid = self._preview(plan, frame, px, opening_nav, reserve)
            if valid:
                break
            if fees <= reserve:
                raise ValueError("active_limit_breach")
            reserve = fees
        self.pending = None
        traded: dict[Side, D] = {"buy": ZERO, "sell": ZERO}
        for s, side, fill in orders:
            fee = frame.fees[side]
            held = self.positions.get(s, ZERO)
            ratio = px.ratios.get(s, D(1))
            n = fill.requested
            self.cash = fill.cash
            if fill.receivable:
                self.proceeds.append((i + fee.settlement_days, fill.receivable))
            if side == "buy" and fill.filled and fee.sellable_after_days:
                self.locked.append((i + fee.sellable_after_days, s, D(fill.filled)))
            new = held + (fill.filled if side == "buy" else -fill.filled)
            if new:
                self.positions[s] = new
            else:
                self.positions.pop(s, None)
            close = plan.closes[s] / ratio
            traded[side] += close * fill.filled
            self.requested += close * n
            self.unfilled += close * fill.unfilled
            self.orders.append(
                {
                    "day": frame.session.day,
                    "security_id": s,
                    "side": side,
                    "decision_close": close,
                    "target_shares": n,
                    "adv_limit": plan.limits[s],
                    "fee_version": fee.source_version,
                    "fill": fill,
                }
            )
        self.weekly[-1]["executed_turnover"] = max(traded.values()) / self.nav
        return fees

    def step(
        self, tape: Tape, i: int, px: Prices, previous: dict[str, D], sectors: dict[str, str]
    ) -> Performance:
        frame = tape.frame(i)
        day = frame.session.day
        start = self.nav
        old = {s: q * previous[s] for s, q in self.positions.items()}
        gap = {}
        for s, q in self.positions.items():
            amount = px.exits[s].settlement_amount if s in px.exits else px.opening[s]
            assert amount is not None
            gap[s] = (
                q
                * (
                    amount * px.ratios.get(s, D(1))
                    + sum((a for _, a in px.dividends.get(s, ())), ZERO)
                )
                - old[s]
            )
        self.settle(i, day, px)
        opening_change = self.revalue(tape, day, tape.openings[day])
        overnight = segment(start, old, gap, sectors, opening_change)
        opening_nav = start + sum(gap.values(), ZERO) + opening_change
        fees = self.trade(i, frame, px, opening_nav)
        closing_change = self.revalue(tape, day, frame.cutoff)
        opening = {s: q * px.opening[s] for s, q in self.positions.items()}
        values = {s: q * px.closing[s] for s, q in self.positions.items()}
        intraday = segment(
            opening_nav,
            opening,
            {s: values[s] - v for s, v in opening.items()},
            frame.open_sectors,
            closing_change,
        )
        sales = sum((v for _, v in self.proceeds), ZERO)
        market_value = sum(values.values(), ZERO)
        self.nav = self.cash + sales + sum((v for _, _, _, v in self.payouts), ZERO) + market_value
        if self.nav <= 0 or self.cash < 0 or any(q < 0 for q in self.positions.values()):
            raise ValueError("insolvent")
        self.peak = max(self.peak, self.nav)
        net = self.nav / start - 1
        self.daily.append(
            {
                "day": day,
                "cash": self.cash,
                "unsettled_sales": sales,
                "pending_sales": list(self.proceeds),
                "receivables": self.payouts,
                "liquidation_adjustment": opening_change + closing_change,
                "positions": dict(self.positions),
                "position_values": values,
                "locked": list(self.locked),
                "stale": sorted(px.stale.intersection(values)),
                "market_value": market_value,
                "nav": self.nav,
                "net_return": net,
                "drawdown": 1 - self.nav / self.peak,
                "fees": fees,
                "passive_breaches": breaches(values, frame.sectors, self.nav),
                "opening_breaches": breaches(opening, frame.open_sectors, opening_nav - fees),
            }
        )
        return Performance(overnight, intraday, fees / start, net)
