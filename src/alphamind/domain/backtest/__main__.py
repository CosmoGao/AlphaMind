"""仅运行独立合成验证，标准输出为单个完整的 JSON 对象。"""

from . import run, synthetic
from .engine import canonical

if __name__ == "__main__":
    print(canonical(run(synthetic())))
