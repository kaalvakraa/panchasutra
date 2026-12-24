"""The CPU harness (ps/perfbench.py, ps/clock.py, tools/sim_ws_server.py): its switches stay off in the app, the
simulated stream speaks Angel One's format, and its summaries add up. Loopback only, no internet."""
import json
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ps import clock, perfbench as PB

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import sim_ws_server as SIM  # noqa: E402


def test_the_switches_do_nothing_outside_a_test_run(monkeypatch):
    monkeypatch.setattr(clock, "TEST", False)
    monkeypatch.setenv("PANCHASUTRA_CLOCK_OFFSET", "3600")
    monkeypatch.setenv("PANCHASUTRA_SIM_WS", "ws://127.0.0.1:9999/")
    assert clock.install() == [] and clock.offset() == 0.0 and clock.sim_ws() is None
    assert abs(clock.wall() - time.time()) < 1


@pytest.mark.parametrize("url,ok", [("ws://127.0.0.1:18001/", True), ("ws://127.0.0.1:18001", True), ("wss://127.0.0.1:18001/", False),
                                    ("ws://10.0.0.2:18001/", False), ("ws://127.0.0.1.evil.com:80/", False), ("ws://localhost:80/", False)])
def test_the_simulated_stream_is_only_ever_on_this_computer(monkeypatch, url, ok):
    monkeypatch.setattr(clock, "TEST", True)
    monkeypatch.setenv("PANCHASUTRA_SIM_WS", url)
    assert (clock.sim_ws() == url) is ok


def test_angel_one_goes_to_the_simulated_stream_in_a_test_run_only(monkeypatch):
    from lab import brokers as B
    ang = B.ALL["angel"]
    monkeypatch.setattr(clock, "TEST", True)
    monkeypatch.setenv("PANCHASUTRA_SIM_WS", "ws://127.0.0.1:18001/")
    assert ang.login({}) == {"jwt": "sim", "feed": "sim"}
    assert ang.ws({}, {}) == ("ws://127.0.0.1:18001/", [])
    monkeypatch.setattr(clock, "TEST", False)
    assert ang.ws({"api_key": "k", "client_code": "c"}, {"jwt": "j", "feed": "f"})[0].startswith("wss://smartapisocket.angelone.in")


def test_the_simulated_packets_are_angel_ones_format():
    from lab import brokers as B
    m = SIM.Market(3, offset=100.0)
    t = 1_798_000_000.0
    got = B.ALL["angel"].parse(m.packet(2, now=t))
    assert len(got) == 1
    tok, q = got[0]
    assert tok == "100002" and abs(q["ltp"] - m.price[2]) < 0.01 and q["t"] == pytest.approx(t + 100) and q["vol"] == m.volume[2]


def test_the_schedule_does_not_depend_on_when_it_is_read():
    a, b = SIM.Market(50), SIM.Market(50)
    pa = [a.due(0.02, 1000 + k * 0.02) for k in range(200)]
    pb = [b.due(0.02, 1000 + k * 0.02) for k in range(200)]
    assert pa == pb and sum(map(len, pa)) > 100


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def test_the_simulated_stream_serves_a_websocket_client():
    import websocket
    port = free_port()
    p = subprocess.Popen([sys.executable, str(ROOT / "tools" / "sim_ws_server.py"), "--port", str(port), "--stocks", "20"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        ws = None
        for _ in range(50):
            try:
                ws = websocket.create_connection(f"ws://127.0.0.1:{port}/", timeout=5)
                break
            except OSError:
                time.sleep(0.1)
        assert ws is not None
        ws.send(json.dumps({"action": 1}))
        msg = ws.recv()
        assert isinstance(msg, bytes) and len(msg) == 123 and msg[0] == 2
        ws.close()
    finally:
        p.kill()
        p.wait(5)


def test_comparing_two_runs_counts_identical_minutes(tmp_path):
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps({"candles": {"12:00": "x", "12:01": "a", "12:02": "b", "12:03": "c", "12:04": "y"}}))
    b.write_text(json.dumps({"candles": {"12:01": "a", "12:02": "B", "12:03": "c", "12:04": "z", "12:05": "w"}}))
    r = PB.compare(a, b)
    assert r == {"minutes": 2, "identical": 1, "different": ["12:02"]}


def test_the_summary_reads_a_run():
    r = {"scenario": "steady", "machine": {"cpu": "Test CPU", "logical": 8, "physical": 4, "ram_gb": 16, "ci": False, "python": "3.12"},
         "engine": {"mean": 0.1, "median": 0.08, "p95": 0.3, "max_5s": 0.4}, "ticks_per_s": 950,
         "push": {"msgs_per_s": 4, "kb_per_s": 20, "delay_recv_p50": 0.3, "delay_recv_p95": 0.8, "prices": 100},
         "scans": [{"kind": "intraday", "started": "15:00:03", "took_s": 6.5, "done_after_mark_s": 9.5}],
         "compete": {"ops_per_s": 950}, "compete_alone": {"ops_per_s": 1000}}
    md = PB.markdown([r])
    assert "Test CPU" in md and "| steady | 0.1 |" in md and "intraday 15:00:03: 6.5 s · +9.5 s" in md and "kept 95%" in md


def test_percentiles():
    assert PB.pct([], 50) is None and PB.pct([3, 1, 2], 50) == 2 and PB.pct(list(range(101)), 95) == 95
