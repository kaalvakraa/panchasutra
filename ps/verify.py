"""Check intraday hits against the broker's own candles before they are shown.

Live candles are built from the prices the app receives. Streamed stocks get every trade, so their candles are
true. Polled stocks (on FYERS' free plan most stocks are asked for about once a minute) give samples, and candles
built from samples miss the real highs, lows and volume, so a breakout can be false or missed.

So after each intraday scan, every hit on a polled stock is checked: today's 5-minute candles are downloaded from
the broker's history (only for hits, within the broker's request allowance, at most 5 requests a second), the
filter is evaluated again on those candles alone, and the hit is kept only if it still matches.

Every hit gets details["verified"]:
  streamed  candles built from every trade on the broker's stream
  official  checked against the broker's own candles
  delayed   Yahoo's delayed candles (no broker connected): true candles, about 15 minutes late
  sampled   built from sampled prices and not checked (no history from the broker, or its allowance ran out)
A hit that fails the check is dropped and counted in STATE and in Health."""
import time

import pandas as pd

from lab import bars as B
from lab import prices as AN
from sm import market as M

from . import brokerdata as BD
from . import engine as E

STATE = {"checked": 0, "kept": 0, "dropped": 0, "sampled": 0, "last": None, "error": None, "dropped_now": []}
MAX_PER_SCAN = 40          # stocks checked in one scan (the rest stay "sampled")
GAP = 0.2                  # seconds between requests: at most 5 a second


def verify(hits, filters_by_id, today, closed_by=None, sources=None, live=None, history=None, budget=None,
           save=B.save, frames=None, now=None, sleep=time.sleep, log=print):
    """Tag intraday hits and check the polled ones. Returns (kept hits, dropped hits)."""
    from . import data as D
    from . import live as LIVE
    src = sources if sources is not None else AN.sources()
    live = LIVE.active() if live is None else live
    now = now or M.now_ist()
    frames = frames or (lambda sym, tfs: D.frames(sym, tfs, live_1m=None, today=today, closed_by=closed_by))
    if history is None and live:
        b = AN.history_broker()
        if b is not None:
            history, budget = AN.history, budget or b.history_budget()
    by_sym = {}
    for h in hits:
        by_sym.setdefault(h["symbol"], []).append(h)
    kept, dropped, todo = [], [], []
    for sym, hs in by_sym.items():
        how = src.get(sym)
        if not live:
            tag = "delayed"
        elif how == "stream":
            tag = "streamed"
        elif how == "poll" or how is None:
            todo.append(sym)
            continue
        else:
            tag = "sampled"
        for h in hs:
            h["details"]["verified"] = tag
            kept.append(h)
    start = pd.Timestamp(now.date()).tz_localize(M.IST) + pd.Timedelta(hours=9, minutes=15)
    checked = 0
    STATE["error"] = None
    for sym in todo:
        hs = by_sym[sym]
        ok_to_check = history is not None and budget is not None and checked < MAX_PER_SCAN and now > start
        if ok_to_check:
            try:
                df = BD._get(sym, "5m", start.timestamp(), pd.Timestamp(now).timestamp(), budget, history)
                checked += 1
                sleep(GAP)
            except BD.BudgetSpent:
                STATE["error"] = "the broker's history allowance for today is used up"
                ok_to_check = False
                df = None
            except Exception as e:
                STATE["error"] = str(e)[:160]
                df = None
            if ok_to_check and df is not None and len(df):
                save(sym, "5m", df)
                tfs = set().union(*(E.timeframes(filters_by_id[h["filter_id"]]) for h in hs))
                try:
                    fr = frames(sym, tfs)
                except Exception:
                    fr = None
                for h in hs:
                    r = E.evaluate(fr, filters_by_id[h["filter_id"]]) if fr else {"match": False}
                    if r["match"]:
                        h["details"]["verified"] = "official"
                        kept.append(h)
                    else:
                        h["details"]["verified"] = "failed"
                        dropped.append(h)
                continue
        for h in hs:
            h["details"]["verified"] = "sampled"
            kept.append(h)
    STATE.update(checked=STATE["checked"] + checked, kept=STATE["kept"] + sum(1 for h in kept if h["details"]["verified"] == "official"),
                 dropped=STATE["dropped"] + len(dropped), sampled=STATE["sampled"] + sum(1 for h in kept if h["details"]["verified"] == "sampled"),
                 last=time.time(), dropped_now=[{"symbol": h["symbol"], "filter_id": h["filter_id"]} for h in dropped])
    if dropped:
        log(f"panchasutra: {len(dropped)} intraday hit(s) dropped after checking the broker's candles: "
            f"{', '.join(sorted({h['symbol'] for h in dropped})[:8])}")
    return kept, dropped
