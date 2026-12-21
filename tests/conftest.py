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


def _note(h):
    BLOCKED.append(str(h))
    if os.environ.get("PS_NET_TRACE"):
        import traceback
        with open(os.environ["PS_NET_TRACE"], "a") as f:
            f.write(f"== {h} {os.environ.get('PYTEST_CURRENT_TEST')}\n")
            traceback.print_stack(file=f, limit=14)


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
    yield


def pytest_sessionfinish(session, exitstatus):
    # a test that swallowed the error still counts as touching the network
    if BLOCKED and exitstatus == 0:
        print(f"\nTests tried to reach the network: {sorted(set(BLOCKED))}")
        session.exitstatus = 1
