"""A full simulated trading day through the feed layer: 520 symbols streaming, candles built, the push channel
drained every 250 ms for one app connection. Reports memory (peak process size), CPU time (the simulator's own tick making included) and the engine-side delay from a tick
reaching the engine to the push message that carries it (p50/p95).

    python -m ps.feed.soak [--symbols 520] [--minutes 375] [--out data/ps/feed_soak.json]"""
import argparse
import json
import sys
import time

from .coalesce import Subscriber
from .hub import FeedHub
from .sim import FeedSim, day_epoch


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def rss_mb():
    """The most memory this process has used, in MB."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
                (n, ctypes.c_size_t) for n in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
                                               "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]
        c = Counters()
        c.cb = ctypes.sizeof(c)
        get = ctypes.WinDLL("psapi").GetProcessMemoryInfo
        get.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        me = ctypes.WinDLL("kernel32").GetCurrentProcess
        me.restype = wintypes.HANDLE
        return c.PeakWorkingSetSize / 1048576 if get(me(), ctypes.byref(c), c.cb) else 0.0
    import resource
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return r / 1024 if sys.platform != "darwin" else r / 1048576


def run(symbols=520, minutes=375, seed=11):
    d0 = day_epoch()
    sim = FeedSim(symbols=symbols, seed=seed, day=d0)
    clock = Clock(sim.at(9, 15))
    hub = FeedHub(clock=clock)
    sub = Subscriber(sim.syms[:120], clock=clock)          # one screen: 120 rows on show
    delays, msgs, ticks = [], 0, 0
    cpu0, wall0 = time.process_time(), time.time()
    start, end = sim.at(9, 15), sim.at(9, 15) + minutes * 60
    for t, batch in sim.run(start, end):
        i = 0
        for step in range(4):                               # the push loop wakes every 250 ms
            edge = t + (step + 1) * 0.25
            while i < len(batch) and batch[i].recv_ts <= edge:
                clock.t = batch[i].recv_ts
                hub.on_tick(batch[i])
                i += 1
            clock.t = edge
            out = sub.pick(hub.latest)
            for s, tk in out.items():
                delays.append(edge - tk.recv_ts)
            msgs += bool(out)
        while i < len(batch):
            hub.on_tick(batch[i]); i += 1
        ticks += len(batch)
        hub.candles.advance(t + 1)
    cpu, wall = time.process_time() - cpu0, time.time() - wall0
    delays.sort()
    q = lambda p: round(delays[min(len(delays) - 1, int(p * (len(delays) - 1)))], 3) if delays else None
    sim_s = minutes * 60
    return {"symbols": symbols, "minutes": minutes, "ticks": ticks, "ticks_per_s": round(ticks / sim_s, 1),
            "push_messages": msgs, "engine_delay_p50_s": q(0.5), "engine_delay_p95_s": q(0.95),
            "cpu_s": round(cpu, 1), "cpu_share_of_real_time": round(cpu / sim_s, 4), "wall_s": round(wall, 1),
            "process_rss_peak_mb": round(rss_mb(), 1),
            "candles_final": sum(len(v) for v in hub.candles.done.values()), "candle_stats": hub.candles.stats}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", type=int, default=520)
    ap.add_argument("--minutes", type=int, default=375)
    ap.add_argument("--out")
    a = ap.parse_args()
    r = run(a.symbols, a.minutes)
    print(json.dumps(r, indent=1))
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(r, f, indent=1)


if __name__ == "__main__":
    main()
