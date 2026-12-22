"""Measure the engine's recurring CPU costs on its real code paths (no network), for the CPU design.

    PANCHASUTRA_DATA=$(mktemp -d) PYTHONPATH=<repo> python engine_bursts.py --stocks 520

Prints wall time and CPU time for: the per-tick ingest path (lab/prices._store with the feed hooks and the ps/live
drain), one pass of the push channel loop (600 symbols), HEAL.sweep at the end of the day, ps/live._save at the end of
the day, building /api/ps/status, one intraday scan with a full day of live bars, and the SHAP model training."""
import argparse
import json
import os
import sys
import threading
import time

import numpy as np
import pandas as pd


def timed(label, fn, out, repeat=1):
    w0, c0 = time.perf_counter(), time.process_time()
    r = None
    for _ in range(repeat):
        r = fn()
    w, c = (time.perf_counter() - w0) / repeat, (time.process_time() - c0) / repeat
    out[label] = {"wall_ms": round(w * 1000, 2), "cpu_ms": round(c * 1000, 2), "cores": round(c / w, 2) if w else None}
    print(f"{label:55s} wall {w*1000:10.1f} ms  cpu {c*1000:10.1f} ms  cores {c / w if w else 0:4.2f}", flush=True)
    return r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stocks", type=int, default=520)
    ap.add_argument("--skip-train", action="store_true")
    ap.add_argument("--json")
    a = ap.parse_args()
    out = {}
    sys.path.insert(0, os.environ["REPO"])
    from sm import market as M
    from ps import soak as SOAK
    from ps import data as D
    from ps import live as LIVE
    from ps import heal as HEAL
    from ps import paper as PAPER
    from ps import scanner as SC
    from ps import store as S
    from ps.feed import runtime as RT
    from ps.feed.hub import HUB
    from lab import prices as AN

    # no network at all
    import socket
    real = socket.socket.connect

    def guard(self, addr):
        host = addr[0] if isinstance(addr, tuple) else addr
        if isinstance(host, str) and (host.startswith("127.") or host in ("localhost", "::1")):
            return real(self, addr)
        raise RuntimeError(f"no network in the bench: {host}")
    socket.socket.connect = guard
    M._HOLI_MEM.update(days=set(), until=float("inf"))

    day = "2026-12-16"
    syms = [f"SK{i:03d}" for i in range(a.stocks)]
    t0 = time.time()
    SOAK.seed_history(syms, day)
    print(f"seeded history for {len(syms)} stocks in {time.time() - t0:.0f} s", flush=True)
    u = {"cash": syms, "fno": syms, "indices": []}
    D._UNIV_MEM.update(d=u, until=time.time() + 10**9)
    S.init()

    # ---- 1. per-tick ingest: lab/prices._store -> feed hooks -> hub -> ps/live queue -> drain (guard + take)
    RT.install(log=lambda m: None)
    HUB.listeners.append(LIVE._on_tick)
    d0 = pd.Timestamp(day + " 09:15", tz=M.IST).timestamp()
    rng = np.random.default_rng(1)
    px = {s: 100 + 1000 * rng.random() for s in syms}
    N = 50000
    ticks = []
    t = d0 + 3600
    for i in range(N):
        s = syms[i % len(syms)]
        px[s] *= 1 + rng.normal(0, 0.0004)
        ticks.append((s, {"ltp": round(px[s], 2), "vol": 1000 + i, "t": t + i * 0.001}))
    LIVE._load_day(pd.Timestamp(day).date())
    real_time = time.time

    def ingest():
        for s, k in ticks:
            AN._store(s, k, src="stream", via="angelone")

    def drain():
        n = len(LIVE._Q)
        for _ in range(n):
            k = LIVE._Q.popleft()
            for tt, p, v in HEAL.guard(k.symbol, k.ltp, k.cum_volume, k.ts):
                LIVE.take(k.symbol, p, v, tt, session_only=True, source=k.source)
    r = timed("ingest: _store+hooks+hub per 50k ticks", ingest, out)
    out["ingest_us_per_tick"] = round(out["ingest: _store+hooks+hub per 50k ticks"]["cpu_ms"] * 1000 / N, 1)
    timed("ingest: ps/live drain (guard+take) per 50k ticks", drain, out)
    out["drain_us_per_tick"] = round(out["ingest: ps/live drain (guard+take) per 50k ticks"]["cpu_ms"] * 1000 / N, 1)
    print("us per tick: store path", out["ingest_us_per_tick"], " drain", out["drain_us_per_tick"], flush=True)

    # ---- full day of 1-minute bars in ps/live for every stock (what HEAL.sweep, _save and the scans read at 15:29)
    LIVE.BARS.clear()
    for s in syms:
        p = px[s]
        bars = {}
        for m in range(375):
            o = p
            p *= 1 + rng.normal(0, 0.001)
            bars[int(d0) + m * 60] = [o, max(o, p) * 1.0005, min(o, p) * 0.9995, p, float(rng.integers(100, 5000))]
        LIVE.BARS[s] = bars

    # ---- 2. push channel: one pass of app.Handler.ps_stream's loop body (it runs 4 times a second per client)
    q600 = syms[:600]
    timed("push loop body, 600 symbols, no broker (1 pass)", lambda: RT.tag_quotes(PAPER.quotes(q600)), out, repeat=20)
    for s in syms:
        AN.HUB[s] = {"ltp": px[s], "prev": px[s], "t": time.time(), "src": "stream", "via": "angelone", "rt": time.time()}
    real_enabled = AN.enabled
    AN.enabled = lambda: True
    timed("push loop body, 600 symbols, broker on (1 pass)", lambda: RT.tag_quotes(PAPER.quotes(q600)), out, repeat=20)
    AN.enabled = real_enabled

    # ---- 3. HEAL.sweep at 15:29 (runs every 60 s in market hours), with no network fetches
    now = d0 + 374 * 60 + 30
    timed("HEAL.sweep over all stocks, full day (every 60 s)",
          lambda: HEAL.sweep(syms, lambda s: LIVE.bars_1m(s, now=now), now=now, fetch=lambda *x, **k: {}), out)

    # ---- 4. ps/live._save at 15:29 (every 60 s in market hours)
    timed("ps/live._save full day (every 60 s)", LIVE._save, out)
    out["live_pickle_mb"] = round(LIVE._file(LIVE._DAY["d"]).stat().st_size / 2**20, 2)
    print("live day pickle MB", out["live_pickle_mb"], flush=True)

    # ---- 5. /api/ps/status (the app asks every 3 s)
    from ps import api as PS
    timed("/api/ps/status build (every 3 s)", lambda: json.dumps(PS.status(), default=str), out, repeat=5)

    # ---- 6. one intraday scan with a full day of live bars (every 5 min)
    day_d = pd.Timestamp(day).date()
    nowts = pd.Timestamp(day + " 15:25", tz=M.IST)
    timed("intraday scan, full day (every 5 min)",
          lambda: SC.scan("intraday", frames_fn=lambda s, tfs: D.frames(s, tfs, live_1m=LIVE.bars_1m(s, now=nowts.timestamp()), today=day_d),
                          universe=u, today=day_d, now=nowts, source="bench", save=False), out)
    timed("eod scan (once a day, retried to 22:00)", lambda: SC.scan("eod", universe=u, today=day_d, source="bench", save=False), out)

    # ---- 7. the SHAP model training (first start, weekly, drift)
    if not a.skip_train:
        from ps import xai as XAI
        for kind in list(XAI.KINDS)[:1]:
            timed(f"XAI.train({kind})", lambda: XAI.train(kind, symbols=syms, log=lambda m: None), out)

    if a.json:
        with open(a.json, "w") as f:
            json.dump(out, f, indent=1)


if __name__ == "__main__":
    main()
