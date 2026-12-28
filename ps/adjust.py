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

from . import files
from .data import DIR

PATH = DIR / "adjustments.json"
_LOCK = threading.Lock()
RULE = 2                 # rows found by today's rule; older rows are checked once (repair)
MIN_CHANGE = 0.02        # same-day prices further apart than 2% are not the usual small difference between sources
STEADY = 0.01            # ... and they must differ by the same factor (within 1%) on every such day
STEADY_SMALL = 0.003     # a small change (a rights issue, a demerger) must be this steady ...
MIN_BARS = 5             # ... over at least this many finished bars. One bar 2-6% apart is a candle that was stored
                         # before it closed, or two sources' closing prices: never a reason to rescale history
RATIOS = (1.25, 4 / 3, 1.5, 5 / 3, 2, 2.5, 3, 4, 5, 6, 8, 10, 15, 20, 25, 50, 100)
PRICE = ["open", "high", "low", "close"]


def split_like(f):
    """A price factor that is a usual split or bonus ratio (either way round), within 3.5%."""
    x = 1 / f if f < 1 else f
    return any(abs(x / r - 1) <= 0.035 for r in RATIOS)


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
                   "found": time.strftime("%Y-%m-%d %H:%M:%S"), "timeframes": [], "rule": RULE}
            rows.append(row)
        row["timeframes"] = sorted(set(row.get("timeframes", [])) | set(timeframes))
        rows.sort(key=lambda r: (r["ex_date"], r["symbol"]))
        PATH.parent.mkdir(parents=True, exist_ok=True)
        files.write(PATH, json.dumps(rows[-2000:], indent=1))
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
    if not split_like(f):               # small or odd: the newest stored candle may have been saved before it closed
        off = off[off.index < o.index.max()]
        if len(off) < MIN_BARS or (off / float(off.median()) - 1).abs().max() > STEADY_SMALL:
            return old, None, None
        f = float(off.median())
    if (off / f - 1).abs().max() > STEADY:
        return old, None, None          # not one steady factor: a bad download, not a split; leave it alone
    if len(off) < 0.9 * (r.index <= off.index.max()).sum():
        return old, None, None          # days in between agree, so the older days are not on another scale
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
    df = B.read(p)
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
    B.write(df, p)
    return True


def align(sym):
    """Put the stored hourly and 5-minute bars on the daily bars' scale. Sources adjust their intraday history for a
    split days before or after their daily history; whole days that are off by a split's ratio are rescaled. Returns
    the timeframes that changed."""
    d1 = B.load(sym, "1d")
    if d1 is None or not len(d1):
        return []
    d1 = _ist(d1)
    daily = d1["close"].astype(float).groupby(d1.index.date).last()
    changed = []
    for tf in ("60m", "5m"):
        df = B.load(sym, tf)
        if df is None or not len(df):
            continue
        days = _ist(df).index.date
        close = df["close"].astype(float).groupby(days).last()
        r = (daily.reindex(close.index) / close).dropna()
        fix = {}
        for d, x in r.items():
            if 1 / 1.2 < x < 1.2:
                continue
            y = 1 / x if x < 1 else x
            k = min(RATIOS, key=lambda q: abs(y / q - 1))
            if abs(y / k - 1) <= 0.05:
                fix[d] = 1 / k if x < 1 else float(k)
        if not fix:
            continue
        m = pd.Series(days, index=df.index).map(fix).fillna(1.0).to_numpy(float)
        df = df.copy()
        for c in PRICE:
            df[c] = df[c].astype(float) * m
        if "volume" in df:
            df["volume"] = df["volume"].astype(float) / m
        B.write(df, B.path(sym, tf))
        changed.append(tf)
    return changed


def doubtful():
    """Stocks whose history an earlier version rescaled for a difference that was not a split (one unfinished
    candle was enough): their stored candles must be downloaded again."""
    return sorted({r["symbol"] for r in _read() if r.get("rule", 1) < 2 and str(r.get("source", "")).startswith("yahoo")})


