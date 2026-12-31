"""严格读取 JSON，公开输出只用固定错误类别。"""

import json
from decimal import Decimal, InvalidOperation
from typing import Never


class SourceError(Exception):
    """仅含可公开的固定错误分类。"""


def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    # 在 JSON 解码阶段检查，否则同一行情日的后一行会静默覆盖前一行。
    result = dict(pairs)
    if len(result) != len(pairs):
        raise SourceError("duplicate_key")
    return result


def _invalid_constant(value: str) -> Never:
    raise ValueError


def decode_object(body: bytes) -> dict[str, object]:
    try:
        payload = json.loads(
            body.decode("utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=_invalid_constant,
            parse_float=Decimal,
        )
    except (ValueError, RecursionError, InvalidOperation):
        raise SourceError("invalid_json") from None
    if not isinstance(payload, dict):
        raise SourceError("invalid_payload")
    return payload
