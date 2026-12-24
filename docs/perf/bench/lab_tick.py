"""Rough cost of Strategy Lab's paper_tick feature builds (lab/live.chart_trades for the 5 indices, every 60 s in market
hours): F.build on 60 days of 5-minute bars, plain and mirrored, for the index and for NIFTY's context."""
import os, sys, time
sys.path.insert(0, os.environ["REPO"])
import numpy as np, pandas as pd
from lab import features as F
rng = np.random.default_rng(0)
days = pd.bdate_range(end="2026-12-16", periods=60)
ix = pd.DatetimeIndex([d + pd.Timedelta("9h15min") + i * pd.Timedelta("5min") for d in days for i in range(75)]).tz_localize("Asia/Kolkata")
c = 20000 * np.exp(np.cumsum(rng.normal(0, 0.001, len(ix))))
o = np.r_[c[0], c[:-1]]
df = pd.DataFrame({"open": o, "high": np.maximum(o, c) * 1.0005, "low": np.minimum(o, c) * 0.9995, "close": c, "volume": 0.0}, index=ix)
di = pd.bdate_range(end="2026-12-16", periods=400).tz_localize("Asia/Kolkata")
dc = 20000 * np.exp(np.cumsum(rng.normal(0, 0.01, len(di))))
daily = pd.DataFrame({"open": dc, "high": dc * 1.01, "low": dc * 0.99, "close": dc, "volume": 0.0}, index=di)
w, c0 = time.perf_counter(), time.process_time()
for sym in range(5):
    for _ in range(2):            # NIFTY context (plain and mirrored) + the symbol (plain and mirrored)
        F.build(df, daily, 5, None, 1)
        F.build(F.mirror(df), F.mirror(daily), 5, None, -1)
print(f"paper_tick feature builds for 5 indices: wall {1000*(time.perf_counter()-w):.0f} ms cpu {1000*(time.process_time()-c0):.0f} ms")
