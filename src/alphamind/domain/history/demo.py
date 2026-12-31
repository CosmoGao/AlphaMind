"""只用内置合成输入复现退市、停复牌、改名、行业变动与更正。"""

from typing import Any, Literal

from sqlalchemy.orm import Session

from alphamind.sources.contracts import CURRENCIES, ZONES, Daily, Fact, Market
from alphamind.sources.files import synthetic_batch

from .contracts import Access, Envelope, Feed, ReferenceKind
from .store import append_batch, lock, validate_market

MARKETS: tuple[Market, ...] = ("US", "HK", "CN_A")
DAYS = ("2024-03-13", "2024-03-14", "2024-03-15", "2024-03-18")
type Phase = Literal["initial", "later"]


def _access(market: Market, kind: Feed) -> Access:
    return Access(
        market=market,
        kind=kind,
        source_key="synthetic",
        data_class="synthetic",
        evidence_id="built-in",
        can_validate=True,
        can_retain=True,
        can_derive=True,
        can_display=True,
    )


def references(market: Market) -> dict[ReferenceKind, list[dict[str, Any]]]:
    main = {"issuer_id": "SYN-ISSUER", "security_id": f"SYN-LISTING-{market}"}
    old = {"issuer_id": "SYN-OLD", "security_id": f"SYN-OLD-{market}"}
    peer = {"issuer_id": "SYN-PEER", "security_id": f"SYN-PEER-{market}"}
    common = {
        "source_version": "v1",
        "revision_no": 1,
        "supersedes": None,
        "evidence_id": "synthetic-event",
        "published_at": "2024-03-01T00:00:00Z",
        "available_at": "2024-03-01T00:15:00Z",
        "collected_at": "2024-03-01T01:00:00Z",
    }
    listed = dict(
        **common,
        lot_size={"US": 1, "CN_A": 100, "HK": 200}[market],
        currency=CURRENCIES[market],
        exchange=f"TEST-{market}",
    )
    sector = dict(**common, taxonomy="SYN-v1")
    return {
        "calendar": [dict(**common, effective_date=d, session="regular") for d in DAYS]
        + [dict(**common, effective_date="2024-03-16", session="closed")],
        "listing": [
            dict(**listed, **main, effective_date=DAYS[0], ticker="FORMER", state="active"),
            dict(**listed, **main, effective_date=DAYS[1], ticker=f"SYN-{market}", state="active"),
            dict(**listed, **old, effective_date=DAYS[0], ticker="OLD", state="active"),
            dict(**listed, **old, effective_date=DAYS[2], ticker="OLD", state="suspended"),
            dict(
                **listed,
                **old,
                effective_date=DAYS[3],
                ticker="OLD",
                state="delisted",
                last_trade_date=DAYS[1],
            ),
            dict(**listed, **peer, effective_date=DAYS[0], ticker="PEER", state="suspended"),
            dict(**listed, **peer, effective_date=DAYS[2], ticker="PEER", state="active"),
        ],
        "industry": [
            dict(**sector, **main, effective_date=DAYS[0], industry="材料"),
            dict(**sector, **main, effective_date=DAYS[2], industry="制造"),
            dict(**sector, **peer, effective_date=DAYS[0], industry="制造"),
        ],
        "action": [
            dict(
                **common,
                **main,
                action_type="dividend",
                action_id="dist",
                effective_date=DAYS[1],
                ex_date=DAYS[1],
                record_date=DAYS[2],
                payment_date=DAYS[3],
                amount="0.05",
                currency=CURRENCIES[market],
            ),
            dict(
                **common,
                **main,
                action_type="split",
                action_id="divide",
                effective_date=DAYS[2],
                ex_date=DAYS[2],
                record_date=DAYS[2],
                payment_date=DAYS[3],
                ratio="2",
            ),
        ],
    }


def seed_history(db: Session, phase: Phase = "initial") -> dict[str, int]:
    totals = {"inserted": 0, "duplicates": 0}

    def add(counts: dict[str, int]) -> None:
        for key, value in counts.items():
            totals[key] += value

    with db.begin_nested():
        lock(db)
        for market in MARKETS:
            for kind, rows in references(market).items():
                grant = _access(market, kind)
                envelope = Envelope(
                    schema_version="v1",
                    kind=kind,
                    source_key="synthetic",
                    market=market,
                    timezone=ZONES[market],
                    layout="standard",
                    row_count=len(rows),
                    records=rows,
                )
                add(append_batch(db, grant, "synthetic", "standard", envelope.normalize(grant)))
            daily = synthetic_batch(market, "daily").records
            facts = synthetic_batch(market, "fact").records
            n = 1 if phase == "initial" else 2
            bars = list(daily[:n])
            reports = list(facts[:n])
            original = daily[0].model_dump(mode="json", exclude={"record_hash"})
            for i, day in enumerate(DAYS[:2]):
                bars.append(
                    Daily.model_validate(
                        {
                            **original,
                            "trade_date": day,
                            "close": str(i + 1),
                            "source_symbol": "FORMER" if i == 0 else f"SYN-{market}",
                            "published_at": day + "T21:00:00Z",
                            "available_at": day + "T21:30:00Z",
                        }
                    )
                )
            bars.append(
                Daily.model_validate(
                    {
                        **original,
                        "issuer_id": "SYN-PEER",
                        "security_id": f"SYN-PEER-{market}",
                        "source_symbol": "PEER",
                        "close": "2.1",
                    }
                )
            )
            report = facts[0].model_dump(mode="json", exclude={"record_hash"})
            reports.append(
                Fact.model_validate(
                    {
                        **report,
                        "issuer_id": "SYN-PEER",
                        "source_symbol": "PEER",
                        "value": "82",
                    }
                )
            )
            for metric, amount in (
                ("net_income", "12"),
                ("operating_cash_flow", "9"),
                ("assets", "140"),
                ("liabilities", "60"),
            ):
                reports.append(
                    Fact.model_validate(
                        {
                            **report,
                            "metric_code": metric,
                            "value": amount,
                            "period_start": None
                            if metric in ("assets", "liabilities")
                            else report["period_start"],
                        }
                    )
                )
            add(append_batch(db, _access(market, "daily"), "synthetic", "standard", bars))
            add(append_batch(db, _access(market, "fact"), "synthetic", "standard", reports))
            validate_market(db, "synthetic", market)
    return totals
