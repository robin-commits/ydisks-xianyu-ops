import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path as P

root = P("/opt/ydisks-business-backup")
sysdir = P("/etc/systemd/system")
state = P("/var/lib/ydisks-business-backup")
out = P("/var/lib/ydisks-business-export/latest.zip")
service = "ydisks-business-backup.service"
timer = "ydisks-business-backup.timer"
if not (root / ".ydisks-business-v1").is_file() or root.is_symlink():
    raise ValueError("missing exporter")


def run(*cmd, **kw):
    return subprocess.run(cmd, check=True, **kw)


for src, dest in [
    ("drive.py", root / "drive.py"),
    (service, sysdir / service),
    (timer, sysdir / timer),
]:
    payload = P(src).read_bytes()
    if dest.is_symlink() or (
        dest.exists()
        and dest.read_bytes() != payload
        and dest.parent == sysdir
        and b"Ydisks" not in dest.read_bytes()
    ):
        raise ValueError("unit collision")
    tmp = dest.with_suffix(".new")
    with tmp.open("xb") as f:
        f.write(payload)
    tmp.chmod(0o644)
    tmp.replace(dest)
run("systemd-analyze", "verify", str(sysdir / service), str(sysdir / timer))
run("systemctl", "daemon-reload")
stamp = int(time.time())
r = subprocess.run(["systemctl", "start", service], capture_output=True)
log = run(
    "journalctl",
    "-u",
    service,
    "-u",
    "ydisks-business-export.service",
    "--since",
    "@" + str(stamp),
    "--no-pager",
    "-n",
    "20",
    "-o",
    "cat",
    text=True,
    capture_output=True,
).stdout
for line in log.splitlines():
    if line.startswith(
        ("verified ydisks-business-", "upload failed", "export failed", "export ok")
    ):
        print(line)
if r.returncode:
    subprocess.run(["systemctl", "stop", service], check=True)
    sys.exit(1)
report = json.loads((state / "success.json").read_text())
if (
    report["time"] < stamp
    or report["sha256"] != hashlib.sha256(out.read_bytes()).hexdigest()
):
    raise ValueError("unverified current upload")
print(
    "uploaded",
    report["filename"],
    report["size"],
    report["sha256"],
    report["available"],
)
print("timer ready for activation after offline verification")