def repair(download, log=print):
    """Once per doubtful stock: download its whole daily, hourly and 5-minute history again (the new bars replace the
    stored ones), then forget the rows that were not splits. download(symbol) -> True when all of it arrived."""
    fixed = []
    for sym in doubtful():
        if not download(sym):
            continue                                    # offline or refused: tried again at the next start
        align(sym)
        with _LOCK:
            rows = [r for r in _read() if r["symbol"] != sym or r.get("rule", 1) >= 2 or split_like(r["factor"])]
            for r in rows:
                if r["symbol"] == sym:
                    r["rule"] = RULE
            files.write(PATH, json.dumps(rows, indent=1))
        fixed.append(sym)
    if fixed:
        log(f"panchasutra: downloaded the candles of {len(fixed)} stocks again (their prices had been rescaled by mistake): "
            + ", ".join(fixed[:12]) + ("..." if len(fixed) > 12 else ""))
    return fixed


def half_adjusted(syms=None, log=print):
    """Daily histories that Yahoo put on a split's scale only part of the way back (TRENT in 2026: the days from 1 January, not
    the ones before). The stored price jumps by a split's ratio on a day on which NSE's own file has no jump: the days before
    are rescaled. Needs the daily files of NSE cash 2000 for both days; without them nothing is touched. Returns the stocks."""
    from . import nse2000 as N
    files_there = {d.isoformat(): d for d in N.have()}
    if len(files_there) < 2:
        return []
    fixed, closes = [], {}

    def close(day, sym):
        if day not in closes:
            z = N._read_day(files_there[day])
            closes[day] = {} if z is None else {str(s): float(c) for s, k, c in zip(z["sym"], z["series"], z["close"]) if str(k) in ("EQ", "BE")}
        return closes[day].get(sym)

    for p in sorted(B.path("X", "1d").parent.glob("*.pkl")):
        sym = p.stem
        if syms is not None and sym not in syms:
            continue
        df = B.tidy(B.read(p), "1d")
        if df is None or len(df) < 2:
            continue
        c = df["close"].astype(float).to_numpy()
        move = c[1:] / c[:-1]
        days = [x.date().isoformat() for x in _ist(df).index]
        for i in range(len(move)):
            if 1 / 1.22 < move[i] < 1.22 or days[i] not in files_there or days[i + 1] not in files_there:
                continue
            a, b = close(days[i], sym), close(days[i + 1], sym)
            if not a or not b or not 1 / 1.22 < b / a < 1.22:
                continue                                  # NSE's price moved too: a real split day, a demerger, or a wild session
            f = float(move[i] / (b / a))
            if not split_like(f):
                continue
            ex = df.index[i + 1]
            if rescale(sym, "1d", ex, f):
                record(sym, ex, f, "NSE's daily files", ["1d"])
                align(sym)
                fixed.append(sym)
            break                                         # one at a time: a second one is found at the next look
    if fixed:
        log("panchasutra: older daily candles put on the scale of the newer ones, as NSE's files show no jump: " + ", ".join(fixed))
    return fixed


def save(sym, tf, df, source="yahoo"):
    """Store downloaded bars like lab.bars.save (merge, the new bars win on the same times), after putting the
    stored bars on the new download's scale when a split or bonus happened in between."""
    p = B.path(sym, tf)
    p.parent.mkdir(parents=True, exist_ok=True)
    old, df = B.tidy(B.read(p), tf), B.tidy(df, tf)
    factor = ex = None
    if old is not None and len(old):
        df = on_scale(sym, old, df)
        old, factor, ex = reconcile(old, df)
        merged = pd.concat([old, df])
        merged = merged[~merged.index.duplicated(keep="last")].sort_index()
    else:
        merged = df
    merged = B.clean(merged, tf)            # no loose rows Yahoo adds while the market trades, none after 15:30
    B.write(merged, p)
    if factor is not None:
        row = record(sym, ex, factor, f"{source} {tf}", [tf])
        if tf == "1d":                      # the daily series found it: bring the intraday bars along, once each
            done = [x for x in ("60m", "5m") if x not in row["timeframes"] and rescale(sym, x, ex, factor)]
            record(sym, ex, factor, f"{source} {tf}", done)
    if tf == "1d" and (factor is not None or recent(sym, days=10)):
        align(sym)
    return factor


_MORNING = {"day": None, "seen": set()}
_MORNING_LOCK = threading.Lock()


def last_session(today):
    """The trading day before `today`."""
    d = today
    for _ in range(12):
        d -= pd.Timedelta(days=1).to_pytimedelta()
        if M.is_trading_day(d):
            break
    return d


