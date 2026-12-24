"""ps/feed in the running engine: the push channel (Server-Sent Events), the live route, the stock window's chart on
the broker's history and ticks (Yahoo only as a labelled fallback), and the AI suggestion on the chart's feed."""
import json
import threading
import time
import urllib.request

import pandas as pd
import pytest

import app
from lab import prices as AN
from ps import paper as PAPER
from ps.feed import chartdata as CD
from ps.feed.hub import HUB
from ps.feed.schema import Tick


@pytest.fixture(scope="module")
def base():
    srv = app.Server(("127.0.0.1", 0), app.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def get(base, path):
    req = urllib.request.Request(base + path, headers={app.TOKEN_HEADER: app.TOKEN})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def test_live_route_answers_with_coverage_budgets_and_latency(base):
    d = get(base, "/api/ps/live")
    for k in ("text", "streamed", "polled", "budgets", "health", "push"):
        assert k in d
    assert "latency" in d["health"]


def test_push_channel_sends_a_snapshot_then_only_changes_at_most_once_a_second(base, monkeypatch):
    prices = {"TCS": 3500.0}
    monkeypatch.setattr(PAPER, "quotes", lambda syms: {s: {"ltp": prices[s], "src": "live", "t": time.time(), "recv": time.time(),
                                                         "chg_pct": 0.1} for s in syms if s in prices})
    monkeypatch.setattr(PAPER, "open_symbols", lambda: [])
    req = urllib.request.Request(base + "/api/ps/live/stream?symbols=TCS", headers={app.TOKEN_HEADER: app.TOKEN})
    r = urllib.request.urlopen(req, timeout=10)
    assert r.headers.get_content_type() == "text/event-stream"
    events, t0 = [], time.time()

    def reader():
        cur = {}
        for raw in r:
            line = raw.decode().strip()
            if line.startswith("event:"):
                cur["event"] = line[6:].strip()
            elif line.startswith("data:"):
                events.append((time.time(), cur.get("event"), json.loads(line[5:])))
                cur = {}
            if len(events) >= 3:
                return
    th = threading.Thread(target=reader, daemon=True)
    th.start()
    for p in (3501.0, 3502.0, 3503.0, 3504.0, 3505.0, 3506.0):
        time.sleep(0.3)
        prices["TCS"] = p
    th.join(timeout=6)
    r.close()
    assert events[0][1] == "snapshot" and events[0][2]["quotes"]["TCS"]["tag"] in ("live", "last_close")
    assert len(events) >= 3
    gaps = [b[0] - a[0] for a, b in zip(events[1:], events[2:])]
    assert all(g >= 0.9 for g in gaps)                  # coalesced: one update a second at most
    assert time.time() - t0 < 8


def test_push_channel_needs_the_key(base):
    req = urllib.request.Request(base + "/api/ps/live/stream?symbols=TCS")
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req, timeout=5)
    assert e.value.code == 403


