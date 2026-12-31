"""应用端只访问固定的内部 Runner，不执行命令。"""

import asyncio
import os
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import Field, TypeAdapter

from ..contracts import EngineName, GatewayError, ModelId, Request, RuntimeKey, Task
from .transport import prompt, request

ORIGIN = "http://cli-runner:8100"


class Job(Request):
    request_id: UUID
    runtime_key: RuntimeKey
    engine: EngineName
    action: Literal["probe", "invoke"]
    model: ModelId
    text: str = Field(min_length=1, max_length=16384)


async def call(path: str, body: dict[str, Any]) -> dict[str, Any]:
    token = os.getenv("ALPHAMIND_RUNNER_TOKEN", "")
    if len(token.strip()) < 32:
        raise GatewayError("unavailable")
    async with asyncio.timeout(65):
        result = await request(ORIGIN + path, token, 65, body)
    if result.get("failure") in ("cancelled", "timeout", "rate_limited", "unavailable", "error"):
        raise GatewayError(result["failure"])
    return result


def cancel(request_id: UUID) -> bool:
    return asyncio.run(call(f"/cancel/{request_id}", {})).get("cancelled") is True


class CliRunner:
    def __init__(self, key: str, engine: EngineName, model: str, request_id: UUID | None):
        self.key = key
        self.engine = engine
        self.model = model
        self.request_id = request_id or uuid4()

    def run(self, action: Literal["probe", "invoke"], model: str, text: str) -> dict[str, Any]:
        job = Job(
            request_id=self.request_id,
            runtime_key=self.key,
            engine=self.engine,
            action=action,
            model=model,
            text=text,
        )
        return asyncio.run(call("/jobs", job.model_dump(mode="json")))

    def list_models(self) -> list[str]:
        result = self.run("probe", self.model, "合成连接测试，请回复 OK")
        return TypeAdapter(list[ModelId]).validate_python(result["models"])

    def invoke(self, model_id: str, task: Task, evidence: str = "") -> str:
        result = self.run("invoke", model_id, prompt(task, evidence))
        return TypeAdapter(str).validate_python(result["output"]).strip()
