"""1-minute candles built from ticks, by the exchange's timestamp (never the PC clock), rolled up to 5m, 15m and 1h.

- Candles start at 09:15 IST; pre-open ticks (09:00-09:15) and ticks after 15:30 never form intraday candles.
- Volume is the change in the day's cumulative volume. A cumulative volume that goes down (after a reconnect or a
  reset at the broker) starts a new count: it never makes negative volume. A stock that two brokers stream is counted
  once (volume.py).
- A candle is finalised once the feed's own clock (the exchange time of the prices processed so far, the
  "watermark", see FeedHub.watermark) passes its end plus a 2-second grace. A tick is ignored only when its candle
  has already been finalised, never because it was processed late: a busy computer gives the same candles, later.
  Scans read finalised candles only.
- A first price whose minute the stream has already passed (the snapshot of an old trade a broker sends on
  subscribing) forms no candle.
- After a disconnect, missing minutes are filled from the broker's history and marked as backfilled.
- A candle is marked suspect when a tick in it disagreed with a second live source by more than a set amount."""
import threading
import time
from dataclasses import dataclass, field

from .volume import VolumeCounter

IST = 19800
OPEN_S = 9 * 3600 + 15 * 60
CLOSE_S = 15 * 3600 + 30 * 60
GRACE = 2.0


def ist_sec(ts):
    return int(ts + IST) % 86400


def minute_of(ts):
    return int(ts) // 60 * 60


@dataclass
class Candle:
    start: int
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    ticks: int = 0
    first_ts: float = 0.0
    last_ts: float = 0.0
    final: bool = False
    backfilled: bool = False
    suspect: str = ""
    sources: set = field(default_factory=set)

    def row(self):
        return [self.start, self.open, self.high, self.low, self.close, self.volume]


