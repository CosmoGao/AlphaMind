from ..contracts import OfflineOnly


class CliRunner(OfflineOnly):
    """仅声明可选隔离进程的约束，不加载外部 CLI。"""

    tools_enabled = False
    timeout_seconds = 60
    max_concurrency = 1
