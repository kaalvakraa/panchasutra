"""Today's prices for the NSE cash 2000 list (ps/nse2000.py), from the broker you are logged in to: on a trading day from
09:16 until NSE's own file of the day is here. Prices only: 50 stocks a request, inside the broker's own limits
(ps/feed/budget.py), and nothing is kept on disk. Until 15:30 today's candle is unfinished and every answer says so."""
import copy
import datetime as dt
import time

import numpy as np

from sm import market as M

FROM = 9 * 60 + 16                      # the first minute is over
CLOSE = 15 * 60 + 30
FRESH = 120                             # seconds: a second run within them uses the same prices
LEAST = 0.5                             # a round that brought fewer than half of the stocks is not used
_LAST = {"key": None, "at": 0.0, "rows": None}


class NoPrices(Exception):
    """Why today's prices could not be had, in words for the screen."""


def wanted(newest, now=None):
    """Is there a session of today that the files do not have yet?"""
    now = now or M.now_ist()
    return M.is_trading_day(now.date()) and now.hour * 60 + now.minute >= FROM and (newest is None or newest < now.date())


def final(now=None):
    now = now or M.now_ist()
    return now.hour * 60 + now.minute >= CLOSE + 2


def source():
    """(broker, its keys, today's login) when it can be asked for the prices of many stocks at once, else NoPrices."""
    from lab import prices as AN
    from .feed.limits import limit
    m = AN.mode()
    b = AN.B.ALL.get(m)
    s = AN._session(m) if b and AN.saved(m) else None
    if b is None or not AN.saved(m):
        raise NoPrices("Connect your broker (Settings) for today's prices.")
    if not s:
        raise NoPrices(f"Log in to {b.name} for today's prices.")
    if not hasattr(b, "sweep") or (limit(m, "prime" if getattr(b, "prime", False) else None).get("quote_batch") or 1) < 25:
        raise NoPrices(f"{b.name} cannot be asked for 2000 prices at once, so today's are not used.")
    return b, AN._keys(m), s


def wires(b, stocks):
    """{symbol: the broker's name for it}. stocks: [{"sym", "series"}]. FYERS writes the series in the name."""
    if b.id == "fyers":
        return {s["sym"]: f"NSE:{s['sym']}-{s['series']}" for s in stocks}
    w = b.wire([s["sym"] for s in stocks])
    return {s["sym"]: w[s["sym"]] for s in stocks if w.get(s["sym"])}


