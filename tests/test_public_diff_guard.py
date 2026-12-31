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


def test_real_git_index_and_worktree(tmp_path):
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
    path = tmp_path / "demo file"
    path.write_text("Bearer " + "X" * 32)
    git("add", "demo file")
    path.write_text("ok")
    assert scan("--staged").returncode == 1
    git("add", "demo file")
    assert scan("--staged").returncode == 0
    (tmp_path / "LICENSE").touch()
    assert scan("--base", "HEAD").returncode == 1
