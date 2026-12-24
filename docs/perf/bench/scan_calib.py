"""Intraday scan at 520 stocks without live bars and with a full day of live bars, plus how many of the intraday
filters' base candles change between two 5-minute marks (what a dirty-bar scan could skip)."""
import os, sys, time, json
sys.path.insert(0, os.environ["REPO"])
import numpy as np, pandas as pd
from sm import market as M
from ps import data as D, scanner as SC, live as LIVE
M._HOLI_MEM.update(days=set(), until=float("inf"))
syms = sorted(p.stem for p in (D.B.ROOT / "1d").glob("*.pkl"))
u = {"cash": syms, "fno": syms, "indices": []}
D._UNIV_MEM.update(d=u, until=time.time() + 10**9)
day = pd.Timestamp("2026-12-16").date()
fl = [f for f in SC.filters() if f["scan"] == "intraday"]
print("intraday filters by timeframe:", {tf: sum(1 for f in fl if f["timeframe"] == tf) for tf in sorted({f["timeframe"] for f in fl})})
now = pd.Timestamp("2026-12-16 15:25", tz=M.IST)
w = time.perf_counter()
SC.scan("intraday", frames_fn=lambda s, tfs: D.frames(s, tfs, live_1m=None, today=day), universe=u, today=day, now=now, source="b", save=False)
print(f"intraday scan, stored bars only: {time.perf_counter() - w:.1f} s")
