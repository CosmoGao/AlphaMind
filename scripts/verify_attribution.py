"""离线核对 uv build 的源码包和 wheel，确保主题来源随文件分发。"""

import tarfile
import zipfile
from pathlib import Path

CSS = Path("alphamind/api/static/tokens.css")
SOURCE = b"https://github.com/CosmoGao/frontend-standard/blob/eea572d23dd1a9494dfbaaaf90e36431d22b0b69/tokens.css"
COPYRIGHT = b"Copyright 2026 Frontend Standard contributors / CosmoGao"


def main():
    original = (Path("src") / CSS).read_bytes()
    assert SOURCE in original and COPYRIGHT in original and b"Apache-2.0" in original
    dist = Path("dist")
    (wheel,) = dist.glob("alphamind-*.whl")
    (sdist,) = dist.glob("alphamind-*.tar.gz")
    with zipfile.ZipFile(wheel) as package:
        assert package.read(CSS.as_posix()) == original
    with tarfile.open(sdist) as package:
        (entry,) = [name for name in package.getnames() if name.endswith("/src/" + CSS.as_posix())]
        content = package.extractfile(entry)
        assert content is not None and content.read() == original
    print("源码、源码包和 wheel 的主题文件一致，来源和版权声明均已保留")


if __name__ == "__main__":
    main()
