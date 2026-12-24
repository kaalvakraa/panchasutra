"""NSE end-of-day prices through a connector: finding the tool, reading answers, split jumps, the refresh."""
import datetime as dt
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pandas as pd
import pytest

from lab import bars as B
from ps import connectors as C
from ps import nse as N

HIST = {"name": "get_equity_history", "description": "Daily OHLC history for an NSE equity. Dates as DD-MM-YYYY.",
        "inputSchema": {"type": "object", "required": ["symbol"], "properties": {
            "symbol": {"type": "string"}, "from_date": {"type": "string", "description": "DD-MM-YYYY"},
            "to_date": {"type": "string"}, "series": {"type": "string"}}}}
INDEX = {"name": "get_index_history", "description": "Index history", "inputSchema": {"type": "object", "properties": {"symbol": {"type": "string"}}}}
QUOTE = {"name": "get_quote", "description": "Quote", "inputSchema": {"type": "object", "properties": {"symbol": {"type": "string"}}}}
CALLS = []


def rows(sym):
    # 6 days; a 1:2 split before the 4th day (close 200 -> open 101)
    days = ["09-12-2026", "10-12-2026", "11-12-2026", "14-12-2026", "15-12-2026", "16-12-2026"]
    px = [196, 198, 200, 101, 102, 103]
    return [{"CH_TIMESTAMP": d, "CH_SYMBOL": sym, "CH_OPENING_PRICE": p - 1, "CH_TRADE_HIGH_PRICE": p + 2,
             "CH_TRADE_LOW_PRICE": p - 2, "CH_CLOSING_PRICE": p, "CH_TOT_TRADED_QTY": 1000} for d, p in zip(days, px)]


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        m = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if "id" not in m:
            self.send_response(202)
            self.end_headers()
            return
        if m["method"] == "initialize":
            res = {"protocolVersion": "2025-06-18", "serverInfo": {"name": "nse"}}
        elif m["method"] == "tools/list":
            res = {"tools": [QUOTE, INDEX, HIST]}
        else:
            a = m["params"]["arguments"]
            CALLS.append(a)
            if a["symbol"] == "BAD":
                res = {"content": [{"type": "text", "text": "No data for BAD"}], "isError": True}
            else:
                res = {"content": [{"type": "text", "text": json.dumps({"data": rows(a["symbol"])})}]}
        body = json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": res}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def nse_server():
    srv = HTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    C.FILE.unlink(missing_ok=True)
    CALLS.clear()
    yield f"http://127.0.0.1:{srv.server_port}/mcp"
    srv.shutdown()


def test_reads_structured_json_and_csv_answers():
    a = N.to_frame({"data": {"records": [{"date": "2026-12-15", "open": 10, "high": 11, "low": 9, "close": 10.5, "volume": 7}]}})
    assert a["close"].iloc[0] == 10.5 and a.index[0].hour == 9 and a.index[0].minute == 15
    b = N.to_frame({"text": "Here you go: [{\"TradDt\": \"15-Dec-2026\", \"OpnPric\": \"1,010\", \"HghPric\": 1020, \"LwPric\": 1000, \"ClsPric\": 1015, \"TtlTradgVol\": 5}]"})
    assert b["open"].iloc[0] == 1010 and b.index[0].date() == dt.date(2026, 12, 15)
    c = N.to_frame({"text": "Date,Open,High,Low,Close,Volume\n2026-12-14,1,2,0.5,1.5,100\n2026-12-15,1.5,2,1,1.8,90\n"})
    assert list(c["close"]) == [1.5, 1.8]
    assert N.to_frame({"text": "No data for this symbol"}) is None
    assert N.to_frame({"data": {"rows": [{"date": "2026-12-15", "price": 3}]}}) is None


def test_split_jump_is_adjusted_but_a_real_move_is_not():
    idx = pd.date_range("2026-12-01", periods=4, tz="Asia/Kolkata")
    df = pd.DataFrame({"open": [99, 100, 51, 52], "high": [101, 102, 53, 53], "low": [98, 99, 50, 51], "close": [100, 102, 52, 52], "volume": [10, 10, 20, 20]}, index=idx)
    a = N.adjust_splits(df)
    assert a["close"].tolist() == [50, 51, 52, 52] and a["volume"].tolist()[:2] == [20, 20]
    crash = df.copy()
    crash.loc[idx[2], "open"] = 60          # a 41% fall that is no usual split ratio
    assert N.adjust_splits(crash)["close"].tolist() == [100, 102, 52, 52]


