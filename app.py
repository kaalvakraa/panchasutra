"""Market dashboard: Smart Money (every F&O stock and the three indices, live) on top and the
Sector Map (sectors, the stocks inside, one stock up close) below, on one page.
Run ./run.sh, then open http://localhost:8810.

Two data engines run side by side: sm/ (the Smart Money tape) and sx/ (the Sector Map)."""
import datetime
import html
import gzip
import hmac
import json
import secrets
import os
import threading
import time
import urllib.parse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import numpy as np
import pandas as pd

from sm import feed as F
from sm import replay as RP
from sx import live as L
from sm import market as SM
from sx import market as M
from sx import news as N
from sx import periods as PD
from sx import smc
from sx import universe as U
from lab import demand as DEMAND
from ps import cpu as CPU
from lab import live as LV
from lab import swing_live as SW
from lab import research as RS
from lab.strategies import STRATEGIES
from lab import prices as AN
from ps import api as PS
from ps import scheduler as PSS

ROOT = Path(__file__).resolve().parent
PORT = int(os.environ.get("MARKETLAB_PORT", "8810"))
# A new key every time the program starts. The app reads it from engine.json in the data folder and sends it
# with every request; Market Lab's own pages get it as a cookie that other websites cannot read or send. So only
# the app and the pages this program serves can use the /api/ routes, not other programs or websites.
TOKEN = secrets.token_urlsafe(32)
TOKEN_HEADER = "X-Panchasutra-Token"
OPEN_ROUTES = ("/api/ps/status",)     # answers "is an engine here?" with nothing private
CODES = {}                            # one-time sign-in codes for pages: code -> expiry time
CODE_TTL = 30.0
LABEL_EVERY = 10.0                    # seconds after which an unchanged price is sent again, for its age


def new_code():
    """A one-time, short-lived code that a page address may carry instead of the access token (which never goes
    in an address). /auth swaps it for the HttpOnly, SameSite=Strict cookie and forgets it."""
    now = time.time()
    for k in [k for k, t in CODES.items() if t < now]:
        CODES.pop(k, None)
    c = secrets.token_urlsafe(24)
    CODES[c] = now + CODE_TTL
    return c


def sign_in_url(port, page="/", host="127.0.0.1"):
    """The address that opens `page` signed in: every price and scan needs this launch's key, and a page opened by its
    plain address has none. For one use, within CODE_TTL seconds."""
    return f"http://{host}:{port}/auth?code={new_code()}&next={urllib.parse.quote(page)}"


def take_code(c):
    t = CODES.pop(c or "", None)
    return t is not None and t >= time.time()


def safe_next(n):
    """Only a page on this server: a path that starts with one slash."""
    n = n or "/"
    return n if n.startswith("/") and not n.startswith("//") and "\\" not in n and "\n" not in n and "\r" not in n else "/"


_C = {}


def cached(key, secs, fn):
    if key in _C and time.time() - _C[key][0] < secs:
        return _C[key][1]
    v = fn()
    _C[key] = (time.time(), v)
    return v


def r2(x):
    return None if x is None or (isinstance(x, float) and np.isnan(x)) else round(float(x), 2)


def no_nan(x):
    """`x` with every number that is not a number (or endless) as None."""
    if isinstance(x, float):
        return x if np.isfinite(x) else None
    if isinstance(x, dict):
        return {k: no_nan(v) for k, v in x.items()}
    return [no_nan(v) for v in x] if isinstance(x, (list, tuple)) else x


# ---------- sectors ----------

def sec_members(sec):
    return U.members(sec, list((L.S["members"].get(sec["index"]) or {}).keys()))


def series_for(sec):
    """3-4 months of the sector: its NSE index from Yahoo when Yahoo has it, else the median of its stocks."""
    h = U.U["hist"].get("IDX:" + sec["index"])
    if h is not None and len(h) > 70:
        return h["close"].iloc[-70:] / h["close"].iloc[-70] * 100
    return U.sector_series(sec_members(sec))


def all_series():
    return cached(("series", M.now_ist().date().isoformat(), len(U.U["hist"])), 3600,
                  lambda: {s["name"]: series_for(s) for s in U.SECTORS})


def nifty_hist():
    h = U.U["hist"].get("IDX:NIFTY 50")
    return h["close"] if h is not None else None


def ret(series, n):
    if series is None or len(series) <= n:
        return None
    return float(series.iloc[-1] / series.iloc[-1 - n] - 1) * 100


def long_months(rng):
    """The months of a range that sx/periods.py measures; None for today, the week and the 1 and 3 months below."""
    return None if rng in ("today", "w1", "m1", "m3") else PD.months(rng)


def long_moves(n):
    """Every sector over the last `n` months, now and a week ago, and how each was measured."""
    def work():
        now, week, how = {}, {}, {}
        for s in U.SECTORS:
            mem = sec_members(s)
            now[s["name"]], how[s["name"]] = PD.sector(s, mem, n)
            week[s["name"]] = PD.sector(s, mem, n, back=5)[0]
        return now, week, how
    return cached(("long", n), 300, work)


def sector_move(sec, rng):
    if long_months(rng):
        return long_moves(long_months(rng))[0].get(sec["name"])
    ix = L.index_value(sec["index"])
    if rng == "today":
        return ix.get("pct")
    if rng in ("w1", "m1") and ix.get(rng) is not None:
        return ix.get(rng)
    s = all_series().get(sec["name"])
    return ret(s, {"w1": 5, "m1": 21, "m3": 63}[rng])


def nifty_move(rng):
    if long_months(rng):
        return PD.move(PD.index("NIFTY 50"), PD.window(long_months(rng)))
    ix = L.index_value("NIFTY 50")
    if rng == "today":
        return ix.get("pct")
    if rng in ("w1", "m1") and ix.get(rng) is not None:
        return ix[rng]
    return ret(nifty_hist(), {"w1": 5, "m1": 21, "m3": 63}[rng])


def ranks_now(rng):
    v = {s["name"]: sector_move(s, rng) for s in U.SECTORS}
    order = sorted([k for k in v if v[k] is not None], key=lambda k: -v[k])
    return {k: i + 1 for i, k in enumerate(order)}, v


def rank_history(name, weeks=10):
    """Where the sector ranked among the 20 by its trailing month, at the end of each of the last weeks."""
    ser = all_series()
    out = []
    for w in range(weeks, -1, -1):
        end = -1 - w * 5
        vals = {}
        for k, s in ser.items():
            if s is not None and len(s) > 22 - end:
                vals[k] = float(s.iloc[end] / s.iloc[end - 21] - 1)
        order = sorted(vals, key=lambda k: -vals[k])
        if name in order:
            out.append({"date": str(ser[name].index[end].date()), "rank": order.index(name) + 1})
    return out


