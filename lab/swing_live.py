"""Swing system live: trades for the daily chart, tomorrow's buy list and the model portfolio's open
positions, refreshed after each close; plus the research summary for the Lab panel."""
import json
import time
from datetime import datetime

import numpy as np
import pandas as pd

from sm import market as M
from . import bars as B
from . import swing as S
from . import swing_pf as P
from . import trail as T

CAND = {"strat": "VCP tightening break", "exit": "rr3_40", "k": 10,
        "label": "VCP tightening break · Nifty above 200-DMA · 3R / 40 days",
        "rules": ["Universe: Nifty 500 + F&O stocks, delivery (CNC), longs only",
                  "Market filter: buy only while Nifty closes above its 200-day average",
                  "Stock trend: close > 200 SMA, 50 SMA > 200 SMA, 20 EMA > 50 SMA",
                  "Setup: within 8% of the 52-week high, the last 10 days' range under 3.6 × ATR (tightening)",
                  "Trigger: close above the 10-day high on volume ≥ 1.3 × the 50-day average; buy next day's open",
                  "Stop: under the 10-day low (−0.3 ATR); target 3 × risk; exit after 40 trading days at the latest",
                  "Up to 10 positions of 10% each; when several trigger, take the strongest vs Nifty (63-day relative strength) first"]}
OUT = M.DATA / "swing_summary.json"
STATE = {"live": None, "t": 0}
LIVE_FILE = M.DATA / "swing_live.json"      # the last scan, so a restart does not scan the whole universe again
EXIT_NAMES = {"smart": "Smart trailing stop", "trail3": "3-ATR trailing stop", "ema20": "close under 20 EMA", "rr2_20": "2R or 20 days", "rr3_40": "3R or 40 days",
              "time5": "5 days", "time10": "10 days", "mr5": "close above 5 SMA"}


def _whole(p, now):
    """The file was written after today's closing prices came out, or not today (nothing of today is in it)."""
    at = datetime.fromtimestamp(p.stat().st_mtime, M.IST)
    return at.date() != now.date() or at.hour * 60 + at.minute >= 15 * 60 + 45


def _load(sym):
    p = B.path(sym, "1d")
    now = M.now_ist()
    out = now.hour * 60 + now.minute >= 15 * 60 + 45             # today's closing prices are out
    if not p.exists() or time.time() - p.stat().st_mtime > 18 * 3600 or (out and not _whole(p, now)):
        try:
            B.save(sym, "1d", B.download(sym, "1d"))
        except Exception:
            pass
    d = B.load(sym, "1d")
    if d is None:
        return None
    d = d[d.volume > 0]
    d = d[~d.index.duplicated(keep="last")]
    if len(d) and d.index[-1].date() == now.date() and not (out and _whole(p, now)):
        d = d.iloc[:-1]                      # today's candle is not finished: the rules read closing prices
    return d


def setup_state(f):
    """Where the latest close stands in the VCP setup: forming (tight near highs, waiting for the trigger),
    triggered (fired at this close), or nothing."""
    i = f["n"] - 1
    h, l, c, atr = f["h"], f["l"], f["c"], f["atr"]
    hh10, ll10 = float(h[i - 9:i + 1].max()), float(l[i - 9:i + 1].min())
    tight = (hh10 - ll10) < 3.6 * atr[i]
    near = c[i] >= 0.92 * f["hh252"][i] if np.isfinite(f["hh252"][i]) else False
    trend = bool(f["uptrend"][i])
    base = {"close": round(float(c[i]), 2), "atr_pct": round(float(atr[i] / c[i] * 100), 2), "rs63": round(float(f["rs63"][i]), 1) if np.isfinite(f["rs63"][i]) else None,
            "from_high": round(float((c[i] / f["hh252"][i] - 1) * 100), 1) if np.isfinite(f["hh252"][i]) else None, "trend": trend, "tight": bool(tight), "near_high": bool(near),
            "mkt_up": bool(f["mkt_up"][i])}
    if trend and near and tight:
        trig = hh10 + 0.05
        stop = ll10 - 0.3 * atr[i]
        r = trig - stop
        return {**base, "state": "FORMING", "trigger": round(trig, 2), "stop": round(float(stop), 2), "target": round(float(trig + 3 * r), 2),
                "risk_pct": round(float(r / trig * 100), 2), "dist_pct": round(float((trig / c[i] - 1) * 100), 2),
                "vol_need": round(float(1.3 * f["vavg"][i]), 0) if np.isfinite(f["vavg"][i]) else None}
    return {**base, "state": "NONE"}


