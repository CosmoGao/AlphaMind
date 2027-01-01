"""默认离线校验三地合成样例。仅 --live 配合固定来源会联网，先核对使用条件。"""

import argparse
import json
import sys
from pathlib import Path
from typing import Never, get_args

from pydantic import ValidationError

from .common import SourceError
from .contracts import Grant, Kind, Market, instant
from .examples import example
from .files import check_file, summary, synthetic_batch
from .probe import probe


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        # 不回显文件名、参数值或未知选项。
        raise SourceError("invalid_arguments")


def _offline(args: list[str]) -> None:
    parser = _Parser(prog="python -m alphamind.sources", description=__doc__, allow_abbrev=False)
    parser.add_argument("--market", choices=get_args(Market.__value__))
    parser.add_argument("--kind", choices=get_args(Kind.__value__))
    parser.add_argument("--as-of", help="带时区的截止时刻")
    parser.add_argument("--sample", action="store_true", help="仅输出内置合成 JSON")
    parser.add_argument("--file", type=Path, help="仅校验本地文件，默认只接受 synthetic")
    parser.add_argument("--authorized-source", help="已获校验授权的本地来源标识 local-…")
    parser.epilog = "离线覆盖审计见 audit --help。联网语法仅限 --live fdic 或 --live alpha-daily。"
    options = parser.parse_args(args)
    if (options.file or options.sample) and not (options.market and options.kind):
        raise SourceError("invalid_arguments")
    if options.sample and (options.file or options.as_of):
        raise SourceError("invalid_arguments")
    if options.authorized_source is not None and (
        not options.file or not options.authorized_source.startswith("local-")
    ):
        raise SourceError("invalid_arguments")
    cutoff = instant(options.as_of) if options.as_of is not None else None
    if options.file:
        grant = Grant(
            source_key=options.authorized_source or "synthetic",
            market=options.market,
            kind=options.kind,
            evidence_id="manual-check",
            data_class="pending_authorization" if options.authorized_source else "synthetic",
            can_validate=True,
        )
        print(json.dumps(check_file(options.file, grant, cutoff)))
    elif options.sample:
        print(json.dumps(example(options.market, options.kind)))
    else:
        for market in [options.market] if options.market else get_args(Market.__value__):
            for kind in [options.kind] if options.kind else get_args(Kind.__value__):
                print(json.dumps(summary(synthetic_batch(market, kind), cutoff)))


def _audit(args: list[str]) -> int:
    from sqlalchemy import text
    from sqlalchemy.exc import SQLAlchemyError
    from sqlalchemy.orm import Session

    from alphamind.config import engine

    from .audit import Audit, audit

    parser = _Parser(prog="python -m alphamind.sources audit", allow_abbrev=False)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--ledger", type=Path, help="本地导入台账或含 ledger.json 的目录")
    inputs.add_argument("--snapshot", type=int, help="只读核验 history-v1 快照编号")
    parser.add_argument("--fees", type=Path, help="独立 fee-v1 授权台账")
    parser.add_argument("--controls", type=Path, help="独立年度名册与公司行动应有数量")
    options = parser.parse_args(args)
    if options.snapshot is not None:
        try:
            with Session(engine()) as db, db.begin():
                db.execute(text("SET TRANSACTION READ ONLY"))
                report = audit(
                    db=db,
                    snapshot_id=options.snapshot,
                    fees=options.fees,
                    controls=options.controls,
                )
        except (SQLAlchemyError, ValidationError):
            report = Audit(reasons=[{"code": "database_error"}]).report()
    else:
        report = audit(ledger=options.ledger, fees=options.fees, controls=options.controls)
    print(json.dumps(report, sort_keys=True))
    return 0 if report["eligible_for_real_experiment"] else 1


def main(args: list[str]) -> int:
    try:
        if args[:1] == ["audit"]:
            return _audit(args[1:])
        if args in (["--live", "fdic"], ["--live", "alpha-daily"]):
            print(
                json.dumps(
                    {
                        "mode": "probe",
                        "data_class": "probe_only",
                        "retain": False,
                        "market": "US",
                        "kind": "fact" if args[1] == "fdic" else "daily",
                        **probe(args[1]),
                    }
                )
            )
        else:
            _offline(args)
    except SourceError as exc:
        print(str(exc), file=sys.stderr)
        return 2 if str(exc) == "invalid_arguments" else 1
    except ValidationError:
        print("invalid_arguments", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
