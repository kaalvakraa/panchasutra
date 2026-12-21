"""Traded volume from the day's cumulative count, when one or several brokers send the same stock.

Every broker sends its own copy of the exchange's running total. The copies arrive at slightly different moments and
can start from different points, so subtracting one broker's total from another's counts the same trades again. Here
each source gets its own offset onto one shared count: a trade adds volume the first time any source reports it, and
never again. A total that goes down (a reconnect, or a reset at the broker) starts that source again from here: it never
makes negative volume."""


class VolumeCounter:
    def __init__(self):
        self._s = {}          # symbol -> [counted so far, {source: (last total, offset)}]

    def add(self, sym, source, total):
        """One total from one source -> (new volume since the last one, whether the total went down)."""
        st = self._s.get(sym)
        if st is None:
            st = self._s[sym] = [0.0, {}]
        counted, src = st
        prev = src.get(source)
        if prev is None or total < prev[0]:
            src[source] = (total, total - counted)      # first seen, or restarted: in step with the others from here
            return 0.0, prev is not None
        src[source] = (total, prev[1])
        value = total - prev[1]
        if value <= counted:
            return 0.0, False                           # another source already reported these trades
        st[0] = value
        return value - counted, False

    def clear(self):
        self._s.clear()

    # saved with the day's candles, so a quick restart carries on counting
    def state(self):
        return {k: [v[0], dict(v[1])] for k, v in self._s.items()}

    def load(self, d):
        self._s = {k: [v[0], dict(v[1])] for k, v in (d or {}).items() if isinstance(v, list) and len(v) == 2}
