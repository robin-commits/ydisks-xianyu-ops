"""Build one of the independent service packages from named source files only."""

import argparse
import tarfile
from pathlib import Path

FILES = {
    "export": (
        "scope.py",
        "exporter.py",
        "archivecheck.py",
        "恢复说明.txt",
        "ydisks-business-export.service",
        "deploy.py",
    ),
    "upload": (
        "drive.py",
        "ydisks-business-backup.service",
        "ydisks-business-backup.timer",
        "install.py",
        "enable.py",
    ),
}


def package(mode, output):
    base = Path(__file__).resolve().parent
    sources = [base / name for name in FILES[mode]]
    for source in sources:
        if not source.is_file() or source.is_symlink():
            raise SystemExit(f"缺少普通源文件 {source.name}")
    output.mkdir(parents=True, exist_ok=True)
    target = output / f"{mode}.tar.gz"
    with tarfile.open(target, "x:gz") as archive:
        for source in sources:
            info = archive.gettarinfo(str(source), arcname=source.name)
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            info.mode = 0o644
            with source.open("rb") as stream:
                archive.addfile(info, stream)
    print(target)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=FILES)
    cli.add_argument("--out", type=Path, default=Path.cwd())
    args = cli.parse_args()
    package(args.mode, args.out)
