import argparse
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphamind.config import engine
from alphamind.db.base import Base
from alphamind.domain.pit import SnapshotConflict, verify_pit
from alphamind.domain.synthetic import digest, seed
from alphamind.llm.service import verify_models


def status(db: Session) -> dict[str, Any]:
    tables = {}
    for table in Base.metadata.sorted_tables:
        rows = [dict(row) for row in db.execute(select(table).order_by(table.c.id)).mappings()]
        tables[table.name] = {"count": len(rows), "digest": digest(rows)}
    return tables


def main() -> None:
    parser = argparse.ArgumentParser(description="离线合成验证")
    commands = {
        "seed-synthetic": seed,
        "verify-pit": verify_pit,
        "verify-models": verify_models,
        "status": status,
    }
    parser.add_argument("command", choices=commands)
    args = parser.parse_args()
    try:
        with Session(engine()) as db, db.begin():
            result = commands[args.command](db)
    except SnapshotConflict as exc:
        parser.exit(1, f"{exc.code} {exc}\n")
    print(json.dumps(result, sort_keys=True, ensure_ascii=False))


if __name__ == "__main__":
    main()
