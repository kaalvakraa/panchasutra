"""Putting a finished file in place of the old one.

A file is written next to the old one (.tmp) and then moved over it, so a crash never leaves half a file. On Windows
that move is refused for as long as anything has the old file open: another request reading it, the app, a virus
scanner. That lasts a few milliseconds, so it is tried again for up to two seconds instead of failing the save."""
import json
import os
import shutil
import sqlite3
import time

WAIT = 2.0


def replace(tmp, path):
    end = time.monotonic() + WAIT
    while True:
        try:
            return os.replace(tmp, path)
        except PermissionError:
            if time.monotonic() >= end:
                raise
            time.sleep(0.01)


def load(path, default):
    """The JSON kept at `path`; `default` without one. A file that is there but cannot be opened raises OSError: a save must
    never take it for an empty one and write that over it. A damaged one is copied to <name>.damaged before anything
    replaces it, and counts as empty."""
    end = time.monotonic() + WAIT
    while True:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return default
        except PermissionError:
            if time.monotonic() >= end:
                raise
            time.sleep(0.01)
        except ValueError:
            keep = path.with_name(path.name + ".damaged")
            try:
                if not keep.exists() or keep.stat().st_mtime != path.stat().st_mtime:
                    shutil.copy2(path, keep)
            except OSError:
                pass
            return default


def _db_good(path):
    c = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5)
    try:
        return c.execute("PRAGMA quick_check(1)").fetchone()[0] == "ok"
    except sqlite3.OperationalError as e:           # busy, or a write-ahead log to finish first: not damage
        return "malformed" not in str(e) and "not a database" not in str(e)
    except sqlite3.DatabaseError:
        return False
    finally:
        c.close()


def sound_db(path, backups=()):
    """Before a SQLite file is opened for the first time: None when it is there and sound (or not there at all). A damaged one
    is moved to <name>.damaged, and the newest sound one of `backups` takes its place; without one it starts empty.
    Returns what was done, in words."""
    if not path.exists() or not path.stat().st_size or _db_good(path):
        return None
    for end in ("", "-wal", "-shm"):
        f = path.with_name(path.name + end)
        if f.exists():
            replace(f, path.with_name(path.name + ".damaged" + end))
    for b in sorted(backups, key=lambda b: b.name, reverse=True):
        if _db_good(b):
            shutil.copy2(b, path)
            return f"restored the copy {b.name}; the damaged file is kept as {path.name}.damaged"
    return f"started a new one; the damaged file is kept as {path.name}.damaged"


def write(path, text):
    """`text` as the whole content of `path`, in UTF-8."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    replace(tmp, path)
