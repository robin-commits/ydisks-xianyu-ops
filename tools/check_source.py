"""Check the Git index locally before syncing public Ydisks source.

Reads blobs from the index, reports only paths, line numbers and categories,
and never sends or edits any data. This is an aid to manual review.
"""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKUP = "overrides/packaging/business-backup/"
BACKUP_FILES = set(
    """
    README.md 恢复说明.txt archivecheck.py deploy.py drive.py enable.py
    exporter.py install.py pack.py scope.py test_disk.py test_idle.py test_zip.py
    ydisks-business-backup.service ydisks-business-backup.timer
    ydisks-business-export.service
""".split()
)

PATTERNS = {
    "私钥": rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|AGE-SECRET-KEY-[A-Z0-9-]{16,}",
    "访问令牌": rb"github_pat_[a-z0-9_]{20,}|gh[pousr]_[a-z0-9]{24,}|Bearer\s+[a-z0-9._-]{26,}",
    "会话或密码": rb"""\b(?:bduss|stoken|bdstoken|_m_h5_tk(?:_enc)?|cookie2|sgcookie|access_token|refresh_token|api_key|password|client_secret)["']?\s*[:=]\s*["']?[a-z0-9_./%+=-]{12,}""",
    "网盘分享": rb"(?:pan\.(?:baidu|quark)\.com/s/|pan\.baidu\.com/share/init\?)[a-z0-9_?=&-]{5,}",
    "本机路径": rb"/Users/[a-z0-9_.-]+/|/private/var/folders/[a-z0-9]+/",
    "凭据网址": rb"https?://[^\s/@]+:[^\s/@]+@",
    "备份实例": rb"ydisks-business-[0-9]{8}-[0-9]{6}-[0-9a-f]{12}\.(?:zip|jsonl\.gz\.age)",
}
RULES = [(name, re.compile(pattern, re.I)) for name, pattern in PATTERNS.items()]


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def check():
    issues = []
    ignored = git("ls-files", "--cached", "--ignored", "--exclude-standard", "-z")
    for path in ignored.split(b"\0"):
        if path:
            issues.append((path.decode(), 0, "已跟踪的忽略文件"))
    staged = git(
        "diff", "--cached", "--no-renames", "--name-only", "-z", "--diff-filter=ACMT"
    )
    changes = {p for p in staged.split(b"\0") if p}
    for item in git("ls-files", "--stage", "-z").split(b"\0"):
        if not item:
            continue
        meta, raw = item.split(b"\t", 1)
        path = raw.decode()
        mode, oid, stage = meta.split()
        if stage != b"0":
            issues.append((path, 0, "未解决的合并冲突"))
            continue
        if path.startswith(BACKUP) and path[len(BACKUP) :] not in BACKUP_FILES:
            issues.append((path, 0, "备份组件目录中的非清单文件"))
            continue
        if raw not in changes and not path.startswith(BACKUP):
            continue
        if mode not in (b"100644", b"100755"):
            issues.append((path, 0, "非常规文件"))
            continue
        data = git("cat-file", "blob", oid.decode())
        if b"\0" in data or data.startswith(
            (b"SQLite format 3", b"PK\x03\x04", b"\x1f\x8b")
        ):
            issues.append((path, 0, "数据库、压缩包或二进制文件"))
            continue
        for lineno, line in enumerate(data.splitlines(), 1):
            for category, pattern in RULES:
                if pattern.search(line):
                    issues.append((path, lineno, category))
    for path, lineno, category in issues:
        print(f"{path!r}  行 {lineno}  {category}", file=sys.stderr)
    print(f"检查了 {len(changes)} 个暂存文件，发现 {len(issues)} 个待核对项")
    return int(bool(issues))


if __name__ == "__main__":
    raise SystemExit(check())
