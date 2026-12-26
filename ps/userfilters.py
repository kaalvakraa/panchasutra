"""Screeners you build yourself, the Chartink way.

You can build one from rows in the app (timeframe, indicator with its own settings, a comparison, a number or
another indicator), or paste a Chartink scan clause such as

    ( {cash} ( latest close > latest sma( latest close , 200 ) and latest rsi( 14 ) crossed above 60 ) )

and it is read into the same rows, so you can see exactly what will be checked before you save it. Anything the
reader does not understand is named; nothing is dropped quietly.

Your screeners are kept in your data folder (my_screeners.json), run in the same intraday or end-of-day scan as
the 28 built-in ones (by their smallest timeframe), and show their hits next to them. They stay out of the Top 10
score unless you tick "count in the score"."""
import json
import re
import threading

import pandas as pd

from . import data as D
from . import engine as E
from . import files
from . import indicators as I

FILE = D.DIR / "my_screeners.json"
FIRST_ID = 1001
MAX_SCREENERS = 50
MAX_CONDITIONS = 25
MAX_DELETED = 200          # deleted screeners that can be brought back
_LOCK = threading.Lock()

TF_SCAN = {"m1": "1m", "m3": "3m", "m5": "5m", "m10": "10m", "m15": "15m", "m30": "30m", "h1": "1h", "d": "1d", "w": "1wk", "mo": "1mo"}
INTRADAY = ("m1", "m3", "m5", "m10", "m15", "m30", "h1")
TF_ORDER = ["m1", "m3", "m5", "m10", "m15", "m30", "h1", "d", "w", "mo"]
UNIVERSES = {"fno_stocks": "F&O stocks", "nse_cash": "NSE cash (Nifty 500 + F&O)"}


# ------------------------------------------------------------------------------------------------ what the builder offers
def catalog():
    """Everything the screener builder can offer: timeframes, plain fields, indicators with their settings, comparisons."""
    p = lambda name, typ, default, lo=1, hi=I.MAX_LEN: {"name": name, "type": typ, "default": default, "min": lo, "max": hi}
    src = {"name": "source", "type": "source", "default": "close", "options": list(I.SOURCES)}
    inds = [
        ("sma", "Simple moving average", [src, p("length", "int", 20)]),
        ("ema", "Exponential moving average", [src, p("length", "int", 20)]),
        ("wma", "Weighted moving average", [src, p("length", "int", 20)]),
        ("rsi", "RSI", [p("length", "int", 14)]),
        ("macd", "MACD line", [p("fast", "int", 12), p("slow", "int", 26)]),
        ("macds", "MACD signal", [p("fast", "int", 12), p("slow", "int", 26), p("signal", "int", 9)]),
        ("macdh", "MACD histogram", [p("fast", "int", 12), p("slow", "int", 26), p("signal", "int", 9)]),
        ("adx", "ADX", [p("length", "int", 14)]),
        ("pdi", "+DI (ADX DI positive)", [p("length", "int", 14)]),
        ("mdi", "-DI (ADX DI negative)", [p("length", "int", 14)]),
        ("supertrend", "Supertrend", [p("period", "int", 10), p("multiplier", "float", 3, 0.1, 50)]),
        ("bbu", "Upper Bollinger band", [p("length", "int", 20), p("deviations", "float", 2, 0.1, 50)]),
        ("bbm", "Middle Bollinger band", [p("length", "int", 20)]),
        ("bbl", "Lower Bollinger band", [p("length", "int", 20), p("deviations", "float", 2, 0.1, 50)]),
        ("atr", "ATR", [p("length", "int", 14)]),
        ("cci", "CCI", [p("length", "int", 20)]),
        ("mfi", "Money flow index", [p("length", "int", 14)]),
        ("willr", "Williams %R", [p("length", "int", 14)]),
        ("stochk", "Stochastic %K", [p("length", "int", 14), p("smooth", "int", 3)]),
        ("stochd", "Stochastic %D", [p("length", "int", 14), p("smooth K", "int", 3), p("smooth D", "int", 3)]),
        ("roc", "Rate of change %", [p("length", "int", 10)]),
        ("maxhigh", "Highest high of n bars", [p("bars", "int", 20)]),
        ("minlow", "Lowest low of n bars", [p("bars", "int", 20)]),
        ("maxclose", "Highest close of n bars", [p("bars", "int", 20)]),
        ("minclose", "Lowest close of n bars", [p("bars", "int", 20)]),
        ("volsma", "Average volume of n bars", [p("bars", "int", 20)]),
        ("obv", "On-balance volume", []),
        ("chgpct", "Change % from the bar before", []),
    ]
    plain = [("open", "Open"), ("high", "High"), ("low", "Low"), ("close", "Close"), ("volume", "Volume"), ("vwap", "VWAP"),
             ("rvol", "Relative volume (vs 20 bars)"), ("range", "Range (high - low)")]
    return {"timeframes": [{"key": k, "label": E.TF_NAME[k], "scan": "intraday" if k in INTRADAY else "eod"} for k in TF_ORDER],
            "plain": [{"key": k, "label": v} for k, v in plain],
            "indicators": [{"key": k, "label": lab, "params": ps} for k, lab, ps in inds],
            "ops": [{"key": k, "label": v} for k, v in ((">", "greater than"), ("<", "less than"), (">=", "at least"), ("<=", "at most"),
                                                       ("crosses_above", "crossed above"), ("crosses_below", "crossed below"), ("==", "equals"))],
            "universes": [{"key": k, "label": v} for k, v in UNIVERSES.items()],
            "limits": {"screeners": MAX_SCREENERS, "conditions": MAX_CONDITIONS}}


