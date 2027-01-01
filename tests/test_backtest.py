"""独立手算截面与成交，不从引擎分数或合成费表生成期望值。"""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from fractions import Fraction as Q

import pytest

from alphamind.domain.backtest import run, synthetic
from alphamind.domain.backtest.contracts import GROUPS, Bar, Fee, Listing, Session
from alphamind.domain.backtest.execution import Capacity, cost, execute
from alphamind.domain.backtest.ranking import Factors, percentile, rank, select, targets, turnover
from alphamind.domain.backtest.tape import Tape

KNOWN = datetime(2019, 1, 1, tzinfo=UTC)
META = {"published_at": KNOWN, "available_at": KNOWN, "source_version": "independent"}
DAY = date(2022, 1, 3)
FEE = Fee(
    "US",
    "USD",
    "buy",
    DAY,
    None,
    D(0),
    D(0),
    D(0),
    D(1),
    D(0),
    D(0),
    D(5),
    2,
    1,
    "isolated",
    **META,
)
STOCK = Listing("A", "IA", DAY, "active", "NYSE", 1, DAY, "common_stock", True, **META)
BAR = Bar("A", DAY, D(100), D(111), 10000, True, **META)


def test_six_security_ranking():
    pool = {
        s: Factors(k, Q(r, 100), Q(i, 100))
        for i, (s, k, r) in enumerate(
            zip(
                "ABCDEF",
                ("10", "20", "20", "30", "10", "30"),
                (80, 60, 60, 30, -10, 10),
                strict=True,
            ),
            1,
        )
    }
    result = rank(pool)
    assert {
        "price_only": "ABCDFE",
        "price_plus_fundamental": "FCADBE",
        "price_plus_industry": "BCAEDF",
        "combined": "CEBFDA",
    } == {g: "".join(order) for g, order in result.items()}
    assert result["price_only"]["B"] == result["price_only"]["C"] == Q(3, 4)
    assert result["price_plus_industry"]["A"] == result["price_plus_industry"]["E"] == Q(7, 12)
    assert percentile({"A": Q(1), "B": Q(1) + Q(1, 10**35)}) == {"A": Q(1, 2), "B": 1}
    with pytest.raises(ValueError, match="missing_peer"):
        rank({"A": pool["A"]})


def order(**options):
    params = {
        "requested": 100,
        "bar": BAR,
        "listing": STOCK,
        "cash": D(10008),
        "adv_limit": 10000,
        "fee": FEE,
        "mult": 1,
    }
    return execute(**(params | options))


def test_isolated_cost_replays():
    one = order()
    two = order(mult=2)
    assert (one.filled, one.cash, one.costs.total_cost) == (100, D(2), D(6))
    assert (two.filled, two.cash, two.costs.total_cost) == (99, D("96.10"), D("11.90"))
    assert two.reasons == ("cash",)
    assert two.unfilled == 1
    assert cost(0, D(100), FEE, 2).total_cost == 0
    fee = replace(
        FEE,
        min_commission=D(10),
        commission_rate=D(".001"),
        commission_per_share=D(".01"),
        stamp_duty_rate=D(".002"),
        exchange_regulatory_rate=D(".0001"),
    )
    assert cost(100, D(100), fee, 2).total_cost == 76
    assert cost(1, D(100), fee, 1).commission == 11


@pytest.mark.parametrize(
    ("bar", "listing", "reason"),
    [
        (None, STOCK, "unverified_open"),
        (replace(BAR, open_tradable=None), STOCK, "unverified_open"),
        (replace(BAR, limit_up_open=True), STOCK, "limit_up"),
        (replace(BAR, halted_at_open=True), STOCK, "halted"),
        (BAR, replace(STOCK, state="suspended"), "suspended"),
        (BAR, None, "unknown_listing"),
    ],
)
def test_rejections(bar, listing, reason):
    fill = order(bar=bar, listing=listing)
    assert fill.filled == 0 and fill.unfilled == 100 and fill.price is None
    assert fill.cash == 10008 and fill.costs.total_cost == 0 and fill.reasons == (reason,)


