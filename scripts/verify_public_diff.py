"""离线扫描 Git 文本与路径，仅输出位置和分类，避免泄露命中内容。"""

import argparse
import hashlib
import re
import subprocess
from pathlib import Path

# 仅认可 https://www.apache.org/licenses/LICENSE-2.0.txt 的原始字节，离线核验。
APACHE_2_0_SHA256 = "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30"
FORBIDDEN = re.compile(
    r"(?i)(?:^|/)(?:licen[sc]e(?:$|[._-])|copying\b|\.env(?!\.example$)|"
    r"credentials?(?:\.|/)|secrets?(?:\.|/)|\.ssh/|data/|exports/|pgdata/|id_(?:rsa|ed25519))"
    r"|\.(?:pem|key|pfx|jks|crt|p12|csv|tsv|parquet|feather|jsonl|ndjson|sql|sqlite3?|db|"
    r"dump|xlsx?|pkl|pickle|arrow|zip|gz|tar|7z|zst|bz2|xz)$"
)
RULES = {
    "凭据": re.compile(
        r"(?i)\b(?:bearer\s+[a-z0-9._~+/-]{8,}|sk-[a-z0-9_-]{12,}|gh[pousr]_[a-z0-9]{20,}|"
        r"github_pat_[a-z0-9_]{16,}|akia[a-z0-9]{16}\b)|"
        r"""(?:api[_-]?key|access[_-]?token|password|client[_-]?secret|token)["']?\s*[:=]\s*["']?[a-z0-9+._/-]{12,}(?![a-z0-9+._/(-])"""
        r"|-----BEGIN [A-Z ]*PRIVATE KEY-----|://[^/\s:@]+:[^/\s@]+@"
    ),
    "本机路径": re.compile(
        # 排除相对路径、链接和 API 中的中间段，允许反引号与中文标点引出根路径。
        r"(?i)file:/{2}|(?<![\w./~}\]-])/(?:home|users|root|tmp|mnt|media|volumes|srv|opt|run/user|private|etc)/"
        r"|(?:^|[^a-z])[a-z]:[\\/](?!/)"
    ),
    "非公开地址": re.compile(
        r"(?i)(?<![\w.])(?:10\.\d+|192\.168|172\.(?:1[6-9]|2\d|3[01])|169\.254)\.\d+\.\d+\b"
        r"|\b(?:fc|fd)[a-f0-9]{2}:[a-f0-9:]+:|(?:[a-z0-9-]+\.)+(?:internal|lan|local|intranet)\b"
        r"|(?:feishu\.cn|larksuite\.com|mention:/{2}|https?://(?:gitea|git\.dev|intranet|wiki\.internal)\b)"
    ),
}


def check(path: str, data: bytes) -> list[str]:
    if path == "LICENSE":
        if hashlib.sha256(data).hexdigest() != APACHE_2_0_SHA256:
            return ["LICENSE: 与 Apache-2.0 官方文本不一致"]
    elif FORBIDDEN.search(path):
        return [f"{path}: 禁止的文件"]
    if b"\0" in data:
        return [f"{path}: 二进制文件需要人工审查"]
    try:
        lines = data.decode("utf-8").splitlines()
    except UnicodeError:
        return [f"{path}: 非 UTF-8"]
    return [
        f"{path}:{number}: {category}"
        for number, line in enumerate([path, *lines])
        for category, pattern in RULES.items()
        if pattern.search(line)
    ]


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args])


def paths(*args: str) -> set[str]:
    return set(git(*args).decode().split("\0")) - {""}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--staged", action="store_true")
    mode.add_argument("--base", metavar="REF")
    args = parser.parse_args()
    diff = ["diff", "--name-only", "--no-renames", "--diff-filter=ACMRT", "-z"]
    if args.staged:
        names = paths(*diff, "--cached", "--")
    else:
        base = git("merge-base", args.base, "HEAD").decode().strip()
        names = paths(*diff, base, "--") | paths("ls-files", "-z", "--others", "--exclude-standard")
    findings = []
    for name in sorted(names):
        if args.staged:
            data = git("show", ":" + name)
            symlink = git("ls-files", "-s", "--", name).startswith(b"120000")
        else:
            path = Path(name)
            symlink = path.is_symlink()
            data = b"" if symlink else path.read_bytes()
        findings.extend([f"{name}: 符号链接"] if symlink else check(name, data))
    for item in findings:
        print(item)
    print(f"已扫描 {len(names)} 个文件，{len(findings)} 项告警")
    return int(bool(findings))


if __name__ == "__main__":
    raise SystemExit(main())
