"""Full-day soak test: a whole trading day (09:15 to 15:30) of made-up or recorded prices for many stocks, played
through the live candles at high speed, with the intraday scan saved at every 5-minute mark, the screens' API asked
for status, hits and the top 10 at every mark, and the end-of-day scan at the close. It watches memory, threads,
open files and connections, and how long each scan takes, and fails when any of them keeps growing.

    python -m ps.soak --stocks 120            # made-up day
    python -m ps.soak --file data/ps/ticks/2026-12-16.csv.gz
"""
import argparse
import json
import os
import sys
import threading
import time
import urllib.request

import numpy as np
import pandas as pd

from lab import bars as B
from sm import market as M

from . import replay as R


def _proc():
    """(memory MB, threads, open files and sockets)"""
    try:
        import psutil
        p = psutil.Process()
        handles = p.num_handles() if hasattr(p, "num_handles") else p.num_fds()
        return p.memory_info().rss / 2**20, p.num_threads(), handles
    except ImportError:
        rss = 0.0
        try:
            for line in open("/proc/self/status"):
                if line.startswith("VmRSS:"):
                    rss = int(line.split()[1]) / 1024
        except OSError:
            pass
        try:
            fds = len(os.listdir("/proc/self/fd"))
        except OSError:
            fds = -1
        return rss, threading.active_count(), fds


def seed_history(symbols, day, seed=0):
    """Made-up stored history (5 years daily, hourly and 5-minute bars of earlier days) for the stocks."""
    rng = np.random.default_rng(seed)
    end = pd.Timestamp(day)
    base = {}
    for s in symbols:
        n = 1250
        idx = pd.bdate_range(end=end - pd.Timedelta(days=1), periods=n)
        c = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.015, n)))
        o = np.r_[c[0], c[:-1]]
        hi, lo = np.maximum(o, c) * (1 + rng.uniform(0, 0.01, n)), np.minimum(o, c) * (1 - rng.uniform(0, 0.01, n))
        B.save(s, "1d", pd.DataFrame({"open": o, "high": hi, "low": lo, "close": c, "volume": rng.integers(1e5, 1e6, n).astype(float)}, index=idx))
        base[s] = float(c[-1])
        days = pd.bdate_range(end=end - pd.Timedelta(days=1), periods=20)
        for tf, step, per in (("60m", "60min", 7), ("5m", "5min", 75)):
            ix = pd.DatetimeIndex([d + pd.Timedelta("9h15min") + i * pd.Timedelta(step) for d in days for i in range(per)]).tz_localize(M.IST)
            k = len(ix)
            cc = base[s] * np.exp(np.cumsum(rng.normal(0, 0.002, k)) - np.cumsum(rng.normal(0, 0.002, k))[-1])
            oo = np.r_[cc[0], cc[:-1]]
            B.save(s, tf, pd.DataFrame({"open": oo, "high": np.maximum(oo, cc) * 1.001, "low": np.minimum(oo, cc) * 0.999,
                                        "close": cc, "volume": rng.integers(1e3, 1e4, k).astype(float)}, index=ix))
    return base


def run(symbols=None, stocks=120, day=None, file=None, every=2.0, api=True, log=print):
    from . import data as D
    from . import live as LIVE
    from . import scanner as SC
    from . import score as SCORE
    from . import store as S
    day = day or (pd.Timestamp(file.split("/")[-1].split(".")[0]) if file else pd.Timestamp("2026-12-16")).date().isoformat()
    if file:
        ticks = R.read(file)
        symbols = sorted({x[1] for x in ticks})
        base = None
    else:
        symbols = symbols or [f"SK{i:03d}" for i in range(stocks)]
        log(f"soak: making up history for {len(symbols)} stocks")
        base = seed_history(symbols, day)
        ticks = R.synth_day(symbols, day, seed=7, every=every, faults=True, base=base)
    u = {"cash": symbols, "fno": symbols, "indices": []}
    D._UNIV_MEM.update(d=u, until=time.time() + 10**9)
    S.init()
    srv = port = None
    if api:
        import app
        srv = app.Server(("127.0.0.1", 0), app.Handler)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    log(f"soak: {len(ticks)} prices for {len(symbols)} stocks on {day}")
    samples = []
    day_d = pd.Timestamp(day).date()

    def ask(path):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers={app.TOKEN_HEADER: app.TOKEN})
        with urllib.request.urlopen(req, timeout=30) as r:
            json.loads(r.read())

    def on_slot(slot, upto):
        now = pd.Timestamp(slot, unit="s", tz="UTC").tz_convert(M.IST)
        t0 = time.time()
        res = SC.scan("intraday", frames_fn=lambda s, tfs: D.frames(s, tfs, live_1m=LIVE.bars_1m(s), today=day_d),
                      universe=u, today=day_d, now=now, source="soak")
        took = time.time() - t0
        if api:
            for p in ("/api/ps/status", "/api/ps/scan?kind=intraday", "/api/ps/score?kind=intraday&n=10", "/api/ps/filters"):
                ask(p)
        mem, thr, fds = _proc()
        samples.append({"slot": now.strftime("%H:%M"), "scan_s": round(took, 2), "hits": res["hits"], "mem_mb": round(mem, 1),
                        "threads": thr, "handles": fds})
        if len(samples) % 15 == 1:
            log(f"soak {samples[-1]}")

    t_all = time.time()
    R.replay(ticks, day, on_slot=on_slot)
    t0 = time.time()
    eod = SC.scan("eod", universe=u, today=day_d, source="soak")
    SCORE.top("combined", 10)
    eod_s = time.time() - t0
    if srv:
        srv.shutdown()
        srv.server_close()
    rep = verdict(samples)
    rep.update(stocks=len(symbols), prices=len(ticks), eod_scan_s=round(eod_s, 2), eod_hits=eod["hits"],
               total_s=round(time.time() - t_all, 1), samples=samples)
    return rep


