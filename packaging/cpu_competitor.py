"""Another program that wants the whole processor: one process per logical processor (or --procs), each hashing a
1 MB buffer with SHA-256 in a loop at normal priority. Prints the total operations a second as JSON at the end.
The CPU harness runs it alone first, then next to Panchasutra, and reports how much of its speed it kept (T10, T13).

    python packaging/cpu_competitor.py --secs 60 [--procs N]"""
import argparse
import hashlib
import json
import multiprocessing as mp
import os
import time


def work(secs, q):
    buf, n, end = os.urandom(1 << 20), 0, time.perf_counter() + secs
    while time.perf_counter() < end:
        hashlib.sha256(buf).digest()
        n += 1
    q.put(n)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--secs", type=float, default=60)
    ap.add_argument("--procs", type=int, default=0)
    a = ap.parse_args()
    k = a.procs or os.cpu_count() or 1
    q = mp.Queue()
    ps = [mp.Process(target=work, args=(a.secs, q)) for _ in range(k)]
    t = time.perf_counter()
    for p in ps:
        p.start()
    total = sum(q.get() for _ in ps)
    for p in ps:
        p.join()
    print(json.dumps({"procs": k, "secs": round(time.perf_counter() - t, 1), "ops_per_s": total / a.secs}))
