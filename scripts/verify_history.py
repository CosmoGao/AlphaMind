"""限一次性验收项目。保卷重建前后核对同一快照的两个版本。"""

import sys
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphamind.config import engine
from alphamind.db.models import HistorySnapshot, ModelRuntime
from alphamind.domain.history.demo import MARKETS, seed_history
from alphamind.domain.history.query import freeze, parse_cutoff, read_snapshot

with Session(engine()) as db, db.begin():
    write = sys.argv[1] == "write"
    if write:
        first = seed_history(db)
        assert first["inserted"] == 81
        assert seed_history(db) == {"inserted": 0, "duplicates": first["inserted"]}
        for corrected in (False, True):
            if corrected:
                assert seed_history(db, "later")["inserted"] == 6
            for market in MARKETS:
                cutoff = parse_cutoff(market, "2024-04-02T05:30")
                freeze(db, "synthetic", market, date(2024, 3, 15), cutoff)
    ids = db.scalars(select(HistorySnapshot.snapshot_id).order_by(HistorySnapshot.id)).all()
    assert len(ids) == 6
    with db.begin_nested() as check:
        for runtime in db.scalars(select(ModelRuntime)):
            runtime.is_enabled = False
        db.flush()
        for index, identifier in enumerate(ids):
            frozen = read_snapshot(db, identifier)
            item = next(i for i in frozen["items"] if i["issuer_id"] == "SYN-ISSUER")
            rev = 1 + index // 3
            assert item["bar"]["revision_no"] == rev
            assert (
                next(f for f in item["facts"] if f["metric_code"] == "revenue")["revision_no"]
                == rev
            )
            print(frozen["market"], rev, frozen["snapshot_digest"])
        check.rollback()
