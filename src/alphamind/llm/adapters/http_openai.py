import re
from ipaddress import ip_address
from urllib.parse import urlsplit

from ..contracts import OfflineOnly


def validate_endpoint(url: str) -> None:
    # 离线仅接受 HTTPS 域名和简单路径，拒绝 IP、数字别名和隐式认证。
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    if (
        not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::443)?(?:/[a-zA-Z0-9_-]+)*/?", url)
        or len(host) > 253
        or "." not in host
        or not re.fullmatch("[a-z]{2,63}", host.split(".")[-1])
        or any(
            not re.fullmatch("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            for label in host.split(".")
        )
        or host.endswith((".local", ".internal", ".localhost", ".lan", ".home", ".arpa"))
    ):
        raise ValueError("端点不符合离线校验规则")


def validate_resolved(addresses: list[str]) -> None:
    """真实连接前还须逐地址核验并固定连接 IP。此处只接受注入的解析结果。"""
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


class OpenAIHTTP(OfflineOnly):
    def __init__(self, base_url: str):
        validate_endpoint(base_url)
