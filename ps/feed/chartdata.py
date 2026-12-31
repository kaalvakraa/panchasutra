"""The stock window's candles: from the connected broker's history (cached in SQLite) with today's 1-minute candles
from the live ticks on top, so the last candle moves every second. A candle that had closed when the broker was last
asked is the broker's own; the ticks only add what came after, so a gap in the stream (the app opened late, a dropped
connection) leaves no hole and no half-built candle in the chart. Yahoo is the fallback only, labelled
"Delayed · Yahoo · ~15 min" and, with a broker chosen, why; the window asks it at most every 30 seconds and moves to
the broker's candles as soon as they come.

Broker history comes in the sizes the broker offers (1m, 5m, 60m, 1d); the other timeframes are built from them
(3m from 1m; 15m and 30m from 5m; 2h and 4h from 60m; weekly and monthly from daily), anchored at 09:15."""
import functools
import re
import sqlite3
import threading
import time

import pandas as pd

from sm import market as M

from ps import files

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
_GOT = {}                # (sym, base) -> time up to which the broker's candles are in
_CHECKED = set()
_FAILED = {}             # (sym, base) -> why the broker's last answer was not candles
_FULL = set()            # (sym, base) whose older candles are all in, as far back as the broker goes
_BUSY = {}               # (sym, base) -> the lock of the request under way
SOON = 5.0               # seconds until a request the budget turned away is tried again
RETRY_S = 30             # a window showing less than the broker could give asks again after this long
MINUTES = {"1m": 1, "5m": 5, "60m": 60}


def _db():
    DB.parent.mkdir(parents=True, exist_ok=True)
    if str(DB) not in _CHECKED:                      # once per run: a damaged cache is thrown away, it can be fetched again
        files.sound_db(DB)
        _CHECKED.add(str(DB))
    c = sqlite3.connect(DB, timeout=30, check_same_thread=False)
    try:
        c.execute("CREATE TABLE IF NOT EXISTS c (sym TEXT, tf TEXT, t INTEGER, o REAL, h REAL, l REAL, cl REAL, v REAL, src TEXT, "
                  "PRIMARY KEY (sym, tf, t))")
    except sqlite3.DatabaseError:
        c.close()                                    # Windows moves no file that is still open
        raise
    return c


def _again(fn):
    """A cache that turns out damaged is thrown away and the question asked once more: every candle can be fetched again."""
    @functools.wraps(fn)
    def run(*a, **k):
        try:
            return fn(*a, **k)
        except sqlite3.DatabaseError as e:
            if isinstance(e, sqlite3.OperationalError) and "malformed" not in str(e):
                raise
            with _LOCK:
                files.sound_db(DB)
                for m in (_LAST, _GOT, _FAILED):
                    m.clear()
                _FULL.clear()
            return fn(*a, **k)
    return run


@_again
def cached(sym, tf, since=0):
    with _LOCK:
        c = _db()
        try:
            return c.execute("SELECT t, o, h, l, cl, v FROM c WHERE sym=? AND tf=? AND t>=? ORDER BY t", (sym, tf, since)).fetchall()
        finally:
            c.close()


@_again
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


def _newest_first(ask, lo, hi, span):
    """Candles from lo to hi in requests of at most `span` seconds, the newest first: what a chart needs most comes in
    even when the broker refuses the rest (or does not go back that far). -> (candles, what went wrong or None)"""
    out = []
    while hi > lo:
        a = max(lo, hi - span)
        try:
            got = ask(int(a), int(hi))
        except LookupError:
            raise
        except Exception as e:
            return out, e
        if not got and out:
            break                                    # nothing older
        out = list(got or []) + out
        hi = a
    return out, None


PASSING = re.compile(r"could not reach|slow down|could not be read|timed out|HTTP 5\d\d|try(ing)? again", re.I)


def _new_scale(rows, got):
    """The broker's finished candles that are also in the cache have moved by a split's ratio, all by the same."""
    from ps.adjust import split_like
    new = {int(r[0]): float(r[4]) for r in got or [] if r[4]}
    fs = [new[r[0]] / r[4] for r in rows[-4:-1] if r[0] in new and r[4]]
    return bool(fs) and all(split_like(f) and not 1 / 1.2 < f < 1.2 and abs(f / fs[0] - 1) < 0.02 for f in fs)


def forget(sym):
    """Drop every cached candle of a stock: they are on an old scale."""
    with _LOCK:
        c = _db()
        try:
            c.execute("DELETE FROM c WHERE sym=?", (sym,))
            c.commit()
        finally:
            c.close()
    for k in [k for k in _LAST if k[0] == sym]:
        _LAST.pop(k, None)
    _FULL.difference_update([k for k in _FULL if k[0] == sym])


