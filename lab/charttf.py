"""Every chart timeframe from 1 minute to 1 month, for the stock window and the Market Lab charts.

Yahoo gives 1m, 5m, 15m, 30m, 60m, 1d, 1wk and 1mo candles directly. The others are built from smaller ones,
anchored to the NSE session that opens at 09:15 IST, the way trading terminals draw them:

    3m  from 1m candles   09:15, 09:18, ...
    2h  from 60m candles  09:15, 11:15, 13:15, 15:15 (the last one holds 15:15 to 15:30)
    4h  from 60m candles  09:15, 13:15

Any other time frame can be typed: minutes (7m, 45), hours (3h), days (2d), weeks (3w) and months (6M). A typed minute frame
starts again at 09:15 every day; days are grouped from the first trading day of each year, weeks and months likewise.

A candle is only built from the candles inside it, so a gap stays a gap."""
import re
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


MOST = {"m": 720, "d": 250, "wk": 52, "mo": 60}
TYPED = re.compile(r"(\d{1,3})\s*(m|min|h|H|d|D|w|W|wk|M|mo)?")


def custom(tf):
    """(number, "m" | "d" | "wk" | "mo") for a typed time frame such as "7m", "3h", "2D" or "6M"; None when it is not one.
    A number alone means minutes, as on TradingView; a capital M means months."""
    m = TYPED.fullmatch(str(tf or "").strip())
    if not m:
        return None
    n, u = int(m[1]), m[2] or "m"
    if u in ("h", "H"):
        n, u = n * 60, "m"
    u = {"min": "m", "D": "d", "w": "wk", "W": "wk", "M": "mo"}.get(u, u)
    return (n, u) if 1 <= n <= MOST[u] else None


def norm(tf):
    """The canonical key for a timeframe name ("1H", "W", "4h", "7m", "3d", ...). Raises ValueError for one that is not a time frame."""
    tf = str(tf or "").strip()
    tf = ALIASES.get(tf, tf)
    if tf in TFS:
        return tf
    c = custom(tf)
    if c is None:
        raise ValueError(f"unknown timeframe {tf!r}; type minutes (7), hours (3h), days (2d), weeks (3w) or months (6M)")
    key = f"{c[0]}{c[1]}"
    return {"1m": "1m", "120m": "2h", "240m": "4h", "1d": "1d", "1wk": "1wk", "1mo": "1mo"}.get(key, key)


def is_custom(tf):
    return norm(tf) not in TFS


def kind(tf):
    """"intraday", "1d", "1wk" or "1mo": what a time frame behaves like."""
    tf = norm(tf)
    if tf in INTRADAY:
        return "intraday"
    if tf in TFS:
        return tf
    n, u = custom(tf)
    return "intraday" if u == "m" else f"1{u}"


def minutes(tf):
    """How long a candle of an intraday time frame lasts."""
    tf = norm(tf)
    return SECONDS[tf] // 60 if tf in SECONDS else custom(tf)[0] if kind(tf) == "intraday" else None


def base(tf):
    """The candles a time frame is built from: "1m", "5m", "60m" or "1d"."""
    tf = norm(tf)
    if kind(tf) != "intraday":
        return "1d"
    n = minutes(tf)
    return "60m" if n % 60 == 0 else "5m" if n % 5 == 0 else "1m"


def labels():
    return [[k, v[3]] for k, v in TFS.items()]


def resample(df, rule):
    """Bigger candles from smaller ones. `rule` is a time frame ("7m", "3d") or a pandas minute rule ("15min"): minute
    candles start at 09:15 IST each day, days, weeks and months are counted from the first one of the year."""
    if df is None or not len(df):
        return df
    m = re.fullmatch(r"(\d+)min", rule)
    n, u = (int(m[1]), "m") if m else custom(rule)
    idx = df.index
    ist = idx.tz_convert(IST) if idx.tz is not None else idx.tz_localize("UTC").tz_convert(IST)
    x = df.set_axis(ist)
    day = ist.normalize()
    if u == "m":
        key = [day, (ist.hour * 60 + ist.minute - 555) // n]
    elif u == "d":
        seen = pd.Series(day, index=day)
        rank = seen.groupby(seen.index.year).rank(method="dense").astype(int).values - 1
        key = [day.year, rank // n]
    elif u == "wk":
        iso = day.isocalendar()
        key = [iso["year"].values, (iso["week"].values - 1) // n]
    else:
        key = [(day.year * 12 + day.month - 1) // n]
    agg = {"open": "first", "high": "max", "low": "min", "close": "last"}
    if "volume" in x:
        agg["volume"] = "sum"
    x = x.assign(_at=ist)
    g = x.groupby(key, sort=True)
    out = g.agg({**agg, "_at": "first"})
    at = pd.DatetimeIndex(out.pop("_at"))
    if u == "m":                                  # a candle is named by the time it starts, even when its first minute is missing
        at = at.normalize() + pd.to_timedelta(555 + ((at.hour * 60 + at.minute - 555) // n) * n, unit="min")
    out = out.set_axis(pd.DatetimeIndex(at, name=None)).dropna(subset=["open", "high", "low", "close"])
    return out.tz_convert("UTC") if idx.tz is not None else out.tz_convert("UTC").tz_localize(None)


def yahoo(ysym, tf, get_json):
    """(candles DataFrame indexed by UTC time, Yahoo's meta) for one Yahoo symbol and timeframe."""
    tf = norm(tf)
    if tf in TFS:
        interval, rng, rule, _ = TFS[tf]
    else:                                          # a typed one: from the smallest candles Yahoo keeps long enough
        interval, rng, rule = {"1m": ("1m", "7d", tf), "5m": ("5m", "60d", tf), "60m": ("60m", "2y", tf), "1d": ("1d", "10y", tf)}[base(tf)]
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
    return 2 if kind(tf) == "intraday" and minutes(tf) < 15 else 3


def candles(df):
    return [{"time": int(t.timestamp()), "open": r.open, "high": r.high, "low": r.low, "close": r.close, "volume": r.volume}
            for t, r in df.iterrows()]