def themes():
    """Basic industries across the Nifty 500 with at least 5 stocks: their middle stock today and how many beat Nifty."""
    nifty = (L.index_value("NIFTY 50") or {}).get("pct") or 0
    by = {}
    for s, c in U.U["cls"].items():
        p = L.price(s)
        if c.get("basic") and p.get("pct") is not None:
            by.setdefault(c["basic"], []).append((s, p["pct"], c.get("sector")))
    out = []
    for b, rows in by.items():
        if len(rows) < 5:
            continue
        mid = float(np.median([r[1] for r in rows]))
        out.append({"name": b, "parent": rows[0][2], "n": len(rows), "beat": sum(r[1] > nifty for r in rows), "pct": round(mid, 2)})
    return sorted([t for t in out if t["pct"] > nifty], key=lambda t: -t["pct"])[:8]


def since(sec_name, iso):
    """How far the sector moved from the day of a headline to now."""
    s = all_series().get(sec_name)
    if s is None:
        return None
    d = pd.Timestamp(iso).tz_convert(M.IST).tz_localize(None).normalize()
    before = s[s.index < d]
    if not len(before):
        return None
    today = L.index_value(next(x["index"] for x in U.SECTORS if x["name"] == sec_name)).get("pct") or 0
    return round((float(s.iloc[-1] / before.iloc[-1]) * (1 + today / 100) - 1) * 100, 2)


def pins(items, dates):
    """Headlines bucketed onto the chart's days: per day a stack of N / R / P."""
    out = {}
    ds = [pd.Timestamp(d) for d in dates]
    for h in items:
        t = pd.Timestamp(h["time"]).tz_convert(M.IST).tz_localize(None).normalize()
        cand = [d for d in ds if d <= t]
        if not cand:
            continue
        k = str(cand[-1].date())
        out.setdefault(k, []).append({"tag": h["tag"][0], "title": h["title"], "source": h["source"], "link": h["link"]})
    return out


def rel_chart(a, b, items, months=None):
    """Two series rebased to 100 over the same days (the last 55, or the last `months`), with headline pins."""
    if months:
        a, b = PD.cut(a, PD.window(months)), PD.cut(b, PD.window(months))
    if a is None or b is None:
        return None
    df = pd.concat([a, b], axis=1).ffill().dropna()
    df = df if months else df.iloc[-55:]
    if len(df) < 5:
        return None
    df = PD.thin(df / df.iloc[0] * 100)
    dates = [str(d.date()) for d in df.index]
    return {"dates": dates, "a": [r2(x) for x in df.iloc[:, 0]], "b": [r2(x) for x in df.iloc[:, 1]], "pins": pins(items, dates)}


def span(rng):
    """The days a number of months covers, and the sectors measured by their stocks because no index past is to be had."""
    win = PD.window(PD.months(rng)) if PD.months(rng) else None
    how = long_moves(long_months(rng))[2] if long_months(rng) else {}
    return {"from": str(win[0].date()) if win else None, "to": str(win[1].date()) if win else None,
            "by_stocks": [k for k, v in how.items() if v == "stocks"]}


def horizon(rng):
    rk, vals = ranks_now(rng)
    first = L.S["day"]["snaps"][0]["sec"] if L.S["day"]["snaps"] else {}
    rk_open = {k: i + 1 for i, k in enumerate(sorted(first, key=lambda k: -first[k]))} if first else {}
    snaps = L.S["day"]["snaps"]
    secs = []
    for sec in U.SECTORS:
        mem = sec_members(sec)
        size = sum((L.S["stocks"].get(s) or {}).get("ffmc", 0) for s in mem)
        ix = L.index_value(sec["index"])
        v = vals.get(sec["name"])
        trail = None
        if rng == "today" and len(snaps) > 6:
            trail = snaps[-7]["sec"].get(sec["name"])
        secs.append({"name": sec["name"], "index": sec["index"], "group": sec["group"], "v": r2(v), "size": size, "n": len(mem),
                     "rank": rk.get(sec["name"]), "rank_open": rk_open.get(sec["name"]), "trail": r2(trail), "live": bool(ix.get("live")),
                     "path": [[s["m"], s["sec"].get(sec["name"])] for s in snaps] if rng == "today" else []})
    climb = [{"name": s["name"], "from": s["rank_open"], "to": s["rank"]} for s in secs if s["rank_open"] and s["rank"]]
    if rng != "today":
        prev = {}
        for sec in U.SECTORS:
            if long_months(rng):
                was = long_moves(long_months(rng))[1].get(sec["name"])
                if was is not None:
                    prev[sec["name"]] = was
                continue
            sr = all_series().get(sec["name"])
            n = {"w1": 5, "m1": 21, "m3": 63}[rng]
            if sr is not None and len(sr) > n + 6:
                prev[sec["name"]] = float(sr.iloc[-6] / sr.iloc[-6 - n] - 1)
        order = sorted(prev, key=lambda k: -prev[k])
        climb = [{"name": k, "from": order.index(k) + 1, "to": rk[k]} for k in order if k in rk]
    news = []
    for sec in U.SECTORS:
        for h in N.sector(sec["name"], wait=False)[:4]:
            news.append({**h, "sector": sec["name"]})
    news.sort(key=lambda h: h["time"], reverse=True)
    for h in news[:14]:
        h["since"] = since(h["sector"], h["time"])
    mk = _C.get("mk", (0, []))[1]
    n = nifty_hist()
    if PD.months(rng):
        n = PD.cut(PD.index("NIFTY 50"), PD.window(PD.months(rng)))
    chart = None
    if n is not None:
        c = PD.thin(n) if PD.months(rng) else n.iloc[-60:]
        dates = [str(d.date()) for d in c.index]
        chart = {"dates": dates, "a": [r2(x) for x in c], "pins": pins(mk + news, dates)}
    return {"range": rng, "nifty": {"v": r2(nifty_move(rng)), "last": L.index_value("NIFTY 50").get("last")}, "sectors": secs, "groups": U.GROUPS,
            **span(rng), "climb": climb, "themes": themes() if rng == "today" else [], "news": news[:14], "chart": chart,
            "snaps": [{"m": s["m"], "nifty": s["nifty"]} for s in snaps]}


def stock_row(s, c=None):
    c = c or U.U["cls"].get(s, {})
    p = L.price(s)
    st = U.stats(s)
    ltp = p.get("ltp")
    vr = (p.get("volume") or 0) / st["vol60"] if st.get("vol60") else None
    return {"sym": s, "name": (c.get("name") or p.get("name") or s), "group": c.get("industry") or "Other", "basic": c.get("basic"),
            "ltp": r2(ltp), "pct": r2(p.get("pct")), "mcap": c.get("mcap") or p.get("ffmc") or 0, "live": bool(p.get("live")),
            "w1": r2(st.get("w1")), "m1": r2(st.get("m1")), "m3": r2(st.get("m3")),
            "above50": (ltp > st["dma50"]) if ltp and st.get("dma50") else None, "near_high": bool(ltp and st.get("high52") and ltp >= st["high52"] * .95),
            "vol_ratio": r2(vr), "high52": r2(c.get("high52") or st.get("high52")), "dma50": r2(st.get("dma50"))}


