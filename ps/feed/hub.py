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

SUSPECT_PCT = 0.5          # two live sources more than 0.5% apart: the candle is marked suspect
SILENT_FAILOVER_S = 5.0


class ConnHealth:
    def __init__(self, cid, broker):
        self.id, self.broker = cid, broker
        self.connected = False
        self.last_msg = 0.0
        self.reconnects = 0
        self.subscribed = 0
        self.ticks = 0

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
        if subscribed is not None:
            c.subscribed = subscribed
        if reconnect:
            c.reconnects += 1

    def heard(self, cid, broker):
        """Any message (a heartbeat too) on a connection."""
        c = self.conn(cid, broker)
        c.last_msg = self.clock()

    # ticks
    def on_tick(self, tick):
        now = self.clock()
        c = self.conn(tick.connection_id or tick.source, tick.source)
        c.last_msg, c.ticks = now, c.ticks + 1
        if tick.kind == "stream":
            c.connected = True
        with self.lock:
            per = self.by_source.setdefault(tick.symbol, {})
            per[tick.source] = tick
            others = [t for s, t in per.items() if s != tick.source and t.kind == "stream" and now - t.recv_ts < 10]
            cur = self.latest.get(tick.symbol)
            if cur is None or tick.recv_ts >= cur.recv_ts or (cur.kind == "poll" and tick.kind == "stream"):
                self.latest[tick.symbol] = tick
        for o in others:
            gap = abs(tick.ltp - o.ltp) / o.ltp * 100 if o.ltp else 0
            if gap > self.suspect_pct:
                why = f"{tick.source} {tick.ltp:g} vs {o.source} {o.ltp:g} ({gap:.2f}% apart)"
                self.candles.mark_suspect(tick.symbol, tick.ts, why)
                self.suspects.append((now, tick.symbol, why))
        if tick.kind == "stream":
            self.candles.add(tick, now=now)
        self.push.put(tick.symbol, tick)
        for fn in self.listeners:
            try:
                fn(tick)
            except Exception:
                pass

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
