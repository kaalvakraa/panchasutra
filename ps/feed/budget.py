"""Each broker's REST budget: token buckets for its per-second, per-minute and per-day limits, planned at 80%.

The app must never be blocked by a broker for asking too often (FYERS blocks a user for the day after the third
per-minute breach). So it plans below every limit, treats an HTTP 429 as a bug (halves its own rate for 10 minutes
and logs it in Health), and after two 429s in one day keeps only the reserved work (closing paper trades) going."""
import math
import threading
import time
from collections import deque

from .limits import limit

USE = 0.80
DAY_USE = 0.90             # the day's ceiling; the last 10% is never planned
RESERVE = {"backfill": 150, "close": 50, "eod": 300}   # kept back for the late-open backfill, the 15:20 close and the evening work
INTERVALS = (60, 90, 120, 180, 240, 300)
SESSION_END = 15 * 3600 + 30 * 60    # seconds after midnight IST


class Window:
    def __init__(self, cap, seconds):
        self.cap, self.seconds, self.hits = cap, seconds, deque()

    def _trim(self, now):
        while self.hits and self.hits[0] <= now - self.seconds:
            self.hits.popleft()

    def used(self, now):
        self._trim(now)
        return len(self.hits)

    def room(self, now, scale=1.0):
        return int(self.cap * scale) - self.used(now)

    def take(self, now, n):
        self.hits.extend([now] * n)

    def wait(self, now, scale=1.0):
        """Seconds until one more request fits."""
        self._trim(now)
        if self.used(now) < int(self.cap * scale):
            return 0.0
        k = len(self.hits) - int(self.cap * scale)
        return max(0.0, self.hits[k] + self.seconds - now) if 0 <= k < len(self.hits) else self.seconds


class Budget:
    """One broker's REST budget. `take(kind)` says whether a request may go now; kinds: poll, backfill, verify, close, eod."""

    def __init__(self, broker, plan=None, clock=time.time, log=None):
        lim = limit(broker, plan)
        self.broker, self.plan, self.clock, self.log = broker, plan, clock, log or (lambda *_: None)
        self.limits = {"s": lim.get("rest_per_s") or 1, "min": lim.get("rest_per_min") or 30, "day": lim.get("rest_per_day") or 1000}
        self.quote_batch = lim.get("quote_batch") or 1
        self.win = {"s": Window(max(1, math.floor(self.limits["s"] * USE)), 1),
                    "min": Window(max(1, math.floor(self.limits["min"] * USE)), 60),
                    "day": Window(max(1, math.floor(self.limits["day"] * DAY_USE)), 86400)}
        self.reserve = {k: min(v, self.win["day"].cap // 10) for k, v in RESERVE.items()}
        self.spent = {k: 0 for k in ("poll", "backfill", "verify", "close", "eod")}
        self.slow_until = 0.0
        self.e429 = []           # times of HTTP 429 answers today
        self.day = None
        self.lock = threading.Lock()

    def _newday(self, now):
        d = time.strftime("%Y-%m-%d", time.gmtime(now + 19800))
        if d != self.day:
            first = self.day is None
            self.day, self.e429 = d, []
            if not first:                      # a new trading day: the day's count and spend start again
                self.spent = {k: 0 for k in self.spent}
                self.win["day"].hits.clear()

    def scale(self, now):
        return 0.5 if now < self.slow_until else 1.0

    def frozen(self):
        return len(self.e429) >= 2

    def _reserved_left(self):
        return sum(max(0, self.reserve[k] - self.spent[k]) for k in self.reserve)

    def take(self, kind="poll", n=1):
        now = self.clock()
        with self.lock:
            self._newday(now)
            sc = self.scale(now)
            if self.frozen() and kind != "close":
                return False
            if any(w.room(now, sc if k != "day" else 1.0) < n for k, w in self.win.items()):
                return False
            day_room = self.win["day"].room(now)
            if kind in self.reserve:
                own = max(0, self.reserve[kind] - self.spent[kind])
                if n > own and day_room - self._reserved_left() < n:
                    return False
            elif day_room - self._reserved_left() < n:
                return False                          # polling never eats the reserve
            if kind in ("backfill", "verify") and self.win["min"].used(now) > self.win["min"].cap * sc * 0.5:
                return False                          # backfill and checks wait behind polling
            for w in self.win.values():
                w.take(now, n)
            self.spent[kind] = self.spent.get(kind, 0) + n
            return True

    def wait(self, kind="poll"):
        now = self.clock()
        sc = self.scale(now)
        return max(w.wait(now, sc if k != "day" else 1.0) for k, w in self.win.items())

    def on_429(self):
        now = self.clock()
        with self.lock:
            self._newday(now)
            self.e429.append(now)
            self.slow_until = now + 600
        self.log(f"{self.broker} answered 429 (too many requests): the app halves its rate for 10 minutes"
                 + (" and keeps only the paper close going today" if self.frozen() else ""))

    def poll_interval(self, n_symbols, now_ist_seconds):
        """Seconds between two polling rounds of `n_symbols`, stretched (60, 90, 120 s ...) so the rest of the day fits."""
        if n_symbols <= 0:
            return 0
        per_round = math.ceil(n_symbols / self.quote_batch)
        now = self.clock()
        left_s = max(60, SESSION_END - now_ist_seconds)
        day_left = self.win["day"].room(now) - self._reserved_left()
        sc = self.scale(now)
        for iv in INTERVALS:
            rounds = left_s / iv
            per_min = per_round * 60 / iv
            if per_round <= self.win["s"].cap * sc * iv and per_min <= self.win["min"].cap * sc and rounds * per_round <= day_left:
                return iv
        return INTERVALS[-1]

    def meter(self):
        now = self.clock()
        with self.lock:
            self._newday(now)
            used_day = self.win["day"].used(now)
            sod = 9 * 3600 + 15 * 60
            ist = (now + 19800) % 86400
            frac = min(1.0, max(0.01, (ist - sod) / (SESSION_END - sod))) if ist > sod else 0.01
            return {"broker": self.broker, "plan": self.plan,
                    "second": [self.win["s"].used(now), self.limits["s"]], "minute": [self.win["min"].used(now), self.limits["min"]],
                    "day": [used_day, self.limits["day"]], "projected_day": int(used_day / frac) if ist < SESSION_END else used_day,
                    "slowed": now < self.slow_until, "429_today": len(self.e429), "frozen": self.frozen(), "spent": dict(self.spent)}


BUDGETS = {}


def get(broker, plan=None, log=None):
    key = (broker, plan)
    if key not in BUDGETS:
        BUDGETS[key] = Budget(broker, plan, log=log)
    return BUDGETS[key]


def for_broker(broker):
    for (b, _), v in BUDGETS.items():
        if b == broker:
            return v
    return None
