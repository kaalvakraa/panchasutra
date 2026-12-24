"""Your own trade setups: the strategy() scripts saved in the Pine editor, tested on one stock's chart or on every
stock, and checked after each close for new entries. Paper only: nothing here places an order."""
import json
import threading
import time

from lab import bars as B
from lab import swing as SWING
from sm import market as M

from . import costs as COST
from . import data as D
from . import files
from . import pine as P
from . import pinestore as STORE
from . import pinestrat as PS

FILE = D.DIR / "setups.json"               # each setup's result over all stocks
STATE = {"running": None, "done": 0, "total": 0, "error": None}
_LOCK = threading.Lock()
KEEP = 60                                  # signals and open trades kept per setup
MIN_BARS = 120


def cost(tf):
    if tf in ("1d", "1wk", "1mo"):
        return SWING.COST
    return COST.charges("intraday", 100_000, 100_000)["total"] / 100_000


def _rows(df):
    t = df.index.tz_localize(M.IST) if df.index.tz is None else df.index
    secs = t.tz_convert("UTC").tz_localize(None).values.astype("datetime64[s]").astype("int64")
    vol = df["volume"].fillna(0) if "volume" in df else [0.0] * len(df)
    return [{"time": int(a), "open": float(o), "high": float(h), "low": float(lo), "close": float(c), "volume": float(v)}
            for a, o, h, lo, c, v in zip(secs, df["open"], df["high"], df["low"], df["close"], vol) if c == c and o == o]


def script(sid):
    return next((x for x in STORE.load() if x["id"] == STORE.number(sid) and x.get("kind") == "strategy"), None)


def inputs(sid):
    """The inputs you changed in the setup's settings box."""
    from . import chartprefs as CP
    return CP.load()["pine_set"].get(str(sid), {}).get("inputs") or {}


def on_chart(sid, sym, tf, candles, exit_mode=""):
    """One setup on one chart: the same answer as the built-in systems give (/api/lab/trades)."""
    s = script(sid)
    if s is None:
        return {"sym": sym, "trades": [], "note": "That setup is no longer saved."}
    smart = exit_mode != "script"
    base = {"sym": sym, "tf": tf, "strat": s["name"], "exit": "smart" if smart else "script", "custom": s["id"], "swing": tf == "1d",
            "exit_name": "your exits and the smart trailing stop" if smart else "your script's own exits",
            "cost_pct": round(cost(tf) * 100, 3)}
    if candles is None or len(candles) < 30:
        return {**base, "trades": [], "note": "Not enough candles for this setup yet."}
    r = P.run(s["code"], candles, tf, sym, smart, cost(tf), inputs(sid))
    if not r["ok"]:
        return {**base, "trades": [], "note": "The setup stopped: " + r["error"]}
    return {**base, **r["strategy"], "inputs": r["inputs"], "warnings": r["warnings"], "all": results().get(str(s["id"]))}


def results():
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(sid, row):
    with _LOCK:
        d = results()
        keep = {str(x["id"]) for x in STORE.load()}
        d = {k: v for k, v in d.items() if k in keep}
        if str(sid) in keep:                         # not when it was deleted while it was being tested
            d[str(sid)] = row
        files.write(FILE, json.dumps(d))


def test_all(sid, symbols=None, loader=None, log=print):
    """Run one setup on every stock's daily candles: its record, today's entries and the trades still open."""
    from . import cpu
    s = script(sid)
    if s is None:
        return None
    syms = symbols if symbols is not None else [p.stem for p in sorted((B.ROOT / "1d").glob("*.pkl")) if p.stem not in SWING.SKIP]
    loader = loader or (lambda x: B.load(x, "1d"))
    given = inputs(sid)
    STATE.update(running=s["id"], done=0, total=len(syms), error=None)
    trades, signals, opened, used, failed, last_day = [], [], [], 0, None, None
    try:
        for k, sym in enumerate(syms):
            cpu.gate()
            STATE["done"] = k
            df = loader(sym)
            if df is None or len(df) < MIN_BARS:
                continue
            r = P.run(s["code"], _rows(df), "1d", sym, True, cost("1d"), given)
            if not r["ok"]:
                failed = failed or f"{sym}: {r['error']}"
                if used == 0 and k >= 5:
                    raise RuntimeError(failed)
                continue
            used += 1
            last_day = max(last_day or 0, r["times"][-1])
            for t in r["strategy"]["trades"]:
                if t["status"] == "SIGNAL":
                    signals.append({**t, "sym": sym, "day": r["times"][-1]})
                elif t["status"] == "OPEN":
                    opened.append({**t, "sym": sym})
                else:
                    trades.append(t)
        signals = [x for x in signals if x["day"] == last_day]        # a stock without today's candle says nothing about today
        trades.sort(key=lambda t: t["t_out"])
        cut = trades[int(len(trades) * 0.7)]["t_out"] if trades else 0
        row = {"time": int(time.time()), "stocks": used, "updated": s.get("updated"), "inputs": given, "last_day": last_day, "summary": PS.summary(trades),
               "older": PS.summary([t for t in trades if t["t_out"] < cut]), "recent": PS.summary([t for t in trades if t["t_out"] >= cut]),
               "recent_from": cut, "signals": signals[:KEEP], "n_signals": len(signals),
               "open": sorted(opened, key=lambda t: -t["t_in"])[:KEEP], "n_open": len(opened), "failed": failed}
        _save(s["id"], row)
        log(f"panchasutra: setup \"{s['name']}\" tested on {used} stocks: {row['summary']}")
        return row
    except Exception as e:
        STATE["error"] = str(e)[:200]
        return {"error": STATE["error"]}
    finally:
        STATE["running"] = None


def test_in_background(sids, log=print):
    if STATE["running"] is not None:
        return False
    STATE["running"] = sids[0] if sids else None

    def go():
        from . import cpu
        try:
            with cpu.job("setups.test", "background"):
                for sid in sids:
                    test_all(sid, log=log)
        finally:
            STATE["running"] = None
    threading.Thread(target=go, daemon=True).start()
    return True


def stale():
    """Setups whose result over all stocks is missing or older than their script or the last close."""
    have = results()
    edge = M.now_ist().replace(hour=16, minute=30, second=0, microsecond=0).timestamp()
    if edge > time.time():
        edge -= 86400
    out = []
    for s in STORE.load():
        if s.get("kind") != "strategy":
            continue
        r = have.get(str(s["id"]))
        if r is None or r.get("updated") != s.get("updated") or r.get("inputs", {}) != inputs(s["id"]) or (r["time"] < edge and M.is_trading_day(M.now_ist().date())):
            out.append(s["id"])
    return out


def listing():
    have = results()
    return {"setups": [{"id": s["id"], "name": s["name"], "updated": s.get("updated"), "result": have.get(str(s["id"]))}
                       for s in STORE.load() if s.get("kind") == "strategy"], "state": dict(STATE), "example": PS.EXAMPLE}
