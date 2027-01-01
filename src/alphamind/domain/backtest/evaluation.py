"""只在标签到期时读取结果。组合指标只用真实逐日账本，不拼接重叠标签。"""

from collections import Counter
from dataclasses import dataclass
from datetime import date
from decimal import Decimal as D
from fractions import Fraction as Q
from typing import Any

from .contracts import GROUPS, INITIAL, ZERO
from .execution import rejection
from .ranking import Decision, Weights, percentile
from .tape import Tape, total_return

YEARS = (2022, 2023, 2024)


def decimal(x: Q) -> D:
    return D(x.numerator) / x.denominator


def score(scores: Weights, excess: Weights) -> dict[str, D | Q | None]:
    if len(excess) < 2:
        return {"quintile_spread": None, "spearman": None}
    ordered = sorted(excess, key=lambda s: (-scores[s], s))
    n = (len(ordered) + 4) // 5
    spread = (
        sum((excess[a] - excess[b] for a, b in zip(ordered[:n], ordered[-n:], strict=True)), Q())
        / n
    )
    mean = Q(len(ordered) + 1, 2 * len(ordered))
    x = percentile({s: scores[s] for s in ordered})
    y = percentile(excess)
    cov = sum(((x[s] - mean) * (y[s] - mean) for s in ordered), Q())
    var_x = sum(((r - mean) ** 2 for r in x.values()), Q())
    var_y = sum(((r - mean) ** 2 for r in y.values()), Q())
    return {
        "quintile_spread": spread,
        "spearman": decimal(cov) / decimal(var_x * var_y).sqrt() if var_x * var_y else None,
    }


def labels(tape: Tape, d: Decision) -> dict[str, Any]:
    first = d.index + 1
    last = d.index + 40
    counts = Counter(
        {
            "immature": 0,
            "untradable": 0,
            "early_liquidation": 0,
            "missing_liquidation": 0,
            "missing_price": 0,
            "scored": 0,
        }
    )
    statuses = {}
    returns: Weights = {}
    if last >= len(tape.days):
        counts["immature"] = len(d.pool)
        return {
            "counts": dict(counts),
            "maturity": None,
            "status": dict.fromkeys(d.pool, "immature"),
            "groups": {},
            "excess": {},
        }
    start = tape.frame(first)
    end = tape.frame(last)
    for s in d.pool:
        bar = start.bars.get(s)
        listing = start.open_listings.get(s)
        if (
            not bar
            or not listing
            or rejection(listing, bar, "buy")
            or tape.adv_limit(s, d.index) < listing.lot_size
        ):
            counts["untradable"] += 1
            statuses[s] = "untradable"
            continue
        until = last
        terminal = None
        status = "mature"
        for j in range(first, last + 1):
            frame = tape.frame(j)
            row = frame.listings.get(s)
            if row and row.state == "delisted":
                until = j
                # 用到期时可见的同一次退市最新条款，保留实际退出日，避免混入再上市。
                terms = tape.latest(tape.listings[s, row.effective_date], end.cutoff)
                if terms and terms.state == "delisted" and terms.settled_terms:
                    counts["early_liquidation"] += 1
                    status = "early_liquidation"
                    terminal = terms.settlement_amount
                else:
                    status = "missing_liquidation"
                break
        else:
            j = last
            while (
                j >= first
                and end.listings[s].state == "suspended"
                and tape.frame(j).listings[s].state == "suspended"
            ):
                j -= 1
            b = tape.quote(s, j, end.cutoff) if j >= first else None
            if b and b.close > 0 and b.volume > 0:
                terminal = b.close
                # 停牌期间的旧收盘须和到期股数使用同一股本口径。
                for a in end.actions.get(s, ()):
                    if tape.days[j] < a.ex_date:
                        terminal /= a.ratio
            else:
                status = "missing_price"
        statuses[s] = status
        if terminal is None:
            counts[status] += 1
            continue
        returns[s] = total_return(
            bar.open, terminal, tape.days[first], tape.days[until], end.actions.get(s, ())
        )
    counts["scored"] = len(returns)
    average = sum(returns.values(), Q()) / len(returns) if returns else None
    excess = {s: r - average for s, r in returns.items()} if average is not None else {}
    return {
        "counts": dict(counts),
        "status": statuses,
        "maturity": tape.days[last],
        "pool_return": average,
        "returns": returns,
        "excess": excess,
        "groups": {g: score(d.scores[g], excess) for g in GROUPS},
    }


@dataclass(frozen=True)
class Metrics:
    annualized: D
    sharpe: D | None
    drawdown: D
    yearly: dict[int, D]
    observations: int


def metrics(series: list[tuple[date, D]], *, oos: bool = True) -> Metrics:
    before = INITIAL
    peak = INITIAL
    drawdown = ZERO
    daily: list[D] = []
    starts: dict[int, D] = {}
    yearly = {}
    for day, nav in series:
        if not oos or day.year in YEARS:
            if not daily:
                peak = before
            peak = max(nav, peak)
            drawdown = max(drawdown, 1 - nav / peak)
            daily.append(nav / before - 1)
            yearly[day.year] = nav / starts.setdefault(day.year, before) - 1
        before = nav
    n = len(daily)
    if not n:
        return Metrics(ZERO, None, ZERO, {}, 0)
    mean = sum(daily, ZERO) / n
    variance = sum(((r - mean) ** 2 for r in daily), ZERO) / (n - 1) if n > 1 else ZERO
    sharpe = mean * D(252).sqrt() / variance.sqrt() if variance > 0 else None
    growth = D(1)
    for r in yearly.values():
        growth *= 1 + r
    return Metrics(growth ** (D(252) / n) - 1, sharpe, drawdown, yearly, n)


def falsify(p: Metrics, b: Metrics, p2: Metrics, b2: Metrics) -> dict[str, Any]:
    one = p.annualized - b.annualized
    two = p2.annualized - b2.annualized
    delta = p.sharpe - b.sharpe if p.sharpe is not None and b.sharpe is not None else None
    positive = sum(p.yearly[y] > b.yearly[y] for y in YEARS if y in p.yearly and y in b.yearly)
    checks = {
        "nonpositive_excess": one <= 0,
        "insufficient_positive_years": positive < 2,
        "nonpositive_sharpe_delta": delta is not None and delta <= 0,
        "drawdown_increase": p.drawdown - b.drawdown > D("0.03"),
        "nonpositive_stress_excess": two <= 0,
        "stress_decay": one > 0 and two * 2 < one,
    }
    return {
        "annual_excess_1x": one,
        "annual_excess_2x": two,
        "positive_years": positive,
        "sharpe_delta": delta,
        "drawdown_delta": p.drawdown - b.drawdown,
        "failures": [k for k, v in checks.items() if v],
    }


def verdicts(
    stats: dict[tuple[str, int], Metrics], gaps: set[str], inputs: set[str]
) -> dict[str, Any]:
    invalid = set(gaps)
    if len(inputs) != 1:
        invalid.add("input_mismatch")
    if any(m.sharpe is None for m in stats.values()):
        invalid.add("undefined_sharpe")
    if any(set(m.yearly) != set(YEARS) for m in stats.values()):
        invalid.add("incomplete_oos")
    comparisons = {}
    for g in GROUPS[1:]:
        test = falsify(stats[g, 1], stats[GROUPS[0], 1], stats[g, 2], stats[GROUPS[0], 2])
        comparisons[g] = {**test, "supported": None if invalid else not test["failures"]}
    return {"valid": not invalid, "invalid_reasons": sorted(invalid), "comparisons": comparisons}
