"""Indicator columns for one bar table (open, high, low, close, volume), named the way the filter
definitions use them (see ps/filters/panchasutra_filters.json).

Conventions, chosen to match Chartink as closely as public information allows:
- RSI, ADX and DI use Wilder's smoothing (seeded with a simple average of the first n values).
- MACD is EMA(12) - EMA(26) with a 9-period signal line.
- Ichimoku uses 9 / 26 / 52; span A and span B are plotted 26 bars ahead, so the cloud under today's bar
  comes from the values 26 bars ago. cloud_top / cloud_bottom are the larger / smaller of the two spans.
- vwap: on intraday bars, the session's running VWAP of the typical price; on daily and longer bars, the
  bar's typical price (high + low + close) / 3, because a single daily candle has no intraday volume profile.
"""
import numpy as np
import pandas as pd


def wilder(x: pd.Series, n: int) -> pd.Series:
    """Wilder's running average: the first value is the mean of the first n values, then
    avg = (prev * (n - 1) + x) / n."""
    x = x.astype(float)
    out = np.full(len(x), np.nan)
    v = x.to_numpy()
    valid = np.where(~np.isnan(v))[0]
    if len(valid) < n:
        return pd.Series(out, index=x.index)
    start = valid[0]
    if start + n > len(v):
        return pd.Series(out, index=x.index)
    seed = np.nanmean(v[start:start + n])
    out[start + n - 1] = seed
    prev = seed
    for i in range(start + n, len(v)):
        cur = v[i]
        if np.isnan(cur):
            out[i] = prev
            continue
        prev = (prev * (n - 1) + cur) / n
        out[i] = prev
    return pd.Series(out, index=x.index)


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    up = wilder(d.clip(lower=0), n)
    dn = wilder((-d).clip(lower=0), n)
    rs = up / dn.replace(0, np.nan)
    r = 100 - 100 / (1 + rs)
    r[(dn == 0) & (up > 0)] = 100.0
    r[(dn == 0) & (up == 0)] = 50.0
    return r


def ema(x: pd.Series, n: int) -> pd.Series:
    return x.astype(float).ewm(span=n, adjust=False, min_periods=n).mean()


def dmi(high, low, close, n: int = 14):
    """(+DI, -DI, ADX) with Wilder's smoothing."""
    up = high.diff()
    dn = -low.diff()
    pdm = pd.Series(np.where((up > dn) & (up > 0), up, 0.0), index=high.index)
    mdm = pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0), index=high.index)
    pc = close.shift(1)
    tr = pd.concat([high - low, (high - pc).abs(), (low - pc).abs()], axis=1).max(axis=1)
    tr.iloc[0] = np.nan
    pdm.iloc[0] = np.nan
    mdm.iloc[0] = np.nan
    atr = wilder(tr, n)
    pdi = 100 * wilder(pdm, n) / atr
    mdi = 100 * wilder(mdm, n) / atr
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    adx = wilder(dx, n)
    return pdi, mdi, adx


def session_vwap(df: pd.DataFrame) -> pd.Series:
    tp = (df["high"] + df["low"] + df["close"]) / 3
    day = pd.Index(df.index.date)
    pv = (tp * df["volume"]).groupby(day).cumsum()
    vv = df["volume"].groupby(day).cumsum()
    v = pv / vv.replace(0, np.nan)
    return v.fillna(tp)


def build(df: pd.DataFrame, intraday: bool) -> pd.DataFrame:
    """Every column the filters can name. `df` is sorted oldest first."""
    if df is None or not len(df):
        return pd.DataFrame()
    o, h, l, c, v = (df[k].astype(float) for k in ("open", "high", "low", "close", "volume"))
    f = pd.DataFrame({"open": o, "high": h, "low": l, "close": c, "volume": v}, index=df.index)
    f["rsi14"] = rsi(c, 14)
    f["rsi15"] = rsi(c, 15)
    f["ema20"] = ema(c, 20)
    f["ema50"] = ema(c, 50)
    f["ema89_high"] = ema(h, 89)
    f["ema89_low"] = ema(l, 89)
    f["pdi14"], f["mdi14"], f["adx14"] = dmi(h, l, c, 14)
    macd = ema(c, 12) - ema(c, 26)
    f["macd"] = macd
    f["macds"] = macd.ewm(span=9, adjust=False, min_periods=9).mean()
    conv = (h.rolling(9).max() + l.rolling(9).min()) / 2
    base = (h.rolling(26).max() + l.rolling(26).min()) / 2
    f["conversion"], f["base"] = conv, base
    f["span_a"] = ((conv + base) / 2).shift(26)
    f["span_b"] = ((h.rolling(52).max() + l.rolling(52).min()) / 2).shift(26)
    f["cloud_top"] = f[["span_a", "span_b"]].max(axis=1, skipna=False)
    f["cloud_bottom"] = f[["span_a", "span_b"]].min(axis=1, skipna=False)
    f["vwap"] = session_vwap(df) if intraday else (h + l + c) / 3
    rng = h - l
    f["range"] = rng
    for n in (3, 6, 20):
        f[f"min_range_prev{n}"] = rng.shift(1).rolling(n).min()
    f["range_pos"] = ((c - l) / rng.replace(0, np.nan))
    f["vol_sma5"] = v.rolling(5).mean()
    f["vol_sma20"] = v.rolling(20).mean()
    f["max_high10"] = h.rolling(10).max()
    f["min_low10"] = l.rolling(10).min()
    f["rvol"] = v / v.shift(1).rolling(20).mean()
    if intraday:
        first_low = l.groupby(pd.Index(df.index.date)).transform("first")
        first_high = h.groupby(pd.Index(df.index.date)).transform("first")
        f["first_low"], f["first_high"] = first_low, first_high
    return f


FIELDS = sorted(set(build(pd.DataFrame({"open": [1.0] * 3, "high": [1.0] * 3, "low": [1.0] * 3, "close": [1.0] * 3, "volume": [1.0] * 3},
                                       index=pd.date_range("2026-01-01 09:15", periods=3, freq="15min")), True).columns))
