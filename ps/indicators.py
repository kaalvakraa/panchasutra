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


# ---------------------------------------------------------------------------------------------------------------
# Indicators with your own settings, for the screeners you build yourself (as Chartink lets you pick any length).
# A column name carries its settings: sma_close_50 is the 50-bar simple average of the close, bbu_20_2p5 the upper
# Bollinger band of 20 bars at 2.5 deviations ("p" stands for the decimal point). They are worked out only when a
# screener asks for them, on the same candles the built-in columns use.
import re as _re

SOURCES = ("open", "high", "low", "close", "volume", "hl2", "hlc3", "ohlc4")
_NUM = r"(\d+(?:p\d+)?)"
PARAMS = {
    # key: (regex after the key, label, what the numbers are)
    "sma": (rf"_({'|'.join(SOURCES)})_{_NUM}", "SMA({src}, {0})"),
    "ema": (rf"_({'|'.join(SOURCES)})_{_NUM}", "EMA({src}, {0})"),
    "wma": (rf"_({'|'.join(SOURCES)})_{_NUM}", "WMA({src}, {0})"),
    "rsi": (rf"_{_NUM}", "RSI({0})"),
    "atr": (rf"_{_NUM}", "ATR({0})"),
    "adx": (rf"_{_NUM}", "ADX({0})"),
    "pdi": (rf"_{_NUM}", "+DI({0})"),
    "mdi": (rf"_{_NUM}", "-DI({0})"),
    "cci": (rf"_{_NUM}", "CCI({0})"),
    "mfi": (rf"_{_NUM}", "MFI({0})"),
    "willr": (rf"_{_NUM}", "Williams %R({0})"),
    "roc": (rf"_{_NUM}", "Rate of change({0})"),
    "stochk": (rf"_{_NUM}_{_NUM}", "Stochastic %K({0}, {1})"),
    "stochd": (rf"_{_NUM}_{_NUM}_{_NUM}", "Stochastic %D({0}, {1}, {2})"),
    "bbu": (rf"_{_NUM}_{_NUM}", "upper Bollinger band({0}, {1})"),
    "bbl": (rf"_{_NUM}_{_NUM}", "lower Bollinger band({0}, {1})"),
    "bbm": (rf"_{_NUM}", "middle Bollinger band({0})"),
    "supertrend": (rf"_{_NUM}_{_NUM}", "Supertrend({0}, {1})"),
    "maxhigh": (rf"_{_NUM}", "highest high of {0} bars"),
    "minlow": (rf"_{_NUM}", "lowest low of {0} bars"),
    "maxclose": (rf"_{_NUM}", "highest close of {0} bars"),
    "minclose": (rf"_{_NUM}", "lowest close of {0} bars"),
    "volsma": (rf"_{_NUM}", "{0}-bar average volume"),
    "macd": (rf"_{_NUM}_{_NUM}", "MACD line({0}, {1})"),
    "macds": (rf"_{_NUM}_{_NUM}_{_NUM}", "MACD signal({0}, {1}, {2})"),
    "macdh": (rf"_{_NUM}_{_NUM}_{_NUM}", "MACD histogram({0}, {1}, {2})"),
    "obv": ("", "on-balance volume"),
    "chgpct": ("", "change % from the bar before"),
}
_PARAM_RE = _re.compile(r"^(" + "|".join(sorted(PARAMS, key=len, reverse=True)) + r")(.*)$")
MAX_LEN = 500
FRACTION = {"supertrend": 1, "bbu": 1, "bbl": 1}      # which setting may have a decimal part: the multiplier


def _n(s):
    return float(s.replace("p", ".")) if "p" in s else int(s)


def parse_param(field):
    """(kind, source or None, [numbers]) for a column with settings, or None when the name is not one."""
    m = _PARAM_RE.match(field or "")
    if not m:
        return None
    kind, rest = m.group(1), m.group(2)
    pat = PARAMS[kind][0]
    mm = _re.fullmatch(pat, rest)
    if not mm:
        return None
    g = list(mm.groups())
    src = g.pop(0) if kind in ("sma", "ema", "wma") else None
    nums = [_n(x) for x in g]
    if any(isinstance(v, float) and i != FRACTION.get(kind) for i, v in enumerate(nums)):
        return None                                  # a number of bars is a whole number
    if any((isinstance(v, int) and not 1 <= v <= MAX_LEN) or (isinstance(v, float) and not 0 < v <= 50) for v in nums):
        return None
    return kind, src, nums


def is_param(field):
    return parse_param(field) is not None


def param_label(field):
    p = parse_param(field)
    if not p:
        return field
    kind, src, nums = p
    return PARAMS[kind][1].format(*[f"{v:g}" if isinstance(v, float) else v for v in nums], src=src)


def param_name(kind, *nums, src=None):
    """The column name for an indicator and its settings: param_name("sma", 50, src="close") -> "sma_close_50"."""
    parts = [kind] + ([src] if src else []) + [str(v).replace(".", "p") if isinstance(v, float) and v != int(v) else str(int(v)) for v in nums]
    name = "_".join(parts)
    if not is_param(name):
        raise ValueError(f"not a known indicator with these settings: {name}")
    return name


