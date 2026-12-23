import hashlib
import json
import subprocess
import time
from pathlib import Path

f = Path("/var/lib/ydisks-business-export/latest.zip")
status = json.loads(Path("/var/lib/ydisks-business-backup/success.json").read_text())


def require(condition):
    if not condition:
        raise SystemExit("请先检查首次备份的完整性、上传时间和定时器配置")


require(status["sha256"] == hashlib.sha256(f.read_bytes()).hexdigest())
require(
    status["verification"] == "download-sha256"
    and status["format"] == "ydisks-business-zip-v1"
    and status["tables"] == 46
)
require(0 <= time.time() - int(status["time"]) < 7200)
unit = "ydisks-business-backup.timer"
require(
    "OnCalendar=*-*-* 03:00:00 Asia/Shanghai"
    in Path("/etc/systemd/system", unit).read_text()
)
subprocess.run(["systemctl", "enable", "--now", unit], check=True)
subprocess.run(["systemctl", "is-enabled", unit], check=True)
subprocess.run(["systemctl", "is-active", unit], check=True)
subprocess.run(
    [
        "systemctl",
        "show",
        unit,
        "-p",
        "NextElapseUSecRealtime",
        "-p",
        "LastTriggerUSec",
    ],
    check=True,
    env={"TZ": "Asia/Shanghai", "PATH": "/usr/bin:/bin"},
)