def explain(ref):
    """A reference split into the builder's parts: {"tf", "offset", "field", "kind", "source", "numbers", "label"}."""
    tf, field, off = E.parse(ref)
    p = I.parse_param(field)
    if p:
        kind, src, nums = p
        return {"tf": tf, "offset": off, "field": field, "kind": kind, "source": src, "numbers": nums, "label": E.describe(ref)}
    return {"tf": tf, "offset": off, "field": field, "kind": field, "source": None, "numbers": [], "label": E.describe(ref)}


# ------------------------------------------------------------------------------------------------ storage
def load():
    out = files.load(FILE, [])
    return out if isinstance(out, list) else []


def _write(items):
    files.write(FILE, json.dumps(items, indent=1))


def _trash():
    return FILE.with_name("my_screeners_removed.json")


def deleted():
    """Your own screeners you deleted, the newest first: they can be brought back, and old scans still know their names."""
    try:
        d = files.load(_trash(), [])
    except OSError:
        return []
    have = {x["id"] for x in load() if isinstance(x, dict) and "id" in x}
    return [x for x in d if isinstance(x, dict) and isinstance(x.get("id"), int) and isinstance(x.get("all"), list) and x.get("title")
            and x["id"] not in have] if isinstance(d, list) else []


def bring_back(sid):
    """A deleted screener as it was, with its own number. Returns it, or None when it is not among the deleted."""
    sid = _saved_id(sid)
    with _LOCK:
        f = next((x for x in deleted() if x["id"] == sid), None)
        if f is None:
            return None
        items = load()
        if len(items) >= MAX_SCREENERS:
            raise ValueError(f"you can keep up to {MAX_SCREENERS} screeners of your own: delete another one first")
        _write(sorted(items + [f], key=lambda x: x["id"]))
        files.write(_trash(), json.dumps([x for x in deleted() if x["id"] != sid], indent=1))
    from . import changelog as LOG
    LOG.note("screener", "saved", sid, str(f["title"]), json.dumps(f, indent=1, ensure_ascii=False))
    return f


def base_tf(defn):
    tfs = E.timeframes(defn)
    for tf in TF_ORDER:
        if tf in tfs:
            return tf
    return "d"


