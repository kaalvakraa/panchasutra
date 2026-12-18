"""Measures self-healing: the same trading day replayed with faults, once with healing off and once with it on,
each compared with the signals the clean day gives.

    python -m ps.healbench --stocks 30 [--every 3] [--json heal.json]

The day is made up (ps.replay.synth_day) on made-up history (ps.soak.seed_history). Faults put into the broker's
prices:

* bad prints: single prices 10-20% off, for a few stocks
* a stuck stock: two stocks whose price and volume freeze for 40 minutes while the market moves
* a silent stream: no prices from any stock for 15 minutes
* a wrong source: one stock's prices 4% too high for an hour

Yahoo is modelled as the clean day's 5-minute candles, 15 minutes late, for the stocks the app asks it for.

At each scan mark it counts, against the clean day's signals: false signals (given but not in the clean day),
missed signals (in the clean day but not given), and, with healing on, the signals it held back."""
import argparse
import bisect
import json
import os
import sys
import time
from contextlib import contextmanager

import numpy as np
import pandas as pd

from lab import bars as B
from sm import market as M

from . import data as D
from . import heal as H
from . import live as LIVE
from . import replay as RP
from . import scanner as SC
from . import soak

DELAY = 15 * 60


def inject(ticks, symbols, day, seed=1):
    """The clean prices with faults put in. Returns (ticks, {fault: [stocks]})."""
    rng = np.random.default_rng(seed)
    ts = lambda hm: pd.Timestamp(f"{day} {hm}", tz=M.IST).timestamp()
    bad = list(symbols[:3])
    stuck = list(symbols[3:5])
    wrong = symbols[5] if len(symbols) > 5 else symbols[-1]
    s0, s1 = ts("11:00"), ts("11:40")
    q0, q1 = ts("13:30"), ts("13:45")
    w0, w1 = ts("14:00"), ts("15:00")
    frozen = {}
    out = []
    for t, s, p, v in ticks:
        if q0 <= t < q1:
            continue                                            # the stream is silent
        if s in stuck and s0 <= t < s1:
            if s not in frozen:
                frozen[s] = (p, v)
            p, v = frozen[s]                                    # same price and volume again and again
        elif s == wrong and w0 <= t < w1:
            p = round(p * 1.04, 2)
        elif s in bad and rng.random() < 0.003:
            p = round(p * (1 + rng.choice([-1, 1]) * rng.uniform(0.10, 0.20)), 2)
        out.append((t, s, p, v))
    return out, {"bad prints": bad, "stuck": stuck, "silent stream": "all, 13:30-13:45", "wrong source": [wrong]}


@contextmanager
def _settings(**kw):
    old = SC.settings
    SC.settings = lambda: {**SC.DEFAULTS, **kw}
    try:
        yield
    finally:
        SC.settings = old


def _reset_today(symbols, day):
    for s in symbols:
        B.path(s, "5m").unlink(missing_ok=True)
    soak.seed_history(symbols, day)


def _key(hits):
    return {(h["filter_id"], h["symbol"]) for h in hits}


