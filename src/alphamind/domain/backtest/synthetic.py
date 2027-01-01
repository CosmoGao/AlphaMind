"""独立的虚构市场。工作日和价格均为测试序列，不代表交易所或历史行情。"""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from typing import Any

from .contracts import ZERO, Action, Bar, Fact, Fee, Industry, Inputs, Listing, Session


def version(at: datetime, source: str = "synthetic-v1") -> dict[str, Any]:
    return {"published_at": at, "available_at": at, "source_version": source}


def synthetic(
    *,
    start: date = date(2019, 1, 1),
    end: date = date(2025, 2, 25),
    size: int = 32,
    missing_liquidation: bool = False,
) -> Inputs:
    """可缩短的多年度样本，含早收、换费表、停复牌、除权、退市和未来更正。"""
    known = version(datetime(2018, 1, 1, tzinfo=UTC))
    sessions = []
    transition = date(2024, 5, 28)
    day = start
    while day <= end:
        if day.weekday() < 5:
            sessions.append(
                Session(
                    day,
                    "half" if (day.month, day.day) == (7, 3) else "regular",
                    2 if day < transition else 1,
                    **known,
                )
            )
        day += timedelta(days=1)
    fees = []
    for side in ("buy", "sell"):
        for effective, until, delay in [(date(2019, 1, 1), transition, 2), (transition, None, 1)]:
            fees.append(
                Fee(
                    "US",
                    "USD",
                    side,
                    effective,
                    until,
                    D("0.0002"),
                    D("0.001"),
                    D(2),
                    ZERO,
                    ZERO,
                    D("0.0001"),
                    D(5),
                    delay,
                    0,
                    "synthetic-fee",
                    **version(datetime(2018, 1, 1, tzinfo=UTC), f"synthetic-fee-{delay}"),
                )
            )
    listings = []
    industries = []
    facts = []
    bars = []
    actions = []
    event = next((i for i, r in enumerate(sessions) if r.day >= date(2023, 4, 3)), 160)
    for k in range(size):
        s = f"S{k:02d}"
        issuer = "I" + s
        original = Listing(
            s, issuer, start, "active", "NYSE", 1, start, "common_stock", True, **known
        )
        listings.append(original)
        sector = Industry(s, start, str(10 + k % 5), "SYN-v1", **known)
        industries.append(sector)
        if len(sessions) > event + 36:
            ex = sessions[event].day
            if k == 0:
                actions.append(
                    Action(s, "cash", ex, ex, sessions[event + 4].day, amount=D("0.5"), **known)
                )
            if k == 1:
                actions.append(Action(s, "split", ex, ex, ex, ratio=D(2), **known))
            if k == 2:
                listings.extend(
                    [
                        replace(original, effective_date=ex, state="suspended"),
                        replace(original, effective_date=sessions[event + 8].day),
                    ]
                )
            if k == 3:
                industries.append(replace(sector, effective_date=ex, sector_code="10"))
            if k == 4:
                listings.append(
                    replace(
                        original,
                        effective_date=sessions[event + 12].day,
                        state="delisted",
                        settlement_amount=None if missing_liquidation else D(39),
                        settlement_date=sessions[event + 16].day,
                    )
                )
        for year in range(start.year - 1, end.year):
            disclosed = datetime(year + 1, 2, 15, 13, tzinfo=UTC)
            income = Fact(
                issuer,
                "net_income",
                date(year, 1, 1),
                date(year, 12, 31),
                D((k * 7 + year) % 31 - 6),
                "USD",
                "FY",
                "consolidated",
                source_key="synthetic",
                fiscal_year=year,
                form_type="10-K",
                **version(disclosed),
            )
            filings = [income]
            if k == 0:
                filings.append(
                    replace(
                        income,
                        revision_no=2,
                        source_version="revision-2",
                        form_type="10-K/A",
                        available_at=disclosed + timedelta(days=90),
                        value=D(-9),
                    )
                )
            for filing in filings:
                facts.append(filing)
                facts.append(replace(filing, metric="assets", period_start=None, value=D(100 + k)))
        for j, session in enumerate(sessions):
            if len(sessions) > event + 36 and (
                (k == 2 and event <= j < event + 8) or (k == 4 and j >= event + 12)
            ):
                continue
            unit = 200 if k == 1 and j >= event and len(sessions) > event + 36 else 100
            level = 4000 + k * 33 + j // 3 + abs((j * (1 + k % 7) + 47 * k) % 800 - 400)
            closing = D(level) / unit
            opening = D(level + ((k + j) % 9 - 4)) / unit
            bar = Bar(
                s,
                session.day,
                opening,
                closing,
                1_500_000 - k * 30000,
                None if k == 5 and j % 17 == 0 else True,
                halted_at_open=k == 6 and j % 19 == 0,
                limit_up_open=k == 7 and j % 23 == 0,
                limit_down_open=k == 8 and j % 29 == 0,
                **version(session.instant("US") + timedelta(minutes=5)),
            )
            bars.append(bar)
            if k == 1 and j == 135:
                bars.append(
                    replace(
                        bar,
                        revision_no=2,
                        source_version="revision-2",
                        close=closing + D(1),
                        available_at=bar.available_at + timedelta(days=10),
                    )
                )
    return Inputs(
        "US",
        tuple(sessions),
        tuple(listings),
        tuple(industries),
        tuple(bars),
        tuple(facts),
        tuple(actions),
        tuple(fees),
        ("synthetic:generator-v1",),
    )
