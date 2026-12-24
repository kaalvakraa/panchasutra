"""Profile one pass of the push channel's loop body and count settings-file reads per tick (no network).

    PANCHASUTRA_DATA=<seeded dir from engine_bursts.py> REPO=<repo> python -I profile_push.py"""
import cProfile
import os
import pstats
import sys
import time

sys.path.insert(0, os.environ["REPO"])
from sm import market as M  # noqa: E402
from ps import data as D  # noqa: E402
from ps import paper as PAPER  # noqa: E402
from ps import scanner as SC  # noqa: E402
from ps.feed import runtime as RT  # noqa: E402

M._HOLI_MEM.update(days=set(), until=float("inf"))
syms = sorted(p.stem for p in (D.B.ROOT / "1d").glob("*.pkl"))[:600]
D._UNIV_MEM.update(d={"cash": syms, "fno": syms, "indices": []}, until=time.time() + 10**9)
RT.tag_quotes(PAPER.quotes(syms))            # warm the caches
pr = cProfile.Profile()
pr.enable()
for _ in range(4):
    RT.tag_quotes(PAPER.quotes(syms))
pr.disable()
pstats.Stats(pr).sort_stats("cumulative").print_stats(18)

# settings.json reads: per push pass, and per tick on the ingest path
calls = {"n": 0}
real = SC.settings


def counting():
    calls["n"] += 1
    return real()


SC.settings = counting
RT.tag_quotes(PAPER.quotes(syms))
print("SC.settings() calls in one push pass (600 symbols):", calls["n"])
calls["n"] = 0
from ps import heal as HEAL  # noqa: E402
from ps import live as LIVE  # noqa: E402
t = time.time()
for i in range(1000):
    for tt, p, v in HEAL.guard(syms[i % len(syms)], 100.0 + i * 0.01, 1000 + i, t + i * 0.001):
        LIVE.take(syms[i % len(syms)], p, v, tt, session_only=False, source="x")
print("SC.settings() calls per 1000 ticks on the ps/live drain path:", calls["n"])
