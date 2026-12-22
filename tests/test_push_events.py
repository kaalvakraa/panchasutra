"""v0.3 part 1, step 3: changes, not state. The push channel prices only the symbols that ticked (with a broker),
the status arrives on an events channel as it changes, and Market Lab's stream sends only what the page shows."""
import json
import threading
import time
import urllib.request

import pytest

import app
from ps import events as EV
from ps import paper as PAPER
from ps.feed.coalesce import Coalescer
from ps.feed.hub import HUB


@pytest.fixture(scope="module")
def base():
    srv = app.Server(("127.0.0.1", 0), app.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def sse(base, path, n, timeout=8.0):
    """The first `n` messages of an event stream: [(event, data)]."""
    req = urllib.request.Request(base + path, headers={app.TOKEN_HEADER: app.TOKEN})
    r = urllib.request.urlopen(req, timeout=10)
    out, cur, t0 = [], {}, time.time()
    for raw in r:
        line = raw.decode().strip()
        if line.startswith("event:"):
            cur["event"] = line[6:].strip()
        elif line.startswith("data:"):
            out.append((cur.get("event"), json.loads(line[5:])))
            cur = {}
        if len(out) >= n or time.time() - t0 > timeout:
            break
    r.close()
    return out


def test_the_coalescer_says_what_changed_since_a_version():
    c = Coalescer()
    c.put("A", 1)
    v = c.version
    c.put("B", 2)
    c.put("A", 3)
    assert sorted(c.changed_since(v, ["A", "B", "C"])) == ["A", "B"] and c.changed_since(c.version, ["A", "B"]) == []


def test_with_a_broker_only_the_symbols_that_ticked_are_priced(base, monkeypatch):
    asked = []

    class Broker:
        def enabled(self):
            return True
    monkeypatch.setattr(PAPER, "_an", lambda: Broker())
    monkeypatch.setattr(PAPER, "open_symbols", lambda: [])
    monkeypatch.setattr(app, "LABEL_EVERY", 60.0)
    syms = [f"S{i}" for i in range(50)]
    prices = {s: 100.0 for s in syms}
    monkeypatch.setattr(PAPER, "quotes", lambda ss: asked.append(list(ss)) or {s: {"ltp": prices[s], "src": "live", "t": time.time(), "recv": time.time()} for s in ss})
    got = []
    th = threading.Thread(target=lambda: got.extend(sse(base, "/api/ps/live/stream?symbols=" + ",".join(syms), 3, 6)), daemon=True)
    th.start()
    time.sleep(0.3)
    for k in range(4):
        prices["S7"] = 101.0 + k
        HUB.push.put("S7", object())                         # a tick for S7 only
        time.sleep(0.6)
    th.join(8)
    assert got and got[0][0] == "snapshot" and len(got[0][1]["quotes"]) == 50
    later = [a for a in asked[1:] if a]
    assert later and all(a == ["S7"] for a in later)        # 1 symbol priced per pass, not 50
    assert any("S7" in d["quotes"] for e, d in got[1:])


def test_the_events_channel_sends_the_status_then_events(base, monkeypatch):
    from ps import api as PSAPI
    st = {"running": {"intraday": False}, "next_intraday": "10:20"}
    monkeypatch.setattr(PSAPI, "status", lambda: dict(st))
    got = []
    th = threading.Thread(target=lambda: got.extend(sse(base, "/api/ps/events", 3, 8)), daemon=True)
    th.start()
    time.sleep(0.5)
    EV.publish("scan_done", {"scan": "intraday", "id": 7, "hits": 3, "new": 1})
    st["next_intraday"] = "10:25"                            # a change in the status: sent on its own, within 2 s
    th.join(9)
    kinds = [e for e, _ in got]
    assert kinds[0] == "status" and got[0][1]["full"] is True and got[0][1]["next_intraday"] == "10:20"
    assert "scan_done" in kinds
    diffs = [d for e, d in got[1:] if e == "status"]
    assert diffs and diffs[0] == {"next_intraday": "10:25"}


def test_status_differences_and_publishing_without_listeners():
    assert EV.diff({"a": 1, "b": 2}, {"a": 1, "b": 3, "c": 4}) == {"b": 3, "c": 4}
    ev = EV.publish("paper", {"what": "filled"})
    assert ev["kind"] == "paper" and EV.RECENT[-1] is ev


def test_market_labs_stream_sends_only_the_symbols_the_page_shows(base, monkeypatch):
    from lab import prices as AN
    snaps = iter([{"TCS": {"ltp": 1, "seq": 1}, "INFY": {"ltp": 2, "seq": 2}, "NIFTY": {"ltp": 3, "seq": 3}}])
    monkeypatch.setattr(AN, "snapshot", lambda seq: next(snaps, {}))
    got = sse(base, "/api/rt/stream?symbols=TCS,NIFTY", 1, 5)
    assert got and sorted(got[0][1]) == ["NIFTY", "TCS"]
