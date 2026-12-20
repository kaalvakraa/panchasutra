"""The NSE trading calendar: weekdays minus NSE's holidays, plus special sessions (Muhurat trading, a Saturday
session) from data/special_sessions.json, which the user or a later update can add to:

    {"2026-11-08": {"open": "18:00", "close": "19:00", "name": "Muhurat trading"}}

NSE announces each Muhurat window a few weeks ahead; the app never guesses one."""
import datetime as dt
import json

from sm import market as M

FILE = M.DATA / "special_sessions.json"
REGULAR = ("09:15", "15:30")


def special():
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def session(day, hol=None, extra=None):
    """(open, close) as 'HH:MM' for a date, or None when the market is shut that day."""
    extra = special() if extra is None else extra
    s = extra.get(day.isoformat())
    if s:
        return (s.get("open", REGULAR[0]), s.get("close", REGULAR[1]))
    if M.is_trading_day(day, hol):
        return REGULAR
    return None


def is_open(t=None, hol=None, extra=None):
    t = t or M.now_ist()
    s = session(t.date(), hol, extra)
    if not s:
        return False
    hm = t.strftime("%H:%M")
    return s[0] <= hm < s[1]


def next_session(t=None, hol=None, extra=None):
    t = t or M.now_ist()
    d = t.date()
    for i in range(0, 15):
        day = d + dt.timedelta(days=i)
        s = session(day, hol, extra)
        if s and (i > 0 or t.strftime("%H:%M") < s[1]):
            return day, s
    return None, None
