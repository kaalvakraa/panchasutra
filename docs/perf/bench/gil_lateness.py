"""How much a scan in the same process delays a 250 ms push loop (GIL contention), and what a cooperative duty-cycle
gate per stock does to it. Uses the seeded data folder from engine_bursts.py (it holds the live day pickle).

    PANCHASUTRA_DATA=<dir> REPO=<repo> python -I gil_lateness.py"""
import os
import statistics
import sys
import threading
import time

sys.path.insert(0, os.environ["REPO"])
import pandas as pd  # noqa: E402
from sm import market as M  # noqa: E402
from ps import data as D, scanner as SC, live as LIVE  # noqa: E402

M._HOLI_MEM.update(days=set(), until=float("inf"))
syms = sorted(p.stem for p in (D.B.ROOT / "1d").glob("*.pkl"))
u = {"cash": syms, "fno": syms, "indices": []}
D._UNIV_MEM.update(d=u, until=time.time() + 10**9)
day = pd.Timestamp("2026-12-16").date()
LIVE._load_day(day)
now = pd.Timestamp("2026-12-16 15:25", tz=M.IST)


class Gate:
    """Run at most `slice_s` of wall time, then sleep so the thread uses `duty` of the time (sleep releases the GIL)."""

    def __init__(self, duty, slice_s=0.02):
        self.duty, self.slice, self.t0 = duty, slice_s, time.perf_counter()

    def __call__(self):
        if self.duty >= 1:
            return
        ran = time.perf_counter() - self.t0
        if ran >= self.slice:
            time.sleep(ran * (1 - self.duty) / self.duty)
            self.t0 = time.perf_counter()


def push_loop(stop, out):
    while not stop.is_set():
        t = time.perf_counter()
        time.sleep(0.25)
        out.append(time.perf_counter() - t - 0.25)
        x = 0
        for i in range(3000):            # a little Python work, like building one push message
            x += i


def run(label, duty):
    stop, late = threading.Event(), []
    th = threading.Thread(target=push_loop, args=(stop, late))
    th.start()
    w0, c0 = time.perf_counter(), time.process_time()
    if duty is None:
        time.sleep(8)
    else:
        g = Gate(duty)

        def frames(s, tfs):
            g()
            return D.frames(s, tfs, live_1m=LIVE.bars_1m(s, now=now.timestamp()), today=day)
        SC.scan("intraday", frames_fn=frames, universe=u, today=day, now=now, source="b", save=False)
    wall, cpu = time.perf_counter() - w0, time.process_time() - c0
    stop.set()
    th.join()
    late.sort()
    q = lambda p: late[min(len(late) - 1, int(p * len(late)))] * 1000
    print(f"{label:38s} wall {wall:5.1f} s  cpu {cpu:5.1f} s ({cpu / wall:4.2f} cores)  push lateness p50 {q(.5):6.1f} ms  "
          f"p95 {q(.95):6.1f} ms  max {late[-1] * 1000:6.1f} ms  (n={len(late)})", flush=True)


run("no scan (baseline)", None)
run("scan, no gate", 1.0)
run("scan, gate duty 0.6 (Balanced)", 0.6)
run("scan, gate duty 0.35 (Light)", 0.35)
