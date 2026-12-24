"""HEAL.sweep cost over the day: 520 stocks with 15, 120 and 375 one-minute bars (no network)."""
import os, sys, time
sys.path.insert(0, os.environ["REPO"])
import numpy as np, pandas as pd
from sm import market as M
from ps import data as D, heal as HEAL, live as LIVE
M._HOLI_MEM.update(days=set(), until=float("inf"))
syms = sorted(p.stem for p in (D.B.ROOT / "1d").glob("*.pkl"))
d0 = pd.Timestamp("2026-12-16 09:15", tz=M.IST).timestamp()
rng = np.random.default_rng(0)
for n in (15, 120, 375):
    LIVE.BARS.clear()
    for s in syms:
        p = 500.0
        LIVE.BARS[s] = {int(d0) + m * 60: [p, p * 1.001, p * 0.999, p, 100.0] for m in range(n)}
    now = d0 + n * 60 + 30
    w, c = time.perf_counter(), time.process_time()
    HEAL.sweep(syms, lambda s: LIVE.bars_1m(s, now=now), now=now, fetch=lambda *a, **k: {})
    print(f"sweep with {n:3d} bars per stock: wall {time.perf_counter() - w:5.2f} s cpu {time.process_time() - c:5.2f} s")
