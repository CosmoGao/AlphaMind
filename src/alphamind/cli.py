import argparse
import json
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from alphamind.config import engine
from alphamind.db.base import Base
from alphamind.domain.history.demo import seed_history
from alphamind.domain.history.ingest import import_local
from alphamind.domain.pit import SnapshotConflict, verify_pit
from alphamind.domain.synthetic import digest, seed
from alphamind.llm.service import verify_models
from alphamind.sources.common import SourceError


def status(db: Session) -> dict[str, Any]:
    tables = {}
    for table in Base.metadata.sorted_tables:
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
    args = parser.parse_args()
    try:
        with Session(engine()) as db, db.begin():
            result: Any
            if args.command == "history-import":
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
    print(json.dumps(result, sort_keys=True, ensure_ascii=False))


if __name__ == "__main__":
    main()
