import contextlib
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path

import exporter

with tempfile.TemporaryDirectory() as d:
    path = Path(d).resolve() / "selection.sqlite"
    with contextlib.closing(sqlite3.connect(path)) as db:
        assert db.execute("pragma journal_mode=WAL").fetchone()[0] == "wal"
        db.execute("create table business(id int)")
        db.execute("insert into business values(1)")
        db.commit()
        try:
            exporter.idle_stamp(path)
        except RuntimeError:
            pass
        else:
            raise AssertionError("ignored WAL")
        assert db.execute("pragma wal_checkpoint(TRUNCATE)").fetchone()[0] == 0
    closed = path.with_name("idle.sqlite")
    shutil.copyfile(path, closed)
    path = closed
    stamp = exporter.idle_stamp(path)
    with contextlib.ExitStack() as stack:
        db = exporter.read_db(stack, path, True)
        assert db.execute("select * from business").fetchall() == [(1,)]
        assert stamp == exporter.idle_stamp(path)
        with contextlib.closing(sqlite3.connect(path)) as writer:
            writer.execute("insert into business values(2)")
            writer.commit()
            try:
                exporter.idle_stamp(path)
            except RuntimeError:
                pass
            else:
                raise AssertionError("ignored new WAL")
        try:
            assert stamp != exporter.idle_stamp(path)
        except RuntimeError:
            pass
        os.utime(path, ns=(1, 2))
        assert path.stat().st_mtime_ns != stamp[-2]
    print("idle read, active WAL rejected, racing write detected: ok")
