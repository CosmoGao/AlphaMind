"""只接收受限 JSON，不跟随重定向、不沿用系统代理、丢弃上游错误正文。"""

import json
from typing import Any

import httpx2

from ..contracts import GatewayError, Task

MAX_BYTES = 256 * 1024


def prompt(task: Task, evidence: str) -> str:
    return f"任务 {task}。仅用以下证据说明事实和缺口，不提供交易信号。\n{evidence or '合成连通验证，请回复 OK'}"


async def request(
    url: str,
    token: str | None,
    timeout: float,
    body: dict[str, Any] | None = None,
    *,
    hostname: str | None = None,
) -> dict[str, Any]:
    headers = {"Accept-Encoding": "identity"}
    if token:
        headers["Authorization"] = "Bearer " + token
    extensions: dict[str, Any] = {}
    if hostname:
        headers["Host"] = hostname
        extensions["sni_hostname"] = hostname
    try:
        async with (
            httpx2.AsyncClient(trust_env=False, follow_redirects=False, timeout=timeout) as client,
            client.stream(
                "GET" if body is None else "POST",
                url,
                headers=headers,
                json=body,
                extensions=extensions,
            ) as response,
        ):
            if response.status_code == 429:
                raise GatewayError("rate_limited")
            if response.status_code in (408, 504):
                raise GatewayError("timeout")
            if not response.is_success:
                raise GatewayError("unavailable")
            data = bytearray()
            async for chunk in response.aiter_raw():
                if len(data) + len(chunk) > MAX_BYTES:
                    raise GatewayError("error")
                data.extend(chunk)
            result = json.loads(data)
            if not isinstance(result, dict) or (
                token and json.dumps(token)[1:-1] in json.dumps(result, ensure_ascii=False)
            ):
                raise GatewayError("error")
            return result
    except httpx2.TimeoutException:
        raise GatewayError("timeout") from None
    except httpx2.HTTPError:
        raise GatewayError("unavailable") from None
