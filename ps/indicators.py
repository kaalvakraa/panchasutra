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


from numpy.lib.stride_tricks import sliding_window_view as _sw

# The arithmetic below works on plain numpy arrays and builds one table at the end: pandas adds about 30
# microseconds to every operation on a Series, which made up most of a scan's time. tests/test_indicators_fast.py
# checks every column against the earlier pandas version (tests/indicators_reference.py).


def _ewm_pandas(v: np.ndarray, alpha: float, min_periods: int = 0) -> np.ndarray:
    return pd.Series(v).ewm(alpha=alpha, adjust=False, min_periods=min_periods, ignore_na=True).mean().to_numpy()


def _ewm_direct(v: np.ndarray, alpha: float, min_periods: int = 0) -> np.ndarray:
    # the same routine pandas' ewm().mean() runs, called without building a Series around it
    v = np.ascontiguousarray(v, dtype=np.float64)
    return _CY_EWM(v, np.array([0], dtype=np.int64), np.array([len(v)], dtype=np.int64), max(int(min_periods), 1),
                   1.0 / alpha - 1.0, False, True, None, True)


def _pick_ewm():
    """Use pandas' own exponential-average routine directly when this pandas has it and it gives exactly what
    ewm().mean() gives; otherwise go through ewm()."""
    global _CY_EWM
    try:
        from pandas._libs.window.aggregations import ewm as _CY_EWM
        x = np.r_[np.nan, np.nan, np.linspace(1, 3, 40), np.nan, np.linspace(3, 2, 30)]
        for a, mp in ((1 / 14, 0), (2 / 21, 20), (0.2, 9)):
            if not np.array_equal(_ewm_direct(x, a, mp), _ewm_pandas(x, a, mp), equal_nan=True):
                return _ewm_pandas
        return _ewm_direct
    except Exception:
        return _ewm_pandas


_CY_EWM = None
_ewm = _pick_ewm()


def _wilder(v: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(v), np.nan)
    valid = np.flatnonzero(~np.isnan(v))
    if len(valid) < n or valid[0] + n > len(v):
        return out
    start = valid[0]
    tail = v[start + n - 1:].copy()
    tail[0] = np.nanmean(v[start:start + n])
    out[start + n - 1:] = _ewm(tail, 1 / n)
    return out


def _roll(v: np.ndarray, n: int, how) -> np.ndarray:
    """Rolling max / min / mean over n values, NaN until n values are in (as pandas' rolling with min_periods=n)."""
    out = np.full(len(v), np.nan)
    if len(v) >= n:
        out[n - 1:] = how(_sw(v, n), axis=1)
    return out


def _shift(v: np.ndarray, k: int) -> np.ndarray:
    out = np.full(len(v), np.nan)
    if k < len(v):
        out[k:] = v[:len(v) - k]
    return out


def _ema(v: np.ndarray, n: int) -> np.ndarray:
    return _ewm(v, 2 / (n + 1), n)


def _rsi(c: np.ndarray, n: int) -> np.ndarray:
    d = np.r_[np.nan, np.diff(c)]
    with np.errstate(invalid="ignore"):
        up = _wilder(np.where(np.isnan(d), np.nan, np.maximum(d, 0)), n)
        dn = _wilder(np.where(np.isnan(d), np.nan, np.maximum(-d, 0)), n)
        r = 100 - 100 / (1 + up / np.where(dn == 0, np.nan, dn))
        r = np.where((dn == 0) & (up > 0), 100.0, r)
        r = np.where((dn == 0) & (up == 0), 50.0, r)
    return r


def _dmi(h, l, c, n):
    up = np.r_[np.nan, np.diff(h)]
    dn = np.r_[np.nan, -np.diff(l)]
    with np.errstate(invalid="ignore"):
        pdm = np.where((up > dn) & (up > 0), up, 0.0)
        mdm = np.where((dn > up) & (dn > 0), dn, 0.0)
    pc = np.r_[np.nan, c[:-1]]
    tr = np.fmax(np.fmax(h - l, np.abs(h - pc)), np.abs(l - pc))
    tr[0] = pdm[0] = mdm[0] = np.nan
    atr = _wilder(tr, n)
    with np.errstate(divide="ignore", invalid="ignore"):
        pdi = 100 * _wilder(pdm, n) / atr
        mdi = 100 * _wilder(mdm, n) / atr
        tot = pdi + mdi
        dx = 100 * np.abs(pdi - mdi) / np.where(tot == 0, np.nan, tot)
    return pdi, mdi, _wilder(dx, n)


def _days(index):
    """For intraday bars: (start position of each bar's day, for every bar)."""
    d = index.normalize().asi8 if isinstance(index, pd.DatetimeIndex) else pd.DatetimeIndex(index).normalize().asi8
    new = np.r_[True, d[1:] != d[:-1]]
    starts = np.flatnonzero(new)
    return starts[np.cumsum(new) - 1]