def stock_move(row, rng):
    if rng == "today":
        return row["pct"]
    return r2(PD.stock(row["sym"], long_months(rng))) if long_months(rng) else row.get(rng)


def middle(rows, key="v"):
    v = [r[key] for r in rows if r[key] is not None]
    return r2(np.median(v)) if v else None


def sector_view(name, rng="today"):
    sec = next((x for x in U.SECTORS if x["name"].lower() == name.lower()), None)
    if not sec:
        return {"error": "unknown sector"}
    mem = sec_members(sec)
    L.focus(mem)
    rows = [stock_row(s) for s in mem]
    rows = [r for r in rows if r["ltp"]]
    for r in rows:
        r["v"] = stock_move(r, rng)                  # the move over the time asked for: what the map draws
    groups = {}
    for r in rows:
        groups.setdefault(r["group"], []).append(r)
    glist = [{"name": g, "n": len(v), "mid": middle(v), "above50": sum(bool(r["above50"]) for r in v),
              "stocks": sorted(v, key=lambda r: -(r["mcap"] or 0))} for g, v in groups.items()]
    glist.sort(key=lambda g: -sum(r["mcap"] or 0 for r in g["stocks"]))
    if len(glist) > 6:     # small groups fold into one
        rest = [r for g in glist[5:] for r in g["stocks"]]
        glist = glist[:5] + [{"name": "Other index members", "n": len(rest), "mid": middle(rest),
                              "above50": sum(bool(r["above50"]) for r in rest), "stocks": rest}]
    ix = L.index_value(sec["index"])
    rk, vals = ranks_now(rng)
    snaps = L.S["day"]["snaps"]
    first = snaps[0]["sec"] if snaps else {}
    rk_open = sorted(first, key=lambda k: -first[k]).index(sec["name"]) + 1 if rng == "today" and sec["name"] in first else None
    # stocks the sector index holds that NSE's classification files under another sector
    ix_mem = set((L.S["members"].get(sec["index"]) or {}).keys())
    own = set(U.members(sec))
    others = []
    for s in sorted(ix_mem - own):
        o = next((x for x in U.SECTORS if x is not sec and s in U.members(x)), None)
        if o:
            p = L.price(s)
            others.append({"sym": s, "sector": o["name"], "ltp": r2(p.get("ltp")), "pct": r2(p.get("pct"))})
    ser = all_series().get(sec["name"])
    wk_above = 0
    for r in rows:
        h = U.U["hist"].get(r["sym"])
        if h is not None and len(h) > 56:
            wk_above += int(h["close"].iloc[-6] > h["close"].iloc[-56:-6].mean())
    news = N.sector(sec["name"])
    for h in news:
        h["since"] = since(sec["name"], h["time"])
    nifty_pe = (L.S["indices"].get("NIFTY 50") or {}).get("pe")
    months = PD.months(rng)
    chart = rel_chart(PD.path(sec, mem, months), PD.index("NIFTY 50"), news, months) if months else rel_chart(ser, nifty_hist(), news)
    return {"name": sec["name"], "index": sec["index"], "group": sec["group"], "range": rng, "v": r2(vals.get(sec["name"])), "nifty_v": r2(nifty_move(rng)), **span(rng),
            "ix": {"last": ix.get("last"), "pct": ix.get("pct"), "w1": r2(sector_move(sec, "w1")), "m1": r2(sector_move(sec, "m1")),
                   "m3": r2(sector_move(sec, "m3")), "pe": ix.get("pe"), "live": bool(ix.get("live"))},
            "nifty": {"pct": r2(nifty_move("today")), "w1": r2(nifty_move("w1")), "m1": r2(nifty_move("m1")), "m3": r2(nifty_move("m3")), "pe": nifty_pe},
            "rank": rk.get(sec["name"]), "rank_open": rk_open, "n": len(rows), "middle": middle(rows), "groups": glist, "others": others[:14],
            "rank_hist": rank_history(sec["name"]),
            "inside": {"above50": sum(bool(r["above50"]) for r in rows), "above50_wk": wk_above, "rose_week": sum((r["w1"] or 0) > 0 for r in rows),
                       "near_high": sum(r["near_high"] for r in rows), "busy": sum((r["vol_ratio"] or 0) > 1.5 for r in rows), "n": len(rows)},
            "movers": sorted([r for r in rows if r["w1"] is not None], key=lambda r: -r["w1"])[:6],
            "laggards": sorted([r for r in rows if r["w1"] is not None], key=lambda r: r["w1"])[:4],
            "news": news[:10], "chart": chart}


