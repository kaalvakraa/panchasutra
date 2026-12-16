"""Connectors: the MCP client against a small local server that answers like a real one (JSON or event stream)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from ps import connectors as C
from ps import mcp

TOOLS = [{"name": "get_history", "description": "Daily prices for a stock.", "annotations": {"readOnlyHint": True},
          "inputSchema": {"type": "object", "properties": {"symbol": {"type": "string", "description": "NSE symbol"},
                                                          "from": {"type": "string"}}, "required": ["symbol"]}},
         {"name": "get_quote", "description": "A delayed quote.", "inputSchema": {"type": "object", "properties": {}}}]


class Fake(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        m = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Fake.seen.append((m.get("method"), self.headers.get("Mcp-Session-Id"), self.headers.get("MCP-Protocol-Version")))
        if "id" not in m:
            self.send_response(202)
            self.end_headers()
            return
        meth = m["method"]
        if meth == "initialize":
            res = {"protocolVersion": "2025-03-26", "serverInfo": {"name": "fake-nse", "version": "1"}, "capabilities": {"tools": {}}}
        elif meth == "tools/list":
            cur = (m.get("params") or {}).get("cursor")
            res = {"tools": TOOLS[:1], "nextCursor": "p2"} if not cur else {"tools": TOOLS[1:]}
        elif meth == "tools/call":
            p = m["params"]
            if p["name"] == "boom":
                out = {"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32602, "message": "Unknown tool"}}
                return self._json(out)
            res = {"content": [{"type": "text", "text": f"{p['arguments'].get('symbol')} 2,950.10"}], "structuredContent": {"close": 2950.1}}
        else:
            res = {}
        msg = {"jsonrpc": "2.0", "id": m["id"], "result": res}
        if meth == "tools/list":            # answer this one as an event stream, with a stray notification first
            body = ('event: message\ndata: {"jsonrpc":"2.0","method":"notifications/message","params":{}}\n\n'
                    f"event: message\ndata: {json.dumps(msg)}\n\n").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self._json(msg, sid="sess-42" if meth == "initialize" else None)

    def _json(self, msg, sid=None):
        body = json.dumps(msg).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        if sid:
            self.send_header("Mcp-Session-Id", sid)
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def server():
    srv = HTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    Fake.seen.clear()
    yield f"http://127.0.0.1:{srv.server_port}/mcp"
    srv.shutdown()


def test_client_connects_lists_and_calls(server):
    cl = mcp.Client(server)
    assert cl.connect()["name"] == "fake-nse"
    tools = cl.tools()
    assert [t["name"] for t in tools] == ["get_history", "get_quote"]
    out = cl.call("get_history", {"symbol": "RELIANCE"})
    assert out["text"] == "RELIANCE 2,950.10" and out["data"] == {"close": 2950.1} and not out["is_error"]
    # the session id from initialize is sent back, and the agreed protocol version after it
    assert Fake.seen[0] == ("initialize", None, None)
    assert Fake.seen[1] == ("notifications/initialized", "sess-42", "2025-03-26")
    assert all(s[1] == "sess-42" for s in Fake.seen[1:])
    with pytest.raises(mcp.McpError, match="Unknown tool"):
        cl.call("boom")


def test_describe_tools():
    d = mcp.describe_tools(TOOLS)
    assert d[0]["read_only"] and d[0]["inputs"][0] == {"name": "symbol", "type": "string", "required": True, "description": "NSE symbol"}
    assert d[1]["inputs"] == []


def test_addresses_are_checked():
    assert mcp.check_url(" https://mcp.nseindia.in/cmmkt/mcp ") == "https://mcp.nseindia.in/cmmkt/mcp"
    for bad in ("http://example.com/mcp", "ftp://x", "file:///etc/passwd", "", "javascript:alert(1)"):
        with pytest.raises(ValueError):
            mcp.check_url(bad)


def test_connectors_add_test_call_remove(server):
    C.FILE.unlink(missing_ok=True)
    first = C.listing()
    assert {s["name"] for s in first["suggested"]} == {"nse-bhavcopy", "cm-market"}
    C.add("local", server)
    with pytest.raises(ValueError):
        C.add("local", server)
    with pytest.raises(ValueError):
        C.add("bad/name", server)
    t = C.test("local")
    assert t["ok"] and [x["name"] for x in t["tools"]] == ["get_history", "get_quote"] and t["server"]["name"] == "fake-nse"
    assert C.listing()["connectors"][0]["test"]["ok"]
    r = C.call("local", "get_history", {"symbol": "TCS"})
    assert r["ok"] and r["text"] == "TCS 2,950.10"
    assert C.call("local", "boom")["ok"] is False
    C.set_enabled("local", False)
    with pytest.raises(ValueError):
        C.call("local", "get_quote")
    C.add("nse-bhavcopy", C.SUGGESTED[0]["url"])
    assert [s["name"] for s in C.listing()["suggested"]] == ["cm-market"]
    C.remove("local")
    C.remove("nse-bhavcopy")
    assert C.listing()["connectors"] == []


def test_unreachable_server_is_reported():
    C.FILE.unlink(missing_ok=True)
    C.add("gone", "http://127.0.0.1:9/mcp")
    t = C.test("gone")
    assert not t["ok"] and "reach" in t["error"]
