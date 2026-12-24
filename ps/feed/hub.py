"""The feed hub: every tick from every broker connection comes here, as a normalised Tick.

It keeps the latest price per symbol (and per source, for the cross-check), builds candles, watches each
connection's health, decides failover, and hands the app at most one update per symbol per second."""
import statistics
import threading
import time
from collections import deque

from . import freshness as FR
from .candles import CandleBuilder
from .coalesce import Coalescer

SUSPECT_PCT = 0.5          # two live sources more than this many percent apart: the candle is marked suspect (a setting)
SAME_TIME_S = 2.0          # only prices from about the same moment are compared: a fast stock moves 0.5% in a few seconds
APART_TIMES, APART_WITHIN = 3, 60.0     # this many disagreements in this many seconds: the stock itself is in doubt
SILENT_FAILOVER_S = 5.0
WATERMARK_BEHIND = 0.5     # a stream's watermark trails its newest exchange time by this much (ticks arrive a little out of order)
WATERMARK_LIMIT = 60.0     # candles close at the latest this long after their time, however far behind the watermark is


SESSION = (9 * 3600 + 15 * 60, 15 * 3600 + 30 * 60)      # the market's hours, in seconds after midnight IST


class ConnHealth:
    def __init__(self, cid, broker):
        self.id, self.broker = cid, broker
        self.connected = False
        self.last_msg = 0.0
        self.reconnects = 0
        self.subscribed = 0
        self.ticks = 0
        self.watermark = 0.0           # the newest exchange time processed on this connection, minus half a second

    def healthy(self, now):
        return self.connected and now - self.last_msg <= FR.HEALTHY_S

    def as_dict(self, now):
        return {"id": self.id, "broker": self.broker, "connected": self.connected, "healthy": self.healthy(now),
                "last_msg_age": round(now - self.last_msg, 1) if self.last_msg else None, "reconnects": self.reconnects,
                "subscribed": self.subscribed, "ticks": self.ticks}


