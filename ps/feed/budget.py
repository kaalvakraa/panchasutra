"""Each broker's REST budget: token buckets for its per-second, per-minute and per-day limits, planned at 80%.

The app must never be blocked by a broker for asking too often (FYERS blocks a user for the day after the third
per-minute breach). So it plans below every limit, treats an HTTP 429 as a bug (halves its own rate for 10 minutes
and logs it in Health), and after two 429s in one day keeps only the reserved work (closing paper trades) going.

The counts are kept on disk (use_store), so closing and opening the app does not start the day's allowance again."""
import json
import math
import threading
import time
from collections import deque, Counter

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
        if self.hits and self.hits[-1] > now + 1:          # the computer's clock was set back: they count from now, not until it is that time again
            self.hits = deque(min(t, now) for t in self.hits)
        while self.hits and self.hits[0] <= now - self.seconds:
            self.hits.popleft()

    def used(self, now):
        self._trim(now)
        return len(self.hits)

    def room(self, now, scale=1.0):
        return self.most(scale) - self.used(now)

    def take(self, now, n):
        self.hits.extend([now] * n)

    def most(self, scale=1.0):
        """The cap at this rate, never below one (a broker that allows one request a second cannot be asked half a time)."""
        return max(1, int(self.cap * scale))

    def wait(self, now, below):
        """Seconds until fewer than `below` requests are left in the window."""
        self._trim(now)
        k = len(self.hits) - below
        return max(0.0, self.hits[k] + self.seconds - now) if 0 <= k < len(self.hits) else 0.0


