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


def amendment(sample, published_at, available_at):
    values = {"net_income": D("-1.25"), "assets": D(80)}
    return tuple(
        replace(
            f,
            value=values[f.metric],
            revision_no=2,
            source_version="amended",
            form_type="10-K/A",
            published_at=published_at,
            available_at=available_at,
        )
        for f in sample.facts
        if f.issuer_id == "IS03"
    )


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
        facts=sample.facts + amendment(sample, later, cutoff),
    )
    tape = Tape(data)
    assert select(tape, i) == select(Tape(sample), i)
    assert tape.quote("S03", i, cutoff) == base
    assert tape.quote("S03", i, later).close == 10
    assert tape.fundamental("IS03", base.day, cutoff) == Q(income.value) / 103
    assert tape.fundamental("IS03", base.day, later) == Q(-1, 64)
    assert tape.adv_limit("S03", i) == 14100
    assert select(tape, 124).pool == {}
    decision = select(tape, i)
    assert len(decision.pool) == 12
    assert set(decision.excluded.values()) == {"liquidity"}
    assert all(set(decision.scores[g]) == decision.pool.keys() for g in GROUPS)


def assert_missing_fundamental(tape, i):
    frame = tape.frame(i)
    assert tape.fundamental("IS03", frame.session.day, frame.cutoff) is None
    decision = select(tape, i)
    assert decision.excluded["S03"] == "missing_fundamental"
    assert "S03" not in decision.pool
    assert all("S03" not in decision.scores[g] for g in GROUPS)


@pytest.mark.parametrize("late_metric", ["assets", "net_income"])
def test_partial_amendment_excludes_until_both_visible(sample, late_metric):
    friday, monday, following = (sample.calendar[i] for i in (139, 140, 144))
    cutoff = friday.cutoff("US")
    amended = tuple(
        replace(f, available_at=monday.cutoff("US")) if f.metric == late_metric else f
        for f in amendment(sample, cutoff, cutoff)
    )
    tape = Tape(replace(sample, facts=sample.facts + amended))
    prior = select(Tape(sample), 134)
    assert prior.pool["S03"].fundamental == Q(21, 103)
    assert_missing_fundamental(tape, 139)
    assert tape.fundamental("IS03", following.day, following.cutoff("US")) == Q(-1, 64)
    recovered = select(tape, 144)
    assert recovered.pool["S03"].fundamental == Q(-1, 64)
    assert all("S03" in recovered.scores[g] for g in GROUPS)
    assert select(tape, 134) == prior
    assert_missing_fundamental(tape, 139)


@pytest.mark.parametrize("form", ["10-Q", "10-K/A", None])
def test_us_first_filing_requires_annual_form(sample, form):
    facts = tuple(replace(f, form_type=form) if f.issuer_id == "IS03" else f for f in sample.facts)
    assert_missing_fundamental(Tape(replace(sample, facts=facts)), 139)


@pytest.mark.parametrize("form", ["10-Q/A", "10-K", None])
def test_invalid_us_amendment_never_reuses_original(sample, form):
    cutoff = sample.calendar[139].cutoff("US")
    later = sample.calendar[144].cutoff("US")
    invalid = tuple(replace(f, form_type=form) for f in amendment(sample, cutoff, cutoff))
    corrected = tuple(
        replace(f, revision_no=3, source_version="third") for f in amendment(sample, later, later)
    )
    tape = Tape(replace(sample, facts=sample.facts + invalid + corrected))
    assert select(tape, 134).pool["S03"].fundamental == Q(21, 103)
    assert_missing_fundamental(tape, 139)
    assert select(tape, 144).pool["S03"].fundamental == Q(-1, 64)
    assert_missing_fundamental(tape, 139)


@pytest.mark.parametrize(
    "change",
    [
        {"source_version": "other"},
        {"revision_no": 2},
        {"source_key": "other"},
        {"fiscal_year": 2020},
        {"form_type": "10-Q"},
        {"form_type": None},
        {"consolidation_scope": "standalone"},
        {"period_start": date(2021, 1, 1)},
    ],
)
def test_inconsistent_annual_pair_excludes_all_groups(sample, change):
    facts = tuple(
        replace(f, **change) if f.issuer_id == "IS03" and f.metric == "assets" else f
        for f in sample.facts
    )
    assert_missing_fundamental(Tape(replace(sample, facts=facts)), 139)


def test_incomplete_latest_year_does_not_fall_back(sample):
    income = next(f for f in sample.facts if f.issuer_id == "IS03" and f.metric == "net_income")
    newer = replace(
        income,
        period_start=date(2021, 7, 1),
        period_end=date(2022, 6, 30),
        fiscal_year=2022,
        published_at=sample.calendar[139].cutoff("US"),
        available_at=sample.calendar[139].cutoff("US"),
    )
    tape = Tape(replace(sample, facts=sample.facts + (newer,)))
    assert select(tape, 134) == select(Tape(sample), 134)
    assert_missing_fundamental(tape, 139)


@pytest.mark.parametrize(
    ("year", "days", "valid"),
    [
        (2021, 364, True),
        (2021, 365, True),
        (2020, 366, True),
        (2021, 371, True),
        (2021, 90, False),
        (2020, 365, False),
        (2021, 366, False),
    ],
)
def test_full_fiscal_year_boundaries(sample, year, days, valid):
    start = date(year, 1, 1)
    facts = tuple(
        replace(
            f,
            period_start=start if f.metric == "net_income" else None,
            period_end=start + timedelta(days=days - 1),
            fiscal_year=year,
        )
        for f in sample.facts
        if f.issuer_id == "IS03"
    )
    tape = Tape(replace(sample, facts=facts))
    day = tape.days[139]
    assert tape.fundamental("IS03", day, tape.cutoffs[day]) == (Q(21, 103) if valid else None)


def test_default_weekly_pools_use_matching_filings():
    data = synthetic()
    tape = Tape(data)
    weeks = [i for i in tape.weeks if 2020 <= tape.days[i].year <= 2024]
    assert len(weeks) == 261
    corrections = 0
    for i in weeks:
        frame = tape.frame(i)
        pool = select(tape, i).pool
        assert "S00" in pool
        for sid, factors in pool.items():
            # 从生成器原始行独立选版，避免用被测配对逻辑验证自身。
            visible = [
                f
                for f in data.facts
                if f.issuer_id == frame.listings[sid].issuer_id
                and f.period_end <= tape.days[i]
                and f.fiscal_period == "FY"
                and max(f.published_at, f.available_at) <= frame.cutoff
            ]
            income, assets = (
                max(
                    (f for f in visible if f.metric == metric),
                    key=lambda f: (f.period_end, f.revision_no),
                )
                for metric in ("net_income", "assets")
            )
            assert assets == replace(income, metric="assets", period_start=None, value=assets.value)
            assert income.form_type == ("10-K" if income.revision_no == 1 else "10-K/A")
            assert income.consolidation_scope == "consolidated" and assets.value > 0
            assert factors.fundamental == Q(income.value) / Q(assets.value)
            if sid == "S00" and income.revision_no == 2:
                corrections += 1
    assert corrections == 197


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
