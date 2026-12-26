"""Suggested trade plan for a scanned stock: where to enter, where the stop goes, two targets and a quantity.

The plan follows the signal bar (the latest finished bar of the timeframe the scan uses: 15-minute bars for the
intraday scan, daily bars for the end-of-day scan):

  long  (bullish filters): buy above the signal bar's high; stop under its low; targets 1.5 and 3 times the risk
  short (bearish filters): sell below the signal bar's low; stop over its high; the same targets downwards

The distance from entry to stop is kept between half and one and a half ATR(14), so a tiny bar does not give a stop
that any noise hits, and a huge bar does not give a stop far away. Prices are rounded to the NSE's price steps. A bar
counts as finished only when prices up to its end are in: the stored candles and, with a broker, the live ones on top (the
scan's own). The rewards are also given after a round trip's charges and slippage (ps/costs.py). The quantity risks a set share of the paper-trading capital (1% of Rs 1,00,000 unless changed) and
never costs more than the capital. It is a starting point for paper trading, not advice."""
import math
import threading
from collections import OrderedDict

import numpy as np
import pandas as pd

from sm import market as M

from . import data as D

_CACHE = OrderedDict()          # (symbol, timeframe, file stamp) -> bars summary
_CACHE_MAX = 3000
_LOCK = threading.Lock()


# NSE circular NSE/CMTR/67133 (13 March 2025, in force since 15 April 2025): the step by the stock's price
TICKS = ((1000, 0.05), (5000, 0.10), (10000, 0.50), (20000, 1.0))


def tick(price):
    if price < 250:
        return 0.01
    return next((step for top, step in TICKS if price <= top), 5.0)


def _round(price, step, up):
    n = price / step
    n = math.ceil(n - 1e-9) if up else math.floor(n + 1e-9)
    return round(n * step, 2)


def _atr(h, l, c, n=14):
    pc = np.r_[np.nan, c[:-1]]
    tr = np.nanmax(np.vstack([h - l, np.abs(h - pc), np.abs(l - pc)]), axis=0)
    tr = tr[~np.isnan(tr)]
    if not len(tr):
        return None
    if len(tr) < n:
        return float(tr.mean())
    a = tr[:n].mean()
    for x in tr[n:]:
        a = (a * (n - 1) + x) / n               # Wilder's smoothing, as in the filters' ATR
    return float(a)


def _stamp(sym, tf):
    try:
        st = D.B.path(sym, tf).stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _with_live(stored, live_1m):
    """Stored 5-minute candles with today's live ones. Where both have a candle, each may have seen only part of it (the
    download came in the middle of it, the app opened late, a stock asked for once a minute): its high and low are the
    widest of the two, and its close is the later one's."""
    lv = D._resample(live_1m, "5min")
    if stored is None or not len(stored):
        return lv
    both = stored.index.intersection(lv.index)
    out = stored.copy()
    if len(both):
        out.loc[both, "high"] = np.maximum(stored.loc[both, "high"], lv.loc[both, "high"])
        out.loc[both, "low"] = np.minimum(stored.loc[both, "low"], lv.loc[both, "low"])
        if both[-1] == stored.index[-1]:                 # the newest stored candle may have been downloaded half-way
            out.loc[both[-1], "close"] = lv.loc[both[-1], "close"]
    return pd.concat([out, lv.loc[lv.index.difference(stored.index)]]).sort_index()


def _nothing_missed(start, live, stored):
    """The app was open for the whole of a bar, or the stored candles cover the part it was not (more than a minute of it)."""
    if live is None or not ((live >= start) & (live < start + pd.Timedelta(minutes=15))).any():
        return True                                          # all of it is from the stored candles
    from . import live as LIVE
    out = LIVE.missed(start.timestamp(), start.timestamp() + 900, M.now_ist().timestamp())
    if len(out) < 2:
        return True
    need = {pd.Timestamp(m, unit="s", tz="UTC").tz_convert(M.IST).floor("5min") for m in out}
    return stored is not None and all(t in stored[2] for t in need)


def _whole(m15, m5, live_until, stored, live=None):
    """The 15-minute bars without a last one whose prices are not all in. The clock alone does not tell: at 15:31 a file
    downloaded at 15:20 holds five of the last bar's fifteen minutes."""
    while len(m15):
        end = D.bar_end(m15.index[-1], 15)
        if not _nothing_missed(m15.index[-1], live, stored):
            m15 = m15.iloc[:-1]                         # the app was opened in the middle of it
            continue
        if m5.index[-1] >= end or (live_until is not None and live_until >= end):
            break
        # from the file alone: its last candle is there, downloaded late enough to be whole (Yahoo is 15 minutes behind)
        if stored and stored[0] >= end - pd.Timedelta(minutes=5) and stored[1] >= end + pd.Timedelta(minutes=15):
            break
        m15 = m15.iloc[:-1]
    return m15


