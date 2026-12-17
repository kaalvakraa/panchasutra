"""The score: how many Panchasutra filters each stock matches in a scan, and the top 10 with the matched
conditions and a plain-language explanation built from them.

Ranking, in order: filters matched (more is better); then how one-sided the matches are (all bullish or all
bearish beats a mix); then the share of all filter conditions the stock passes (closeness to the filters it
missed); then relative volume. Filters marked in_score: false (#22, a price list rather than a signal) count
as hits but not toward the score."""
from sm import market as M

from . import data as D
from . import scanner as SC
from . import store as S
from . import xai as XAI


def _lean(bull, bear):
    if bull and not bear:
        return "bullish"
    if bear and not bull:
        return "bearish"
    if bull > bear:
        return "mostly bullish"
    if bear > bull:
        return "mostly bearish"
    return "mixed" if bull else "neutral"


def explain(entry):
    """A short explanation from the matched conditions alone."""
    sym, k, n = entry["symbol"], entry["matched"], entry["of"]
    parts = [f"{sym} matches {k} of the {n} {entry['kind_label']} filters that apply to it"]
    if entry["bull"] or entry["bear"]:
        parts[0] += f" ({entry['bull']} bullish, {entry['bear']} bearish), so the setup reads {entry['lean']}."
    else:
        parts[0] += "."
    for f in entry["filters"][:4]:
        conds = "; ".join(c["text"] for c in f["conditions"][:3])
        more = len(f["conditions"]) - 3
        parts.append(f"{f['title']}: {conds}" + (f"; and {more} more conditions." if more > 0 else "."))
    if len(entry["filters"]) > 4:
        parts.append(f"Also matches: {', '.join(f['title'] for f in entry['filters'][4:])}.")
    if entry.get("near"):
        nm = entry["near"][0]
        parts.append(f"Close to {nm['title']} too: only '{nm['missing']}' failed.")
    return " ".join(parts)


def _applicable(sym, kind, fl, u, members=None):
    """Filters of this scan kind that count in the score and whose universe holds `sym`. `members` caches each
    universe's set of symbols, so a scan of hundreds of stocks builds every set once instead of once per stock."""
    if members is None:
        members = {}
    out = []
    for f in fl:
        if f["scan"] != kind or not f.get("in_score", True):
            continue
        m = members.get(f["universe"])
        if m is None:
            m = members[f["universe"]] = set(D.members(u, f["universe"]))
        if sym in m:
            out.append(f)
    return out


def top(kind="eod", n=10, scan_id=None, why=False):
    """Top n stocks of the latest scan of `kind` ('eod' or 'intraday'), or 'combined' (latest EOD plus today's
    latest intraday scan, counted together). With `why`, each stock also gets its SHAP explanation (ps.xai)."""
    fl = {f["id"]: f for f in SC.filters(all_=True)}
    u = D.universe()
    kinds = ["eod", "intraday"] if kind == "combined" else [kind]
    scans = []
    for k in kinds:
        s = S.scans(k, 1)[0] if scan_id is None and S.scans(k, 1) else (next((x for x in S.scans(k, 500) if x["id"] == scan_id), None))
        if s and (k != "intraday" or kind != "combined" or s["as_of"].startswith(M.now_ist().date().isoformat())):
            scans.append(s)
    if not scans:
        return {"kind": kind, "scans": [], "top": []}
    agg = {}
    members = {}
    for s in scans:
        hits = S.hits(s["id"])
        for st in S.stats(s["id"]):
            a = agg.setdefault(st["symbol"], {"symbol": st["symbol"], "matched": 0, "bull": 0, "bear": 0, "cond_passed": 0, "cond_total": 0,
                                               "close": st["close"], "rvol": st["rvol"], "filters": [], "near": [], "of": 0})
            for key in ("matched", "bull", "bear", "cond_passed", "cond_total"):
                a[key] += st[key] or 0
            a["of"] += len(_applicable(st["symbol"], s["kind"], fl.values(), u, members))
            if a["rvol"] is None:
                a["rvol"] = st["rvol"]
            for nm in st["near"]:
                f = fl.get(nm["filter_id"])
                if f:
                    a["near"].append({"filter_id": f["id"], "title": f["title"], "missing": nm["missing"]})
        for h in hits:
            f = fl.get(h["filter_id"])
            if f and f.get("in_score", True) and h["symbol"] in agg:
                agg[h["symbol"]]["filters"].append({"id": f["id"], "title": f["title"], "bias": f["bias"], "timeframe": f["timeframe"],
                                                    "conditions": h["details"]["conditions"], "is_new": bool(h["is_new"])})
    rows = [a for a in agg.values() if a["matched"] > 0]
    rows.sort(key=lambda a: (-a["matched"], -abs(a["bull"] - a["bear"]), -(a["cond_passed"] / a["cond_total"] if a["cond_total"] else 0),
                             -(a["rvol"] or 0), a["symbol"]))
    label = {"eod": "EOD", "intraday": "intraday", "combined": "EOD and intraday"}[kind]
    out = []
    for i, a in enumerate(rows[:n], 1):
        a["rank"] = i
        a["lean"] = _lean(a["bull"], a["bear"])
        a["kind_label"] = label
        a["closeness"] = round(100 * a["cond_passed"] / a["cond_total"]) if a["cond_total"] else None
        a["explanation"] = explain(a)
        if why:
            try:
                a["why"] = XAI.explain(a["symbol"], kind)
            except Exception as e:
                a["why"] = None
                a["why_error"] = str(e)[:120]
        out.append(a)
    res = {"kind": kind, "scans": scans, "top": out, "ranked": len(rows)}
    if why:
        res["model"] = XAI.summary("eod" if kind == "combined" else kind)
    return res