def fetch(stocks, tell=lambda done, total: None, stop=lambda: False, src=None):
    """{symbol: {"open", "high", "low", "ltp", "prev", "vol"}} of today for these stocks."""
    from lab import brokers as B
    from lab import prices as AN
    from .feed import budget as BG
    from .feed import runtime as RT
    b, keys, login = src or source()
    key = (b.id, M.now_ist().date(), len(stocks), stocks[0]["sym"] if stocks else None)
    if _LAST["key"] == key and time.time() - _LAST["at"] < FRESH and not final():
        return _LAST["rows"], b.name, _LAST["at"]
    b = copy.copy(b)                                     # its own pace: the live feed's settings are left alone
    prime = b.id == "fyers" and bool(getattr(b, "prime", False))
    w, out, bad, why, at = list(wires(b, stocks).items()), {}, 0, None, time.time()
    size = 1000 if prime else 50
    bud, now = BG.for_broker(b.id), M.now_ist()
    if bud is not None and not bud.spare(-(-len(w) // size), AN.STATUS.get("polled") or 0, now.hour * 3600 + now.minute * 60 + now.second):
        raise NoPrices(f"What is left of today's requests to {b.name} is kept for the live prices.")
    for i in range(0, len(w), size):
        if stop():
            raise InterruptedError
        tell(i, len(w))
        part = dict(w[i:i + size])
        try:
            with RT.kind("verify", patience=90):
                for batch in b.sweep(keys, login, part, {"prime": prime}):
                    out.update({s: k for s, k in batch if s in part})
            bad = 0
        except B.Later as e:                             # today's allowance: asking on would only be refused
            why = str(e)
            break
        except (B.Refused, ValueError) as e:
            bad, why = bad + 1, str(e)
            if bad >= 3:
                break
    good = {s: k for s, k in out.items() if _whole(k)}
    if len(good) < LEAST * max(1, len(w)):
        raise NoPrices(why or f"{b.name} sent today's prices for only {len(good)} of {len(w)} stocks.")
    if why is None:                                      # a round that was cut short is asked for again by the next run
        _LAST.update(key=key, at=at, rows=good)
    return good, b.name, at


def _whole(k):
    try:
        o, h, lo, c, v = (float(k.get(x) or 0) for x in ("open", "high", "low", "ltp", "vol"))
        prev = float(k.get("prev") or 0)
    except (TypeError, ValueError):
        return False
    return all(np.isfinite(x) and x > 0 for x in (o, h, lo, c, v)) and h >= lo and not (prev > 0 and not 0.6 < c / prev < 1.6)      # as ADJ.morning: no share moves so far from its own previous close in a day


def add(p, day, rows):
    """The table p with today's candles as one more day; p itself stays as it is. A stock with exactly the volume and range of
    the day before has not traded today: its broker still sends yesterday's, and it gets no candle."""
    from . import nse2000 as N
    n = len(p.stocks)
    new = {k: np.full(n, np.nan) for k in ("open", "high", "low", "close", "volume", "value", "prev")}
    for sym, k in rows.items():
        j = p.at.get(sym)
        if j is None:
            continue
        o, c, v = float(k["open"]), float(k["ltp"]), float(k["vol"])
        h, lo = max(float(k["high"]), o, c), min(float(k["low"]), o, c)
        if v == p.volume[-1, j] and h == p.high[-1, j] and lo == p.low[-1, j]:
            continue
        for a, x in (("open", o), ("high", h), ("low", lo), ("close", c), ("volume", v), ("value", v * (h + lo + c) / 3), ("prev", float(k.get("prev") or 0))):
            new[a][j] = x
    cols = {k: np.vstack([getattr(p, k), new[k][None, :]]) for k in new}
    two = {k: cols[k][-2:].copy() for k in cols}
    splits = {j: list(v) for j, v in p.splits.items()}
    for j, found in N._adjust([p.days[-1], day], p.stocks, two).items():             # a split or bonus from today on
        f = found[-1][1]
        for k in ("open", "high", "low", "close"):
            cols[k][:-1, j] *= f
        cols["volume"][:-1, j] /= f
        splits.setdefault(j, []).append((day, f))
    q = N.Panel([*p.days, day], p.stocks, cols, splits)
    q.median = getattr(p, "median", None)
    return q


def nifty(last):
    """Nifty's daily candles up to `last`: the stored ones, and today's from the live price. The last known price stands in
    for a day that is missing, so a strategy's market filter is never blank."""
    import pandas as pd
    from lab import prices as AN
    from . import pinedata as PD
    d = PD._daily("NIFTY")
    if d is None or not len(d) or d.index[-1].date() >= last:
        return d
    k = AN.HUB.get("NIFTY") or {}
    c = float(d["close"].iloc[-1])
    if last == M.now_ist().date() and k.get("ltp") and abs(float(k["ltp"]) / c - 1) < 0.2:
        c = float(k["ltp"])
        o, h, lo = (float(k.get(x) or c) for x in ("open", "high", "low"))
    else:
        o = h = lo = c
    at = pd.Timestamp(dt.datetime.combine(last, dt.time(9, 15))).tz_localize(M.IST)
    row = pd.DataFrame([{x: 0.0 for x in d.columns} | {"open": o, "high": max(o, h, lo, c), "low": min(o, h, lo, c), "close": c}],
                       index=pd.DatetimeIndex([at if d.index.tz is not None else at.tz_localize(None)]))
    return pd.concat([d, row])
