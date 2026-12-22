"""Fake market hours without LD_PRELOAD (libfaketime distorts the GIL's timed waits): shift time.time and the
modules' now_ist() by a fixed offset, in Python only."""
import time
from datetime import datetime

_real_time, _real_ns = time.time, time.time_ns


def shift(offset):
    time.time = lambda: _real_time() + offset
    time.time_ns = lambda: _real_ns() + int(offset * 1e9)
    from sm import market as A
    from sx import market as B
    for m in (A, B):
        m.now_ist = (lambda IST: (lambda: datetime.fromtimestamp(time.time(), IST)))(m.IST)
