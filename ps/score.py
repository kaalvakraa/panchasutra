"""The score: which families of Panchasutra filters agree on a stock, counted once per family and separately
for the long and the short side, and the top 10 with the matched conditions and a plain explanation.

Why families: DMI, RSI, EMA and Ichimoku filters often describe the same trend, so counting filters ("5 of 20")
counts one idea several times. Each filter belongs to one family (the "family" field in the filter file):

  dmi       DMI trend (+DI and -DI crossovers)                 #1, #10, #27, #28
  rsi       RSI range shifts                                   #2, #3
  gfs       GFS: RSI on several timeframes at once             #23 to #26
  ichimoku  Ichimoku cloud breakouts                           #13 to #16
  ema_rsi   EMA 89 with RSI                                    #17, #18
  breakout  multi-indicator breakout and strength              #4, #5, #7, #8, #9, #21
  candles   AK-style reversal candles                          #19, #20
  range     narrow-range setups, no direction (NR4, NR7, NR21) #6, #11, #12

  long score  = the sum over families of w_f x (1 if any bullish filter of the family hit)
  short score = the same for bearish filters
with every weight w_f = 1 until the signal ledger has enough outcomes to weight families by their record.
A stock with both scores above zero is a conflict: both are shown, never netted. The range family is a setup flag
and adds to neither score. Filters marked in_score: false (#22, a price list) count toward neither.

Ranking, in order (the tie-break): more families on the stronger side; a stock without a conflict before one with;
the rank value (each filter ranks its own stocks, for example by ADX or relative volume; a stock's rank value is its
best position in those lists, as a percentile); liquidity (the 20-day average traded value). Each stock shows both
counts, for example "7 filters · 4 families"."""
from sm import market as M

from . import data as D
from . import scanner as SC
from . import store as S
from . import tradable as TR
from . import xai as XAI


FAMILIES = {"dmi": "DMI trend", "rsi": "RSI range shift", "gfs": "GFS multi-timeframe RSI", "ichimoku": "Ichimoku cloud",
            "ema_rsi": "EMA 89 with RSI", "breakout": "multi-indicator breakout", "candles": "AK-style reversal",
            "range": "range squeeze (no direction)"}
SETUP = {"range"}
FAMILY_BY_ID = {1: "dmi", 10: "dmi", 27: "dmi", 28: "dmi", 2: "rsi", 3: "rsi", 23: "gfs", 24: "gfs", 25: "gfs", 26: "gfs",
                13: "ichimoku", 14: "ichimoku", 15: "ichimoku", 16: "ichimoku", 17: "ema_rsi", 18: "ema_rsi", 4: "breakout",
                5: "breakout", 7: "breakout", 8: "breakout", 9: "breakout", 21: "breakout", 19: "candles", 20: "candles",
                6: "range", 11: "range", 12: "range"}
WEIGHTS = {}          # family -> weight; empty means 1 for every family (equal weights until the ledger has outcomes)


def family(f):
    """A filter's family: its own "family" field, or the built-in list for the 28 Panchasutra filters, or the
    filter on its own (an edited or added filter counts as a family of one)."""
    return f.get("family") or FAMILY_BY_ID.get(f["id"]) or f"filter{f['id']}"


def family_label(k):
    return FAMILIES.get(k, k.replace("filter", "filter #"))


def side_scores(filters):
    """filters: [{"bias", "family"}] that hit. -> (long score, short score, {"long": [...], "short": [...], "setup": [...]})."""
    fam = {"long": set(), "short": set(), "setup": set()}
    for f in filters:
        k = f["family"]
        if k in SETUP or f["bias"] not in ("bull", "bear"):
            fam["setup"].add(k)
        else:
            fam["long" if f["bias"] == "bull" else "short"].add(k)
    lng = sum(WEIGHTS.get(k, 1.0) for k in fam["long"])
    sht = sum(WEIGHTS.get(k, 1.0) for k in fam["short"])
    return lng, sht, {k: sorted(v, key=lambda x: list(FAMILIES).index(x) if x in FAMILIES else 99) for k, v in fam.items()}


def _order(a):
    """The tie-break: more families, no conflict, rank value, liquidity, then the name (so the order never wobbles)."""
    return (-a["score"], a["direction"] == "conflict", -a.get("rank_pct", 0.0), -(a.get("liquidity") or 0.0), a["symbol"])


