"""Minimal reproduction of the convoy: thread A runs a pandas job (many small numpy calls, each releasing the GIL);
thread B is a light pure-Python worker (busy D% of the time in short slices, like the tick handler or the push loop).
    python repro_gil2.py DUTY_PERCENT"""
import sys
import threading
import time

import numpy as np
import pandas as pd
import psutil

duty = float(sys.argv[1]) / 100


def worker():
    d = {}
    while True:
        t = time.perf_counter()
        while time.perf_counter() - t < 0.02 * duty:
            for i in range(200):
                d[i] = d.get(i, 0) + 1
        time.sleep(0.02 * (1 - duty))


def job():
    rng = np.random.default_rng(0)
    idx = pd.date_range("2026-12-22 09:15", periods=120, freq="1min", tz="Asia/Kolkata")
    for k in range(200):
        df = pd.DataFrame(rng.random((120, 5)), index=idx, columns=["open", "high", "low", "close", "volume"])
        r = df.resample("5min").agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
        _ = r[r.index.date == idx[0].date()]
        _ = pd.date_range(idx[0], idx[-1], freq="1min").difference(df.index)


if duty > 0:
    threading.Thread(target=worker, daemon=True).start()
    time.sleep(0.5)
p = psutil.Process()
c0, w0 = p.cpu_times(), time.time()
job()
c1, w1 = p.cpu_times(), time.time()
cpu = c1.user - c0.user + c1.system - c0.system
print(f"B busy {duty:4.0%}: pandas job {w1 - w0:6.2f} s wall, process CPU {cpu:5.2f} s ({cpu / (w1 - w0):.2f} cores, sys {(c1.system - c0.system) / (w1 - w0):.2f})")
