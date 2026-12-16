"""When the scans run: the intraday scan on every 5-minute mark from 09:20 to 15:30 IST on trading days, and the
EOD scan once after the EOD time (16:15 IST by default). On the first start it downloads the price history the
filters need, then runs an EOD scan on it so the screen has results straight away."""
import threading
import time

from sm import market as M

from . import data as D
from . import live as LIVE
from . import scanner as SC
from . import store as S

STATE = {"next_intraday": None, "last_error": None}


def _slot(now):
    m = now.hour * 60 + now.minute
    if not (9 * 60 + 20 <= m <= 15 * 60 + 30) or m % 5:
        return None
    return now.strftime("%Y-%m-%d %H:%M")


def _next_slot(now):
    m = now.hour * 60 + now.minute
    if not M.is_trading_day(now.date()) or m > 15 * 60 + 30:
        return None
    nxt = max(9 * 60 + 20, (m // 5 + 1) * 5)
    return f"{nxt // 60:02d}:{nxt % 60:02d}"


def _eod_due(now):
    hh, mm = (int(x) for x in SC.settings()["eod_time"].split(":"))
    return M.is_trading_day(now.date()) and now.hour * 60 + now.minute >= hh * 60 + mm and not S.latest_scan("eod", now.date().isoformat())


def _bg(fn, *a, **k):
    threading.Thread(target=fn, args=a, kwargs=k, daemon=True).start()


def run(log=print):
    S.init()
    _bg(LIVE.run, log=log)
    u = D.universe()
    if D.need_bootstrap(u):
        log("panchasutra: first run, downloading price history for the filters (keep the app open, about 20-40 minutes)")
        D.bootstrap(u, log=log)
    if not S.scans("eod", 1):
        _bg(SC.run_now, "eod", log=log, refresh=False)
    done = set()
    while True:
        try:
            now = M.now_ist()
            STATE["next_intraday"] = _next_slot(now)
            slot = _slot(now) if M.is_trading_day(now.date()) else None
            if slot and slot not in done and now.second >= 15:
                done.add(slot)
                _bg(SC.run_now, "intraday", log=log)
            if _eod_due(now) and not SC.RUNNING["eod"]:
                SC.run_now("eod", log=log)
        except Exception as e:
            STATE["last_error"] = str(e)[:200]
            log(f"panchasutra scheduler: {e}")
        time.sleep(5)