def verdict(samples, warm=10):
    """Compare the first marks after warm-up with the last ones; growth that keeps going is a leak."""
    problems = []
    if len(samples) < warm + 10:
        return {"ok": True, "problems": [], "scans": len(samples)}
    a, b = samples[warm:warm + 10], samples[-10:]
    avg = lambda xs, k: sum(x[k] for x in xs) / len(xs)
    mem_growth = avg(b, "mem_mb") - avg(a, "mem_mb")
    if mem_growth > 150:
        problems.append(f"memory grew {mem_growth:.0f} MB over the day")
    if avg(b, "threads") > avg(a, "threads") + 5:
        problems.append(f"threads grew from {avg(a, 'threads'):.0f} to {avg(b, 'threads'):.0f}")
    if avg(a, "handles") >= 0 and avg(b, "handles") > avg(a, "handles") + 20:
        problems.append(f"open files and connections grew from {avg(a, 'handles'):.0f} to {avg(b, 'handles'):.0f}")
    # each scan has more of today's candles by the end, so allow it to be somewhat slower
    if avg(b, "scan_s") > max(2.5 * avg(a, "scan_s"), avg(a, "scan_s") + 2):
        problems.append(f"scans slowed from {avg(a, 'scan_s'):.1f}s to {avg(b, 'scan_s'):.1f}s")
    if max(x["scan_s"] for x in samples) > 240:
        problems.append("a scan took longer than 4 minutes")
    return {"ok": not problems, "problems": problems, "scans": len(samples), "mem_growth_mb": round(mem_growth, 1),
            "scan_s_first": round(avg(a, "scan_s"), 2), "scan_s_last": round(avg(b, "scan_s"), 2),
            "threads": [round(avg(a, "threads")), round(avg(b, "threads"))], "handles": [round(avg(a, "handles")), round(avg(b, "handles"))],
            "mem_mb": [round(avg(a, "mem_mb")), round(avg(b, "mem_mb"))]}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m ps.soak", description=__doc__.split("\n\n")[0])
    ap.add_argument("--stocks", type=int, default=120)
    ap.add_argument("--file")
    ap.add_argument("--every", type=float, default=2.0, help="seconds between made-up prices per stock")
    ap.add_argument("--json", help="write the full report here")
    a = ap.parse_args(argv)
    rep = run(stocks=a.stocks, file=a.file, every=a.every)
    if a.json:
        with open(a.json, "w") as f:
            json.dump(rep, f, indent=1)
    print(json.dumps({k: v for k, v in rep.items() if k != "samples"}, indent=1))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"### Full-day soak test ({rep['stocks']} stocks, {rep['scans']} scans)\n\n")
            f.write("Result: " + ("passed" if rep["ok"] else "FAILED: " + "; ".join(rep["problems"])) + "\n\n")
            f.write("| | after warm-up | at the close |\n|---|---|---|\n")
            for k, lab in (("mem_mb", "memory (MB)"), ("threads", "threads"), ("handles", "open files and connections")):
                if k in rep:
                    f.write(f"| {lab} | {rep[k][0]} | {rep[k][1]} |\n")
            if "scan_s_first" in rep:
                f.write(f"| intraday scan (s) | {rep['scan_s_first']} | {rep['scan_s_last']} |\n")
            f.write(f"\nEnd-of-day scan: {rep['eod_scan_s']} s. Whole run: {rep['total_s']} s.\n")
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