def stock_view(sym, rng="today"):
    sym = sym.upper()
    c = U.U["cls"].get(sym) or {}
    try:
        q = cached(("q", sym), 30, lambda: U.quote(sym))
    except Exception:
        q = {}
    c = {**c, **{k: v for k, v in q.items() if v is not None and k in ("delivery", "volume", "pe", "high52", "low52", "mcap", "name", "basic", "industry", "sector")}}
    row = stock_row(sym, c)
    sec = next((x for x in U.SECTORS if sym in sec_members(x)), None)
    peers = []
    if sec:
        peers = [stock_row(s) for s in sec_members(sec)]
        peers = [p for p in peers if p["group"] == row["group"] and p["ltp"]]
    L.focus([sym] + [p["sym"] for p in peers])
    st = U.stats(sym)
    h = U.U["hist"].get(sym)
    sser = all_series().get(sec["name"]) if sec else None
    against = []
    if sec:
        sx = L.index_value(sec["index"])
        more = long_months(rng)
        for k, lab in (("today", "Today"), ("w1", "Week"), ("m1", "1 month"), ("m3", "3 months"), *([(rng, f"{more} months")] if more else [])):
            a = stock_move(row, k)
            b = sx.get("pct") if k == "today" else sector_move(sec, k)
            against.append({"label": lab, "stock": r2(a), "sector": r2(b), "gap": r2(a - b) if a is not None and b is not None else None})
    rank = None
    if sec and row["w1"] is not None:
        ws = sorted([p for p in (stock_row(s) for s in sec_members(sec)) if p["w1"] is not None], key=lambda p: -p["w1"])
        rank = {"pos": next((i + 1 for i, p in enumerate(ws) if p["sym"] == sym), None), "of": len(ws)}
    lines = None
    if h is not None and len(h) > 63:
        a = h["close"].iloc[-63:]
        lines = {"stock": [r2(x / a.iloc[0] * 100) for x in a]}
        n = nifty_hist()
        if n is not None:
            nn = n.reindex(a.index).ffill()
            lines["nifty"] = [r2(x / nn.iloc[0] * 100) for x in nn]
        if sser is not None:
            ss = sser.reindex(a.index).ffill().bfill()
            lines["sector"] = [r2(x / ss.iloc[0] * 100) for x in ss]
        lines["m3"] = {"stock": r2(ret(h["close"], 63)), "sector": r2(sector_move(sec, "m3")) if sec else None, "nifty": r2(nifty_move("m3"))}
    news = N.stock(sym, c.get("name"))
    months = PD.months(rng)
    if months:                                       # the price lines over the months asked for
        win, lines = PD.window(months), None
        own = PD.cut(PD.closes(sym), win)
        if own is not None:
            ix = PD.cut(PD.index("NIFTY 50"), win)
            sp = PD.path(sec, sec_members(sec), months) if sec else None
            t = PD.thin(pd.DataFrame({"stock": own, "nifty": ix.reindex(own.index).ffill().bfill() if ix is not None else None,
                                      "sector": sp.reindex(own.index).ffill().bfill() if sp is not None else None}))
            lines = {k: [r2(x / t[k].iloc[0] * 100) for x in t[k]] for k in t if t[k].notna().all()}
            lines["m3"] = {"stock": stock_move(row, rng), "sector": r2(sector_move(sec, rng)) if sec else None, "nifty": r2(nifty_move(rng))}
    vol60 = st.get("vol60")
    return {"sym": sym, "row": row, "cls": {k: c.get(k) for k in ("sector", "industry", "basic", "pe", "mcap", "delivery", "high52", "low52", "name")},
            "sector": sec and {"name": sec["name"], "index": sec["index"]}, "peers": sorted(peers, key=lambda p: -(p["pct"] or -99)),
            "against": against, "rank": rank, "lines": lines, "news": news,
            "volume": {"today": q.get("volume"), "normal": r2(vol60), "ratio": r2((q.get("volume") or 0) / vol60) if vol60 else None},
            "delivery": c.get("delivery"), "dma50": r2(st.get("dma50")),
            "range": rng, **span(rng),
            "chart": rel_chart(PD.closes(sym), PD.index("NIFTY 50"), news, months) if months else rel_chart(h["close"] if h is not None else None, nifty_hist(), news)}


def search(q):
    q = q.strip().upper()
    out = [{"type": "sector", "name": s["name"]} for s in U.SECTORS if q in s["name"].upper()]
    for s, c in U.U["cls"].items():
        if q in s or q in (c.get("name") or "").upper():
            out.append({"type": "stock", "sym": s, "name": c.get("name"), "pct": L.price(s).get("pct")})
        if len(out) > 14:
            break
    return out


class BadQuestion(ValueError):
    """A page address with a value that cannot be answered: 400, not a fault of the server."""


def known_tf(q):
    from lab import charttf as TF
    try:
        return TF.norm(q.get("tf", "5m"))
    except ValueError as e:
        raise BadQuestion(str(e)) from None


def setup_id(text):
    if not text.isdigit():
        raise BadQuestion("strat must be custom: and the setup's number")
    return int(text)


def chart(sym, tf):
    from lab import charttf as TF
    tf = TF.norm(tf)
    y = sym if sym.startswith("^") else sym + ".NS"
    df, m = TF.yahoo(y, tf, M.get_json)
    rd = smc.read(df, TF.smc_window(tf)) if len(df) >= 30 else None
    return {"sym": sym, "tf": tf, "ltp": m.get("regularMarketPrice"), "prev": SM.prev_close(m.get("regularMarketTime"), df if tf == "1d" else None, LV.B.load(sym, "1d")),
            "time": m.get("regularMarketTime"), "candles": TF.candles(df), "read": rd}


def custom_trades(sym, tf, sid, exit_mode=""):
    """One of your own Pine Script trade setups on one stock: all stored daily candles, or the chart's own candles for
    the other timeframes (5-minute charts add the stored days)."""
    import pandas as pd
    from ps import data as PD
    from ps import setups as SU
    from ps.feed import chartdata as CD
    df, src = None, {"tag": "last_close", "label": "Last close"}
    if SU.base_kind(SU.script(sid) or {}) == "swing":
        tf = "1d"                                    # a daily strategy, whatever the chart shows: as the original
    try:
        df, src = CD.candles(sym, tf)
        old = LV.B.load(sym, "1d") if tf == "1d" else None if tf != "5m" else LV.B.load(sym, "5m") if sym in LV.B.INDICES else PD.intraday_5m(sym)
        if old is not None and len(old) and df is not None and len(df):
            old = old.copy()
            old.index = (old.index.tz_localize(M.IST) if old.index.tz is None else old.index).tz_convert(df.index.tz or "UTC")
            cols = ["open", "high", "low", "close", "volume"]
            df = pd.concat([old[old.index < df.index[0]][cols], df[cols]])
    except Exception as e:
        print(f"setup on {sym}: {type(e).__name__}", flush=True)
    if (df is None or not len(df)) and tf == "1d":
        df = LV.B.load(sym, "1d")
    if df is not None and len(df):
        df = df.dropna(subset=["open", "high", "low", "close"])
    out = SU.on_chart(sid, sym, tf, SU._rows(df) if df is not None and len(df) else None, exit_mode)
    out["feed"] = src
    return out


def ai_on_chart_feed(sym, exit_mode=None):
    """The AI intraday suggestion on the same feed as the chart: stored 5-minute candles for past days, today's from
    the chart's feed. On a delayed feed (Yahoo) the suggestion is labelled delayed and its entry level is hidden."""
    import pandas as pd
    from ps import ai_intraday as AI
    from ps import data as PD
    from ps.feed import chartdata as CD
    try:
        today, src = CD.candles(sym, "5m")
        past = PD.intraday_5m(sym)
        if today is not None and len(today):
            t = today.copy()
            t.index = t.index.tz_convert(M.IST)
            day0 = t.index[-1].normalize()
            t = t[t.index >= day0][["open", "high", "low", "close", "volume"]]
            past = past[past.index < day0] if past is not None and len(past) else past
            df = pd.concat([past, t]) if past is not None and len(past) else t
        else:
            df = past
    except Exception:
        df, src = None, {"tag": "last_close", "label": "Last close"}
    out = AI.trades_for(sym, df=df, **({"exit_mode": exit_mode} if exit_mode else {}))
    out["feed"] = src
    st = out.get("state")
    if isinstance(st, dict) and src.get("tag") in ("delayed", "last_close", "stale"):
        st["delayed"] = True
        for k in ("p_in", "stop", "target"):
            st.pop(k, None)
        if st.get("state") == "SIGNAL":
            why = {"delayed": "delayed: this reading is from candles about 15 minutes old",
                   "stale": "the live stream is not healthy right now: this reading is from the last prices it sent",
                   "last_close": "the market is closed: this reading is from the last candle"}[src.get("tag")]
            st["reason"] = why + ", so no entry level is shown"
    return out


