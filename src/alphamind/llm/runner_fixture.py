"""固定离线子进程，验证临时目录、标准输入与环境隔离。"""

import json
import os
import sys
import time
from pathlib import Path

if __name__ == "__main__":
    assert not any(name.startswith(("ALPHAMIND_", "MODEL_", "ANTHROPIC_")) for name in os.environ)
    assert not list(Path.cwd().iterdir()) and not list(Path.home().iterdir())
    assert sys.stdin.read().strip()
    model = sys.argv[1]
    if model == "fixture-slow":
        time.sleep(70)
    print(json.dumps({"result": f"合成研究摘要/{model}"}))
