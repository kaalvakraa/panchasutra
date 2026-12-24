"""A stand-in for the foreground program you are using (a 60 Hz-style loop): every 16 ms it does 2 ms of work and
records how late it woke up. Prints p50, p99 and the worst lateness in milliseconds as JSON at the end (T11).

    python packaging/latency_probe.py --secs 60"""
import argparse
import json
import time

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--secs", type=float, default=60)
    a = ap.parse_args()
    late, nxt, end = [], time.perf_counter(), time.perf_counter() + a.secs
    while time.perf_counter() < end:
        nxt += 0.016
        wait = nxt - time.perf_counter()
        if wait > 0:
            time.sleep(wait)              # Python 3.11+ uses a high-resolution waitable timer on Windows
        late.append(max(0.0, time.perf_counter() - nxt) * 1000)
        t = time.perf_counter()
        while time.perf_counter() - t < 0.002:
            pass
    late.sort()
    q = lambda p: late[min(len(late) - 1, int(p / 100 * (len(late) - 1)))]
    print(json.dumps({"n": len(late), "p50_ms": round(q(50), 2), "p99_ms": round(q(99), 2), "max_ms": round(late[-1], 2)}))
