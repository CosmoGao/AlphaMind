"""一个市场的一次冻结实验。八本账只共享只读截面与行情。"""

import hashlib
import json
import os
import re
import subprocess
from collections import Counter
from dataclasses import fields, is_dataclass
from datetime import date
from decimal import Context, Decimal, localcontext
from fractions import Fraction
from pathlib import Path
from typing import Any

from alphamind.sources.contracts import CURRENCIES, ZONES, canonical_decimal

from .attribution import reconcile
from .contracts import GROUPS, INITIAL, VERSION, ZERO, Inputs
from .evaluation import YEARS, labels, metrics, verdicts
from .ledger import Book, prices
from .ranking import NAME_CAP, SECTOR_CAP, TURNOVER_CAP, Decision, select
from .tape import Tape


def _encode(value: Any) -> Any:
    if isinstance(value, Decimal):
        return canonical_decimal(value)
    if isinstance(value, Fraction):
        return str(value)
    if isinstance(value, date):
        return value.isoformat()
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: getattr(value, f.name) for f in fields(value)}
    raise TypeError("unsupported_value")


def canonical(value: Any) -> str:
    return json.dumps(
        value,
        default=_encode,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def provenance() -> dict[str, str | None]:
    package = Path(__file__).resolve().parent
    root = package.parents[3]
    lock = root / "uv.lock"
    commit = None
    if (root / ".git").exists():
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    elif re.fullmatch(r"[0-9a-f]{40}", os.getenv("ALPHAMIND_BUILD_COMMIT", "")):
        commit = os.environ["ALPHAMIND_BUILD_COMMIT"]
        lock = Path("uv.lock")
    return {
        "commit": commit,
        "lock_digest": hashlib.sha256(lock.read_bytes()).hexdigest() if lock.is_file() else None,
        "package_digest": digest(
            {p.name: p.read_text(encoding="utf8") for p in package.glob("*.py")}
        ),
    }


def _run(tape: Tape) -> dict[str, Any]:
    data = tape.data
    config = {
        "version": VERSION,
        "market": data.market,
        "currency": CURRENCIES[data.market],
        "timezone": ZONES[data.market],
        "model_enabled": False,
        "initial_cash": INITIAL,
        "name_cap": NAME_CAP,
        "sector_cap": SECTOR_CAP,
        "turnover_cap": TURNOVER_CAP,
        "groups": GROUPS,
        "costs": [1, 2],
        "oos_years": YEARS,
        "warmup": 2019,
        "process_years": [2020, 2021],
        "horizon": 40,
        "fee_schema": "fee-v1",
    }
    fingerprint = digest(data)
    books = {(g, m): Book(g, m) for m in (1, 2) for g in GROUPS}
    gaps: set[str] = set()
    decisions = []
    pending: dict[int, tuple[dict[str, Any], Decision]] = {}
    counts: Counter[str] = Counter()
    previous: dict[str, Decimal] = {}
    previous_sectors: dict[str, str] = {}
    pool: dict[str, str] = {}
    weeks = set(tape.weeks)
    for i, day in enumerate(tape.days):
        frame = tape.frame(i)
        if i >= 40 and i - 40 in pending:
            record, d = pending.pop(i - 40)
            result = labels(tape, d)
            record["labels"] = result
            counts.update(result["counts"])
            if result["counts"]["missing_liquidation"]:
                gaps.add("missing_liquidation")
        if day.year > YEARS[-1]:
            continue
        px = prices(tape, i, previous, pool)
        if day.year >= 2020:
            gaps.update(px.gaps)
            performances = {
                key: b.step(tape, i, px, previous, previous_sectors) for key, b in books.items()
            }
            for key, book in books.items():
                gaps.update(
                    "missing_liquidation:" + sid
                    for (sid, _), claim in book.claims.items()
                    if claim.due is None
                )
                attribution = reconcile(
                    performances[key], performances[GROUPS[0], book.mult], px.overnight, px.intraday
                )
                book.daily[-1]["attribution"] = attribution
                if abs(attribution["residual"]) > Decimal("1e-30"):
                    gaps.add("attribution_mismatch")
            if i in weeks:
                d = select(tape, i)
                pool = {s: f.sector for s, f in d.pool.items()}
                n = len(pool) + len(d.excluded)
                record = {
                    "day": day,
                    "cutoff": frame.cutoff,
                    "pool": d.pool,
                    "exclusions": d.excluded,
                    "excluded_fraction": Fraction(len(d.excluded), n) if n else None,
                    "rankings": {g: list(scores.items()) for g, scores in d.scores.items()},
                }
                decisions.append(record)
                pending[i] = (record, d)
                for book in books.values():
                    book.plan(tape, d, px.closing)
        previous = px.closing
        previous_sectors = frame.sectors
    for record, d in pending.values():
        result = labels(tape, d)
        record["labels"] = result
        counts.update(result["counts"])
    stats = {key: metrics([(r["day"], r["nav"]) for r in b.daily]) for key, b in books.items()}
    runs: list[dict[str, Any]] = []
    for key, b in books.items():
        base = stats[GROUPS[0], b.mult]
        attribution = {
            k: sum((row["attribution"][k] for row in b.daily), ZERO)
            for k in ("allocation", "selection", "fee_difference", "net_excess", "residual")
        }
        runs.append(
            {
                "group": b.group,
                "cost_multiplier": b.mult,
                "input_digest": fingerprint,
                "daily": b.daily,
                "weekly": b.weekly,
                "orders": b.orders,
                "oos": stats[key],
                "annual_excess": stats[key].annualized - base.annualized,
                "unfilled_rate": b.unfilled / b.requested if b.requested else None,
                "mean_turnover": sum((w["turnover"] for w in b.weekly), Fraction()) / len(b.weekly)
                if b.weekly
                else None,
                "cumulative_attribution": attribution,
            }
        )
    if not set(range(2019, 2025)) <= {d.year for d in tape.days} or tape.days[-1] < date(
        2024, 12, 27
    ):
        gaps.add("incomplete_window")
    if not decisions or not counts["scored"]:
        gaps.add("no_scored_samples")
    verdict = verdicts(stats, gaps, {r["input_digest"] for r in runs})
    manifest = {
        "config": config,
        "config_hash": digest(config),
        "input_digest": fingerprint,
        "batches": data.batches,
        "snapshots": data.snapshots,
        "data_class": data.data_class,
        "calendar_digest": digest(data.calendar),
        "calendar_versions": sorted({r.source_version for r in data.calendar}),
        "calendar_plans": data.calendar_plans,
        "calendar_plans_digest": digest(data.calendar_plans),
        "fee_digest": digest(data.fees),
        "fees": data.fees,
        "industry_digest": digest(data.industries),
        "industry_versions": sorted({r.taxonomy for r in data.industries}),
        **provenance(),
    }
    return {
        "experiment_id": digest(manifest),
        **manifest,
        "notice": "仅合成验证，非真实历史业绩" if data.data_class == "synthetic" else "历史模拟",
        "eligible_for_real_experiment": data.data_class == "verified_real"
        and data.eligible_for_real_experiment,
        "blocking_reasons": data.blocking_reasons,
        "sample": {
            "start": tape.days[0],
            "end": tape.days[-1],
            "sessions": len(tape.days),
            "securities": tape.ids,
            "bars": len(data.bars),
            "weeks": len(decisions),
        },
        "label_counts": dict(counts),
        "label_note": "重叠标签不作为独立样本",
        "decisions": decisions,
        "runs": runs,
        "verdict": verdict,
    }


def run(data: Inputs) -> dict[str, Any]:
    """返回可直接持久化的 JSON 值，与调用者 Decimal 上下文和模型状态隔离。"""
    with localcontext(Context(prec=50)):
        encoded = canonical(_run(Tape(data)))
        result: dict[str, Any] = json.loads(encoded)
        result["result_digest"] = hashlib.sha256(encoded.encode()).hexdigest()
        return result