def test_latency_reports_reach_health(base):
    body = json.dumps({"samples": [0.2, 0.3, 0.4], "mode": "push"}).encode()
    req = urllib.request.Request(base + "/api/ps/live/latency", data=body, headers={app.TOKEN_HEADER: app.TOKEN, "X-Requested-With": "marketlab",
                                                                                   "Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=5).read()
    assert get(base, "/api/ps/live")["health"]["latency"]["n"] >= 3


class FakeBroker:
    id, name = "fyers", "FYERS"
    history_tfs = ("1m", "5m", "60m", "1d")
    history_span = {"1m": 100, "5m": 100, "60m": 100, "1d": 366}


def test_stock_window_chart_uses_broker_history_and_live_ticks(monkeypatch, tmp_path):
    monkeypatch.setattr(CD, "DB", tmp_path / "chart.db")
    monkeypatch.setattr(CD, "_LAST", {})
    monkeypatch.setattr(AN, "enabled", lambda: True)
    monkeypatch.setattr(AN, "history_broker", lambda: FakeBroker())
    monkeypatch.setitem(AN.STATUS, "state", "live")
    now = time.time()
    day0 = int((now + 19800) // 86400 * 86400 - 19800)
    hist = [[day0 - 86400 + 9 * 3600 + 15 * 60 + i * 300, 100 + i, 101 + i, 99 + i, 100.5 + i, 1000] for i in range(75)]
    calls = []

    def fetch(sym, tf, a, b):
        calls.append((sym, tf))
        return [r for r in hist if a <= r[0] <= b]
    t = day0 + 9 * 3600 + 15 * 60 + 30
    monkeypatch.setattr(HUB.candles, "current", lambda sym: [type("C", (), dict(start=t // 60 * 60, open=200, high=201, low=199, close=200.5, volume=50))()])
    monkeypatch.setitem(AN.HUB, "TCS", {"ltp": 200.5, "src": "stream", "t": now - 1, "rt": now - 0.5})
    df, src = CD.candles("TCS", "5m", now=now, fetch=fetch)
    assert src["broker"] == "fyers" and src["every"] == 1 and src["history"] == "FYERS"
    assert float(df["close"].iloc[-1]) == 200.5                       # today's candle from the ticks
    assert len(df) == 76 and calls == [("TCS", "5m")]
    df2, _ = CD.candles("TCS", "5m", now=now + 10, fetch=fetch)        # cached: not asked again inside the refetch window
    assert calls == [("TCS", "5m")] and len(df2) == 76
    df15, _ = CD.candles("TCS", "15m", now=now, fetch=fetch)          # built from the 5-minute history
    assert len(df15) >= 25


def test_stock_window_falls_back_to_yahoo_with_a_delayed_label(monkeypatch):
    monkeypatch.setattr(AN, "enabled", lambda: False)
    idx = pd.date_range("2026-12-18 03:45", periods=40, freq="5min", tz="UTC")
    fake = pd.DataFrame({"open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 10}, index=idx)
    df, src = CD.candles("TCS", "5m", yahoo=lambda y, tf: (fake, {}))
    assert src == {"tag": "delayed", "label": "Delayed · Yahoo · ~15 min", "broker": None, "every": 30, "history": "Yahoo"}


def test_ai_suggestion_on_a_delayed_feed_hides_its_entry(monkeypatch):
    from ps import ai_intraday as AI
    idx = pd.date_range("2026-12-18 03:45", periods=40, freq="5min", tz="UTC")
    fake = pd.DataFrame({"open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 10}, index=idx)
    monkeypatch.setattr(CD, "candles", lambda sym, tf: (fake, {"tag": "delayed", "label": "Delayed · Yahoo · ~15 min"}))
    monkeypatch.setattr(AI, "trades_for", lambda sym, df=None: {"state": {"state": "SIGNAL", "p_in": 1.5, "stop": 1.0, "target": 2.0, "side": 1}})
    out = app.ai_on_chart_feed("TCS")
    st = out["state"]
    assert st["delayed"] and "p_in" not in st and "stop" not in st and "target" not in st
    assert out["feed"]["tag"] == "delayed"


def test_check_connection_reads_health_and_spends_no_request(monkeypatch):
    from ps.feed import runtime as RT
    monkeypatch.setattr(RT, "login_state", lambda bid, now=None: {"logged_in": True})
    monkeypatch.setattr(RT.HUB, "health", lambda: {"connections": [
        {"broker": "fyers", "healthy": True, "last_msg_age": 0.8, "subscribed": 95, "connected": True}]})
    r = RT.check("fyers")
    assert r["ok"] and "95 stocks" in r["text"] and "0.8 s ago" in r["text"]
    monkeypatch.setattr(RT.HUB, "health", lambda: {"connections": [
        {"broker": "fyers", "healthy": False, "last_msg_age": 42, "subscribed": 95, "connected": True}]})
    assert "silent for 42 s" in RT.check("fyers")["text"]
    monkeypatch.setattr(RT, "login_state", lambda bid, now=None: {"logged_in": False})
    assert RT.check("fyers")["ok"] is False