def normalize(body):
    """A checked definition from what the builder or the Chartink reader sent. Raises ValueError with every problem."""
    if not isinstance(body, dict):
        raise ValueError("send the screener as an object")
    title = str(body.get("title") or "").strip()[:80]
    errs = []
    if not title:
        errs.append("give the screener a name")
    all_ = body.get("all") or []
    any_ = body.get("any") or []
    if not isinstance(all_, list) or not isinstance(any_, list):
        raise ValueError("conditions must be lists")
    if not all_ and not any_:
        errs.append("add at least one condition")
    if len(all_) + len(any_) > MAX_CONDITIONS:
        errs.append(f"a screener can have up to {MAX_CONDITIONS} conditions")
    if len(any_) == 1:
        all_, any_ = all_ + any_, []
    clean = []
    for c in list(all_) + list(any_):
        if not isinstance(c, dict):
            errs.append("a condition is not an object")
            continue
        if "sequence" in c:
            clean.append({"sequence": str(c["sequence"]), "from": int(c.get("from", 0)), "steps": int(c.get("steps", 1)),
                          "direction": c.get("direction")})
            continue
        cc = {"field": str(c.get("field") or ""), "op": c.get("op"), "ref": c.get("ref")}
        if isinstance(cc["ref"], (int, float)) and not isinstance(cc["ref"], bool):
            cc["ref"] = float(cc["ref"])
        elif isinstance(cc["ref"], list):
            cc["ref"] = [float(x) for x in cc["ref"][:2]]
        elif isinstance(cc["ref"], str):
            cc["ref"] = cc["ref"].strip()
        else:
            errs.append(f"the right side of '{cc['field']}' is missing")
            continue
        if c.get("mult") not in (None, "", 1, 1.0):
            m = float(c["mult"])
            if not 0 < m < 1e6:
                errs.append("a multiplier must be a positive number")
            cc["mult"] = m
        clean.append(cc)
    defn = {"title": title, "all": clean[:len(clean) - len(any_)] if any_ else clean, "timeframe": "1d", "name": "my_" + re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")[:40]}
    if any_:
        defn["any"] = clean[len(clean) - len(any_):]
    errs += E.validate(defn, I.FIELDS)
    if errs:
        raise ValueError("; ".join(dict.fromkeys(errs)))
    tf = base_tf(defn)
    bias = body.get("bias") if body.get("bias") in ("bull", "bear", "neutral") else "neutral"
    uni = body.get("universe") if body.get("universe") in UNIVERSES else "fno_stocks"
    defn.update(timeframe=TF_SCAN[tf], scan="intraday" if tf in INTRADAY else "eod", bias=bias, universe=uni, market=[],
                rank_by="rvol", in_score=bool(body.get("in_score", False)), family="custom", custom=True,
                note=str(body.get("note") or "")[:300] or None, chartink=str(body.get("chartink") or "")[:4000] or None)
    return defn


def save(body):
    from . import changelog as LOG
    defn = normalize(body)
    with _LOCK:
        items = load()
        sid = body.get("id")
        if sid is not None:
            sid = _saved_id(sid)
            old = next((x for x in items if x["id"] == sid), None)
            if old is None:
                raise ValueError("that screener is no longer there")
            defn["id"] = sid
            items = [defn if x["id"] == sid else x for x in items]
        else:
            if len(items) >= MAX_SCREENERS:
                raise ValueError(f"you can keep up to {MAX_SCREENERS} screeners of your own")
            defn["id"] = max([FIRST_ID - 1, LOG.last_id("screener")] + [x["id"] for x in items + deleted()]) + 1
            items.append(defn)
        _write(items)
    LOG.note("screener", "saved", defn["id"], str(defn.get("title") or defn.get("name") or "My screener"), json.dumps(defn, indent=1, ensure_ascii=False))
    return defn


def _saved_id(v):
    try:
        return int(v)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("id must be the number of a saved screener") from None


def delete(sid):
    sid = _saved_id(sid)
    with _LOCK:
        items = load()
        left = [x for x in items if x["id"] != sid]
        if len(left) == len(items):
            return False
        # kept aside first: if the second write fails nothing is lost
        files.write(_trash(), json.dumps(([x for x in items if x["id"] == sid] + deleted())[:MAX_DELETED], indent=1))
        _write(left)
    from . import changelog as LOG
    gone = next(x for x in items if x["id"] == sid)
    LOG.note("screener", "deleted", gone["id"], str(gone.get("title") or gone.get("name") or "My screener"))
    return True


def view(defn):
    """What the app shows for one of your screeners: its rows, in words and in parts for editing."""
    def row(c, any_=False):
        if "sequence" in c:
            return {"text": f"{E.describe(c['sequence'])} {c['direction']} {c['steps']} bars in a row", "any": any_, "raw": c}
        r = {"raw": c, "any": any_, "left": explain(c["field"]), "op": c["op"], "mult": c.get("mult")}
        if isinstance(c["ref"], str):
            r["right"] = explain(c["ref"])
            rt = r["right"]["label"]
        elif isinstance(c["ref"], list):
            rt = f"{c['ref'][0]:g} and {c['ref'][1]:g}"
        else:
            rt = f"{c['ref']:g}"
        m = f"{c['mult']:g} x " if c.get("mult") else ""
        r["text"] = ("one of: " if any_ else "") + f"{E.describe(c['field'])} {E.OP_WORD.get(c['op'], c['op'])} {m}{rt}"
        return r
    return {**{k: defn.get(k) for k in ("id", "title", "bias", "universe", "timeframe", "scan", "in_score", "note", "chartink")},
            "rows": [row(c) for c in defn.get("all", [])] + [row(c, True) for c in defn.get("any") or []]}


# ------------------------------------------------------------------------------------------------ removing any screener
def _families(filters):
    """{family: its screeners that count in the score}."""
    from . import score as SCORE
    out = {}
    for f in filters:
        if f.get("in_score", True) and not f.get("custom"):
            out.setdefault(SCORE.family(f), []).append(f)
    return out


def remove(ids):
    """Take screeners out of every list, scan, score and alert: a built-in one is only marked as removed, one of your own is
    deleted and kept aside. Returns what went, and the families of the Top 10 score that have none left."""
    from . import scanner as SC
    from . import score as SCORE
    ids = [_saved_id(x) for x in ids]
    before = SC.filters(all_=True)
    known = {f["id"]: f for f in before}
    lost = [x for x in ids if x not in known]
    if lost:
        raise ValueError("That screener is not in the list any more.")
    fams = _families(before)
    for x in ids:
        if known[x].get("custom"):
            delete(x)
    built = [x for x in ids if not known[x].get("custom")]
    if built:
        with _LOCK:
            SC.save_settings({"removed": sorted(SC.removed_ids() | set(built))})
    after = _families(SC.filters(all_=True))
    gone, asleep = [], []
    for k in fams:
        if not any(f["id"] in ids for f in fams[k]):
            continue
        if not after.get(k):
            gone.append(SCORE.family_label(k))
        elif any(f["enabled"] for f in fams[k]) and not any(f["enabled"] for f in after[k]):
            asleep.append(SCORE.family_label(k))
    said = [f"The Top 10 no longer looks at {k}: that was its last screener." for k in gone] \
        + [f"The Top 10 no longer looks at {k}: its other screeners are switched off." for k in asleep]
    return {"ok": True, "removed": ids, "families_gone": gone, "text": " ".join(said)}


def restore(ids=None):
    """Bring removed screeners back, all of them without `ids`. A switched-off one comes back switched off."""
    from . import scanner as SC
    there = {f["id"]: f for f in SC.removed_filters()}
    ids = list(there) if ids is None else [_saved_id(x) for x in ids]
    if any(x not in there for x in ids):
        raise ValueError("That screener is not among the removed ones.")
    with _LOCK:
        SC.save_settings({"removed": sorted(SC.removed_ids() - set(ids))})
    for x in ids:
        if there[x].get("custom"):
            bring_back(x)
    return {"ok": True, "back": ids}


# ------------------------------------------------------------------------------------------------ Chartink's scan clause
class ChartinkError(ValueError):
    pass


WORD_TF = {"latest": "d", "daily": "d", "weekly": "w", "monthly": "mo", "hourly": "h1"}
MINUTE_TF = {1: "m1", 3: "m3", 5: "m5", 10: "m10", 15: "m15", 30: "m30", 60: "h1"}
FUNCS = [  # Chartink's words -> (our kind, how many numbers)
    ("upper bollinger band", "bbu"), ("lower bollinger band", "bbl"), ("middle bollinger band", "bbm"), ("bollinger band middle", "bbm"),
    ("adx di positive", "pdi"), ("adx di negative", "mdi"), ("macd line", "macd"), ("macd signal", "macds"), ("macd histogram", "macdh"),
    ("slow stochastic %k", "stochk"), ("slow stochastic %d", "stochd"), ("fast stochastic %k", "fstochk"), ("williams %r", "willr"),
    ("supertrend", "supertrend"), ("sma", "sma"), ("ema", "ema"), ("wma", "wma"), ("rsi", "rsi"), ("atr", "atr"), ("adx", "adx"),
    ("cci", "cci"), ("mfi", "mfi"), ("max", "max"), ("min", "min"), ("obv", "obv"), ("roc", "roc"), ("rate of change", "roc"),
    ("vwap", "vwap"), ("open", "open"), ("high", "high"), ("low", "low"), ("close", "close"), ("volume", "volume")]
UNSUPPORTED = ("parabolic sar", "ichimoku", "heikin", "renko", "number of", "market cap", "pe ratio", "eps", "net profit", "sales",
               "countstreak", "abs(", "signal line")
CMP = [("crossed above", "crosses_above"), ("crossed below", "crosses_below"), ("greater than equal to", ">="), ("less than equal to", "<="),
       ("greater than", ">"), ("less than", "<"), (">=", ">="), ("<=", "<="), (">", ">"), ("<", "<"), ("=", "==")]


def _toks(text):
    t = text.lower().replace("\n", " ")
    t = re.sub(r"\{[^}]*\}", lambda m: f" {m.group(0).replace(' ', '_')} ", t)
    out = re.findall(r"\{[^}]*\}|\[\s*-?\d+\s*\]|\d+\.\d+|\d+|>=|<=|[()<>=,*/+\-]|%[a-z]|[a-z%]+", t)
    return [re.sub(r"\s+", "", x) if x.startswith("[") else x for x in out]


class _P:
    def __init__(self, toks):
        self.t, self.i = toks, 0

    def peek(self, k=0):
        return self.t[self.i + k] if self.i + k < len(self.t) else None

    def eat(self, v=None):
        x = self.peek()
        if x is None or (v is not None and x != v):
            raise ChartinkError(f"expected '{v}' near '{' '.join(self.t[max(0, self.i - 3):self.i + 3])}'" if v else "the scan ends too early")
        self.i += 1
        return x

    def phrase(self, words):
        ws = words.split()
        if [self.peek(k) for k in range(len(ws))] == ws:
            self.i += len(ws)
            return True
        return False

    def near(self):
        return " ".join(self.t[max(0, self.i - 2):self.i + 4])


def _brackets(text):
    a, b = str(text or "").count("("), str(text or "").count(")")
    if a != b:
        raise ChartinkError(f"a bracket is missing: the clause opens {a} and closes {b}. Copy the whole clause from Chartink")


def parse_chartink(text):
    """{"all": [...], "any": [...], "universe": ...} from a Chartink scan clause. Raises ChartinkError naming the part
    it does not understand."""
    if not isinstance(text, str) or not text.strip():
        raise ChartinkError("paste a Chartink scan clause")
    _brackets(text)
    low = text.lower()
    for w in UNSUPPORTED:
        if w in low:
            raise ChartinkError(f"'{w.strip('(')}' is not supported yet; remove that condition or build it with rows")
    toks = _toks(text)
    universe = None
    seg = [x for x in toks if x.startswith("{")]
    if seg:
        universe = "nse_cash" if seg[0] == "{cash}" else "fno_stocks"
    toks = [x for x in toks if not x.startswith("{")]
    p = _P(toks)
    try:
        tree = _or(p)
    except RecursionError:
        raise ChartinkError("the scan has too many brackets inside each other") from None
    if p.peek() is not None:
        raise ChartinkError(f"could not read the scan from here: '{p.near()}'")
    all_, any_ = [], []

    def flat(node, out_and):
        kind = node[0]
        if kind == "cmp":
            out_and.append(node[1])
        elif kind == "and":
            for x in node[1]:
                flat(x, out_and)
        elif kind == "or":
            if any_:
                raise ChartinkError("only one group of 'or' conditions is supported; build a second screener for the other group")
            for x in node[1]:
                if x[0] != "cmp":
                    raise ChartinkError("inside an 'or' group each part must be a single comparison")
                any_.append(x[1])
    flat(tree, all_)
    if len(any_) == 1:
        all_.append(any_.pop())
    if not all_ and not any_:
        raise ChartinkError("no conditions found")
    return {"all": all_, "any": any_, "universe": universe}


def _or(p):
    parts = [_and(p)]
    while p.peek() == "or":
        p.eat()
        parts.append(_and(p))
    return parts[0] if len(parts) == 1 else ("or", parts)


def _and(p):
    parts = [_atom(p)]
    while p.peek() == "and":
        p.eat()
        parts.append(_atom(p))
    return parts[0] if len(parts) == 1 else ("and", parts)


def _atom(p):
    if p.peek() == "(":
        # a bracket around conditions (not around a number or a function's settings)
        save = p.i
        p.eat("(")
        try:
            node = _or(p)
            p.eat(")")
            return node
        except ChartinkError:
            p.i = save
    return ("cmp", _comparison(p))


def _comparison(p):
    lhs, lmult = _operand(p)
    op = None
    for words, key in CMP:
        if p.phrase(words):
            op = key
            break
    if op is None:
        raise ChartinkError(f"expected a comparison (>, <, crossed above, ...) near '{p.near()}'")
    rhs, rmult = _operand(p)
    if isinstance(lhs, float):
        if isinstance(rhs, float):
            raise ChartinkError("a condition compares two numbers")
        flip = {">": "<", "<": ">", ">=": "<=", "<=": ">=", "==": "==", "crosses_above": "crosses_below", "crosses_below": "crosses_above"}
        lhs, rhs, lmult, rmult, op = rhs, lhs, rmult, lmult, flip[op]
    flip = {">": "<", "<": ">", ">=": "<=", "<=": ">=", "==": "==", "crosses_above": "crosses_below", "crosses_below": "crosses_above"}
    if lmult and not rmult and isinstance(rhs, str):          # "1.5 x average < volume" reads better as "volume > 1.5 x average"
        lhs, rhs, lmult, rmult, op = rhs, lhs, None, lmult, flip[op]
    cond = {"field": lhs, "op": op, "ref": rhs}
    mult = (rmult or 1.0) / (lmult or 1.0)
    if isinstance(rhs, float):
        cond["ref"] = round(rhs * mult, 10)
    elif abs(mult - 1) > 1e-12:
        cond["mult"] = round(mult, 10)
    return cond


def _number(p):
    x = p.peek()
    neg = False
    if x == "-":
        p.eat()
        neg, x = True, p.peek()
    if x is not None and re.fullmatch(r"\d+(?:\.\d+)?", x):
        p.eat()
        return -float(x) if neg else float(x)
    if neg:
        raise ChartinkError(f"expected a number after '-' near '{p.near()}'")
    return None


def _operand(p):
    """(reference or number, multiplier or None)."""
    n = _number(p)
    if n is not None:
        if p.peek() == "*":
            p.eat()
            ref, m = _term(p), None
            return ref, n
        if p.peek() in ("minute", "minutes") or p.peek() in ("day", "days", "week", "weeks", "month", "months", "candle", "candles"):
            p.i -= 1          # "15 minute close" / "1 day ago close": the number belongs to the term
            return _operand_term(p)
        return n, None
    return _operand_term(p)


def _operand_term(p):
    ref = _term(p)
    mult = None
    while p.peek() in ("*", "/"):
        op = p.eat()
        n = _number(p)
        if n is None or n <= 0:
            raise ChartinkError(f"after '{op}' put a positive number (arithmetic between indicators is not supported) near '{p.near()}'")
        mult = (mult or 1.0) * (n if op == "*" else 1 / n)
    if p.peek() in ("+", "-"):
        raise ChartinkError(f"adding or subtracting inside a condition is not supported yet near '{p.near()}'")
    return ref, mult


def _term(p):
    """[offset] [timeframe] base  ->  'tf.field[off]'."""
    off, tf = 0, None
    x = p.peek()
    if x and x.startswith("["):
        off = int(x.strip("[]"))
        p.eat()
        if off > 0:
            raise ChartinkError("a screener can only look at the latest candle or earlier ones")
    x = p.peek()
    if x is not None and re.fullmatch(r"\d+", x) and p.peek(1) in ("day", "days", "week", "weeks", "month", "months", "candle", "candles"):
        n = int(p.eat())
        unit = p.eat()
        if p.peek() != "ago":
            raise ChartinkError(f"expected 'ago' near '{p.near()}'")
        p.eat("ago")
        off = -n
        tf = {"day": "d", "days": "d", "week": "w", "weeks": "w", "month": "mo", "months": "mo"}.get(unit)
    x = p.peek()
    if x in WORD_TF:
        p.eat()
        tf = tf or WORD_TF[x]
        if x == "latest" and tf is None:
            tf = "d"
    elif x is not None and re.fullmatch(r"\d+", x) and p.peek(1) in ("minute", "minutes", "hour", "hours"):
        n = int(p.eat())
        unit = p.eat()
        mins = n * 60 if unit.startswith("hour") else n
        if mins not in MINUTE_TF:
            raise ChartinkError(f"{n} {unit} candles are not offered; use 5, 15 or 30 minute, 1 hour, daily, weekly or monthly")
        tf = MINUTE_TF[mins]
    tf = tf or "d"
    field = _base(p, tf, off)
    return f"{tf}.{field}" + (f"[{off}]" if off else "")


def _args(p):
    p.eat("(")
    out = []
    while p.peek() != ")":
        n = _number(p)
        if n is not None:
            out.append(n)
        else:
            out.append(_term(p))
        if p.peek() == ",":
            p.eat()
        elif p.peek() != ")":
            raise ChartinkError(f"expected ',' or ')' near '{p.near()}'")
    p.eat(")")
    return out


def _src_of(arg, tf, off, what):
    if isinstance(arg, (int, float)):
        raise ChartinkError(f"{what}: the first setting should be a price such as 'latest close'")
    atf, field, aoff = E.parse(arg)
    if field not in I.SOURCES:
        raise ChartinkError(f"{what} of '{field}' is not supported; use open, high, low, close or volume")
    if atf != tf or aoff != 0:
        raise ChartinkError(f"{what}: the price inside must be on the same timeframe and candle as the average")
    return field


def _ints(args, n, what):
    nums = [a for a in args if isinstance(a, float)]
    if len(nums) != n:
        raise ChartinkError(f"{what} needs {n} number{'s' if n > 1 else ''}")
    return nums


def _base(p, tf, off):
    for words, kind in FUNCS:
        if not p.phrase(words):
            continue
        what = words
        if kind in ("open", "high", "low", "close", "volume", "vwap"):
            return kind
        if kind == "obv":
            if p.peek() == "(":
                _args(p)
            return "obv"
        args = _args(p)
        if kind in ("sma", "ema", "wma"):
            if len(args) != 2:
                raise ChartinkError(f"{what}( price , length ) needs two settings")
            src = _src_of(args[0], tf, off, what)
            n = int(_ints(args[1:], 1, what)[0])
            return I.param_name("volsma", n) if (src == "volume" and kind == "sma") else I.param_name(kind, n, src=src)
        if kind in ("rsi", "atr", "adx", "pdi", "mdi", "cci", "mfi", "willr", "roc"):
            return I.param_name(kind, int(_ints(args, 1, what)[0]))
        if kind in ("macd", "macds", "macdh"):
            nums = [int(v) for v in _ints(args, 3, what)]
            fast, slow = min(nums[0], nums[1]), max(nums[0], nums[1])
            return I.param_name("macd", fast, slow) if kind == "macd" else I.param_name(kind, fast, slow, nums[2])
        if kind in ("bbu", "bbl"):
            n, k = _ints(args, 2, what)
            return I.param_name(kind, int(n), float(k))
        if kind == "bbm":
            nums = _ints(args, len([a for a in args if isinstance(a, float)]), what)
            return I.param_name("bbm", int(nums[0]))
        if kind == "supertrend":
            n, k = _ints(args, 2, what)
            return I.param_name("supertrend", int(n), float(k))
        if kind in ("stochk", "fstochk"):
            n, k = _ints(args, 2, what)
            return I.param_name("stochk", int(n), 1 if kind == "fstochk" else int(k))
        if kind == "stochd":
            n, k = _ints(args, 2, what)
            return I.param_name("stochd", int(n), int(k), int(k))
        if kind in ("max", "min"):
            if len(args) != 2 or not isinstance(args[0], float):
                raise ChartinkError(f"{what}( bars , price ) needs a number of bars and a price")
            src = _src_of(args[1], tf, off, what)
            key = {("max", "high"): "maxhigh", ("max", "close"): "maxclose", ("min", "low"): "minlow", ("min", "close"): "minclose"}.get((kind, src))
            if not key:
                raise ChartinkError(f"{what} of '{src}' is not supported; use the highest high, highest close, lowest low or lowest close")
            return I.param_name(key, int(args[0]))
    raise ChartinkError(f"did not understand '{p.near()}'")


def from_chartink(text, title=None, bias=None):
    """A screener definition (not yet saved) from a Chartink scan clause, plus its rows in words."""
    r = parse_chartink(text)
    body = {"title": title or "My screener", "all": r["all"], "any": r["any"], "universe": r["universe"] or "fno_stocks", "bias": bias,
            "chartink": text}
    defn = normalize(body)
    return defn


# ------------------------------------------------------------------------------------------------ trying one out now
def preview(defn, limit=60, symbols=None, frames_fn=None):
    """Run a definition (saved or not) on the latest prices now: the stocks it matches, with the numbers it read."""
    from . import live as LIVE
    from sm import market as M
    defn = normalize(defn) if "scan" not in defn else defn
    u = D.universe()
    syms = symbols if symbols is not None else D.members(u, defn["universe"])
    tfs = E.timeframes(defn)
    today = M.now_ist().date()
    from . import scanner as SC                          # the same candles as the scan: finished ones, unless early mode is on
    closed_by = None if SC.settings().get("early_forming") else SC._ist(M.now_ist()) - pd.Timedelta(seconds=SC.seal_grace())
    hits, checked, missing = [], 0, 0
    for sym in sorted(syms):
        try:
            fr = frames_fn(sym, tfs) if frames_fn else D.frames(sym, tfs, live_1m=LIVE.bars_1m(sym, final_only=True), today=today, closed_by=closed_by)
        except Exception:
            continue
        if not fr:
            continue
        checked += 1
        r = E.evaluate(fr, defn)
        if r["missing"] and not r["match"]:
            missing += 1
        if r["match"]:
            base = fr.get(base_tf(defn))
            close = float(base["close"].iloc[-1]) if base is not None and len(base) else None
            hits.append({"symbol": sym, "close": None if close is None else round(close, 2),
                         "bar_time": str(base.index[-1]) if base is not None and len(base) else None,
                         "conditions": [{"text": c["text"], "ok": c["ok"]} for c in r["conditions"]]})
    return {"matches": hits[:limit], "count": len(hits), "checked": checked, "missing": missing,
            "scan": defn["scan"], "timeframe": defn["timeframe"], "rows": view(defn)["rows"]}
