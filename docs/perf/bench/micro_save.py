"""ps/live._save (the day's 1-minute bars, pickled to disk every minute) and RECORDER: size and CPU late in the day."""
import os, shutil, sys, time, calendar
data = "/home/claude/work/cpu/run-save"
shutil.rmtree(data, ignore_errors=True); shutil.copytree("/home/claude/work/cpu/seed520", data)
os.environ["PANCHASUTRA_DATA"] = data
sys.path.insert(0, os.path.dirname(__file__))
import common; common.offline(); common.no_holidays()
from ps import live as LIVE
import datetime
syms = [f"SB{i:04d}" for i in range(520)]
day0 = calendar.timegm((2026, 12, 22, 0, 0, 0)) - 19800
LIVE._DAY["d"] = datetime.date(2026, 12, 22)
for minutes in (105, 345):
    LIVE.BARS.clear()
    for s in syms:
        LIVE.BARS[s] = {day0 + 33300 + 60 * i: [100.0 + i * .01, 100.5, 99.5, 100.2 + i * .01, 1000.0 + i] for i in range(minutes)}
    c, w = time.process_time(), time.perf_counter()
    LIVE._save()
    print(f"{minutes} min: _save {time.perf_counter() - w:.3f} s wall, {time.process_time() - c:.3f} s CPU, file {os.path.getsize(LIVE._file(LIVE._DAY['d'])) / 1e6:.1f} MB")
