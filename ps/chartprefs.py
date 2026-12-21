"""What the stock chart shows, remembered for every stock: which layers are switched on (none at first, so a chart opens
clean) and which of your indicators are drawn. Kept in the data folder, not in the browser, so it survives a new port,
a cleared browser store and "Open in browser"."""
import json
import threading

from . import data as D

FILE = D.DIR / "chart_prefs.json"
LAYERS = ("ob", "fvg", "structure", "liquidity", "vwap", "trades")
_LOCK = threading.Lock()


def load():
    """{"layers", "pine", "saved"}; saved is False until something was chosen."""
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = None
    ok = isinstance(d, dict)
    d = d if ok else {}
    return {"layers": [x for x in LAYERS if x in (d.get("layers") or [])],
            "pine": [x for x in d.get("pine") or [] if isinstance(x, int) and not isinstance(x, bool)], "saved": ok}


def save(body):
    """Change only what is named: layers, pine (the ids of the indicators that are on, in the order they were added)."""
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
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps({"layers": d["layers"], "pine": d["pine"]}), encoding="utf-8")
        tmp.replace(FILE)
        return load()
