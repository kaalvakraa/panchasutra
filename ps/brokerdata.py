"""Candles from your own broker's history API, when the broker in use can give them (every broker class in
lab/brokers.py with `history_tfs`: FYERS, Angel One, Zerodha, Upstox, Dhan, Groww, 5paisa, mStock, Shoonya, Flattrade).

Two jobs:
- Today's missed candles: live candles are built from the broker's prices only from the moment the app is
  open. When it opens after 09:15, this downloads today's 5-minute candles so far, so filters that look at the
  first candles of the day (and every indicator) see the whole day. Stocks the intraday filters scan come first.
- Past intraday candles, where the broker's allowance is big enough (FYERS Prime, Angel One, Zerodha, Upstox,
  Dhan, Groww, 5paisa): the past hourly and 5-minute candles come from the broker instead of Yahoo.

Every request counts against the broker's own limits, shared with live prices, so this keeps to the budget the
broker class gives (requests a minute and a day) and counts what it used today in data/ps/broker_usage.json.
Without a logged-in broker that has history, nothing here runs and Yahoo fills in, labelled as delayed."""
import datetime as dt
import json
import threading
import time

import pandas as pd

from lab import bars as B
from lab import prices as AN
from sm import market as M

from .data import DIR

USAGE = DIR / "broker_usage.json"
B_LATER = AN.B.Later
STATE = {"today": None, "filled": 0, "wanted": 0, "running": False, "error": None, "broker": None,
         "retry_at": None}      # today's download was cut short (a new login, a dropped connection): go on from here then
RETRY_AFTER = 120.0
_LOCK = threading.Lock()
_STAMPS = []        # request times in the last minute


def _usage():
    try:
        d = json.loads(USAGE.read_text())
    except Exception:
        d = {}
    today = M.now_ist().date().isoformat()
    if d.get("day") != today:
        d = {"day": today, "used": 0, "filled": []}
    return d


def _save_usage(d):
    USAGE.write_text(json.dumps(d))


def _take(per_min, per_day, sleep=time.sleep, clock=time.time):
    """Wait for a free slot inside the budget. False when today's budget is spent."""
    with _LOCK:
        d = _usage()
        if d["used"] >= per_day:
            return False
        d["used"] += 1
        _save_usage(d)
    while True:
        now = clock()
        with _LOCK:
            while _STAMPS and now - _STAMPS[0] >= 60:
                _STAMPS.pop(0)
            if len(_STAMPS) < per_min:
                _STAMPS.append(now)
                return True
            wait = 60 - (now - _STAMPS[0]) + 0.05
        sleep(wait)


def to_frame(candles):
    """[[epoch, o, h, l, c, v], ...] -> DataFrame indexed by IST time (the same shape Yahoo's bars are stored in)."""
    if not candles:
        return None
    df = pd.DataFrame([c[:6] for c in candles], columns=["t", "open", "high", "low", "close", "volume"])
    df.index = pd.DatetimeIndex(pd.to_datetime(df.pop("t"), unit="s", utc=True)).tz_convert(M.IST)
    df.index.name = None
    df = df.astype(float).dropna(subset=["open", "high", "low", "close"])
    return df[~df.index.duplicated(keep="last")].sort_index()


def _get(sym, tf, start, end, budget, history=None):
    history = history or AN.history
    for attempt in range(3):
        if not _take(*budget):
            raise BudgetSpent()
        try:
            with _kind():
                return to_frame(history(sym, tf, start, end))
        except B_LATER:
            raise BudgetSpent()                  # the broker's own request allowance for the day is used up
        except ValueError as e:
            if "slow down" in str(e):
                time.sleep(65)
                continue
            raise
    raise TooFast(f"{sym}: the broker keeps asking the app to slow down")


def _kind():
    """Downloads of past candles wait behind live prices (ps/feed/budget.py), unless the caller marked them otherwise."""
    from .feed import runtime as RT
    return RT.kind("backfill", default=True)


class BudgetSpent(Exception):
    pass


class TooFast(Exception):
    """The broker still says "slow down" after three waits: stop for now. Nothing is marked as downloaded."""


IN_A_ROW = 3         # stocks refused one after another: then it may be the login or the connection, so Nifty is asked for
TRIES = 3            # a stock the broker refused this often today is not asked for again


def _each(symbols, work, probe):
    """work(symbol) for every stock. One the broker refuses, or has no name for, is left out and the others go on.
    After three in a row probe() asks for something that always exists: it raises when the broker answers nothing at all.
    Returns those left out."""
    left, row = [], 0
    for sym in symbols:
        try:
            work(sym)
            row = 0
        except (ValueError, LookupError):
            row += 1
            if row >= IN_A_ROW:
                probe()
                row = 0
            left.append(sym)
    return left


def _session_open(day):
    return dt.datetime.combine(day, dt.time(9, 15), tzinfo=M.IST)


