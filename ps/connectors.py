"""Connectors: remote MCP servers the person adds by name and address (for example NSE's two data servers).
Saved in data/ps/connectors.json. Testing one connects, lists its tools and keeps that list, so the app can show
what each server offers before anything relies on it."""
import json
import re
import threading
import time

from sm import market as M

from . import mcp

FILE = M.DATA / "ps" / "connectors.json"
_LOCK = threading.Lock()

SUGGESTED = [
    {"name": "nse-bhavcopy", "url": "https://mcp.nseindia.in/bhavcopy/cm/mcp",
     "about": "NSE end-of-day prices (bhavcopy) for listed equities. NSE says the data is for information and learning, not for real-time trading or commercial products."},
    {"name": "cm-market", "url": "https://mcp.nseindia.in/cmmkt/mcp",
     "about": "NSE cash-market data: quotes delayed 1 to 3 minutes, index history, movers, breadth and corporate actions."},
]


def _load():
    try:
        d = json.loads(FILE.read_text())
        return d if isinstance(d.get("connectors"), list) else {"connectors": []}
    except Exception:
        return {"connectors": []}


def _save(d):
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1))
    tmp.replace(FILE)


def _find(d, name):
    return next((c for c in d["connectors"] if c["name"] == name), None)


def _clean_name(name):
    name = str(name or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,39}", name):
        raise ValueError("Give the connector a name of up to 40 letters, digits, spaces, dots, dashes or underscores.")
    return name


def listing():
    d = _load()
    have = {c["url"] for c in d["connectors"]}
    return {"connectors": d["connectors"], "suggested": [s for s in SUGGESTED if s["url"] not in have], "eod_tool": d.get("eod_tool")}


def add(name, url):
    name, url = _clean_name(name), mcp.check_url(url)
    with _LOCK:
        d = _load()
        if _find(d, name):
            raise ValueError(f"A connector called {name} already exists.")
        if len(d["connectors"]) >= 20:
            raise ValueError("You can add up to 20 connectors.")
        d["connectors"].append({"name": name, "url": url, "added": time.time(), "enabled": True, "test": None})
        _save(d)
    return listing()


def remove(name):
    with _LOCK:
        d = _load()
        d["connectors"] = [c for c in d["connectors"] if c["name"] != name]
        if (d.get("eod_tool") or {}).get("connector") == name:
            d.pop("eod_tool")
        _save(d)
    return listing()


def set_enabled(name, on):
    with _LOCK:
        d = _load()
        c = _find(d, name)
        if not c:
            raise ValueError(f"No connector called {name}.")
        c["enabled"] = bool(on)
        _save(d)
    return listing()


def set_eod_tool(connector=None, tool=None):
    """Which connector tool gives daily prices; nothing means pick it automatically."""
    with _LOCK:
        d = _load()
        if connector and tool:
            if not _find(d, connector):
                raise ValueError(f"No connector called {connector}.")
            d["eod_tool"] = {"connector": connector, "tool": str(tool)}
        else:
            d.pop("eod_tool", None)
        _save(d)
    return listing()


def client(name, opener=None):
    c = _find(_load(), name)
    if not c:
        raise ValueError(f"No connector called {name}.")
    if not c.get("enabled", True):
        raise ValueError(f"{name} is switched off.")
    cl = mcp.Client(c["url"], opener=opener)
    cl.connect()
    return cl


def test(name, opener=None):
    """Connect, list the tools and remember the result (good or bad)."""
    t = {"when": time.time()}
    try:
        cl = client(name, opener)
        tools = mcp.describe_tools(cl.tools())
        t.update(ok=True, server=cl.server, tools=tools)
    except (mcp.McpError, ValueError, OSError) as e:
        t.update(ok=False, error=str(e)[:300])
    with _LOCK:
        d = _load()
        c = _find(d, name)
        if c:
            c["test"] = t
            _save(d)
    return t


def call(name, tool, arguments=None, opener=None):
    if not isinstance(arguments, (dict, type(None))):
        raise ValueError("Tool inputs must be an object of names and values.")
    cl = client(name, opener)
    try:
        out = cl.call(str(tool), arguments or {})
    except mcp.McpError as e:
        return {"ok": False, "error": str(e)[:300]}
    out.pop("raw", None)
    if len(out["text"]) > 20000:
        out["text"] = out["text"][:20000] + "\n…(cut)"
    return {"ok": not out["is_error"], **out}


def get(path, q):
    if path == "/api/ps/connectors":
        from . import nse
        pt = nse.pick_tool()
        return {**listing(), "eod_source": {"connector": pt[0], "tool": pt[1]["name"]} if pt else None, "nse": dict(nse.STATE)}
    return None


def post(path, body):
    name = body.get("name")
    if path == "/api/ps/connectors/add":
        return {"ok": True, **add(name, body.get("url"))}
    if path == "/api/ps/connectors/remove":
        return {"ok": True, **remove(name)}
    if path == "/api/ps/connectors/enable":
        return {"ok": True, **set_enabled(name, body.get("enabled", True))}
    if path == "/api/ps/connectors/test":
        return {"ok": True, "test": test(name)}
    if path == "/api/ps/connectors/eod-tool":
        return {"ok": True, **set_eod_tool(body.get("connector"), body.get("tool"))}
    if path == "/api/ps/connectors/call":
        return call(name, body.get("tool"), body.get("arguments"))
    return None