STILL_RAW = 60           # days after a split that a source may still send prices of before it (NSE's rows go back 40)


def on_scale(sym, old, new):
    """A new download that still has the prices of before a split already recorded (the source has not adjusted its history
    yet, or never does): its days before the ex-date are put on the stored scale, so it cannot undo what was corrected."""
    if old is None or new is None or not len(old) or not len(new):
        return new
    since = pd.Timestamp(M.now_ist().date()) - pd.Timedelta(days=STILL_RAW)
    for r in _read():
        # not a row an earlier version may have got wrong (its history is downloaded again to replace it), nor an old one:
        # a whole new history must be able to win
        if r["symbol"] != sym or r.get("rule", 1) < RULE or pd.Timestamp(r["ex_date"]) < since:
            continue
        n, o = _ist(new), _ist(old)
        ex = pd.Timestamp(r["ex_date"]).tz_localize(M.IST)
        f = float(r["factor"])
        both = o.index[o.index < ex].intersection(n.index)
        if not len(both) or 1 / 1.2 < f < 1.2:
            continue
        x = (n.loc[both, "close"].astype(float) / o.loc[both, "close"].astype(float)).median()
        if abs(x * f - 1) > 0.035:
            continue
        new = new.copy()
        before = n.index < ex
        new.loc[before, PRICE] = new.loc[before, PRICE].astype(float) * f
        if "volume" in new:
            new.loc[before, "volume"] = new.loc[before, "volume"].astype(float) / f
    return new


def morning(syms=None, log=print, hub=None, today=None):
    """The morning a split or bonus takes effect. The broker's "previous close" is already on the new scale and the stored
    candles are not, so every live reading would see a crash. Each stock is checked once a day, when the broker has
    sent its previous close; the stored candles are then put on the new scale and the change recorded. Only the broker's
    own figure counts: a price that merely fell is never taken for a split. Returns the stocks changed."""
    from . import data as D
    if hub is None:
        from lab import prices as AN
        hub = AN.HUB
    today = today or M.now_ist().date()
    with _MORNING_LOCK:                              # the scan and the paper trades both ask
        return _morning(syms, log, hub, today, D)


def _morning(syms, log, hub, today, D):
    if _MORNING["day"] != today:
        _MORNING.update(day=today, seen=set())
    changed, before = [], last_session(today)
    for sym in list(syms if syms is not None else hub):
        if sym in _MORNING["seen"]:
            continue
        k = hub.get(sym) or {}
        prev, ltp, at = k.get("prev"), k.get("ltp"), k.get("rt")
        if not prev or not ltp or not at or pd.Timestamp(at, unit="s", tz="UTC").tz_convert(M.IST).date() != today:
            continue
        d = D._load(sym, "1d")
        if d is None or not len(d):
            continue
        d = d[[t.date() < today for t in d.index]]
        # yesterday's finished close or nothing: against an older one, or one stored while the market traded, an ordinary fall
        # of a fifth looks like a bonus issue
        if not len(d) or d.index[-1].date() != before or not D.whole_day(sym, "1d", before):
            continue
        _MORNING["seen"].add(sym)
        f = float(prev) / float(d["close"].iloc[-1])
        if 1 / 1.2 < f < 1.2 or not split_like(f) or not 0.6 < float(ltp) / float(prev) < 1.6:
            continue
        x = 1 / f if f < 1 else f
        r = min(RATIOS, key=lambda q: abs(x / q - 1))
        f = 1 / r if f < 1 else float(r)
        done = [tf for tf in ("1d", "60m", "5m") if rescale(sym, tf, today, f)]
        record(sym, today, f, "broker's previous close", done)
        changed.append(sym)
        log(f"panchasutra: {sym} trades on a new scale from today (split or bonus, factor {f:.4g}): its stored candles were rescaled")
    return changed


def factor_since(sym, day, tf="1d", today=None):
    """What a price of `day` must be multiplied by to compare with the stored `tf` candles now (1.0: no split since)."""
    f, day = 1.0, str(day)[:10]
    for r in _read():
        if r["symbol"] == sym and r["ex_date"] > day and (today is None or r["ex_date"] <= str(today)) and tf in r.get("timeframes", []):
            f *= float(r["factor"])
    return f
