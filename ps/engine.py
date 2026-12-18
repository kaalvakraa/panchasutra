"""Evaluate a filter definition against indicator tables, one stock at a time.

A reference is "<timeframe>.<field>" with an optional bar offset: "d.rsi14", "m15.close[-1]", "h1.mdi14[-1]".
Timeframes: m15 (15 minutes), h1 (1 hour), d (daily), w (weekly), mo (monthly). [0] is the latest bar of that
timeframe, [-1] the bar before it, and so on.

Conditions (all must hold):
  {"field": ref, "op": ">"|"<"|">="|"<=", "ref": ref-or-number, "mult": optional number}
  {"field": ref, "op": "between", "ref": [lo, hi]}          lo < x < hi
  {"field": ref, "op": "between_incl", "ref": [lo, hi]}     lo <= x <= hi
  {"sequence": ref, "from": -1, "steps": 5, "direction": "rising"|"falling"}
      'steps' comparisons in a row going back from bar 'from': falling means each bar is lower than the one before it.

Every check returns the numbers it used, so a hit can always be explained and audited."""
import math
import re

REF = re.compile(r"^(m15|h1|d|w|mo)\.([a-z0-9_]+)(?:\[(-?\d+)\])?$")
TF_NAME = {"m15": "15-min", "h1": "1-hour", "d": "daily", "w": "weekly", "mo": "monthly"}
OPS = {">": lambda a, b: a > b, "<": lambda a, b: a < b, ">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b}
LABEL = {"pdi14": "+DI(14)", "mdi14": "-DI(14)", "adx14": "ADX(14)", "rsi14": "RSI(14)", "rsi15": "RSI(15)", "ema20": "EMA(20)",
         "ema50": "EMA(50)", "ema89_high": "EMA(89) of highs", "ema89_low": "EMA(89) of lows", "macd": "MACD line", "macds": "MACD signal",
         "conversion": "Ichimoku conversion line", "base": "Ichimoku base line", "span_a": "span A", "span_b": "span B",
         "cloud_top": "cloud top", "cloud_bottom": "cloud bottom", "vwap": "VWAP", "range": "range (high - low)",
         "min_range_prev3": "narrowest range of the 3 bars before", "min_range_prev6": "narrowest range of the 6 bars before",
         "min_range_prev20": "narrowest range of the 20 bars before", "range_pos": "close position in the bar's range",
         "vol_sma5": "5-bar average volume", "vol_sma20": "20-bar average volume", "max_high10": "10-bar highest high",
         "min_low10": "10-bar lowest low", "first_low": "first 15-min candle's low", "first_high": "first 15-min candle's high",
         "rvol": "relative volume"}


class MissingData(Exception):
    pass


def parse(ref):
    m = REF.match(ref)
    if not m:
        raise ValueError(f"bad reference: {ref}")
    off = int(m.group(3) or 0)
    if off > 0:
        raise ValueError(f"bad reference: {ref} (a filter can only look at the latest bar or earlier ones)")
    return m.group(1), m.group(2), off


def describe(ref):
    tf, field, off = parse(ref)
    name = LABEL.get(field, field)
    when = "" if off == 0 else (" one bar earlier" if off == -1 else f" {-off} bars earlier")
    return f"{TF_NAME[tf]} {name}{when}"


def value(frames, ref):
    tf, field, off = parse(ref)
    f = frames.get(tf)
    if f is None or not len(f) or field not in f:
        raise MissingData(ref)
    i = len(f) - 1 + off
    if i < 0:
        raise MissingData(ref)
    v = f[field].iloc[i]
    if v is None or (isinstance(v, float) and math.isnan(v)):
        raise MissingData(ref)
    return float(v)


def _num(x):
    return round(x, 2) if abs(x) < 1e6 else round(x)


def check(frames, cond):
    """One condition -> {"ok": bool|None, "text": "...", "values": {...}}. ok is None when data is missing."""
    try:
        if "sequence" in cond:
            ref, start, steps, up = cond["sequence"], int(cond.get("from", 0)), int(cond["steps"]), cond["direction"] == "rising"
            tf, field, _ = parse(ref)
            vals = [value(frames, f"{tf}.{field}[{start - k}]") for k in range(steps + 1)]
            ok = all((vals[k] > vals[k + 1]) if up else (vals[k] < vals[k + 1]) for k in range(steps))
            word = "rose" if up else "fell"
            return {"ok": ok, "text": f"{describe(f'{tf}.{field}')} {word} {steps} bars in a row before the latest bar",
                    "values": {"series_newest_first": [_num(v) for v in vals]}}
        lhs = value(frames, cond["field"])
        op, ref = cond["op"], cond["ref"]
        if op in ("between", "between_incl"):
            lo, hi = float(ref[0]), float(ref[1])
            ok = (lo <= lhs <= hi) if op == "between_incl" else (lo < lhs < hi)
            return {"ok": ok, "text": f"{describe(cond['field'])} {_num(lhs)} between {lo:g} and {hi:g}",
                    "values": {"lhs": _num(lhs), "lo": lo, "hi": hi}}
        mult = float(cond.get("mult", 1))
        if isinstance(ref, str):
            rhs_raw = value(frames, ref)
            rhs_txt = describe(ref)
        else:
            rhs_raw, rhs_txt = float(ref), f"{float(ref):g}"
        rhs = rhs_raw * mult
        ok = OPS[op](lhs, rhs)
        m = f"{mult:g} x " if mult != 1 else ""
        return {"ok": ok, "text": f"{describe(cond['field'])} {_num(lhs)} {op} {m}{rhs_txt} {_num(rhs)}",
                "values": {"lhs": _num(lhs), "rhs": _num(rhs)}}
    except MissingData as e:
        return {"ok": None, "text": f"not enough data for {e}", "values": {}}


def apply_fix(flt):
    """The definition with its known-quirk fix applied (see the filter's 'fix' entry)."""
    fx = (flt.get("fix") or {}).get("replace_refs")
    if not fx:
        return flt
    out = dict(flt)
    out["all"] = [{**c, "ref": fx.get(c.get("ref"), c.get("ref"))} if isinstance(c.get("ref"), str) else c for c in flt["all"]]
    return out


def evaluate(frames, flt):
    """-> {"match": bool, "passed": n, "total": n, "conditions": [...], "missing": bool}"""
    res = [check(frames, c) for c in flt["all"]]
    passed = sum(1 for r in res if r["ok"])
    missing = any(r["ok"] is None for r in res)
    return {"match": bool(res) and passed == len(res), "passed": passed, "total": len(res), "conditions": res, "missing": missing}


def refs(flt):
    """Every reference a filter reads (used to know which timeframes to build)."""
    out = set()
    for c in flt["all"]:
        if "sequence" in c:
            out.add(c["sequence"])
            continue
        out.add(c["field"])
        if isinstance(c.get("ref"), str):
            out.add(c["ref"])
    return out


def timeframes(flt):
    return {parse(r)[0] for r in refs(flt)}


def validate(flt, fields):
    """Problems with a definition, as a list of plain sentences (empty when it is fine)."""
    errs = []
    for k in ("name", "all", "timeframe"):
        if k not in flt:
            errs.append(f"missing '{k}'")
    for c in flt.get("all", []):
        try:
            if "sequence" in c:
                parse(c["sequence"])
                if c.get("direction") not in ("rising", "falling"):
                    errs.append("sequence direction must be rising or falling")
                continue
            parse(c["field"])
            if c.get("op") not in list(OPS) + ["between", "between_incl"]:
                errs.append(f"unknown op {c.get('op')}")
            if isinstance(c.get("ref"), str):
                parse(c["ref"])
        except (ValueError, KeyError) as e:
            errs.append(str(e))
    for r in (refs(flt) if not errs else []):
        if parse(r)[1] not in fields:
            errs.append(f"unknown field in {r}")
    return errs
