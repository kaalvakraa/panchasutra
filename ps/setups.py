"""Your own trade setups: the strategy() scripts saved in the Pine editor, tested on one stock's chart or on every
stock, and checked after each close for new entries. Paper only: nothing here places an order."""
import json
import threading
import time
from datetime import datetime

from lab import bars as B
from lab import swing as SWING
from sm import market as M

from . import costs as COST
from . import data as D
from . import files
from . import pine as P
from . import pinedata as PD
from . import pinestore as STORE
from . import pinestrat as PS

FILE = D.DIR / "setups.json"               # each setup's result over all stocks
STATE = {"running": None, "done": 0, "total": 0, "error": None}
_LOCK = threading.Lock()
KEEP = 60                                  # signals and open trades of a setup sent to the charts; the file has them all
MAX_KEEP = 5000                            # only so that a fault cannot fill the disk
MIN_BARS = 120


def _kind(tf):
    """"1d", "1wk", "1mo" or "intraday", typed time frames included."""
    from lab import charttf as TF
    try:
        return TF.kind(tf)
    except ValueError:
        return "intraday"


def cost(tf):
    if _kind(tf) != "intraday":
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


def base_kind(s):
    """'swing' or 'intraday' for your version of a built-in strategy, '' for a setup of your own."""
    return str(s.get("base") or "").partition(":")[0]


def on_chart(sid, sym, tf, candles, exit_mode=""):
    """One setup on one chart: the same answer as the built-in systems give (/api/lab/trades)."""
    s = script(sid)
    if s is None:
        return {"sym": sym, "trades": [], "note": "That setup is no longer saved."}
    # your version of a built-in starts with the built-in's own exits; the smart stop is a choice, as it is on the original
    smart = exit_mode == "smart" if s.get("base") else exit_mode != "script"
    base = {"sym": sym, "tf": tf, "strat": s["name"], "exit": "smart" if smart else "script", "custom": s["id"], "swing": _kind(tf) == "1d", "base": s.get("base"),
            "exit_name": ("its exits and the smart trailing stop" if smart else "its own exits") if s.get("base") else
            "your exits and the smart trailing stop" if smart else "your script's own exits",
            "cost_pct": round(cost(tf) * 100, 3)}
    if base_kind(s) == "intraday" and _kind(tf) != "intraday":
        return {**base, "trades": [], "note": "This strategy trades within the day: open the 5m chart."}
    if candles is None or len(candles) < 30:
        return {**base, "trades": [], "note": "Not enough candles for this setup yet."}
    r = P.run(s["code"], candles, tf, sym, smart, cost(tf), inputs(sid), now=time.time())
    if not r["ok"]:
        return {**base, "trades": [], "note": "The setup stopped: " + r["error"]}
    return {**base, **r["strategy"], "inputs": r["inputs"], "warnings": r["warnings"], "all": _short(results().get(str(s["id"])))}


def _short(row):
    """A setup's result with its lists cut: the counts beside them stay whole (STOCKS IN RADAR shows every stock)."""
    return row if row is None else {**row, "signals": (row.get("signals") or [])[:KEEP], "open": (row.get("open") or [])[:KEEP]}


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


def finished(sym):
    """A stock's stored daily candles, without today's when it was saved before the closing prices came out."""
    df = B.load(sym, "1d")
    now = M.now_ist()
    if df is None or not len(df) or df.index[-1].date() != now.date():
        return df
    at = datetime.fromtimestamp(B.path(sym, "1d").stat().st_mtime, M.IST)
    done = (15, 45)
    return df if (now.hour, now.minute) >= done and (at.hour, at.minute) >= done else df.iloc[:-1]


def last_candle(rows):
    """What a list says about a stock's last candle: its close, the change on the day in % and the value traded (rupees)."""
    c, before = rows[-1]["close"], rows[-2]["close"] if len(rows) > 1 else 0
    return {"close": round(c, 2), "chg": round((c / before - 1) * 100, 2) if before else None, "value": round(c * rows[-1]["volume"])}


def all_stocks():
    """Every stock with stored daily candles (the app's normal list), without the indices."""
    return [p.stem for p in sorted((B.ROOT / "1d").glob("*.pkl")) if p.stem not in SWING.SKIP]


