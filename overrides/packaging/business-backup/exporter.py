import contextlib
import datetime
import hashlib
import io
import json
import os
import sqlite3
import sys
import tempfile
import zipfile
from pathlib import Path

from archivecheck import FILES, previews, verify
from scope import SCOPE, SELECT, outcol, scrub

HERE = Path(__file__).resolve().parent
DATA = Path("/opt/ydisks-xianyu-helper/state/data")
OUT = Path("/var/lib/ydisks-business-export")


def now():
    return datetime.datetime.now(
        datetime.timezone(datetime.timedelta(hours=8))
    ).isoformat(timespec="seconds")


def idle_stamp(path):
    # Immutable mode ignores WAL files. Use it only on a stable, checkpointed
    # selection DB and discard the entire export if the DB changes under us.
    for suffix in ("-wal", "-shm", "-journal"):
        try:
            os.stat(str(path) + suffix)
        except FileNotFoundError:
            continue
        raise RuntimeError("active journal")
    s = path.stat()
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)


def read_db(stack, path, immutable=False):
    db = stack.enter_context(
        contextlib.closing(
            sqlite3.connect(
                path.as_uri() + "?mode=ro" + ("&immutable=1" if immutable else ""),
                uri=True,
                timeout=10,
            )
        )
    )
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA temp_store=MEMORY")
    db.execute("BEGIN")
    db.execute("SELECT count(*) FROM sqlite_master").fetchone()
    return db


def populate(src, dest):
    counts = {}
    redacted = {}
    start = now()
    with contextlib.ExitStack() as stack:
        opened = {}
        idle = {}
        for name in SCOPE:
            path = src / name
            try:
                db = read_db(stack, path)
            except sqlite3.OperationalError as err:
                if name != SELECT or getattr(err, "sqlite_errorcode", 0) & 255 not in (
                    sqlite3.SQLITE_CANTOPEN,
                    sqlite3.SQLITE_READONLY,
                ):
                    raise
                idle[name] = idle_stamp(path)
                db = read_db(stack, path, True)
                if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    raise RuntimeError("selection consistency")
            opened[name] = db
        for name, tables in SCOPE.items():
            db = opened[name]
            for t, cols in tables.items():
                info = {x[1] for x in db.execute("PRAGMA table_info(" + t + ")")}
                if not set(cols) <= info:
                    raise RuntimeError("schema " + t)
                count = 0
                stats = [0]
                names = ",".join('"' + outcol(c) + '"' for c in cols)
                dest.execute('CREATE TABLE "' + t + '" (' + names + ")")
                insert = (
                    'INSERT INTO "'
                    + t
                    + '" VALUES ('
                    + ",".join("?" for _ in cols)
                    + ")"
                )
                query = (
                    "SELECT "
                    + ",".join('"' + c + '"' for c in cols)
                    + ' FROM "'
                    + t
                    + '"'
                )
                for row in db.execute(query):
                    vals = [scrub(k, v, stats) for k, v in zip(cols, row)]
                    dest.execute(insert, vals)
                    count += 1
                counts[t] = count
                if stats[0]:
                    redacted[t] = stats[0]
            db.rollback()
            if name in idle and idle_stamp(src / name) != idle[name]:
                raise RuntimeError("changed while reading")
    if not all(
        counts[t]
        for t in [
            "delivery_templates",
            "delivery_template_messages",
            "automation_rules",
            "automation_rule_actions",
            "orders",
            "products",
            "collection_history",
            "heat_samples",
        ]
    ):
        raise ValueError("empty key business table")
    dest.commit()
    return dict(
        format="ydisks-business-zip-v1",
        created=start,
        completed=now(),
        tables=len(counts),
        rows=sum(counts.values()),
        counts=counts,
        filtered=redacted,
    )


def make_zip(src):
    with contextlib.closing(sqlite3.connect(":memory:")) as db:
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("PRAGMA trusted_schema=OFF")
        report = populate(src, db)
        parts = {
            FILES[0]: db.serialize(),
            **previews(db),
            FILES[3]: (HERE / FILES[3]).read_bytes(),
        }
    report["sha256"] = {k: hashlib.sha256(v).hexdigest() for k, v in parts.items()}
    parts[FILES[4]] = json.dumps(report, ensure_ascii=False, indent=2).encode()
    buf = io.BytesIO()
    with zipfile.ZipFile(
        buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6
    ) as z:
        for key, val in parts.items():
            z.writestr(key, val)
    return buf.getvalue()


def export(src=DATA, dest=OUT):
    data = make_zip(src)
    report = verify(data)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=dest, delete=False, prefix=".zip-") as f:
            tmp = Path(f.name)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            os.fchmod(f.fileno(), 0o640)
        os.replace(tmp, dest / "latest.zip")
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
    print(
        "export ok",
        report["tables"],
        report["rows"],
        "filtered",
        sum(report["filtered"].values()),
        flush=True,
    )


if __name__ == "__main__":
    try:
        import time

        for attempt in range(3):
            try:
                export()
                break
            except (sqlite3.OperationalError, RuntimeError):
                if attempt == 2:
                    raise
                time.sleep(2 + attempt * 3)
    except Exception as e:
        print(
            "export failed",
            type(e).__name__,
            str(e) if type(e) is RuntimeError else getattr(e, "sqlite_errorname", ""),
            file=sys.stderr,
        )
        sys.exit(1)