def trades_for(sym, strat=None, exit_mode=None, nifty=None):
    strat = strat if strat in S.STRATS else CAND["strat"]
    exit_mode = exit_mode if exit_mode in S.EXITS else CAND["exit"] if strat == CAND["strat"] else "trail3"
    d = _load(sym)
    if d is None or len(d) < 260:
        return {"trades": [], "note": "Not enough daily history for a swing read."}
    f = S.features(d, nifty if nifty is not None else S.nifty_table())
    sig, stop = S.STRATS[strat][0](f)
    sig = np.asarray(sig, bool)
    sig[:220] = False
    ts = np.asarray(d.index.tz_convert("UTC").tz_localize(None).values.astype("datetime64[s]").astype("int64"))
    out, busy, n = [], -1, f["n"]
    for i in np.nonzero(sig)[0]:
        if i <= busy or not np.isfinite(stop[i]):
            continue
        if i == n - 1:      # fired on the latest close: buy at the next open
            e, r = f["c"][i], f["c"][i] - stop[i]
            if r > 0:
                out.append({"side": 1, "t_in": int(ts[i]) + 86400, "p_in": round(float(e), 2), "stop": round(float(stop[i]), 2),
                            "target": round(float(e + 3 * r), 2) if exit_mode == "rr3_40" else round(float(e + 2 * r), 2) if exit_mode == "rr2_20" else None,
                            "status": "SIGNAL", "mkt_up": bool(f["mkt_up"][i]), "rs63": round(float(f["rs63"][i]), 1)})
            continue
        ie = i + 1
        e = f["o"][ie]
        r = e - stop[i]
        if r <= 0 or r / e > 0.25:
            continue
        j, px = S.follow(f, ie, stop[i], exit_mode)
        busy = j
        maxd = S.MAX_DAYS[exit_mode]
        live = j == n - 1 and j - ie + 1 < maxd and abs(px - f["c"][j]) < 1e-9
        tgt = {"rr2_20": e + 2 * r, "rr3_40": e + 3 * r}.get(exit_mode)
        g = (px - e) / e
        net = g - S.COST
        trail = {}
        if live:                                 # where the smart trailing stop stands on this open trade tomorrow
            path = T.follow(f["o"], f["h"], f["l"], f["c"], f["atr"], ie, stop[i], 1, n - 1, S.COST)
            best = float(max(e, f["h"][ie:].max()))
            now = T.move(1, float(e), float(r), float(path[3][-1]), best, float(f["atr"][-1]), S.COST)
            trail = {"trail": round(float(now), 2), "trail_note": T.note(1, float(e), float(r), float(now), best),
                     "trail_out": path[2] in ("stop", "trail")}
        out.append({**trail, "side": 1, "t_in": int(ts[ie]), "p_in": round(float(e), 2), "stop": round(float(stop[i]), 2),
                    "target": round(float(tgt), 2) if tgt else None, "t_out": int(ts[j]), "p_out": round(float(px), 2),
                    "R": round(float(net * e / r), 2), "pct": round(float(net * 100), 2), "days": int(j - ie + 1),
                    "status": "OPEN" if live else "CLOSED", "mkt_up": bool(f["mkt_up"][i]), "rs63": round(float(f["rs63"][i]), 1)})
    closed = [x for x in out if x["status"] == "CLOSED"]
    rs = [x["R"] for x in closed]
    state = setup_state(f) if strat == CAND["strat"] else None
    if state is not None and out and out[-1]["status"] in ("SIGNAL", "OPEN"):
        more = ("trail", "trail_note") if exit_mode == "smart" and "trail" in out[-1] else ()
        state = {**state, "state": out[-1]["status"], **{k: out[-1][k] for k in ("p_in", "stop", "target", *more)}}
    return {"sym": sym, "tf": "1d", "state": state, "days_held": [x["days"] for x in closed], "strat": strat, "exit": exit_mode, "exit_name": EXIT_NAMES[exit_mode], "swing": True,
            "candidate": strat == CAND["strat"] and exit_mode == CAND["exit"], "cost_pct": round(S.COST * 100, 3), "trades": out,
            "summary": {"n": len(rs), "win": round(100 * np.mean([x > 0 for x in rs]), 1) if rs else None,
                        "avgR": round(float(np.mean(rs)), 3) if rs else None, "totR": round(float(np.sum(rs)), 1) if rs else 0,
                        "pct": round(float(np.sum([x["pct"] for x in closed])), 1) if closed else 0}}


