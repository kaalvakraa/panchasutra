"""Counts calls (and time) of the functions the profile points at. engine_run.py --patch instrument"""
import functools
import time

STATS = {}


def wrap(mod, name, key=None):
    fn = getattr(mod, name)
    key = key or f"{mod.__name__}.{name}"
    st = STATS.setdefault(key, {"calls": 0, "secs": 0.0, "max": 0.0})

    @functools.wraps(fn)
    def w(*a, **k):
        t = time.perf_counter()
        try:
            return fn(*a, **k)
        finally:
            d = time.perf_counter() - t
            st["calls"] += 1
            st["secs"] += d
            st["max"] = max(st["max"], d)
    setattr(mod, name, w)


def apply():
    from ps import scanner as SC, heal as HEAL, data as D, score as SCORE, paper as PAPER, live as LIVE
    from ps.feed import runtime as RT
    from lab import prices as AN
    wrap(SC, "settings")
    wrap(AN, "_peek")
    wrap(D, "_load")
    wrap(SCORE, "top")
    wrap(HEAL, "sweep")
    if hasattr(HEAL, "sweep_raw"):
        wrap(HEAL, "sweep_raw")
    wrap(PAPER, "quotes")
    wrap(RT, "tag_quotes")
    wrap(RT, "rebalance")
    wrap(LIVE, "_save")
    wrap(LIVE, "bars_1m")
    wrap(SC, "scan")
    from ps import xai as X
    wrap(HEAL, "watch")


def report():
    return {k: {"calls": v["calls"], "secs": round(v["secs"], 3), "max_ms": round(v["max"] * 1000, 1)} for k, v in STATS.items()}
