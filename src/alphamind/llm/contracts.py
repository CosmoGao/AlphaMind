from typing import Annotated, Literal, Protocol, Self

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

Task = Literal["filing_extraction", "industry_analysis", "stock_analysis", "post_mortem_review"]
Tier = Literal["light", "reasoning"]
Failure = Literal["rate_limited", "unavailable", "timeout", "error"]
ModelId = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_:/.-]{0,95}$")]
RuntimeKey = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,47}$")]


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class Runtime(Request):
    runtime_key: RuntimeKey
    runtime_type: Literal["mock_local", "openai_http", "cli_runner"] = "mock_local"
    light_model_id: ModelId
    reasoning_model_id: ModelId
    is_global_default: bool = False
    is_enabled: bool = True
    base_url: str | None = None
    credential_ref: SecretStr | None = Field(default=None, exclude=True)

    @model_validator(mode="after")
    def validate_transport(self) -> Self:
        if self.runtime_type == "openai_http":
            from .adapters.http_openai import validate_endpoint

            validate_endpoint(self.base_url or "")
        elif self.base_url is not None or self.credential_ref is not None:
            raise ValueError("仅 HTTP 支持端点和引用")
        if (
            self.credential_ref is not None
            and self.credential_ref.get_secret_value() != self.reference
        ):
            raise ValueError("凭据仅支持运行时专属环境变量引用")
        return self

    @property
    def reference(self) -> str:
        return "env:MODEL_" + self.runtime_key.upper().replace("-", "_")


class Route(Request):
    runtime_key: RuntimeKey | None = None
    model_tier: Tier = "light"
    model_id_override: ModelId | None = None


class Simulation(Request):
    fault: Failure | None = None
    delay_ms: int = Field(default=0, ge=0, le=250)


class Result(BaseModel):
    invocation_id: int
    runtime_key: str
    model_id: str
    runtime_version: int
    route_version: int
    status: str
    retryable: bool
    output: str | None
    signal: None = None
    signal_emitted: Literal[False] = False


class GatewayError(Exception):
    def __init__(self, code: Failure):
        self.code = code
        super().__init__(code)


class Adapter(Protocol):
    def test_connection(self) -> bool: ...
    def list_models(self) -> list[str]: ...
    def invoke(self, model_id: str, task: Task) -> str: ...


class OfflineOnly:
    """M0 禁止真实传输和进程调用。"""

    def test_connection(self) -> bool:
        return False

    def list_models(self) -> list[str]:
        return []

    def invoke(self, model_id: str, task: Task) -> str:
        raise GatewayError("unavailable")
