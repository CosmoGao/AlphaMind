from time import sleep

from ..contracts import GatewayError, Simulation, Task


class MockRuntime:
    def __init__(self, models: list[str], simulation: Simulation | None = None):
        self.models = models
        self.simulation = simulation or Simulation()

    def test_connection(self) -> bool:
        return self.simulation.fault is None

    def list_models(self) -> list[str]:
        return list(self.models)

    def invoke(self, model_id: str, task: Task, evidence: str = "") -> str:
        sleep(self.simulation.delay_ms / 1000)
        if self.simulation.fault:
            raise GatewayError(self.simulation.fault)
        if evidence.startswith("研究卡选读。"):
            return evidence.splitlines()[2].split()[0]
        return f"合成研究摘要/{task}/{model_id}"