def fill_today(symbols, log=print, history=None, budget=None, save=B.save, now=None):
    """Download today's 5-minute candles so far for `symbols` (in order of importance) from the broker.
    Skips symbols already filled today. Returns how many were filled."""
    b = AN.history_broker() if history is None else None
    if history is None and b is None:
        STATE["retry_at"] = time.time() + RETRY_AFTER      # the broker is still connecting
        return 0
    budget = budget or b.history_budget()
    now = now or M.now_ist()
    start = _session_open(now.date())
    if now <= start:
        return 0
    d = _usage()
    done = set(d.get("filled") or [])
    refused = d.get("refused") or {}
    todo = [s for s in symbols if s not in done and refused.get(s, 0) < TRIES]
    STATE.update(today=now.date().isoformat(), wanted=len(symbols), filled=len(done & set(symbols)), running=True, error=None,
                 broker=b.name if b else "test")
    n = 0

    def one(sym):
        nonlocal n
        df = _get(sym, "5m", start.timestamp(), now.timestamp(), budget, history)
        if df is not None and len(df):
            save(sym, "5m", df)
        with _LOCK:
            d = _usage()
            d.setdefault("filled", []).append(sym)
            _save_usage(d)
        n += 1
        STATE["filled"] += 1
    try:
        left = _each(todo, one, lambda: _get("NIFTY", "5m", start.timestamp(), now.timestamp(), budget, history))
        if left:
            with _LOCK:
                d = _usage()
                r = d.setdefault("refused", {})
                r.update({s: r.get(s, 0) + 1 for s in left})
                _save_usage(d)
            STATE["retry_at"] = time.time() + RETRY_AFTER
            log(f"panchasutra: the broker gave no candles for {len(left)} stocks ({', '.join(left[:6])}); the rest are in")
    except BudgetSpent:
        STATE["error"] = "today's request allowance for history is used up; the rest use Yahoo's delayed candles for the morning"
        log(f"panchasutra: broker history allowance used up after {n} stocks")
    except Exception as e:
        STATE["error"] = str(e)[:160]
        STATE["retry_at"] = time.time() + RETRY_AFTER
        log(f"panchasutra: broker history stopped after {n} stocks, going on in {int(RETRY_AFTER / 60)} minutes: {e}")
    finally:
        STATE["running"] = False
        STATE["done_at"] = time.time()          # scans read the filled candles: a scan carried forward runs again
    return n


def _span(sym, tf, start, end, budget, history, days):
    """One symbol's candles between two datetimes, in requests of at most `days` days (newest first)."""
    out, hi = [], end
    while hi > start:
        lo = max(start, hi - dt.timedelta(days=days))
        df = _get(sym, tf, lo.timestamp(), hi.timestamp(), budget, history)
        if df is not None and len(df):
            out.append(df)
        hi = lo
    return pd.concat(out).sort_index().pipe(lambda d: d[~d.index.duplicated(keep="last")]) if out else None


def intraday_history(symbols, log=print, history=None, budget=None, save=B.save, now=None, span=None):
    """Brokers with a big enough allowance: about 6 months of hourly and 1 month of 5-minute candles."""
    b = AN.history_broker() if history is None else None
    if history is None and (b is None or not b.deep_history()):
        return 0
    budget = budget or b.history_budget()
    span = span or (b.history_span if b else {}) or {}
    tfs = b.history_tfs if b else ("60m", "5m")
    now = now or M.now_ist()
    n = 0

    def one(sym):
        nonlocal n
        if "60m" in tfs:
            h = _span(sym, "60m", now - dt.timedelta(days=200), now, budget, history, span.get("60m", 100))
            if h is not None and len(h):
                save(sym, "60m", h)
        if "5m" in tfs:
            m5 = _span(sym, "5m", now - dt.timedelta(days=30), now, budget, history, span.get("5m", 30))
            if m5 is not None and len(m5):
                save(sym, "5m", m5)
        n += 1
    try:
        _each(symbols, one, lambda: _get("NIFTY", tfs[0], (now - dt.timedelta(days=5)).timestamp(), now.timestamp(), budget, history))
    except BudgetSpent:
        log(f"panchasutra: broker history allowance used up after {n} stocks")
    except Exception as e:
        log(f"panchasutra: broker intraday history stopped: {e}")
    return n


def filled_today():
    return set(_usage().get("filled") or [])


DEEP = DIR / "broker_deep_history.txt"
PRIME = DEEP                     # older name


def deep_history_due():
    """Weekly, with a broker whose allowance is big enough: refresh the past intraday candles from the broker."""
    b = AN.history_broker()
    if b is None or not b.deep_history():
        return False
    try:
        who, last = DEEP.read_text().split()
        if who != b.id:
            return True
        last = dt.date.fromisoformat(last)
    except Exception:
        return True
    return (M.now_ist().date() - last).days >= 7


def mark_deep_history():
    b = AN.history_broker()
    DEEP.write_text(f"{b.id if b else 'broker'} {M.now_ist().date().isoformat()}")


prime_history_due, mark_prime_history = deep_history_due, mark_deep_history


def daily_history(symbols, log=print, history=None, budget=None, save=B.save, now=None, days=400):
    """Daily candles (about 400 calendar days, so 250+ trading days) from the broker in use, for stocks with too
    little stored history. Returns the symbols it filled; the caller fetches the rest from Yahoo."""
    b = AN.history_broker() if history is None else None
    if history is None and (b is None or "1d" not in b.history_tfs):
        return []
    budget = budget or b.history_budget()
    span = (b.history_span if b else {}) or {}
    now = now or M.now_ist()
    done = []

    def one(sym):
        d = _span(sym, "1d", now - dt.timedelta(days=days), now, budget, history, span.get("1d", 365))
        if d is not None and len(d):
            save(sym, "1d", d)
            done.append(sym)
    try:
        _each(symbols, one, lambda: _get("NIFTY", "1d", (now - dt.timedelta(days=10)).timestamp(), now.timestamp(), budget, history))
    except BudgetSpent:
        log(f"panchasutra: broker history allowance used up after {len(done)} stocks")
    except Exception as e:
        log(f"panchasutra: broker daily history stopped: {e}")
    return done
