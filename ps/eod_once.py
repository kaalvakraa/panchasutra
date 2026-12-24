"""One end-of-day run without a window or a server (v0.3 part 6), for the cloud job and the PC:

    engine.py --eod-once --source cloud|pc --last-attempt true|false

1. Not a trading day (holidays, special sessions counted as trading days): exit at once.
2. Tell the relay "starting".
3. Refresh the stock list and the daily data (the cloud: NSE's bhavcopy for every stock, Yahoo for any it misses and
   for a short history; the PC: the scheduler's own refresh).
4. Scan through the scheduler's own code path (scanner.run_now), so the cloud and the PC find the same hits.
5. Too few closes (below eod_fresh_pct) and not the last attempt: "waiting for data (482/520)", exit 0.
6. Otherwise build the report and send it (marked partial when coverage is short).
On a failure: a "failed" status, and on the last attempt a "scan failed today" email. Exit codes: 0 done or waiting,
1 failed (failure email sent), 2 relay unreachable (the relay's watchdog will alert)."""
import datetime as dt
import json
import time

from sm import market as M

from . import relay as RL

MIN_BARS = 250


def calendar():
    """{'holidays': [...], 'special': {...}} for every relay request, so its watchdog knows the calendar."""
    from .feed import calendar as CAL
    try:
        hol = sorted(M.holidays()) or sorted(M.fallback_holidays())
    except Exception:
        hol = sorted(M.fallback_holidays())
    return {"holidays": hol, "special": CAL.special()}


def trading_day(day):
    from .feed import calendar as CAL
    return CAL.session(day) is not None


def _universe(log):
    """The stock list: NSE when it answers, else the cache, else the committed fallback."""
    from . import data as D
    try:
        u = D.universe()
        if u.get("cash"):
            return u
    except Exception as e:
        log(f"stock list: NSE did not answer ({type(e).__name__}); using the committed list")
    import csv
    from pathlib import Path
    rows = list(csv.DictReader(open(Path(__file__).resolve().parent / "data" / "universe_fallback.csv", encoding="utf-8")))
    return {"cash": [r["symbol"] for r in rows], "fno": [r["symbol"] for r in rows if r["fno"] == "1"], "fetched": time.time()}


def refresh_cloud(u, day, log):
    """Daily bars without a broker: the bhavcopy, Yahoo for what it misses, and Yahoo for a history under 250 bars.
    Returns a line for the email's footer: which source worked."""
    from . import bhavcopy as BH
    from . import data as D
    syms = sorted(set(u["cash"]))
    short = [s for s in syms if (lambda df: df is None or len(df) < MIN_BARS)(D._load(s, "1d"))]
    if short:
        log(f"history: {len(short)} stocks have under {MIN_BARS} daily bars; two years from Yahoo")
        D.fetch_many(short, [("1d", "2y")], label="Daily history from Yahoo", log=log)
    rows = BH.fetch(day)
    missing = BH.store(rows, day, syms) if rows else syms
    if missing:
        D.fetch_many(missing, [("1d", "1mo")], label="Daily bars from Yahoo", log=log)
    try:                                          # Nifty and VIX, for the market condition line
        from . import marketcheck as MC
        MC.refresh(log=log)
    except Exception as e:
        log(f"market condition: {type(e).__name__}")
    used = []
    if rows:
        used.append(f"NSE bhavcopy ({len(syms) - len(missing)} stocks)")
    if missing:
        used.append(f"Yahoo ({len(missing)} stocks)")
    return " · ".join(used) or "stored bars"


