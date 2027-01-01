"""先冻结研究版本，再按需独立追加模型选择的解读。"""

from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session, defer

from alphamind.db.models import InvocationLog, ResearchCard, ResearchExplanation
from alphamind.domain.history.query import read_snapshot
from alphamind.domain.history.store import Row
from alphamind.domain.pit import SnapshotConflict
from alphamind.llm import service as gateway
from alphamind.llm.contracts import Task
from alphamind.llm.router import resolve

from .metrics import VERSION, calculate

type Section = Literal["industry", "fundamentals", "stock"]
TASKS: dict[Section, Task] = {
    "industry": "industry_analysis",
    "fundamentals": "filing_extraction",
    "stock": "stock_analysis",
}
RETRYABLE = {"rate_limited", "timeout", "unavailable", "unconfigured"}
CONTEXT = ("trade_date", "local_cutoff", "cutoff", "timezone", "currency", "snapshot_digest")


def _subject(db: Session, snapshot_id: int, security_id: str) -> tuple[Row, Row]:
    view = read_snapshot(db, snapshot_id)
    for item in view["items"]:
        if item["security_id"] == security_id:
            return view, item
    raise SnapshotConflict("unknown_security", "该证券不在冻结股票池中，请核对快照。")


def _scope(view: Row, item: Row) -> dict[str, str]:
    return {
        "market": view["market"],
        "data_class": view["data_class"],
        "security_id": item["security_id"],
        "issuer_id": item["issuer_id"],
    }


def _load(db: Session, card_id: int) -> ResearchCard:
    card = db.get(ResearchCard, card_id)
    if not card:
        raise SnapshotConflict("unknown_card", "未找到研究卡，请核对版本编号。")
    return card


def _summary(card: ResearchCard) -> Row:
    return {
        "id": card.id,
        "snapshot_id": card.snapshot_id,
        "version": card.version,
        "supersedes_id": card.supersedes_id,
        "research_version": card.research_version,
        "created_at": card.created_at.isoformat(),
        "market": card.market,
        "data_class": card.data_class,
        "security_id": card.security_id,
        "issuer_id": card.issuer_id,
        "result_digest": card.result_digest,
    }


def versions(db: Session, snapshot_id: int, security_id: str) -> list[Row]:
    """这是版本目录，不参与数值计算。可对照同市场及分级内同一证券的不同日期。"""
    view, item = _subject(db, snapshot_id, security_id)
    query = (
        select(
            ResearchCard,
            ResearchCard.document["trade_date"].as_string(),
            ResearchCard.document["local_cutoff"].as_string(),
        )
        .options(defer(ResearchCard.document))
        .filter_by(**_scope(view, item))
    )
    return [
        dict(_summary(card), trade_date=day, local_cutoff=cutoff)
        for card, day, cutoff in db.execute(query.order_by(ResearchCard.version.desc()))
    ]


def generate(db: Session, snapshot_id: int, security_id: str) -> Row:
    view, item = _subject(db, snapshot_id, security_id)
    scope = _scope(view, item)
    document = calculate(view, item)
    document.update(
        {key: view[key] for key in CONTEXT},
        ticker=item["ticker"],
        gaps=item["gaps"],
        snapshot_gaps=view["gaps"],
    )
    # 锁只覆盖同一主体的链尾追加，数值计算及模型调用均在锁外。
    db.execute(
        text("SELECT pg_advisory_xact_lock(1004,hashtext(:scope))"),
        {"scope": "/".join(scope.values())},
    )
    previous = db.scalar(
        select(ResearchCard)
        .options(defer(ResearchCard.document))
        .filter_by(**scope)
        .order_by(ResearchCard.version.desc())
        .limit(1)
    )
    card = ResearchCard(
        **scope,
        snapshot_id=snapshot_id,
        version=previous.version + 1 if previous else 1,
        supersedes_id=previous.id if previous else None,
        research_version=VERSION,
        result_digest=document.pop("result_digest"),
        document=document,
        created_at=datetime.now(UTC),
    )
    db.add(card)
    db.flush()
    return read(db, card.id)


