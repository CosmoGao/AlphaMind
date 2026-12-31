"""仅手动试接 Alpha Vantage 官方日线示例。调用前请核对 docs/data-coverage.md。"""

import json
import re
import sys
from contextlib import closing
from datetime import UTC, date, datetime
from decimal import Decimal
from http.client import HTTPException, HTTPSConnection

HOST = "www.alphavantage.co"
# 官方文档中的公开示例参数，不接受其他标的、地址或用户凭据。
DEMO_PATH = "/query?function=TIME_SERIES_DAILY&symbol=IBM&apikey=demo"
MAX_BYTES = 128 * 1024
PRICE_FIELDS = ("1. open", "2. high", "3. low", "4. close")
VOLUME = "5. volume"


class ProbeError(Exception):
    """仅含可公开的固定错误分类。"""


def fetch_demo() -> bytes:
    # 单次 HTTPS GET，不跟随重定向或重试。先判断状态，再限量读取响应。
    with closing(HTTPSConnection(HOST, timeout=10)) as client:
        client.request("GET", DEMO_PATH, headers={"Accept": "application/json"})
        with client.getresponse() as response:
            if response.status in (401, 403):
                raise ProbeError("access_denied")
            if response.status == 429:
                raise ProbeError("rate_limited")
            if response.status != 200:
                raise ProbeError("http_error")
            # 限量 read 遇到提前断开可能只返回已读字节。读取前保存定长响应的预期长度。
            expected = response.length
            if expected is not None and expected > MAX_BYTES:
                raise ProbeError("response_too_large")
            body = response.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                raise ProbeError("response_too_large")
            if expected is not None and len(body) != expected:
                raise ProbeError("transport_error")
            return body


def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    # 在 JSON 解码阶段检查，否则同一行情日的后一行会静默覆盖前一行。
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ProbeError("duplicate_key")
    return result


def validate_bar(day: str, bar: object, collected_on: date) -> None:
    try:
        trade_date = date.fromisoformat(day)
    except ValueError:
        raise ProbeError("invalid_date") from None
    if trade_date.isoformat() != day or trade_date > collected_on:
        raise ProbeError("invalid_date")
    if not isinstance(bar, dict) or bar.keys() != {*PRICE_FIELDS, VOLUME}:
        raise ProbeError("invalid_columns")
    prices = [bar[field] for field in PRICE_FIELDS]
    if not all(isinstance(p, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", p) for p in prices):
        raise ProbeError("invalid_price")
    opening, high, low, close = map(Decimal, prices)
    if not (0 < low <= opening <= high and low <= close <= high):
        raise ProbeError("invalid_price")
    volume = bar[VOLUME]
    if not isinstance(volume, str) or not re.fullmatch(r"[0-9]+", volume):
        raise ProbeError("invalid_volume")


def validate_daily(body: bytes, collected_on: date) -> int:
    try:
        payload = json.loads(body.decode("utf-8"), object_pairs_hook=unique_object)
    except (ValueError, RecursionError):
        raise ProbeError("invalid_json") from None
    if not isinstance(payload, dict):
        raise ProbeError("invalid_payload")
    # 供应方也可能在 HTTP 200 中返回提示或限流信息，不回显消息原文。
    for field in ("Note", "Information", "Error Message"):
        if field in payload:
            message = payload[field]
            if isinstance(message, str) and "rate limit" in message.lower():
                raise ProbeError("rate_limited")
            raise ProbeError("provider_message")
    meta = payload.get("Meta Data")
    series = payload.get("Time Series (Daily)")
    if (
        payload.keys() != {"Meta Data", "Time Series (Daily)"}
        or not isinstance(meta, dict)
        or meta.get("2. Symbol") != "IBM"
        or not isinstance(series, dict)
        or not 1 <= len(series) <= 100
    ):
        raise ProbeError("invalid_payload")
    for day, bar in series.items():
        validate_bar(day, bar, collected_on)
    return len(series)


def main(args: list[str]) -> int:
    if args != ["--live"]:
        print(__doc__)
        print("未联网。仅 --live 会发起一次只读请求。")
        return 0 if args in ([], ["--help"]) else 2
    try:
        body = fetch_demo()
        collected_at = datetime.now(UTC)
        rows = validate_daily(body, collected_at.date())
    except ProbeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except TimeoutError:
        print("timeout", file=sys.stderr)
        return 1
    except (OSError, HTTPException):
        print("transport_error", file=sys.stderr)
        return 1
    print(
        json.dumps(
            {
                "source": "alpha_vantage_daily_demo",
                "rows": rows,
                "collected_at": collected_at.isoformat(),
                "published_at": None,
                "available_at": None,
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
