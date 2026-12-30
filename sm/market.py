"""NSE clock in IST (hours, holidays) and plain HTTP helpers shared by the app."""
import gzip
import http.client
import json
import os
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

IST = ZoneInfo("Asia/Kolkata")
UA = {"User-Agent": "Mozilla/5.0"}
# PANCHASUTRA_DATA lets the installed desktop app keep its data in the user's profile (Program Files is read-only)
DATA = Path(os.environ.get("PANCHASUTRA_DATA") or Path(__file__).resolve().parent.parent / "data")
DATA.mkdir(parents=True, exist_ok=True)
HOLI = DATA / "holidays.json"


_POOL = threading.local()                  # each download thread keeps one open connection per website


def _plain_get(url, timeout):
    """The simple way: a new connection for every request (used behind a proxy, after a redirect, or on error)."""
    old = os.environ.get("PANCHASUTRA_PLAIN_HTTP") == "old"      # the benchmark's "before": no gzip either
    req = urllib.request.Request(url, headers=UA if old else {**UA, "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
        return gzip.decompress(body) if r.headers.get("Content-Encoding") == "gzip" else body


def get(url, timeout=20):
    """Download `url`. Reuses this thread's open HTTPS connection to the same website (no new TLS handshake per
    request) and asks for gzip, which makes Yahoo's and NSE's JSON several times smaller on the wire."""
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or urllib.request.getproxies().get("https") or os.environ.get("PANCHASUTRA_PLAIN_HTTP"):
        return _plain_get(url, timeout)
    conns = getattr(_POOL, "conns", None)
    if conns is None:
        conns = _POOL.conns = {}
    path = (u.path or "/") + ("?" + u.query if u.query else "")
    for attempt in (0, 1):
        c = conns.get(u.netloc)
        if c is None:
            c = conns[u.netloc] = http.client.HTTPSConnection(u.netloc, timeout=timeout, context=_ssl_context())
        c.timeout = timeout
        try:
            c.request("GET", path, headers={**UA, "Accept-Encoding": "gzip", "Connection": "keep-alive"})
            r = c.getresponse()
            body = r.read()
        except (http.client.HTTPException, OSError):
            c.close()
            conns.pop(u.netloc, None)
            if attempt:
                raise
            continue                                 # the website closed an idle connection: open a new one once
        if r.getheader("Connection", "").lower() == "close" or r.will_close:
            c.close()
            conns.pop(u.netloc, None)
        if 300 <= r.status < 400:
            return _plain_get(url, timeout)          # let urllib follow redirects
        if r.status >= 400:
            raise urllib.error.HTTPError(url, r.status, r.reason, r.headers, None)
        return gzip.decompress(body) if r.getheader("Content-Encoding") == "gzip" else body


_SSL = {}


def _ssl_context():
    if "ctx" not in _SSL:
        _SSL["ctx"] = ssl.create_default_context()
    return _SSL["ctx"]


def get_json(url, timeout=20):
    return json.loads(get(url, timeout))


_HOLI_MEM = {"days": None, "until": 0.0}


def holidays():
    """NSE trading holidays from NSE's public list, refreshed once a week. Kept in memory, and a failed download
    is not tried again for an hour (callers ask every few seconds)."""
    if _HOLI_MEM["days"] is not None and time.time() < _HOLI_MEM["until"]:
        return _HOLI_MEM["days"]
    try:
        d = json.loads(HOLI.read_text())
        if time.time() - d["fetched"] < 7 * 86400:
            _HOLI_MEM.update(days=set(d["days"]), until=time.time() + 600)
            return _HOLI_MEM["days"]
    except Exception:
        d = None
    try:
        rows = get_json("https://www.nseindia.com/api/holiday-master?type=trading", 15).get("CM", [])
        days = sorted({datetime.strptime(r["tradingDate"], "%d-%b-%Y").date().isoformat() for r in rows})
        HOLI.write_text(json.dumps({"days": days, "fetched": time.time()}))
        _HOLI_MEM.update(days=set(days), until=time.time() + 600)
        return _HOLI_MEM["days"]
    except Exception:
        _HOLI_MEM.update(days=set(d["days"]) if d else fallback_holidays(), until=time.time() + 3600)
        return _HOLI_MEM["days"]


FALLBACK = Path(__file__).resolve().parent.parent / "ps" / "data" / "nse_holidays.json"


def fallback_holidays():
    """NSE's holidays as committed in ps/data/nse_holidays.json: used when NSE does not answer and nothing is cached
    (the cloud's first run)."""
    try:
        d = json.loads(FALLBACK.read_text(encoding="utf-8"))
        return {x for days in d.get("years", {}).values() for x in days}
    except Exception:
        return set()


def now_ist():
    return datetime.now(IST)


def is_trading_day(d, hol=None):
    return d.weekday() < 5 and d.isoformat() not in (hol if hol is not None else holidays())


def market_status(t=None):
    t = t or now_ist()
    m = t.hour * 60 + t.minute
    if not is_trading_day(t.date()):
        return "closed"
    if m < 555:
        return "pre-open" if m >= 540 else "closed"
    return "open" if m < 930 else "closed"


def is_open():
    return market_status() == "open"


def session_minutes(idx):
    """Minutes since 09:15 IST for a UTC index, and each bar's IST date."""
    lt = idx.tz_convert(IST)
    return (lt.hour - 9) * 60 + lt.minute - 15, pd.Index(lt.date)


def minute_now():
    t = now_ist()
    return t.hour * 60 + t.minute - 555


def prev_close(when, *daily):
    """The close of the last session before the day of `when` (seconds, or a timestamp), from the first of these daily
    tables that has one. Yahoo's own chartPreviousClose is the close before the whole range asked for: on a five-year
    chart that is a price from five years ago."""
    import pandas as pd
    if when is None or when != when:
        return None
    t = pd.Timestamp(when, unit="s", tz="UTC") if isinstance(when, (int, float)) else pd.Timestamp(when)
    day = (t.tz_localize(IST) if t.tzinfo is None else t.tz_convert(IST)).date()
    for d in daily:
        if d is None or not len(d):
            continue
        ix = d.index.tz_localize(IST) if d.index.tz is None else d.index.tz_convert(IST)
        c = d["close"][ix.date < day].dropna()
        if len(c) and (day - (ix[ix.date < day][-1]).date()).days <= 12:          # an old file is not yesterday
            return float(c.iloc[-1])
    return None


def fair_base(ltp, *bases, limit=0.30):
    """The first of these base prices (yesterday's close, or today's open, from several sources) that the last price
    can honestly be measured from. On the day of a split or bonus one source still sends the price from before it, and
    the stock would show -80% or -95%. A base more than 30% away counts only when a second source agrees with it.
    None when no base can be trusted."""
    ok = [float(b) for b in bases if b and b == b and b > 0]
    if not ltp or not ok:
        return None
    for b in ok:
        if abs(ltp / b - 1) <= limit:
            return b
    for i, a in enumerate(ok):
        if any(abs(a / b - 1) <= 0.03 for b in ok[i + 1:]):
            return a
    return None