class FeedHub:
    def __init__(self, clock=time.time, log=None, suspect_pct=SUSPECT_PCT):
        self.clock, self.log = clock, log or (lambda *_: None)
        self.suspect_pct = suspect_pct
        self.latest = {}               # symbol -> Tick (newest by recv time, from any source)
        self.by_source = {}            # symbol -> {source: Tick}
        self.conns = {}
        self.candles = CandleBuilder(log=self.log)
        self.push = Coalescer()
        self.lat = deque(maxlen=4000)  # tick-received to drawn-on-screen delays (seconds), reported by the app
        self.lock = threading.Lock()
        self.suspects = deque(maxlen=200)
        self.listeners = []
        self._apart = {}               # symbol -> times its two sources disagreed lately
        self.on_suspect = None         # fn(symbol, why): its two live sources keep disagreeing
        self._lag = {}                 # minute -> the smallest delay seen between the exchange's time and this computer's

    # connections
    def conn(self, cid, broker):
        with self.lock:
            if cid not in self.conns:
                self.conns[cid] = ConnHealth(cid, broker)
            return self.conns[cid]

    def status(self, cid, broker, connected=None, subscribed=None, reconnect=False):
        c = self.conn(cid, broker)
        if connected is not None:
            c.connected = connected
            if connected:
                c.last_msg = self.clock()
            else:
                c.subscribed = 0
        if subscribed is not None:
            c.subscribed = subscribed
        if reconnect:
            c.reconnects += 1

    def heard(self, cid, broker):
        """Any message (a heartbeat too) on a connection."""
        c = self.conn(cid, broker)
        c.last_msg, c.connected = self.clock(), True

    # ticks
    def on_tick(self, tick):
        now = self.clock()
        c = None
        if tick.kind == "stream":          # a polled answer says nothing about the health of a stream connection
            c = self.conn(tick.connection_id or tick.source, tick.source)
            c.last_msg, c.ticks, c.connected = now, c.ticks + 1, True
            if tick.exchange_ts and tick.exchange_ts - WATERMARK_BEHIND > c.watermark:
                c.watermark = tick.exchange_ts - WATERMARK_BEHIND
            self._note_lag(tick)
        with self.lock:
            per = self.by_source.setdefault(tick.symbol, {})
            per[tick.source] = tick
            others = [t for s, t in per.items() if s != tick.source and t.kind == tick.kind == "stream" and abs(tick.ts - t.ts) <= SAME_TIME_S]
            cur = self.latest.get(tick.symbol)
            streamed = cur is not None and cur.kind == "stream" and tick.kind == "poll" and self._healthy(cur, now)
            if not streamed and (cur is None or tick.recv_ts >= cur.recv_ts or (cur.kind == "poll" and tick.kind == "stream")):
                self.latest[tick.symbol] = tick
        for o in others:
            gap = abs(tick.ltp - o.ltp) / o.ltp * 100 if o.ltp else 0
            if gap > self.suspect_pct:
                why = f"{tick.source} {tick.ltp:g} vs {o.source} {o.ltp:g} ({gap:.2f}% apart)"
                self.candles.mark_suspect(tick.symbol, tick.ts, why)
                self.suspects.append((now, tick.symbol, why))
                self._disagree(tick.symbol, why, now)
        if tick.kind == "stream":                       # judged on the feed's own clock, not on when this computer got to it
            wm = self.watermark()
            self.candles.add(tick, now=self.market_now() if wm is None else min(self.market_now(), wm + WATERMARK_BEHIND))
        self.push.put(tick.symbol, tick)
        for fn in self.listeners:
            try:
                fn(tick)
            except Exception:
                pass

    def _disagree(self, sym, why, now):
        times = [t for t in self._apart.get(sym, ()) if now - t <= APART_WITHIN] + [now]
        if len(times) >= APART_TIMES and self.on_suspect:
            times = []                     # said once; it has to happen again this often to be said again
            try:
                self.on_suspect(sym, why)
            except Exception:
                pass
        self._apart[sym] = times

    # the exchange's clock
    def _note_lag(self, tick):
        if tick.exchange_ts is None:
            return
        # only a trade of the session under way says anything about the clock: before the open and after the close brokers
        # send the last trade, hours old
        s, r = int(tick.exchange_ts + 19800), int(tick.recv_ts + 19800)
        if s // 86400 != r // 86400 or not (SESSION[0] <= s % 86400 < SESSION[1] and SESSION[0] <= r % 86400 < SESSION[1]):
            return
        m = int(tick.recv_ts) // 60
        d = tick.recv_ts - tick.exchange_ts
        if d < self._lag.get(m, float("inf")):
            self._lag[m] = d
            for k in [k for k in self._lag if k < m - 1]:
                self._lag.pop(k, None)

    def market_now(self):
        """The time at the exchange: this computer's clock, corrected by the quickest price of the last two minutes. A
        PC clock that is a minute fast or slow then closes no candle early and drops no price as late."""
        off = self.clock_off()
        return self.clock() - (off if abs(off) < 600 else 0.0)

    def clock_off(self):
        """How far this computer's clock is ahead of the exchange (seconds; negative: behind), by the quickest price of the
        last two minutes. A second or two is the prices' own way here."""
        now = int(self.clock()) // 60
        return min([v for k, v in list(self._lag.items()) if now - 3 <= k <= now + 3], default=0.0)

    def watermark(self):
        """The feed's own clock: the exchange time every healthy stream has reached (the slowest of them), or None when
        no stream is healthy or none sends exchange times. Candles close by it, so prices that this computer was too busy
        to process on time still land in their own minute."""
        now = self.clock()
        marks = [c.watermark for c in list(self.conns.values()) if c.watermark and c.healthy(now)]
        return min(marks) if marks else None

    def _healthy(self, tick, now):
        c = self.conns.get(tick.connection_id or tick.source)
        return bool(c and c.healthy(now))

    # health and failover
    def silent(self, market_open=True):
        """Connections that went quiet for more than 5 s while others keep ticking: move their symbols now."""
        if not market_open:
            return []
        now = self.clock()
        alive = [c for c in self.conns.values() if c.connected and now - c.last_msg <= SILENT_FAILOVER_S]
        if not alive:
            return []
        return [c.id for c in self.conns.values() if c.connected and now - c.last_msg > SILENT_FAILOVER_S]

    def ticked_frac(self, streamed, window=60.0):
        if not streamed:
            return 0.0
        now = self.clock()
        n = sum(1 for s in streamed if (t := self.latest.get(s)) is not None and t.kind == "stream" and now - t.recv_ts <= window)
        return n / len(streamed)

    def freshness(self, sym, market_open=True, streamed=None, frac=None):
        t = self.latest.get(sym)
        if t is None:
            return None
        healthy = True
        if t.kind == "stream":
            c = self.conns.get(t.connection_id or t.source)
            healthy = bool(c and c.healthy(self.clock()))
        if frac is None:
            frac = self.ticked_frac(streamed or [])
        return FR.tag(t.kind, t.exchange_ts, t.recv_ts, now=self.clock(), market_open=market_open, conn_healthy=healthy, ticked_frac=frac)

    # latency
    def report_latency(self, samples):
        for s in samples[:500]:
            try:
                v = float(s)
            except (TypeError, ValueError):
                continue
            if 0 <= v < 120:
                self.lat.append(v)

    def latency(self):
        xs = sorted(self.lat)
        if not xs:
            return {"n": 0}
        q = lambda p: xs[min(len(xs) - 1, int(p * (len(xs) - 1) + 0.5))]
        return {"n": len(xs), "p50": round(q(0.5), 3), "p95": round(q(0.95), 3), "mean": round(statistics.fmean(xs), 3)}

    def health(self):
        now = self.clock()
        return {"connections": [c.as_dict(now) for c in self.conns.values()], "latency": self.latency(),
                "candles": dict(self.candles.stats), "suspects": [{"t": t, "symbol": s, "why": w} for t, s, w in list(self.suspects)[-20:]]}


HUB = FeedHub()