def test_all(sid, symbols=None, loader=None, log=print):
    """Run one setup on every stock's daily candles: its record, today's entries and the trades still open."""
    from . import cpu
    s = script(sid)
    if s is None:
        return None
    if base_kind(s) == "intraday":                    # daily candles say nothing about a strategy for the 5-minute chart
        return None
    syms = symbols if symbols is not None else all_stocks()
    loader = loader or finished
    given, prices = inputs(sid), PD.Data("", "1d")      # Nifty's candles are read once for all stocks
    STATE.update(running=s["id"], done=0, total=len(syms), error=None)
    trades, signals, opened, used, failed, last_day, n_failed, n_short = [], [], [], 0, None, None, 0, 0
    try:
        for k, sym in enumerate(syms):
            cpu.gate()
            STATE["done"] = k
            df = loader(sym)
            rows = _rows(df) if df is not None else []
            if len(rows) < MIN_BARS:
                n_short += 1
                continue
            r = P.run(s["code"], rows, "1d", sym, not s.get("base"), cost("1d"), given, prices.stock(sym))
            if not r["ok"]:
                failed = failed or f"{sym}: {r['error']}"
                n_failed += 1
                if used == 0 and k >= 5:
                    raise RuntimeError(failed)
                continue
            used += 1
            last_day = max(last_day or 0, r["times"][-1])
            for t in r["strategy"]["trades"]:
                if t["status"] == "SIGNAL":
                    signals.append({**t, "sym": sym, "day": r["times"][-1], **last_candle(rows)})
                elif t["status"] == "OPEN":
                    opened.append({**t, "sym": sym, "day": r["times"][-1], **last_candle(rows)})
                else:
                    trades.append(t)
        signals = [x for x in signals if x["day"] == last_day]        # a stock without today's candle says nothing about today
        trades.sort(key=lambda t: t["t_out"])
        cut = trades[int(len(trades) * 0.7)]["t_out"] if trades else 0
        row = {"time": int(time.time()), "stocks": used, "updated": s.get("updated"), "inputs": given, "last_day": last_day, "summary": PS.summary(trades),
               "older": PS.summary([t for t in trades if t["t_out"] < cut]), "recent": PS.summary([t for t in trades if t["t_out"] >= cut]),
               "recent_from": cut, "signals": sorted(signals, key=lambda t: -t["value"])[:MAX_KEEP], "n_signals": len(signals),
               "open": sorted(opened, key=lambda t: -t["t_in"])[:MAX_KEEP], "n_open": len(opened), "failed": failed, "n_failed": n_failed, "n_short": n_short}
        _save(s["id"], row)
        log(f"panchasutra: setup \"{s['name']}\" tested on {used} stocks: {row['summary']}")
        return row
    except Exception as e:
        STATE["error"] = str(e)[:200]
        return {"error": STATE["error"]}
    finally:
        STATE["running"] = None


def claim(sid):
    """One test over all stocks at a time: True when it is this one's turn. The one who claims it sets STATE["running"]
    back to None (test_all does)."""
    with _LOCK:
        if STATE["running"] is not None:
            return False
        STATE.update(running=sid, done=0, total=0)
        return True


def test_in_background(sids, log=print):
    if not sids or not claim(sids[0]):
        return False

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


def candles_day():
    """The last day whose finished candles are in: the day of the newest end-of-day scan made after that day's closing
    prices were out. None before the first one."""
    from . import store as S
    for x in S.scans("eod", 20):
        try:
            day = datetime.fromisoformat(str(x["as_of"])[:10])
        except ValueError:
            continue
        if x.get("started") and float(x["started"]) >= day.replace(hour=15, minute=45, tzinfo=M.IST).timestamp():
            return day.date().isoformat()
    return None


def behind(row, day):
    """The result is about an older day than `day`'s candles (candles_day)."""
    return day is not None and (not row.get("last_day") or datetime.fromtimestamp(row["last_day"], M.IST).date().isoformat() < day)


def stale():
    """Setups whose result over all stocks is missing or older than their script, its settings or the last day's candles."""
    mine = [s for s in STORE.load() if s.get("kind") == "strategy" and base_kind(s) != "intraday"]
    if not mine:
        return []
    have, day = results(), candles_day()
    return [s["id"] for s in mine for r in [have.get(str(s["id"]))]
            if r is None or r.get("updated") != s.get("updated") or r.get("inputs", {}) != inputs(s["id"]) or behind(r, day)]


def listing():
    have = results()
    return {"setups": [{"id": s["id"], "name": s["name"], "updated": s.get("updated"), "base": s.get("base"), "result": _short(have.get(str(s["id"])))}
                       for s in STORE.load() if s.get("kind") == "strategy"], "state": dict(STATE), "example": PS.EXAMPLE}
