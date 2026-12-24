"""Your Pine Script indicators: saved in your data folder and listed in the Pine menu of every stock's chart, where any
number of them can be on at once. See ps/pine.py for what the interpreter understands."""
import json
import threading
import time

from . import data as D
from . import files
from . import pine as P
from . import pinestrat as PS

FILE = D.DIR / "pine.json"
MAX_SCRIPTS = 1000        # only so that a fault cannot fill the disk
_LOCK = threading.Lock()


def load():
    """[{id, name, code, kind, ...}]: kind "strategy" for a trade setup (strategy()), else "indicator"."""
    try:
        d = files.load(FILE, [])
        return [{**x, "kind": x.get("kind") or kind_of(x.get("code"))} for x in d] if isinstance(d, list) else []
    except (AttributeError, TypeError):
        return []


def number(v):
    """A script's number from a request."""
    try:
        return int(v)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("id must be the number of a saved script") from None


def kind_of(code):
    return "strategy" if P.is_strategy(code) else "indicator"


def _write(items):
    files.write(FILE, json.dumps(items, indent=1, ensure_ascii=False))


def listing():
    return {"scripts": load(), "example": P.EXAMPLE, "setup_example": PS.EXAMPLE, "limit": MAX_SCRIPTS,
            "supports": ("indicator(), strategy() with strategy.entry, exit, close, cancel and position_size, inputs, var, if / for / while, your own functions, plot, plotshape, plotchar, hline, bgcolor, barcolor, "
                         "and ta.sma, ema, rma, wma, vwma, hma, rsi, atr, stdev, highest, lowest, change, roc, crossover, crossunder, "
                         "rising, falling, barssince, valuewhen, cum, macd, bb, stoch, cci, mfi, vwap, supertrend, dmi, pivothigh, "
                         "pivotlow, linreg, correlation, plus math.*, nz, na, color.new and color.rgb"),
            "not_supported": "request.security, line / label / box / table drawings, arrays, matrices, maps, types, methods, imports"}


def _short_title(code):
    import re
    m = re.search(r"""(?:indicator|study|strategy)\s*\(\s*(?:title\s*=\s*)?["']([^"']{1,60})["']""", code)
    return m.group(1) if m else None


def post(path, body):
    if path == "/api/ps/pine/check":
        errs = P.check(str(body.get("code") or ""))
        return {"ok": not errs, "errors": errs}
    if path == "/api/ps/pine/run":
        code = body.get("code")
        if code is None and body.get("id") is not None:
            sid = number(body["id"])
            s = next((x for x in load() if x["id"] == sid), None)
            if s is None:
                return {"ok": False, "error": "that indicator is no longer saved"}
            code = s["code"]
        return P.run(str(code or ""), body.get("candles"), str(body.get("tf") or ""), str(body.get("sym") or ""),
                     inputs=body.get("inputs"))
    if path == "/api/ps/pine/save":
        code = str(body.get("code") or "")
        errs = P.check(code)
        if errs:
            return {"ok": False, "error": errs[0]}
        kind = kind_of(code)
        name = str(body.get("name") or _short_title(code) or ("My setup" if kind == "strategy" else "My indicator")).strip()[:40]
        from . import changelog as LOG
        with _LOCK:
            items = load()
            now = int(time.time())
            if body.get("id") is not None:
                sid = number(body["id"])
                if not any(x["id"] == sid for x in items):
                    return {"ok": False, "error": "that indicator is no longer saved"}
                items = [{**x, "name": name, "code": code, "kind": kind, "updated": now} if x["id"] == sid else x for x in items]
            else:
                if len(items) >= MAX_SCRIPTS:
                    return {"ok": False, "error": f"you can keep up to {MAX_SCRIPTS} indicators"}
                sid = max([LOG.last_id("strategy", "indicator")] + [x["id"] for x in items]) + 1
                items.append({"id": sid, "name": name, "code": code, "kind": kind, "created": now, "updated": now})
            _write(items)
        LOG.note(kind, "saved", sid, name, code)
        return {"ok": True, "id": sid, "kind": kind, "scripts": load()}
    if path == "/api/ps/pine/delete":
        gone = number(body.get("id"))
        with _LOCK:
            items = load()
            left = [x for x in items if x["id"] != gone]
            _write(left)
        from . import changelog as LOG
        for x in items:
            if x not in left:
                LOG.note(x["kind"], "deleted", x["id"], x["name"], x["code"])
        return {"ok": len(left) < len(items), "scripts": left}
    return None
