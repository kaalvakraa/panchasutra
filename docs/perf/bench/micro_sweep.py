"""HEAL.sweep on its own: 520 stocks with M minutes of today's live 1-minute bars (no other threads)."""
import os, sys, time, shutil
data = "/home/claude/work/cpu/run-micro"
shutil.rmtree(data, ignore_errors=True); shutil.copytree("/home/claude/work/cpu/seed520", data)
os.environ["PANCHASUTRA_DATA"] = data
sys.path.insert(0, os.path.dirname(__file__))
import common; common.offline(); common.no_holidays()
import calendar
from ps import live as LIVE, heal as HEAL
syms = [f"SB{i:04d}" for i in range(520)]
day0 = calendar.timegm((2026, 12, 22, 0, 0, 0)) - 19800
for minutes in [int(x) for x in sys.argv[1:]] or [30, 105, 345]:
    LIVE.BARS.clear(); HEAL._FILL.clear()
    for s in syms:
        LIVE.BARS[s] = {day0 + 9 * 3600 + 15 * 60 + 60 * i: [100.0, 100.5, 99.5, 100.2, 1000.0] for i in range(minutes)}
    now = day0 + 9 * 3600 + 15 * 60 + 60 * minutes + 5
    HEAL._FILL.update({s: now for s in syms})          # no Yahoo refills (offline anyway)
    c, w = time.process_time(), time.perf_counter()
    r = HEAL.sweep(syms, lambda s: LIVE.bars_1m(s, now=now), now=now)
    print(f"{minutes:4d} min of bars: sweep {time.perf_counter()-w:6.2f} s wall, {time.process_time()-c:6.2f} s CPU, gaps={len(r['gaps'])}", flush=True)
