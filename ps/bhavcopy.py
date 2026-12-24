"""NSE's full-market daily bhavcopy (one download for every stock), for the cloud end-of-day run (v0.3 part 6), where
there is no broker. The UDiFF file of the day: .../content/cm/BhavCopy_NSE_CM_0_0_0_<YYYYMMDD>_F_0000.csv.zip, with
one row per instrument (TckrSymb, SctySrs, OpnPric, HghPric, LwPric, ClsPric, TtlTradgVol). Equity rows (series EQ)
become each stock's daily candle; split and bonus adjustment is applied as for every other daily source (ps/adjust.py
through ps/nse.merge)."""
import csv
import io
import zipfile

import pandas as pd

from sm import market as M

URL = "https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{d:%Y%m%d}_F_0000.csv.zip"


def parse(raw, day=None):
    """The zip (or plain CSV) -> {symbol: {open, high, low, close, volume}} for equity rows."""
    if raw[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            raw = z.read(z.namelist()[0])
    out = {}
    for r in csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))):
        if (r.get("SctySrs") or "").strip() != "EQ":
            continue
        try:
            out[r["TckrSymb"].strip()] = {"open": float(r["OpnPric"]), "high": float(r["HghPric"]), "low": float(r["LwPric"]),
                                          "close": float(r["ClsPric"]), "volume": float(r.get("TtlTradgVol") or 0)}
        except (KeyError, ValueError):
            continue
    return out


def fetch(day, get=None):
    """Download and parse the day's bhavcopy ({} when NSE has not published it or refused)."""
    get = get or (lambda url: M.get(url, 30))
    try:
        return parse(get(URL.format(d=day)), day)
    except Exception:
        return {}


def store(rows, day, symbols):
    """Each of `symbols` found in the bhavcopy gets its candle for `day` merged into its stored daily bars.
    Returns the symbols that were missing (to be fetched from Yahoo)."""
    from . import nse
    missing = []
    for s in symbols:
        r = rows.get(s)
        if not r:
            missing.append(s)
            continue
        df = pd.DataFrame([r], index=pd.DatetimeIndex([pd.Timestamp(day).tz_localize(M.IST)]))
        try:
            nse.merge(s, df)
        except Exception:
            missing.append(s)
    return missing
