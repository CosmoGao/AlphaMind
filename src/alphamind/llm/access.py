"""入口认证、独立的出站许可和按运行时绑定的 HTTP 凭据。"""

import os
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from alphamind.db.models import ModelRuntime

from .contracts import Runtime


def authorized(variable: str, supplied: str) -> bool:
    expected = os.getenv("ALPHAMIND_" + variable, "")
    return len(expected.strip()) >= 32 and secrets.compare_digest(
        expected.encode(), supplied.encode()
    )


def allowed(key: str, url: str) -> bool:
    # 必须逐键精确授权完整前缀，禁止把另一个运行时的密钥发给同名域的其他路径。
    return f"{key}={url}" in os.getenv("ALPHAMIND_HTTP_TARGETS", "").split(",")


def cipher() -> AESGCM:
    key = bytes.fromhex(os.getenv("ALPHAMIND_MODEL_KEY", ""))
    if len(key) != 32:
        raise ValueError("缺少模型加密密钥")
    return AESGCM(key)


def aad(key: str, url: str | None) -> bytes:
    return f"{key}:{url}".encode()


def read_key(runtime: ModelRuntime) -> str | None:
    if raw := runtime.encrypted_key:
        return (
            cipher()
            .decrypt(raw[:12], raw[12:], aad(runtime.runtime_key, runtime.base_url))
            .decode()
        )
    if runtime.credential_ref:
        name = "MODEL_" + runtime.runtime_key.upper().replace("-", "_")
        if runtime.credential_ref != f"env:{name}" or not os.getenv(name):
            raise ValueError("运行时引用不可用")
        return os.environ[name]
    return None


def credentials(row: ModelRuntime, spec: Runtime) -> tuple[str | None, bytes | None]:
    if spec.credential_ref:
        return spec.reference, None
    if spec.clear_key or spec.runtime_type != "openai_http":
        return None, None
    same = row.base_url == spec.base_url
    if spec.api_key is None:
        if same:
            return row.credential_ref, row.encrypted_key
        if row.credential_configured:
            raise ValueError("更换地址须重新提交或清除密钥")
        return None, None
    value = spec.api_key.get_secret_value()
    if same and row.encrypted_key:
        try:
            if secrets.compare_digest(value, read_key(row) or ""):
                return None, row.encrypted_key
        except InvalidTag:
            pass  # 提交新密钥允许替换无法解密的旧记录。
    nonce = secrets.token_bytes(12)
    return None, nonce + cipher().encrypt(
        nonce, value.encode(), aad(spec.runtime_key, spec.base_url)
    )
