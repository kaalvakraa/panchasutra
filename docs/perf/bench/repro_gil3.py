"""Two pandas jobs in two threads at once (like the sweep and the stream-priority ranking), versus one after the other."""
import sys, threading, time
import numpy as np, pandas as pd, psutil

def job(n=200):
    rng = np.random.default_rng(0)
    idx = pd.date_range("2026-12-22 09:15", periods=120, freq="1min", tz="Asia/Kolkata")
    for k in range(n):
        df = pd.DataFrame(rng.random((120, 5)), index=idx, columns=["open", "high", "low", "close", "volume"])
        r = df.resample("5min").agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
        _ = r[r.index.date == idx[0].date()]
        _ = pd.date_range(idx[0], idx[-1], freq="1min").difference(df.index)

p = psutil.Process()
for mode in ("serial", "two threads"):
    c0, w0 = p.cpu_times(), time.time()
    if mode == "serial":
        job(); job()
    else:
        ts = [threading.Thread(target=job) for _ in range(2)]
        [t.start() for t in ts]; [t.join() for t in ts]
    c1, w1 = p.cpu_times(), time.time()
    cpu = c1.user - c0.user + c1.system - c0.system
    print(f"{mode:12s}: {w1 - w0:5.2f} s wall, CPU {cpu:5.2f} s ({cpu / (w1 - w0):.2f} cores, sys {(c1.system - c0.system):.2f} s)")
