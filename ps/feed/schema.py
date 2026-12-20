"""The one tick every broker adapter produces."""
from dataclasses import dataclass, field, asdict
import time


@dataclass(slots=True)
class Tick:
    symbol: str
    ltp: float
    exchange_ts: float | None = None   # the exchange's last-trade time (epoch seconds); None when the broker does not send it
    recv_ts: float = field(default_factory=time.time)
    cum_volume: float | None = None     # the day's traded volume so far
    last_qty: float | None = None
    bid: float | None = None
    ask: float | None = None
    open: float | None = None
    high: float | None = None
    low: float | None = None
    prev_close: float | None = None
    source: str = ""                    # broker id, for example "fyers"
    connection_id: str = ""            # which connection of that broker
    kind: str = "stream"               # "stream" or "poll"

    @property
    def ts(self):
        """The time the candle builder uses: the exchange's time when known, else when it reached us."""
        return self.exchange_ts if self.exchange_ts else self.recv_ts

    def as_dict(self):
        return asdict(self)


def from_hub(symbol, k, source, connection_id="", kind="stream", recv_ts=None):
    """lab/prices.py's tick dict (ltp, open, high, low, prev, vol, t, bid, ask, lq) -> Tick."""
    def f(name):
        v = k.get(name)
        try:
            return float(v) if v not in (None, "") else None
        except (TypeError, ValueError):
            return None
    ltp = f("ltp")
    if ltp is None or ltp <= 0:
        return None
    return Tick(symbol=symbol, ltp=ltp, exchange_ts=f("t"), recv_ts=recv_ts or time.time(), cum_volume=f("vol"),
                last_qty=f("lq"), bid=f("bid"), ask=f("ask"), open=f("open"), high=f("high"), low=f("low"),
                prev_close=f("prev"), source=source, connection_id=connection_id or source, kind=kind)