def _cum_by_day(x: np.ndarray, first: np.ndarray) -> np.ndarray:
    cs = np.cumsum(x)
    before = np.r_[0.0, cs[:-1]]
    return cs - before[first]


# -- the Series versions, kept for callers outside the scan
def wilder(x: pd.Series, n: int) -> pd.Series:
    """Wilder's running average: the first value is the mean of the first n values, then
    avg = (prev * (n - 1) + x) / n, which is an exponential average with alpha 1/n. A missing value keeps the
    previous average."""
    return pd.Series(_wilder(np.asarray(x, dtype=float), n), index=x.index)


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    return pd.Series(_rsi(np.asarray(close, dtype=float), n), index=close.index)


def ema(x: pd.Series, n: int) -> pd.Series:
    return pd.Series(_ema(np.asarray(x, dtype=float), n), index=x.index)


def dmi(high, low, close, n: int = 14):
    """(+DI, -DI, ADX) with Wilder's smoothing."""
    idx = high.index
    p, m, a = _dmi(*(np.asarray(x, dtype=float) for x in (high, low, close)), n)
    return pd.Series(p, index=idx), pd.Series(m, index=idx), pd.Series(a, index=idx)


def session_vwap(df: pd.DataFrame) -> pd.Series:
    h, l, c, v = (df[k].to_numpy(dtype=float) for k in ("high", "low", "close", "volume"))
    return pd.Series(_vwap(h, l, c, v, _days(df.index)), index=df.index)


def _vwap(h, l, c, v, first):
    tp = (h + l + c) / 3
    pv = _cum_by_day(tp * v, first)
    vv = _cum_by_day(v, first)
    with np.errstate(divide="ignore", invalid="ignore"):
        out = pv / np.where(vv == 0, np.nan, vv)
    return np.where(np.isnan(out), tp, out)


def build(df: pd.DataFrame, intraday: bool) -> pd.DataFrame:
    """Every column the filters can name. `df` is sorted oldest first."""
    if df is None or not len(df):
        return pd.DataFrame()
    o, h, l, c, v = (df[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close", "volume"))
    f = {"open": o, "high": h, "low": l, "close": c, "volume": v}
    f["rsi14"] = _rsi(c, 14)
    f["rsi15"] = _rsi(c, 15)
    f["ema20"] = _ema(c, 20)
    f["ema50"] = _ema(c, 50)
    f["ema89_high"] = _ema(h, 89)
    f["ema89_low"] = _ema(l, 89)
    f["pdi14"], f["mdi14"], f["adx14"] = _dmi(h, l, c, 14)
    macd = _ema(c, 12) - _ema(c, 26)
    f["macd"] = macd
    f["macds"] = _ewm(macd, 2 / 10, 9)
    mx, mn, mean = np.max, np.min, np.mean
    conv = (_roll(h, 9, mx) + _roll(l, 9, mn)) / 2
    base = (_roll(h, 26, mx) + _roll(l, 26, mn)) / 2
    f["conversion"], f["base"] = conv, base
    a = _shift((conv + base) / 2, 26)
    b = _shift((_roll(h, 52, mx) + _roll(l, 52, mn)) / 2, 26)
    f["span_a"], f["span_b"] = a, b
    gap = np.isnan(a) | np.isnan(b)
    f["cloud_top"] = np.where(gap, np.nan, np.fmax(a, b))
    f["cloud_bottom"] = np.where(gap, np.nan, np.fmin(a, b))
    first = _days(df.index) if intraday else None
    f["vwap"] = _vwap(h, l, c, v, first) if intraday else (h + l + c) / 3
    rng = h - l
    f["range"] = rng
    prev = _shift(rng, 1)
    for n in (3, 6, 20):
        f[f"min_range_prev{n}"] = _roll(prev, n, mn)
    with np.errstate(divide="ignore", invalid="ignore"):
        f["range_pos"] = (c - l) / np.where(rng == 0, np.nan, rng)
        f["vol_sma5"] = _roll(v, 5, mean)
        f["vol_sma20"] = _roll(v, 20, mean)
        f["max_high10"] = _roll(h, 10, mx)
        f["min_low10"] = _roll(l, 10, mn)
        f["rvol"] = v / _roll(_shift(v, 1), 20, mean)
    if intraday:
        f["first_low"] = l[first]
        f["first_high"] = h[first]
    return pd.DataFrame(f, index=df.index, copy=False)

FIELDS = sorted(set(build(pd.DataFrame({"open": [1.0] * 3, "high": [1.0] * 3, "low": [1.0] * 3, "close": [1.0] * 3, "volume": [1.0] * 3},
                                       index=pd.date_range("2026-01-01 09:15", periods=3, freq="15min")), True).columns))
