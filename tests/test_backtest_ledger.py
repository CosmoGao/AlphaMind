"""以一股的现金流、两个行业和三个年度手算到期、归因和否证边界。"""

from dataclasses import replace
from datetime import date
from decimal import Decimal as D
from decimal import localcontext
from fractions import Fraction as Q

import pytest

from alphamind.domain.backtest import run, synthetic
from alphamind.domain.backtest.attribution import Performance, reconcile, segment
from alphamind.domain.backtest.contracts import GROUPS
from alphamind.domain.backtest.engine import digest
from alphamind.domain.backtest.evaluation import Metrics, falsify, labels, metrics, score, verdicts
from alphamind.domain.backtest.ledger import Book, prices
from alphamind.domain.backtest.ranking import Decision, Factors, rank, select
from alphamind.domain.backtest.tape import Tape


@pytest.fixture(scope="module")
def market():
    sample = synthetic(start=date(2022, 1, 3), end=date(2022, 11, 30), size=12)
    ex = sample.calendar[160].day
    bars = []
    for b in sample.bars:
        price = D("50.25") if b.security_id == "S01" and b.day >= ex else D(100)
        can_buy = not (b.day == sample.calendar[151].day and b.security_id == "S05")
        bars.append(
            replace(
                b,
                open=price,
                close=price,
                open_tradable=can_buy,
                halted_at_open=False,
                limit_up_open=False,
                limit_down_open=False,
                volume=2000000 if price < 100 else 1000000,
            )
        )
    return replace(sample, bars=tuple(bars))


def portfolio(**quantities):
    cash = D(1000000) - sum(quantities.values()) * 100
    return Book("price_only", 1, cash=cash, positions={s: D(q) for s, q in quantities.items()})


def step(tape, book, i, previous):
    px = prices(tape, i, previous, {})
    book.step(tape, i, px, previous, tape.frame(i - 1).sectors)
    return px.closing


def test_split_dividend_and_maturity(market):
    tape = Tape(market)
    book = portfolio(S00=10, S01=10)
    closes = step(tape, book, 160, {"S00": D(100), "S01": D(100)})
    assert book.positions == {"S00": 10, "S01": 20}
    assert book.cash == 998000 and book.nav == 1000010
    assert book.payouts == [(tape.days[164], "dividend", "S00", 5)]
    for i in range(161, 165):
        closes = step(tape, book, i, closes)
    assert book.cash == 998005 and book.nav == 1000010 and not book.payouts
    decision = select(tape, 150)
    assert set(decision.pool) == {f"S{k:02}" for k in range(10)}
    tag = labels(tape, decision)
    assert tag["maturity"] == tape.days[190]
    assert tag["counts"]["early_liquidation"] == 1 and tag["returns"]["S04"] == Q(-61, 100)
    assert tag["counts"]["untradable"] == 1 and tag["status"]["S05"] == "untradable"
    assert tag["pool_return"] == Q(-60, 900)
    assert sum(tag["excess"].values()) == 0
    latest = select(tape, 190)
    for s in ("S00", "S01"):
        assert tag["returns"][s] == latest.pool[s].price == Q(1, 200)
    assert select(tape, 159).pool["S00"].price == 0
    assert labels(tape, replace(decision, index=len(tape.days) - 40))["counts"]["immature"] == 10
    assert labels(tape, replace(decision, index=len(tape.days) - 41))["counts"]["immature"] == 0


def test_suspension_blocks_sale_marks_and_resumes(market):
    tape = Tape(market)
    assert tape.frame(159).sectors["S03"] == "13" and tape.frame(160).sectors["S03"] == "10"
    book = portfolio(S02=600)
    previous = {"S02": D(100)}
    book.plan(tape, Decision(159, {}, {}, rank({})), previous)
    previous = step(tape, book, 160, previous)
    assert book.daily[-1]["passive_breaches"] == {"security:S02": D(".06")}
    assert book.daily[-1]["stale"] == ["S02"] and book.nav == 1000000
    assert book.orders[0]["fill"].reasons == ("suspended",)
    assert book.unfilled == book.requested == 60000
    for i in range(161, 169):
        previous = step(tape, book, i, previous)
    assert book.positions["S02"] == 600 and not book.daily[-1]["stale"]
    assert len(book.orders) == 1
    book.plan(tape, Decision(168, {}, {}, rank({})), previous)
    previous = step(tape, book, 169, previous)
    assert not book.positions and book.cash == 940000
    assert book.daily[-1]["unsettled_sales"] == D("59951.40")
    previous = step(tape, book, 170, previous)
    assert book.cash == 940000
    step(tape, book, 171, previous)
    assert book.cash == D("999951.40")


@pytest.mark.parametrize("missing", [None, "settlement_date", "settlement_amount"])
def test_delisting_and_no_silent_deletion(market, missing):
    data = replace(
        market,
        listings=tuple(
            replace(row, **{missing: None}) if missing and row.state == "delisted" else row
            for row in market.listings
        ),
    )
    tape = Tape(data)
    book = portfolio(S04=10)
    previous = {"S04": D(100)}
    for i in range(172, 176):
        previous = step(tape, book, i, previous)
    assert book.cash == 999000
    if missing:
        assert book.nav == 1000000 and book.positions == {"S04": 10}
        report = run(data)
        assert "missing_liquidation:S04" in report["verdict"]["invalid_reasons"]
        assert all(row["supported"] is None for row in report["verdict"]["comparisons"].values())
        assert report["label_counts"]["missing_liquidation"] > 0
    else:
        assert book.nav == 999390 and not book.positions
        assert book.payouts == [(tape.days[176], "liquidation", "S04", 390)]
        step(tape, book, 176, previous)
        assert book.cash == book.nav == 999390 and not book.payouts


