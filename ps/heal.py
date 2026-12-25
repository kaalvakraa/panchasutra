"""Self-healing for the prices the scans use. It repairs data, switches price sources and retrains the model;
it never changes the app's own code.

What it watches and what it does:

* Bad prices from the broker: a price that jumps more than JUMP from the last good one is held back. If the next
  prices confirm the new level it was a real move and is let through; if they go back, the jump was a bad print
  and is dropped. A zero or negative price is dropped.
* A silent stream: when no stock has had a new price for SILENT seconds during market hours, the broker connection
  is restarted and the intraday scan uses Yahoo's (delayed) candles until the broker has sent prices steadily again.
* A stuck stock: when one stock's price and volume stop changing for STUCK seconds while the rest move, it is marked
  suspect and its missing candles are filled from Yahoo.
* Gaps: minutes with no prices inside today's live candles are filled from Yahoo's 5-minute candles when it has them.
* Disagreeing sources: a stock whose broker candles differ from Yahoo's by more than APART is marked suspect, and
  at the end of day a stock whose NSE close differs from Yahoo's by more than APART_EOD is marked suspect.
* Suspect signals: a hit on a suspect stock is marked with the reason (or, with the "hold" setting, held back).
* Model drift: when the features the SHAP model sees have shifted from what it was trained on, or its recent hit
  rate has dropped, it is retrained and the change is described.

Every action is written to the health log (data/ps/health/<day>.jsonl) and shown in the app's Health section."""
import json
import threading
import time
from collections import deque

import numpy as np
import pandas as pd

from sm import market as M

from .data import DIR

LOG_DIR = DIR / "health"
LOG_DIR.mkdir(parents=True, exist_ok=True)

JUMP = 0.08          # a move this large from the last good price needs confirming
CONFIRM = 0.015      # the next price within this of the held one confirms it
SILENT = 60          # seconds with no new price from any stock: the stream is down
BACK_AFTER = 120     # seconds of steady prices before the broker is trusted again
STUCK = 600          # seconds one stock's price and volume stay the same while the others move
APART = 0.015        # broker and Yahoo 5-minute closes this far apart (median of the overlapping candles)
APART_EOD = 0.03     # NSE and Yahoo closes this far apart at the end of day
SUSPECT_FOR = 30 * 60

EVENTS = deque(maxlen=500)
COUNTS = {}
SUSPECT = {}         # symbol -> {"why", "since", "kind", "until"}
SOURCES = {"broker": {"state": "unknown", "since": None, "why": None},
           "yahoo": {"state": "ok", "since": None, "why": None},
           "nse": {"state": "unknown", "since": None, "why": None}}
_LOCK = threading.RLock()
_GUARD = {}          # symbol -> {"good": price, "held": [(t, ltp, vol)], "changed": time, "key": (ltp, vol)}
_FEED = {"last_tick": 0.0, "steady_since": None, "down_since": None, "restarted": 0.0, "checked": 0.0}
_FILL = {}           # symbol -> last time a Yahoo refill was asked for
_DAY = {"d": None}


# ----------------------------------------------------------------------------- settings and the log
def settings():
    from . import scanner as SC
    s = SC.settings()
    return {"on": bool(s.get("heal", True)), "hold": bool(s.get("heal_hold", False))}


def on():
    return settings()["on"]


def _new_day(day):
    if _DAY["d"] != day:
        _DAY["d"] = day
        _GUARD.clear()
        _FILL.clear()
        _FILLED.clear()
        _FILLED_SEEN.clear()
        SUSPECT.clear()
        COUNTS.clear()
        _FEED.update(last_tick=0.0, steady_since=None, down_since=None, clock_told=0.0)


