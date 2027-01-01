"""共同截面、精确并列秩和含现金的目标换手。"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction as Q
from itertools import groupby

from .contracts import GROUPS
from .tape import Tape, total_return

type Weights = dict[str, Q]
NAME_CAP = Q(1, 20)
SECTOR_CAP = Q(1, 4)
TURNOVER_CAP = Q(1, 5)


@dataclass(frozen=True)
class Factors:
    sector: str
    price: Q
    fundamental: Q


def percentile(values: Weights) -> Weights:
    result = {}
    first = 1
    for _, ties in groupby(sorted(values, key=values.__getitem__), key=values.__getitem__):
        names = list(ties)
        last = first + len(names) - 1
        for s in names:
            result[s] = Q(first + last, 2 * len(values))
        first = last + 1
    return result


def rank(pool: dict[str, Factors]) -> dict[str, Weights]:
    count = Counter(f.sector for f in pool.values())
    sums: Weights = defaultdict(Q)
    for f in pool.values():
        sums[f.sector] += f.price
    if 1 in count.values():
        raise ValueError("missing_peer")
    p = percentile({s: f.price for s, f in pool.items()})
    f_rank = percentile({s: f.fundamental for s, f in pool.items()})
    industry = percentile(
        {s: (sums[f.sector] - f.price) / (count[f.sector] - 1) for s, f in pool.items()}
    )
    scores: dict[str, Weights] = {g: {} for g in GROUPS}
    for s in pool:
        for g, value in zip(
            GROUPS,
            (
                p[s],
                (p[s] + f_rank[s]) / 2,
                (p[s] + industry[s]) / 2,
                (p[s] + f_rank[s] + industry[s]) / 3,
            ),
            strict=True,
        ):
            scores[g][s] = value
    return {
        g: dict(sorted(rows.items(), key=lambda pair: (-pair[1], pair[0])))
        for g, rows in scores.items()
    }


@dataclass(frozen=True)
class Decision:
    index: int
    pool: dict[str, Factors]
    excluded: dict[str, str]
    scores: dict[str, Weights]


def select(tape: Tape, i: int) -> Decision:
    frame = tape.frame(i)
    day = frame.session.day
    reasons = {}
    amounts = {}
    for s, row in frame.listings.items():
        if row.state == "delisted":
            continue
        if (
            row.security_type != "common_stock"
            or not row.is_primary_listing
            or (
                tape.market == "US"
                and row.exchange.upper() not in ("NYSE", "NASDAQ", "XNYS", "XNAS")
            )
        ):
            reasons[s] = "not_primary_common"
        elif not row.listing_date or i < 125 or tape.days[i - 125] < row.listing_date:
            reasons[s] = "listing_age"
        elif row.state == "suspended":
            reasons[s] = "suspended"
        else:
            recent = [b for j, b in tape.history(s, i, frame.cutoff) if j > i - 20]
            if len(recent) < 15:
                reasons[s] = "low_activity"
            else:
                amounts[s] = sum((Q(b.close) * b.volume for b in recent), Q()) / len(recent)
    candidates = {}
    for pos, s in enumerate(sorted(amounts, key=lambda s: (-amounts[s], s))):
        if pos >= (4 * len(amounts) + 4) // 5:
            reasons[s] = "liquidity"
            continue
        begin = tape.quote(s, i - 63, frame.cutoff)
        end = frame.bars.get(s)
        fund = tape.fundamental(frame.listings[s].issuer_id, day, frame.cutoff)
        if (
            not begin
            or not end
            or min(begin.close, end.close) <= 0
            or min(begin.volume, end.volume) <= 0
        ):
            reasons[s] = "missing_price"
        elif s not in frame.sectors:
            reasons[s] = "missing_sector"
        elif fund is None:
            reasons[s] = "missing_fundamental"
        else:
            price = total_return(
                begin.close, end.close, tape.days[i - 63], day, frame.actions.get(s, ())
            )
            candidates[s] = Factors(frame.sectors[s], price, fund)
    counts = Counter(f.sector for f in candidates.values())
    pool = {}
    for s, f in candidates.items():
        if counts[f.sector] < 2:
            reasons[s] = "missing_peer"
        else:
            pool[s] = f
    return Decision(i, pool, reasons, rank(pool))


def turnover(before: Weights, after: Weights) -> Q:
    changes = [after.get(s, Q()) - before.get(s, Q()) for s in sorted(before.keys() | after.keys())]
    return (sum(map(abs, changes), Q()) + abs(sum(changes, Q()))) / 2


def targets(scores: Weights, sectors: dict[str, str], before: Weights) -> Weights:
    desired: Weights = {}
    used: Weights = defaultdict(Q)
    cash = Q(1)
    for s in scores:
        sector = sectors[s]
        allocation = min(cash, NAME_CAP, SECTOR_CAP - used[sector])
        if allocation > 0:
            desired[s] = allocation
            used[sector] += allocation
            cash -= allocation
    change = turnover(before, desired)
    scale = TURNOVER_CAP / change if change > TURNOVER_CAP else Q(1)
    return {
        s: before.get(s, Q()) * (1 - scale) + desired.get(s, Q()) * scale
        for s in sorted(before.keys() | desired.keys())
    }
