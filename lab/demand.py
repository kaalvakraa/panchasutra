"""Market Lab's analytics run only while someone is looking at Market Lab (a "lease").

Smart Money, the Sector Map, Strategy Lab's paper ticks, the universe build and the news are refreshed only while the
lease is held: a Market Lab page asked for its data in the last 90 s (touch(), from the page routes in app.py), or
the app said the Market Lab tab is on screen (POST /api/ps/client {"lab": true}). The stock window's routes
(/api/sm/quote, /api/sm/chart, /api/lab/trades, /api/research) fetch on demand and do not take the lease.

When the lease starts after a pause, every waiting loop wakes at once and runs a cycle straight away, and the pages show
"updating…" until it is done (updating())."""
import threading
import time

LEASE_S = 90.0
STATE = {"until": 0.0, "since": 0.0, "touches": 0}
_LOCK = threading.Lock()
_WAKE = threading.Condition()

# The page routes that take the lease (app.py calls touch() for them).
ROUTES = frozenset({"/api/sm/live", "/api/horizon", "/api/sector", "/api/stock", "/api/tick", "/api/status",
                    "/api/lab/swing", "/api/lab/summary", "/api/lab/journal", "/api/rt/stream"})


def takes_lease(path):
    return path in ROUTES or path.startswith("/api/sm/replay")


def touch(now=None, secs=LEASE_S):
    """Someone is looking at Market Lab: hold the lease for `secs` more, waking the loops if it was off."""
    now = time.time() if now is None else now
    with _LOCK:
        was_on = now < STATE["until"]
        STATE["until"] = max(STATE["until"], now + secs)
        STATE["touches"] += 1
        if not was_on:
            STATE["since"] = now
    if not was_on:
        with _WAKE:
            _WAKE.notify_all()
    return not was_on


def release():
    """The app says Market Lab is no longer on screen (minimised, in the tray, or another section)."""
    with _LOCK:
        STATE["until"] = 0.0


def wanted(now=None):
    return (time.time() if now is None else now) < STATE["until"]


def wait(timeout):
    """Sleep until the lease starts (or `timeout` seconds). True when it is on."""
    if wanted():
        return True
    with _WAKE:
        _WAKE.wait(timeout)
    return wanted()


def updating(last_refresh):
    """The lease started after the last refresh: what the page shows is older than this look at it."""
    return wanted() and last_refresh < STATE["since"]


def status(now=None):
    now = time.time() if now is None else now
    return {"on": wanted(now), "left_s": max(0, round(STATE["until"] - now)), "since": STATE["since"] or None}
