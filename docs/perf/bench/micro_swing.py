"""lab/swing_live.scan (runs at every engine start and after 16:00) on the 520-stock seed plus a made-up Nifty."""
import os, shutil, sys, time
data = "/home/claude/work/cpu/run-swing"
shutil.rmtree(data, ignore_errors=True); shutil.copytree("/home/claude/work/cpu/seed520", data)
os.environ["PANCHASUTRA_DATA"] = data
sys.path.insert(0, os.path.dirname(__file__))
import common; common.offline(); common.no_holidays()
import pandas as pd
from lab import bars as B, swing_live as SW
d = B.load("SB0000", "1d"); B.save("NIFTY", "1d", d * 100)
c, w = time.process_time(), time.perf_counter()
r = SW.scan(log=print)
print(f"swing scan: {time.perf_counter() - w:.1f} s wall, {time.process_time() - c:.1f} s CPU")