def broker_history(sym, base, now=None, fetch=None):
    """Cached candles of one base size, topped up from the broker when the cache is behind (inside the budget)."""
    key = (sym, base)
    with _LOCK:
        lock = _BUSY.setdefault(key, threading.Lock())
    with lock:                                       # the chart, its trades and the AI ask together: one request serves all
        return _broker_history(sym, base, now or time.time(), fetch)


def _broker_history(sym, base, now, fetch):
    from lab import prices as AN
    from lab.brokers import Later
    from . import runtime as RT
    since = int(now - LOOKBACK_DAYS[base] * 86400)
    rows = cached(sym, base, since)
    key = (sym, base)
    if now - _LAST.get(key, 0) < REFETCH_S[base]:
        return rows
    _LAST[key] = now
    b = AN.history_broker()
    span = (getattr(b, "history_span", {}) or {}).get(base, 30) * 86400 if b else 30 * 86400

    def ask(a, z):
        return (fetch or AN.history)(sym, base, a, z)
    with RT.kind("chart"):                           # ahead of the bulk downloads, and never waiting for long
        # three finished candles again with the new ones: their prices tell whether the broker has put its history on
        # another scale since (a split or bonus)
        got, err = _newest_first(ask, rows[-4:][0][0] if rows else since, now, span)
        if err is None and rows and _new_scale(rows, got):
            forget(sym)
            rows = []
            got, err = _newest_first(ask, since, now, span)
        if err is None:
            _GOT[key] = now
            if not rows:
                _FULL.add(key)
        elif rows:
            got = []                                 # a newer piece alone would leave a hole behind it
        if err is None and rows and key not in _FULL:
            if rows[0][0] - since > 7 * 86400:       # an earlier download stopped half way: the older part
                old, err2 = _newest_first(ask, since, rows[0][0], span)
                got = old + got
                if not isinstance(err2, Later):
                    _FULL.add(key)
            else:
                _FULL.add(key)
    if got:
        store(sym, base, got, b.id if b else "broker")
        rows = cached(sym, base, since)
    if err is None:
        _FAILED.pop(key, None)
    else:
        _FAILED[key] = str(err)
        # no free request just now (the broker was not asked): soon again. Out of reach or "slow down": in half a minute.
        # A refusal ("invalid symbol") will be the same next time: at the usual pace.
        soon = SOON if isinstance(err, Later) else RETRY_S - 5 if PASSING.search(str(err)) else None
        if soon is not None:
            _LAST[key] = now - REFETCH_S[base] + soon
    return rows


