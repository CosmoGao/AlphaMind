"""仅手动试接 Alpha Vantage 官方日线示例。调用前请核对 docs/data-coverage.md。"""

import json
import sys
from http.client import HTTPSConnection
from pathlib import Path

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from alphamind.sources.common import SourceError
from alphamind.sources.probe import MAX_BYTES, probe

__all__ = ["MAX_BYTES", "main"]


def main(args: list[str]) -> int:
    if args != ["--live"]:
        print(__doc__)
        print("未联网。仅 --live 会发起一次只读请求。")
        return 0 if args in ([], ["--help"]) else 2
    try:
        summary = probe("alpha-daily", HTTPSConnection)
    except SourceError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
