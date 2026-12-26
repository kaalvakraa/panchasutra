"""NSE's full-market daily bhavcopy (one download for every stock), for the cloud end-of-day run (v0.3 part 6), where
there is no broker. The UDiFF file of the day: .../content/cm/BhavCopy_NSE_CM_0_0_0_<YYYYMMDD>_F_0000.csv.zip, with
one row per instrument (TckrSymb, SctySrs, OpnPric, HghPric, LwPric, ClsPric, TtlTradgVol). Equity rows (series EQ)
become each stock's daily candle; split and bonus adjustment is applied as for every other daily source (ps/adjust.py
through ps/nse.merge).

table() reads the whole file for the NSE cash 2000 list (ps/nse2000.py): every share series with its ISIN, name, traded
value and previous close. It is strict about what it needs (the symbol, the series, the four prices, the right day) and
does not mind anything else in the file."""
import csv
import io
import math
import zipfile
from datetime import datetime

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
        if day is not None and _date(r.get("TradDt") or "") not in (None, day):
            continue                                   # a file of another day must not become today's candle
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


# ----------------------------------------------------------------------------- the whole file (NSE cash 2000)
SHARES = ("EQ", "BE", "BZ")                # ordinary shares; BE and BZ settle trade by trade: delivery only
SME = ("SM", "ST", "SZ")                   # the small and medium companies' board
NEED = {"sym": "TckrSymb", "series": "SctySrs", "open": "OpnPric", "high": "HghPric", "low": "LwPric", "close": "ClsPric"}
MAY = {"isin": "ISIN", "name": "FinInstrmNm", "volume": "TtlTradgVol", "value": "TtlTrfVal", "prev": "PrvsClsgPric", "date": "TradDt", "segment": "Sgmt"}


class BadFile(ValueError):
    """The file is not the day's bhavcopy, or not one this app can read."""


def _date(v):
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d-%b-%Y", "%d/%m/%Y", "%Y%m%d"):
        try:
            return datetime.strptime(v.strip(), fmt).date()
        except ValueError:
            continue
    return None


def _positive(v):
    try:
        x = float(str(v).replace(",", "").strip())
    except ValueError:
        return None
    return x if math.isfinite(x) and x > 0 else None


def table(raw, day, least=500):
    """The day's file (zip or CSV) -> [{"sym", "series", "isin", "name", "open", "high", "low", "close", "volume", "value"
    (rupees), "prev"}] for shares, the SME board and exchange traded funds. Raises BadFile when a column it needs is
    missing, when the file is of another day, or when fewer than `least` rows can be read."""
    if raw[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                name = next((n for n in z.namelist() if n.lower().endswith(".csv")), None)
                if name is None:
                    raise BadFile("the zip has no CSV file in it")
                raw = z.read(name)
        except (zipfile.BadZipFile, EOFError, OSError) as e:
            raise BadFile(f"the zip is damaged ({type(e).__name__})") from None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    rows = csv.reader(io.StringIO(text))
    at = {h.strip().lower(): i for i, h in enumerate(next(rows, []))}
    lost = [c for c in NEED.values() if c.lower() not in at]
    if lost:
        raise BadFile("the file has no column " + ", ".join(lost) + ": NSE may have changed its layout")
    col = {k: at.get(c.lower()) for k, c in {**NEED, **MAY}.items()}
    get = lambda r, k: r[col[k]].strip() if col[k] is not None and col[k] < len(r) else ""
    out, bad, looked = [], 0, False
    for r in rows:
        if not r or not any(r):
            continue
        if not looked and get(r, "date"):          # every row has the day; one is enough
            looked, d = True, _date(get(r, "date"))
            if d is None:
                raise BadFile(f"the day in the file cannot be read ({get(r, 'date')[:20]})")
            if d != day:
                raise BadFile(f"the file is of {d:%d %b %Y}, not of {day:%d %b %Y}")
        series = get(r, "series").upper()
        if series not in SHARES + SME or (get(r, "segment") or "CM").upper() != "CM":
            continue
        o, h, lo, c = (_positive(get(r, k)) for k in ("open", "high", "low", "close"))
        sym = get(r, "sym").upper()
        if not sym or None in (o, h, lo, c) or h < lo or not lo * 0.999 <= c <= h * 1.001:
            bad += 1
            continue
        volume = _positive(get(r, "volume")) or 0.0
        out.append({"sym": sym, "series": series, "isin": get(r, "isin").upper(), "name": get(r, "name"), "open": o, "high": h, "low": lo, "close": c,
                    "volume": volume, "value": _positive(get(r, "value")) or volume * c, "prev": _positive(get(r, "prev")) or 0.0})
    if len(out) < least or bad > max(20, len(out) // 10):
        raise BadFile(f"only {len(out)} shares could be read from the file" + (f", {bad} rows made no sense" if bad else ""))
    return out