def tick(syms):
    """Live prices for the symbols on screen (the page polls this every 3 seconds)."""
    out = {s: {"ltp": r2(L.price(s).get("ltp")), "pct": r2(L.price(s).get("pct"))} for s in syms}
    ix = {s["name"]: {"v": r2(L.index_value(s["index"]).get("pct")), "last": L.index_value(s["index"]).get("last")} for s in U.SECTORS}
    n = L.index_value("NIFTY 50")
    return {"stocks": out, "sectors": ix, "nifty": {"v": r2(n.get("pct")), "last": n.get("last")}, "time": L.S["time"], "market": M.market_status()}


_GZ = {}                                     # page path -> (mtime, size, gzipped bytes)
_GZ_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
             ".css": "text/css; charset=utf-8", ".json": "application/json", ".svg": "image/svg+xml"}


def _gzip(body):
    return gzip.compress(body, compresslevel=5, mtime=0)


# the few questions that carry more than 100 KB: the PDF's page pictures and the candles a Pine script runs on
BIG_BODIES = {"/api/ps/pdf": 30_000_000, "/api/ps/calls/pdf/page": 12_000_000, "/api/ps/calls/save_all": 8_500_000, "/api/ps/chart/drawings": 3_000_000, "/api/ps/pine/run": 3_000_000,
              "/api/ps/pine/save": 1_000_000, "/api/ps/pine/check": 1_000_000}


