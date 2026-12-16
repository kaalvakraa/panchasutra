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
    avg = (prev * (n - 1) + x) / n, which is an exponential average with alpha 1/n. A missing value keeps the
    previous average."""
    x = x.astype(float)
    v = x.to_numpy()
    out = np.full(len(v), np.nan)
    valid = np.flatnonzero(~np.isnan(v))
    if len(valid) < n or valid[0] + n > len(v):
        return pd.Series(out, index=x.index)
    start = valid[0]
    tail = v[start + n - 1:].copy()
    tail[0] = np.nanmean(v[start:start + n])
    out[start + n - 1:] = pd.Series(tail).ewm(alpha=1 / n, adjust=False, ignore_na=True).mean().to_numpy()
    return pd.Series(out, index=x.index)


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.astype(float).diff()
    up = wilder(d.clip(lower=0), n).to_numpy()
    dn = wilder((-d).clip(lower=0), n).to_numpy()
    with np.errstate(divide="ignore", invalid="ignore"):
        r = 100 - 100 / (1 + up / np.where(dn == 0, np.nan, dn))
    r = np.where((dn == 0) & (up > 0), 100.0, r)
    r = np.where((dn == 0) & (up == 0), 50.0, r)
    return pd.Series(r, index=close.index)


def ema(x: pd.Series, n: int) -> pd.Series:
    return x.astype(float).ewm(span=n, adjust=False, min_periods=n).mean()


def dmi(high, low, close, n: int = 14):
    """(+DI, -DI, ADX) with Wilder's smoothing."""
    h, l, c = (np.asarray(x, dtype=float) for x in (high, low, close))
    up = np.r_[np.nan, np.diff(h)]
    dn = np.r_[np.nan, -np.diff(l)]
    with np.errstate(invalid="ignore"):
        pdm = np.where((up > dn) & (up > 0), up, 0.0)
        mdm = np.where((dn > up) & (dn > 0), dn, 0.0)
    pc = np.r_[np.nan, c[:-1]]
    tr = np.fmax(np.fmax(h - l, np.abs(h - pc)), np.abs(l - pc))
    tr[0] = pdm[0] = mdm[0] = np.nan
    idx = high.index
    atr = wilder(pd.Series(tr, index=idx), n).to_numpy()
    with np.errstate(divide="ignore", invalid="ignore"):
        pdi = 100 * wilder(pd.Series(pdm, index=idx), n).to_numpy() / atr
        mdi = 100 * wilder(pd.Series(mdm, index=idx), n).to_numpy() / atr
        tot = pdi + mdi
        dx = 100 * np.abs(pdi - mdi) / np.where(tot == 0, np.nan, tot)
    adx = wilder(pd.Series(dx, index=idx), n)
    return pd.Series(pdi, index=idx), pd.Series(mdi, index=idx), adx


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
    f = {"open": o, "high": h, "low": l, "close": c, "volume": v}       # columns gathered first: one table at the end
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
    span_a = ((conv + base) / 2).shift(26)
    span_b = ((h.rolling(52).max() + l.rolling(52).min()) / 2).shift(26)
    f["span_a"], f["span_b"] = span_a, span_b
    a, b = span_a.to_numpy(), span_b.to_numpy()
    f["cloud_top"] = pd.Series(np.fmax(a, b), index=df.index).where(~(np.isnan(a) | np.isnan(b)))
    f["cloud_bottom"] = pd.Series(np.fmin(a, b), index=df.index).where(~(np.isnan(a) | np.isnan(b)))
    f["vwap"] = session_vwap(df) if intraday else (h + l + c) / 3
    rng = h - l
    f["range"] = rng
    prev = rng.shift(1)
    for n in (3, 6, 20):
        f[f"min_range_prev{n}"] = prev.rolling(n).min()
    f["range_pos"] = ((c - l) / rng.replace(0, np.nan))
    f["vol_sma5"] = v.rolling(5).mean()
    f["vol_sma20"] = v.rolling(20).mean()
    f["max_high10"] = h.rolling(10).max()
    f["min_low10"] = l.rolling(10).min()
    f["rvol"] = v / v.shift(1).rolling(20).mean()
    if intraday:
        day = pd.Index(df.index.date)
        f["first_low"] = l.groupby(day).transform("first")
        f["first_high"] = h.groupby(day).transform("first")
    return pd.DataFrame(f, index=df.index)

FIELDS = sorted(set(build(pd.DataFrame({"open": [1.0] * 3, "high": [1.0] * 3, "low": [1.0] * 3, "close": [1.0] * 3, "volume": [1.0] * 3},
                                       index=pd.date_range("2026-01-01 09:15", periods=3, freq="15min")), True).columns))
