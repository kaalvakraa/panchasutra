"""At most one update per symbol per second to the app: the latest value, coalesced."""
import threading
import time


class Coalescer:
    def __init__(self, every=1.0, clock=time.time):
        self.every, self.clock = every, clock
        self.latest, self.sent, self.dirty = {}, {}, set()
        self.lock = threading.Lock()
        self.version = 0
        self.stamp = {}            # symbol -> the version of its latest value (what changed since a given version)

    def put(self, sym, value):
        with self.lock:
            self.latest[sym] = value
            self.dirty.add(sym)
            self.version += 1
            self.stamp[sym] = self.version

    def changed_since(self, version, symbols):
        """Which of `symbols` have had a new value since `version` (cheap: no quote is built)."""
        st = self.stamp
        return [s for s in symbols if st.get(s, 0) > version]

    def drain(self, only=None):
        """The symbols with a new value whose last send was at least `every` seconds ago."""
        now = self.clock()
        out = {}
        with self.lock:
            for s in list(self.dirty):
                if only is not None and s not in only:
                    continue
                if now - self.sent.get(s, -1e9) >= self.every:
                    out[s] = self.latest[s]
                    self.sent[s] = now
                    self.dirty.discard(s)
        return out


class Subscriber:
    """One app connection's view: its own symbols and its own last-sent times."""

    def __init__(self, symbols, every=1.0, clock=time.time):
        self.symbols, self.every, self.clock = set(symbols), every, clock
        self.sent, self.seen = {}, {}

    def pick(self, latest):
        now = self.clock()
        out = {}
        for s in self.symbols:
            v = latest.get(s)
            if v is None or self.seen.get(s) is v:
                continue
            if now - self.sent.get(s, -1e9) >= self.every:
                out[s] = v
                self.sent[s] = now
                self.seen[s] = v
        return out
