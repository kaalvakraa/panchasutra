import os
import sys
import tempfile
import pytest
from pathlib import Path

# keep test data out of the real data folder; must be set before market-lab's modules are imported
os.environ.setdefault("PANCHASUTRA_DATA", tempfile.mkdtemp(prefix="ps-test-"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


# Tests must not touch the network. Any connection to a non-local address fails the test that made it.
import socket as _socket

_real_connect = _socket.socket.connect


BLOCKED = []
STACKS = []


def _note(h):
    import traceback
    where = "".join(traceback.format_stack(limit=12)[:-2])
    BLOCKED.append(str(h))
    STACKS.append(f"== {h} during {os.environ.get('PYTEST_CURRENT_TEST')}\n{where}")
    if os.environ.get("PS_NET_TRACE"):
        with open(os.environ["PS_NET_TRACE"], "a") as f:
            f.write(STACKS[-1])


def _no_network(self, addr):
    host = addr[0] if isinstance(addr, tuple) else addr
    if isinstance(host, str) and (host.startswith("127.") or host in ("localhost", "::1") or host.startswith("/")):
        return _real_connect(self, addr)
    _note(host)
    raise RuntimeError(f"test tried to reach the network: {host}")


@pytest.fixture(autouse=True)
def _block_network(monkeypatch):
    for k in list(os.environ):
        if k.lower() in ("http_proxy", "https_proxy", "all_proxy"):
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(_socket.socket, "connect", _no_network)
    # the paper-trading loop asks for prices in the background; tests drive fills themselves
    from ps import paper as _paper
    monkeypatch.setattr(_paper, "_ensure_loop", lambda: None)
    # NSE's holiday list: known to be empty unless a test says otherwise (background threads asked NSE for it)
    from sm import market as _market
    monkeypatch.setattr(_market, "_HOLI_MEM", {"days": set(), "until": float("inf")})
    real_cc = _socket.create_connection

    def cc(address, *a, **k):
        h = address[0]
        if h in ("localhost", "::1") or str(h).startswith("127."):
            return real_cc(address, *a, **k)
        _note(h)
        raise RuntimeError(f"test tried to reach the network: {h}")
    monkeypatch.setattr(_socket, "create_connection", cc)
    real_gai = _socket.getaddrinfo

    def gai(host, *a, **k):
        h = host.decode() if isinstance(host, bytes) else host
        if h is None or h in ("localhost", "::1", "") or str(h).startswith("127."):
            return real_gai(host, *a, **k)
        _note(h)
        raise _socket.gaierror(f"test tried to reach the network: {h}")
    monkeypatch.setattr(_socket, "getaddrinfo", gai)
    yield


def pytest_sessionfinish(session, exitstatus):
    # a test that swallowed the error still counts as touching the network
    if BLOCKED and exitstatus == 0:
        print(f"\nTests tried to reach the network: {sorted(set(BLOCKED))}")
        print("\n".join(STACKS[:3]))
        session.exitstatus = 1
