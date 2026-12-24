"""Freshness tags: where each number on screen came from and how fresh it is.

live       subscribed on a broker stream whose connection is healthy (any message in the last 5 s) and traded today
polled     a REST quote snapshot, with its age
delayed    Yahoo Finance (about 15 minutes late)
last close outside market hours, or no data for today
stale      subscribed, but the connection is unhealthy, or no tick for 60 s while 80% of the streamed stocks ticked"""
import time

HEALTHY_S = 5.0
SILENT_S = 60.0
UNIVERSE_FRAC = 0.80
IST = 19800
ICONS = {"live": "●", "polled": "◷", "delayed": "◔", "last_close": "■", "stale": "▲"}
WORDS = {"live": "Live", "polled": "Polled", "delayed": "Delayed", "last_close": "Last close", "stale": "Stale"}


def age_text(sec):
    sec = max(0, int(sec))
    if sec < 90:
        return f"{sec} s"
    if sec < 5400:
        return f"{sec // 60} min"
    return f"{sec // 3600} h"


def tag(src, t=None, recv=None, now=None, market_open=True, conn_healthy=True, ticked_frac=0.0):
    """src: 'stream', 'poll', 'yahoo'/'delayed', 'close'/'last close'. t: last-trade time; recv: when it reached us."""
    now = now or time.time()
    day = lambda x: int(x + IST) // 86400
    src = {"delayed": "yahoo", "last close": "close", "live": "stream", "polled": "poll"}.get(src, src)
    if src == "close" or (src in ("stream", "poll") and (not market_open or ((t or recv) and day(t or recv) < day(now)))):
        k = "last_close"
    elif src == "yahoo":
        k = "delayed"
    elif src == "stream":
        heard = recv or t or 0
        if not conn_healthy:
            k = "stale"
        elif now - heard > SILENT_S and ticked_frac >= UNIVERSE_FRAC:
            k = "stale"
        else:
            k = "live"
    elif src == "poll":
        k = "polled"
    else:
        k = "last_close"
    out = {"tag": k, "icon": ICONS[k], "word": WORDS[k]}
    ref = t or recv
    if ref:
        out["age"] = round(now - ref, 1)
    if k == "live":
        out["label"] = "Live" + (f" · traded {age_text(now - t)} ago" if t else "")
    elif k == "polled":
        out["label"] = f"Polled · {age_text(now - (recv or t or now))}"
    elif k == "delayed":
        out["label"] = "Delayed · Yahoo · ~15 min"
    elif k == "stale":
        out["label"] = "Stale" + (f" · {age_text(now - (recv or t))}" if (recv or t) else "")
    else:
        out["label"] = "Last close"
    return out