def _percentiles(hits):
    """{(filter id, symbol): where the stock stands in that filter's own ranking, 0 (last) to 1 (first)}."""
    by = {}
    for h in hits:
        if h.get("rank_value") is not None:
            by.setdefault(h["filter_id"], []).append((h["rank_value"], h["symbol"]))
    out = {}
    for fid, xs in by.items():
        xs.sort()
        n = len(xs)
        for i, (_v, sym) in enumerate(xs):
            out[(fid, sym)] = (i + 1) / n if n > 1 else 1.0
    return out


def liquidity(sym, days=20):
    """The average traded value (close x volume) of the last `days` daily bars, in rupees; 0 when not known."""
    try:
        d = D._load(sym, "1d")
        if d is None or not len(d):
            return 0.0
        t = d.iloc[-days:]
        return float((t["close"] * t["volume"]).mean())
    except Exception:
        return 0.0


def direction(lng, sht, setup):
    if lng and sht:
        return "conflict"
    if lng:
        return "long"
    if sht:
        return "short"
    return "setup" if setup else "none"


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


def _fmt(x):
    return f"{x:g}"


def explain(entry):
    """A short explanation from the matched families and conditions alone."""
    sym, fam, n = entry["symbol"], entry["families"], entry["families_of"]
    names = lambda ks: ", ".join(family_label(k) for k in ks)
    if entry["direction"] == "conflict":
        parts = [f"{sym} has a conflict: long score {_fmt(entry['long_score'])} ({names(fam['long'])}) and short score"
                 f" {_fmt(entry['short_score'])} ({names(fam['short'])}), out of {n} {entry['kind_label']} filter families. They are not netted."]
    elif entry["direction"] in ("long", "short"):
        side = entry["direction"]
        parts = [f"{sym}: {side} score {_fmt(entry['score'])} of {n} {entry['kind_label']} filter families ({names(fam[side])}"
                 f" {'agree' if len(fam[side]) > 1 else 'agrees'})."]
    else:
        parts = [f"{sym} shows a setup with no direction yet ({names(fam['setup'])})."]
    if fam["setup"] and entry["direction"] != "setup":
        parts.append(f"Also a {names(fam['setup'])}.")
    parts.append(f"In filters: {entry['matched']} of {entry['of']} that apply ({entry['bull']} bullish, {entry['bear']} bearish).")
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


def _without(stats, hits, took_out):
    """Take the hits of screeners you removed out of a scan's figures per stock."""
    for h in hits:
        f, st = took_out.get(h["filter_id"]), stats.get(h["symbol"])
        if f is None or st is None or not f.get("in_score", True):
            continue
        n = len(h["details"].get("conditions") or [])
        st["matched"] = max(0, (st["matched"] or 0) - 1)
        if h["bias"] in ("bull", "bear"):
            st[h["bias"]] = max(0, (st[h["bias"]] or 0) - 1)
        for k in ("cond_passed", "cond_total"):
            st[k] = max(0, (st[k] or 0) - n)


