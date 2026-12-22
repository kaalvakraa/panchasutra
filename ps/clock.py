"""Test-only switches for the CPU harness (python -m ps.perfbench): a shifted clock, no internet, and Angel One's
stream pointed at a local stand-in. Nothing here does anything unless PANCHASUTRA_TEST=1 is set, which the app
never sets.

    PANCHASUTRA_CLOCK_OFFSET  seconds added to the clock, so the engine lives in market hours at any time of day
    PANCHASUTRA_OFFLINE=1     every connection that is not to this computer fails at once
    PANCHASUTRA_SIM_WS        ws://127.0.0.1:<port>/ : Angel One's login and stream go to tools/sim_ws_server.py

The clock is shifted inside Python (time.time, time.time_ns and the market modules' now_ist), not with libfaketime,
which distorts the timed waits Python's lock uses and gave false results in the CPU review (docs/perf/README.md).
Interval timing (time.monotonic, time.perf_counter) is left alone.

Keep this module free of heavy imports: engine.py calls install() before anything loads numpy."""
import os
import re
import socket
import time
from datetime import datetime

TEST = os.environ.get("PANCHASUTRA_TEST") == "1"
_real_time, _real_ns = time.time, time.time_ns


def offset():
    if not TEST:
        return 0.0
    try:
        return float(os.environ.get("PANCHASUTRA_CLOCK_OFFSET") or 0)
    except ValueError:
        return 0.0


def wall():
    """The engine's idea of now: real time, plus the harness's offset in a test run."""
    return _real_time() + offset()


def sim_ws():
    """The local stand-in for Angel One's stream, in a test run only, and only on this computer."""
    url = os.environ.get("PANCHASUTRA_SIM_WS", "") if TEST else ""
    return url if re.fullmatch(r"ws://127\.0\.0\.1:\d{2,5}/?", url) else None


def _local(host):
    host = host.decode() if isinstance(host, bytes) else host
    return host in (None, "", "localhost", "::1") or str(host).startswith("127.")


def _offline():
    real_connect, real_cc, real_gai = socket.socket.connect, socket.create_connection, socket.getaddrinfo

    def connect(self, addr):
        if _local(addr[0] if isinstance(addr, tuple) else addr):
            return real_connect(self, addr)
        raise OSError("offline test run")

    def create_connection(address, *a, **k):
        if _local(address[0]):
            return real_cc(address, *a, **k)
        raise OSError("offline test run")

    def getaddrinfo(host, *a, **k):
        if _local(host):
            return real_gai(host, *a, **k)
        raise socket.gaierror("offline test run")
    socket.socket.connect, socket.create_connection, socket.getaddrinfo = connect, create_connection, getaddrinfo
    for k in list(os.environ):
        if k.lower() in ("http_proxy", "https_proxy", "all_proxy"):
            os.environ.pop(k)


def install():
    """Apply the switches above. Returns what was switched on (empty outside a test run)."""
    if not TEST:
        return []
    on = []
    off = offset()
    if off:
        time.time = lambda: _real_time() + off
        time.time_ns = lambda: _real_ns() + int(off * 1e9)
        from sm import market as A
        from sx import market as B
        for m in (A, B):
            m.now_ist = (lambda tz: (lambda: datetime.fromtimestamp(time.time(), tz)))(m.IST)
        on.append(f"clock {off:+.0f} s")
    if os.environ.get("PANCHASUTRA_OFFLINE") == "1":
        _offline()
        on.append("offline")
    if sim_ws():
        on.append("simulated Angel One stream")
    return on
