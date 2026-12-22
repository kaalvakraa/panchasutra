"""Smart Money's cycle() (sm/feed.py) on made-up data for 220 F&O stocks and 3 indices, at 11:00 and at 15:15:
Yahoo's spark answer is replaced by made-up 1-minute closes, so only the engine's own work is timed."""
import os, shutil, sys, time
data = "/home/claude/work/cpu/run-smart"
shutil.rmtree(data, ignore_errors=True); shutil.copytree("/home/claude/work/cpu/seed520", data)
os.environ["PANCHASUTRA_DATA"] = data
sys.path.insert(0, os.path.dirname(__file__))
import common; common.offline(); common.no_holidays()
import clock, calendar
import numpy as np, pandas as pd
from sm import feed as F
rng = np.random.default_rng(1)
syms = [f"SB{i:04d}" for i in range(220)]
for hh, mm in ((11, 0), (15, 15)):
    clock.shift(calendar.timegm((2026, 12, 22, hh - 5, mm - 30 if mm >= 30 else mm + 30, 0)) - clock._real_time() - (3600 if mm < 30 else 0))
    from sm import market as M
    n = (hh * 60 + mm) - 555
    day0 = pd.Timestamp("2026-12-22 09:15", tz=M.IST).tz_convert("UTC")
    idx = pd.date_range(day0, periods=n, freq="1min")
    F.STATE["meta"] = {s: {"ltp": 100.0, "prev": 99.0, "open": 99.5, "high": 101, "low": 98, "name": s, "value_cr": 10, "ffmc": 1} for s in syms}
    F.STATE["industry"] = {s: "IT" for s in syms}
    F.STATE["daily"] = {s: {"pdh": 101.0, "pdl": 98.0, "pdc": 99.0, "range": 2.0} for s in syms}
    F.STATE["daily_idx"] = {}
    def fake_fetch(ysyms):
        for y in ysyms:
            c = 100 * np.exp(np.cumsum(rng.normal(0, 0.001, n)))
            F.GOT[y] = {"closes": pd.Series(c, index=idx), "ltp": float(c[-1]), "prev": 99.0, "time": time.time()}
    F.fetch = fake_fetch
    print(f"{hh:02d}:{mm:02d} IST ({n} one-minute closes), now_ist={M.now_ist():%H:%M}")
    for structure in (True, False):
        c, w = time.process_time(), time.perf_counter()
        F.cycle(True, structure)
        print(f"  cycle(stocks, structure={structure}): {time.perf_counter() - w:5.2f} s wall, {time.process_time() - c:5.2f} s CPU, {len(F.STATE['stocks'])} stocks", flush=True)
    c, w = time.process_time(), time.perf_counter()
    F.cycle(False, False)
    print(f"  cycle(indices only): {time.process_time() - c:5.2f} s CPU")
    c = time.process_time()
    for i in range(5): F.snapshot(paths=True)
    print(f"  /api/sm/live snapshot: {(time.process_time() - c) / 5 * 1000:.0f} ms CPU")
import json, gzip
s = F.snapshot(paths=True); b = json.dumps(s, default=str).encode()
c = time.process_time()
for i in range(5): gzip.compress(json.dumps(F.snapshot(paths=True), default=str, separators=(",", ":")).encode(), 5)
print(f"/api/sm/live at 15:15: {len(b) / 1024:.0f} KB JSON, {len(gzip.compress(b, 5)) / 1024:.0f} KB gzipped, {(time.process_time() - c) / 5 * 1000:.0f} ms CPU to build+encode+gzip")
b0 = json.dumps(F.snapshot(paths=False), default=str, separators=(",", ":")).encode()
print(f"/api/sm/live?paths=0 at 15:15: {len(b0) / 1024:.0f} KB JSON, {len(gzip.compress(b0, 5)) / 1024:.0f} KB gzipped")
