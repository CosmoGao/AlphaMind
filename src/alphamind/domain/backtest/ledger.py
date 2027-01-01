"""每日清算、估值、委托、到期可用余额及被动超限审计。"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal as D
from fractions import Fraction as Q
from typing import Any

from .attribution import Performance, reference, segment
from .contracts import INITIAL, ZERO, Listing, Side
from .execution import Capacity, execute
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
    gaps = []
    opening_at = frame.session.instant(tape.market, opening=True)
    known = tape.actions(day, opening_at)
    previous_cutoff = tape.sessions[i - 1].cutoff(tape.market) if i else None
    for s, row in frame.listings.items():
        old = previous.get(s)
        # 迟到的除权或更正可以进入新截面，不能回写旧持仓或补造开盘购买力。
        for a in frame.actions.get(s, ()):
            if a.ex_date >= tape.days[0] and (
                (a.ex_date == day and not tape.visible(a, opening_at))
                or (
                    a.ex_date < day
                    and (
                        a.effective_date == day
                        or (previous_cutoff and not tape.visible(a, previous_cutoff))
                    )
                )
            ):
                gaps.append("late_action:" + s + ":" + a.action_id)
        for a in known.get(s, ()):
            if a.ex_date == day:
                ratios[s] = ratios.get(s, D(1)) * a.ratio
                if a.amount:
                    dividends[s].append((a.payment_date, a.amount))
        ratio = ratios.get(s, D(1))
        fallback = old / ratio if old else None
        bar = frame.bars.get(s)
        listed = frame.open_listings.get(s)
        if listed and listed.state == "delisted":
            if listed.settled_terms:
                exits[s] = listed
                if old is not None and s in pool and listed.settlement_amount is not None:
                    overnight[s] = (
                        listed.settlement_amount * ratio + sum((a for _, a in dividends[s]), ZERO)
                    ) / old - 1
                continue
            gaps.append("missing_liquidation:" + s)
        elif row.state == "delisted":
            gaps.append("late_delisting:" + s)
            if not row.settled_terms:
                gaps.append("missing_liquidation:" + s)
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


@dataclass
class Book:
    group: str
    mult: int
    cash: D = INITIAL
    nav: D = INITIAL
    positions: dict[str, D] = field(default_factory=dict)
    locked: list[tuple[int, str, D]] = field(default_factory=list)
    proceeds: list[tuple[int, D]] = field(default_factory=list)
    payouts: list[tuple[date, str, str, D]] = field(default_factory=list)
    pending: Pending | None = None
    daily: list[dict[str, Any]] = field(default_factory=list)
    orders: list[dict[str, Any]] = field(default_factory=list)
    weekly: list[dict[str, Any]] = field(default_factory=list)
    requested: D = ZERO
    unfilled: D = ZERO
    peak: D = INITIAL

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
                self.payouts.append((due, "dividend", s, amount * q))
            self.positions[s] *= px.ratios.get(s, D(1))
            if row := px.exits.get(s):
                assert row.settlement_date and row.settlement_amount is not None
                self.payouts.append(
                    (
                        row.settlement_date,
                        "liquidation",
                        s,
                        self.positions.pop(s) * row.settlement_amount,
                    )
                )
        self.cash += sum((v for due, _, _, v in self.payouts if due <= day), ZERO)
        self.payouts = [p for p in self.payouts if p[0] > day]

    def trade(self, i: int, frame: Frame, px: Prices, opening_nav: D) -> D:
        plan = self.pending
        if plan is None:
            return ZERO
        self.pending = None
        fees = ZERO
        ranks = plan.decision.scores[self.group]
        sides: tuple[Side, ...] = ("sell", "buy")
        traded: dict[Side, D] = {"buy": ZERO, "sell": ZERO}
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
                    values = {k: q * px.opening[k] for k, q in self.positions.items()}
                    sector = frame.open_sectors.get(s)
                    used = exposures(values, frame.open_sectors)
                    free = (opening_nav - fees) / 4 - used.get(sector, ZERO) if sector else ZERO
                    capacity = Capacity((opening_nav - fees) / 20 - values.get(s, ZERO), free)
                fill = execute(
                    requested=n,
                    bar=frame.bars.get(s),
                    listing=frame.open_listings.get(s),
                    cash=self.cash,
                    adv_limit=plan.limits[s],
                    fee=fee,
                    mult=self.mult,
                    sellable=sellable,
                    capacity=capacity,
                )
                self.cash = fill.cash
                fees += fill.costs.total_cost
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
        overnight = segment(start, old, gap, sectors)
        self.settle(i, day, px)
        opening_nav = start + sum(gap.values(), ZERO)
        fees = self.trade(i, frame, px, opening_nav)
        opening = {s: q * px.opening[s] for s, q in self.positions.items()}
        values = {s: q * px.closing[s] for s, q in self.positions.items()}
        intraday = segment(
            opening_nav, opening, {s: values[s] - v for s, v in opening.items()}, frame.open_sectors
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
                "receivables": list(self.payouts),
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
