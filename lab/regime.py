"""Market regime known BEFORE the session (yesterday's close): Nifty trend, Nifty trendiness (efficiency
ratio), India VIX level and its change, Nifty's recent range. Used to switch strategy families on/off."""
import numpy as np
import pandas as pd

from . import bars as B


YEAR = 250          # trading days India VIX is compared with


def daily(n, v=None):
    """The regime at each day's own close, from daily candles of Nifty (`n`) and India VIX (`v`; its columns are
    empty without it)."""
    c = n.close
    idx = [x.date() for x in n.index]
    e20, e50 = c.ewm(span=20, adjust=False).mean(), c.ewm(span=50, adjust=False).mean()
    er = (c - c.shift(10)).abs() / c.diff().abs().rolling(10).sum()
    rng = ((n.high - n.low) / c * 100).rolling(5).mean()
    vix = pd.Series(v.close.values, index=[x.date() for x in v.index]).groupby(level=0).last() if v is not None else pd.Series(dtype=float)
    t = pd.DataFrame({"n_up": ((c > e20) & (e20 > e50)).values, "n_dn": ((c < e20) & (e20 < e50)).values,
                      "n_below200": (c < c.rolling(200).mean()).values, "er10": er.values, "rng5": rng.values, "ret5": (c.pct_change(5) * 100).values}, index=idx)
    t = t.groupby(level=0).last()
    t["vix"] = vix.reindex(t.index).ffill()
    t["vix_chg5"] = t.vix.pct_change(5) * 100
    t["vix_pct"] = t.vix.rolling(YEAR, min_periods=120).rank(pct=True) * 100      # where VIX stands in its past year
    return t


def table():
    return daily(B.load("NIFTY", "1d"), B.load("INDIAVIX", "1d")).shift(1)        # only what was known at yesterday's close
