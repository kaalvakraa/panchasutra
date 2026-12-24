"""sweep_raw against sweep on the same bars (random gaps, some stocks far from the stored closes): same gaps, same
'apart' list; and the time each takes."""
import os, shutil, sys, time, calendar, random
data = "/home/claude/work/cpu/run-chk"
shutil.rmtree(data, ignore_errors=True); shutil.copytree("/home/claude/work/cpu/seed520", data)
os.environ["PANCHASUTRA_DATA"] = data
os.environ["PS_REPO"] = "/home/claude/work/cpu/after-repo"
sys.path.insert(0, os.path.dirname(__file__))
import common; common.offline(); common.no_holidays()
import pandas as pd
from ps import live as LIVE, heal as HEAL, data as D
rnd = random.Random(3)
syms = [f"SB{i:04d}" for i in range(520)]
# stored 5-minute bars for "today" so check_sources has something to compare
day = pd.Timestamp("2026-12-21", tz="Asia/Kolkata")
day0 = int(day.timestamp())
for minutes in (105, 345):
    LIVE.BARS.clear()
    for s in syms:
        st = D._load(s, "5m")
        last = st[st.index.normalize() == st.index[-1].normalize()]
        base = dict(zip((int(x.timestamp()) for x in last.index), last["close"].tolist()))
        k = 1.0 if rnd.random() < 0.8 else 1.05
        bars = {}
        for i in range(minutes):
            t = day0 + 33300 + 60 * i
            if rnd.random() < 0.02 and i > 5:
                continue
            slot = t - ((t + 19800) % 86400 - 33300) % 300
            c = base.get(slot, 100.0) * k
            bars[t] = [c, c, c, c, 10.0]
        if rnd.random() < 0.1:              # a stock with a long hole
            for t in list(bars)[20:30]:
                bars.pop(t)
        LIVE.BARS[s] = bars
    now = day0 + 33300 + 60 * minutes + 5
    HEAL.SUSPECT.clear(); HEAL._FILL.update({s: now for s in syms})
    c = time.process_time(); a = HEAL.sweep(syms, lambda s: LIVE.bars_1m(s, now=now), now=now); t1 = time.process_time() - c
    HEAL.SUSPECT.clear()
    c = time.process_time(); b = HEAL.sweep_raw(syms, lambda s: LIVE.raw_bars(s, now=now), now=now); t2 = time.process_time() - c
    c = time.process_time(); HEAL.sweep_raw(syms, lambda s: LIVE.raw_bars(s, now=now), now=now); t3 = time.process_time() - c
    print(f"{minutes} min: sweep {t1:.2f} s CPU -> sweep_raw {t2:.2f} s (then {t3:.2f} s); same gaps {sorted(a['gaps']) == sorted(b['gaps'])} "
          f"({len(a['gaps'])}), same apart {sorted(a['apart']) == sorted(b['apart'])} ({len(a['apart'])})")
