"""Every chart timeframe from 1 minute to 1 month, for the stock window and the Market Lab charts.

Yahoo gives 1m, 5m, 15m, 30m, 60m, 1d, 1wk and 1mo candles directly. The others are built from smaller ones,
anchored to the NSE session that opens at 09:15 IST, the way trading terminals draw them:

    3m  from 1m candles   09:15, 09:18, ...
    2h  from 60m candles  09:15, 11:15, 13:15, 15:15 (the last one holds 15:15 to 15:30)
    4h  from 60m candles  09:15, 13:15

A candle is only built from the candles inside it, so a gap stays a gap."""
import urllib.error
import urllib.parse

import pandas as pd

IST = "Asia/Kolkata"
# key: (Yahoo interval, Yahoo range, resample rule or None, label)
TFS = {
    "1m": ("1m", "7d", None, "1m"),
    "3m": ("1m", "7d", "3min", "3m"),
    "5m": ("5m", "1mo", None, "5m"),
    "15m": ("15m", "60d", None, "15m"),
    "30m": ("30m", "60d", None, "30m"),
    "60m": ("60m", "2y", None, "1H"),
    "2h": ("60m", "2y", "120min", "2H"),
    "4h": ("60m", "2y", "240min", "4H"),
    "1d": ("1d", "5y", None, "D"),
    "1wk": ("1wk", "10y", None, "W"),
    "1mo": ("1mo", "max", None, "M"),
}
ALIASES = {"1h": "60m", "h1": "60m", "d": "1d", "D": "1d", "1D": "1d", "w": "1wk", "W": "1wk", "1w": "1wk", "M": "1mo", "mo": "1mo",
           "2H": "2h", "4H": "4h", "1H": "60m"}
INTRADAY = {"1m", "3m", "5m", "15m", "30m", "60m", "2h", "4h"}
SECONDS = {"1m": 60, "3m": 180, "5m": 300, "15m": 900, "30m": 1800, "60m": 3600, "2h": 7200, "4h": 14400}


def norm(tf):
    """The canonical key for a timeframe name ("1H", "W", "4h", ...). Raises ValueError for one it does not know."""
    tf = str(tf or "").strip()
    tf = ALIASES.get(tf, tf)
    if tf not in TFS:
        raise ValueError(f"unknown timeframe {tf!r}; use one of {', '.join(v[3] for v in TFS.values())}")
    return tf


def labels():
    return [[k, v[3]] for k, v in TFS.items()]


def resample(df, rule):
    """Bigger candles from smaller ones, each starting at 09:15 IST plus a whole number of candles."""
    if df is None or not len(df):
        return df
    idx = df.index
    ist = idx.tz_convert(IST) if idx.tz is not None else idx.tz_localize("UTC").tz_convert(IST)
    x = df.set_axis(ist)
    agg = {"open": "first", "high": "max", "low": "min", "close": "last"}
    if "volume" in x:
        agg["volume"] = "sum"
    out = x.resample(rule, origin="start_day", offset="9h15min", label="left", closed="left").agg(agg)
    out = out.dropna(subset=["open", "high", "low", "close"])
    return out.tz_convert("UTC") if idx.tz is not None else out.tz_convert("UTC").tz_localize(None)


def yahoo(ysym, tf, get_json):
    """(candles DataFrame indexed by UTC time, Yahoo's meta) for one Yahoo symbol and timeframe."""
    tf = norm(tf)
    interval, rng, rule, _ = TFS[tf]
    try:
        d = get_json(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(ysym)}?interval={interval}&range={rng}")["chart"]["result"][0]
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        raise LookupError(f"No prices were found for {ysym.removesuffix('.NS')}. Check the symbol; a newly listed stock can take a day or two to appear.") from None
    o = d["indicators"]["quote"][0]
    df = pd.DataFrame({k: o[k] for k in ("open", "high", "low", "close", "volume")},
                      index=pd.to_datetime(d["timestamp"], unit="s", utc=True)).dropna(subset=["open", "high", "low", "close"])
    df["volume"] = df["volume"].fillna(0)
    if interval == "1d":                     # the same candles as the scans and the radar read
        from lab import bars
        df = bars.traded(df)
    if rule:
        df = resample(df, rule)
    return df, d.get("meta") or {}


def smc_window(tf):
    """How many candles each side a swing needs on this timeframe (the smart-money read)."""
    return 2 if norm(tf) in ("1m", "3m", "5m") else 3


def candles(df):
    return [{"time": int(t.timestamp()), "open": r.open, "high": r.high, "low": r.low, "close": r.close, "volume": r.volume}
            for t, r in df.iterrows()]
