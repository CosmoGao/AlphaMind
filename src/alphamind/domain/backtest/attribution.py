"""两段日内 Brinson。开盘调仓拆开隔夜与日内，避免把开盘后的收益分给旧持仓。"""

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal as D

from .contracts import ZERO

CASH = "cash"


@dataclass(frozen=True)
class Segment:
    weights: dict[str, D]
    returns: dict[str, D]
    gross: D


def segment(
    nav: D,
    values: dict[str, D],
    gains: dict[str, D],
    sectors: dict[str, str],
    claim_change: D = ZERO,
) -> Segment:
    by_sector: dict[str, D] = defaultdict(D)
    pnl: dict[str, D] = defaultdict(D)
    for s, value in values.items():
        k = sectors.get(s, "unknown")
        by_sector[k] += value
        pnl[k] += gains[s]
    by_sector[CASH] = nav - sum(values.values(), ZERO)
    # 清算款已归入应收，未到账更正只影响该段应收估值，现金本身仍为零息。
    pnl[CASH] = claim_change
    return Segment(
        {k: v / nav for k, v in by_sector.items()},
        {k: pnl[k] / v if v else ZERO for k, v in by_sector.items()},
        sum(pnl.values(), ZERO) / nav,
    )


def reference(returns: dict[str, D], sectors: dict[str, str]) -> dict[str, D]:
    groups: dict[str, list[D]] = defaultdict(list)
    for s, r in returns.items():
        groups[sectors.get(s, "unknown")].append(r)
    return {k: sum(rs, ZERO) / len(rs) for k, rs in groups.items()}


@dataclass(frozen=True)
class Performance:
    overnight: Segment
    intraday: Segment
    cost_rate: D
    net: D


def brinson(p: Segment, b: Segment, pool: dict[str, D]) -> tuple[D, D]:
    allocation = selection = ZERO
    for k in sorted(p.weights.keys() | b.weights.keys()):
        wp, wb = p.weights.get(k, ZERO), b.weights.get(k, ZERO)
        rb = b.returns[k] if wb else pool.get(k, ZERO)
        allocation += (wp - wb) * (rb - b.gross)
        selection += wp * (p.returns.get(k, ZERO) - rb)
    return allocation, selection


def reconcile(
    p: Performance, b: Performance, overnight: dict[str, D], intraday: dict[str, D]
) -> dict[str, D]:
    a1, s1 = brinson(p.overnight, b.overnight, overnight)
    a2, s2 = brinson(p.intraday, b.intraday, intraday)
    allocation = a1 * (1 + b.intraday.gross) + a2 * (1 + p.overnight.gross)
    selection = s1 * (1 + b.intraday.gross) + s2 * (1 + p.overnight.gross)
    fees = p.cost_rate - b.cost_rate
    excess = p.net - b.net
    return {
        "allocation": allocation,
        "selection": selection,
        "fee_difference": fees,
        "net_excess": excess,
        "residual": excess - allocation - selection + fees,
    }
