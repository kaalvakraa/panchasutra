"""Splits and bonuses: keeping every stored price series on one scale.

Yahoo sends history already adjusted for splits and bonuses as of the day it is downloaded; NSE's daily bars and
the live feed are raw prices. Stored history mixes both, so a split shows up two ways:

- A new download overlaps stored bars and its prices on the same days differ by a steady factor (Yahoo rescaled
  them after a split). The stored bars before the split are rescaled by that factor.
- Raw days are appended after older bars and the price jumps by a usual split or bonus ratio overnight (NSE's
  bars after an ex-date). ps.nse.adjust_splits rescales the days before the jump.

Either way the change is recorded in data/ps/adjustments.json (stock, ex-date, factor, where it was found), shown
in Health and as a warning on the stock's trading tag, and the stock's hourly and 5-minute bars before the
ex-date are rescaled too, so every timeframe stays on one scale. Volumes are scaled the other way."""
import json
import threading
import time

import pandas as pd

from lab import bars as B
from sm import market as M

from .data import DIR

PATH = DIR / "adjustments.json"
_LOCK = threading.Lock()
MIN_CHANGE = 0.02        # same-day prices further apart than 2% are not the usual small difference between sources
STEADY = 0.01            # ... and they must differ by the same factor (within 1%) on every such day
PRICE = ["open", "high", "low", "close"]


def _read():
    try:
        d = json.loads(PATH.read_text())
        return d if isinstance(d, list) else []
    except (OSError, ValueError):
        return []


def record(sym, ex_date, factor, source, timeframes=()):
    """Keep one row per stock and ex-date, with the timeframes already put on the new scale. Returns the row."""
    ex = str(pd.Timestamp(ex_date).date())
    with _LOCK:
        rows = _read()
        row = next((r for r in rows if r["symbol"] == sym and r["ex_date"] == ex), None)
        if row is None:
            row = {"symbol": sym, "ex_date": ex, "factor": round(float(factor), 6), "source": source,
                   "found": time.strftime("%Y-%m-%d %H:%M:%S"), "timeframes": []}
            rows.append(row)
        row["timeframes"] = sorted(set(row.get("timeframes", [])) | set(timeframes))
        rows.sort(key=lambda r: (r["ex_date"], r["symbol"]))
        PATH.parent.mkdir(parents=True, exist_ok=True)
        PATH.write_text(json.dumps(rows[-2000:], indent=1))
        return dict(row)


def recent(sym=None, days=10, today=None):
    """Adjustments with an ex-date in the last `days` days (one stock, or all)."""
    today = pd.Timestamp(today or M.now_ist().date())
    out = []
    for r in _read():
        if sym is not None and r["symbol"] != sym:
            continue
        if (today - pd.Timestamp(r["ex_date"])).days <= days:
            out.append(r)
    return out


def _ist(df):
    if df is None:
        return None
    df = df.copy()
    df.index = df.index.tz_localize(M.IST) if df.index.tz is None else df.index.tz_convert(M.IST)
    return df


def reconcile(old, new):
    """Compare a new download with stored bars on the days both have. Returns (old rescaled, factor, ex-date) when
    the new prices differ by a steady factor on the older of those days, else (old, None, None)."""
    if old is None or new is None or not len(old) or not len(new):
        return old, None, None
    o, n = _ist(old), _ist(new)
    both = o.index.intersection(n.index)
    if not len(both):
        return old, None, None
    r = (n.loc[both, "close"].astype(float) / o.loc[both, "close"].astype(float)).replace([float("inf")], float("nan")).dropna()
    off = r[(r - 1).abs() > MIN_CHANGE]
    if not len(off):
        return old, None, None
    f = float(off.median())
    if (off / f - 1).abs().max() > STEADY:
        return old, None, None          # not one steady factor: a bad download, not a split; leave it alone
    last = off.index.max()               # the last day still on the old scale; the ex-date is the next bar
    after = n.index[n.index > last]
    ex = after[0] if len(after) else last + pd.Timedelta(days=1)
    out = o.copy()
    before = out.index <= last
    out.loc[before, PRICE] = out.loc[before, PRICE].astype(float) * f
    if "volume" in out:
        out.loc[before, "volume"] = out.loc[before, "volume"].astype(float) / f
    if old.index.tz is None:
        out.index = out.index.tz_localize(None)
    return out, f, ex


def rescale(sym, tf, before, factor):
    """Rescale a stored timeframe's bars that start before `before` (an ex-date) by `factor`."""
    p = B.path(sym, tf)
    if not p.exists():
        return False
    df = pd.read_pickle(p)
    if df is None or not len(df):
        return False
    idx = df.index.tz_localize(M.IST) if df.index.tz is None else df.index.tz_convert(M.IST)
    cut = pd.Timestamp(before)
    cut = cut.tz_localize(M.IST) if cut.tzinfo is None else cut.tz_convert(M.IST)
    mask = idx < cut.normalize()
    if not mask.any():
        return False
    df = df.copy()
    df.loc[mask, PRICE] = df.loc[mask, PRICE].astype(float) * factor
    if "volume" in df:
        df.loc[mask, "volume"] = df.loc[mask, "volume"].astype(float) / factor
    df.to_pickle(p)
    return True


def save(sym, tf, df, source="yahoo"):
    """Store downloaded bars like lab.bars.save (merge, the new bars win on the same times), after putting the
    stored bars on the new download's scale when a split or bonus happened in between."""
    p = B.path(sym, tf)
    p.parent.mkdir(parents=True, exist_ok=True)
    old = pd.read_pickle(p) if p.exists() else None
    factor = ex = None
    if old is not None and len(old):
        old, factor, ex = reconcile(old, df)
        merged = pd.concat([old, df])
        merged = merged[~merged.index.duplicated(keep="last")].sort_index()
    else:
        merged = df
    merged.to_pickle(p)
    if factor is not None:
        row = record(sym, ex, factor, f"{source} {tf}", [tf])
        if tf == "1d":                      # the daily series found it: bring the intraday bars along, once each
            done = [x for x in ("60m", "5m") if x not in row["timeframes"] and rescale(sym, x, ex, factor)]
            record(sym, ex, factor, f"{source} {tf}", done)
    return factor
