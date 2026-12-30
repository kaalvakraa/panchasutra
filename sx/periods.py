"""The Sector Map over any number of months, 1 to 60.

A stock's closes are the app's own daily candles (lab/bars.py: splits and bonuses already put right). A sector is its NSE
index where Yahoo has that index's past; where it has none (Defence, Tourism, Railways...), the middle one of the moves of
the stocks in it that traded all that time. All are measured over the same days: from the last close on or before the day
that many months ago, to NIFTY's newest day."""
import re
import threading
import time

import numpy as np
import pandas as pd

from lab import bars as B
from ps import files

from . import market as M
from . import universe as U

MOST = 60
LATE = pd.Timedelta(days=10)                # a history may begin (or end) this much late and still count
FILE = M.DATA / "history" / "indices.long"  # not *.pkl: universe.build_history clears those away
IDX = {"day": None, "s": {}}
_CL, _LOCK = {}, threading.Lock()


def months(rng):
    """How many months "m7" is; None for anything else."""
    m = re.fullmatch(r"m([1-9]\d?)", rng or "")
    return int(m[1]) if m and int(m[1]) <= MOST else None


def known(rng):
    return rng in ("today", "w1") or months(rng) is not None


RATIOS = (1.5, 2, 3, 4, 5, 6, 10, 20)       # splits and bonuses


def whole(s):
    """A price line that can be compared from end to end. Yahoo leaves some years on the scale from before a split (CGCL,
    GPIL and MOTILALOFS before 1 January 2024): a one-day jump by a split's ratio puts the days before it on today's scale.
    A fall by more than 38% in a day at no such ratio is a company that gave a part of itself away (Vedanta, Tata Motors in a
    demerger): its price before cannot be compared with the one after, so the line begins there."""
    c = s.to_numpy(dtype=float).copy()
    r = c[1:] / c[:-1]
    for i in range(len(r) - 1, -1, -1):
        if 0.62 <= r[i] <= 1.45:
            continue
        near = next((f for k in RATIOS for f in (1 / k, k) if abs(r[i] / f - 1) < 0.03), None)
        if near:
            c[:i + 1] *= near
        elif r[i] < 0.62:
            return pd.Series(c[i + 1:], index=s.index[i + 1:])
    return pd.Series(c, index=s.index)


def closes(sym):
    """Daily closes by day, or None. Looked up on the disk again after half an hour."""
    hit = _CL.get(sym)
    if hit and time.time() - hit[0] < 1800:
        return hit[1]
    s = None
    try:
        d = B.load(sym, "1d")
        if d is not None and len(d):
            s = d["close"].dropna()
            i = s.index.tz_convert(M.IST).tz_localize(None) if s.index.tz is not None else s.index
            s.index = i.normalize()
            s = s[~s.index.duplicated(keep="last")].sort_index()
    except Exception:
        s = None
    if s is None or not len(s):
        h = U.U["hist"].get(sym)
        s = h["close"].dropna() if h is not None and len(h) else None
    s = whole(s) if s is not None and len(s) > 1 else s
    _CL[sym] = (time.time(), s)
    return s


def index(name):
    """An index's closes over the years; the last year's while those are not here yet."""
    s = IDX["s"].get(name)
    if s is not None and len(s):
        return s
    h = U.U["hist"].get("IDX:" + name)
    return h["close"] if h is not None and len(h) else None


def load_indices(log=print):
    """Five years of the sector indices Yahoo has: 15 questions, once a day."""
    day = M.now_ist().date().isoformat()
    with _LOCK:
        if IDX["day"] is None:
            try:
                got = pd.read_pickle(FILE)
                IDX.update(day=got["day"], s=got["s"])
            except Exception:
                pass
        if IDX["day"] == day:
            return
        now, new = int(time.time()), dict(IDX["s"])
        n = 0
        for name, y in U.YAHOO.items():
            try:
                s = U.yahoo_daily(y, start=now - 1900 * 86400)["close"]
                if len(s) > 200:
                    new[name] = s[~s.index.duplicated(keep="last")]
                    n += 1
            except Exception:
                pass
            time.sleep(0.2)
        if not n:
            return                          # no internet: asked again the next time round
        IDX.update(day=day, s=new)
        tmp = FILE.with_suffix(".tmp")
        pd.to_pickle({"day": day, "s": new}, tmp)
        files.replace(tmp, FILE)
        log(f"history: five years of {n} indices")


def window(n, back=0):
    """The first and the last day of the last `n` months, `back` trading days ago."""
    s = index("NIFTY 50")
    if s is None or len(s) <= back:
        return None
    end = s.index[-1 - back]
    return end - pd.DateOffset(months=n), end


def cut(s, win):
    """The closes of `s` inside the window, from the one it starts on; None when it did not trade all that time."""
    if s is None or win is None or not len(s):
        return None
    a, b = win
    s = s[s.index <= b]
    if not len(s) or s.index[-1] < b - LATE:
        return None
    i = int(s.index.searchsorted(a, side="right")) - 1
    if i < 0:
        if s.index[0] > a + LATE:
            return None
        i = 0
    s = s.iloc[i:]
    return s if len(s) > 1 and s.iloc[0] > 0 else None


def move(s, win):
    s = cut(s, win)
    return None if s is None else float(s.iloc[-1] / s.iloc[0] - 1) * 100


def stock(sym, n):
    return move(closes(sym), window(n))


def sector(sec, syms, n, back=0):
    """(move in %, "index" or "stocks")."""
    win = window(n, back)
    v = move(index(sec["index"]), win)
    if v is not None:
        return v, "index"
    all_ = [x for x in (move(closes(s), win) for s in syms) if x is not None]
    return (float(np.median(all_)) if all_ else None), "stocks"


def path(sec, syms, n):
    """The sector's line over the months, beginning at 100."""
    win = window(n)
    s = cut(index(sec["index"]), win)
    if s is not None:
        return s / s.iloc[0] * 100
    cols = [c / c.iloc[0] * 100 for c in (cut(closes(x), win) for x in syms) if c is not None]
    return pd.concat(cols, axis=1).sort_index().ffill().bfill().median(axis=1) if cols else None


def thin(df, most=260):
    """At most `most` rows, evenly spread, with the newest among them."""
    if len(df) <= most:
        return df
    return df.iloc[np.unique(np.linspace(0, len(df) - 1, most).round().astype(int))]
