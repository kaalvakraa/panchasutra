"""What the stock chart shows, remembered by the engine: which layers and indicators are on and the kind of candles (the
same for every stock; nothing at first, so a chart opens clean), and the drawings made on each stock. Kept in the data
folder, not in the browser, so it survives a new port, a cleared browser store and "Open in browser"."""
import json
import math
import re
import threading

from . import data as D

FILE = D.DIR / "chart_prefs.json"
DRAWINGS = D.DIR / "drawings"
LAYERS = ("ob", "fvg", "structure", "liquidity", "vwap", "trades")
TYPES = ("candle_solid", "candle_stroke", "ohlc", "area")
TOOLS = ("segment", "rayLine", "straightLine", "horizontalStraightLine", "verticalStraightLine", "parallelStraightLine", "psRect",
         "fibonacciLine", "psRisk", "brush", "psText")
MAX_DRAWINGS, MAX_POINTS = 300, 3000
_LOCK = threading.Lock()


def _number(x, lo, hi):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and lo <= x <= hi


def _indicators(d):
    """{name: settings} with anything that is not a name and one to eight sensible numbers left out."""
    return {k: v for k, v in d.items() if isinstance(k, str) and re.fullmatch(r"[A-Z]{2,12}", k)
            and isinstance(v, list) and 1 <= len(v) <= 8 and all(_number(x, 0.01, 1000) for x in v)} if isinstance(d, dict) else {}


def load():
    """{"layers", "pine", "ind", "type", "saved"}; saved is False until something was chosen."""
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = None
    ok = isinstance(d, dict)
    d = d if ok else {}
    return {"layers": [x for x in LAYERS if x in (d.get("layers") or [])],
            "pine": [x for x in d.get("pine") or [] if isinstance(x, int) and not isinstance(x, bool)],
            "ind": _indicators(d.get("ind")), "type": d.get("type") if d.get("type") in TYPES else TYPES[0], "saved": ok}


def save(body):
    """Change only what is named: layers, pine (the ids of your indicators that are on), ind (built-in indicators that
    are on, with their settings), type (the kind of candles)."""
    with _LOCK:
        d = load()
        if "layers" in body:
            v = body["layers"]
            if not isinstance(v, list) or any(x not in LAYERS for x in v):
                raise ValueError("layers must be a list of " + ", ".join(LAYERS))
            d["layers"] = [x for x in LAYERS if x in v]
        if "pine" in body:
            v = body["pine"]
            if not isinstance(v, list) or any(isinstance(x, bool) or not isinstance(x, int) for x in v):
                raise ValueError("pine must be a list of indicator numbers")
            d["pine"] = list(dict.fromkeys(v))
        if "ind" in body:
            v = body["ind"]
            if not isinstance(v, dict) or len(_indicators(v)) != len(v):
                raise ValueError("ind must name indicators, each with one to eight numbers from 0.01 to 1000")
            d["ind"] = v
        if "type" in body:
            if body["type"] not in TYPES:
                raise ValueError("type must be one of " + ", ".join(TYPES))
            d["type"] = body["type"]
        _write(FILE, {k: d[k] for k in ("layers", "pine", "ind", "type")})
        return load()


def _write(path, d):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(d), encoding="utf-8")
    tmp.replace(path)


# ----------------------------------------------------------------------------- drawings, one file per stock
def _file(sym):
    sym = str(sym or "").upper()
    if not re.fullmatch(r"\^?[A-Z0-9][A-Z0-9&_.-]{0,24}", sym):
        raise ValueError("Give a stock's NSE symbol, like RELIANCE.")
    return DRAWINGS / (re.sub(r"[^A-Z0-9_-]", lambda m: f"%{ord(m[0]):02x}", sym) + ".json")       # M&M is M%26M


def _drawing(d):
    if not isinstance(d, dict) or d.get("name") not in TOOLS:
        raise ValueError("a drawing must be one of " + ", ".join(TOOLS))
    pts = d.get("points")
    if not isinstance(pts, list) or not 1 <= len(pts) <= MAX_POINTS:
        raise ValueError(f"a drawing needs 1 to {MAX_POINTS} points")
    out = []
    for p in pts:
        p = p if isinstance(p, dict) else {}
        q = {k: p[k] for k, hi in (("timestamp", 1e14), ("value", 1e9)) if _number(p.get(k), -hi, hi)}
        if not q:
            raise ValueError("a drawing's point needs a time or a price")
        out.append(q)
    text = d.get("text")
    return {"name": d["name"], "points": out, **({"text": str(text)[:300]} if text else {})}


def drawings(sym):
    try:
        d = json.loads(_file(sym).read_text(encoding="utf-8"))
        return [_drawing(x) for x in d]
    except (OSError, ValueError, TypeError):
        return []


def save_drawings(sym, items):
    if not isinstance(items, list) or len(items) > MAX_DRAWINGS:
        raise ValueError(f"send the stock's drawings as a list of at most {MAX_DRAWINGS}")
    path, clean = _file(sym), [_drawing(x) for x in items]
    with _LOCK:
        if clean:
            _write(path, clean)
        elif path.exists():
            path.unlink()
    return clean
