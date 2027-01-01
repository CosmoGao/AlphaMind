"""消费已校验的 history-v1 冻结回读值与独立 fee-v1，完全不查询当前库存。"""

import re
from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from alphamind.sources.contracts import CURRENCIES, instant

from .contracts import ZERO, Action, Bar, Fact, Fee, Industry, Inputs, Listing, Session, Version

type Row = Mapping[str, Any]


def _time(value: str) -> datetime | date:
    return date.fromisoformat(value) if len(value) == 10 else instant(value)


def _date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _version(row: Row) -> dict[str, Any]:
    return {
        "source_version": row["source_version"],
        "revision_no": row.get("revision_no", 1),
        "published_at": _time(row["published_at"]),
        "available_at": _time(row["available_at"]),
    }


def _days(value: object) -> int:
    # 冻结费表传 1–5 位十进制字符串，兼容已规范化的整数，拒收布尔与浮点。
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,5}", value):
        return int(value)
    if type(value) is int and 0 <= value <= 99999:
        return value
    raise ValueError("missing_settlement")


def fee_v1(row: Row) -> Fee:
    fields = (
        "commission_rate",
        "commission_per_share",
        "min_commission",
        "fixed_fee",
        "stamp_duty_rate",
        "exchange_regulatory_rate",
        "slippage_bps",
    )
    if row.get("schema_version") != "fee-v1" or any(
        not isinstance(row.get(k), str) for k in fields
    ):
        raise ValueError("invalid_fee")
    amounts: dict[str, Any] = {k: Decimal(row[k]) for k in fields}
    if not all(n.is_finite() and n >= 0 for n in amounts.values()):
        raise ValueError("invalid_fee")
    return Fee(
        market=row["market"],
        currency=row["currency"],
        side=row["side"],
        effective_date=date.fromisoformat(row["effective_date"]),
        valid_until=_date(row["valid_until"]),
        settlement_days=_days(row.get("settlement_days")),
        sellable_after_days=_days(row.get("sellable_after_days")),
        evidence_id=row["evidence_id"],
        **amounts,
        **_version(row),
    )


def _convert(r: Row, currency: str, v: dict[str, Any]) -> Version | None:
    kind = r["kind"]
    if kind == "fact":
        if r["metric_code"] not in ("net_income", "assets"):
            return None
        return Fact(
            r["issuer_id"],
            r["metric_code"],
            _date(r["period_start"]),
            date.fromisoformat(r["period_end"]),
            Decimal(r["value"]),
            r["currency"],
            r.get("fiscal_period"),
            r.get("consolidation_scope"),
            **v,
        )
    if r.get("currency") not in (None, currency):
        raise ValueError("market_mismatch")
    if kind == "daily":
        if r["adjustment"] != "raw":
            raise ValueError("adjusted_bar")
        return Bar(
            r["security_id"],
            date.fromisoformat(r["trade_date"]),
            Decimal(r["open"]),
            Decimal(r["close"]),
            r["volume"],
            r.get("open_tradable"),
            r.get("halted_at_open") is True,
            r.get("limit_up_open") is True,
            r.get("limit_down_open") is True,
            **v,
        )
    effective = date.fromisoformat(r["effective_date"])
    if kind == "calendar":
        return Session(effective, r["session"], r.get("settlement_days"), **v)
    s = r["security_id"]
    if kind == "listing":
        amount = r.get("settlement_amount")
        if amount is not None and r.get("settlement_currency") != currency:
            raise ValueError("settlement_currency")
        return Listing(
            s,
            r["issuer_id"],
            effective,
            r["state"],
            r["exchange"],
            r["lot_size"],
            _date(r.get("listing_date")),
            r.get("security_type"),
            r.get("is_primary_listing"),
            Decimal(amount) if amount is not None else None,
            _date(r.get("settlement_date")),
            **v,
        )
    if kind == "industry":
        sector = r.get("sector_code") or (r.get("industry_code") or "")[:2]
        return Industry(
            s,
            effective,
            sector if r.get("industry") else None,
            r["taxonomy"],
            _date(r.get("valid_until")),
            **v,
        )
    if kind == "action":
        return Action(
            s,
            r["action_id"],
            effective,
            date.fromisoformat(r["ex_date"]),
            date.fromisoformat(r["payment_date"]),
            Decimal(r.get("ratio") or "1"),
            Decimal(r["amount"]) if r.get("amount") is not None else ZERO,
            **v,
        )
    raise ValueError("unknown_record")