def with_live(hist, live, base, got):
    """The broker's candles (`hist`) with today's from the ticks (`live`), both of one base size. got: the time up to
    which the broker's candles are in. A candle the broker had complete stays as the broker sent it."""
    if not len(live):
        return hist
    if not len(hist):
        return live
    size = pd.Timedelta(minutes=MINUTES[base])
    done = pd.Timestamp(got, unit="s", tz="UTC")
    add = []
    for t, r in live.iterrows():
        if t not in hist.index:
            add.append(r)
            continue
        if t + size <= done:
            continue
        h = hist.loc[t]                              # still forming when the broker was asked: both halves together
        add.append(pd.Series({"open": h["open"], "high": max(h["high"], r["high"]), "low": min(h["low"], r["low"]),
                              "close": r["close"], "volume": max(h["volume"], r["volume"])}, name=t))
    if not add:
        return hist
    new = pd.DataFrame(add)
    return pd.concat([hist[~hist.index.isin(new.index)], new]).sort_index()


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
    base = BASE.get(tf) or TF.base(tf)
    b = AN.history_broker() if AN.enabled() else None
    if b is not None and base in b.history_tfs and AN.STATUS.get("state") == "live":
        try:
            rows = broker_history(sym, base, now, fetch)
            if not rows:
                raise LookupError("the broker sent no candles")       # Yahoo's, with their label, beat an empty chart
            df = frame(rows)
            if TF.kind(tf) == "intraday":
                lv = frame(live_today(sym))
                if len(lv):
                    if base != "1m":
                        lv = TF.resample(lv, {"5m": "5min", "60m": "60min"}[base])
                    df = with_live(df, lv, base, _GOT.get((sym, base), 0))
            if tf in RULE:
                df = TF.resample(df, RULE[tf])
            elif TF.is_custom(tf):
                df = TF.resample(df, tf)
            elif tf == "1wk":
                df = _by_ist(df, "W-MON", label="left", closed="left")
            elif tf == "1mo":
                df = _by_ist(df, "MS")
            if len(df):
                q = AN.HUB.get(sym) or {}
                src = "stream" if q.get("src") == "stream" else "poll"
                from . import runtime as RT
                tag = FR.tag(src, q.get("t"), q.get("rt"), market_open=_open(), conn_healthy=src != "stream" or RT.stream_healthy(q.get("via")))
                name = getattr(b, "name", "broker")
                out = {"tag": tag["tag"], "label": f"{tag['label']} · {name}", "broker": b.id, "every": 1, "history": name}
                if (sym, base) in _FAILED:
                    out["retry"] = RETRY_S            # older candles from the cache: the newest are still to come
                return df, out
        except LookupError:
            pass
    ysym = sym if sym.startswith("^") else sym + ".NS"
    try:
        df, _m = (yahoo or (lambda y, t: TF.yahoo(y, t, M.get_json)))(ysym, tf)
    except LookupError:
        df = _daily_files(sym, tf)                   # unknown to Yahoo, but NSE trades it: its daily candles from NSE's files
        if df is None:
            raise                                    # there is no such stock
        t = FR.tag("close")
        return df, {"tag": t["tag"], "label": "Last close · NSE's daily files", "broker": None, "every": int(YAHOO_EVERY), "history": "NSE daily files"}
    except Exception:
        df = _stored(sym, tf)
        if df is None:
            df = _daily_files(sym, tf)               # no internet: the prices on this computer beat an empty chart
        if df is None:
            raise LookupError("No connection to the price service. Check the internet; the chart is tried again by itself.") from None
        t = FR.tag("close")
        return df, {"tag": t["tag"], "label": "Stored prices · no connection, trying again", "broker": None, "every": int(YAHOO_EVERY),
                    "history": "stored", "retry": RETRY_S}
    tag = FR.tag("yahoo")
    out = {"tag": tag["tag"], "label": tag["label"], "broker": None, "every": int(YAHOO_EVERY), "history": "Yahoo"}
    why = _why_yahoo(base)
    if why:                                          # a broker is set up: say why this is not its chart, and look again
        out["label"] = f"{tag['label']} · {why[0]}"
        if why[1]:
            out["retry"] = RETRY_S
    return df, out


def _stored(sym, tf):
    """The candles kept for the scans, on the chart's timeframe, or None."""
    from ps import data as D
    from lab import charttf as TF
    base = {"1m": "5m", "3m": "5m"}.get(tf) or BASE.get(tf) or {"1m": "5m"}.get(TF.base(tf), TF.base(tf))
    df = D._load(sym, base)
    if df is None or not len(df) or TF.base(tf) == "1m":
        return None
    return _on(df, tf)


def _daily_files(sym, tf):
    """The candles of a stock outside the app's normal list, from NSE's daily files (ps/nse2000.py), or None."""
    from lab import charttf as TF
    if TF.base(tf) != "1d":
        return None
    try:
        from ps import nse2000 as N2
        df = N2.frame(sym)
    except Exception:
        return None
    return _on(df, tf) if df is not None and len(df) else None


def _on(df, tf):
    from lab import charttf as TF
    df = df[["open", "high", "low", "close", "volume"]].tz_convert("UTC")
    if tf in RULE:
        return TF.resample(df, RULE[tf])
    if TF.is_custom(tf):
        return TF.resample(df, tf)
    return _by_ist(df, "W-MON", label="left", closed="left") if tf == "1wk" else _by_ist(df, "MS") if tf == "1mo" else df


def _why_yahoo(base):
    """Why a chart is Yahoo's although a broker is chosen -> (words, worth asking again); None when none is chosen."""
    from lab import brokers as B
    from lab import prices as AN
    if not AN.enabled():
        return None
    b, state = B.ALL.get(AN.mode()), AN.STATUS.get("state")
    if b is None:
        return None
    if base not in b.history_tfs:                    # it never will: say so, and do not keep asking
        size = {"1d": "daily", "60m": "hourly", "5m": "5-minute", "1m": "1-minute"}[base]
        return f"{b.name} gives apps no past {size + ' ' if b.history_tfs else ''}candles", False
    return {"login": f"log in to {b.name} for live candles", "live": f"waiting for {b.name} candles",
            "error": f"{b.name} is not answering"}.get(state, f"connecting to {b.name}"), True


_AGG = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}


def _by_ist(df, rule, **how):
    """Weeks and months by the date in India: a broker's daily candle is stamped at midnight IST, which is still the day
    before in UTC (Monday's went into last week, the 1st's into last month)."""
    return df.tz_convert(M.IST).resample(rule, **how).agg(_AGG).dropna().tz_convert("UTC")


def _open():
    try:
        from . import calendar as CAL
        return CAL.is_open()
    except Exception:
        return False
