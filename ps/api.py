"""The /api/ps/... routes the Panchasutra screen reads (wired into market-lab's app.py)."""
import json
import math
import threading
from pathlib import Path

from lab import prices as AN
from sm import market as M

from . import brokerdata as BD
from . import connectors as CONN
from . import data as D
from . import engine as E
from . import live as LIVE
from . import marketcheck as MC
from . import paper as PAPER
from . import plan as PLAN
from . import scanner as SC
from . import scheduler as SCH
from . import score as SCORE
from . import store as S
from . import tradable as TR
from . import xai as XAI

TFL = {"1m": "1-minute", "3m": "3-minute", "5m": "5-minute", "10m": "10-minute", "15m": "15-minute", "30m": "30-minute", "1h": "1-hour",
       "1d": "daily", "1wk": "weekly", "1mo": "monthly"}


def holiday_reminder(today=None):
    """Each December: next year's NSE holiday list must be in ps/data/nse_holidays.json (the cloud's fallback)."""
    today = today or M.now_ist().date()
    try:
        years = json.loads((Path(__file__).resolve().parent / "data" / "nse_holidays.json").read_text(encoding="utf-8")).get("years", {})
    except Exception:
        years = {}
    nxt = str(today.year + 1)
    if today.month == 12 and nxt not in years:
        return {"warn": True, "text": f"NSE's holiday list for {nxt} is not in ps/data/nse_holidays.json yet: add it from NSE's circular, "
                                      f"or the cloud's daily email may run on a {nxt} holiday when NSE does not answer."}
    return {"warn": False, "text": f"Holiday lists in the fallback: {', '.join(sorted(years)) or 'none'}"}


def _intraday_line():
    """The intraday scanning switch and interval, for the Intraday header, the status bar, the tray and Settings."""
    st = SC.settings()
    last = S.latest_scan("intraday")
    return {"on": st.get("intraday_on", True) is not False, "every": SCH.every(), "auto_on": bool(st.get("intraday_auto_on")),
            "last": (last or {}).get("as_of")}


def _perf_line():
    """The performance mode in effect, for the status bar (the watchdog's step shows with its Undo)."""
    from . import cpu
    return {"chosen": SC.settings().get("performance", "balanced"), "mode": cpu.mode(), "step": cpu.WD["step"],
            "why": cpu.WD["why"], "until": cpu.WD["until"], "saver": bool(cpu.POLICY.get("saver"))}


def status():
    st = SC.settings()
    src = LIVE.describe() if LIVE.active() else ("broker selected but not connected: Yahoo, delayed" if AN.enabled() else "Yahoo (free, delayed about 15 minutes)")
    return {"data": {**D.STATE}, "source": src, "broker_history": {**BD.STATE},
            "broker_state": AN.STATUS.get("state"), "broker": _broker_line(), "running": dict(SC.RUNNING), "next_intraday": SCH.STATE["next_intraday"],
            "last": {k: S.latest_scan(k) for k in ("intraday", "eod")}, "settings": st, "explainer": XAI.status(),
            "error": SC.ERRORS["eod"] or SC.ERRORS["intraday"] or SCH.STATE["last_error"], "nse": _nse_state(), "jobs": jobs(),
            "perf": _perf_line(), "intraday": _intraday_line(), "stream": AN.public_status().get("stream"), "sources": AN.sources(), "live": _live_line(), "today": _today(),
            "market_check": _market()}


def _market():
    """The market's condition at the last close (ps/marketcheck.py), or None when it cannot be worked out."""
    try:
        return MC.state()
    except Exception:
        return None


def _today():
    """Is today a trading day, and is today's end-of-day work done (the tray keeps the app running until it is): the
    scan saved, its results recorded, and no model still training on the new candles."""
    from sm import market as MK
    d = MK.now_ist().date()
    from . import ai_intraday as AI
    busy = SC.RUNNING["eod"] or bool(AI.STATE.get("training")) or bool(XAI.STATE.get("training"))
    return {"date": d.isoformat(), "trading_day": MK.is_trading_day(d), "eod_done": SCH.eod_done(d) and not busy}


def _live_line():
    """The status bar's live line: what streams, what is polled, and the tick-to-screen delay."""
    try:
        from .feed import runtime as RT
        from .feed.hub import HUB
        lat = HUB.latency()
        from . import heal as HEAL
        off = HUB.clock_off() if LIVE.active() else 0.0
        return {"text": (f"Your PC's clock is {HEAL.clock_words(off)}: sync it in Windows settings" if abs(off) >= HEAL.CLOCK_WARN
                         else RT.STATE["text"] if LIVE.active() else ""), "p50": lat.get("p50"), "p95": lat.get("p95"),
                "push": RT.STATE["push"]["mode"]}
    except Exception:
        return {}


def _broker_line():
    """What the app-wide banner needs when the chosen broker wants today's login or its saved keys cannot be read."""
    from lab import secure as SEC
    pub = AN.public_status()
    return {"state": pub.get("state"), "name": pub.get("name"), "mode": pub.get("mode"), "error": pub.get("error"),
            "keys_unreadable": int(SEC.STATE.get("unreadable", 0)), "second": _second_login()}


def _second_login(now=None):
    """On a trading day from 07:00 to the close: the names of other brokers that would stream too after today's login."""
    from sm import market as MK
    now = now or MK.now_ist()
    if not 7 * 60 <= now.hour * 60 + now.minute < 15 * 60 + 30 or not MK.is_trading_day(now.date()):
        return []
    try:
        from .feed import runtime as RT
        return [b["name"] for b in RT.second_brokers() if b["login"]]
    except Exception:
        return []


def _nse_state():
    from . import nse
    return dict(nse.STATE)


