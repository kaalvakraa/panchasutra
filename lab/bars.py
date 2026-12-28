"""Historical intraday bars for the strategy lab: Yahoo 5-minute (last 60 days) and 1-hour (last 2 years)
for every Nifty 500 / F&O stock and the main indices, cached on disk. Plain polite requests, one symbol
at a time; on HTTP 429 we wait, we do not work around it."""
import csv
import io
import sys
import threading
import time
import urllib.parse
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from sm import market as M          # noqa: E402
from ps import files                # noqa: E402

ROOT = M.DATA / "bars"
INDICES = {"NIFTY": "^NSEI", "BANKNIFTY": "^NSEBANK", "SENSEX": "^BSESN", "FINNIFTY": "NIFTY_FIN_SERVICE.NS",
           "MIDCPNIFTY": "NIFTY_MID_SELECT.NS", "NIFTYIT": "^CNXIT", "NIFTYAUTO": "^CNXAUTO", "NIFTYPHARMA": "^CNXPHARMA",
           "NIFTYMETAL": "^CNXMETAL", "NIFTYFMCG": "^CNXFMCG", "NIFTYREALTY": "^CNXREALTY", "NIFTYENERGY": "^CNXENERGY",
           "NIFTYPSUBANK": "^CNXPSUBANK", "NIFTYINFRA": "^CNXINFRA", "NIFTYMIDCAP": "NIFTY_MIDCAP_100.NS", "INDIAVIX": "^INDIAVIX"}
RANGE = {"5m": "60d", "60m": "730d", "1d": "5y"}


def yahoo(sym):
    return INDICES.get(sym, sym + ".NS")


def universe():
    """Nifty 500 plus every F&O stock (NSE's own lists)."""
    b = M.get("https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv").decode()
    syms = {r["Symbol"] for r in csv.DictReader(io.StringIO(b))}
    try:
        q = urllib.parse.quote("SECURITIES IN F&O")
        rows = M.get_json(f"https://www.nseindia.com/api/NextApi/apiClient/marketWatchApi?functionName=getIndicesData&symbol={q}")["data"]["data"]
        syms |= {r["symbol"] for r in rows if r.get("series") == "EQ"}
    except Exception:
        pass
    return sorted(syms)


def download(sym, tf):
    y = urllib.parse.quote(yahoo(sym))
    d = M.get_json(f"https://query1.finance.yahoo.com/v8/finance/chart/{y}?interval={tf}&range={RANGE[tf]}", 30)["chart"]["result"][0]
    o = d["indicators"]["quote"][0]
    df = pd.DataFrame({k: o[k] for k in ("open", "high", "low", "close", "volume")},
                      index=pd.to_datetime(d["timestamp"], unit="s", utc=True).tz_convert(M.IST)).dropna(subset=["open", "high", "low", "close"])
    df["volume"] = df["volume"].fillna(0)
    if tf != "1d":       # regular session only
        t = df.index.hour * 60 + df.index.minute
        df = df[(t >= 555) & (t < 930)]
    return df[~df.index.duplicated(keep="last")]


def path(sym, tf):
    return ROOT / tf / f"{sym}.pkl"


STEP = {"5m": 5, "60m": 60}


def clean(df, tf):
    """Only real session candles: each starts on its slot, counted from 09:15, before 15:30. While the market trades,
    Yahoo ends an intraday download with a loose extra row stamped with the second of the last trade (15:15:27), so
    every refresh used to leave one more false candle in the history; brokers also send rows from after 15:30."""
    step = STEP.get(tf)
    if step is None or df is None or not len(df) or not isinstance(df.index, pd.DatetimeIndex):
        return df
    t = df.index if df.index.tz is None else df.index.tz_convert(M.IST)
    m = t.hour * 60 + t.minute
    ok = (m >= 555) & (m < 930) & (t.second == 0) & ((m - 555) % step == 0)
    return df if ok.all() else df[ok]


def tidy(df, tf):
    """Candles as they are kept: real session candles only, and one a day in the daily series."""
    return traded(_one_a_day(df)) if tf == "1d" else clean(df, tf)


def traded(df):
    """Daily candles without the ones of days nobody traded: for a holiday it did not know of (15 Jan 2026) Yahoo sends the last
    close as open, high, low and close with no volume, and every "yesterday" and "last 20 days" of a screener then reads it."""
    if df is None or not len(df) or "volume" not in df:
        return df
    empty = (df["volume"].fillna(0) == 0) & (df["high"] == df["low"]) & (df["open"] == df["close"])
    return df[~empty] if empty.any() else df


def _one_a_day(df):
    """Daily candles all start at 09:15, as Yahoo's do. Brokers and NSE's files stamp theirs at midnight (or 05:30),
    and next to a Yahoo candle that made two candles of one day."""
    if df is None or not len(df) or not isinstance(df.index, pd.DatetimeIndex) or df.index.tz is None:
        return df
    t = df.index.tz_convert(M.IST)
    if (t.hour * 60 + t.minute == 555).all() and (t.second == 0).all():
        return df
    df = df.set_axis(t.normalize() + pd.Timedelta(hours=9, minutes=15))
    return df[~df.index.duplicated(keep="last")]


def read(p):
    """The table stored at `p`; None without one. A file that cannot be read (the app was closed while an earlier
    version was writing it) counts as missing, so the next download makes it again."""
    if not p.exists():
        return None
    try:
        return pd.read_pickle(p)
    except PermissionError:
        raise                              # there, but another program has it open: not a reason to start over
    except Exception:
        return None


def write(df, p):
    """Store a table without ever leaving half a file: the app can be closed at any moment."""
    tmp = p.with_name(f"{p.name}.{threading.get_ident()}.tmp")
    df.to_pickle(tmp)
    files.replace(tmp, p)


def save(sym, tf, df):
    """Merge with what is already on disk so the history keeps growing day after day."""
    p = path(sym, tf)
    p.parent.mkdir(parents=True, exist_ok=True)
    old = tidy(read(p), tf)
    if old is not None:
        df = pd.concat([old, tidy(df, tf)])
        df = df[~df.index.duplicated(keep="last")].sort_index()
    write(tidy(df, tf), p)


def load(sym, tf):
    return tidy(read(path(sym, tf)), tf)


def fetch_all(syms, tfs=("5m", "60m", "1d"), fresh_hours=6, log=print):
    done = 0
    for i, s in enumerate(syms):
        for tf in tfs:
            p = path(s, tf)
            if p.exists() and time.time() - p.stat().st_mtime < fresh_hours * 3600:
                continue
            for attempt in range(4):
                try:
                    save(s, tf, download(s, tf))
                    done += 1
                    break
                except Exception as e:
                    if "429" in str(e):
                        log(f"429 from Yahoo, waiting 90s ({s} {tf})")
                        time.sleep(90)
                        continue
                    log(f"skip {s} {tf}: {str(e)[:80]}")
                    break
            time.sleep(0.4)
        if i % 25 == 0:
            log(f"{i}/{len(syms)} symbols, {done} files")
    log(f"done: {done} files")


if __name__ == "__main__":
    syms = list(INDICES) + universe()
    print(len(syms), "symbols", flush=True)
    fetch_all(syms, log=lambda m: print(m, flush=True))