def scan(log=print):
    """Tomorrow's buy list and the open positions of the candidate, over the whole universe."""
    nifty = S.nifty_table()
    sig, opn, forming, recent = [], [], [], []
    cut = time.time() - 15 * 86400
    syms = [p.stem for p in sorted((B.ROOT / "1d").glob("*.pkl")) if p.stem not in S.SKIP]
    for s in syms:
        try:
            r = trades_for(s, CAND["strat"], CAND["exit"], nifty)
        except Exception:
            continue
        for t in r["trades"]:
            if t["status"] == "SIGNAL":
                sig.append({**t, "sym": s})
            elif t["status"] == "OPEN" and t["mkt_up"]:
                opn.append({**t, "sym": s})
            elif t["status"] == "CLOSED" and t["t_in"] >= cut:
                recent.append({**t, "sym": s})
        st = r.get("state") or {}
        if st.get("state") == "FORMING":
            forming.append({**st, "sym": s})
    n = nifty.dropna()
    up = bool(n.c.iloc[-1] > n.sma200.iloc[-1])
    STATE["live"] = {"time": int(time.time()), "nifty": round(float(n.c.iloc[-1]), 1), "nifty_200": round(float(n.sma200.iloc[-1]), 1),
                     "mkt_up": up, "signals": sorted(sig, key=lambda x: -x["rs63"]), "open": sorted(opn, key=lambda x: -x["t_in"]),
                     "forming": sorted(forming, key=lambda x: x["dist_pct"]), "recent": sorted(recent, key=lambda x: -x["t_in"])}
    log(f"swing scan: {len(forming)} forming, {len(sig)} signals, {len(opn)} open, market {'up' if up else 'down'}")
    try:
        tmp = LIVE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(STATE["live"], default=float))
        tmp.replace(LIVE_FILE)
    except OSError:
        pass
    return STATE["live"]


def _saved(now):
    """The last scan, if it was made after the latest 16:00 (the evening scan is tomorrow's list), else None."""
    try:
        d = json.loads(LIVE_FILE.read_text())
    except (OSError, ValueError):
        return None
    edge = now.replace(hour=16, minute=0, second=0, microsecond=0)
    if now < edge:
        edge -= pd.Timedelta(days=1)
    return d if d.get("time", 0) >= edge.timestamp() else None