def test_lots_settlement_and_risk():
    fill = order(adv_limit=83, listing=replace(STOCK, lot_size=10))
    assert (fill.filled, fill.reasons) == (80, ("adv_limit", "lot_size"))
    sell = replace(FEE, side="sell")
    partial = order(fee=sell, sellable=25)
    assert (partial.filled, partial.cash, partial.receivable) == (25, 10008, D("2497.75"))
    assert order(fee=sell, sellable=0).reasons == ("sellable",)
    assert order(fee=sell, bar=replace(BAR, limit_down_open=True)).reasons == ("limit_down",)
    assert order(capacity=Capacity(D(-1), D(10000))).reasons == ("risk_limit",)
    assert order(capacity=Capacity(D(10000), D(-1))).filled == 0
    assert order(capacity=Capacity(D(10000), D(5000))).filled == 49


def test_turnover_including_cash_and_passive_drift():
    scores = {str(i): Q(32 - i, 32) for i in range(32)}
    sectors = {s: str(int(s) // 8) for s in scores}
    first = targets(scores, sectors, {})
    assert len(first) == 20 and set(first.values()) == {Q(1, 100)}
    assert turnover({}, first) == Q(1, 5)
    assert "5" not in first and "8" in first
    assert turnover({"A": Q(1, 10)}, {"B": Q(1, 5)}) == Q(1, 5)
    before = {"0": Q(1, 10), "7": Q(1, 5)}
    reduced = targets(scores, sectors, before)
    assert reduced["0"] < before["0"] and reduced["7"] < before["7"]
    assert sum(w for s, w in reduced.items() if sectors[s] == "0") < Q(3, 10)
    assert turnover(before, reduced) == Q(1, 5)


def test_dst_half_day_and_date_only():
    days = [date(2024, 3, 8), date(2024, 3, 11), date(2024, 7, 3)]
    sessions = tuple(
        Session(day, "half" if i == 2 else "regular", 2, **META) for i, day in enumerate(days)
    )
    assert [s.cutoff("US").hour for s in sessions] == [23, 22, 19]
    tape = Tape(replace(synthetic(start=DAY, end=DAY), calendar=sessions))
    close = datetime(2024, 3, 11, 20, tzinfo=UTC)
    delayed = replace(BAR, published_at=days[0], available_at=date(2024, 3, 10))
    assert not tape.visible(delayed, close - timedelta(microseconds=1))
    assert tape.visible(delayed, close)
    assert not tape.visible(replace(delayed, published_at=days[2]), sessions[2].cutoff("US"))


@pytest.fixture(scope="module")
def sample():
    return synthetic(start=DAY, end=date(2022, 9, 30), size=15)


def test_common_pool_filter_before_revision_and_adv(sample):
    i = 140
    cutoff = sample.calendar[i].cutoff("US")
    later = cutoff + timedelta(seconds=1)
    base = next(
        b for b in sample.bars if b.security_id == "S03" and b.day == sample.calendar[i].day
    )
    income = next(f for f in sample.facts if f.issuer_id == "IS03" and f.metric == "net_income")
    data = replace(
        sample,
        bars=sample.bars + (replace(base, revision_no=2, close=D(10), available_at=later),),
        facts=sample.facts + (replace(income, revision_no=2, value=D(999), published_at=later),),
    )
    tape = Tape(data)
    assert select(tape, i) == select(Tape(sample), i)
    assert tape.quote("S03", i, cutoff) == base
    assert tape.quote("S03", i, later).close == 10
    assert tape.fundamental("IS03", base.day, cutoff) == Q(income.value) / 103
    assert tape.fundamental("IS03", base.day, later) == Q(999, 103)
    assert tape.adv_limit("S03", i) == 14100
    assert select(tape, 124).pool == {}
    decision = select(tape, i)
    assert len(decision.pool) == 12
    assert set(decision.excluded.values()) == {"liquidity"}
    assert all(set(decision.scores[g]) == decision.pool.keys() for g in GROUPS)


def test_missing_and_ineligible_filter_all_groups(sample):
    i = 140
    invalid = replace(
        sample,
        listings=tuple(
            replace(r, security_type="adr") if r.security_id == "S09" else r
            for r in sample.listings
        ),
        facts=tuple(
            replace(r, currency="HKD")
            if r.issuer_id == "IS02" and r.metric == "assets"
            else replace(r, value=D(0))
            if r.issuer_id == "IS03" and r.metric == "assets"
            else r
            for r in sample.facts
        ),
        industries=tuple(
            replace(r, sector_code="99") if r.security_id == "S08" else r
            for r in sample.industries
            if r.security_id != "S04"
        ),
        bars=tuple(
            b
            for b in sample.bars
            if not (
                (b.security_id == "S01" and b.day == sample.calendar[i - 63].day)
                or (
                    b.security_id == "S00"
                    and b.day in {r.day for r in sample.calendar[i - 5 : i + 1]}
                )
            )
        ),
    )
    decision = select(Tape(invalid), i)
    assert (
        decision.excluded.items()
        >= {
            "S00": "low_activity",
            "S01": "missing_price",
            "S02": "missing_fundamental",
            "S03": "missing_fundamental",
            "S04": "missing_sector",
            "S09": "not_primary_common",
            "S08": "missing_peer",
        }.items()
    )
    assert not any(set(rows) & decision.excluded.keys() for rows in decision.scores.values())


def test_missing_rules_and_expiration_block(sample):
    with pytest.raises(ValueError, match="missing_fee"):
        run(replace(sample, fees=tuple(f for f in sample.fees if f.side == "buy")))
    with pytest.raises(ValueError, match="missing_settlement"):
        Tape(replace(sample, calendar=(replace(sample.calendar[0], settlement_days=None),)))
    with pytest.raises(ValueError, match="settlement_mismatch"):
        Tape(replace(sample, fees=tuple(replace(f, settlement_days=0) for f in sample.fees))).frame(
            0
        )
    with pytest.raises(ValueError, match="missing_fee"):
        Tape(replace(sample, fees=tuple(replace(f, valid_until=DAY) for f in sample.fees))).frame(0)
    with pytest.raises(ValueError, match="real_experiment_blocked"):
        run(replace(sample, data_class="verified_real"))


def test_early_week_end_needs_known_closure_and_fee_transition():
    data = synthetic(start=date(2024, 5, 23), end=date(2024, 5, 31), size=1)
    thursday, friday, *later = data.calendar
    closed = replace(friday, session="closed")
    early = Tape(replace(data, calendar=(thursday, closed, *later)))
    assert early.weeks == [0, 5]
    announced = friday.instant("US", opening=True) - timedelta(minutes=30)
    late = replace(closed, available_at=announced, revision_no=2)
    unexpected = Tape(replace(data, calendar=data.calendar + (late,)))
    assert unexpected.weeks == [5]
    assert early.frame(1).fees["sell"].settlement_days == 2
    assert early.frame(2).fees["sell"].settlement_days == 1


def test_industry_and_listing_revisions_obey_both_clocks(sample):
    i = 140
    cutoff = sample.calendar[i].cutoff("US")
    industry = sample.industries[0]
    stock = sample.listings[0]
    ref = replace(
        industry, revision_no=2, sector_code="88", published_at=cutoff + timedelta(seconds=1)
    )
    halt = replace(
        stock, revision_no=2, state="suspended", available_at=cutoff + timedelta(seconds=1)
    )
    tape = Tape(
        replace(sample, industries=sample.industries + (ref,), listings=sample.listings + (halt,))
    )
    assert tape.frame(i).sectors["S00"] == "10" and tape.frame(i).listings["S00"].state == "active"
    assert (
        tape.frame(i + 1).sectors["S00"] == "88"
        and tape.frame(i + 1).listings["S00"].state == "suspended"
    )
    assert "S00" not in tape.frame(i + 1).bars


def test_reopened_friday_preserves_decision_and_weekly_budget():
    sample = synthetic(start=date(2024, 5, 23), end=date(2024, 5, 27), size=1)
    thu, fri, mon = sample.calendar
    when = fri.instant("US", opening=True) - timedelta(minutes=15)
    reopening = replace(fri, revision_no=2, published_at=when, available_at=when)
    tape = Tape(replace(sample, calendar=(thu, replace(fri, session="closed"), mon, reopening)))
    assert tape.days[1] == fri.day
    assert tape.weeks == [0]
