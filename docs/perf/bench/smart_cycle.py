"""Rough cost of Smart Money's per-stock work (5-minute bars from 1-minute closes, path, structure read) for 210 F&O
stocks with a full day of closes, as sm/feed.cycle does every 12 s (bars, path) and every 60 s (structure)."""
import os, sys, time
sys.path.insert(0, os.environ["REPO"])
import numpy as np, pandas as pd
from sm import feed as F, market as M
M._HOLI_MEM.update(days=set(), until=float("inf"))
rng = np.random.default_rng(0)
start = pd.Timestamp("2026-12-16 09:15", tz="Asia/Kolkata").tz_convert("UTC")
series = []
for i in range(210):
    c = 1000 * np.exp(np.cumsum(rng.normal(0, 0.001, 375)))
    series.append(pd.Series(c, index=pd.date_range(start, periods=375, freq="1min")))
for label, structure in (("bars+path (every 12 s)", False), ("bars+path+structure (every 60 s)", True)):
    w, c0 = time.perf_counter(), time.process_time()
    for s in series:
        b = F.bars5(s)
        F.path(s, float(s.iloc[0]))
        if structure:
            F._read(b)
    print(f"{label:35s} wall {1000*(time.perf_counter()-w):8.0f} ms cpu {1000*(time.process_time()-c0):8.0f} ms")