class Handler(SimpleHTTPRequestHandler):
    # HTTP/1.1 lets the app and Market Lab reuse one connection for many questions instead of
    # opening a new one each time; idle connections are closed after 30 s.
    protocol_version = "HTTP/1.1"
    timeout = 30
    disable_nagle_algorithm = True               # send each answer at once (otherwise a reused connection waits ~40 ms)

    def __init__(self, *a, **k):
        super().__init__(*a, directory=str(ROOT / "web"), **k)

    def _wants_gzip(self):
        return "gzip" in (self.headers.get("Accept-Encoding") or "")

    def log_message(self, *a):
        pass

    def end_headers(self):
        if not self.path.startswith("/api/"):          # pages always fresh: a change shows on the next reload
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def _local_host(self):
        """The request is addressed to this computer by name (blocks DNS rebinding: a website whose name points at
        127.0.0.1 still sends its own name as Host) and, when it says where it comes from, comes from a local page."""
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
        origin = self.headers.get("Origin")
        ok_origin = origin is None or urlparse(origin).hostname in ("localhost", "127.0.0.1")
        return host in ("localhost", "127.0.0.1") and ok_origin

    def auth(self, q):
        """/auth?code=...&next=/page: a one-time code (from the app) becomes this launch's cookie, then the page."""
        if not self._local_host() or not take_code(q.get("code")):
            return self.send_json({"error": "forbidden: this sign-in link has expired or was used already; open the page from the app again"}, 403)
        self.send_response(303)
        self.send_header("Set-Cookie", f"{self._cookie_name()}={TOKEN}; Path=/; HttpOnly; SameSite=Strict")
        self.send_header("Location", safe_next(q.get("next")))
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _cookie_name(self):
        return f"ps_token_{self.server.server_address[1]}"

    def _authorized(self):
        """The request carries this launch's key: in the app's header, or in the cookie Market Lab's pages got."""
        given = self.headers.get(TOKEN_HEADER)
        if given is None:
            for part in (self.headers.get("Cookie") or "").split(";"):
                k, _, v = part.strip().partition("=")
                if k == self._cookie_name():
                    given = v
                    break
        return bool(given) and hmac.compare_digest(given.encode(), TOKEN.encode())

    def send_json(self, obj, code=200):
        try:
            body = json.dumps(obj, default=str, separators=(",", ":"), allow_nan=False).encode()
        except ValueError:                           # an average of nothing: JSON has no NaN, and one makes the whole answer unreadable
            body = json.dumps(no_nan(obj), default=str, separators=(",", ":")).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        if len(body) > 1400 and self._wants_gzip():     # big answers travel 5 to 10 times smaller
            body = _gzip(body)
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_page(self, path):
        """A Market Lab page or script from web/, gzipped once and kept until the file changes."""
        st = path.stat()
        hit = _GZ.get(path)
        if not hit or hit[:2] != (st.st_mtime_ns, st.st_size):
            hit = (st.st_mtime_ns, st.st_size, _gzip(path.read_bytes()))
            _GZ[path] = hit
        body = hit[2]
        self.send_response(200)
        self.send_header("Content-Type", _GZ_TYPES[path.suffix])
        self.send_header("Content-Encoding", "gzip")
        self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def stream(self, q=None):
        """Market Lab's price stream: once a second (it was four times), and only the symbols the page shows when it
        names them (?symbols=A,B,…: its tiles, the indices and the open chart), not all 520."""
        want = {x for x in ((q or {}).get("symbols") or "").upper().split(",") if x} or None
        self.close_connection = True                 # an open-ended answer: the connection ends with it
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        seq, quiet, touched = -1, 0, 0.0
        try:
            while True:
                if time.time() - touched >= 10:
                    touched = time.time()
                    DEMAND.touch()                    # a Market Lab page holds this stream open: keep its lease
                snap = AN.snapshot(seq)
                if snap:
                    seq = max(v.get("seq", 0) for v in snap.values())
                    if want is not None:
                        snap = {k: v for k, v in snap.items() if k in want}
                if snap:
                    msg = {k: [v.get("ltp"), v.get("open"), v.get("high"), v.get("low"), v.get("prev"), v.get("vol"), v.get("t")] for k, v in snap.items()}
                    self.wfile.write(b"data: " + json.dumps(msg).encode() + b"\n\n")
                    self.wfile.flush()
                    quiet = 0
                else:
                    if seq >= 0 and not AN.HUB:              # the feed was switched off: start again from scratch
                        seq = -1
                    quiet += 1
                    if quiet % 10 == 0:                       # a heartbeat every ~10 s keeps the connection open
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                time.sleep(1.0)
        except (BrokenPipeError, ConnectionResetError, OSError):
            return

    def ps_stream(self, q):
        """Panchasutra's push channel (Server-Sent Events): at most one update per symbol per second, only for the
        symbols the app asks for (what is on screen plus open paper trades). The app falls back to polling
        /api/ps/quotes every second when this drops.

        Changes, not state (design D10): twice a second, with a broker, only the symbols that ticked since the last
        pass are priced and compared, plus every symbol every LABEL_EVERY seconds (its age label) and whenever the
        feed's state changes; without a broker (prices from Yahoo's polls and stored bars, all cheap now) every
        symbol is compared once a second."""
        from ps import paper as PAPER
        from ps.feed import runtime as RT
        from ps.feed.coalesce import Subscriber
        syms = [x for x in (q.get("symbols") or "").upper().split(",") if PAPER.SYMBOL.match(x)][:600]
        syms = list(dict.fromkeys(syms + PAPER.open_symbols()))
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        sub = Subscriber(syms)
        RT.STATE["push"]["clients"] += 1
        last_ping, sent = time.time(), {}
        try:
            # "recv" (when a price reached this computer) goes only with a price that has just come in: the app measures
            # the delay to the screen from it, and the first answer, or a new label on an old price, is no new price
            quiet = lambda q: {k: x for k, x in q.items() if k != "recv"}
            first = RT.tag_quotes(PAPER.quotes(syms))
            self.wfile.write(b"event: snapshot\ndata: " + json.dumps({"quotes": {s: quiet(v) for s, v in first.items()},
                                                                       "live": RT.STATE["text"], "server_t": time.time()},
                                                                      default=str).encode() + b"\n\n")
            self.wfile.flush()
            now = time.time()
            sent.update({s: (v["ltp"], v.get("tag"), v.get("recv"), v.get("label"), now) for s, v in first.items()})
            from ps.feed.hub import HUB
            seen_ver, full_at, live_text = HUB.push.version, time.time(), RT.STATE["text"]
            while True:
                time.sleep(0.5)                     # twice a second; each stock still at most once a second (Subscriber)
                now, latest = time.time(), {}
                broker = PAPER._an() is not None and PAPER._an().enabled()
                ver = HUB.push.version
                if not broker or now - full_at >= LABEL_EVERY or RT.STATE["text"] != live_text:
                    look, full_at, live_text = syms, now, RT.STATE["text"]
                else:
                    look = HUB.push.changed_since(seen_ver, syms)
                seen_ver = ver
                for s, v in (RT.tag_quotes(PAPER.quotes(look)).items() if look else ()):
                    was = sent.get(s)
                    if was is None or (v["ltp"], v.get("tag")) != was[:2]:
                        latest[s] = v if was is None or v.get("recv") != was[2] else quiet(v)
                    elif v.get("label") != was[3] and now - was[4] >= LABEL_EVERY:
                        latest[s] = quiet(v)                # the same price, older: "traded 3 s ago" must not stay on show
                out = sub.pick(latest)
                if out:
                    for s, v in out.items():
                        sent[s] = (v["ltp"], v.get("tag"), v.get("recv") or (sent.get(s) or (0, 0, None))[2], v.get("label"), now)
                    self.wfile.write(b"data: " + json.dumps({"quotes": out, "live": RT.STATE["text"], "server_t": time.time()},
                                                            default=str).encode() + b"\n\n")
                    self.wfile.flush()
                elif time.time() - last_ping > 10:
                    last_ping = time.time()
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            return
        finally:
            RT.STATE["push"]["clients"] -= 1

    def ps_events(self):
        """The app's events channel (ps/events.py): the status on connect, then only what changed in it (looked at
        every 2 s), the whole status every 30 s, and events (scan finished, new hits, paper fills) as they happen."""
        from ps import api as PSAPI, events as EV
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()

        def send(kind, data):
            self.wfile.write(f"event: {kind}\ndata: ".encode() + json.dumps(data, default=str).encode() + b"\n\n")
            self.wfile.flush()
        try:
            with EV.Subscription() as sub:
                last = PSAPI.status()
                send("status", {"full": True, **last})
                looked = full = ping = time.time()
                while True:
                    for ev in sub.take(1.0):
                        send(ev["kind"], ev)
                    now = time.time()
                    if now - looked >= 2.0:
                        looked = now
                        cur = PSAPI.status()
                        if now - full >= 30.0:              # the heartbeat: the whole status
                            full = ping = now
                            send("status", {"full": True, **cur})
                        else:
                            ch = EV.diff(last, cur)
                            if ch:
                                ping = now
                                send("status", ch)
                        last = cur
                    if now - ping >= 15.0:
                        ping = now
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            return

    def broker_callback(self, bid, q):
        if (self.headers.get("Host") or "").split(":")[0] not in ("localhost", "127.0.0.1"):
            return self.send_json({"error": "forbidden"}, 403)
        try:
            ok, text = True, f"{AN.finish_login(bid, q)} is connected. Live prices start in a few seconds."
        except ValueError as e:
            ok, text = False, str(e)
        except Exception as e:
            ok, text = False, f"Something went wrong ({type(e).__name__}). Go back to Market Lab and press Log in again."
        color, head = ("#4ade80", "You are logged in") if ok else ("#f87171", "The login did not finish")
        back = 'setTimeout(function () { window.close(); location.href = "/"; }, 1800);' if ok else ""
        body = ("""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Market Lab</title>
<body style="margin:0;min-height:100vh;display:grid;place-items:center;background:#000;color:#e5e7eb;font:16px/1.6 Inter,system-ui,sans-serif">
<div style="max-width:520px;padding:32px;text-align:center"><h1 style="font-size:22px;color:COLOR">HEAD</h1>
<p>TEXT</p><p><a href="/" style="color:#93c5fd">Open Market Lab</a></p></div>
<script>history.replaceState(null, "", "/");BACK</script></body></html>""").replace("COLOR", color).replace("HEAD", head).replace("BACK", back).replace("TEXT", html.escape(text)).encode()
        self.send_response(200 if ok else 400)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _page(self, path):
        """The web/ file a page address points to, when it is one that is worth gzipping."""
        name = "index.html" if path == "/" else path.lstrip("/")
        if not name or ".." in name or "\\" in name:
            return None
        f = (ROOT / "web" / name)
        try:
            f = f.resolve()
            f.relative_to((ROOT / "web").resolve())
        except (ValueError, OSError):
            return None
        return f if f.suffix in _GZ_TYPES and f.is_file() else None

    def _local(self):
        """Settings may be changed only by a page served from this computer (stops other websites from
        posting to it through your browser)."""
        host = (self.headers.get("Host") or "").split(":")[0]
        origin = self.headers.get("Origin")
        ok_host = host in ("localhost", "127.0.0.1")
        ok_origin = origin is None or urlparse(origin).hostname in ("localhost", "127.0.0.1")
        return ok_host and ok_origin and self.headers.get("X-Requested-With") == "marketlab"

    STREAMS = ("/api/ps/live/stream", "/api/rt/stream", "/api/ps/events")

    def do_POST(self):
        with CPU.interactive():                      # the screen is waiting: batch work steps aside (ps/cpu.py)
            return self._post()

    def do_GET(self):
        if urlparse(self.path).path.startswith("/api/") and urlparse(self.path).path not in self.STREAMS:
            with CPU.interactive():
                return self._get()
        return self._get()

    def _post(self):
        u = urlparse(self.path)
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        limit = BIG_BODIES.get(u.path, 100000)
        if not 0 <= n <= limit:                     # unreadable or too big: answer and drop the connection
            self.close_connection = True
            left = n if n <= 2_000_000 else 0         # read and drop a body of up to 2 MB first, so the sender gets
            while left > 0:                           # the answer (Windows resets a socket closed with unread data)
                got = self.rfile.read(min(left, 65536))
                if not got:
                    break
                left -= len(got)
            return self.send_json({"error": "request too large"}, 413)
        raw = self.rfile.read(n) if n else b""        # always read the whole body, so the next question on this connection starts clean
        if not self._local():
            return self.send_json({"error": "forbidden"}, 403)
        if not self._authorized():
            return self.send_json({"error": "forbidden: this request did not carry the app's key (restart the app if this keeps happening)"}, 403)
        try:
            try:
                body = json.loads(raw or b"{}")
            except RecursionError:
                raise ValueError("The request is nested too deeply.") from None
            if not isinstance(body, dict):
                raise ValueError("Send the request as a JSON object.")
            if u.path == "/api/rt/keys":
                url = AN.save_keys(body)                  # daily brokers: the address of their login page
                return self.send_json({"ok": True, "login_url": url, **AN.public_status()})
            if u.path == "/api/rt/login":                 # daily brokers: start today's login
                return self.send_json({"ok": True, "login_url": AN.login_url(body.get("broker"), body.get("redirect"))})
            if u.path == "/api/rt/code":                  # ... and finish it by hand, with the address the browser ended on
                AN.finish_login(body.get("broker"), AN.pasted_answer(body.get("broker"), body.get("url")))
                return self.send_json({"ok": True, **AN.public_status()})
            if u.path == "/api/rt/mode":
                AN.set_mode(body.get("mode"))
                return self.send_json({"ok": True, **AN.public_status()})
            if u.path == "/api/rt/forget":
                AN.forget_keys(body.get("broker"))
                return self.send_json({"ok": True, **AN.public_status()})
            if u.path == "/api/auth/code":                 # a one-time code for opening a page (WebView2 or the browser)
                return self.send_json({"ok": True, "code": new_code(), "ttl": CODE_TTL})
            if u.path.startswith("/api/ps/"):                # Panchasutra scans, score and settings
                out = PS.post(u.path, body)
                if out is not None:
                    return self.send_json(out)
        except ValueError as e:
            return self.send_json({"ok": False, "error": str(e)}, 400)
        except (TypeError, AttributeError, KeyError, IndexError, OverflowError) as e:      # a value of the wrong kind
            print(f"{u.path}: {type(e).__name__}: {str(e)[:160]}", flush=True)
            return self.send_json({"ok": False, "error": "One of the values sent is not of the right kind. Nothing was changed."}, 400)
        except Exception as e:
            return self.send_json({"ok": False, "error": f"Something went wrong: {str(e)[:120]}"}, 500)
        return self.send_json({"error": "not found"}, 404)

    def _get(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/favicon.ico":                 # the logo's mark, for the browser tab (web/favicon.ico)
            ico = ROOT / "web" / "favicon.ico"
            body = ico.read_bytes() if ico.exists() else b""
            self.send_response(200 if body else 204)
            if body:
                self.send_header("Content-Type", "image/x-icon")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "max-age=86400")
            self.end_headers()
            if body:
                self.wfile.write(body)
            return
        if not self._local_host():
            return self.send_json({"error": "forbidden"}, 403)
        if u.path == "/auth":
            return self.auth(q)
        if u.path.startswith("/api/") and u.path not in OPEN_ROUTES:
            if not self._authorized():
                return self.send_json({"error": "forbidden: this request did not carry the app's key (restart the app if this keeps happening)"}, 403)
        page = self._page(u.path)
        if page is not None and self._wants_gzip():
            return self.send_page(page)
        if DEMAND.takes_lease(u.path):               # a Market Lab page is open: its analytics run while it is looked at
            DEMAND.touch()
        try:
            # Panchasutra: the 28 filters, the intraday and EOD scans and the score
            if u.path.startswith("/api/ps/"):
                try:
                    out = PS.get(u.path, q)
                except ValueError as e:              # a bad question (kind, id, number): say what was wrong
                    return self.send_json({"error": str(e)}, 400)
                if out is not None:
                    return self.send_json(out)
            # Smart Money
            if u.path == "/api/sm/live":
                out = F.snapshot(paths=q.get("paths", "1") == "1")
                out["updating"] = DEMAND.updating(F.STATE.get("cycled_at", 0.0))
                return self.send_json(out)
            if u.path == "/api/sm/chart":
                return self.send_json(F.chart(q.get("sym", "NIFTY").upper(), known_tf(q)))
            if u.path == "/api/sm/quote":
                return self.send_json(F.quote(q.get("sym", "NIFTY").upper()))
            # Smart Money replay: any saved past session, minute by minute
            if u.path == "/api/sm/replay/dates":
                return self.send_json({"dates": RP.dates()})
            if u.path == "/api/sm/replay":
                try:
                    day, m = datetime.date.fromisoformat(q.get("date", "")).isoformat(), int(q.get("m", "375"))
                except ValueError:
                    return self.send_json({"error": "Give a date like 2026-12-23 and a minute from 5 to 375."}, 400)
                return self.send_json(RP.frame(day, m))
            # A broker's login page sends the browser back here with a one-time code
            if u.path.startswith("/broker/") and u.path.endswith("/callback"):
                return self.broker_callback(u.path.split("/")[2], q)
            # Live prices: the chosen source, the list of brokers and the real-time stream
            if u.path == "/api/rt/brokers":
                return self.send_json({"brokers": AN.cards()})
            if u.path == "/api/rt/status":
                return self.send_json(AN.public_status())
            if u.path == "/api/rt/stream":
                return self.stream(q)
            if u.path == "/api/ps/live/stream":
                return self.ps_stream(q)
            if u.path == "/api/ps/events":
                return self.ps_events()
            # Research note under the stock chart
            if u.path == "/api/research":
                sym = q.get("sym", "").upper()
                if not sym or sym in AN.INDEX_TOKENS:
                    return self.send_json({"error": "indices have no company report"})
                return self.send_json(RS.report(sym, fresh=q.get("fresh") == "1"))
            # Strategy Lab
            if u.path == "/api/lab/trades" and q.get("strat") == "ai_intraday":     # the AI intraday model (stocks)
                from ps import ai_intraday as AI
                sym = q.get("sym", "").upper()
                if not sym or sym in LV.B.INDICES:
                    return self.send_json({"sym": sym, "ai": True, "strat": "AI intraday", "trades": [],
                                           "note": "The AI intraday model reads stocks; indices have the Nifty intraday system."})
                return self.send_json(ai_on_chart_feed(sym, q.get("exit") or None))
            if u.path == "/api/lab/trades" and str(q.get("strat") or "").startswith("custom:"):     # your own Pine setup
                return self.send_json(custom_trades(q.get("sym", "").upper(), q.get("tf", "1d"), setup_id(q["strat"][7:]), q.get("exit") or ""))
            if u.path == "/api/lab/trades":
                sym = q.get("sym", "NIFTY").upper()
                if sym not in LV.B.INDICES:          # stocks: swing system only
                    return self.send_json(SW.trades_for(sym, q.get("strat") or None, q.get("exit") or None))
                if q.get("tf") == "1d":
                    return self.send_json({"trades": [], "note": "Index: the intraday system runs on the 5m chart."})
            if u.path == "/api/lab/swing":
                return self.send_json(SW.summary())
            if u.path == "/api/lab/trades":
                return self.send_json(LV.chart_trades(q.get("sym", "NIFTY").upper(), q.get("tf", "5m"), q.get("strat") or None,
                                                      q.get("trend") or None, q.get("exit") or None))
            if u.path == "/api/lab/summary":
                p = M.DATA / "lab_summary.json"
                return self.send_json({**(json.loads(p.read_text()) if p.exists() else {"error": "run python -m lab.report"}), "list": list(STRATEGIES)})
            if u.path == "/api/lab/journal":
                return self.send_json(LV.journal())
            # Sector Map
            if u.path == "/api/status":
                return self.send_json({"ready": bool(L.S["indices"]) and bool(U.U["cls"]), "progress": U.U["progress"], "time": L.S["time"],
                                       "classified": len(U.U["cls"]), "history": len(U.U["hist"])})
            if u.path == "/api/horizon":
                rng = q.get("range", "today")
                if not PD.known(rng):
                    return self.send_json({"error": "range must be today, w1, or m1 to m60"}, 400)
                return self.send_json(horizon(rng))
            if u.path in ("/api/sector", "/api/stock"):
                rng = q.get("range", "today")
                if not PD.known(rng):
                    return self.send_json({"error": "range must be today, w1, or m1 to m60"}, 400)
                return self.send_json(sector_view(q.get("name", "Energy"), rng) if u.path == "/api/sector" else stock_view(q.get("sym", "RELIANCE"), rng))
            if u.path == "/api/search":
                return self.send_json(search(q.get("q", "")))
            if u.path == "/api/chart":
                return self.send_json(chart(q.get("sym", "RELIANCE").upper(), known_tf(q)))
            if u.path == "/api/tick":
                return self.send_json(tick([s for s in q.get("syms", "").split(",") if s][:150]))
        except BadQuestion as e:
            return self.send_json({"error": str(e)}, 400)
        except Exception as e:
            import traceback
            traceback.print_exc()
            return self.send_json({"error": str(e)}, 500)
        return super().do_GET()