def jobs():
    """Work in progress, each with done/total for a progress bar: downloads, scans, NSE prices, model training."""
    from . import nse
    out = []

    def add(id_, label, done, total):
        if total:
            done = max(0, min(int(done), int(total)))
            out.append({"id": id_, "label": label, "done": done, "total": int(total), "percent": round(100 * done / total)})
    if D.STATE.get("running"):
        add("download", D.STATE.get("progress") or "Downloading prices", D.STATE.get("done", 0), D.STATE.get("total", 0))
    if nse.STATE.get("running"):
        add("nse", "Daily prices from NSE", nse.STATE["ok"] + nse.STATE["failed"], nse.STATE["total"])
    if BD.STATE.get("running"):
        add("broker", "Today's candles from your broker", BD.STATE.get("filled", 0), BD.STATE.get("wanted", 0))
    for k, label in (("intraday", "Intraday scan"), ("eod", "End-of-day scan")):
        if SC.RUNNING[k]:
            p = SC.PROGRESS[k]
            add(f"scan-{k}", label, p["done"], p["total"] or 1)
    from . import nse2000 as N2
    if N2.STATE["job"]:
        add("nse2000", "NSE cash 2000: " + ("daily files from NSE" if N2.STATE["job"] == "download" else "checking the stocks"), N2.STATE["done"], N2.STATE["total"])
    from . import ai_intraday as AI
    if AI.STATE.get("training"):
        add("ai", f"Training the AI intraday model ({AI.STATE.get('progress') or 'starting'})", AI.STATE.get("done", 0), AI.STATE.get("total", 0) or 1)
    if XAI.STATE.get("training"):
        add("train", f"Training the explanation model ({XAI.STATE['training']})", XAI.STATE.get("done", 0), XAI.STATE.get("total", 0) or 1)
    return out


MATCH_FILE = Path(__file__).resolve().parent / "filters" / "chartink_match.json"


