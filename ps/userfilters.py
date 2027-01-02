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

from . import chartexpr as X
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
ChartinkError = X.ChartinkError

TF_SCAN = {"m1": "1m", "m3": "3m", "m5": "5m", "m10": "10m", "m15": "15m", "m30": "30m", "h1": "1h", "d": "1d", "w": "1wk", "mo": "1mo"}
INTRADAY = ("m1", "m3", "m5", "m10", "m15", "m30", "h1")
TF_ORDER = ["m1", "m3", "m5", "m10", "m15", "m30", "h1", "d", "w", "mo"]
MAX_EXPR = 20000                                  # characters in one condition (and in the text kept of a pasted scan)
UNIVERSES = {"fno_stocks": "F&O stocks", "nse_cash": "NSE cash (Nifty 500 + F&O)", "nse_all": "All NSE stocks (about 2,500)"}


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
        if "expr" in c:
            if len(str(c["expr"])) > MAX_EXPR:
                errs.append(f"one condition is longer than {MAX_EXPR} characters: split it into several")
                continue
            clean.append({"expr": str(c["expr"])})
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
                note=str(body.get("note") or "")[:300] or None, chartink=str(body.get("chartink") or "")[:MAX_EXPR] or None)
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
        if "expr" in c:
            return {"text": ("one of: " if any_ else "") + c["expr"], "any": any_, "raw": c}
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
# The whole language is read by ps/chartexpr.py. Here a clause becomes the screener's conditions: a simple one (an indicator
# compared with a number or another) is an editable row; anything else is kept as written, {"expr": text}.
FLIP = {">": "<", "<": ">", ">=": "<=", "<=": ">=", "==": "==", "crosses_above": "crosses_below", "crosses_below": "crosses_above"}


def _brackets(text):
    a, b = str(text or "").count("("), str(text or "").count(")")
    if a != b:
        raise ChartinkError(f"a bracket is missing: the clause opens {a} and closes {b}. Copy the whole clause from Chartink")


def _field(n):
    """The builder's name ("d.sma_close_50[-1]") for a term it offers, else None."""
    if n[0] != "term":
        return None
    _, tf, ago, kind, nums, source = n
    if tf.startswith("x:") or ago > 500 or kind.startswith("math_") or kind in ("greatest", "least", "count", "countstreak", "change"):
        return None

    def name():
        ints = [int(v) for v in nums]
        if kind in ("open", "high", "low", "close", "volume", "vwap"):
            return kind
        if kind == "obv":
            return "obv"
        if source is not None:
            if source[0] != "term" or source[1] != tf or source[2] != 0 or source[5] is not None:
                return None
            src = source[3]
            if kind in ("sma", "ema", "wma") and src in I.SOURCES:
                return I.param_name("volsma", ints[0]) if src == "volume" and kind == "sma" else I.param_name(kind, ints[0], src=src)
            if kind == "rsi" and src == "close":
                return I.param_name("rsi", ints[0])
            if kind == "roc" and src == "close":
                return I.param_name("roc", ints[0])
            if kind in ("max", "min"):
                key = {("max", "high"): "maxhigh", ("max", "close"): "maxclose", ("min", "low"): "minlow", ("min", "close"): "minclose"}.get((kind, src))
                return I.param_name(key, ints[0]) if key else None
            return None
        if kind in ("atr", "adx", "pdi", "mdi", "cci", "mfi", "willr"):
            return I.param_name(kind, ints[0])
        if kind in ("macd", "macds", "macdh"):
            fast, slow = sorted(ints[:2])
            return I.param_name("macd", fast, slow) if kind == "macd" else I.param_name(kind, fast, slow, ints[2])
        if kind in ("bbu", "bbl"):
            return I.param_name(kind, ints[0], float(nums[1]))
        if kind == "bbm":
            return I.param_name("bbm", ints[0])
        if kind == "supertrend":
            return I.param_name("supertrend", ints[0], float(nums[1]))
        if kind == "stochk":
            return I.param_name("stochk", ints[0], ints[1])
        if kind == "fstochk":
            return I.param_name("stochk", ints[0], 1)
        if kind == "stochd":
            return I.param_name("stochd", ints[0], ints[1], ints[1])
        return None
    try:
        got = name()
    except ValueError:
        return None
    return None if got is None else f"{tf}.{got}" + (f"[{-ago}]" if ago else "")


