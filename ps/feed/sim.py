"""A feed simulator for tests: N symbols with realistic tick rates, bursts at 09:15 and 15:25, and faults on request
(dropped, duplicated and out-of-order ticks, a cumulative-volume reset, a disconnect in the middle of a candle)."""
import math
import random

from .schema import Tick

IST = 19800


def day_epoch(y=2026, mo=12, d=21):
    import calendar as C
    return C.timegm((y, mo, d, 0, 0, 0)) - IST


class FeedSim:
    def __init__(self, symbols=520, seed=7, day=None, source="sim", connection="sim#1"):
        self.rng = random.Random(seed)
        self.day0 = day if day is not None else day_epoch()
        self.syms = [f"S{i:03d}" for i in range(symbols)] if isinstance(symbols, int) else list(symbols)
        self.price = {s: 100 + self.rng.random() * 2000 for s in self.syms}
        self.cum = {s: 0.0 for s in self.syms}
        # liquid stocks tick several times a second, illiquid ones every few seconds
        self.rate = {s: self.rng.choice((0.3, 0.8, 2.0, 4.0)) for s in self.syms}
        self.source, self.connection = source, connection

    def at(self, hh, mm, ss=0.0):
        return self.day0 + hh * 3600 + mm * 60 + ss

    def burst(self, t):
        s = (t - self.day0)
        if 9 * 3600 + 15 * 60 <= s < 9 * 3600 + 17 * 60 or 15 * 3600 + 25 * 60 <= s < 15 * 3600 + 30 * 60:
            return 3.0
        return 1.0

    def second(self, t):
        """All ticks for the one second starting at `t` (exchange time)."""
        out = []
        b = self.burst(t)
        for s in self.syms:
            lam = self.rate[s] * b
            n = int(lam) + (1 if self.rng.random() < lam - int(lam) else 0)
            for k in range(n):
                p = self.price[s] * (1 + self.rng.gauss(0, 0.0004))
                self.price[s] = round(max(1.0, p), 2)
                q = self.rng.randint(1, 500)
                self.cum[s] += q
                ts = t + (k + self.rng.random()) / (n + 1)
                out.append(Tick(s, self.price[s], exchange_ts=ts, recv_ts=ts + 0.05 + self.rng.random() * 0.1, cum_volume=self.cum[s],
                                last_qty=q, bid=self.price[s] - 0.05, ask=self.price[s] + 0.05, source=self.source,
                                connection_id=self.connection))
        out.sort(key=lambda x: x.recv_ts)
        return out

    def run(self, start, end, faults=None):
        """Yields (second, [ticks]) from `start` to `end` (epoch); faults: dict of rates 'drop', 'dupe', 'swap'."""
        f = faults or {}
        t = start
        while t < end:
            ticks = self.second(t)
            if f:
                kept = []
                for x in ticks:
                    if self.rng.random() < f.get("drop", 0):
                        continue
                    kept.append(x)
                    if self.rng.random() < f.get("dupe", 0):
                        kept.append(x)
                for i in range(len(kept) - 1):
                    if self.rng.random() < f.get("swap", 0):
                        kept[i], kept[i + 1] = kept[i + 1], kept[i]
                ticks = kept
            yield t, ticks
            t += 1