class CandleBuilder:
    def __init__(self, grace=GRACE, log=None, on_final=None):
        self.grace = grace
        self.log = log or (lambda *_: None)
        self.on_final = on_final
        self.open_c = {}       # symbol -> {minute: Candle} still open (within the grace)
        self.done = {}         # symbol -> {minute: Candle} finalised
        self.volume = VolumeCounter()
        self.last_ts = {}      # symbol -> newest tick time seen
        self.seen = {}         # symbol -> (ts, ltp, cum) of the last tick, to drop exact duplicates
        self.stats = {"ticks": 0, "dupes": 0, "late_folded": 0, "late_dropped": 0, "preopen": 0, "resets": 0, "out_of_order": 0}
        self.lock = threading.Lock()

    def in_session(self, ts):
        s = ist_sec(ts)
        return OPEN_S <= s < CLOSE_S

    def add(self, tick, now=None):
        """One normalised Tick. Returns 'new', 'dupe', 'late', 'dropped' or 'preopen'."""
        ts = tick.ts
        with self.lock:
            self.stats["ticks"] += 1
            sym = tick.symbol
            key = (ts, tick.ltp, tick.cum_volume)
            if self.seen.get(sym) == key:
                self.stats["dupes"] += 1
                return "dupe"
            self.seen[sym] = key
            if not self.in_session(ts):
                self.stats["preopen"] += 1
                return "preopen"
            m = minute_of(ts)
            # `now` is the feed's own clock (FeedHub passes its watermark), so a tick that a busy computer processed late
            # is still in time; only a first price whose minute the stream itself has long passed (a snapshot of an old
            # trade) forms no candle
            over = now is not None and m + 60 + self.grace < now and m not in self.open_c.get(sym, {})
            if over or m in self.done.get(sym, {}):
                self.stats["late_dropped"] += 1
                self.log(f"{sym}: a tick for {time.strftime('%H:%M', time.gmtime(m + IST))} came after that candle closed; ignored")
                return "dropped"
            older = ts < self.last_ts.get(sym, 0)
            dv = 0.0
            if tick.cum_volume is not None:
                if older:
                    self.stats["out_of_order"] += 1       # an older tick: its volume is already in the newer count
                else:
                    dv, reset = self.volume.add(sym, tick.source, tick.cum_volume)
                    if reset:
                        self.stats["resets"] += 1         # the count went down: a reset, never negative volume
                        self.log(f"{sym}: the day's volume went down (now {tick.cum_volume:.0f}); counting again from here")
            if not older:
                self.last_ts[sym] = ts
            cs = self.open_c.setdefault(sym, {})
            c = cs.get(m)
            if c is None:
                c = cs[m] = Candle(m, tick.ltp, tick.ltp, tick.ltp, tick.ltp, first_ts=ts, last_ts=ts)
            else:
                c.high = max(c.high, tick.ltp)
                c.low = min(c.low, tick.ltp)
                if ts >= c.last_ts:
                    c.close, c.last_ts = tick.ltp, ts
                elif ts < c.first_ts:
                    c.open, c.first_ts = tick.ltp, ts       # it came late, but it was the minute's first trade
            c.volume += dv
            c.ticks += 1
            if tick.source:
                c.sources.add(tick.source)
            late = now is not None and m + 60 <= now
            if late:
                self.stats["late_folded"] += 1
            return "late" if late else "new"

    def advance(self, now):
        """Finalise every candle whose end plus the grace has passed (`now`: exchange time or the clock)."""
        out = []
        with self.lock:
            for sym, cs in self.open_c.items():
                for m in sorted(cs):
                    if m + 60 + self.grace <= now:
                        c = cs.pop(m)
                        c.final = True
                        self.done.setdefault(sym, {})[m] = c
                        out.append((sym, c))
        if self.on_final:
            for sym, c in out:
                self.on_final(sym, c)
        return out

    def finalised(self, sym):
        with self.lock:
            return [self.done[sym][m] for m in sorted(self.done.get(sym, {}))]

    def current(self, sym):
        """Finalised candles plus the one still forming (for drawing a chart; scans never use this)."""
        with self.lock:
            d = dict(self.done.get(sym, {}))
            d.update(self.open_c.get(sym, {}))
            return [d[m] for m in sorted(d)]

    def missing(self, sym, upto):
        """Finalised-candle minutes missing between the first candle (or 09:15) and `upto`."""
        with self.lock:
            have = set(self.done.get(sym, {})) | set(self.open_c.get(sym, {}))
        day0 = int(upto + IST) // 86400 * 86400 - IST
        start = day0 + OPEN_S
        return [m for m in range(start, min(minute_of(upto), day0 + CLOSE_S), 60) if m not in have]

    def backfill(self, sym, rows, source=""):
        """[[epoch, o, h, l, c, v], ...] from a broker's history: fills only minutes we do not have, marked backfilled."""
        n = 0
        with self.lock:
            d = self.done.setdefault(sym, {})
            opn = self.open_c.get(sym, {})
            for r in rows:
                m = minute_of(r[0])
                if m in d or m in opn or not self.in_session(m):
                    continue
                d[m] = Candle(m, r[1], r[2], r[3], r[4], r[5] or 0.0, final=True, backfilled=True, sources={source} if source else set())
                n += 1
        return n

    def mark_suspect(self, sym, ts, reason):
        m = minute_of(ts)
        with self.lock:
            c = self.open_c.get(sym, {}).get(m) or self.done.get(sym, {}).get(m)
            if c is not None and not c.suspect:
                c.suspect = reason

    def rollup(self, sym, minutes, now=None):
        """Finalised 1-minute candles -> `minutes` candles anchored at 09:15. A bucket is complete when its last minute is
        final, when a later bucket has started, or when `now` is past its end: a stock need not trade in the last minute."""
        rows = self.finalised(sym)
        out, cur = [], None
        for c in rows:
            off = (ist_sec(c.start) - OPEN_S) // 60
            b = c.start - (off % minutes) * 60
            if cur is None or cur.start != b:
                if cur is not None:
                    cur.final = True
                    out.append(cur)
                cur = Candle(b, c.open, c.high, c.low, c.close, c.volume, final=False, backfilled=c.backfilled, suspect=c.suspect)
                cur.ticks = 1
            else:
                cur.high, cur.low, cur.close = max(cur.high, c.high), min(cur.low, c.low), c.close
                cur.volume += c.volume
                cur.backfilled = cur.backfilled or c.backfilled
                cur.suspect = cur.suspect or c.suspect
                cur.ticks += 1
            cur.final = c.start == b + (minutes - 1) * 60
        if cur is not None:
            close = (cur.start + IST) // 86400 * 86400 - IST + CLOSE_S          # the day's last bucket may be a short one
            cur.final = cur.final or (now is not None and min(cur.start + minutes * 60, close) + self.grace <= now)
            out.append(cur)
        return [c for c in out if c.final]

    def reset_day(self):
        with self.lock:
            self.open_c.clear(); self.done.clear(); self.volume.clear(); self.last_ts.clear(); self.seen.clear()
