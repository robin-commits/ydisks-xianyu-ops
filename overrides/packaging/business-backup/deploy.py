import hashlib
import pathlib
import shutil
import subprocess
import sys

P = pathlib.Path
root = P("/opt/ydisks-business-backup")
out = P("/var/lib/ydisks-business-export")
sysdir = P("/etc/systemd/system")
unit = "ydisks-business-export.service"


def run(*cmd, **kw):
    return subprocess.run(cmd, check=True, **kw)


def copy(src, dest, m=0o644):
    if dest.is_symlink():
        raise ValueError("symlink")
    tmp = dest.with_suffix(".new")
    if tmp.exists():
        raise ValueError("temp exists")
    with tmp.open("xb") as f:
        f.write(P(src).read_bytes())
    tmp.chmod(m)
    tmp.replace(dest)


if (
    (root.exists() and not (root / ".ydisks-business-v1").is_file())
    or out.is_symlink()
    or root.is_symlink()
):
    raise ValueError("path exists")
if not root.exists() and ((sysdir / unit).exists() or out.exists()):
    raise ValueError("name collision")
root.mkdir(exist_ok=True)
root.chmod(0o755)
(root / ".ydisks-business-v1").touch()
out.mkdir(exist_ok=True)
shutil.chown(out, user="ydisks-xianyu-helper", group="ydisks-share")
out.chmod(0o2750)
for f in ["scope.py", "exporter.py", "archivecheck.py", "恢复说明.txt"]:
    copy(f, root / f)
copy(unit, sysdir / unit)
run("systemd-analyze", "verify", str(sysdir / unit))
run("systemctl", "daemon-reload")
r = subprocess.run(["systemctl", "start", unit], capture_output=True)
log = subprocess.run(
    ["journalctl", "-u", unit, "--no-pager", "-n", "10", "-o", "cat"],
    text=True,
    capture_output=True,
).stdout
for line in log.splitlines():
    if line.startswith(("export failed", "export ok")):
        print(line)
if r.returncode:
    sys.exit(1)
f = out / "latest.zip"
print(
    "zip",
    f.stat().st_size,
    hashlib.sha256(f.read_bytes()).hexdigest(),
    f.group(),
    oct(f.stat().st_mode & 511),
)
