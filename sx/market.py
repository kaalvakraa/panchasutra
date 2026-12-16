"""NSE clock in IST (hours, holidays) and plain HTTP helpers shared by the app."""
import json
import os
import time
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


def get(url, timeout=20):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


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
        _HOLI_MEM.update(days=set(d["days"]) if d else set(), until=time.time() + 3600)
        return _HOLI_MEM["days"]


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
