"""Suggested trade plan for a scanned stock: where to enter, where the stop goes, two targets and a quantity.

The plan follows the signal bar (the latest finished bar of the timeframe the scan uses: 15-minute bars for the
intraday scan, daily bars for the end-of-day scan):

  long  (bullish filters): buy above the signal bar's high; stop under its low; targets 1.5 and 3 times the risk
  short (bearish filters): sell below the signal bar's low; stop over its high; the same targets downwards

The distance from entry to stop is kept between half and one and a half ATR(14), so a tiny bar does not give a stop
that any noise hits, and a huge bar does not give a stop far away. Prices are rounded to the NSE tick (5 paise; 1 paisa
under Rs 250). The quantity risks a set share of the paper-trading capital (1% of Rs 1,00,000 unless changed) and
never costs more than the capital. It is a starting point for paper trading, not advice."""
import math
import threading
from collections import OrderedDict

import numpy as np

from sm import market as M

from . import data as D

_CACHE = OrderedDict()          # (symbol, timeframe, file stamp) -> bars summary
_CACHE_MAX = 3000
_LOCK = threading.Lock()


def tick(price):
    return 0.01 if price < 250 else 0.05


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


def _bars(sym, tf):
    """(high, low, close, ATR, bar time) of the latest finished bar: tf 'm15' or 'd'."""
    src = "5m" if tf == "m15" else "1d"
    now = M.now_ist()
    key = (sym, tf, _stamp(sym, src), now.date(), (now.hour * 60 + now.minute) // 15)        # a candle finishes at each 15 minutes
    with _LOCK:
        hit = _CACHE.get(key)
        if hit is not None:
            _CACHE.move_to_end(key)
            return hit
    df = D._load(sym, src)
    if df is None or len(df) < 3:
        return None
    if tf == "m15":
        df = D.sealed(D._resample(df.iloc[-1500:], "15min"), 15, now)
    elif now.hour * 60 + now.minute < 15 * 60 + 30 and df.index[-1].date() == now.date():
        df = df.iloc[:-1]                      # today's candle is still forming
    df = df.dropna(subset=["high", "low", "close"])
    if len(df) < 3:
        return None
    h, l, c = (df[k].to_numpy(dtype=float)[-120:] for k in ("high", "low", "close"))
    out = {"high": float(h[-1]), "low": float(l[-1]), "close": float(c[-1]), "atr": _atr(h, l, c),
           "bar": str(df.index[-1])[:16]}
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


def basis(p, tf):
    bar = "15-minute bar" if tf == "m15" else "day"
    if p["side"] == "buy":
        return (f"Buy above the last {bar}'s high; stop below its low (kept within 0.5 to 1.5 ATR); "
                f"targets at 1.5 and 3 times the risk.")
    return (f"Sell below the last {bar}'s low; stop above its high (kept within 0.5 to 1.5 ATR); "
            f"targets at 1.5 and 3 times the risk.")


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
        p["bar"] = b["bar"]
        p["timeframe"] = "15m" if tf == "m15" else "1d"
        p["basis"] = basis(p, tf)
    return p