def run(source="cloud", last=False, now=None, rel="env", log=print):
    now = now or M.now_ist()
    day = now.date()
    if not trading_day(day):
        log(f"{day}: not a trading day")
        return 0
    if rel == "env":
        rel = RL.from_env(source, calendar) if source == "cloud" else pc_relay()
    date = day.isoformat()

    def status(stage, note="", coverage=""):
        if rel is None:
            return
        rel.status(date, stage, note, coverage)
    try:
        try:
            status("starting")
        except RL.RelayError as e:
            if e.kind == "bad_token":
                log("relay: the token was refused (check PS_RELAY_TOKEN)")
                return 2
            log(f"relay: {e.kind}; scanning anyway")
        from . import data as D, scanner as SC
        u = _universe(log)
        if source == "cloud":
            prices = refresh_cloud(u, day, log)
            refresh = False
        else:
            prices, refresh = "your broker or NSE, then Yahoo", True
        have, total, missing = D.eod_coverage(sorted(set(u["cash"])), day)
        pct = float(SC.settings().get("eod_fresh_pct", 95.0))
        enough = total and 100.0 * have / total >= pct
        if not enough and not last and source == "cloud":
            status("waiting for data", f"waiting for data ({have}/{total})", f"{have}/{total}")
            log(f"waiting for data ({have}/{total})")
            return 0
        try:
            SC.run_now("eod", log=log, refresh=refresh)
        except SC.NotOutYet as e:
            if not last:
                status("waiting for data", str(e)[:200], f"{have}/{total}")
                return 0
            SC.run_now("eod", log=log, refresh=False)       # the last attempt scans what is there
        have, total, _ = D.eod_coverage(sorted(set(u["cash"])), day)
        from . import report as REP
        from . import store as S
        newest = str((S.scans("eod", 1) or [{}])[0].get("as_of") or "")[:10]
        if newest and newest < str(day)[:10]:                       # it could only scan an earlier day: not "nothing found today"
            raise SC.NotOutYet(f"today's closing prices did not arrive ({have} of {total} stocks have them)")
        partial = not (total and 100.0 * have / total >= pct)
        rep = REP.build(REP.gather(day, source, (have, total), prices, partial=partial))
        if rel is None:
            log("relay not set: report built, nothing sent")
            return 0
        r = rel.summary(date, rep)
        log("summary " + ("sent" if r.get("sent") else f"not sent ({r.get('reason', 'already sent')})"))
        return 0
    except RL.RelayError as e:
        log(f"relay: {e.kind}")
        return 2
    except Exception as e:
        reason = f"{type(e).__name__}: {str(e)[:160]}"
        log(f"end-of-day run failed: {reason}")
        try:
            status("failed", f"failed: {reason}"[:300])
            if last and rel is not None:
                from . import report as REP
                from . import store as S
                good = (S.scans("eod", 1) or [{}])[0].get("as_of")
                rel.summary(date, REP.failure(day, reason, good, source))
        except RL.RelayError:
            return 2
        return 1


# ---------------------------------------------------------------- the PC's relay settings (Settings > Email)

def _file():
    return M.DATA / "email.json"


def pc_settings():
    """{'on', 'url_set', 'token_set'} (never the URL or the token themselves)."""
    try:
        d = json.loads(_file().read_text(encoding="utf-8"))
    except Exception:
        d = {}
    return {"on": bool(d.get("on")), "url_set": bool(d.get("url")), "token_set": bool(d.get("token"))}


def save_pc(url=None, token=None, on=None):
    """Keep the relay URL and token sealed with Windows DPAPI (lab/secure.py), like the broker keys. Empty on a
    fresh install, so a client's copy never emails the owner and no build contains the token."""
    from lab import secure as SEC
    from . import files
    d = files.load(_file(), {})
    d = d if isinstance(d, dict) else {}
    if url is not None:
        url = str(url)
        if url and not url.startswith("https://script.google.com/"):
            raise ValueError("The relay URL is the Apps Script web app address (https://script.google.com/macros/s/.../exec).")
        d["url"] = SEC.seal(url) if url else ""
    if token is not None:
        d["token"] = SEC.seal(str(token)) if token else ""
    if on is not None:
        if on and not (d.get("url") and d.get("token")):
            raise ValueError("Enter the relay's address and token first, then switch it on.")
        d["on"] = bool(on)
    files.write(_file(), json.dumps(d))
    return pc_settings()


def pc_relay():
    """The PC's relay, when set and switched on (None otherwise)."""
    from lab import secure as SEC
    try:
        d = json.loads(_file().read_text(encoding="utf-8"))
        if not d.get("on") or not d.get("url") or not d.get("token"):
            return None
        return RL.Relay(SEC.open_(d["url"]), SEC.open_(d["token"]), "pc", calendar)
    except Exception:
        return None


def today_line(now=None):
    """'Today's summary: sent by your PC at 16:31 / sent by the cloud at 18:47 / not yet' (Settings and Health)."""
    rel = pc_relay()
    if rel is None:
        return {"text": "Email relay not set up on this PC", "set": False}
    day = (now or M.now_ist()).date().isoformat()
    try:
        c = rel.check(day)
    except RL.RelayError as e:
        return {"text": f"Today's summary: could not ask the relay ({e.kind})", "set": True}
    if c.get("summary_sent"):
        at = (c.get("sent_at") or "")
        try:
            at = dt.datetime.fromisoformat(at.replace("Z", "+00:00")).astimezone(M.IST).strftime("%H:%M")
        except ValueError:
            pass
        who = "your PC" if c.get("sent_by") == "pc" else "the cloud"
        return {"text": f"Today's summary: sent by {who} at {at}", "set": True}
    return {"text": "Today's summary: not yet", "set": True}