def build_summary():
    """Research numbers for the Lab (run after python -m lab.swing)."""
    from . import swing_an as A
    t = pd.read_pickle(B.ROOT.parent / "swing_trades.pkl")
    ew_i, _ = A.ew_index()
    T, tt = A.table(t, ew_i)
    rows = {}
    for (s, x), r in T.iterrows():
        cur = rows.get(s)
        if cur is None or r["excess%"] > cur["excess"]:
            rows[s] = {"exit": x, "exit_name": EXIT_NAMES[x], "n": int(r.n), "win": float(r["win%"]), "net": float(r["net%"]), "excess": float(r["excess%"]),
                       "days": float(r.days), "IS": float(r.IS_net), "OOS": float(r.OOS_net), "OOS_exc": float(r.OOS_exc),
                       "years": {int(y): float(r[y]) for y in (2022, 2023, 2024, 2025, 2026) if y in r and np.isfinite(r[y])}}
    working = {k: v for k, v in rows.items() if v["excess"] >= 0.25 and v["OOS_exc"] > 0 and v["net"] > 0}
    removed = sorted(set(rows) - set(working))
    profile, best = stock_profile(t)
    O, C = P.panels()
    start = "2022-11-01"
    m = (t.strat == CAND["strat"]) & (t.exit == CAND["exit"]) & t.mkt_up
    e, log = P.simulate(t[m], O, C, k=CAND["k"], start=start)
    nb, ew = P.bench(C, start)
    nt = S.nifty_table()
    regime = [[str(k), bool(nt.c.get(k, np.nan) > nt.sma200.get(k, np.nan))] for k in e.dropna().index]
    skipped = t[(t.strat == CAND["strat"]) & (t.exit == CAND["exit"]) & ~t.mkt_up & (pd.to_datetime(t.d_in) >= pd.Timestamp(start))]
    e_nf, _ = P.simulate(t[(t.strat == CAND["strat"]) & (t.exit == CAND["exit"])], O, C, k=CAND["k"], start=start)   # same system, no market filter
    def curve(x):
        x = x.dropna()
        return [[str(k), round(float(v / x.iloc[0] * 100), 2)] for k, v in x.items()]
    out = {"exits_tested": list(S.EXITS), "built": pd.Timestamp.now().isoformat(timespec="minutes"), "cost_pct": round(S.COST * 100, 3), "stocks": int(t.sym.nunique()),
           "trades": int(len(t)), "strategies": working, "removed": removed, "profile": profile, "best_stocks": best, "cls_mtime": (M.DATA / "classification.json").stat().st_mtime if (M.DATA / "classification.json").exists() else 0, "candidate": {**CAND, "metrics": P.metrics(e.copy()), "nifty": P.metrics(nb.copy()),
           "ew": P.metrics(ew.copy()), "curve": curve(e), "regime": regime, "skipped": {"n": int(len(skipped)), "avg": round(float(skipped.net.mean()), 2) if len(skipped) else None},
           "nofilter": P.metrics(e_nf.copy()),
           "curve_nifty": curve(nb), "curve_ew": curve(ew), "trades": int(len(log)),
           "win": round(float((log.pnl > 0).mean() * 100), 1) if len(log) else None},
           "robust": []}
    OUT.write_text(json.dumps(out, default=float))
    return out


def stock_profile(t):
    """Which kinds of stocks the system's own trades (VCP, 3R/40d, market filter on) worked best in."""
    v = t[(t.strat == CAND["strat"]) & (t.exit == CAND["exit"]) & t.mkt_up].copy()
    try:
        cls = json.loads((M.DATA / "classification.json").read_text())
    except Exception:
        cls = {}
    v["sector"] = v.sym.map(lambda x: (cls.get(x) or {}).get("sector") or "Other")
    mc = v.sym.map(lambda x: ((cls.get(x) or {}).get("mcap") or 0) / 1e7)
    v["size"] = np.where(mc >= 50000, "Large cap (₹50k cr+)", np.where(mc >= 15000, "Mid cap (₹15–50k cr)", np.where(mc > 0, "Small cap (< ₹15k cr)", "Unknown")))
    v["liq"] = pd.cut(v.val_cr, [0, 10, 30, 100, 1e9], labels=["Turnover < ₹10 cr/day", "₹10–30 cr/day", "₹30–100 cr/day", "₹100 cr+/day"])
    v["vol"] = pd.cut(v.risk, [0, 6, 9, 13, 100], labels=["Tight base (risk < 6%)", "Risk 6–9%", "Risk 9–13%", "Wide base (risk > 13%)"])
    v["rsb"] = pd.cut(v.rs63, [-999, 0, 15, 30, 999], labels=["Weaker than Nifty", "RS 0–15", "RS 15–30", "RS 30+ (leaders)"])
    out = {}
    for col, title in (("sector", "Sector"), ("size", "Company size"), ("liq", "Liquidity"), ("vol", "Base width"), ("rsb", "Strength vs Nifty (3 months)")):
        g = v.groupby(col, observed=True).agg(n=("net", "size"), avg=("net", "mean"), win=("net", lambda x: (x > 0).mean() * 100))
        g = g[(g.n >= (25 if col == "sector" else 40)) & ~g.index.astype(str).isin(["Other", "Unknown"])].sort_values("avg", ascending=False)
        out[title] = [{"k": str(k), "n": int(r.n), "avg": round(float(r.avg), 2), "win": round(float(r.win), 1)} for k, r in g.iterrows()]
    s = v.groupby("sym").agg(n=("net", "size"), avg=("net", "mean"), tot=("net", "sum"), win=("net", lambda x: (x > 0).mean() * 100))
    s = s[s.n >= 4].sort_values(["avg"], ascending=False).head(40)
    best = [{"sym": k, "n": int(r.n), "avg": round(float(r.avg), 2), "tot": round(float(r.tot), 1), "win": round(float(r.win), 1),
             "sector": (cls.get(k) or {}).get("sector", "")} for k, r in s.iterrows()]
    return out, best