def read(db: Session, card_id: int) -> Row:
    card = _load(db, card_id)
    notes = []
    query = (
        select(ResearchExplanation, InvocationLog)
        .outerjoin(InvocationLog)
        .where(ResearchExplanation.card_id == card_id)
        .order_by(ResearchExplanation.id)
    )
    for entry, log in db.execute(query):
        notes.append(
            {
                "section": entry.section,
                "attempt": entry.attempt,
                "status": entry.status,
                "generated_at": entry.generated_at.isoformat(),
                "explanation": entry.explanation,
                "metric_code": entry.metric_code,
                "invocation_id": entry.invocation_id,
                "retryable": entry.status in RETRYABLE,
                "route": None
                if not log
                else {
                    "task": log.task_type,
                    "runtime": log.runtime_key_snapshot,
                    "runtime_type": log.runtime_type_snapshot,
                    "model": log.resolved_model_id,
                    "runtime_version": log.runtime_config_version,
                    "route_version": log.route_config_version,
                    "retry_of": log.retry_of_invocation_id,
                    "input_digest": log.input_digest,
                },
            }
        )
    return {
        **_summary(card),
        **card.document,
        "explanations": notes,
        "signal": None,
        "signal_emitted": False,
    }


def _choices(card: ResearchCard, section: Section) -> tuple[str, dict[str, Row]]:
    """模型只能选已有证据支持的解读，不允许自由文本成为历史事实。"""
    block = card.document["sections"][section]
    choices = {}
    for metric in block["metrics"]:
        code = metric["code"]
        if not metric["record_ids"] or code in ("members", "sector", "pe"):
            continue
        value = metric["value"]
        detail = (
            metric["gap"] if value is None else f"{value} {metric['unit']}。{metric['formula']}"
        )
        caveat = block["counter"] if value is not None else block["invalid_if"]
        choices[code] = {
            "text": f"{metric['label']} · {detail}。{caveat}",
            "evidence": metric["record_ids"][:8],
        }
    lines = [
        "研究卡选读。根据合成快照选择最需要复核的一项，只返回该行首个英文标识，不加其他内容。",
        f"{card.result_digest} · {section}",
    ]
    lines.extend(f"{key} {c['text']} 证据示例 {c['evidence']}" for key, c in choices.items())
    return "\n".join(lines), choices


def explain(
    db: Session, card_id: int, section: Section, request_id: UUID, previous_attempt: int
) -> Row:
    card = _load(db, card_id)
    if card.data_class != "synthetic":
        raise SnapshotConflict("local_only", "授权实源仅限本地计算，未获外发许可。")
    if not db.scalar(
        text("SELECT pg_try_advisory_xact_lock(1004,hashtext(:key))"),
        {"key": f"explain/{card_id}/{section}"},
    ):
        raise SnapshotConflict("busy", "解读正在生成，请稍后回读。")
    prior = db.scalar(
        select(ResearchExplanation)
        .filter_by(card_id=card_id, section=section)
        .order_by(ResearchExplanation.attempt.desc())
        .limit(1)
    )
    if previous_attempt != (prior.attempt if prior else 0) or (
        prior and prior.status not in RETRYABLE
    ):
        raise SnapshotConflict("attempt_conflict", "该版本已处理，请回读最新解读或重做研究卡。")
    evidence, choices = _choices(card, section)
    task = TASKS[section]
    invocation_id = None
    choice = None
    try:
        resolve(db, task)
    except ValueError:
        status = "unconfigured"
    else:
        # 暂时撤销默认配置不会切断上一次真实调用的失败链。
        retry_of = db.scalar(
            select(ResearchExplanation.invocation_id)
            .filter_by(card_id=card_id, section=section)
            .where(ResearchExplanation.invocation_id.is_not(None))
            .order_by(ResearchExplanation.attempt.desc())
            .limit(1)
        )
        result = gateway.invoke(
            db,
            task,
            snapshot_id=card.snapshot_id,
            request_id=request_id,
            evidence=evidence,
            retry_of=retry_of,
        )
        invocation_id = result.invocation_id
        status = result.status
        if status == "succeeded":
            if result.output in choices:
                choice = result.output
            else:
                status = "unsupported_output"
    db.add(
        ResearchExplanation(
            card_id=card_id,
            section=section,
            attempt=previous_attempt + 1,
            invocation_id=invocation_id,
            status=status,
            metric_code=choice,
            explanation=choices[choice]["text"] if choice else None,
            generated_at=datetime.now(UTC),
        )
    )
    db.flush()
    return read(db, card_id)
