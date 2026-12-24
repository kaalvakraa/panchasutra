"""A small client for remote MCP servers over "streamable HTTP" (JSON-RPC 2.0 by POST; the answer comes back as
plain JSON or as a short server-sent-events stream). Enough to connect, list a server's tools and call one.
No sign-in support: servers that need OAuth are out of scope for now."""
import itertools
import json
import urllib.error
import urllib.request
from urllib.parse import urlparse

PROTOCOL = "2025-06-18"
CLIENT = {"name": "panchasutra", "version": "0.2"}
MAX_BYTES = 8 * 1024 * 1024


class McpError(Exception):
    pass


def check_url(url):
    """https anywhere, or http on this computer only. Returns the cleaned address."""
    url = str(url or "").strip()
    p = urlparse(url)
    if p.scheme == "https" and p.hostname:
        return url
    if p.scheme == "http" and p.hostname in ("127.0.0.1", "localhost"):
        return url
    raise ValueError("The address must start with https:// (or http://127.0.0.1 for a server on this computer).")


def _messages(ctype, raw):
    """Every JSON-RPC message in a response body, whether plain JSON or an event stream."""
    text = raw.decode("utf-8", "replace")
    if "text/event-stream" in ctype:
        out, data = [], []
        for line in text.splitlines() + [""]:
            if line.startswith("data:"):
                data.append(line[5:].lstrip())
            elif line == "" and data:
                try:
                    out.append(json.loads("\n".join(data)))
                except ValueError:
                    pass
                data = []
        return out
    if not text.strip():
        return []
    m = json.loads(text)
    return m if isinstance(m, list) else [m]


class Client:
    def __init__(self, url, timeout=30, opener=None):
        self.url = check_url(url)
        self.timeout = timeout
        self.session = None
        self.server = {}
        self.protocol = PROTOCOL
        self._ids = itertools.count(1)
        self._open = opener or urllib.request.urlopen

    def _post(self, msg):
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
             "User-Agent": f"{CLIENT['name']}/{CLIENT['version']}"}
        if self.session:
            h["Mcp-Session-Id"] = self.session
        if msg.get("method") != "initialize":
            h["MCP-Protocol-Version"] = self.protocol
        req = urllib.request.Request(self.url, data=json.dumps(msg).encode(), headers=h, method="POST")
        try:
            with self._open(req, timeout=self.timeout) as r:
                sid = r.headers.get("Mcp-Session-Id")
                if sid:
                    self.session = sid
                return r.headers.get("Content-Type", ""), r.read(MAX_BYTES + 1)[:MAX_BYTES]
        except urllib.error.HTTPError as e:
            body = e.read(2000).decode("utf-8", "replace")
            if e.code in (401, 403):
                raise McpError(f"The server refused the connection ({e.code}). It may need a sign-in this app can't do yet.") from None
            raise McpError(f"The server answered {e.code}: {body[:200] or e.reason}") from None
        except urllib.error.URLError as e:
            raise McpError(f"Couldn't reach the server: {e.reason}") from None
        except OSError as e:                         # connected, then nothing more came
            raise McpError(f"The server stopped answering ({type(e).__name__}).") from None

    def request(self, method, params=None):
        mid = next(self._ids)
        msg = {"jsonrpc": "2.0", "id": mid, "method": method}
        if params is not None:
            msg["params"] = params
        ctype, raw = self._post(msg)
        for m in _messages(ctype, raw):
            if m.get("id") == mid:
                if "error" in m:
                    e = m["error"]
                    raise McpError(f"{e.get('message', 'error')} ({e.get('code')})")
                return m.get("result") or {}
        raise McpError("The server sent no answer to the request.")

    def notify(self, method, params=None):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self._post(msg)

    def connect(self):
        res = self.request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": CLIENT})
        self.protocol = res.get("protocolVersion") or PROTOCOL
        self.server = {"name": (res.get("serverInfo") or {}).get("name"), "version": (res.get("serverInfo") or {}).get("version"),
                       "protocol": self.protocol, "instructions": res.get("instructions")}
        self.notify("notifications/initialized")
        return self.server

    def tools(self, limit=500):
        out, cursor = [], None
        while len(out) < limit:
            res = self.request("tools/list", {"cursor": cursor} if cursor else {})
            out += res.get("tools") or []
            cursor = res.get("nextCursor")
            if not cursor:
                break
        return out[:limit]

    def call(self, name, arguments=None):
        res = self.request("tools/call", {"name": name, "arguments": arguments or {}})
        return {"is_error": bool(res.get("isError")), "text": "\n".join(c.get("text", "") for c in res.get("content") or [] if c.get("type") == "text"),
                "data": res.get("structuredContent"), "raw": res}


def describe_tools(tools):
    """Just what a person needs to see: name, what it does and its inputs."""
    out = []
    for t in tools:
        schema = t.get("inputSchema") or {}
        props = schema.get("properties") or {}
        need = set(schema.get("required") or [])
        out.append({"name": t.get("name"), "title": t.get("title") or (t.get("annotations") or {}).get("title"),
                    "description": (t.get("description") or "").strip()[:600],
                    "read_only": bool((t.get("annotations") or {}).get("readOnlyHint")),
                    "inputs": [{"name": k, "type": v.get("type") if isinstance(v, dict) else None, "required": k in need,
                                "description": (v.get("description") or "")[:200] if isinstance(v, dict) else ""} for k, v in props.items()]})
    return out
