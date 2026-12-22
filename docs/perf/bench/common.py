"""Shared set-up for the CPU benchmarks: offline sockets, holidays, and the repository on sys.path."""
import os
import socket
import sys

REPO = os.environ.get("PS_REPO", "/home/claude/work/cpu/dev-repo")
sys.path.insert(0, REPO)

_real_connect = socket.socket.connect
_real_cc = socket.create_connection
_real_gai = socket.getaddrinfo


def _local(h):
    h = h.decode() if isinstance(h, bytes) else h
    return h is None or h in ("localhost", "::1", "") or str(h).startswith("127.") or str(h).startswith("/")


def offline():
    """No internet: every non-local connection fails at once (the engine then retries on its own schedule)."""
    def connect(self, addr):
        host = addr[0] if isinstance(addr, tuple) else addr
        if _local(host):
            return _real_connect(self, addr)
        raise OSError("offline benchmark")

    def cc(address, *a, **k):
        if _local(address[0]):
            return _real_cc(address, *a, **k)
        raise OSError("offline benchmark")

    def gai(host, *a, **k):
        if _local(host):
            return _real_gai(host, *a, **k)
        raise socket.gaierror("offline benchmark")
    socket.socket.connect = connect
    socket.create_connection = cc
    socket.getaddrinfo = gai
    for k in list(os.environ):
        if k.lower() in ("http_proxy", "https_proxy", "all_proxy"):
            os.environ.pop(k)


def no_holidays():
    from sm import market as A
    from sx import market as B
    for m in (A, B):
        m._HOLI_MEM.update(days=set(), until=float("inf"))
