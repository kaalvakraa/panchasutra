"""The two scans on the 520-stock seed, cold and warm, plus a cProfile of a warm intraday and a warm EOD scan."""
import cProfile, io, os, pstats, shutil, sys, time
data = "/home/claude/work/cpu/run-scans"
shutil.rmtree(data, ignore_errors=True); shutil.copytree("/home/claude/work/cpu/seed520", data)
os.environ["PANCHASUTRA_DATA"] = data
sys.path.insert(0, os.path.dirname(__file__))
import common; common.offline(); common.no_holidays()
import pandas as pd
from sm import market as M
from ps import scanner as SC, data as D
import json
u = json.loads((D.DIR / "universe.json").read_text()); D._UNIV_MEM.update(d=u, until=time.time() + 1e9)
day = pd.Timestamp("2026-12-21").date()
for kind, now in (("intraday", "2026-12-21 15:00"), ("eod", "2026-12-21 16:20")):
    for i in range(3):
        c, w = time.process_time(), time.perf_counter()
        if i == 2:
            pr = cProfile.Profile(); pr.enable()
        r = SC.scan(kind, save=False, now=pd.Timestamp(now, tz=M.IST), today=day)
        if i == 2:
            pr.disable()
        print(f"{kind:8s} run {i + 1}: {time.perf_counter() - w:5.2f} s wall, {time.process_time() - c:5.2f} s CPU, hits {len(r['hits'])}, stocks {len(r['stats'])}", flush=True)
    s = io.StringIO(); pstats.Stats(pr, stream=s).sort_stats("cumulative").print_stats(22); print(s.getvalue()[:6000])
    s = io.StringIO(); pstats.Stats(pr, stream=s).sort_stats("tottime").print_stats(12); print(s.getvalue()[:3500])
