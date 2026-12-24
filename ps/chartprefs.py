"""What the stock chart shows, remembered by the engine: which layers and indicators are on and the kind of candles (the
same for every stock; nothing at first, so a chart opens clean), and the drawings made on each stock. Kept in the data
folder, not in the browser, so it survives a new port, a cleared browser store and "Open in browser"."""
import json
import math
import re
import threading

from . import data as D
from . import files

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


SOURCES = ("open", "high", "low", "close", "hl2", "hlc3", "ohlc4", "hlcc4", "volume")
SPANS = ("minutes", "hours", "days", "weeks", "months")
MAX_STUDIES = 40


def _look(d):
    """How one indicator is drawn: {part: {"on", "c": [colours], "op", "w", "line", "type", "v"}}, unknown things left out."""
    out = {}
    for k, v in list(d.items())[:40] if isinstance(d, dict) else []:
        if not isinstance(k, str) or len(k) > 60 or not isinstance(v, dict):
            continue
        q = {}
        if isinstance(v.get("on"), bool):
            q["on"] = v["on"]
        if isinstance(v.get("c"), list) and len(v["c"]) <= 8:
            q["c"] = [c if isinstance(c, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", c) else None for c in v["c"]]
        if _number(v.get("op"), 0, 100):
            q["op"] = v["op"]
        if _number(v.get("w"), 1, 4):
            q["w"] = v["w"]
        if v.get("line") in ("solid", "dashed", "dotted"):
            q["line"] = v["line"]
        if v.get("type") in ("line", "stepline", "area", "columns", "histogram", "circles", "cross"):
            q["type"] = v["type"]
        if _number(v.get("v"), -1e9, 1e9):
            q["v"] = v["v"]
        if q:
            out[k] = q
    return out


def _settings(d):
    """The settings box of one indicator: inputs, style, precision, visibility."""
    d = d if isinstance(d, dict) else {}
    out = {"inputs": {k: v for k, v in list(d["inputs"].items())[:60] if isinstance(k, str) and len(k) <= 120
                      and (isinstance(v, bool) or _number(v, -1e12, 1e12) or isinstance(v, str) and len(v) <= 200)}
           if isinstance(d.get("inputs"), dict) else {}, "style": _look(d.get("style"))}
    if _number(d.get("precision"), 0, 8):
        out["precision"] = int(d["precision"])
    if isinstance(d.get("spans"), list):
        out["spans"] = [s for s in SPANS if s in d["spans"]]
    for k in ("hidden", "label", "values"):
        if isinstance(d.get(k), bool):
            out[k] = d[k]
    return out


def _studies(v):
    out, seen = [], set()
    for s in v if isinstance(v, list) else []:
        if isinstance(s, dict) and isinstance(s.get("kind"), str) and re.fullmatch(r"[A-Z0-9]{2,12}", s["kind"]) \
                and isinstance(s.get("id"), str) and re.fullmatch(r"[a-z0-9]{1,16}", s["id"]) and s["id"] not in seen:
            seen.add(s["id"])
            out.append({"id": s["id"], "kind": s["kind"], **_settings(s)})
    return out[:MAX_STUDIES]


def _by_name(v, name):
    return {k: _settings(x) for k, x in list(v.items())[:200] if isinstance(k, str) and re.fullmatch(name, k)} if isinstance(v, dict) else {}


def _older(ind):
    """The indicators of an earlier version ({"RSI": [14]}) as studies."""
    names = {"BOLL": ("len", "mult"), "ST": ("len", "mult"), "VOL": ("len",), "RSI": ("len",), "MACD": ("fast", "slow", "sig"), "STOCH": ("len", "k", "d"),
             "DMI": ("len", "smooth"), "ATR": ("len",), "CCI": ("len",), "WR": ("len",), "ROC": ("len",)}
    out = []
    for k, v in ind.items():
        rows = [("SMA" if k == "MA" else "EMA", {"len": n}) for n in v] if k in ("MA", "EMA") else [(k, dict(zip(names.get(k, ()), v)))]
        for kind, inputs in rows:
            out.append({"id": f"v{len(out) + 1}", "kind": kind, "inputs": inputs, "style": {}})
    return out[:MAX_STUDIES]


def load(strict=False):
    """{"layers", "pine", "studies", "defaults", "pine_set", "type", "saved"}; saved is False until something was chosen."""
    try:
        d = files.load(FILE, None)
    except OSError:
        if strict:
            raise                             # a save must not take a file it cannot read for an empty one
        d = None
    ok = isinstance(d, dict)
    d = d if ok else {}
    return {"layers": [x for x in LAYERS if x in (d.get("layers") or [])],
            "pine": [x for x in d.get("pine") or [] if isinstance(x, int) and not isinstance(x, bool)],
            "studies": _studies(d["studies"]) if "studies" in d else _older(_indicators(d.get("ind"))),
            "defaults": _by_name(d.get("defaults"), r"[A-Z0-9]{2,12}"), "pine_set": _by_name(d.get("pine_set"), r"\d{1,9}"), "type": d.get("type") if d.get("type") in TYPES else TYPES[0], "saved": ok}


def save(body):
    """Change only what is named: layers, pine (the ids of your indicators that are on), studies (the built-in indicators
    on the chart, in order, each with its inputs, style, precision and visibility), defaults (what you saved as the default
    for a kind of indicator), pine_set (the same settings for your own scripts), type (the kind of candles)."""
    with _LOCK:
        d = load(strict=True)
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
        if "studies" in body:
            v = body["studies"]
            if not isinstance(v, list) or len(v) > MAX_STUDIES or len(_studies(v)) != len(v):
                raise ValueError(f"studies must be a list of up to {MAX_STUDIES} indicators, each with its own id and a kind")
            d["studies"] = _studies(v)
        for k, name in (("defaults", r"[A-Z0-9]{2,12}"), ("pine_set", r"\d{1,9}")):
            if k in body:
                if not isinstance(body[k], dict) or len(_by_name(body[k], name)) != len(body[k]):
                    raise ValueError(f"{k} must name indicators, each with its settings")
                d[k] = _by_name(body[k], name)
        if "type" in body:
            if body["type"] not in TYPES:
                raise ValueError("type must be one of " + ", ".join(TYPES))
            d["type"] = body["type"]
        _write(FILE, {k: d[k] for k in ("layers", "pine", "studies", "defaults", "pine_set", "type")})
        return load()


def _write(path, d):
    path.parent.mkdir(parents=True, exist_ok=True)
    files.write(path, json.dumps(d))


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