def _live(sym, today):
    """(today's finished live 1-minute bars of a stock or None, the time up to which the live feed's prices are in)"""
    from . import live as LIVE
    t = LIVE.sealed_until()                              # first: the clock may move on before the candles are read
    lv = LIVE.bars_1m(sym, final_only=True)
    if lv is None or not len(lv) or lv.index[-1].date() != today:
        return None, None
    return lv, pd.Timestamp(t, unit="s", tz="UTC").tz_convert(M.IST) if t else None


def _bars(sym, tf):
    """(high, low, close, ATR, bar time) of the latest finished bar: tf 'm15' or 'd'."""
    src = "5m" if tf == "m15" else "1d"
    now = M.now_ist()
    lv, until = _live(sym, now.date()) if tf == "m15" else (None, None)
    stamp = _stamp(sym, src)
    key = (sym, tf, stamp, now.date(), (now.hour * 60 + now.minute) // 15,        # a candle finishes at each 15 minutes
           until and until.floor("15min"), len(lv) and lv.index[-1].floor("5min") if lv is not None else None)
    with _LOCK:
        hit = _CACHE.get(key)
        if hit is not None:
            _CACHE.move_to_end(key)
            return hit
    df = D._load(sym, src)
    if df is None and tf == "d":             # a stock outside the usual lists: NSE's daily files have it
        try:
            from . import nse2000
            df = nse2000.frame(sym)
        except Exception:
            df = None
    try:                                     # the newest stored candle, and when the file was written
        stored = (df.index[-1], pd.Timestamp(int(stamp[0]), unit="ns", tz="UTC").tz_convert(M.IST), df.index)
    except (TypeError, ValueError, AttributeError, IndexError):
        stored = None
    if lv is not None:
        df = _with_live(df.iloc[-1500:] if df is not None else None, lv)
    if df is None or len(df) < 3:
        return None
    if tf == "m15":
        df = _whole(D.sealed(D._resample(df.iloc[-1500:], "15min"), 15, now), df, until, stored, lv.index if lv is not None else None)
    elif df.index[-1].date() == now.date() and (now.hour * 60 + now.minute < 15 * 60 + 30 or (
            stored and stored[1].date() == now.date() and stored[1].hour * 60 + stored[1].minute < 15 * 60 + 30)):
        df = df.iloc[:-1]                      # today's candle is still forming, or was when it was downloaded
    df = df.dropna(subset=["high", "low", "close"])
    if len(df) < 3:
        return None
    h, l, c = (df[k].to_numpy(dtype=float)[-120:] for k in ("high", "low", "close"))
    out = {"high": float(h[-1]), "low": float(l[-1]), "close": float(c[-1]), "atr": _atr(h, l, c),
           "bar": str(df.index[-1])[:16],
           "highs": h[-50:].copy(), "lows": l[-50:].copy()}          # for a stop that follows the last candles (ps/levels.py)
    with _LOCK:
        _CACHE[key] = out
        while len(_CACHE) > _CACHE_MAX:
            _CACHE.popitem(last=False)
    return out


def side_for(bias):
    """'buy' for bullish filters, 'sell' for bearish ones; neutral filters read as bullish setups."""
    return "sell" if str(bias or "").startswith("bear") else "buy"