BUILD = {"running": False, "error": None, "tried": 0.0}
BUILD_DAYS = 7                 # the research is made again when it is a week old


def build_due(now=None):
    """The swing research (backtest and leaderboard) is missing or a week old."""
    if BUILD["running"] or (now or time.time()) - BUILD["tried"] < 3600:
        return False
    try:
        d = json.loads(OUT.read_text())
        old = time.time() - OUT.stat().st_mtime > BUILD_DAYS * 86400
        return old or set(d.get("exits_tested") or []) != set(S.EXITS)
    except (OSError, ValueError):
        return True


def build(log=print):
    """Run the swing backtest on the stored daily candles and write the Swing Lab's numbers. About a minute or two of
    one core, as background work; nothing to install or type."""
    BUILD.update(running=True, error=None, tried=time.time())
    try:
        from ps import cpu
        with cpu.job("lab.swing_research", "background"):
            t = S.run_all(procs=1)
            if len(t) < 1000:
                raise RuntimeError("the daily candles are still being downloaded")
            build_summary()
        log(f"swing lab: research built from {len(t):,} simulated trades")
        return True
    except Exception as e:
        BUILD["error"] = str(e)[:160]
        log(f"swing lab: research not built ({e})")
        return False
    finally:
        BUILD["running"] = False


def _building():
    if BUILD["running"]:
        p = S.PROGRESS
        return ("Testing 23 strategies on five years of your stored candles"
                + (f": {p['done']} of {p['total']} stocks" if p["total"] else "") + ". This takes a few minutes the first time and fills in by itself.")
    if BUILD["error"]:
        return f"The research could not be made yet: {BUILD['error']}. The app tries again within the hour."
    return "The research is made in the background, within a few minutes. This page fills in by itself."


def summary():
    try:
        s = json.loads(OUT.read_text())
    except Exception:
        s = {"error": _building(), "building": True}
    # the company classification (sector, size) is built in the background, a few stocks at a time: whenever it has
    # grown since the stock profile was made, redo the profile so "Other" / "Unknown" do not stay on the page
    cp = M.DATA / "classification.json"
    if s.get("profile") is not None and cp.exists() and cp.stat().st_mtime > (s.get("cls_mtime") or 0) + 60:
        try:
            s["profile"], s["best_stocks"] = stock_profile(pd.read_pickle(B.ROOT.parent / "swing_trades.pkl"))
            s["cls_mtime"] = cp.stat().st_mtime
            OUT.write_text(json.dumps({k: v for k, v in s.items() if k not in ("live", "list", "exits")}, default=float))
        except Exception:
            pass
    s["live"] = STATE["live"]
    s["list"] = list(S.STRATS)
    s["exits"] = EXIT_NAMES
    return s


def run(log=print):
    """The evening scan after 16:00. At start the last scan is reused when it is still current (made after the latest
    16:00); without one, the scan waits until Market Lab is looked at (lab/demand.py) or the evening."""
    from lab import demand as DEMAND
    from ps import cpu
    last = None
    try:
        saved = _saved(M.now_ist())
        if saved:
            STATE["live"] = saved
            t = pd.Timestamp(saved["time"], unit="s", tz="UTC").tz_convert(M.IST)
            last = (t.date(), t.hour >= 16)
    except Exception:
        pass
    while True:
        try:
            now = M.now_ist()
            key = (now.date(), now.hour >= 16)
            if (now.hour >= 16 and key != last) or (STATE["live"] is None and DEMAND.wanted()):
                last = key
                with cpu.job("lab.swing_scan", "background"):
                    scan(log)
            if build_due() and (cpu.background_allowed() or (not OUT.exists() and DEMAND.wanted())):
                build(log)
        except Exception as e:
            log(f"swing scan error: {e}")
        if DEMAND.wanted():
            time.sleep(60)              # wait() returns at once while Market Lab is looked at: this loop must still rest
        else:
            DEMAND.wait(300)
