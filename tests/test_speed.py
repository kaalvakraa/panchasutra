"""The faster code paths give the same numbers as the plain pandas ones they replaced."""
import json
import os
import time

import numpy as np
import pandas as pd
import pytest

import indicators_reference as R
from lab import bars as B
from ps import data as D
from ps import indicators as I
from sm import market as M

from helpers import walk


def _same(a, b, tol=1e-9):
    assert list(a.columns) == list(b.columns)
    for k in a.columns:
        x, y = a[k].to_numpy(float), b[k].to_numpy(float)
        assert (np.isnan(x) == np.isnan(y)).all(), k
        if (~np.isnan(y)).any():
            assert np.nanmax(np.abs(x - y) / np.maximum(1, np.abs(y))) <= tol, k


@pytest.mark.parametrize("seed", range(6))
def test_indicators_match_the_pandas_version(seed):
    d = walk(700, seed=seed)
    _same(I.build(d, False), R.build(d, False))
    m = walk(900, seed=seed + 50, intraday=True)
    m.iloc[100:103, m.columns.get_loc("volume")] = 0          # no trades for a few bars
    _same(I.build(m, True), R.build(m, True))
    short = walk(12, seed=seed)                                 # shorter than most look-backs
    _same(I.build(short, False), R.build(short, False))


def test_exponential_average_routine_matches_pandas():
    x = np.r_[np.nan, np.random.default_rng(1).normal(size=300)]
    for a, mp in ((1 / 14, 0), (2 / 90, 89), (0.2, 9)):
        assert np.allclose(I._ewm(x, a, mp), I._ewm_pandas(x, a, mp), equal_nan=True, rtol=0, atol=1e-12)


def _ref(df, rule, offset=None):
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    return df.resample(rule, label="left", closed="left", offset=offset).agg(agg).dropna(subset=["close"])


def test_resample_matches_pandas_with_gaps_and_offsets():
    m = walk(600, seed=3, intraday=True)
    for rule, off in (("15min", None), ("60min", "15min"), ("30min", None)):
        pd.testing.assert_frame_equal(D._resample(m, rule, off), _ref(m, rule, off), check_freq=False)
    idx = pd.date_range("2026-12-16 09:17", periods=200, freq="1min", tz=M.IST).delete([5, 6, 7, 50, 51, 120])
    x = pd.DataFrame(np.random.default_rng(2).random((len(idx), 5)) + 1, columns=["open", "high", "low", "close", "volume"], index=idx)
    pd.testing.assert_frame_equal(D._resample(x, "5min"), _ref(x, "5min"), check_freq=False)
    x.iloc[10, 0] = np.nan                                       # a missing price: pandas' own resample is used
    pd.testing.assert_frame_equal(D._resample(x, "5min"), _ref(x, "5min"), check_freq=False)


def test_stored_bars_are_read_again_only_when_the_file_changes():
    s = "CACHEX"
    B.path(s, "1d").unlink(missing_ok=True)
    D._BARS.clear()
    B.save(s, "1d", walk(50, seed=1))
    a = D._load(s, "1d")
    assert D._load(s, "1d") is a                                 # from memory
    time.sleep(0.01)
    B.save(s, "1d", walk(60, seed=2, start="2024-03-15"))      # more bars on disk
    b = D._load(s, "1d")
    assert b is not a and len(b) > len(a)
    os.utime(B.path(s, "1d"))
    B.path(s, "1d").unlink()
    assert D._load(s, "1d") is None


def test_downloads_reuse_one_https_connection_and_unzip_gzip(tmp_path, monkeypatch):
    """sm.market.get keeps one open HTTPS connection per thread and website, asks for gzip, follows the 429 rule."""
    import gzip
    import http.server
    import shutil
    import ssl
    import subprocess
    import threading
    import urllib.error
    import urllib.request
    if not shutil.which("openssl"):
        pytest.skip("openssl is not installed")
    key, crt = tmp_path / "k.pem", tmp_path / "c.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(crt),
                    "-days", "1", "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost"],
                   check=True, capture_output=True)
    seen = {"ports": set(), "gzip": 0}

    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def do_GET(self):
            seen["ports"].add(self.client_address[1])
            if self.path == "/busy":
                self.send_response(429)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            body = json.dumps({"path": self.path, "pad": "x" * 2000}).encode()
            if "gzip" in (self.headers.get("Accept-Encoding") or ""):
                seen["gzip"] += 1
                body = gzip.compress(body)
            self.send_response(200)
            if seen["gzip"]:
                self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    sctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    sctx.load_cert_chain(crt, key)
    srv.socket = sctx.wrap_socket(srv.socket, server_side=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    cctx = ssl.create_default_context(cafile=str(crt))
    monkeypatch.setattr(M, "_ssl_context", lambda: cctx)
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {})
    monkeypatch.delenv("PANCHASUTRA_PLAIN_HTTP", raising=False)
    base = f"https://localhost:{srv.server_address[1]}"
    try:
        for i in range(5):
            assert M.get_json(f"{base}/q{i}?a=1")["path"] == f"/q{i}?a=1"
        assert len(seen["ports"]) == 1 and seen["gzip"] == 5            # one connection, every answer gzipped
        with pytest.raises(urllib.error.HTTPError) as e:
            M.get(f"{base}/busy")
        assert "429" in str(e.value)
    finally:
        srv.shutdown()
        M._POOL.conns = {}


def test_a_429_pauses_every_download_thread(monkeypatch):
    import urllib.error
    gates = []

    def dl(sym, tf, rng):
        if len(gates) == 1:
            raise urllib.error.HTTPError("u", 429, "Too Many Requests", {}, None)
        return None

    monkeypatch.setattr(D, "_download", dl)
    monkeypatch.setattr(D, "_GATE", {"until": 0.0})
    monkeypatch.setattr(D, "_wait_gate", lambda: gates.append(D._GATE["until"]))
    assert D.fetch("AAA", "1d", "5d", log=lambda *a: None)
    assert gates[0] == 0.0 and gates[1] >= time.time() + 50          # the next ask, from any thread, waits about a minute