class Budget:
    """One broker's REST budget. `take(kind)` says whether a request may go now; kinds: poll, chart, backfill, verify, close, eod."""

    def __init__(self, broker, plan=None, clock=time.time, log=None):
        lim = limit(broker, plan)
        self.broker, self.plan, self.clock, self.log = broker, plan, clock, log or (lambda *_: None)
        self.limits = {"s": lim.get("rest_per_s") or 1, "min": lim.get("rest_per_min") or 30, "day": lim.get("rest_per_day") or 1000}
        self.quote_batch = lim.get("quote_batch") or 1
        self.win = {"s": Window(max(1, math.floor(self.limits["s"] * USE)), 1),
                    "min": Window(max(1, math.floor(self.limits["min"] * USE)), 60),
                    "day": Window(max(1, math.floor(self.limits["day"] * DAY_USE)), 86400)}
        if lim.get("rest_long"):                     # a cap over half an hour or an hour (Upstox, Angel One)
            n, secs = lim["rest_long"]
            self.win["long"] = Window(max(1, math.floor(n * USE)), secs)
        self.reserve = {k: min(v, self.win["day"].cap // 10) for k, v in RESERVE.items()}
        self.spent = {k: 0 for k in ("poll", "chart", "backfill", "verify", "close", "eod", "login")}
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

    def _day_ok(self, kind, n, now):
        """Does the day's allowance still cover this? Polling never eats the reserve; reserved work may use its own part."""
        day_room = self.win["day"].room(now)
        if kind in self.reserve and n <= max(0, self.reserve[kind] - self.spent[kind]):
            return day_room >= n
        return day_room - self._reserved_left() >= n

    def _minute_cap(self, kind, scale):
        """Backfill waits behind polling: it may start only while half the minute is still free. The
        chart someone has just opened goes ahead of them (the morning's download of 500 stocks keeps its half full for
        most of an hour), and leaves a tenth of the minute to polling."""
        w = self.win["min"]
        half = max(1, int(w.cap * scale * 0.5) + 1)
        if kind == "backfill":
            return half
        if kind in ("chart", "verify"):            # a scan's hits wait for "verify": after the chart you look at
            return max(half, int(w.cap * scale * (0.9 if kind == "chart" else 0.8)))
        return w.most(scale)

    def _long_cap(self, kind):
        """Bulk downloads leave a third of the half hour (or hour) to charts, prices and logins."""
        cap = self.win["long"].cap
        return max(1, int(cap * 0.7)) if kind == "backfill" else cap

    def take(self, kind="poll", n=1):
        now = self.clock()
        with self.lock:
            self._newday(now)
            sc = self.scale(now)
            if self.frozen() and kind not in ("close", "login"):
                return False
            if not self._day_ok(kind, n, now) or self.win["s"].room(now, sc) < n or self.win["min"].room(now, sc) < n:
                return False
            if self.win["min"].used(now) >= self._minute_cap(kind, sc):
                return False
            if "long" in self.win and self.win["long"].used(now) + n > self._long_cap(kind):
                return False
            for w in self.win.values():
                w.take(now, n)
            self.spent[kind] = self.spent.get(kind, 0) + n
            return True

    def wait(self, kind="poll", n=1):
        """Seconds until a request of this kind may go; infinity when today's allowance for it is gone."""
        now = self.clock()
        with self.lock:
            self._newday(now)
            if (self.frozen() and kind not in ("close", "login")) or not self._day_ok(kind, n, now):
                return math.inf
            sc = self.scale(now)
            return max(self.win["s"].wait(now, self.win["s"].most(sc)), self.win["min"].wait(now, self._minute_cap(kind, sc)),
                       self.win["long"].wait(now, self._long_cap(kind)) if "long" in self.win else 0.0)

    # kept on disk, so a restart does not hand the day's allowance out twice
    def state(self):
        now = self.clock()
        with self.lock:
            self._newday(now)
            return {"day": self.day, "plan": self.plan, "used": self.win["day"].used(now), "minute": list(self.win["min"].hits),
                    "spent": dict(self.spent), "e429": list(self.e429), "slow_until": self.slow_until,
                    "long": self.win["long"].used(now) if "long" in self.win else 0}

    def load(self, d):
        """Take over the counts of an earlier run today (or of this broker's other plan)."""
        now = self.clock()
        with self.lock:
            self._newday(now)
            if not isinstance(d, dict) or d.get("day") != self.day:
                return
            used = min(int(d.get("used") or 0), 2_000_000)
            w = self.win["day"]
            w.hits.extendleft([now] * max(0, used - w.used(now)))
            if "long" in self.win:
                x = self.win["long"]
                x.hits.extendleft([now] * max(0, min(int(d.get("long") or 0), x.cap) - x.used(now)))
            m = self.win["min"]
            m.hits = deque(sorted([float(t) for t in d.get("minute") or [] if now - 60 < float(t) <= now] + list(m.hits)))
            for k, v in (d.get("spent") or {}).items():
                self.spent[k] = max(self.spent.get(k, 0), int(v))
            # merge without losing two 429s that share a timestamp (Windows' clock ticks about every 15 ms)
            mine, theirs = Counter(self.e429), Counter(float(t) for t in d.get("e429") or [])
            self.e429 = sorted((mine | theirs).elements())
            self.slow_until = max(self.slow_until, float(d.get("slow_until") or 0))

    def on_429(self):
        now = self.clock()
        with self.lock:
            self._newday(now)
            self.e429.append(now)
            self.slow_until = now + 600
        save(force=True)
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

    def spare(self, n, polled, now_ist_seconds, every=120):
        """May something that is not the live prices take `n` requests? Only while enough of the day's allowance is left to go
        on asking for the `polled` stocks every two minutes until the close."""
        rounds = max(0, SESSION_END - now_ist_seconds) / every
        now = self.clock()
        with self.lock:
            self._newday(now)
            return self.win["day"].room(now) - self._reserved_left() - n >= math.ceil(polled / self.quote_batch) * rounds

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
STORE = {"path": None, "saved": 0.0, "d": {}}
SAVE_EVERY = 5.0


def get(broker, plan=None, log=None):
    """The budget of a broker on this plan. When the plan changes (FYERS Standard found to be Prime, say), the new one
    replaces the old one and takes over what was already used today."""
    key = (broker, plan)
    if key not in BUDGETS:
        old = for_broker(broker)
        b = Budget(broker, plan, log=log)
        b.load(old.state() if old is not None else STORE["d"].get(broker))
        for k in [k for k in BUDGETS if k[0] == broker]:
            BUDGETS.pop(k, None)
        BUDGETS[key] = b
    return BUDGETS[key]


def use_store(path):
    """Keep every broker's counts in this file from now on, and take over today's counts already in it."""
    STORE["path"] = path
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        STORE["d"] = d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        STORE["d"] = {}
    for b in list(BUDGETS.values()):
        b.load(STORE["d"].get(b.broker))


def save(force=False):
    if STORE["path"] is None or (not force and time.time() - STORE["saved"] < SAVE_EVERY):
        return
    STORE["saved"] = time.time()
    now = {b.broker: b.state() for b in list(BUDGETS.values())}
    used = {k: v for k, v in now.items() if v["used"] or v["e429"]}
    if not used and not STORE["d"]:
        return
    STORE["d"].update(used)
    try:
        tmp = STORE["path"].with_suffix(".tmp")
        tmp.write_text(json.dumps(STORE["d"]), encoding="utf-8")
        tmp.replace(STORE["path"])
    except OSError:
        pass


def for_broker(broker):
    for (b, _), v in list(BUDGETS.items()):
        if b == broker:
            return v
    return None