def run(stocks=30, day="2026-12-16", every=3, tick_every=2.0, seed=7, log=print):
    syms = [f"H{i:03d}" for i in range(stocks)]
    started = time.time()
    base = soak.seed_history(syms, day)
    clean = RP.synth_day(syms, day, seed=seed, every=tick_every, base=base)
    faulty, faults = inject(clean, syms, day, seed=seed + 1)
    clean_t = [x[0] for x in clean]
    truth_5m = {s: D._resample(b, "5min") for s, b in RP.offline_1m(clean).items()}
    u = {"cash": syms, "fno": syms, "indices": []}
    dday = pd.Timestamp(day).date()
    slots = RP._slots(dday)[::every]

    def scan(now, frames):
        return SC.scan("intraday", frames_fn=frames, universe=u, today=dday, save=False, now=pd.Timestamp(now, unit="s", tz="UTC"))

    # the clean day's signals at each mark
    truth = {}
    with _settings(heal=False):
        for sl in slots:
            upto = bisect.bisect_left(clean_t, sl)
            off = RP.offline_1m(clean[:upto])
            truth[sl] = _key(scan(sl, lambda s, tfs, off=off: D.frames(s, tfs, live_1m=off.get(s), today=dday))["hits"])
    log(f"healbench: {len(faulty)} prices for {stocks} stocks, {len(slots)} scan marks, "
        f"{sum(len(v) for v in truth.values())} signals on the clean day")

    def yahoo(asked, at):
        """What Yahoo has for these stocks at time `at`: the clean candles that closed at least 15 minutes ago."""
        for s in asked:
            c = truth_5m.get(s)
            if c is None:
                continue
            c = c[c.index + pd.Timedelta(minutes=5) <= pd.Timestamp(at - DELAY, unit="s", tz="UTC")]
            if len(c):
                B.save(s, "5m", c)

    results = {}
    for mode in ("off", "on"):
        _reset_today(syms, day)
        H.reset()
        clock = {"t": 0.0, "watch": 0.0, "sweep": 0.0}
        latest = {}
        res = {"false": 0, "missed": 0, "given": 0, "held": 0, "held_false": 0, "held_true": 0, "marks": []}

        def take(sym, ltp, vol, t):
            clock["t"] = max(clock["t"], t)
            if mode == "off":
                latest[sym] = {"ltp": ltp, "vol": vol, "t": t}
                LIVE.take(sym, ltp, vol, t)
                return
            now = clock["t"]
            if now - clock["watch"] >= 5:
                # the app's loop looks at the feed every few seconds, before this price arrives
                clock["watch"] = now
                H.watch(now=now, snapshot=latest, market_open=True, broker_on=True, reconnect=lambda: None,
                        fetch=lambda a, now=now: yahoo(a, now))
            latest[sym] = {"ltp": ltp, "vol": vol, "t": t}
            for tt, p, v in H.guard(sym, ltp, vol, t, now=t):
                LIVE.take(sym, p, v, tt)
            if now - clock["sweep"] >= 60:
                clock["sweep"] = now
                H.sweep(syms, LIVE.bars_1m, now=now, fetch=lambda a, now=now: yahoo(a, now))

        def on_slot(sl, upto):
            if sl not in truth:
                return
            if mode == "on":
                H.watch(now=sl, snapshot=latest, market_open=True, broker_on=True, reconnect=lambda: None,
                        fetch=lambda a: yahoo(a, sl))
                if not H.broker_ok():
                    yahoo(syms, sl)                             # the app's fallback: today's candles from Yahoo
            r = scan(sl, lambda s, tfs: D.frames(s, tfs, live_1m=LIVE.bars_1m(s), today=dday))
            given, held, want = _key(r["hits"]), _key(r.get("held", [])), truth[sl]
            res["given"] += len(given)
            res["false"] += len(given - want)
            res["missed"] += len(want - given)
            res["held"] += len(held)
            res["held_false"] += len(held - want)
            res["held_true"] += len(held & want)
            res["marks"].append({"time": RP._hm(sl), "false": len(given - want), "missed": len(want - given), "held": len(held)})

        with _settings(heal=(mode == "on"), heal_hold=True):
            RP.replay(faulty, dday, on_slot=on_slot, slots=slots, take=take)
        res["events"] = dict(H.COUNTS)
        results[mode] = res
        log(f"healbench: healing {mode}: {res['false']} false and {res['missed']} missed signals; held back {res['held']}"
            + (f"; events {res['events']}" if mode == "on" else ""))
    want = sum(len(v) for v in truth.values())
    return {"stocks": stocks, "day": day, "marks": len(slots), "clean_signals": want, "faults": faults,
            "off": results["off"], "on": results["on"], "seconds": round(time.time() - started, 1)}


def summarize(r):
    off, on = r["off"], r["on"]
    pct = lambda a, b: f"{(b - a) / a:+.0%}" if a else "-"
    rows = [
        "### Self-healing benchmark",
        "",
        f"{r['stocks']} made-up stocks, {r['marks']} scan marks, {r['clean_signals']} signals on the clean day. "
        "Faults: " + "; ".join(f"{k} ({', '.join(v) if isinstance(v, list) else v})" for k, v in r["faults"].items()) + ".",
        "",
        "| | Healing off | Healing on | Change |",
        "|---|---|---|---|",
        f"| False signals | {off['false']} | {on['false']} | {pct(off['false'], on['false'])} |",
        f"| Missed signals | {off['missed']} | {on['missed']} | {pct(off['missed'], on['missed'])} |",
        f"| Held back as suspect | - | {on['held']} ({on['held_false']} were false, {on['held_true']} were real) | |",
        "",
        "Healing events: " + (", ".join(f"{k} {v}" for k, v in sorted(on["events"].items())) or "none") + ".",
    ]
    return "\n".join(rows)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m ps.healbench", description=__doc__.split("\n\n")[0])
    ap.add_argument("--stocks", type=int, default=30)
    ap.add_argument("--every", type=int, default=3, help="scan every Nth 5-minute mark")
    ap.add_argument("--day", default="2026-12-16")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    r = run(stocks=a.stocks, day=a.day, every=a.every)
    text = summarize(r)
    print(text)
    if a.json:
        with open(a.json, "w") as f:
            json.dump(r, f, indent=1, default=str)
    s = os.environ.get("GITHUB_STEP_SUMMARY")
    if s:
        with open(s, "a", encoding="utf-8") as f:
            f.write(text + "\n")
    return 0 if r["on"]["false"] <= r["off"]["false"] else 1


if __name__ == "__main__":
    sys.exit(main())
