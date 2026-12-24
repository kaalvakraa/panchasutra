"""Before the cloud's end-of-day job installs anything (.github/workflows/daily-eod.yml): should it run at all?
Standard library only. Prints run=true|false and last=true|false for $GITHUB_OUTPUT (messages go to stderr).

- last: the 21:17 IST slot (15:30 UTC or later) or a run started by hand.
- Not a trading day (IST; cached holidays and special sessions, else the committed ps/data/nse_holidays.json):
  a status carrying the holiday list keeps the relay's watchdog calendar fresh; run=false.
- A trading day: ask the relay. Today's summary already sent (and not forced): run=false. The PC reported in the
  last 45 minutes and this is not the last attempt: "waiting for the PC", run=false. Otherwise run=true; also when
  the relay cannot be reached (the scan runs and --eod-once reports).
"""
import datetime as dt
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))                    # python -I leaves the script's folder off the path

from ps import relay as RL  # noqa: E402  (standard library only)

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def calendar(data_dir=None):
    """(holidays set, special dict): the cloud's cached copies first, then the committed fallback."""
    data = Path(data_dir or os.environ.get("PANCHASUTRA_DATA") or ROOT / ".psdata")
    hol, special = None, None
    try:
        hol = set(json.loads((data / "holidays.json").read_text(encoding="utf-8"))["days"])
    except (OSError, ValueError, KeyError):
        pass
    try:
        special = json.loads((data / "special_sessions.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    fb = json.loads((ROOT / "ps" / "data" / "nse_holidays.json").read_text(encoding="utf-8"))
    if not hol:
        hol = {x for days in fb.get("years", {}).values() for x in days}
    if special is None:
        special = fb.get("special") or {}
    return hol, special


def trading_day(day, hol, special):
    return day.isoformat() in special or (day.weekday() < 5 and day.isoformat() not in hol)


def decide(now_utc, trigger, force, relay, hol, special, log=lambda m: print(m, file=sys.stderr)):
    """-> (run, last)."""
    last = trigger == "workflow_dispatch" or now_utc.hour * 60 + now_utc.minute >= 15 * 60 + 30
    day = now_utc.astimezone(IST).date()
    date = day.isoformat()
    if not trading_day(day, hol, special):
        log(f"{date}: not a trading day")
        if relay is not None:
            try:
                relay.status(date, "not a trading day")
            except RL.RelayError as e:
                log(f"relay: {e.kind}")
        return False, last
    if relay is None:
        log("relay not set (PS_RELAY_URL, PS_RELAY_TOKEN): scanning without an email")
        return True, last
    try:
        c = relay.check(date)
    except RL.RelayError as e:
        log(f"relay: {e.kind}; scanning anyway")
        return True, last
    if c.get("summary_sent") and not force:
        log(f"today's summary already went out ({c.get('sent_by')})")
        return False, last
    if c.get("pc_active") and not last:
        try:
            relay.status(date, "waiting for the PC")
        except RL.RelayError:
            pass
        log("the PC is working on it: stepping aside until the last attempt")
        return False, last
    return True, last


def main():
    hol, special = calendar()
    cal = lambda: {"holidays": sorted(hol), "special": special}
    relay = RL.from_env("cloud", cal)
    run, last = decide(dt.datetime.now(dt.timezone.utc), os.environ.get("PS_TRIGGER", ""), os.environ.get("PS_FORCE", "false") == "true",
                       relay, hol, special)
    print(f"run={'true' if run else 'false'}")
    print(f"last={'true' if last else 'false'}")


if __name__ == "__main__":
    main()
