from typing import Annotated, Literal, Protocol, Self

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

Task = Literal["filing_extraction", "industry_analysis", "stock_analysis", "post_mortem_review"]
Tier = Literal["light", "reasoning"]
EngineName = Literal["fixture", "claude"]
Failure = Literal["rate_limited", "unavailable", "timeout", "error", "cancelled"]
ModelId = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_:/.-]{0,95}$")]
RuntimeKey = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,47}$")]


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class Runtime(Request):
    runtime_key: RuntimeKey
    display_name: str | None = Field(
        None, min_length=1, max_length=60, pattern=r"^[\p{L}\p{N}][\p{L}\p{N} ._()（）-]*$"
    )
    cli_engine: EngineName | None = None
    expected_version: int | None = Field(None, ge=0, exclude=True)
    api_key: SecretStr | None = Field(None, exclude=True)
    clear_key: bool = Field(False, exclude=True)
    runtime_type: Literal["mock_local", "openai_http", "cli_runner"] = "mock_local"
    light_model_id: ModelId
    reasoning_model_id: ModelId
    is_global_default: bool = False
    is_enabled: bool = True
    base_url: str | None = None
    credential_ref: SecretStr | None = Field(default=None, exclude=True)

    @model_validator(mode="after")
    def validate_transport(self) -> Self:
        if self.cli_engine and self.runtime_type != "cli_runner":
            raise ValueError("仅 CLI 支持引擎")
        if self.runtime_type == "openai_http":
            from .adapters.http_openai import validate_endpoint

            validate_endpoint(self.base_url or "")
            if sum([self.api_key is not None, self.credential_ref is not None, self.clear_key]) > 1:
                raise ValueError("凭据来源冲突")
            if self.api_key is not None:
                value = self.api_key.get_secret_value()
                if not (
                    8 <= len(value) <= 4096
                    and value.isascii()
                    and value.isprintable()
                    and " " not in value
                ):
                    raise ValueError("凭据格式无效")
        elif any(
            [
                self.base_url is not None,
                self.credential_ref is not None,
                self.api_key is not None,
                self.clear_key,
            ]
        ):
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
    expected_version: int | None = Field(None, ge=0, exclude=True)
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
    def list_models(self) -> list[str]: ...
    def invoke(self, model_id: str, task: Task, evidence: str = "") -> str: ...