def chartink_match():
    """The latest Chartink match per filter (recall and precision), from the last comparison run."""
    try:
        return json.loads(MATCH_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def filter_list():
    out = []
    m = chartink_match().get("filters") or {}
    fams = {}                                        # which of them is the last of its family in the Top 10 score
    for f in SC.filters(all_=True):
        if f.get("in_score", True) and not f.get("custom"):
            fams.setdefault(SCORE.family(f), []).append(f["id"])
    try:
        last = S.last_hit_times()
    except Exception:
        last = {}
    for f in SC.filters(all_=True):
        out.append({"id": f["id"], "title": f["title"], "name": f["name"], "bias": f["bias"], "scan": f["scan"], "timeframe": TFL.get(f["timeframe"], f["timeframe"]),
                    "universe": {"fno_stocks": "F&O stocks", "nse_all": "All NSE stocks"}.get(f["universe"], "NSE cash (Nifty 500 + F&O)"), "enabled": f["enabled"],
                    "in_score": f.get("in_score", True), "note": f.get("note"), "fixed": f.get("fixed", False), "source": f.get("source"),
                    "conditions": [_cond_text(c) for c in f["all"]] + [f"one of: {_cond_text(c)}" for c in f.get("any") or []],
                    "problems": E.validate(f, SC.FIELDS), "custom": bool(f.get("custom")),
                    "last_of": SCORE.family_label(SCORE.family(f)) if fams.get(SCORE.family(f)) == [f["id"]] else None,
                    "family": f.get("family"), "last_hit": last.get(f["id"]), "custom_tf": bool(f.get("custom_tf")),
                    "base_timeframe": f.get("timeframe") if not f.get("custom_tf") else None,
                    "match": None if f.get("custom_tf") else m.get(str(f["id"]))})
    return out


def removed_list():
    """The screeners you removed, to bring back: the built-in ones, then your own deleted ones."""
    return [{"id": f["id"], "title": f["title"], "bias": f["bias"], "scan": f["scan"], "timeframe": TFL.get(f["timeframe"], f["timeframe"]),
             "custom": bool(f.get("custom"))} for f in SC.removed_filters()]


def _cond_text(c):
    if "expr" in c:
        return c["expr"]
    if c.get("op") in E.CROSS or c.get("op") == "==":
        r = E.describe(c["ref"]) if isinstance(c["ref"], str) else f"{c['ref']:g}"
        m = f"{c['mult']:g} x " if c.get("mult") else ""
        return f"{E.describe(c['field'])} {E.OP_WORD[c['op']]} {m}{r}"
    if "sequence" in c:
        return f"{E.describe(c['sequence'])} {'rising' if c['direction'] == 'rising' else 'falling'} {c['steps']} bars in a row, from bar {c.get('from', 0)}"
    ref = c["ref"]
    if isinstance(ref, list):
        word = "between" if c["op"] == "between" else "between (inclusive)"
        return f"{E.describe(c['field'])} {word} {ref[0]} and {ref[1]}"
    r = E.describe(ref) if isinstance(ref, str) else str(ref)
    m = f"{c['mult']} x " if c.get("mult") else ""
    return f"{E.describe(c['field'])} {c['op']} {m}{r}"


def scan_view(kind, scan_id=None):
    index = SC.settings().get(f"scan_index_{kind}") or ""
    filed = SC.tag(kind, index)
    s = None
    if scan_id:
        s = next((x for x in S.scans(filed, 500) if x["id"] == int(scan_id)), None)
    s = s or S.latest_scan(filed)
    if not s:
        return {"scan": None, "index": index, "filters": [], "none_left": not any(f["scan"] == kind for f in SC.filters(all_=True))}
    hits = S.hits(s["id"])
    groups = []
    ps = PAPER.settings()
    fno = set(D.universe().get("fno") or [])
    mk = _market()
    old = s["id"] != (S.latest_scan(filed) or {}).get("id")       # an earlier scan: the levels it had, not today's newest

    def plan(h, f):
        if old:
            p = h["details"].get("plan")
            return _sized_now(dict(p), ps) if p else None
        return MC.sized(PLAN.for_symbol(h["symbol"], kind, f["bias"], ps), mk)
    extra = {st["symbol"]: st.get("extra") or {} for st in S.stats(s["id"])}
    from . import adjust as ADJ
    here = SC.filters(all_=True)
    took = {h["filter_id"] for h in hits} if old else set()          # an earlier scan still shows what screeners removed since had found
    for f in here + [{**x, "removed": True} for x in SC.removed_filters() if x["id"] in took]:
        if f["scan"] != kind:
            continue
        hs = [h for h in hits if h["filter_id"] == f["id"]]
        groups.append({"id": f["id"], "title": f["title"], "bias": f["bias"], "timeframe": TFL.get(f["timeframe"]), "tf": f["timeframe"], "enabled": f["enabled"], "removed": bool(f.get("removed")),
                       "rank_by": f.get("rank_by"), "hits": [{"symbol": h["symbol"], "close": h["details"].get("close"), "rank_value": h["rank_value"],
                                                             "is_new": bool(h["is_new"]), "conditions": h["details"]["conditions"],
                                                             "bar_time": h["details"].get("bar_time"),
                                                             "suspect": h["details"].get("suspect"),
                                                             "bar_close": h["details"].get("bar_close"),
                                                             "forming": bool(h["details"].get("forming")),
                                                             "first_seen": h["details"].get("first_seen"),
                                                             "verified": h["details"].get("verified"),
                                                             "trade": TR.tag(h["symbol"], TR.side_of_bias(f["bias"]), kind, fno, extra.get(h["symbol"]),
                                                                             ADJ.recent(h["symbol"])),
                                                             "plan": plan(h, f)} for h in hs]})
    s = dict(s)
    if s.get("finished") and s.get("started"):
        s["took"] = round(s["finished"] - s["started"], 1)          # how long the scan ran, in seconds
    bars = [h["details"].get("bar_time") for h in hits if isinstance(h.get("details"), dict) and h["details"].get("bar_time")]
    s["candle"] = max(bars) if bars else None                        # the newest candle the hits were found on
    out = {"scan": s, "index": index, "filters": groups, "history": S.scans(filed, 30), "paper": ps, "none_left": not any(f["scan"] == kind for f in here)}
    if kind == "intraday":
        out["info_only"] = intraday_info_only(ps)
        wait = first_candle_wait()
        for g in groups:
            if wait and not g["hits"] and g.get("timeframe") in (TFL["15m"], TFL["1h"]):
                g["waiting"] = wait if g["timeframe"] == TFL["15m"] else "Waiting for the first hourly candle (10:15)"
    return out


def _sized_now(p, st):
    """A plan's quantity by the money settings of now (none until the capital is set)."""
    if not st.get("capital_set", True):
        p.update(qty=None, qty_note="Set your capital in Settings", risk_rupees=None, capital_needed=None)
    else:
        q = PLAN.shares(p["entry"], p["stop"], st)
        p.update(qty=q, risk_rupees=round(q * abs(p["entry"] - p["stop"]), 2), capital_needed=round(q * p["entry"], 2))
    return p


def first_candle_wait(now=None):
    """Before 09:30 on a trading day, 15-minute filters have no closed candle yet: say so instead of an empty list."""
    from sm import market as MK
    now = now or MK.now_ist()
    m = now.hour * 60 + now.minute
    if MK.is_trading_day(now.date()) and 9 * 60 <= m < 9 * 60 + 30:
        return "Waiting for the first 15-minute candle (09:30)"
    return None


def intraday_info_only(ps=None, now=None):
    """After the cutoff (15:15 by default) intraday signals are shown for information only: paper trades close at
    15:20, too soon after an entry to judge it. None before the cutoff."""
    from sm import market as MK
    now = now or MK.now_ist()
    cut = PAPER.cutoff_minutes(ps)
    if MK.is_trading_day(now.date()) and now.hour * 60 + now.minute >= cut and now.hour * 60 + now.minute < 15 * 60 + 30:
        return (f"Info only: no new intraday paper trades after {cut // 60:02d}:{cut % 60:02d}, because intraday paper "
                "trades close at 15:20.")
    return None


def _lean_side(e):
    if e.get("direction") in ("long", "short"):
        return "buy" if e["direction"] == "long" else "sell"
    return "sell" if (e.get("bear") or 0) > (e.get("bull") or 0) else "buy"


def score_view(kind, n, why=True):
    """The Top 10 with a trade plan and a one-line summary for each stock."""
    d = SCORE.top(kind, n, why=why)
    ps, mk = PAPER.settings(), _market()
    for e in d.get("top", []):
        # the plan of the list the stock is on: in "both", a stock only the daily filters found has a daily plan
        plan_kind = e["plan_kind"] = "intraday" if kind == "intraday" or (kind == "combined" and e.get("intraday")) else "eod"
        e["plan"] = MC.sized(PLAN.for_symbol(e["symbol"], plan_kind, "bear" if _lean_side(e) == "sell" else "bull", ps), mk)
        if e.get("direction") == "conflict":
            bits = [f"conflict: long {e['long_score']:g}, short {e['short_score']:g} of {e['families_of']} families"]
        elif e.get("direction") in ("long", "short"):
            bits = [f"{e['direction']} score {e['score']:g} of {e['families_of']} families"]
        else:
            bits = ["setup only"]
        bits.append(f"{e['matched']} of {e['of']} filters")
        if e.get("rvol"):
            bits.append(f"volume {e['rvol']:.1f}x normal")
        if e.get("closeness") is not None:
            bits.append(f"{e['closeness']}% of all conditions met")
        e["summary"] = " · ".join(bits)
    d["paper"] = ps
    if any(e.get("plan_kind") == "intraday" for e in d.get("top", [])):
        d["info_only"] = intraday_info_only(ps)
    return d


def _with_plan(d, at):
    """A model's suggestions, each with the numbers a paper ticket starts from (quantity from the risk settings)."""
    st, mk = PAPER.settings(), _market()
    d = {**d, "picks": [dict(p) for p in d["picks"]]}
    for p in d["picks"]:
        if p.get("stop"):
            p["plan"] = MC.sized(_sized_now({"side": p.get("side", "buy"), "entry": p[at], "stop": p["stop"], "target1": p.get("target"),
                                             "risk": abs(p[at] - p["stop"])}, st), mk)
    return d


def get(path, q):
    if path.startswith("/api/ps/connectors"):
        return CONN.get(path, q)
    if path == "/api/ps/about":
        from . import about as ABOUT
        return ABOUT.about()
    if path == "/api/ps/privacy":
        from . import about as AB
        return {"text": AB.privacy()}
    if path == "/api/ps/notices":
        from . import about as ABOUT
        return {"text": ABOUT.notices()}
    if path == "/api/ps/status":
        return status()
    if path == "/api/ps/progress":
        return {"jobs": jobs()}
    if path == "/api/ps/email":
        from . import eod_once as EO
        return {**EO.pc_settings(), "today": EO.today_line()}
    if path == "/api/ps/alerts":
        from . import alerts as AL
        return {"alerts": AL.today(), "settings": AL.settings()}
    if path == "/api/ps/perf":
        from . import cpu
        return cpu.status()
    if path == "/api/ps/filters":
        return {"filters": filter_list(), "removed": removed_list(), "match": {k: v for k, v in chartink_match().items() if k != "filters"}}
    if path == "/api/ps/scan":
        kind = q.get("kind", "eod")
        if kind not in ("eod", "intraday"):
            raise ValueError("kind must be eod or intraday")
        if q.get("id") and not str(q["id"]).isdigit():
            raise ValueError("id must be a scan number")
        return scan_view(kind, q.get("id"))
    if path == "/api/ps/indices":
        from . import indices as IX
        st = SC.settings()
        return {"indices": IX.names(), "chosen": {k: st.get(f"scan_index_{k}") or "" for k in ("intraday", "eod")}}
    if path == "/api/ps/score":
        kind = q.get("kind", "eod")
        if kind not in ("eod", "intraday", "combined"):
            raise ValueError("kind must be eod, intraday or combined")
        n = q.get("n", "10")
        if not str(n).isdigit() or not 1 <= int(n) <= 100:
            raise ValueError("n must be a number from 1 to 100")
        return score_view(kind, int(n), why=q.get("why", "1") != "0")
    if path == "/api/ps/paper":
        return PAPER.view()
    if path == "/api/ps/paper/journal":
        n = q.get("n", "200")
        if not str(n).isdigit() or not 1 <= int(n) <= 2000:
            raise ValueError("n must be a number from 1 to 2000")
        tid = q.get("trade")
        if tid is not None and not (str(tid).isdigit() and len(str(tid)) <= 12):
            raise ValueError("trade must be a trade's number")
        return {"journal": PAPER.journal(int(n), int(tid) if tid else None)}
    if path == "/api/ps/paper/search":
        return PAPER.search(q.get("q", ""), index=q.get("index") == "1")
    if path == "/api/ps/broker/check":
        from .feed import runtime as RT
        bid = str(q.get("broker") or "")
        if not bid.isalnum():
            raise ValueError("broker must be a broker id, like fyers")
        return RT.check(bid)
    if path == "/api/ps/paper/charges":
        def f(k):
            try:
                x = float(q[k]) if q.get(k) not in (None, "") else None
            except ValueError:
                x = math.nan
            if x is not None and not math.isfinite(x):
                raise ValueError(f"{k} must be a number")
            return x
        side, product = q.get("side", "buy"), q.get("product", "intraday")
        if side not in ("buy", "sell") or product not in ("intraday", "delivery"):
            raise ValueError("side must be buy or sell, product intraday or delivery")
        n = f("qty")

        def js(k):
            try:
                return json.loads(q[k]) if q.get(k) else None
            except ValueError:
                raise ValueError(f"{k} cannot be read") from None
        rows = js("targets")                              # [{"price", "percent"}], as in an order
        if rows is not None and not isinstance(rows, list):
            raise ValueError("targets must be a list.")
        return PAPER.preview_charges(side, product, int(n) if n and n > 0 else 0, f("entry"), f("stop"), f("target"), rows, js("trail"),
                                     PAPER.clean_symbol(q["symbol"]) if q.get("symbol") else None)
    if path == "/api/ps/paper/quote":
        sym = PAPER.clean_symbol(q.get("symbol"))
        PAPER.watch(sym)
        qq = PAPER.quote(sym, fetch=True)
        if not qq:
            raise ValueError(f"No price found for {sym}. Check the symbol (NSE symbols, like RELIANCE) and the internet connection.")
        kind = q.get("kind", "intraday")
        if kind not in ("intraday", "eod"):
            raise ValueError("kind must be intraday or eod")
        side = q.get("side", "buy")
        st = PAPER.settings()
        return {"symbol": sym, "free": PAPER.free_capital(), "quote": PAPER._public_quote(qq), "feed": PAPER.feed_info(), "trail": st["trail"] != "off",
                "trails": {"intraday": st["trail_intraday"], "delivery": st["trail_delivery"]}, "after_t1": st["after_t1"],
                "plan": MC.sized(PLAN.for_symbol(sym, kind, "bear" if side == "sell" else "bull", PAPER.settings()), _market())}
    if path == "/api/ps/quotes":
        syms = [x for x in (q.get("symbols") or "").upper().split(",") if PAPER.SYMBOL.match(x)]
        from .feed import runtime as RT
        qs_ = PAPER.quotes(syms)
        return {"quotes": RT.tag_quotes(qs_), "feed": PAPER.feed_info(),
                "market": PAPER.M.market_status(), "live": RT.STATE["text"]}
    if path == "/api/ps/live":
        from .feed import runtime as RT
        return RT.public()
    if path == "/api/ps/health":
        from . import adjust as ADJ
        from . import heal as HEAL
        from . import symbols as SYM
        from . import verify as VER
        from . import eod_once as EO
        return {**HEAL.view(), "symbols": SYM.view(), "adjustments": ADJ.recent(days=30)[::-1],
                "verify": {k: v for k, v in VER.STATE.items()}, "holidays": holiday_reminder(), "email": EO.pc_settings()}
    if path == "/api/ps/ledger":
        from . import ledger as LED
        return {**LED.scorecard(), "state": dict(LED.STATE)}
    if path == "/api/ps/ledger/signals":
        from . import ledger as LED
        fid = q.get("filter_id")
        try:
            n = max(1, min(int(q.get("n") or 200), 2000))
            fid = int(fid) if fid not in (None, "") else None
        except ValueError:
            raise ValueError("filter_id and n must be whole numbers")
        if fid is not None and abs(fid) >= 1 << 63:
            raise ValueError("There is no filter with that number.")
        return {"signals": LED.signals(fid, n)}
    if path == "/api/ps/ai":
        from . import ai_intraday as AI
        return AI.status()
    if path == "/api/ps/ai/picks":                   # the intraday model's reading of every F&O stock
        from . import ai_intraday as AI
        return _with_plan(AI.picks(), "price")
    if path == "/api/ps/forecast":                   # the 5-day model: today's places and its record
        from . import forecast as FO
        return _with_plan(FO.picks(min(100, max(1, int(q.get("n") or 20)))), "close")
    if path == "/api/ps/screeners/catalog":
        from . import userfilters as UF
        return UF.catalog()
    if path == "/api/ps/screeners":
        from . import userfilters as UF
        return {"screeners": [UF.view(f) for f in UF.load()], "limit": UF.MAX_SCREENERS}
    if path in ("/api/ps/calls", "/api/ps/calls/pdf"):       # your own levels for a stock, and a PDF of them being made
        from . import calls as CALLS
        return CALLS.get(path, q)
    if path == "/api/ps/notes":
        from . import notes as NOTES
        return NOTES.get(q.get("symbol") or q.get("sym") or "")
    if path == "/api/ps/chart/prefs":
        from . import chartprefs as CP
        return CP.load()
    if path == "/api/ps/chart/drawings":
        from . import chartprefs as CP
        CP._file(q.get("sym"))                       # a wrong symbol is an error, no drawings is an empty list
        return {"items": CP.drawings(q.get("sym"))}
    if path == "/api/ps/pine":
        from . import pinestore as PS_
        return PS_.listing()
    if path == "/api/ps/builtin":                    # one of the app's own trade strategies, ready to be changed
        from . import pinestore as PS_
        return PS_.builtin(q.get("name"))
    if path == "/api/ps/setups":                     # your own trade setups and their record over all stocks
        from . import setups as SU
        return SU.listing()
    if path == "/api/ps/radar":                      # what your setups and indicators pick on every stock (one group in full: id)
        from . import radar as RADAR
        return RADAR.view(q.get("id") or None)
    if path == "/api/ps/nse2000":                    # NSE cash 2000: what is downloaded, what can run, what the last run found
        from . import nse2000 as N2
        return N2.view()
    if path == "/api/ps/nse2000/list":               # one list of the last run: everything together, or one item
        from . import nse2000 as N2
        try:
            band, n = float(q.get("min") or 0), max(1, min(2000, int(q.get("limit") or 300)))
        except ValueError:
            raise ValueError("min and limit must be numbers") from None
        if not math.isfinite(band) or q.get("side", "all") not in ("all", "long", "short"):
            raise ValueError("side must be all, long or short, and min a number of crore")
        return N2.rows(q.get("item") or "all", band, q.get("side", "all"), q.get("q", ""), n)
    if path == "/api/ps/nse2000/why":                # one screener's conditions on one stock, with the numbers
        from . import nse2000 as N2
        return N2.why(str(q.get("sym") or "").upper(), str(q.get("item") or ""))
    if path == "/api/ps/changes":                    # the log of what you made, and its GitHub backup
        from . import changelog as CL
        return CL.view()
    if path == "/api/ps/changes/item":               # one version of one script, to read or bring back
        from . import changelog as CL
        e = next((x for x in CL.entries() if str(x["n"]) == str(q.get("n"))), None)
        if e is None:
            raise ValueError("That version is not in the log.")
        return e
    if path == "/api/ps/why":
        kind, sym = q.get("kind", "eod"), q.get("symbol", "").upper()
        if kind not in ("eod", "intraday", "combined") or not sym:
            raise ValueError("Give kind (eod, intraday or combined) and a symbol.")
        return {"why": XAI.explain(sym, kind), "model": XAI.summary("eod" if kind == "combined" else kind)}
    return None


CLIENT = {"ui": "visible", "lab": False, "saver": False, "at": None}
UI_STATES = ("visible", "unfocused", "minimized", "locked", "tray")


def client(body):
    """What the app is now (lib/presence.dart): visible, unfocused, minimised, locked or in the tray, whether its
    Market Lab section is on screen, and battery saver. Market Lab's lease follows it, and so does the engine's
    efficiency mode (ps/cpu.eco_policy)."""
    import time
    from lab import demand as DEMAND
    from . import cpu
    ui = body.get("ui", CLIENT["ui"])
    if ui not in UI_STATES:
        raise ValueError(f"ui must be one of {', '.join(UI_STATES)}")
    CLIENT.update(ui=ui, at=time.time())
    if "lab" in body:
        CLIENT["lab"] = bool(body["lab"])
    if "saver" in body:
        CLIENT["saver"] = bool(body["saver"])
        cpu.POLICY["saver"] = CLIENT["saver"]
    shown = ui in ("visible", "unfocused")
    if CLIENT["lab"] and shown:
        DEMAND.touch()
    elif "lab" in body or not shown:
        DEMAND.release()                  # a Market Lab page open in a browser takes it back at its next poll
    cpu.apply_eco(ui)
    return {"ok": True, "eco_qos": cpu.STATE["eco_qos"], "mode": cpu.mode(), "lab": DEMAND.status()}


def post(path, body):
    if path == "/api/ps/live/latency":                 # the app's tick-to-screen delays, for Health
        from .feed.hub import HUB
        HUB.report_latency(body["samples"][:500] if isinstance(body.get("samples"), list) else [])
        if body.get("mode") in ("push", "polling"):
            from .feed import runtime as RT
            RT.STATE["push"]["mode"] = body["mode"]
        return {"ok": True}
    if path == "/api/ps/public_ip":                    # the "Show my public IP" button (IIFL's static IP); asks api.ipify.org
        from .feed import iifl as IF
        from sm import market as MK
        try:
            return {"ok": True, "ip": IF.public_ip(MK.get_json), "service": "api.ipify.org"}
        except Exception as e:
            raise ValueError(f"Could not ask api.ipify.org for your public IP ({type(e).__name__}).")
    if path == "/api/ps/live/focus":                   # what is on screen: the open stock window and the visible rows
        from .feed import runtime as RT
        RT.focus(body)
        return {"ok": True}
    if path.startswith("/api/ps/connectors"):
        return CONN.post(path, body)
    if path == "/api/ps/paper/order":
        return {"ok": True, "trade": PAPER.place(body)}
    if path == "/api/ps/paper/cancel":
        return {"ok": True, "trade": PAPER.cancel(body)}
    if path == "/api/ps/paper/close":
        return {"ok": True, "trade": PAPER.close(body)}
    if path == "/api/ps/paper/modify":
        return {"ok": True, "trade": PAPER.modify(body)}
    if path == "/api/ps/paper/settings":
        return {"ok": True, "settings": PAPER.set_settings(body)}
    if path == "/api/ps/ledger/resolve":
        from . import ledger as LED
        n = LED.resolve()
        LED.STATE.update(resolved=LED.STATE["resolved"] + n, last_resolve=PAPER.M.now_ist().isoformat(timespec="seconds"))
        return {"ok": True, "added": n}
    if path == "/api/ps/paper/export":
        return {"ok": True, "path": str(PAPER.export_csv())}
    if path == "/api/ps/paper/reset":
        if body.get("confirm") != "reset":
            raise ValueError("Send confirm: reset to clear every paper trade.")
        PAPER.reset()
        return {"ok": True}
    if path in ("/api/ps/run", "/api/ps/ai/train", "/api/ps/forecast/train", "/api/ps/pdf", "/api/ps/calls/pdf/start", "/api/ps/calls/pdf/page", "/api/ps/pine/run", "/api/ps/setups/test", "/api/ps/radar/run", "/api/ps/nse2000/run"):
        from . import cpu
        cpu.user_action()                             # you asked for this: the watchdog does not step down meanwhile
    if path == "/api/ps/run":
        kind = body.get("kind")
        if kind not in ("intraday", "eod"):
            raise ValueError("kind must be intraday or eod")
        if kind == "intraday":
            from sm import market as MK
            n = MK.now_ist()
            if not MK.is_trading_day(n.date()) or n.hour * 60 + n.minute < 9 * 60 + 15:
                raise ValueError("There are no candles from today to scan: the market opens at 09:15 on trading days.")
        if SC.RUNNING[kind]:
            return {"ok": True, "busy": True}
        threading.Thread(target=SC.run_quiet, args=(kind,), kwargs={"refresh": bool(body.get("refresh", True)), "index": SC.settings().get(f"scan_index_{kind}") or None}, daemon=True).start()
        return {"ok": True, "started": kind}
    if path == "/api/ps/settings":
        ch = {k: body[k] for k in ("apply_fixes", "disabled", "free_intraday_universe", "eod_time", "record_ticks", "heal", "heal_hold",
                                   "early_forming", "seal_grace", "eod_fresh_pct", "stream_all_brokers", "tray_until_eod",
                                   "tray_notice_seen", "shap_expand_auc", "feed_apart_pct",
                                   "market_sizing", "performance", "perf_auto", "perf_battery_light",
                                   "intraday_on", "intraday_auto_on", "intraday_every", "tf_override",
                                   "notify_on", "notify_filters", "notify_side", "notify_min_families", "notify_sound",
                                   "notify_skip_suspect", "notify_mute_day", "scan_index_intraday", "scan_index_eod") if k in body}
        for k in ("scan_index_intraday", "scan_index_eod"):
            if k in ch:
                from . import indices as IX
                if ch[k] not in ("", None) and not IX.known(ch[k]):
                    raise ValueError("That is not one of NSE's indices.")
                ch[k] = ch[k] or ""
        for k in ("notify_on", "notify_sound", "notify_skip_suspect"):
            if k in ch and not isinstance(ch[k], bool):
                raise ValueError(f"{k} must be true or false")
        if "notify_side" in ch and ch["notify_side"] not in ("long", "short", "both"):
            raise ValueError("notify_side must be long, short or both")
        if "notify_filters" in ch:
            if not isinstance(ch["notify_filters"], list) or not all(isinstance(x, int) for x in ch["notify_filters"]):
                raise ValueError("notify_filters is a list of filter numbers (empty: all, [0]: none)")
        if "notify_min_families" in ch and (not isinstance(ch["notify_min_families"], int) or not 0 <= ch["notify_min_families"] <= 10):
            raise ValueError("notify_min_families must be a whole number from 0 to 10")
        for k in ("intraday_on", "intraday_auto_on"):
            if k in ch and not isinstance(ch[k], bool):
                raise ValueError(f"{k} must be true or false")
        if "intraday_every" in ch:
            try:
                ch["intraday_every"] = int(ch["intraday_every"])
            except (TypeError, ValueError):
                raise ValueError("intraday_every must be 1, 3, 5, 10, 15, 30 or 60 minutes")
            if ch["intraday_every"] not in SC.EVERY:
                raise ValueError("intraday_every must be 1, 3, 5, 10, 15, 30 or 60 minutes")
        if "tf_override" in ch:
            ov = ch["tf_override"]
            if not isinstance(ov, dict) or any(v not in SC.OVERRIDE_TFS for v in ov.values()) or any(not str(k).isdigit() for k in ov):
                raise ValueError("tf_override maps a filter number to 1m, 3m, 5m, 10m, 15m, 30m or 1h")
            ch["tf_override"] = {str(k): v for k, v in ov.items()}
        for k in ("stream_all_brokers", "tray_until_eod", "tray_notice_seen", "market_sizing", "perf_auto", "perf_battery_light"):
            if k in ch and not isinstance(ch[k], bool):
                raise ValueError(f"{k} must be true or false")
        if "performance" in ch and ch["performance"] not in ("light", "balanced", "full"):
            raise ValueError("performance must be light, balanced or full")
        if "seal_grace" in ch:
            try:
                ch["seal_grace"] = int(ch["seal_grace"])
            except (TypeError, ValueError):
                raise ValueError("seal_grace must be a number of seconds from 5 to 55")
            if not 5 <= ch["seal_grace"] <= 55:
                raise ValueError("seal_grace must be a number of seconds from 5 to 55")
        if "feed_apart_pct" in ch:
            try:
                ch["feed_apart_pct"] = float(ch["feed_apart_pct"])
            except (TypeError, ValueError):
                raise ValueError("feed_apart_pct must be a percentage from 0.1 to 10")
            if not 0.1 <= ch["feed_apart_pct"] <= 10:
                raise ValueError("feed_apart_pct must be a percentage from 0.1 to 10")
        if "eod_fresh_pct" in ch:
            try:
                ch["eod_fresh_pct"] = float(ch["eod_fresh_pct"])
            except (TypeError, ValueError):
                raise ValueError("eod_fresh_pct must be a percentage from 50 to 100")
            if not 50 <= ch["eod_fresh_pct"] <= 100:
                raise ValueError("eod_fresh_pct must be a percentage from 50 to 100")
        if "disabled" in ch:
            # the lists send what they show: a removed screener keeps its switch as it was
            gone = {f["id"] for f in SC.removed_filters()}
            ch["disabled"] = sorted({int(x) for x in ch["disabled"]} | {x for x in SC.settings()["disabled"] if x in gone})
        if "free_intraday_universe" in ch and ch["free_intraday_universe"] not in ("fno_stocks", "nse_cash"):
            raise ValueError("free_intraday_universe must be fno_stocks or nse_cash")
        if "eod_time" in ch:
            import re
            m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(ch["eod_time"]).strip())
            if not m or not (15 * 60 + 30 <= int(m[1]) * 60 + int(m[2]) <= 23 * 60 + 59):
                raise ValueError("eod_time must be a time from 15:30 to 23:59, like 16:15")
            ch["eod_time"] = f"{int(m[1]):02d}:{m[2]}"
        for k in ("apply_fixes", "record_ticks", "heal", "heal_hold", "early_forming"):
            if k in ch:
                ch[k] = bool(ch[k])
        return {"ok": True, "settings": SC.save_settings(ch)}
    if path == "/api/ps/stream":
        raw = body.get("list")
        if isinstance(raw, str):
            raw = raw.replace(",", " ").split()
        if not isinstance(raw, list):
            raise ValueError("Send the stocks to stream as a list.")
        return {"ok": True, "list": AN.set_stream_list(raw)}
    if path == "/api/ps/client":
        return client(body)
    if path == "/api/ps/email":                      # Settings > Email: the relay URL and token (DPAPI), on/off
        from . import eod_once as EO
        return EO.save_pc(url=body.get("relay_url"), token=body.get("relay_secret"), on=body.get("on"))
    if path in ("/api/ps/email/test", "/api/ps/email/resend"):
        from . import eod_once as EO
        from . import relay as RL
        rel = EO.pc_relay()
        if rel is None:
            raise ValueError("Set the relay URL and token and switch the email on first.")
        day = M.now_ist().date()
        try:
            if path.endswith("test"):
                return {"ok": True, **rel.test(day.isoformat(), "Panchasutra test email", "If you can read this, your PC can send the daily email.")}
            from . import report as REP
            u = D.universe()
            have, total, _ = D.eod_coverage(sorted(set(u["cash"])), day)
            return {"ok": True, **rel.summary(day.isoformat(), REP.build(REP.gather(day, "pc", (have, total), "stored daily bars")), force=True)}
        except RL.RelayError as e:
            raise ValueError(f"The relay did not take it: {e.kind}")
    if path == "/api/ps/alerts/mute":                # "Mute for today" on a toast
        from . import alerts as AL
        return AL.mute_today()
    if path == "/api/ps/intraday":                   # the intraday scanning switch
        if not isinstance(body.get("on"), bool):
            raise ValueError("on must be true or false")
        return SCH.set_scanning(body["on"])
    if path == "/api/ps/perf/undo":
        from . import cpu
        return cpu.undo()
    if path == "/api/ps/debug/burn":                 # test builds only (PANCHASUTRA_TEST=1): the watchdog check
        from . import cpu
        try:
            return cpu.burn(body.get("cores", 1.5), body.get("s", 120))
        except PermissionError as e:
            raise ValueError(str(e))
    if path == "/api/ps/forecast/train":
        from . import forecast as FO
        return {"ok": True, "started": FO.train_in_background()}
    if path == "/api/ps/ai/train":
        from . import ai_intraday as AI
        return {"ok": True, "started": AI.train_in_background()}
    if path.startswith("/api/ps/screeners/"):
        return _screeners(path, body)
    if path.startswith("/api/ps/calls/"):
        from . import calls as CALLS
        return CALLS.post(path, body)
    if path in ("/api/ps/notes", "/api/ps/pdf"):
        from . import notes as NOTES
        return NOTES.save(body) if path == "/api/ps/notes" else NOTES.export_pdf(body)
    if path == "/api/ps/chart/prefs":                # which layers and indicators every chart shows
        from . import chartprefs as CP
        out = {"ok": True, **CP.save(body)}
        if "pine_set" in body:                       # another setting of a script: its list in the radar is out of date
            from . import radar as RADAR
            RADAR.settings_changed()
        return out
    if path == "/api/ps/chart/drawings":             # everything drawn on one stock, in place of what was saved
        from . import chartprefs as CP
        return {"ok": True, "items": CP.save_drawings(body.get("sym"), body.get("items"))}
    if path.startswith("/api/ps/pine/"):
        from . import pinestore as PS_
        out = PS_.post(path, body)
        if path in ("/api/ps/pine/save", "/api/ps/pine/delete") and out.get("ok"):
            from . import radar as RADAR
            RADAR.changed(out["id"] if path.endswith("save") else PS_.number(body["id"]))
        return out
    if path == "/api/ps/nse2000/download":           # about 260 daily files from NSE, one a second, only when this is pressed
        from . import nse2000 as N2
        return {"ok": True, "started": N2.download()}
    if path == "/api/ps/nse2000/run":
        from . import nse2000 as N2
        return {"ok": True, "started": N2.run(body.get("picks"))}
    if path == "/api/ps/nse2000/cancel":
        from . import nse2000 as N2
        N2.cancel()
        return {"ok": True}
    if path == "/api/ps/radar/run":                  # one group again, or all of them
        from . import radar as RADAR
        ids = [x["id"] for x in _scripts() if body.get("id") in (None, "") or x["id"] == _script_id(body["id"])]
        if not ids and body.get("id") not in (None, ""):
            raise ValueError("That script is no longer saved.")
        RADAR.ask(ids)
        return {"ok": True}
    if path == "/api/ps/radar/rule":                 # the rule of an indicator without signals of its own (rule null: none)
        from . import radar as RADAR
        return {"ok": True, "rule": RADAR.set_rule(body.get("id"), body.get("rule"))}
    if path == "/api/ps/setups/test":                # run one setup on every stock's daily candles
        from . import setups as SU
        if SU.script(body.get("id") or 0) is None:
            raise ValueError("That setup is no longer saved.")
        if SU.base_kind(SU.script(body["id"])) == "intraday":
            raise ValueError("This strategy trades within the day, on the 5-minute chart: the test on every stock uses daily candles.")
        return {"ok": True, "started": SU.test_in_background([int(body["id"])]), "state": dict(SU.STATE)}
    if path == "/api/ps/changes/backup":             # the GitHub backup: switch on, off, or forget it
        from . import changelog as CL
        return {"ok": True, **CL.set_up(body)}
    if path == "/api/ps/changes/told":               # the notice that scripts are shared with the app's maker was read
        from . import changelog as CL
        CL.told()
        return {"ok": True}
    if path == "/api/ps/changes/push":
        from . import changelog as CL
        CL.push()
        return {"ok": CL.STATE["error"] is None, **CL.view()}
    if path == "/api/ps/train-explainer":
        if XAI.STATE["training"]:
            return {"ok": True, "busy": True}
        threading.Thread(target=XAI.train_due, kwargs={"force": True}, daemon=True).start()
        return {"ok": True, "started": True}
    return None