def _side(n):
    """(field name or number, multiplier) for one side of a row, else None."""
    if n[0] == "num":
        return float(n[1]), None
    f = _field(n)
    if f:
        return f, None
    if n[0] == "*" and n[1][0] == "num" or n[0] in ("*", "/") and n[2][0] == "num":
        num, other = (n[1][1], n[2]) if n[1][0] == "num" else (n[2][1], n[1])
        if num > 0:
            got = _side(other)
            if got and isinstance(got[0], str):
                return got[0], (got[1] or 1.0) * (num if n[0] == "*" else 1 / num)
    return None


def _row(n):
    """The condition as a row of the builder, else None."""
    if n[0] != "cmp" or n[1] == "!=":
        return None
    op, left, right = n[1], _side(n[2]), _side(n[3])
    if left is None or right is None:
        return None
    (lhs, lm), (rhs, rm) = left, right
    if isinstance(lhs, float):
        lhs, rhs, lm, rm, op = rhs, lhs, rm, lm, FLIP[op]
    if lm and not rm and isinstance(rhs, str):                # "1.5 x average < volume" reads better as "volume > 1.5 x average"
        lhs, rhs, lm, rm, op = rhs, lhs, None, lm, FLIP[op]
    cond = {"field": lhs, "op": op, "ref": rhs}
    mult = (rm or 1.0) / (lm or 1.0)
    if isinstance(rhs, float):
        cond["ref"] = round(rhs * mult, 10)
    elif abs(mult - 1) > 1e-12:
        cond["mult"] = round(mult, 10)
    return cond


def parse_chartink(text):
    """{"all": [...], "any": [...], "universe": ...} from a Chartink scan clause. Raises ChartinkError naming the part
    it does not understand."""
    if not isinstance(text, str) or not text.strip():
        raise ChartinkError("paste a Chartink scan clause")
    _brackets(text)
    toks = X.tokens(text)
    seg = [t for t, _, _ in toks if t.startswith("{")]
    universe = ("nse_all" if re.sub(r"\s", "", seg[0]) == "{cash}" else "fno_stocks") if seg else None
    p = X.Parser(text)
    top, spans = [], []

    def part():
        """One condition of the top-level "and" chain, with the text it was written as."""
        start = p.i
        if p.peek() == "(":                                   # brackets round a whole group: its parts are top-level too
            mark = len(top)
            try:
                p.eat()
                chain()
                p.eat(")")
                if not p.after_value() and p.peek() != "or":
                    return
            except ChartinkError:
                pass                                          # it was a bracket of a calculation
            del top[mark:], spans[mark:]
            p.i = start
        node = p.one()
        if p.peek() == "or":
            alts = [node]
            while p.peek() == "or":
                p.eat()
                alts.append(p.both())
            node = ["or", *alts]
        top.append(node)
        spans.append(p.span(start))

    def chain():
        part()
        while p.peek() == "and":
            p.eat()
            part()
    try:
        chain()
    except RecursionError:
        raise ChartinkError("the scan has too many brackets inside each other") from None
    if p.peek() is not None:
        raise ChartinkError(f"could not read the scan from here: '{p.near()}'")
    all_, any_ = [], []
    for node, text_ in zip(top, spans):
        if node[0] == "or" and not any_:
            rows = [_row(x) for x in node[1:]]
            if all(rows):
                any_.extend(rows)
                continue
        all_.append(_row(node) or {"expr": text_})
    if len(any_) == 1:
        all_.append(any_.pop())
    if not all_ and not any_:
        raise ChartinkError("no conditions found")
    return {"all": all_, "any": any_, "universe": universe}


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
    note = None
    if E.company_figures(defn) and frames_fn is None:
        from . import fundamentals as FU
        left = len(FU.stale(syms))
        if left:
            FU.in_background(syms)
            note = (f"Company figures are still being fetched from NSE for {left} of {len(list(syms))} stocks (a few minutes the first time). "
                    "Stocks without them are not listed yet: try again shortly.")
    if frames_fn is None and symbols is None:
        todo = D.extras_wanted(u, syms, tfs)
        if todo:
            D.extras_in_background(todo)
            note = ((note + " ") if note else "") + (f"Prices of {len(todo)} stocks outside the Nifty 500 and F&O are still downloading (some minutes the first time, "
                                                     "then a short top-up each time). Those not downloaded yet are not listed: try again shortly.")
    if E.company_figures(defn) and any(re.search(r"\b(net sales|gross sales|sales|revenue)\b", c.get("expr", "")) for c in list(defn["all"]) + list(defn.get("any") or [])):
        note = ((note + " ") if note else "") + "Sales here are NSE's total income, which includes other income: a little higher than Chartink's net sales."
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
    return {"note": note, "matches": hits[:limit], "count": len(hits), "checked": checked, "missing": missing,
            "scan": defn["scan"], "timeframe": defn["timeframe"], "rows": view(defn)["rows"]}
