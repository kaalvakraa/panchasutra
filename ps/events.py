"""The app's events channel (GET /api/ps/events, Server-Sent Events): the engine's status as it changes (no more
polling every 3 s) and things that happened (a scan finished, new intraday hits, a paper trade filled or closed).
The app keeps a slow poll only as a fallback for when this channel is down.

publish(kind, data) hands an event to every open channel; each channel keeps the last 200 it has not sent yet."""
import collections
import threading
import time

_SUBS = set()
_LOCK = threading.Lock()
RECENT = collections.deque(maxlen=50)       # the last events, for a channel that opens a moment after them


class Subscription:
    def __init__(self):
        self.q = collections.deque(maxlen=200)
        self.wake = threading.Event()

    def __enter__(self):
        with _LOCK:
            _SUBS.add(self)
        return self

    def __exit__(self, *exc):
        with _LOCK:
            _SUBS.discard(self)
        return False

    def take(self, timeout):
        """Wait up to `timeout` seconds for an event; return every waiting one."""
        if not self.q:
            self.wake.wait(timeout)
        self.wake.clear()
        out = []
        while self.q:
            out.append(self.q.popleft())
        return out


def publish(kind, data=None):
    ev = {"kind": kind, "t": time.time(), **(data or {})}
    RECENT.append(ev)
    with _LOCK:
        subs = list(_SUBS)
    for s in subs:
        s.q.append(ev)
        s.wake.set()
    return ev


def listeners():
    with _LOCK:
        return len(_SUBS)


def diff(old, new):
    """The top-level keys of `new` whose value differs from `old`."""
    return {k: v for k, v in new.items() if old.get(k) != v}