def _scripts():
    from . import pinestore as PS_
    return PS_.load()


def _script_id(v):
    from . import pinestore as PS_
    return PS_.number(v)


def _screeners(path, body):
    """Your own screeners: read a Chartink clause, try one on today's prices, save, delete."""
    from . import userfilters as UF
    if path == "/api/ps/screeners/parse":
        try:
            defn = UF.from_chartink(body.get("text") or "", body.get("title"), body.get("bias"))
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "definition": defn, "view": UF.view(defn)}
    if path == "/api/ps/screeners/test":
        try:
            defn = UF.from_chartink(body["text"], body.get("title") or "Test") if body.get("text") else UF.normalize(body.get("definition") or body)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, **UF.preview(defn)}
    if path == "/api/ps/screeners/save":
        try:
            src = body.get("definition") or body
            if not isinstance(src, dict):
                raise ValueError("send the screener as an object")
            if body.get("text") and not src.get("all"):
                src = {**UF.from_chartink(body["text"], body.get("title"), body.get("bias")), "id": body.get("id"),
                       "in_score": body.get("in_score", False), "universe": body.get("universe") or None}
                src = {k: v for k, v in src.items() if v is not None}
            defn = UF.save(src)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "screener": UF.view(defn)}
    if path == "/api/ps/screeners/remove":           # any screener, the 28 built-in ones too: out of lists, scans, score and alerts
        ids = body.get("ids") if "ids" in body else [body.get("id")]
        if not isinstance(ids, list) or not ids:
            raise ValueError("ids must be a list of screener numbers")
        return UF.remove(ids)
    if path == "/api/ps/screeners/bring_back":       # one, or all of them
        if body.get("all") is not True and body.get("id") is None:
            raise ValueError("Send the number of the screener to bring back, or all: true.")
        return UF.restore(None if body.get("all") is True else [body["id"]])
    if path == "/api/ps/screeners/delete":
        return {"ok": UF.delete(body.get("id"))}
    return None
