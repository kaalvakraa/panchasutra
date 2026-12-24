"""The stream pool: spreads the symbols across every connected broker's stream connections, by priority.

Priorities (1 is first):
 1 open paper trades and waiting paper orders   2 the open stock window   3 Top 10
 4 today's intraday hits                        5 rows visible in the current list   6 the rest of the universe

Each connection is filled to 95% of its cap, never more. With room to spare, priorities 1 to 3 stream on two
brokers at once (instant failover and a free cross-check of prices). A symbol moves (stream <-> poll, or to another
connection) at most once every 30 seconds, except when its connection fails."""
import time
from dataclasses import dataclass, field

FILL = 0.95
HYSTERESIS = 30.0
DOUBLE = (1, 2, 3)
NAMES = {"fyers": "FYERS", "angel": "Angel One", "upstox": "Upstox", "zerodha": "Zerodha", "dhan": "Dhan", "kotak": "Kotak Neo",
         "iifl": "IIFL Capital", "groww": "Groww", "fivepaisa": "5paisa", "mstock": "mStock", "shoonya": "Shoonya", "flattrade": "Flattrade", "paytm": "Paytm Money"}


@dataclass
class Conn:
    id: str                 # unique, for example "angel#1"
    broker: str
    cap: int                # the broker's cap for this connection (before the 95% fill)
    healthy: bool = True
    reserved: int = 0       # places the connection gives to symbols outside the pool (the indices)

    @property
    def room(self):
        return max(0, int(self.cap * FILL) - self.reserved)


@dataclass
class Plan:
    assign: dict = field(default_factory=dict)     # connection id -> set of symbols
    streamed: set = field(default_factory=set)
    doubled: set = field(default_factory=set)
    polled: list = field(default_factory=list)      # in priority order
    brokers: list = field(default_factory=list)

    def where(self, sym):
        return [c for c, s in self.assign.items() if sym in s]


class StreamPool:
    def __init__(self, clock=time.time, hysteresis=HYSTERESIS):
        self.clock, self.hysteresis = clock, hysteresis
        self.conns = {}
        self.prio = {}
        self.plan = Plan()
        self.moved = {}          # symbol -> time it last moved

    def set_connections(self, conns):
        self.conns = {c.id: c for c in conns}

    def mark(self, conn_id, healthy):
        if conn_id in self.conns:
            self.conns[conn_id].healthy = healthy

    def set_priorities(self, prio):
        """{symbol: 1..6}; a symbol in several groups keeps its best (lowest) number."""
        self.prio = dict(prio)

    def _order(self):
        return sorted(self.prio, key=lambda s: (self.prio[s], s))

    def rebalance(self):
        now = self.clock()
        live = [c for c in self.conns.values() if c.healthy and c.room > 0]
        old = self.plan
        assign = {c.id: set() for c in live}
        used = {c.id: 0 for c in live}
        order = self._order()
        placed = {}

        def put(sym, cid):
            assign[cid].add(sym)
            used[cid] += 1
            placed.setdefault(sym, []).append(cid)

        # 1. symbols that moved less than 30 s ago stay where they are (if their connection is still healthy)
        for sym in order:
            if now - self.moved.get(sym, -1e9) >= self.hysteresis:
                continue
            for cid in old.where(sym):
                if cid in assign and used[cid] < self.conns[cid].room:
                    put(sym, cid)
        # 2. everything else by priority: keep its old connection when it still has room, else the emptiest one
        for sym in order:
            if sym in placed:
                continue
            recent = now - self.moved.get(sym, -1e9) < self.hysteresis
            was_polled = sym not in old.streamed and bool(old.assign or old.polled)
            if recent and was_polled and sym in old.polled:
                continue                                  # moved to polling a moment ago: stays there for now
            prev = [c for c in old.where(sym) if c in assign and used[c] < self.conns[c].room]
            if prev:
                put(sym, prev[0])
                continue
            free = [c for c in live if used[c.id] < c.room]
            if free:
                put(sym, max(free, key=lambda c: c.room - used[c.id]).id)
        # 3. spare room: priorities 1-3 on a second broker (a different broker first, else another connection)
        for sym in order:
            if self.prio[sym] not in DOUBLE or sym not in placed or len(placed[sym]) > 1:
                continue
            first = self.conns[placed[sym][0]]
            free = [c for c in live if used[c.id] < c.room and c.id != first.id]
            if not free:
                continue
            other = [c for c in free if c.broker != first.broker] or free
            put(sym, max(other, key=lambda c: c.room - used[c.id]).id)
        streamed = set(placed)
        polled = [s for s in order if s not in streamed]
        for sym in order:
            before = (sym in old.streamed, tuple(sorted(old.where(sym))))
            after = (sym in streamed, tuple(sorted(placed.get(sym, ()))))
            if before != after and (old.assign or old.polled):
                self.moved[sym] = now
        brokers = sorted({self.conns[c].broker for c, s in assign.items() if s})
        self.plan = Plan(assign=assign, streamed=streamed, doubled={s for s, c in placed.items() if len(c) > 1},
                         polled=polled, brokers=brokers)
        return self.plan

    def capacity(self):
        return sum(c.room for c in self.conns.values() if c.healthy)

    def status_text(self, poll_every=None, live=None, brokers=None):
        """The status bar's line. `live`: the symbols that stream at this moment; without it, the ones planned to."""
        p = self.plan
        total = len(self.prio)
        n = len(p.streamed) if live is None else len(set(live) & set(self.prio))
        rest = total - n
        names = " + ".join(NAMES.get(b, b) for b in (p.brokers if brokers is None else brokers))
        tail = f" (every {poll_every} s)" if poll_every else ""
        if not n:
            return f"Polled {rest}{tail}" if rest else "No broker stream"
        if not rest:
            return f"Live {n}/{total} · {names}"
        return f"Live {n} · polled {rest}{tail} · {names}"

    def short_of_room(self):
        return bool(self.plan.polled)


def priorities(paper=(), window=(), top10=(), hits=(), visible=(), universe=()):
    out = {}
    for n, group in enumerate((paper, window, top10, hits, visible, universe), start=1):
        for s in group:
            if s and (s not in out or n < out[s]):
                out[s] = n
    return out
