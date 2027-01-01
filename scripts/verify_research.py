"""只在一次性验收卷上执行。旧库升级后按六份冻结清单生成，保卷重建后逐项核对。"""

import sys
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphamind.config import engine
from alphamind.db.models import HistorySnapshot, ModelRuntime, ResearchCard
from alphamind.domain.history.query import read_snapshot
from alphamind.domain.research import service
from alphamind.domain.research.metrics import calculate
from alphamind.llm.router import resolve

with Session(engine()) as db, db.begin():
    snapshots = db.scalars(select(HistorySnapshot.snapshot_id).order_by(HistorySnapshot.id)).all()
    assert len(snapshots) == 6
    if sys.argv[1] == "write":
        for snapshot in snapshots:
            view = read_snapshot(db, snapshot)
            service.generate(db, snapshot, "SYN-LISTING-" + view["market"])
    ids = db.scalars(select(ResearchCard.id).order_by(ResearchCard.id)).all()
    assert len(ids) == 6
    if sys.argv[1] == "write":
        assert resolve(db, "industry_analysis").runtime.runtime_type == "mock_local"
        service.explain(db, ids[0], "industry", uuid4(), 0)
    with db.begin_nested() as check:
        for model in db.scalars(select(ModelRuntime)):
            model.is_enabled = False
        db.flush()
        for index, card_id in enumerate(ids):
            card = service.read(db, card_id)
            assert card["snapshot_id"] == snapshots[index]
            assert card["version"] == 1 + index // 3
            assert card["supersedes_id"] == (None if index < 3 else ids[index - 3])
            assert card["signal"] is None and not card["signal_emitted"]
            if index == 0:
                (note,) = card["explanations"]
                assert note["status"] == "succeeded" and note["invocation_id"]
                assert note["route"]["runtime"] == "mock-runtime-a" and note["metric_code"]
                print("合成解释与模型调用关联正常")
            frozen = read_snapshot(db, snapshots[index])
            item = next(i for i in frozen["items"] if i["issuer_id"] == "SYN-ISSUER")
            computed = calculate(frozen, item)
            assert all(card[key] == computed[key] for key in computed)
            assert card["sections"]["fundamentals"]["metrics"][0]["value"] == (
                "123.50" if index < 3 else "120"
            )
            print("研究卡", card["market"], card["version"], card["result_digest"])
        check.rollback()
