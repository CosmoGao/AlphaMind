import subprocess
import sys
from pathlib import Path

import pytest

from scripts.verify_public_diff import check


@pytest.mark.parametrize(
    "name",
    [
        "LICENSE",
        "LICENSE.md",
        "doc/license.txt",
        "a.key",
        "a.pem",
        "x.csv",
        "data.parquet",
        "a.sql",
        "secret.json",
        "local/.env.dev",
        "x.csv.gz",
    ],
)
def test_files(name):
    assert check(name, b"test")


def test_only_official_root_license_allowed():
    data = (Path(__file__).resolve().parents[1] / "LICENSE").read_bytes()
    assert not check("LICENSE", data)
    assert check("LICENSE", data.replace(b"Version 2.0", b"Version 2.1"))
    for name in ("license", "LICENSE.md", "doc/LICENSE", "COPYING"):
        assert check(name, data)


@pytest.mark.parametrize(
    "content",
    [
        "Bearer " + "x" * 24,
        "sk-" + "x" * 30,
        "api_key=" + "x" * 20,
        "-----BEGIN " + "PRIVATE KEY-----",
        "/" + "home/user/project",
        "C:" + r"\Users\demo",
        "172." + "16.0.1",
        "10." + "1.2.3",
        "192." + "168.1.1",
        "host." + "internal",
        "https://" + "gitea.example",
        "file:" + "/" * 3 + "path",
        "https://example." + "feishu" + ".cn",
    ],
    ids=[
        "bearer",
        "secret",
        "api",
        "private-key",
        "posix",
        "windows",
        "private-range-b",
        "private-range-a",
        "private-range-c",
        "internal-host",
        "service",
        "file-url",
        "workspace",
    ],
)
def test_sensitive(content):
    found = check("src/a.py", content.encode())
    assert found and content not in str(found)


def test_placeholder():
    assert not check(".env.example", b"ALPHAMIND_DB_PASSWORD=replace-me")
    assert not check("doc.md", b"http://127.0.0.1:8000/docs")


@pytest.fixture
def git_scanner(tmp_path):
    script = Path(__file__).resolve().parents[1] / "scripts" / "verify_public_diff.py"

    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True)

    def scan(*args):
        return subprocess.run(
            [sys.executable, script, *args],
            cwd=tmp_path,
            check=False,
            capture_output=True,
            text=True,
        )

    git("init", "-q")
    git(
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.org",
        "commit",
        "--allow-empty",
        "-m",
        "base",
    )
    return git, scan


def test_real_git_index_and_worktree(tmp_path, git_scanner):
    git, scan = git_scanner
    path = tmp_path / "demo file"
    path.write_text("Bearer " + "X" * 32)
    git("add", "demo file")
    path.write_text("ok")
    assert scan("--staged").returncode == 1
    git("add", "demo file")
    assert scan("--staged").returncode == 0
    (tmp_path / "LICENSE").touch()
    assert scan("--base", "HEAD").returncode == 1


@pytest.mark.parametrize("mode", [("--staged",), ("--base", "HEAD")], ids=["staged", "base"])
@pytest.mark.parametrize(
    ("content", "blocked"),
    [
        ("见 `/" + "home/demo/fixture`。", True),
        ("目录：/" + "Users/example/repo", True),
        ("日志（/" + "tmp/example）", True),
        ("[说明](../docs/home/guide.md) 与 `./users/example`", False),
        ("接口：`/api/v1/users/example`，详见 [说明](/docs)", False),
    ],
    ids=["inline", "colon", "brackets", "relative", "api"],
)
def test_markdown_paths(tmp_path, git_scanner, mode, content, blocked):
    git, scan = git_scanner
    (tmp_path / "guide.md").write_text(content, encoding="utf-8")
    git("add", "guide.md")
    result = scan(*mode)
    assert result.returncode == int(blocked)
    assert ("guide.md:1: 本机路径" in result.stdout) == blocked
    assert content not in result.stdout
