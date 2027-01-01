"""孤立委托只看本次开盘、当时规则、可用现金和可卖股数。"""

from dataclasses import dataclass
from decimal import Decimal as D
from typing import Literal

from .contracts import ZERO, Bar, Fee, Listing


@dataclass(frozen=True)
class Costs:
    commission: D
    taxes_and_fees: D
    slippage: D
    base_cost: D
    total_cost: D


def cost(shares: int, price: D, fee: Fee, mult: int) -> Costs:
    if mult not in (1, 2) or shares < 0:
        raise ValueError("invalid_order")
    if not shares:
        return Costs(ZERO, ZERO, ZERO, ZERO, ZERO)
    notional = price * shares
    commission = (
        max(fee.min_commission, notional * fee.commission_rate + shares * fee.commission_per_share)
        + fee.fixed_fee
    )
    taxes = notional * (fee.stamp_duty_rate + fee.exchange_regulatory_rate)
    slippage = notional * fee.slippage_bps / 10000
    base = commission + taxes + slippage
    return Costs(commission, taxes, slippage, base, base * mult)


@dataclass(frozen=True)
class Fill:
    requested: int
    filled: int
    unfilled: int
    price: D | None
    costs: Costs
    cash: D
    receivable: D
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class Capacity:
    name: D
    sector: D
    reserved_fees: D = ZERO

    def permits(self, notional: D, fees: D) -> bool:
        fees = max(fees, self.reserved_fees)
        return notional + fees / 20 <= self.name and notional + fees / 4 <= self.sector


def rejection(listing: Listing | None, bar: Bar | None, side: Literal["buy", "sell"]) -> str | None:
    if listing is None:
        return "unknown_listing"
    if listing.state != "active":
        return listing.state
    return bar.rejection(side) if bar else "unverified_open"


def execute(
    *,
    requested: int,
    bar: Bar | None,
    listing: Listing | None,
    cash: D,
    adv_limit: int,
    fee: Fee,
    mult: int,
    sellable: int = 0,
    capacity: Capacity | None = None,
) -> Fill:
    """按手数二分，佣金下限、固定费用和成本倍数都参与整手可负担性检查。"""
    if requested < 0 or cash < 0 or adv_limit < 0 or sellable < 0:
        raise ValueError("invalid_order")
    side = fee.side
    reason = rejection(listing, bar, side)
    if reason or listing is None or bar is None:
        return Fill(
            requested,
            0,
            requested,
            None,
            cost(0, ZERO, fee, mult),
            cash,
            ZERO,
            (reason or "unverified_open",),
        )
    reasons = []
    n = requested
    if n > adv_limit:
        n = adv_limit
        reasons.append("adv_limit")
    if side == "sell" and n > sellable:
        n = sellable
        reasons.append("sellable")
    lot = listing.lot_size
    if n % lot:
        reasons.append("lot_size")
        n -= n % lot
    price = bar.open
    if side == "buy":
        lo, hi = 0, n // lot
        while lo < hi:
            mid = (lo + hi + 1) // 2
            amount = mid * lot * price
            fees = cost(mid * lot, price, fee, mult).total_cost
            if amount + fees <= cash and (capacity is None or capacity.permits(amount, fees)):
                lo = mid
            else:
                hi = mid - 1
        if lo * lot < n:
            larger = (lo + 1) * lot
            charges = cost(larger, price, fee, mult).total_cost
            if larger * price + charges > cash:
                reasons.append("cash")
            if capacity and not capacity.permits(larger * price, charges):
                reasons.append("risk_limit")
            n = lo * lot
    elif n * price + cash < cost(n, price, fee, mult).total_cost:
        n = 0
        reasons.append("cash")
    costs = cost(n, price, fee, mult)
    net = n * price - costs.total_cost
    pending = ZERO
    if side == "buy":
        cash -= n * price + costs.total_cost
    elif fee.settlement_days and net > 0:
        pending = net
    else:
        cash += net
    return Fill(
        requested, n, requested - n, price if n else None, costs, cash, pending, tuple(reasons)
    )
