import asyncio
import re
import socket
import threading
from concurrent.futures import ThreadPoolExecutor
from ipaddress import ip_address
from typing import Any
from urllib.parse import urlsplit

from pydantic import TypeAdapter

from alphamind.db.models import ModelRuntime

from ..access import allowed, read_key
from ..contracts import GatewayError, ModelId, Task
from .transport import prompt, request


def validate_endpoint(url: str) -> None:
    # 仅接受 HTTPS 域名和简单路径，拒绝 IP、数字别名和隐式认证。
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    if (
        len(url) > 512
        or not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::443)?(?:/[a-zA-Z0-9_-]+)*/?", url)
        or len(host) > 253
        or "." not in host
        or not re.fullmatch("[a-z]{2,63}", host.split(".")[-1])
        or any(
            not re.fullmatch("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            for label in host.split(".")
        )
        or host.endswith((".local", ".internal", ".localhost", ".lan", ".home", ".arpa"))
    ):
        raise ValueError("端点不符合校验规则")


def validate_resolved(addresses: list[str]) -> None:
    """全部解析结果都须为可用公网地址。"""
    if not addresses:
        raise ValueError("无解析地址")
    for address in addresses:
        ip = ip_address(address)
        if (
            not ip.is_global
            or ip.is_multicast
            or ip.is_reserved
            or getattr(ip, "ipv4_mapped", None)
        ):
            raise ValueError("禁止的解析地址")


_slots = threading.BoundedSemaphore(4)
_dns = ThreadPoolExecutor(max_workers=4)
_TIMEOUT = 30.0


async def destination(host: str) -> str:
    info = await asyncio.get_running_loop().run_in_executor(
        _dns, socket.getaddrinfo, host, 443, 0, socket.SOCK_STREAM
    )
    addresses = [str(record[4][0]) for record in info]
    validate_resolved(addresses)
    ip = addresses[0]
    return f"[{ip}]" if ":" in ip else ip


class OpenAIHTTP:
    def __init__(self, runtime: ModelRuntime):
        self.runtime = runtime
        self.url = runtime.base_url or ""
        validate_endpoint(self.url)

    async def _fetch(self, path: str, body: dict[str, Any] | None) -> dict[str, Any]:
        if not allowed(self.runtime.runtime_key, self.url) or not _slots.acquire(False):
            raise GatewayError("unavailable")
        try:
            async with asyncio.timeout(_TIMEOUT):
                token = read_key(self.runtime)
                if token and not re.fullmatch(r"[!-~]{1,4096}", token):
                    raise GatewayError("unavailable")
                parts = urlsplit(self.url)
                host = parts.hostname or ""
                address = await destination(host)
                # 套接字仅使用通过校验的数字地址；TLS SNI、证书验证与 Host 仍用原域名。
                url = f"https://{address}{parts.path.rstrip('/')}/{path}"
                return await request(url, token, _TIMEOUT, body, hostname=host)
        except (OSError, ValueError) as exc:
            raise GatewayError(
                "timeout" if isinstance(exc, TimeoutError) else "unavailable"
            ) from None
        finally:
            _slots.release()

    def list_models(self) -> list[str]:
        items = asyncio.run(self._fetch("models", None))["data"]
        if not isinstance(items, list):
            raise GatewayError("error")
        valid = TypeAdapter(ModelId)
        models = []
        for item in items:
            if isinstance(item, dict):
                try:
                    models.append(valid.validate_python(item.get("id")))
                except ValueError:
                    continue
        return sorted(set(models))[:256]

    def invoke(self, model_id: str, task: Task, evidence: str = "") -> str:
        response = asyncio.run(
            self._fetch(
                "chat/completions",
                {
                    "model": model_id,
                    "messages": [{"role": "user", "content": prompt(task, evidence)}],
                    "stream": False,
                },
            )
        )
        choice = response["choices"][0]
        message = choice["message"]
        if (
            choice.get("finish_reason", "stop") != "stop"
            or message.get("tool_calls")
            or message.get("function_call")
        ):
            raise GatewayError("error")
        content = message["content"]
        if not isinstance(content, str):
            raise GatewayError("error")
        return content.strip()