def test_sell_first_and_locked_lots(market):
    tape = Tape(market)
    book = portfolio(S00=100)
    book.locked = [(152, "S00", D(30))]
    pool = {"S01": Factors("11", Q(0), Q(1)), "S06": Factors("11", Q(1), Q(0))}
    decision = Decision(150, pool, {}, rank(pool))
    previous = dict.fromkeys(["S00", "S01", "S06"], D(100))
    book.plan(tape, decision, previous)
    step(tape, book, 151, previous)
    assert [o["security_id"] for o in book.orders] == ["S00", "S06", "S01"]
    assert book.orders[0]["fill"].filled == 70
    assert book.positions["S00"] == 30
    assert book.positions["S06"] == book.positions["S01"] == 499
    assert book.cash > 0 and book.daily[-1]["unsettled_sales"] > 0


def test_rank_correlation_ties_and_quintile_spread():
    scores = {s: Q(i) for i, s in enumerate("ABCDE")}
    excess = {s: Q(2 - i, 10) for i, s in enumerate("ABCDE")}
    assert score(scores, excess) == {"spearman": -1, "quintile_spread": Q(-2, 5)}
    assert score(dict.fromkeys(scores, Q(1)), excess)["spearman"] is None


def test_brinson_cash_and_unheld_industry():
    sectors = {"A": "10", "B": "20"}
    p = segment(D(100), {"A": D(50), "B": D(20)}, {"A": D(10), "B": D(3)}, sectors)
    b = segment(D(100), {"A": D(40)}, {"A": D(4)}, sectors)
    flat = segment(D(100), {}, {}, {})
    assert p.weights["cash"] == D(".30") and b.weights["cash"] == D(".60")
    a = reconcile(
        Performance(p, flat, D(".005"), D(".125")),
        Performance(b, flat, D(".002"), D(".038")),
        {"20": D(".05")},
        {},
    )
    assert a == {
        "allocation": D(".02"),
        "selection": D(".07"),
        "fee_difference": D(".003"),
        "net_excess": D(".087"),
        "residual": 0,
    }


def test_metrics_from_daily_nav():
    values = [(date(2022, 1, 3), D(1100000)), (date(2022, 1, 4), D(880000))]
    m = metrics(values)
    assert m.annualized == D(".88") ** 126 - 1 and m.drawdown == D(".2")
    assert m.yearly == {2022: D("-.12")}
    assert abs(m.sharpe - D("-.05") * D(252).sqrt() / D(".045").sqrt()) < D("1e-24")
    assert metrics([(date(2022, 1, 3), D(1000000))]).sharpe is None


def test_every_falsifier_and_invalidation():
    base = Metrics(D(".04"), D(1), D(".1"), {2022: D(0), 2023: D(0), 2024: D(0)}, 750)
    case = Metrics(D(".08"), D(2), D(".13"), {2022: D(1), 2023: D(1), 2024: D(-1)}, 750)
    stress = replace(case, annualized=D(".06"))
    assert falsify(case, base, stress, base)["failures"] == []
    assert falsify(base, base, base, base)["failures"] == [
        "nonpositive_excess",
        "insufficient_positive_years",
        "nonpositive_sharpe_delta",
        "nonpositive_stress_excess",
    ]
    assert falsify(
        replace(case, drawdown=D(".1301")), base, replace(stress, annualized=D(".059")), base
    )["failures"] == ["drawdown_increase", "stress_decay"]
    assert "stress_decay" in falsify(case, base, base, base)["failures"]
    stats = {(g, m): base for g in GROUPS for m in (1, 2)}
    assert verdicts(stats, set(), {"one"})["valid"]
    for gap in ("lookahead", "missing_fee", "missing_liquidation"):
        assert not verdicts(stats, {gap}, {"one"})["valid"]
    assert not verdicts(stats, set(), {"one", "two"})["valid"]
    stats["combined", 2] = replace(case, sharpe=None)
    assert not verdicts(stats, set(), {"one"})["valid"]


def test_deterministic_no_model_replay(market, monkeypatch):
    first = run(market)
    monkeypatch.setenv("ALPHAMIND_MODEL_ENABLED", "false")
    with localcontext() as ctx:
        ctx.prec = 8
        second = run(market)
    assert first == second
    assert first.pop("result_digest") == digest(first)
    assert first["config"]["model_enabled"] is False
    assert first["data_class"] == "synthetic" and not first["eligible_for_real_experiment"]
    assert len(first["runs"]) == 8
    assert len({r["input_digest"] for r in first["runs"]}) == 1
    assert first["runs"][0]["daily"] != first["runs"][4]["daily"]
    for row in first["runs"]:
        assert all(
            D(d["cash"]) >= 0 and abs(D(d["attribution"]["residual"])) < D("1e-35")
            for d in row["daily"]
        )
        assert all(
            Q(t["turnover"]) <= Q(1, 5) and D(t["executed_turnover"] or 0) <= D(".20")
            for t in row["weekly"]
        )
        assert abs(D(row["cumulative_attribution"]["residual"])) < D("1e-35")