def top(kind="eod", n=10, scan_id=None, why=False):
    """Top n stocks of the latest scan of `kind` ('eod' or 'intraday'), or 'combined' (latest EOD plus today's
    latest intraday scan, counted together). With `why`, each stock also gets its SHAP explanation (ps.xai)."""
    fl = {f["id"]: f for f in SC.filters(all_=True)}
    took_out = {f["id"]: f for f in SC.removed_filters()}        # removed since the scan: their hits do not count any more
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
        stats = {st["symbol"]: st for st in S.stats(s["id"])}
        _without(stats, hits, took_out)
        hits = [h for h in hits if h["filter_id"] not in took_out]
        for st in stats.values():
            a = agg.setdefault(st["symbol"], {"symbol": st["symbol"], "matched": 0, "bull": 0, "bear": 0, "cond_passed": 0, "cond_total": 0,
                                               "close": st["close"], "rvol": st["rvol"], "filters": [], "near": [], "of": 0,
                                               "fams_of": set(), "extra": {}, "kinds": set()})
            for key in ("matched", "bull", "bear", "cond_passed", "cond_total"):
                a[key] += st[key] or 0
            app = _applicable(st["symbol"], s["kind"], fl.values(), u, members)
            a["of"] += len(app)
            a["fams_of"] |= {family(f) for f in app if family(f) not in SETUP and f["bias"] in ("bull", "bear")}
            a["kinds"].add(s["kind"])
            if st.get("extra"):
                a["extra"] = {**a["extra"], **st["extra"]}
            if a["rvol"] is None:
                a["rvol"] = st["rvol"]
            for nm in st["near"]:
                f = fl.get(nm["filter_id"])
                if f:
                    a["near"].append({"filter_id": f["id"], "title": f["title"], "missing": nm["missing"]})
        pct = _percentiles(hits)
        for h in hits:
            f = fl.get(h["filter_id"])
            if h["symbol"] in agg and (h["filter_id"], h["symbol"]) in pct:
                agg[h["symbol"]]["rank_pct"] = max(agg[h["symbol"]].get("rank_pct", 0.0), pct[(h["filter_id"], h["symbol"])])
            if f and f.get("in_score", True) and h["symbol"] in agg:
                agg[h["symbol"]]["filters"].append({"id": f["id"], "title": f["title"], "bias": f["bias"], "timeframe": f["timeframe"],
                                                    "family": family(f), "conditions": h["details"]["conditions"], "is_new": bool(h["is_new"]),
                                                    "forming": bool(h["details"].get("forming")), "first_seen": h["details"].get("first_seen")})
    rows = [a for a in agg.values() if a["matched"] > 0]
    for a in rows:
        a["long_score"], a["short_score"], a["families"] = side_scores(a["filters"])
        a["score"] = max(a["long_score"], a["short_score"])
        a["direction"] = direction(a["long_score"], a["short_score"], a["families"]["setup"])
        a["families_of"] = len(a.pop("fams_of"))
        a["family_names"] = {k: [family_label(x) for x in v] for k, v in a["families"].items()}
        a["n_filters"] = len(a["filters"])
        a["n_families"] = len(set(a["families"]["long"]) | set(a["families"]["short"]))
        a["counts"] = f"{a['n_filters']} filter{'s' if a['n_filters'] != 1 else ''} · {a['n_families']} famil{'ies' if a['n_families'] != 1 else 'y'}"
        a["tags"] = ["range squeeze"] if "range" in a["families"]["setup"] else []
        a["rank_pct"] = round(a.get("rank_pct", 0.0), 3)
        a["liquidity"] = liquidity(a["symbol"])
    rows.sort(key=_order)
    for prev, a in zip(rows, rows[1:]):
        if prev["score"] == a["score"] and (prev["direction"] == "conflict") == (a["direction"] == "conflict"):
            if prev["rank_pct"] != a["rank_pct"]:
                prev.setdefault("tie_break", f"same families as {a['symbol']}; ahead on rank value")
            elif prev["liquidity"] != a["liquidity"]:
                prev.setdefault("tie_break", f"same families and rank value as {a['symbol']}; ahead on liquidity")
    fno = set(u.get("fno") or [])
    from . import adjust as ADJ
    label = {"eod": "EOD", "intraday": "intraday", "combined": "EOD and intraday"}[kind]
    out = []
    for i, a in enumerate(rows[:n], 1):
        a["rank"] = i
        a["lean"] = _lean(a["bull"], a["bear"])
        a["kind_label"] = label
        a["closeness"] = round(100 * a["cond_passed"] / a["cond_total"]) if a["cond_total"] else None
        ks = a.pop("kinds")
        a["intraday"] = any(f["timeframe"] in ("5m", "15m", "30m", "1h", "1m", "3m", "10m") for f in a["filters"])
        a["trade"] = TR.tag(a["symbol"], a["direction"], "intraday" if ks == {"intraday"} else "eod", fno, a["extra"],
                            ADJ.recent(a["symbol"]))
        a["explanation"] = explain(a)
        if why:
            try:
                a["why"] = XAI.explain(a["symbol"], kind, wait=False)
            except XAI.NotYet:                       # the list does not wait for it: the screens ask again in a moment
                a["why"], a["why_pending"] = None, True
            except Exception as e:
                a["why"] = None
                a["why_error"] = str(e)[:120]
        out.append(a)
    try:
        uni = len(set(u.get("cash") or []) | set(u.get("fno") or []))
    except Exception:
        uni = None
    # coverage: how many stocks each scan checked out of the whole list (end of day: Nifty 500 and F&O)
    scans = [{**s, "universe": uni if s["kind"] == "eod" else None} for s in scans]
    res = {"kind": kind, "scans": scans, "top": out, "ranked": len(rows)}
    if why:
        res["why_pending"] = any(a.get("why_pending") for a in out)
        res["model"] = XAI.summary("eod" if kind == "combined" else kind)
    return res