def test_tool_scoring_prefers_equity_history():
    d = {t["name"]: N._score(t) for t in __import__("ps.mcp", fromlist=["x"]).describe_tools([HIST, INDEX, QUOTE])}
    assert d["get_equity_history"] > 5 and d["get_index_history"] < 5 and d["get_quote"] < 5
    tool = __import__("ps.mcp", fromlist=["x"]).describe_tools([HIST])[0]
    args = N.arguments(tool, "TCS", dt.date(2026, 11, 6), dt.date(2026, 12, 16))
    assert args == {"symbol": "TCS", "from_date": "06-11-2026", "to_date": "16-12-2026", "series": "EQ"}


def test_refresh_saves_bars_and_reports_misses(nse_server):
    assert not N.available()
    C.add("nse-test", nse_server)
    assert not N.available()                      # not tested yet, so its tools are unknown
    C.test("nse-test")
    assert N.pick_tool() is None                  # experimental: never used until the user picks a tool
    assert N.pick_tool(auto=True)[1]["name"] == "get_equity_history"
    C.set_eod_tool("nse-test", "get_equity_history")
    assert N.pick_tool()[1]["name"] == "get_equity_history"
    B.path("TCSX", "1d").unlink(missing_ok=True)
    # an older stored day from Yahoo (already split-adjusted) and a day NSE will replace
    old = pd.DataFrame({"open": [97.0, 1.0], "high": [99.0, 1.0], "low": [96.0, 1.0], "close": [98.0, 1.0], "volume": [2000.0, 1.0]},
                       index=pd.DatetimeIndex([pd.Timestamp("2026-12-08 09:15", tz="Asia/Kolkata"), pd.Timestamp("2026-12-16 09:15", tz="Asia/Kolkata")]))
    B.save("TCSX", "1d", old)
    failed = N.refresh(["TCSX", "BAD"], pause=0, workers=1, log=lambda *a: None, today=dt.date(2026, 12, 16))
    assert failed == ["BAD"] and N.STATE["ok"] == 1 and "BAD" in N.STATE["error"]
    assert CALLS[0]["from_date"] == "06-11-2026" and CALLS[0]["series"] == "EQ"
    d = B.load("TCSX", "1d")
    assert len(d) == 7 and d["close"].iloc[-1] == 103               # NSE replaced the 16th
    assert d["close"].iloc[1:4].tolist() == [98, 99, 100]            # NSE's pre-split days halved
    assert d["close"].iloc[0] == 98                                  # the stored Yahoo day was rescaled too
    C.set_eod_tool("nse-test", "get_quote")
    assert N.pick_tool()[1]["name"] == "get_quote"
    C.set_eod_tool()
    C.remove("nse-test")


def test_end_of_day_refresh_uses_yahoo_unless_an_nse_tool_is_picked(monkeypatch):
    """F2: the daily bars come from Yahoo by default; the experimental NSE connector only when the user picks a tool."""
    from ps import data as D
    calls = []
    monkeypatch.setattr(D, "fetch_many", lambda syms, plan, **k: calls.append((tuple(syms), tuple(plan))))
    monkeypatch.setattr(N, "pick_tool", lambda auto=False: None)
    D.refresh_eod({"cash": ["AAA", "BBB"], "fno": []}, log=lambda *a: None)
    assert (("AAA", "BBB"), (("1d", "1mo"),)) in calls
    calls.clear()
    monkeypatch.setattr(N, "pick_tool", lambda auto=False: ("nse", {"name": "t"}))
    monkeypatch.setattr(N, "refresh", lambda syms, log=None: ["BBB"])
    D.refresh_eod({"cash": ["AAA", "BBB"], "fno": []}, log=lambda *a: None)
    assert (("BBB",), (("1d", "1mo"),)) in calls             # Yahoo fills in only what NSE missed
