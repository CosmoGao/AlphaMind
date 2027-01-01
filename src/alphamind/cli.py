import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from alphamind.config import engine
from alphamind.db.base import Base
from alphamind.domain.backtest import store
from alphamind.domain.backtest.replay import Replay, replay
from alphamind.domain.history.demo import seed_history
from alphamind.domain.history.ingest import import_local
from alphamind.domain.pit import SnapshotConflict, verify_pit
from alphamind.domain.synthetic import digest, seed
from alphamind.llm.service import verify_models
from alphamind.sources.common import SourceError
from alphamind.sources.files import read_object


def status(db: Session) -> dict[str, Any]:
    tables = {}
    for table in Base.metadata.sorted_tables:
        if table.name.startswith("backtest_"):
            # 只返回固定长度的行摘要，按主键增量计算，不传输几十兆 JSON。
            stmt = text(
                f"SELECT sha256(convert_to(to_jsonb(t)::text,'UTF8')) FROM {table.name} t ORDER BY id"
            )
            value = hashlib.sha256()
            count = 0
            for block in db.scalars(stmt.execution_options(yield_per=1000)):
                value.update(block)
                count += 1
            tables[table.name] = {"count": count, "digest": value.hexdigest()}
            continue
        rows = [dict(row) for row in db.execute(select(table).order_by(table.c.id)).mappings()]
        tables[table.name] = {"count": len(rows), "digest": digest(rows)}
    return tables


def main() -> None:
    parser = argparse.ArgumentParser(description="本地历史导入与离线合成验证")
    commands = {
        "seed-synthetic": seed,
        "verify-pit": verify_pit,
        "verify-models": verify_models,
        "status": status,
    }
    actions = parser.add_subparsers(dest="command", required=True)
    for name in commands:
        actions.add_parser(name)
    actions.add_parser("history-demo").add_argument(
        "--phase", choices=("initial", "later"), default="initial"
    )
    actions.add_parser("history-import").add_argument("--ledger", type=Path, required=True)
    actions.add_parser("backtest-demo").add_argument("--missing-liquidation", action="store_true")
    actions.add_parser("backtest-status").add_argument("--id", type=int)
    actions.add_parser("backtest-replay").add_argument("--references", type=Path, required=True)
    args = parser.parse_args()
    try:
        with Session(engine()) as db, db.begin():
            result: Any
            if args.command == "backtest-demo":
                result = store.demo(db, args.missing_liquidation)
            elif args.command == "backtest-status":
                result = store.summary(db, args.id) if args.id is not None else store.catalog(db)
            elif args.command == "backtest-replay":
                result = replay(db, Replay.model_validate(read_object(args.references)))
            elif args.command == "history-import":
                result = import_local(db, args.ledger)
            elif args.command == "history-demo":
                result = seed_history(db, args.phase)
            else:
                result = commands[args.command](db)
    except SourceError as exc:
        parser.exit(1, f"{exc}\n")
    except SQLAlchemyError:
        parser.exit(1, "database_error\n")
    except SnapshotConflict as exc:
        parser.exit(1, f"{exc.code} {exc}\n")
    except (ValueError, store.NotFound):
        parser.exit(1, "核对实验编号、授权与年度覆盖、冻结快照和费表摘要。\n")
    print(json.dumps(result, sort_keys=True, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