def _src(t, src):
    o, h, l, c, v = (t[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close", "volume"))
    return {"open": o, "high": h, "low": l, "close": c, "volume": v, "hl2": (h + l) / 2, "hlc3": (h + l + c) / 3, "ohlc4": (o + h + l + c) / 4}[src]


def _wma(x, n):
    out = np.full(len(x), np.nan)
    if len(x) >= n:
        w = np.arange(1, n + 1, dtype=float)
        out[n - 1:] = _sw(x, n) @ w / w.sum()
    return out


def _tr(h, l, c):
    pc = np.r_[np.nan, c[:-1]]
    tr = np.fmax(np.fmax(h - l, np.abs(h - pc)), np.abs(l - pc))
    tr[0] = h[0] - l[0]
    return tr


def param_column(field, t):
    """The values of a column with settings for an indicator table `t` (which has open, high, low, close, volume)."""
    kind, src, nums = parse_param(field)
    h, l, c, v = (t[k].to_numpy(dtype=float) for k in ("high", "low", "close", "volume"))
    mx, mn, mean = np.max, np.min, np.mean
    with np.errstate(divide="ignore", invalid="ignore"):
        if kind == "sma":
            return _roll(_src(t, src), nums[0], mean)
        if kind == "ema":
            return _ema(_src(t, src), nums[0])
        if kind == "wma":
            return _wma(_src(t, src), nums[0])
        if kind == "rsi":
            return _rsi(c, nums[0])
        if kind == "atr":
            return _wilder(_tr(h, l, c), nums[0])
        if kind in ("adx", "pdi", "mdi"):
            p, m, a = _dmi(h, l, c, nums[0])
            return {"adx": a, "pdi": p, "mdi": m}[kind]
        if kind == "cci":
            tp = (h + l + c) / 3
            n = nums[0]
            sma = _roll(tp, n, mean)
            md = np.full(len(tp), np.nan)
            if len(tp) >= n:
                w = _sw(tp, n)
                md[n - 1:] = np.mean(np.abs(w - w.mean(axis=1, keepdims=True)), axis=1)
            return (tp - sma) / (0.015 * np.where(md == 0, np.nan, md))
        if kind == "mfi":
            n = nums[0]
            tp = (h + l + c) / 3
            d = np.r_[np.nan, np.diff(tp)]
            pos = np.where(d > 0, tp * v, 0.0)
            neg = np.where(d < 0, tp * v, 0.0)
            pos[0] = neg[0] = np.nan
            sp, sn = _roll(pos, n, np.sum), _roll(neg, n, np.sum)
            return np.where(sn == 0, 100.0, 100 - 100 / (1 + sp / np.where(sn == 0, np.nan, sn)))
        if kind == "willr":
            n = nums[0]
            hh, ll = _roll(h, n, mx), _roll(l, n, mn)
            return -100 * (hh - c) / np.where(hh == ll, np.nan, hh - ll)
        if kind == "roc":
            p = _shift(c, nums[0])
            return 100 * (c - p) / p
        if kind in ("stochk", "stochd"):
            n, k = nums[0], nums[1]
            hh, ll = _roll(h, n, mx), _roll(l, n, mn)
            raw = 100 * (c - ll) / np.where(hh == ll, np.nan, hh - ll)
            kk = _roll(raw, k, mean) if k > 1 else raw
            return kk if kind == "stochk" else _roll(kk, nums[2], mean)
        if kind in ("bbu", "bbl", "bbm"):
            n = nums[0]
            m = _roll(c, n, mean)
            if kind == "bbm":
                return m
            sd = _roll(c, n, np.std)
            return m + nums[1] * sd if kind == "bbu" else m - nums[1] * sd
        if kind == "supertrend":
            return _supertrend(h, l, c, nums[0], float(nums[1]))
        if kind == "maxhigh":
            return _roll(h, nums[0], mx)
        if kind == "minlow":
            return _roll(l, nums[0], mn)
        if kind == "maxclose":
            return _roll(c, nums[0], mx)
        if kind == "minclose":
            return _roll(c, nums[0], mn)
        if kind == "volsma":
            return _roll(v, nums[0], mean)
        if kind == "macd":
            return _ema(c, nums[0]) - _ema(c, nums[1])
        if kind in ("macds", "macdh"):
            m = _ema(c, nums[0]) - _ema(c, nums[1])
            s = _ewm(m, 2 / (nums[2] + 1), nums[2])
            return s if kind == "macds" else m - s
        if kind == "obv":
            d = np.sign(np.r_[0.0, np.diff(c)])
            return np.cumsum(d * v)
        if kind == "chgpct":
            p = _shift(c, 1)
            return 100 * (c - p) / p
    raise ValueError(field)


def _supertrend(h, l, c, n, k):
    """Supertrend line (as TradingView draws it): below price in an uptrend, above it in a downtrend."""
    atr = _wilder(_tr(h, l, c), n)
    mid = (h + l) / 2
    up_b, dn_b = mid + k * atr, mid - k * atr
    out = np.full(len(c), np.nan)
    pu = pd_ = prev = None
    for i in range(len(c)):
        if np.isnan(atr[i]):
            continue
        u, d = up_b[i], dn_b[i]
        pc = c[i - 1] if i else np.nan
        if pd_ is not None:
            d = d if (d > pd_ or pc < pd_) else pd_
        if pu is not None:
            u = u if (u < pu or pc > pu) else pu
        if prev is None:
            up = False
        elif prev == pu:
            up = c[i] > u
        else:
            up = not (c[i] < d)
        out[i] = d if up else u
        pu, pd_, prev = u, d, out[i]
    return out
