"""Validate a Ydisks business ZIP offline with Python 3.11+. Never write to a live DB."""

import contextlib
import hashlib
import io
import json
import sqlite3
import sys
import zipfile
from pathlib import Path

from scope import SCOPE, outcol, sensitive

FILES = [
    "Ydisks.sqlite",
    "发货模板.json",
    "自动化规则.json",
    "恢复说明.txt",
    "manifest.json",
]


def need(value):
    if not value:
        raise ValueError("backup integrity check failed")


def readable(db, tables):
    result = {}
    for table in tables:
        cur = db.execute('SELECT * FROM "' + table + '" ORDER BY rowid')
        names = [c[0] for c in cur.description]
        result[table] = [dict(zip(names, row)) for row in cur]
    return json.dumps(result, ensure_ascii=False, indent=2).encode()


def previews(db):
    return {
        FILES[1]: readable(db, ["delivery_templates", "delivery_template_messages"]),
        FILES[2]: readable(
            db,
            [
                "automation_rules",
                "automation_rule_actions",
                "automation_action_template_bindings",
            ],
        ),
    }


def contents(db, report):
    need(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)])
    want = {
        t: [outcol(c) for c in cols]
        for tables in SCOPE.values()
        for t, cols in tables.items()
    }
    need(
        set(db.execute("SELECT type,name FROM sqlite_master"))
        == {("table", t) for t in want}
    )
    need(set(report["counts"]) == set(want))
    for t, columns in want.items():
        need([r[1] for r in db.execute('PRAGMA table_info("' + t + '")')] == columns)
        count = 0
        for row in db.execute('SELECT * FROM "' + t + '"'):
            for value in row:
                need(value is None or type(value) in (int, float, str))
                if isinstance(value, str):
                    need(not sensitive(value))
            count += 1
        need(report["counts"][t] == count)
    need(
        report["rows"] == sum(report["counts"].values())
        and len(want) == report["tables"]
    )


def verify(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        need(sorted(z.namelist()) == sorted(FILES))
        need(
            all(
                (entry.flag_bits & 1) == 0
                and entry.compress_type == zipfile.ZIP_DEFLATED
                for entry in z.infolist()
            )
        )
        need(sum(e.file_size for e in z.infolist()) < 512 * 1024**2)
        report = json.loads(z.read("manifest.json"))
        need(report["format"] == "ydisks-business-zip-v1")
        for name in FILES[:-1]:
            need(hashlib.sha256(z.read(name)).hexdigest() == report["sha256"][name])
        with contextlib.closing(sqlite3.connect(":memory:")) as db:
            db.deserialize(z.read(FILES[0]))
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA temp_store=MEMORY")
            contents(db, report)
            for key, value in previews(db).items():
                need(z.read(key) == value)
    return report


if __name__ == "__main__":
    data = Path(sys.argv[1]).read_bytes()
    print("SHA-256", hashlib.sha256(data).hexdigest())
    report = verify(data)
    print(
        "免密 ZIP 已通过完整性检查", report["tables"], report["rows"], report["created"]
    )