def event(kind, what, done, symbol=None, source=None, level="repair", now=None, **extra):
    """Record one healing event. kind: a short id; what: what went wrong; done: what was done about it."""
    t = now if now is not None else time.time()
    e = {"t": round(t, 1), "time": pd.Timestamp(t, unit="s", tz="UTC").tz_convert(M.IST).strftime("%H:%M:%S"),
         "kind": kind, "level": level, "symbol": symbol, "source": source, "what": what, "done": done, **extra}
    with _LOCK:
        EVENTS.append(e)
        COUNTS[kind] = COUNTS.get(kind, 0) + 1
    try:
        day = pd.Timestamp(t, unit="s", tz="UTC").tz_convert(M.IST).date()
        with open(LOG_DIR / f"{day.isoformat()}.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(e) + "\n")
    except OSError:
        pass
    return e


def mark_suspect(sym, why, kind="intraday", now=None, until=None):
    t = now if now is not None else time.time()
    with _LOCK:
        cur = SUSPECT.get(sym)
        SUSPECT[sym] = {"why": why, "since": cur["since"] if cur and cur["why"] == why else t, "kind": kind,
                        "until": until if until is not None else t + SUSPECT_FOR}


def clear_suspect(sym, kind=None):
    with _LOCK:
        cur = SUSPECT.get(sym)
        if cur and (kind is None or cur["kind"] == kind):
            SUSPECT.pop(sym, None)


def suspect(sym, kind="intraday", now=None):
    """Why this stock's prices are in doubt now, or None."""
    if not on():
        return None
    t = now if now is not None else time.time()
    with _LOCK:
        cur = SUSPECT.get(sym)
        if not cur:
            return None
        if cur["until"] < t:
            SUSPECT.pop(sym, None)
            return None
        if cur["kind"] not in (kind, "any"):
            return None
        return cur["why"]


def reset():
    """Forget everything (a new day, or a test)."""
    _DAY["d"] = None
    _new_day("reset")
    _DAY["d"] = None
    with _LOCK:
        EVENTS.clear()
    for k, v in SOURCES.items():
        v.update(state="ok" if k == "yahoo" else "unknown", since=None, why=None)
    _FEED.update(restarted=0.0, checked=0.0)


# ----------------------------------------------------------------------------- bad prices
def guard(sym, ltp, vol, t, now=None):
    """Prices to pass on to the candles for one price received: [] (held or dropped), [(t, ltp, vol)], or more
    than one when a held price is confirmed. With healing off, the price is passed on as it came."""
    if not on():
        return [(t, ltp, vol)]
    if ltp is None or ltp != ltp:
        return []
    if ltp <= 0:
        event("bad_price", f"{sym}: the broker sent a price of {ltp}", "dropped it", symbol=sym, source="broker", now=now or t)
        return []
    with _LOCK:
        g = _GUARD.setdefault(sym, {"good": None, "held": [], "changed": t, "key": None})
        key = (ltp, vol)
        if key != g["key"]:
            g["key"], g["changed"] = key, t
            if SUSPECT.get(sym, {}).get("why", "").startswith("no new prices"):
                SUSPECT.pop(sym, None)
                event("stock_back", f"{sym}: prices are moving again", "using its live prices again", symbol=sym,
                      source="broker", level="info", now=now or t)
        good = g["good"]
        if good is None:
            g["good"] = ltp
            return [(t, ltp, vol)]
        if g["held"]:
            hp = g["held"][0][1]
            if abs(ltp / hp - 1) <= CONFIRM:              # the new level holds: it was a real move
                out = g["held"] + [(t, ltp, vol)]
                g["held"] = []
                g["good"] = ltp
                event("big_move", f"{sym} moved {hp / good - 1:+.1%} at once", "checked against the next price, which agreed; kept it",
                      symbol=sym, source="broker", level="info", now=now or t)
                return out
            if abs(ltp / good - 1) <= JUMP:              # back to where it was: the jump was a bad print
                bad = g["held"]
                g["held"] = []
                g["good"] = ltp
                event("bad_price", f"{sym}: a price of {bad[0][1]} ({bad[0][1] / good - 1:+.1%}) did not match the prices around it",
                      f"dropped {len(bad)} bad price{'s' if len(bad) > 1 else ''}", symbol=sym, source="broker", now=now or t)
                return [(t, ltp, vol)]
            g["held"] = [(t, ltp, vol)]                   # another jump: hold this one instead
            return []
        if abs(ltp / good - 1) > JUMP:
            g["held"] = [(t, ltp, vol)]
            return []
        g["good"] = ltp
        return [(t, ltp, vol)]


# ----------------------------------------------------------------------------- the feed
def broker_ok(now=None):
    """False while the broker's stream is down or not yet steady again after a restart."""
    if not on():
        return True
    return SOURCES["broker"]["state"] not in ("down", "recovering")


def _reconnect():
    try:
        from lab import prices as AN
        fn = getattr(AN, "reconnect", None)
        if fn:
            fn()
    except Exception:
        pass


def watch(now=None, snapshot=None, market_open=None, broker_on=None, reconnect=_reconnect, fetch=None):
    """Look at the live feed (called every few seconds by the live loop). `snapshot` is {sym: {"ltp", "vol", "t"}}."""
    if not on():
        return
    t = now if now is not None else time.time()
    if market_open is None:
        market_open = M.market_status(M.now_ist()) == "open"
    if broker_on is None:
        from lab import prices as AN
        broker_on = AN.enabled() and AN.STATUS.get("state") in ("live", "reconnecting", "connecting")
    _new_day(pd.Timestamp(t, unit="s", tz="UTC").tz_convert(M.IST).date())
    if not market_open or not broker_on:
        if not broker_on:
            SOURCES["broker"].update(state="off", why=None)
        return
    if snapshot is None:
        from lab import prices as AN
        snapshot = AN.snapshot()
    newest = max((k.get("t") or 0 for k in snapshot.values()), default=0)
    _FEED["last_tick"] = max(_FEED["last_tick"], newest)
    b = SOURCES["broker"]
    off = _clock_off(t)
    quiet = t - off - _FEED["last_tick"] if _FEED["last_tick"] else None
    if quiet is not None and quiet > SILENT:
        if b["state"] != "down":
            b.update(state="down", since=t, why=f"no new price for {int(quiet)} seconds")
            _FEED["steady_since"] = None
            event("stream_down", f"the broker sent no new price for {int(quiet)} seconds", "restarted the connection; the scans use Yahoo's candles meanwhile",
                  source="broker", now=t)
            _FEED["restarted"] = t
            reconnect()
        elif t - _FEED["restarted"] > 300:
            _FEED["restarted"] = t
            event("stream_down", f"the broker is still silent after {int((t - b['since']) / 60)} minutes", "restarted the connection again",
                  source="broker", now=t)
            reconnect()
        return
    if b["state"] in ("down", "recovering"):
        if _FEED["steady_since"] is None:
            _FEED["steady_since"] = t
            b.update(state="recovering")
        elif t - _FEED["steady_since"] >= BACK_AFTER:
            gone = int((t - (b["since"] or t)) / 60)
            b.update(state="ok", since=t, why=None)
            event("stream_back", f"the broker has sent prices steadily for {BACK_AFTER // 60} minutes after {gone} minutes down",
                  "switched the scans back to the broker's live candles", source="broker", level="info", now=t)
    elif b["state"] != "ok":
        b.update(state="ok", since=t, why=None)
    # one stuck stock while the rest move
    if t - _FEED["checked"] < 15:
        return
    _FEED["checked"] = t
    with _LOCK:
        ages = {s: t - g["changed"] for s, g in _GUARD.items()}
    if len(ages) < 3:
        return
    typical = float(np.median(list(ages.values())))
    if typical > 120:
        return
    for s, age in ages.items():
        if age > STUCK and not (SUSPECT.get(s, {}).get("why", "").startswith("no new prices")):
            mark_suspect(s, f"no new prices for {int(age / 60)} minutes", now=t, until=t + 3600)
            event("stock_stuck", f"{s}: price and volume have not changed for {int(age / 60)} minutes while other stocks move",
                  "marked its signals as suspect and asked Yahoo for its candles", symbol=s, source="broker", now=t)
            refill([s], now=t, fetch=fetch)


CLOCK_WARN = 45.0          # seconds the PC's clock may be off before the user is told


def _clock_off(now):
    """This computer's clock against the exchange's, and a note in Health (once an hour) when it is well off."""
    try:
        from .feed.hub import HUB
        off = HUB.clock_off()
    except Exception:
        return 0.0
    if abs(off) >= CLOCK_WARN and now - _FEED.get("clock_told", 0.0) > 3600:
        _FEED["clock_told"] = now
        event("pc_clock", f"this computer's clock is {clock_words(off)}", "measured the prices by the exchange's time; set the clock in "
              "Windows: Settings > Time and language > Date and time > Sync now", level="guard", now=now)
    return off if abs(off) >= 5 else 0.0


def clock_words(off):
    n = abs(off)
    return (f"{n / 60:.0f} minutes" if n >= 90 else f"{n:.0f} seconds") + (" fast" if off > 0 else " slow")


def refill(symbols, now=None, fetch=None):
    """Ask Yahoo for today's 5-minute candles of these stocks (at most once every 10 minutes per stock), in the
    background. The candles fill the live candles' gaps in data.intraday_5m."""
    t = now if now is not None else time.time()
    todo = [s for s in symbols if t - _FILL.get(s, 0) > 600]
    if not todo:
        return []
    for s in todo:
        _FILL[s] = t
    if fetch is None:
        from . import data as D

        def fetch(syms):
            for s in syms:
                D.fetch(s, "5m", "1d", log=lambda *a: None)
        threading.Thread(target=fetch, args=(todo,), daemon=True).start()
    else:
        fetch(todo)
    return todo


# ----------------------------------------------------------------------------- candles
_FILLED = {}          # symbol -> candles filled from stored candles since the last scan
_FILLED_SEEN = {}     # symbol -> how many were already reported today


FILL_VER = {"n": 0}   # goes up whenever candles were filled in (scans that would otherwise be carried run again)


def note_filled(sym, n):
    with _LOCK:
        _FILLED[sym] = n
        FILL_VER["n"] += 1


def take_filled():
    """Stocks with newly filled candles since they were last reported: {symbol: new count}."""
    with _LOCK:
        new = {s: n - _FILLED_SEEN.get(s, 0) for s, n in _FILLED.items() if n > _FILLED_SEEN.get(s, 0)}
        _FILLED_SEEN.update({s: _FILLED[s] for s in new})
        _FILLED.clear()
    return new


SPOT = 5            # stocks a minute whose Yahoo candles are fetched just to check the broker against them
_SPOT = {"i": 0}


def sweep(symbols, bars_fn, now=None, stored_fn=None, fetch=None):
    """Every minute in market hours: ask Yahoo to refill stocks with gaps in today's live candles, fetch a few more
    stocks in turn as spot checks, and compare the broker's 5-minute closes with Yahoo's where both exist."""
    if not on():
        return {"gaps": [], "apart": []}
    from . import data as D
    t = now if now is not None else time.time()
    stored_fn = stored_fn or (lambda s: D._load(s, "5m"))
    holes, apart = [], []
    for s in symbols:
        try:
            lv = bars_fn(s)
        except Exception:
            continue
        g = gaps(lv, t)
        if g:
            holes.append(s)
        if lv is not None and len(lv):
            try:
                st = stored_fn(s)
            except Exception:
                st = None
            d = check_sources(s, D._resample(lv, "5min"), st, now=t)
            if d is not None and d > APART:
                apart.append(s)
    asked = refill(holes, now=t, fetch=fetch)
    syms = sorted(symbols)
    if syms:
        i = _SPOT["i"] % len(syms)
        spot = (syms[i:] + syms[:i])[:SPOT]
        _SPOT["i"] = i + SPOT
        refill([s for s in spot if s not in holes], now=t, fetch=fetch)
    if asked:
        event("gaps_found", f"today's live candles have gaps for {len(asked)} stock{'s' if len(asked) > 1 else ''}"
              f" ({', '.join(asked[:5])}{'…' if len(asked) > 5 else ''})", "asked Yahoo for their candles to fill them",
              source="broker", now=t)
    return {"gaps": holes, "apart": apart}

def gaps_raw(minutes, now, min_gap=3):
    """gaps() on today's 1-minute bar starts as epoch seconds (sorted), without building a table: [(start epoch, minutes)]."""
    if not len(minutes):
        return []
    m = np.asarray(minutes, dtype=np.int64)
    day0 = (int(m[-1]) + 19800) // 86400 * 86400 - 19800
    end = min(int(now) // 60 * 60, day0 + 15 * 3600 + 29 * 60)
    m = m[m <= end]
    if not len(m):
        return []
    out = []
    step = np.diff(m) // 60 - 1                  # missing minutes between two bars
    for i in np.flatnonzero(step >= min_gap):
        out.append((int(m[i]) + 60, int(step[i])))
    tail = (end - int(m[-1])) // 60              # minutes missing after the last bar, up to `end`
    if tail >= min_gap and tail - 1 > min_gap:
        out.append((int(m[-1]) + 60, int(tail)))
    return out


def _closes5(minutes, closes):
    """5-minute closes (the last 1-minute close in each 5-minute slot from 09:15) from raw 1-minute bars: {slot start: close}."""
    out = {}
    for t, c in zip(minutes, closes):
        off = (t + 19800) % 86400 - 33300
        out[t - off % 300] = c
    return out


_STORED5 = {}         # symbol -> (stored table, {slot start epoch: close} for its last day): today's stored closes, cut once


def _stored_closes(sym, stored):
    hit = _STORED5.get(sym)
    if hit is not None and hit[0] is stored:
        return hit[1]
    d = {}
    if stored is not None and len(stored):
        idx = stored.index
        last_day = idx[-1].normalize()
        part = stored[idx >= last_day]
        d = dict(zip((int(x.timestamp()) for x in part.index), part["close"].to_numpy(dtype=float).tolist()))
    _STORED5[sym] = (stored, d)
    return d


def sweep_raw(symbols, raw_fn, now=None, stored_fn=None, fetch=None):
    """sweep() without tables: raw_fn(sym) -> (sorted minute starts, closes) of today's live 1-minute bars. The same
    checks (gaps refilled from Yahoo, spot checks, broker against Yahoo closes), about 20 times cheaper."""
    if not on():
        return {"gaps": [], "apart": []}
    from . import data as D
    t = now if now is not None else time.time()
    stored_fn = stored_fn or (lambda s: D._load(s, "5m"))
    holes, apart = [], []
    from . import cpu
    for s in symbols:
        cpu.gate()
        mins, closes = raw_fn(s)
        if not mins:
            continue
        if gaps_raw(mins, t):
            holes.append(s)
        try:
            st = _stored_closes(s, stored_fn(s))
        except Exception:
            st = {}
        lv5 = _closes5(mins, closes)
        if len(lv5) < 2 or not st:
            continue
        slots = sorted(lv5)[:-1]                           # the forming candle is left out
        both = [k for k in slots if k in st][-12:]
        if len(both) < 3:
            continue
        diff = float(np.median([abs(lv5[k] / st[k] - 1) for k in both]))
        cur = SUSPECT.get(s, {}).get("why", "")
        if diff > APART:
            apart.append(s)
            if not cur.startswith("broker and Yahoo"):
                mark_suspect(s, f"broker and Yahoo prices differ by {diff:.1%}", now=t, until=t + 3600)
                event("sources_apart", f"{s}: the broker's candles differ from Yahoo's by {diff:.1%}",
                      "marked its signals as suspect until they agree again", symbol=s, source="broker", now=t)
        elif cur.startswith("broker and Yahoo"):
            clear_suspect(s)
            event("sources_agree", f"{s}: the broker's and Yahoo's candles agree again", "cleared the suspect mark",
                  symbol=s, level="info", now=t)
    asked = refill(holes, now=t, fetch=fetch)
    syms = sorted(symbols)
    if syms:
        i = _SPOT["i"] % len(syms)
        spot = (syms[i:] + syms[:i])[:SPOT]
        _SPOT["i"] = i + SPOT
        refill([x for x in spot if x not in holes], now=t, fetch=fetch)
    if asked:
        event("gaps_found", f"today's live candles have gaps for {len(asked)} stock{'s' if len(asked) > 1 else ''}"
              f" ({', '.join(asked[:5])}{'…' if len(asked) > 5 else ''})", "asked Yahoo for their candles to fill them",
              source="broker", now=t)
    return {"gaps": holes, "apart": apart}


def gaps(live_1m, now, min_gap=3):
    """Runs of at least `min_gap` missing minutes inside today's live candles, up to `now`: [(start, minutes)]."""
    if live_1m is None or not len(live_1m):
        return []
    idx = live_1m.index
    end = pd.Timestamp(now, unit="s", tz="UTC").tz_convert(M.IST).floor("min") if not isinstance(now, pd.Timestamp) else now.floor("min")
    end = min(end, idx[-1].normalize() + pd.Timedelta(hours=15, minutes=29))
    full = pd.date_range(idx[0], end, freq="1min")
    have = set(idx)
    out, run = [], None
    for m in full:
        if m in have:
            if run and run[1] >= min_gap:
                out.append(tuple(run))
            run = None
        else:
            run = [m, 1] if run is None else [run[0], run[1] + 1]
    if run and run[1] >= min_gap and end - run[0] > pd.Timedelta(minutes=min_gap):
        out.append(tuple(run))
    return out


def fill_5m(lv, stored, first_full):
    """Today's 5-minute candles from the live feed, with slots the feed missed (or had only part of) taken from the
    stored candles (Yahoo). Returns (candles, number of slots filled)."""
    if stored is None or not len(stored) or lv is None or not len(lv):
        return lv, 0
    day = lv.index[-1].date()
    st = stored[(stored.index.date == day) & (stored.index >= first_full) & (stored.index < lv.index[-1])]
    missing = st.index.difference(lv.index)
    if not len(missing):
        return lv, 0
    out = pd.concat([lv, st.loc[missing]]).sort_index()
    return out, len(missing)


def check_sources(sym, lv5, stored, now=None, min_overlap=3):
    """Compare the broker's 5-minute closes with Yahoo's for the candles both have today. Marks the stock suspect
    (and logs it once) when they differ by more than APART; clears it when they agree again."""
    if lv5 is None or stored is None or not len(lv5) or not len(stored):
        return None
    day = lv5.index[-1].date()
    st = stored[stored.index.date == day]
    both = lv5.index[:-1].intersection(st.index)          # the forming candle is left out
    if len(both) < min_overlap:
        return None
    both = both[-12:]
    diff = float(np.median(np.abs(lv5.loc[both, "close"].to_numpy() / st.loc[both, "close"].to_numpy() - 1)))
    cur = SUSPECT.get(sym, {}).get("why", "")
    if diff > APART:
        if not cur.startswith("broker and Yahoo"):
            mark_suspect(sym, f"broker and Yahoo prices differ by {diff:.1%}", now=now, until=(now or time.time()) + 3600)
            event("sources_apart", f"{sym}: the broker's candles differ from Yahoo's by {diff:.1%}",
                  "marked its signals as suspect until they agree again", symbol=sym, source="broker", now=now)
    elif cur.startswith("broker and Yahoo"):
        clear_suspect(sym)
        event("sources_agree", f"{sym}: the broker's and Yahoo's candles agree again", "cleared the suspect mark",
              symbol=sym, level="info", now=now)
    return diff


def check_eod(symbols, today, load=None, now=None):
    """After the end-of-day refresh: compare each stock's daily close (NSE, or Yahoo's daily bar) with the close of
    Yahoo's last 5-minute candle of the day. Far apart: marked suspect for the end-of-day scan."""
    if not on():
        return []
    if load is None:
        from . import data as D
        load = D._load
    bad = []
    for s in symbols:
        try:
            d, m5 = load(s, "1d"), load(s, "5m")
        except Exception:
            continue
        if d is None or m5 is None or not len(d) or not len(m5):
            continue
        d = d[pd.DatetimeIndex(d.index).date == today]
        m5 = m5[m5.index.date == today]
        if not len(d) or not len(m5):
            continue
        a, b = float(d["close"].iloc[-1]), float(m5["close"].iloc[-1])
        if b > 0 and abs(a / b - 1) > APART_EOD:
            bad.append((s, a / b - 1))
            mark_suspect(s, f"daily close {a:g} differs from the last 5-minute close {b:g} by {a / b - 1:+.1%}", kind="eod",
                         now=now, until=(now or time.time()) + 20 * 3600)
    if bad:
        event("eod_apart", f"{len(bad)} stock{'s' if len(bad) > 1 else ''} had a daily close far from the day's last candle"
              f" ({', '.join(s for s, _ in bad[:5])}{'…' if len(bad) > 5 else ''})",
              "marked their end-of-day signals as suspect", source="nse", now=now, stocks=[s for s, _ in bad])
    return bad


def source_state(name, state, why=None, now=None):
    """A price source's state from outside (NSE's refresh): logs a change."""
    t = now if now is not None else time.time()
    cur = SOURCES.setdefault(name, {"state": "unknown", "since": None, "why": None})
    if cur["state"] == state:
        return
    old = cur["state"]
    cur.update(state=state, since=t, why=why)
    if state == "down":
        event(f"{name}_down", why or f"{name} did not answer", "used Yahoo instead" if name != "yahoo" else "it is tried again by itself",
              source=name, now=t)
    elif old == "down":
        event(f"{name}_back", f"{name} is answering again", f"using {name} again", source=name, level="info", now=t)


# ----------------------------------------------------------------------------- signals
def guard_hits(hits, kind, now=None):
    """Mark (or, with the hold setting, take out) the hits on stocks whose prices are in doubt.
    Returns (hits to keep, hits held back)."""
    if not on():
        return hits, []
    hold = settings()["hold"]
    keep, held = [], []
    for h in hits:
        why = suspect(h["symbol"], kind, now=now)
        if not why:
            keep.append(h)
            continue
        h.setdefault("details", {})["suspect"] = why
        (held if hold else keep).append(h)
    return keep, held


# ----------------------------------------------------------------------------- model drift
def psi(expected, actual, edges):
    """Population stability index of `actual` against `expected`, over the bins `edges`."""
    e = np.histogram(expected, bins=edges)[0].astype(float) if expected is not None else None
    a = np.histogram(actual, bins=edges)[0].astype(float)
    if e is None or a.sum() == 0 or e.sum() == 0:
        return None
    e, a = e / e.sum(), a / a.sum()
    e, a = np.clip(e, 1e-4, None), np.clip(a, 1e-4, None)
    return float(np.sum((a - e) * np.log(a / e)))


def psi_from_shares(shares, actual, edges):
    a = np.histogram(actual, bins=edges)[0].astype(float)
    if a.sum() == 0:
        return None
    e = np.clip(np.asarray(shares, float), 1e-4, None)
    a = np.clip(a / a.sum(), 1e-4, None)
    return float(np.sum((a - e) * np.log(a / e)))


def drift(model, X_recent, X_lab=None, y_lab=None, psi_limit=0.25, auc_drop=0.07, min_rows=200):
    """{"drift": bool, "why": [...], "features": [(name, psi)]} for a model with a saved training distribution."""
    from . import xai as XAI
    out = {"drift": False, "why": [], "features": [], "auc_recent": None}
    dist = (model or {}).get("dist") or {}
    if X_recent is None or len(X_recent) < min_rows:
        return out
    for j, name in enumerate(model.get("features") or []):
        d = dist.get(name)
        if not d:
            continue
        p = psi_from_shares(d["shares"], X_recent[:, j], np.asarray(d["edges"], float))
        if p is not None:
            out["features"].append((name, round(p, 3)))
    out["features"].sort(key=lambda x: -x[1])
    big = [f for f in out["features"] if f[1] > psi_limit]
    if big:
        out["drift"] = True
        out["why"].append("the market looks different from the training data in " + ", ".join(n for n, _ in big[:3]))
    if y_lab is not None and len(y_lab) >= min_rows and model.get("auc") is not None and 0 < y_lab.mean() < 1:
        a = XAI.auc(y_lab, XAI.margin(model, X_lab))
        out["auc_recent"] = round(a, 3)
        if a < model["auc"] - auc_drop:
            out["drift"] = True
            out["why"].append(f"its recent hit rate fell (AUC {a:.2f} against {model['auc']:.2f} when trained)")
    return out


def check_drift(kind, symbols=None, log=print, retrain=True, now=None):
    """Compare the recent market with the model's training data; retrain when it has drifted and log what changed."""
    from . import data as D
    from . import xai as XAI
    if not on():
        return None
    m = XAI.load(kind)
    if not m or not m.get("dist"):
        return None
    symbols = symbols if symbols is not None else D.universe()["cash"]
    rec = XAI.recent_rows(kind, symbols, since=m.get("trained"))
    if rec is None:
        return None
    X, X_lab, y_lab = rec
    r = drift(m, X, X_lab, y_lab)
    if not r["drift"]:
        return r
    old_imp = XAI.importance(m, X)
    if not retrain:
        event("model_drift", f"the {kind} explanation model has drifted: {'; '.join(r['why'])}", "noted it (retraining is off)",
              source="model", now=now, features=r["features"][:5])
        return r
    if XAI.STATE["training"]:
        return r
    XAI.STATE["training"] = kind
    try:
        XAI.train(kind, symbols=symbols, log=log)
    except Exception as e:
        XAI.STATE["training"], XAI.STATE["progress"] = None, ""
        event("model_drift", f"the {kind} explanation model has drifted: {'; '.join(r['why'])}", f"tried to retrain but could not: {e}",
              source="model", now=now)
        return r
    XAI.STATE["training"], XAI.STATE["progress"] = None, ""
    new = XAI.load(kind)
    new_imp = XAI.importance(new, X)
    r["change"] = describe_change(old_imp, new_imp, m, new)
    event("model_drift", f"the {kind} explanation model has drifted: {'; '.join(r['why'])}",
          "retrained it. " + r["change"], source="model", now=now, features=r["features"][:5])
    return r


def describe_change(old_imp, new_imp, old, new):
    """Words on how the retrained model leans differently: the features that rose or fell most in importance."""
    from . import xai as XAI
    label = {k: lab for k, lab, *_ in XAI.FEATURES}
    keys = sorted(set(old_imp) | set(new_imp))
    tot_o = sum(old_imp.values()) or 1
    tot_n = sum(new_imp.values()) or 1
    ch = sorted(((new_imp.get(k, 0) / tot_n - old_imp.get(k, 0) / tot_o, k) for k in keys), reverse=True)
    up = [f"{label.get(k, k)} ({d:+.0%})" for d, k in ch[:2] if d > 0.01]
    down = [f"{label.get(k, k)} ({d:+.0%})" for d, k in ch[::-1][:2] if d < -0.01]
    parts = []
    if up:
        parts.append("It now leans more on " + " and ".join(up))
    if down:
        parts.append("less on " + " and ".join(down))
    s = ", ".join(parts) + "." if parts else "What it leans on is about the same."
    if old.get("auc") is not None and new.get("auc") is not None:
        s += f" Test AUC {old['auc']:.2f} before, {new['auc']:.2f} after."
    return s[0].upper() + s[1:]


# ----------------------------------------------------------------------------- for the app
def view(limit=200):
    s = settings()
    t = time.time()
    with _LOCK:
        sus = [{"symbol": k, **v} for k, v in SUSPECT.items() if v["until"] >= t]
        ev = list(EVENTS)[-limit:][::-1]
        counts = dict(COUNTS)
    if not ev:
        ev = _read_today(limit)
    return {"on": s["on"], "hold": s["hold"], "sources": SOURCES, "suspect": sorted(sus, key=lambda x: -x["since"]),
            "events": ev, "counts": counts}


def _read_today(limit):
    p = LOG_DIR / f"{M.now_ist().date().isoformat()}.jsonl"
    try:
        lines = p.read_text(encoding="utf-8").splitlines()[-limit:]
        return [json.loads(x) for x in lines][::-1]
    except (OSError, ValueError):
        return []