def shares(entry, stop, st):
    """How many shares lose the settings' risk per trade when the stop is hit, never more than the largest position."""
    risk = abs(entry - stop)
    if not risk or entry <= 0:
        return 0
    cap = float(st.get("capital", 100000))
    return max(0, int(min(cap * float(st.get("risk_pct", 1.0)) / 100 // risk, cap * min(100.0, float(st.get("max_position_pct", 100.0))) / 100 // entry)))


def make(side, high, low, close, atr, capital=100000.0, risk_pct=1.0, max_position_pct=100.0):
    """The plan from one signal bar. Pure arithmetic, so it is easy to test."""
    if not (high and low and close) or high < low or close <= 0:
        return None
    atr = atr if atr and atr > 0 else max(high - low, close * 0.005)
    step = tick(close)
    if side == "buy":
        entry = _round(max(high, close) + step, step, True)
        raw = entry - low
    else:
        entry = _round(min(low, close) - step, step, False)
        raw = high - entry
    risk = min(max(raw, 0.5 * atr), 1.5 * atr)
    risk = max(risk, step)
    sgn = 1 if side == "buy" else -1
    stop = _round(entry - sgn * risk, step, side != "buy")
    risk = abs(entry - stop)
    t1 = _round(entry + sgn * 1.5 * risk, step, side == "buy")
    t2 = _round(entry + sgn * 3.0 * risk, step, side == "buy")
    budget = capital * risk_pct / 100.0
    qty = int(budget // risk) if risk > 0 else 0
    if entry > 0:
        qty = min(qty, int(capital * min(100.0, max_position_pct) / 100.0 // entry))     # never more than the largest position
    return {"side": side, "entry": entry, "stop": stop, "target1": t1, "target2": t2,
            "risk": round(risk, 2), "risk_pct": round(100 * risk / entry, 2) if entry else None,
            "rr": 1.5, "rr2": 3.0, "qty": max(qty, 0), "atr": round(atr, 2),
            "risk_rupees": round(qty * risk, 2), "capital_needed": round(qty * entry, 2),
            "risk_budget": round(budget, 2), "capital": capital, "risk_of_capital_pct": risk_pct}


def _costs(p, sym, tf):
    """What the two targets are worth against the stop once a round trip's charges and slippage are paid."""
    from . import costs as C
    entry, risk = p["entry"], p["risk"]
    qty = p.get("qty") or max(1, int(100000 // entry))
    product = "delivery" if tf == "d" and p["side"] == "buy" else "intraday"
    fees = C.charges(product, qty * entry, qty * entry)["total"] / qty
    slip = entry * C.slippage_pct(sym)[0] / 100                 # on the entry and on a stop; a target fills at its price
    loss = risk + fees + 2 * slip
    net = [round((k * risk - fees - slip) / loss, 2) for k in (1.5, 3.0)]
    return {"cost_per_share": round(fees + slip, 2), "rr_net": net[0], "rr2_net": net[1]}


def basis(p, tf):
    bar = "15-minute bar" if tf == "m15" else "day"
    if p["side"] == "buy":
        return (f"Buy above the last {bar}'s high; stop below its low (kept within 0.5 to 1.5 ATR); "
                f"targets at 1.5 and 3 times the risk.")
    return (f"Sell below the last {bar}'s low; stop above its high (kept within 0.5 to 1.5 ATR); "
            f"targets at 1.5 and 3 times the risk.")


def _age_note(bar, now):
    """What to know about an intraday plan's candle when it is not the one that has just closed, or None."""
    start = pd.Timestamp(bar).tz_localize(M.IST)
    end, mins = D.bar_end(start, 15), now.hour * 60 + now.minute
    if M.is_trading_day(now.date()) and 9 * 60 + 32 <= mins < 15 * 60 + 20:
        if now - end > pd.Timedelta(minutes=20):
            when = f"{end:%H:%M}" if end.date() == now.date() else f"{end.day} {end:%b}, {end:%H:%M}"
            return f"Old levels: from the candle that closed at {when}. Newer prices for this stock are not in yet."
        return None
    return f"The session of {end.day} {end:%b} is over: these levels are for study, not for the next day."


def for_symbol(sym, kind, bias, settings=None):
    """The plan for one stock of a scan ('intraday' uses 15-minute bars, 'eod' daily bars), or None when there are
    no stored bars."""
    tf = "m15" if kind == "intraday" else "d"
    try:
        b = _bars(sym, tf)
    except Exception:
        b = None
    if not b:
        return None
    s = settings or {}
    p = make(side_for(bias), b["high"], b["low"], b["close"], b["atr"],
             float(s.get("capital", 100000)), float(s.get("risk_pct", 1.0)), float(s.get("max_position_pct", 100.0)))
    if p and settings is not None and not s.get("capital_set", True):
        p["qty"] = None                       # no quantity until the user says what capital to practise with
        p["qty_note"] = "Set your capital in Settings"
        p["risk_rupees"] = p["capital_needed"] = None
    if p:
        try:
            p.update(_costs(p, sym, tf))
        except Exception:
            pass                              # the plan stands without them
        p["bar"] = b["bar"]
        p["timeframe"] = "15m" if tf == "m15" else "1d"
        p["basis"] = basis(p, tf)
        if tf == "m15":
            p["bar_note"] = _age_note(b["bar"], M.now_ist())
    return p