def boot(scanner_only=False):
    """Start the background jobs. `scanner_only` (the Panchasutra desktop app) starts just live prices and the
    Panchasutra scans, and leaves out Sector Map, Smart Money, Strategy Lab and the news, which the desktop app
    does not show and which would otherwise share the computer's time with the scans."""
    log = lambda m: print(m, flush=True)
    try:
        if AN.protect_saved():
            log("settings: broker keys saved by an earlier version are now encrypted (Windows Data Protection)")
    except Exception as e:
        log(f"settings: could not encrypt the saved broker keys ({type(e).__name__})")
    try:
        U.U["list"] = U.nifty500()
    except Exception as e:                           # offline at start (desktop app): keep going, retried below
        log(f"Nifty 500 list not reachable yet ({str(e)[:80]}); will retry")
    U.U["cls"] = U.saved_classification()
    if not scanner_only:
        threading.Thread(target=L.run, kwargs={"log": log}, daemon=True).start()
        threading.Thread(target=F.run, kwargs={"log": log}, daemon=True).start()
        threading.Thread(target=LV.run, kwargs={"log": log}, daemon=True).start()
        threading.Thread(target=SW.run, kwargs={"log": log}, daemon=True).start()

    def live_symbols():
        syms = {p.stem for p in (M.DATA / "bars" / "1d").glob("*.pkl")} | set(U.U.get("list") or {}) | set(F.STATE.get("meta") or {})
        try:                                         # the Panchasutra universe (F&O stocks and the Nifty 500)
            from ps import data as PSD
            syms |= set(PSD.universe()["cash"])
        except Exception as e:
            log(f"live prices: Panchasutra stock list not available ({str(e)[:80]})")
        try:                                         # stocks with paper trades come first, so they are never cut
            from ps import paper as PSP
            first = PSP.open_symbols()
        except Exception:
            first = []
        keep = [s for s in first if s not in AN.INDEX_TOKENS]
        rest = sorted(s for s in syms if s not in AN.INDEX_TOKENS and s != "INDIAVIX" and not s.startswith("NIFTY") and s not in set(keep))
        return (keep + rest)[:990]
    threading.Thread(target=AN.run, args=(live_symbols,), kwargs={"log": log}, daemon=True).start()
    threading.Thread(target=PSS.run, kwargs={"log": log}, daemon=True).start()
    log("live prices: " + ("your own broker API" if AN.enabled() else "free public data (change it with the Live prices button)"))
    if scanner_only:
        return


    def slow():                                      # the universe build: only while Market Lab is looked at
        while True:
            DEMAND.wait(3600)
            if not DEMAND.wanted():
                continue
            try:
                if not U.U["list"]:
                    U.U["list"] = U.nifty500()
                PD.load_indices(log)
                U.build_classification(log)
                U.build_history(log)
            except Exception as e:
                log(f"universe: {e}")
            time.sleep(3600)
    threading.Thread(target=slow, daemon=True).start()

    def warm():                                      # the news: only while Market Lab is looked at
        while True:
            DEMAND.wait(600)
            if not DEMAND.wanted():
                continue
            try:
                N.warm([s["name"] for s in U.SECTORS])
                _C["mk"] = (time.time(), N.market())
            except Exception as e:
                log(f"news: {e}")
            time.sleep(600)
    threading.Thread(target=warm, daemon=True).start()


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 256            # connections that may wait to be taken. Python's 5 made a page with many requests wait a second for
                                        # some of them (Windows tries again after half a second) and lose others: a page without one of its scripts

    def handle_error(self, request, client_address):
        import sys
        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            return                      # a browser tab closed or reloaded: nothing to report
        super().handle_error(request, client_address)


def serve(port=PORT, scanner_only=False):
    """Start the background jobs and return the local server (call serve_forever on it)."""
    boot(scanner_only)
    return Server(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    srv = serve()
    print(f"Panchasutra (built on Market Lab): http://localhost:{PORT}  (scanner: http://localhost:{PORT}/panchasutra.html)", flush=True)
    print("It opens in your browser by itself. In that browser both addresses work until you stop this program.", flush=True)
    import webbrowser
    webbrowser.open(sign_in_url(PORT, host="localhost"))
    srv.serve_forever()