def _rows(view: Row) -> Iterable[Row]:
    yield from view["sessions"]
    yield from view["delisted"]
    for item in view["items"]:
        for k in ("listing_history", "bars", "actions", "facts"):
            yield from item[k]
        if item["industry"]:
            yield item["industry"]


def from_history(
    snapshots: Iterable[Row], fees: Iterable[Row], *, audit: Row | None = None
) -> Inputs:
    """按交易日升序传入 read_snapshot 返回值。实源须由调用方传入同批覆盖审计。"""
    seen: set[str] = set()
    refs = []
    batches: set[str] = set()
    records = []
    market = None
    dataset = None
    previous = None
    last_day = date.min
    days = set()
    gaps: list[tuple[date, str]] = []
    for view in snapshots:
        market = market or view["market"]
        dataset = dataset or view["data_class"]
        if (
            view["version"] != "history-v1"
            or view["market"] != market
            or view["data_class"] != dataset
            or view["adjustment"] != "raw"
            or view["volume_unit"] != "shares"
            or view["currency"] != CURRENCIES[market]
        ):
            raise ValueError("snapshot_mismatch")
        cutoff = instant(view["cutoff"])
        day = date.fromisoformat(view["trade_date"])
        if previous and (cutoff <= previous or day <= last_day):
            raise ValueError("unordered_snapshot")
        session = view["calendar"]
        today = [r for r in view["sessions"] if r["effective_date"] == view["trade_date"]]
        if (
            not session
            or session["effective_date"] != view["trade_date"]
            or len(today) != 1
            or today[0]["record_hash"] != session["record_hash"]
            or today[0]["session"] != session["session"]
            or session["session"] not in ("regular", "half")
            or Session(
                day, session["session"], session.get("settlement_days"), **_version(session)
            ).cutoff(market)
            != cutoff
        ):
            raise ValueError("snapshot_cutoff_mismatch")
        # 已过期的行业在 M1 截面中仅返回缺口，不能从前一天的版本链恢复它。
        gaps.extend(
            (day, item["security_id"]) for item in view["items"] if item["industry"] is None
        )
        days.add(day)
        refs.append(f"{view.get('id', '')}:{view['snapshot_digest']}")
        batches.update(
            f"{b['source_key']}:{b['batch_id']}:{b['grant_id']}" for b in view["batches"]
        )
        for row in _rows(view):
            if row["record_hash"] in seen:
                continue
            seen.add(row["record_hash"])
            if row["market"] != market:
                raise ValueError("market_mismatch")
            v = _version(row)
            for key in ("published_at", "available_at"):
                if isinstance(v[key], datetime) and v[key] > cutoff:
                    raise ValueError("lookahead")
            # 包括日历在内，首次出现的版本最早只能用于上一冻结点之后。
            if previous:
                available = v["available_at"]
                v["available_at"] = (
                    max(available, previous + timedelta(microseconds=1))
                    if isinstance(available, datetime)
                    else max(available, last_day)
                )
            if converted := _convert(row, view["currency"], v):
                records.append(converted)
        last_day = day
        previous = cutoff
    if not market or dataset not in ("verified_real", "synthetic"):
        raise ValueError("missing_snapshot")
    calendar = tuple(r for r in records if isinstance(r, Session))
    if dataset == "verified_real":
        if (
            not audit
            or audit.get("eligible_for_real_experiment") is not True
            or audit.get("blocking_reasons") != []
            or not batches
            or not all(b.startswith("local-") for b in batches)
            or audit.get("data_class", "verified_real") != "verified_real"
            or audit.get("market", market) != market
        ):
            raise ValueError("real_experiment_blocked")
        if any(r.session != "closed" and r.day not in days for r in calendar):
            raise ValueError("missing_snapshot")
    return Inputs(
        market,
        calendar,
        tuple(r for r in records if isinstance(r, Listing)),
        tuple(r for r in records if isinstance(r, Industry)),
        tuple(r for r in records if isinstance(r, Bar)),
        tuple(r for r in records if isinstance(r, Fact)),
        tuple(r for r in records if isinstance(r, Action)),
        tuple(fee_v1(r) for r in fees),
        tuple(sorted(batches)),
        tuple(refs),
        dataset,
        dataset == "verified_real",
        () if dataset == "verified_real" else ("no_verified_real_batches",),
        industry_gaps=tuple(gaps),
    )
