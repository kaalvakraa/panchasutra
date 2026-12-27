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

# NSE's holiday list comes from its website and is asked for only on weekdays, so without this the suite passed at the
# weekend and failed on Monday. Here the list is already in memory, with no holidays, for the whole run (background
# threads too). Tests about holidays set their own.
from sm import market as _sm_market
from sx import market as _sx_market
for _mod in (_sm_market, _sx_market):
    _mod._HOLI_MEM.update(days=set(), until=float("inf"))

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
    # STOCKS IN RADAR runs your scripts on every stock in the background after a save; tests run it themselves
    from ps import radar as _radar
    monkeypatch.setattr(_radar, "_start", lambda: None)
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


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node, error):
    BLOCKED.extend(getattr(node, "workeroutput", {}).get("blocked", []))       # tests run side by side (pytest-xdist): each process has its own list


def pytest_sessionfinish(session, exitstatus):
    # a test that swallowed the error still counts as touching the network
    if hasattr(session.config, "workeroutput"):
        session.config.workeroutput["blocked"] = list(BLOCKED)
        return
    if BLOCKED:
        print(f"\nTests tried to reach the network: {sorted(set(BLOCKED))}")
        print("\n".join(STACKS[:3]))
        session.exitstatus = 1


@pytest.fixture(autouse=True)
def _own_change_log(tmp_path, monkeypatch):
    """Each test has a change log of its own: a new script's number goes past every one the log knows, so a log shared
    between tests would make the numbers depend on which tests ran before."""
    from ps import changelog
    monkeypatch.setattr(changelog, "LOG", tmp_path / "own_changes.jsonl")
