"""只读接口抽验。固定请求、只返回脱敏摘要，不生成可导入的记录。"""

import re
from contextlib import closing
from datetime import UTC, date, datetime
from decimal import Decimal
from http.client import HTTPException, HTTPSConnection
from typing import BinaryIO
from zoneinfo import ZoneInfo

from .common import SourceError, decode_object

HOST = "www.alphavantage.co"
# 官方文档中的公开示例参数，不接受其他标的、地址或用户凭据。
DEMO_PATH = "/query?function=TIME_SERIES_DAILY&symbol=IBM&apikey=demo"
MAX_BYTES = 128 * 1024
PRICE_FIELDS = ("1. open", "2. high", "3. low", "4. close")
VOLUME = "5. volume"


# BankFind 的公开文档示例机构，仅请求一份季报的三个字段。
FDIC_PATH = (
    "/banks/financials?filters=CERT%3A14&fields=CERT,REPDTE,ASSET"
    "&sort_by=REPDTE&sort_order=DESC&limit=1"
)


def _read_chunked(stream: BinaryIO) -> bytes:
    # HTTPResponse.read() 允许尾字段以 EOF 结束。这里按 RFC 9112 §7.1 要求完整的末尾空行。
    body = bytearray()
    remaining = MAX_BYTES

    def line() -> bytes:
        nonlocal remaining
        raw = stream.readline(remaining + 1)
        remaining -= len(raw)
        if remaining < 0:
            raise SourceError("response_too_large")
        if not raw.endswith(b"\r\n"):
            raise SourceError("transport_error")
        return raw[:-2]

    while True:
        # 允许块扩展，不将扩展或尾字段带入正文。
        header = line()
        if not re.fullmatch(rb"[0-9A-Fa-f]+(?:[ \t]*;[^\r\n]+)?", header):
            raise SourceError("transport_error")
        size = int(header.partition(b";")[0], 16)
        if size == 0:
            break
        if size > MAX_BYTES - len(body):
            raise SourceError("response_too_large")
        data = stream.read(size)
        if len(data) != size or stream.read(2) != b"\r\n":
            raise SourceError("transport_error")
        body.extend(data)

    while trailer := line():
        if not re.fullmatch(rb"[!#$%&'*+.^_\x60|~0-9A-Za-z-]+:[\t\x20-\x7e\x80-\xff]*", trailer):
            raise SourceError("transport_error")
    return bytes(body)


def _fetch(host: str, path: str, connection: type[HTTPSConnection]) -> bytes:
    # 单次 HTTPS GET，不跟随重定向或重试。先判断状态，再限量读取响应。
    with closing(connection(host, timeout=10)) as client:
        client.request("GET", path, headers={"Accept": "application/json"})
        with client.getresponse() as response:
            if response.status in (401, 403):
                raise SourceError("access_denied")
            if response.status == 429:
                raise SourceError("rate_limited")
            if response.status != 200:
                raise SourceError("http_error")
            if response.chunked is True:
                return _read_chunked(response.fp)
            # 限量 read 遇到提前断开可能只返回已读字节。读取前保存定长响应的预期长度。
            expected = response.length
            if expected is not None and expected > MAX_BYTES:
                raise SourceError("response_too_large")
            body = response.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                raise SourceError("response_too_large")
            if expected is not None and len(body) != expected:
                raise SourceError("transport_error")
            return body


def validate_bar(day: str, bar: object, collected_on: date) -> None:
    try:
        trade_date = date.fromisoformat(day)
    except ValueError:
        raise SourceError("invalid_date") from None
    if trade_date.isoformat() != day or trade_date > collected_on:
        raise SourceError("invalid_date")
    if not isinstance(bar, dict) or bar.keys() != {*PRICE_FIELDS, VOLUME}:
        raise SourceError("invalid_columns")
    prices = [bar[field] for field in PRICE_FIELDS]
    if not all(isinstance(p, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", p) for p in prices):
        raise SourceError("invalid_price")
    opening, high, low, close = map(Decimal, prices)
    if not (0 < low <= opening <= high and low <= close <= high):
        raise SourceError("invalid_price")
    volume = bar[VOLUME]
    if not isinstance(volume, str) or not re.fullmatch(r"[0-9]+", volume):
        raise SourceError("invalid_volume")


def _response(body: bytes) -> dict[str, object]:
    payload = decode_object(body)
    # 供应方也可能在 HTTP 200 中返回提示或限流信息，不回显消息原文。
    for field in ("Note", "Information", "Error Message", "error", "errors", "message"):
        if field in payload:
            message = payload[field]
            if isinstance(message, str) and "rate limit" in message.lower():
                raise SourceError("rate_limited")
            raise SourceError("provider_message")
    return payload


def validate_daily(body: bytes, collected_on: date) -> int:
    payload = _response(body)
    meta = payload.get("Meta Data")
    series = payload.get("Time Series (Daily)")
    if (
        payload.keys() != {"Meta Data", "Time Series (Daily)"}
        or not isinstance(meta, dict)
        or meta.get("2. Symbol") != "IBM"
        or (
            "5. Time Zone" in meta
            and meta["5. Time Zone"] not in ("US/Eastern", "America/New_York")
        )
        or not isinstance(series, dict)
        or not 1 <= len(series) <= 100
    ):
        raise SourceError("invalid_payload")
    for day, bar in series.items():
        validate_bar(day, bar, collected_on)
    return len(series)


def validate_financials(body: bytes, collected_on: date) -> int:
    payload = _response(body)
    rows = payload.get("data")
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        raise SourceError("invalid_payload")
    data = rows[0].get("data")
    if not isinstance(data, dict) or data.keys() - {"ID"} != {"CERT", "REPDTE", "ASSET"}:
        raise SourceError("invalid_columns")
    if data["CERT"] != 14:
        raise SourceError("invalid_payload")
    end = data["REPDTE"]
    if not isinstance(end, str) or not re.fullmatch(r"[0-9]{4}(0331|0630|0930|1231)", end):
        raise SourceError("invalid_date")
    try:
        if date.fromisoformat(end) > collected_on:
            raise SourceError("invalid_date")
    except ValueError:
        raise SourceError("invalid_date") from None
    assets = data["ASSET"]
    if isinstance(assets, bool) or not isinstance(assets, int | Decimal) or assets <= 0:
        raise SourceError("invalid_amount")
    return 1


def probe(name: str, connection: type[HTTPSConnection] | None = None) -> dict[str, object]:
    if name == "fdic":
        host, path = "api.fdic.gov", FDIC_PATH
        source, validate = "fdic_bankfind_financials", validate_financials
    elif name == "alpha-daily":
        host, path = HOST, DEMO_PATH
        source, validate = "alpha_vantage_daily_demo", validate_daily
    else:
        raise SourceError("access_denied")
    try:
        body = _fetch(host, path, connection or HTTPSConnection)
    except TimeoutError:
        raise SourceError("timeout") from None
    except (OSError, HTTPException):
        raise SourceError("transport_error") from None
    collected_at = datetime.now(UTC)
    rows = validate(body, collected_at.astimezone(ZoneInfo("America/New_York")).date())
    return {
        "source": source,
        "rows": rows,
        "collected_at": collected_at.isoformat(),
        "published_at": None,
        "available_at": None,
    }
