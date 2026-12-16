"""Every scan, every hit and the numbers behind it, in one SQLite file (data/ps/panchasutra.db), so any result
can be looked at again later. Also keeps the headlines collected for each stock (the agent's text memory)."""
import json
import sqlite3
import threading
import time

from .data import DIR

DB = DIR / "panchasutra.db"
_LOCK = threading.Lock()
SCHEMA = """
CREATE TABLE IF NOT EXISTS scans (id INTEGER PRIMARY KEY, kind TEXT, started REAL, finished REAL, as_of TEXT,
  source TEXT, n_symbols INTEGER, n_hits INTEGER, note TEXT);
CREATE TABLE IF NOT EXISTS hits (scan_id INTEGER, filter_id INTEGER, symbol TEXT, bias TEXT, rank_value REAL,
  is_new INTEGER, details TEXT);
CREATE INDEX IF NOT EXISTS hits_scan ON hits(scan_id);
CREATE TABLE IF NOT EXISTS stock_stats (scan_id INTEGER, symbol TEXT, matched INTEGER, bull INTEGER, bear INTEGER,
  cond_passed INTEGER, cond_total INTEGER, close REAL, rvol REAL, near TEXT);
CREATE INDEX IF NOT EXISTS stats_scan ON stock_stats(scan_id);
CREATE TABLE IF NOT EXISTS news (symbol TEXT, time TEXT, title TEXT, source TEXT, link TEXT, fetched REAL,
  UNIQUE(symbol, link));
CREATE TABLE IF NOT EXISTS explanations (scan_id INTEGER, symbol TEXT, text TEXT, made REAL, PRIMARY KEY(scan_id, symbol));
"""


_READY = False


def conn():
    global _READY
    DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB, timeout=30, check_same_thread=False)
    c.row_factory = sqlite3.Row
    if not _READY:
        c.executescript(SCHEMA)
        _READY = True
    return c


def init():
    with _LOCK, conn() as c:
        c.executescript(SCHEMA)


def save_scan(kind, started, as_of, source, hits, stats, note=""):
    with _LOCK, conn() as c:
        cur = c.execute("INSERT INTO scans(kind, started, finished, as_of, source, n_symbols, n_hits, note) VALUES (?,?,?,?,?,?,?,?)",
                        (kind, started, time.time(), as_of, source, len(stats), len(hits), note))
        sid = cur.lastrowid
        c.executemany("INSERT INTO hits VALUES (?,?,?,?,?,?,?)",
                      [(sid, h["filter_id"], h["symbol"], h["bias"], h.get("rank_value"), int(h.get("is_new", 1)), json.dumps(h["details"])) for h in hits])
        c.executemany("INSERT INTO stock_stats VALUES (?,?,?,?,?,?,?,?,?,?)",
                      [(sid, s["symbol"], s["matched"], s["bull"], s["bear"], s["cond_passed"], s["cond_total"], s.get("close"), s.get("rvol"),
                        json.dumps(s.get("near", []))) for s in stats])
        return sid


def latest_scan(kind, day=None):
    q = "SELECT * FROM scans WHERE kind=?" + (" AND as_of LIKE ?" if day else "") + " ORDER BY id DESC LIMIT 1"
    with conn() as c:
        r = c.execute(q, (kind, f"{day}%") if day else (kind,)).fetchone()
        return dict(r) if r else None


def scans(kind=None, limit=50):
    with conn() as c:
        q = "SELECT * FROM scans" + (" WHERE kind=?" if kind else "") + " ORDER BY id DESC LIMIT ?"
        return [dict(r) for r in c.execute(q, (kind, limit) if kind else (limit,))]


def hits(scan_id):
    with conn() as c:
        out = []
        for r in c.execute("SELECT * FROM hits WHERE scan_id=? ORDER BY filter_id, rank_value DESC", (scan_id,)):
            d = dict(r)
            d["details"] = json.loads(d["details"])
            out.append(d)
        return out


def stats(scan_id):
    with conn() as c:
        out = []
        for r in c.execute("SELECT * FROM stock_stats WHERE scan_id=?", (scan_id,)):
            d = dict(r)
            d["near"] = json.loads(d["near"] or "[]")
            out.append(d)
        return out


def previous_hits(kind, before_id, day):
    """(filter_id, symbol) pairs found by the previous scan of the same kind on the same day."""
    with conn() as c:
        r = c.execute("SELECT id FROM scans WHERE kind=? AND id<? AND as_of LIKE ? ORDER BY id DESC LIMIT 1", (kind, before_id, f"{day}%")).fetchone()
        if not r:
            return set()
        return {(x[0], x[1]) for x in c.execute("SELECT filter_id, symbol FROM hits WHERE scan_id=?", (r[0],))}


def last_hits_today(kind, day):
    s = latest_scan(kind, day)
    if not s:
        return set()
    with conn() as c:
        return {(x[0], x[1]) for x in c.execute("SELECT filter_id, symbol FROM hits WHERE scan_id=?", (s["id"],))}


def add_news(symbol, items):
    with _LOCK, conn() as c:
        c.executemany("INSERT OR IGNORE INTO news VALUES (?,?,?,?,?,?)",
                      [(symbol, str(h.get("time")), h.get("title"), h.get("source"), h.get("link"), time.time()) for h in items])


def news(symbol, limit=8):
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM news WHERE symbol=? ORDER BY time DESC LIMIT ?", (symbol, limit))]


def save_explanation(scan_id, symbol, text):
    with _LOCK, conn() as c:
        c.execute("INSERT OR REPLACE INTO explanations VALUES (?,?,?,?)", (scan_id, symbol, text, time.time()))


def explanation(scan_id, symbol):
    with conn() as c:
        r = c.execute("SELECT text FROM explanations WHERE scan_id=? AND symbol=?", (scan_id, symbol)).fetchone()
        return r[0] if r else None
