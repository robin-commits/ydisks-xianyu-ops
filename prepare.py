"""Assemble the customized Ydisks source tree from its pinned upstream release."""
import argparse
from pathlib import Path
import shutil
import subprocess
import tempfile

UPSTREAM = "https://github.com/Christ9038/Ydisks-Xianyu-Helper.git"
REVISION = "d217a9734368ece7d17b5cbfab75f8e4c17d0903"


def git(repository, *arguments, **kwargs):
    return subprocess.run(
        ["git", "--no-replace-objects", "-C", repository, *arguments],
        check=True, **kwargs,
    )


def prepare(destination, existing_upstream):
    destination = destination.absolute()
    if destination.exists() or destination.is_symlink():
        raise SystemExit(f"Output already exists: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as scratch:
        scratch = Path(scratch)
        upstream = existing_upstream
        if upstream is None:
            upstream = scratch / "upstream"
            upstream.mkdir()
            git(upstream, "init", "--bare", "--quiet")
            git(upstream, "fetch", "--quiet", "--depth=1", UPSTREAM, REVISION)
        git(upstream, "cat-file", "-e", REVISION + "^{commit}")
        tree = scratch / "source"
        tree.mkdir()
        archive = scratch / "upstream.tar"
        git(upstream, "archive", "--format=tar", "-o", str(archive), REVISION)
        subprocess.run(["tar", "-xf", str(archive), "-C", str(tree)], check=True)
        overrides = Path(__file__).resolve().parent / "overrides"
        shutil.copytree(overrides, tree, dirs_exist_ok=True)
        tree.rename(destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="New source directory")
    parser.add_argument("--upstream", type=Path, help="Existing local upstream Git checkout")
    opts = parser.parse_args()
    prepare(opts.destination, opts.upstream)
