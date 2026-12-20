"""The stock window's candles: from the connected broker's history (cached in SQLite) with today's 1-minute candles
from the live ticks on top, so the last candle moves every second. Yahoo is the fallback only, labelled
"Delayed · Yahoo · ~15 min", and the window asks it at most every 30 seconds.

Broker history comes in the sizes the broker offers (1m, 5m, 60m, 1d); the other timeframes are built from them
(3m from 1m; 15m and 30m from 5m; 2h and 4h from 60m; weekly and monthly from daily), anchored at 09:15."""
import sqlite3
import threading
import time

import pandas as pd

from sm import market as M

from . import freshness as FR

DB = M.DATA / "ps" / "chart_cache.db"
_LOCK = threading.Lock()
BASE = {"1m": "1m", "3m": "1m", "5m": "5m", "15m": "5m", "30m": "5m", "60m": "60m", "2h": "60m", "4h": "60m",
        "1d": "1d", "1wk": "1d", "1mo": "1d"}
RULE = {"3m": "3min", "15m": "15min", "30m": "30min", "2h": "2h", "4h": "4h"}
LOOKBACK_DAYS = {"1m": 5, "5m": 30, "60m": 180, "1d": 3650}
REFETCH_S = {"1m": 60, "5m": 120, "60m": 600, "1d": 3600}     # ask the broker again for a new tail at most this often
YAHOO_EVERY = 30.0
_LAST = {}               # (sym, base) -> time the broker was last asked


def _db():
    DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB, timeout=30, check_same_thread=False)
    c.execute("CREATE TABLE IF NOT EXISTS c (sym TEXT, tf TEXT, t INTEGER, o REAL, h REAL, l REAL, cl REAL, v REAL, src TEXT, "
              "PRIMARY KEY (sym, tf, t))")
    return c


def cached(sym, tf, since=0):
    with _LOCK:
        c = _db()
        try:
            return c.execute("SELECT t, o, h, l, cl, v FROM c WHERE sym=? AND tf=? AND t>=? ORDER BY t", (sym, tf, since)).fetchall()
        finally:
            c.close()


def store(sym, tf, rows, src):
    if not rows:
        return
    with _LOCK:
        c = _db()
        try:
            c.executemany("INSERT OR REPLACE INTO c VALUES (?,?,?,?,?,?,?,?,?)",
                          [(sym, tf, int(r[0]), r[1], r[2], r[3], r[4], r[5] or 0, src) for r in rows])
            c.commit()
        finally:
            c.close()


def frame(rows):
    if not rows:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    df = pd.DataFrame(rows, columns=["t", "open", "high", "low", "close", "volume"])
    df.index = pd.to_datetime(df.pop("t"), unit="s", utc=True)
    return df[~df.index.duplicated(keep="last")].sort_index()


def broker_history(sym, base, now=None, fetch=None):
    """Cached candles of one base size, topped up from the broker when the cache is behind (inside the budget)."""
    from lab import prices as AN
    from . import runtime as RT
    now = now or time.time()
    since = int(now - LOOKBACK_DAYS[base] * 86400)
    rows = cached(sym, base, since)
    key = (sym, base)
    if now - _LAST.get(key, 0) >= REFETCH_S[base]:
        _LAST[key] = now
        start = rows[-1][0] if rows else since
        b = AN.history_broker()
        span = (getattr(b, "history_span", {}) or {}).get(base, 30) * 86400 if b else 30 * 86400
        got = []
        t0 = start
        with RT.kind("backfill"):                    # chart history waits behind live polling
            while t0 < now:
                t1 = min(now, t0 + span)
                try:
                    got += (fetch or AN.history)(sym, base, int(t0), int(t1))
                except LookupError:
                    raise
                except Exception:
                    break
                t0 = t1
        if got:
            store(sym, base, got, b.id if b else "broker")
            rows = cached(sym, base, since)
    return rows


def live_today(sym):
    """Today's 1-minute candles from the ticks (finalised plus the one forming)."""
    from .hub import HUB
    cs = HUB.candles.current(sym)
    return [[c.start, c.open, c.high, c.low, c.close, c.volume] for c in cs]


def candles(sym, tf, now=None, fetch=None, yahoo=None):
    """-> (DataFrame in UTC with open/high/low/close/volume, source dict with tag and label)."""
    from lab import charttf as TF
    from lab import prices as AN
    tf = TF.norm(tf)
    base = BASE[tf]
    b = AN.history_broker() if AN.enabled() else None
    if b is not None and base in b.history_tfs and AN.STATUS.get("state") == "live":
        try:
            rows = broker_history(sym, base, now, fetch)
            df = frame(rows)
            if tf in TF.INTRADAY:
                lv = frame(live_today(sym))
                if len(lv):
                    if base != "1m":
                        lv = TF.resample(lv, {"5m": "5min", "60m": "60min"}[base])
                    df = pd.concat([df[df.index < lv.index[0]], lv])
            if tf in RULE:
                df = TF.resample(df, RULE[tf])
            elif tf == "1wk":
                df = df.resample("W-MON", label="left", closed="left").agg(_AGG).dropna()
            elif tf == "1mo":
                df = df.resample("MS").agg(_AGG).dropna()
            if len(df):
                q = AN.HUB.get(sym) or {}
                src = "stream" if q.get("src") == "stream" else "poll"
                tag = FR.tag(src, q.get("t"), q.get("rt"), market_open=_open())
                name = getattr(b, "name", "broker")
                return df, {"tag": tag["tag"], "label": f"{tag['label']} · {name}", "broker": b.id, "every": 1, "history": name}
        except LookupError:
            pass
    ysym = sym if sym.startswith("^") else sym + ".NS"
    df, _m = (yahoo or (lambda y, t: TF.yahoo(y, t, M.get_json)))(ysym, tf)
    tag = FR.tag("yahoo")
    return df, {"tag": tag["tag"], "label": tag["label"], "broker": None, "every": int(YAHOO_EVERY), "history": "Yahoo"}


_AGG = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}


def _open():
    try:
        from . import calendar as CAL
        return CAL.is_open()
    except Exception:
        return False
