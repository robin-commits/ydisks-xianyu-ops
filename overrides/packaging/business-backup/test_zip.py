import contextlib
import hashlib
import json
import os
import sqlite3
import tempfile
import zipfile
from pathlib import Path

import archivecheck
import drive
import exporter
import scope


def expect_fail(func):
    try:
        func()
    except Exception:
        return
    raise AssertionError("should have failed")


MARKER = "fixture_omitted"


class Fake:
    def __init__(self):
        self.files = {"/Ydisks业务备份/my-doc": {"path": "/Ydisks业务备份/my-doc"}}
        self.bad = False
        self.blobs = {}

    identity = "private-folder"

    def directory(self):
        return self.identity

    def listing(self, create=False):
        return dict(self.files)

    def put(self, path, data):
        self.files[path] = dict(
            path=path,
            fs_id=len(self.files) + 100,
            size=len(data),
            md5="opaque-tag",
            share=0,
        )
        self.blobs[path] = data

    def readback(self, path, n):
        assert len(self.blobs[path]) == n
        return hashlib.sha256(
            self.blobs[path] if not self.bad else b"corrupt"
        ).hexdigest()

    def trash(self, r):
        assert drive.validname(r["path"]) and drive.matches(r, self.files[r["path"]])
        self.files.pop(r["path"])


with tempfile.TemporaryDirectory() as d:
    dst = Path(d).resolve()
    for name, tables in scope.SCOPE.items():
        with contextlib.closing(sqlite3.connect(dst / name)) as c:
            c.execute("CREATE TABLE cookies(value)")
            c.execute("INSERT INTO cookies VALUES (?)", (MARKER,))
            c.execute("CREATE TABLE sessions(value)")
            for t, cols in tables.items():
                c.execute(
                    'CREATE TABLE "'
                    + t
                    + '" ('
                    + ",".join('"' + col + '"' for col in cols)
                    + ", raw_event_json)"
                )
                values = []
                for col in cols:
                    if col in scope.ALLOWED:
                        v = json.dumps(
                            {
                                "custom_variables": {
                                    "resource": "分享链接",
                                    "access_token": MARKER,
                                },
                                "title": "示例",
                                "session": MARKER,
                            }
                        )
                    elif col == "content" and t == "chat_messages":
                        v = "x5sec%3D" + MARKER
                    elif col == "content":
                        v = "示例业务测试"
                    else:
                        v = 1
                    values.append(v)
                c.execute(
                    'INSERT INTO "'
                    + t
                    + '" VALUES ('
                    + ",".join("?" for i in cols)
                    + ",?)",
                    values + [MARKER],
                )
            c.commit()
    exporter.export(dst, dst)
    src = dst / "latest.zip"
    blob = src.read_bytes()
    m = archivecheck.verify(blob)
    assert m["rows"] == 46 and m["tables"] == 46
    with zipfile.ZipFile(src) as z:
        assert all(
            not item.flag_bits & 1 and MARKER.encode() not in z.read(item)
            for item in z.infolist()
        )
        assert "示例业务测试".encode() in z.read("发货模板.json")
        assert "分享链接".encode() in z.read("自动化规则.json")
        assert z.testzip() is None
    print("zip, no password, previews, account/session isolation, sqlite restore: ok")
    expect_fail(lambda: archivecheck.verify(blob[:-40]))
    cli = Fake()
    old = (
        "/Ydisks业务备份/ydisks-business-20000101-030000-"
        + hashlib.sha256(blob).hexdigest()[:12]
        + ".jsonl.gz.age"
    )
    cli.put(old, blob)
    drive.save(
        dst / "pending.json",
        dict(path=old, size=len(blob), sha256=hashlib.sha256(blob).hexdigest()),
    )
    now = drive.time.time()

    def batch(i):
        os.utime(src, (now - 65 + i,) * 2)
        drive.sync(cli, src, dst)

    for i in range(6):
        batch(i)
    assert old in cli.files and len(cli.files) == 8
    cli.identity = "different"
    expect_fail(lambda: batch(6))
    assert len(cli.files) == 8
    cli.identity = "private-folder"
    cli.bad = True
    before = set(cli.files)
    expect_fail(lambda: batch(6))
    assert before <= set(cli.files) and old in cli.files
    cli.bad = False
    batch(6)
    assert old not in cli.files and len(cli.files) == 8
    batch(6)
    assert len(cli.files) == 8
    cli.bad = True
    expect_fail(lambda: batch(7))
    assert (dst / "pending.json").exists()
    cli.bad = False
    batch(8)
    assert len(cli.files) == 8 and not (dst / "pending.json").exists()
    assert "/Ydisks业务备份/my-doc" in cli.files
    assert len(json.loads((dst / "verified.json").read_text())) == 7
    print(
        "7 copies across formats, different folder denied, failed upload retains backups, retry verified, unrelated files protected: ok"
    )
