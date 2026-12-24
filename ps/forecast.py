"""The 5-day model: which stocks are likely to be among the best over the next five trading days.

What it learns
    Two sets of gradient-boosted trees (the app's own numpy trees, ps/xai.py) read 37 numbers of every Nifty 500 and
    F&O stock at the close: returns over 1 to 120 days and their rank among all stocks, 12-month momentum, distance
    from averages and from the 52-week high and low, volatility, volume, RSI, and the state of the whole market. One
    learns the chance that the stock beats the middle stock over the next five days, the other the chance that it is
    among the best fifth. A stock's place is the average of its two places.

How it is checked
    Walk forward. For each of the last five blocks of about seven months the models are trained only on days that ended
    before the block (with a gap, so no answer leaks across), then pick ten stocks a day in it: bought at the next
    open, sold at the close five days later. The record shown is those days only, next to the average stock's, with
    delivery costs taken off. The stocks are today's index members, so firms that left the index are missing: the
    comparison with the average stock is fair, the plain return is a little flattering.

What it is not
    A promise. Most of the next five days is chance; the edge is small and there are months without any. It does not
    change the Top 10, which counts the filters a stock matches. Paper only."""
import json
import math
import threading
import time

import numpy as np
import pandas as pd

from lab import trail as TRAIL
from sm import market as M

from . import data as D
from . import files
from . import xai as X

FILE = D.DIR / "forecast.json"
AHEAD, BLOCK, BLOCKS, WARM = 5, 152, 5, 200
COST = 0.0022                        # a delivery round trip
TREES = {"rel": dict(trees=150, lr=0.1, max_depth=3), "top": dict(trees=200, lr=0.05, max_depth=4)}
VERSION = "five-day-1"
STATE = {"training": False, "progress": "", "done": 0, "total": 0, "error": None}
_LOCK = threading.Lock()
_MODEL = {"m": None, "mtime": None}
_TODAY = {"key": None, "d": None}
_TABLE = threading.Lock()              # one thread works the table out; the others wait for it
_WARM = {"on": False, "failed": None, "until": 0.0}

P0, P1 = "{:+.1f}%", "{:.0%}"
FEATURES = (
    [(f"ret{n}", f"Return over {n} day{'s' if n > 1 else ''}", P0, 100) for n in (1, 3, 5, 10, 20, 60, 120)]
    + [(f"rs{n}", f"{n}-day return, place among all stocks", P1, 1) for n in (5, 20, 60, 120)]
    + [("mom12_1", "12-month momentum, without the last month", P0, 100), ("rsmom", "12-month momentum, place among all stocks", P1, 1),
       ("atrp", "Usual daily range (ATR), % of price", "{:.1f}%", 100), ("vol20", "20-day volatility a day", "{:.1f}%", 100),
       ("volr", "Volatility, place among all stocks", P1, 1), ("vol5_60", "Volatility now vs its usual", "{:.1f}x", 1)]
    + [(f"ma{n}", f"Price vs {n}-day average", P0, 100) for n in (20, 50, 200)]
    + [("hi250", "Below the 52-week high", P0, 100), ("lo250", "Above the 52-week low", P0, 100), ("pos10", "Place in the 10-day range", P1, 1),
       ("rng", "Where the close sits in the day's range", P1, 1), ("body", "Day's candle, in ATR", "{:+.1f}", 1), ("gap", "Opening gap, in ATR", "{:+.1f}", 1),
       ("rvol", "Volume vs its 20-day average", "{:.1f}x", 1), ("v5_50", "5-day volume vs 50-day", "{:.1f}x", 1), ("turn", "Size of daily trading (log ₹)", "{:.1f}", 1),
       ("rsi", "RSI (14)", "{:.0f}", 1), ("rsi2", "RSI (2)", "{:.0f}", 1), ("beta", "Moves with the market", "{:.2f}", 1),
       ("m5", "Whole market, 5 days", P0, 100), ("m20", "Whole market, 20 days", P0, 100), ("m200", "Whole market vs its 200-day average", P0, 100),
       ("mvol", "Whole market's daily volatility", "{:.1f}%", 100), ("breadth", "Stocks above their 50-day average", P1, 1)])
NAMES = [k for k, *_ in FEATURES]


# ----------------------------------------------------------------------------------------------- the table of all stocks
def panel(symbols=None, loader=None):
    """{open, high, low, close, volume}: one column per stock, one row per day."""
    loader = loader or (lambda s: D._load(s, "1d"))
    got = {}
    for s in symbols if symbols is not None else D.universe()["cash"]:
        try:
            d = loader(s)
        except Exception:
            d = None
        if d is None or len(d) < 300:
            continue
        d = d.iloc[-1300:]
        d = d[~d.index.duplicated(keep="last")]
        got[s] = d.set_axis(d.index.normalize())
    if len(got) < 30:
        raise RuntimeError("not enough stocks with a year of daily candles yet")
    p = {k: pd.DataFrame({s: d[k] for s, d in got.items()}) for k in ("open", "high", "low", "close", "volume")}
    ok = p["close"].notna().mean(axis=1) > 0.3
    return {k: v[ok] for k, v in p.items()}


def features(p):
    """{name: array (days, stocks)}: each value uses its own day and earlier ones only."""
    o, h, l, c, v = (p[k] for k in ("open", "high", "low", "close", "volume"))
    r1 = c.pct_change(fill_method=None)
    mk = r1.mean(axis=1)
    ix = (1 + mk.fillna(0)).cumprod()
    f = {f"ret{n}": c / c.shift(n) - 1 for n in (1, 3, 5, 10, 20, 60, 120)}
    f.update({f"rs{n}": f[f"ret{n}"].rank(axis=1, pct=True) for n in (5, 20, 60, 120)})
    f["mom12_1"] = c.shift(21) / c.shift(250) - 1
    f["rsmom"] = f["mom12_1"].rank(axis=1, pct=True)
    tr = np.maximum(h - l, np.maximum((h - c.shift()).abs(), (l - c.shift()).abs()))
    atr = tr.ewm(alpha=1 / 14, min_periods=14).mean()
    f["atrp"], f["vol20"] = atr / c, r1.rolling(20).std()
    f["volr"] = f["vol20"].rank(axis=1, pct=True)
    f["vol5_60"] = r1.rolling(5).std() / r1.rolling(60).std()
    for n in (20, 50, 200):
        f[f"ma{n}"] = c / c.rolling(n).mean() - 1
    f["hi250"] = c / h.rolling(250, min_periods=120).max() - 1
    f["lo250"] = c / l.rolling(250, min_periods=120).min() - 1
    lo10 = l.rolling(10).min()
    f["pos10"] = (c - lo10) / (h.rolling(10).max() - lo10)
    f["rng"], f["body"], f["gap"] = (c - l) / (h - l).replace(0, np.nan), (c - o) / atr, (o - c.shift()) / atr
    f["rvol"], f["v5_50"] = v / v.rolling(20).mean(), v.rolling(5).mean() / v.rolling(50).mean()
    f["turn"] = np.log10((c * v).rolling(20).median() + 1)
    d = c.diff()
    for name, n, least in (("rsi", 14, 14), ("rsi2", 2, 5)):
        up, dn = (x.clip(lower=0).ewm(alpha=1 / n, min_periods=least).mean() for x in (d, -d))
        f[name] = 100 - 100 / (1 + up / dn)
    f["beta"] = r1.rolling(60).corr(mk)
    wide = {"m5": ix / ix.shift(5) - 1, "m20": ix / ix.shift(20) - 1, "m200": ix / ix.rolling(200).mean() - 1, "mvol": mk.rolling(20).std(),
            "breadth": (c > c.rolling(50).mean()).mean(axis=1)}
    out = {k: x.to_numpy(np.float32) for k, x in f.items()}
    out.update({k: np.repeat(s.to_numpy(np.float32)[:, None], c.shape[1], 1) for k, s in wide.items()})
    out["_atr"] = atr.to_numpy(float)
    return out


def _rows(f, mask):
    x = np.column_stack([f[k][mask] for k in NAMES]).astype(float)
    return np.nan_to_num(x, nan=0.0, posinf=0.0, neginf=0.0)


def _good(f):
    n = sum(np.isfinite(f[k]).astype(np.int16) for k in NAMES)
    return n >= 0.85 * len(NAMES)


def _fit(f, mask, y, tick):
    """The two models on the rows of `mask` (a fixed-seed sample when there are more than the trees need)."""
    at = np.flatnonzero(mask.ravel())
    if len(at) > X.MAX_ROWS:
        at = np.sort(np.random.default_rng(0).choice(at, X.MAX_ROWS, replace=False))
    m = np.zeros(mask.size, bool)
    m[at] = True
    m = m.reshape(mask.shape)
    x, place = _rows(f, m), y[m]
    return {k: X.fit(x, (place > (0.5 if k == "rel" else 0.8)).astype(float), on_tree=tick, **TREES[k]) for k in ("rel", "top")}


def _place(v):
    """Place of each value among the others, 0 to 1."""
    r = np.empty(len(v))
    r[np.argsort(v, kind="stable")] = np.arange(1, len(v) + 1)
    return r / max(1, len(v))


def _record(rows):
    """The walk-forward record from [(day, block, stocks' places, their 5-day returns)]."""
    top, every, win, ic, blocks, days = [], [], [], [], [], []
    for day, b, s, y in rows:
        if len(s) < 20:
            continue
        pick = y[np.argsort(-s, kind="stable")[:10]]
        top.append(pick.mean()), every.append(y.mean()), win.append((pick > COST).mean())
        ic.append(np.corrcoef(_place(s), _place(y))[0, 1]), blocks.append(b), days.append(day)
    if not top:
        return None
    top, every, blocks = np.array(top) * 100, np.array(every) * 100, np.array(blocks)
    edge = top - every
    n = max(1, len(edge) / AHEAD)                      # neighbouring days share four of their five days
    weekly = [{"day": days[i], "top": round(float(top[:i + 1:AHEAD].sum() - COST * 100 * len(top[:i + 1:AHEAD])), 2), "all": round(float(every[:i + 1:AHEAD].sum()), 2)}
              for i in range(0, len(days), AHEAD)]
    return {"days": len(top), "from": days[0], "to": days[-1], "top10": round(float(top.mean()), 2), "after_cost": round(float(top.mean() - COST * 100), 2),
            "average": round(float(every.mean()), 2), "edge": round(float(edge.mean()), 2), "win": round(float(np.mean(win) * 100), 1),
            "t": round(float(edge.mean() / (edge.std() or 1) * math.sqrt(n)), 1), "ic": round(float(np.nanmean(ic)), 3),
            "blocks": [{"from": days[int(np.argmax(blocks == b))], "edge": round(float(edge[blocks == b].mean()), 2)} for b in sorted(set(blocks.tolist()))], "curve": weekly}


def train(symbols=None, loader=None, log=print, blocks=BLOCKS, block=BLOCK):
    """Train, check walk-forward, save. A few minutes of background work, once a week."""
    with _LOCK:
        if STATE["training"]:
            return {"busy": True}
        STATE.update(training=True, error=None, done=0, total=(blocks + 1) * sum(t["trees"] for t in TREES.values()), progress="reading daily candles")
    try:
        p = panel(symbols, loader)
        f = features(p)
        good = _good(f)
        n_days = len(p["close"])
        fwd = (p["close"].shift(-AHEAD) / p["open"].shift(-1) - 1)
        y, place = fwd.to_numpy(float), fwd.rank(axis=1, pct=True).to_numpy(float)
        known = good & np.isfinite(y)
        known[:min(WARM, n_days // 3)] = False
        names = [str(d.date()) for d in p["close"].index]
        blocks = min(blocks, max(1, (n_days - AHEAD - 420) // block)) if n_days > 420 + block else 1
        block = min(block, n_days // 4)

        from . import cpu

        def tick(*_):
            STATE["done"] += 1
            cpu.gate()
        rows = []
        for b in range(blocks):
            a = n_days - (blocks - b) * block
            STATE["progress"] = f"checking on block {b + 1} of {blocks}, days it has not seen"
            m = known.copy()
            m[max(0, a - AHEAD - 1):] = False                 # every training answer was known before the block began
            if m.sum() < 5000:
                continue
            ms = _fit(f, m, place, tick)
            for d in range(a, min(a + block, n_days - AHEAD)):
                w = np.zeros_like(known)
                w[d] = known[d]
                if w.any():
                    x = _rows(f, w)
                    rows.append((names[d], b, _place(X.margin(ms["rel"], x)) + _place(X.margin(ms["top"], x)), y[d][known[d]]))
        STATE["progress"] = "training on everything up to today"
        models = _fit(f, known, place, tick)
        out = {"version": VERSION, "features": NAMES, "trained": M.now_ist().isoformat(timespec="seconds"), "stocks": p["close"].shape[1], "days": n_days,
               "rows": int(known.sum()), "last_day": names[-1], "record": _record(rows), "models": models}
        files.write(FILE, json.dumps(out))
        _MODEL.update(m=None, mtime=None)
        _TODAY.update(key=None, d=None)
        log(f"panchasutra: 5-day model trained on {out['stocks']} stocks; record {({k: v for k, v in (out['record'] or {}).items() if k not in ('curve', 'blocks')})}")
        return {k: v for k, v in out.items() if k != "models"}
    except Exception as e:
        STATE["error"] = str(e)[:200]
        log(f"panchasutra: 5-day model not trained: {e}")
        return {"error": STATE["error"]}
    finally:
        STATE.update(training=False, progress="")


def train_in_background(log=print):
    if STATE["training"]:
        return False

    def go():
        from . import cpu
        with cpu.job("train.five_day", "background"):
            train(log=log)
    threading.Thread(target=go, daemon=True).start()
    return True


def load():
    try:
        mt = FILE.stat().st_mtime
    except OSError:
        return None
    if _MODEL["m"] is None or _MODEL["mtime"] != mt:
        try:
            m = json.loads(FILE.read_text(encoding="utf-8"))
            _MODEL.update(m=m if m.get("features") == NAMES and m.get("version") == VERSION else None, mtime=mt)
        except Exception:
            return None
    return _MODEL["m"]


def due(days=7):
    m = load()
    try:
        return m is None or (M.now_ist() - pd.Timestamp(m["trained"])).days >= days
    except Exception:
        return True


# ----------------------------------------------------------------------------------------------- today's list
def _today_key(m):
    try:
        # while the market trades, the last finished day stays the same however often today's candle is written
        from . import store as S                  # ... and the evening's scan follows the last stock's download
        stamp = M.now_ist().date().isoformat() if M.market_status() == "open" else (
            D.B.path("RELIANCE", "1d").stat().st_mtime_ns, (S.latest_scan("eod") or {}).get("id"))
    except OSError:
        stamp = M.now_ist().date().isoformat()
    return m["trained"], stamp


def _kept(key):
    with _LOCK:
        return _TODAY["d"] if _TODAY["key"] == key else None


def _today():
    """Every stock's place at the last finished day (kept in memory until a newer day or a newer model). The first time
    it reads every stock's daily candles: about ten seconds, more on a busy PC."""
    m = load()
    if m is None:
        return None
    key = _today_key(m)
    d = _kept(key)
    if d is None:
        with _TABLE:
            d = _kept(key) or _table(m, key)
    return d


def _warm(key):
    """Work the table out in the background, once at a time. A failure is not tried again for ten minutes."""
    with _LOCK:
        if _WARM["on"]:
            return
        _WARM["on"] = True

    def go():
        from . import cpu
        try:
            with cpu.job("model.five_day_table", "interactive"):          # the screen is waiting for it
                _today()
        except Exception:
            _WARM.update(failed=key, until=time.monotonic() + 600)
        finally:
            _WARM["on"] = False
    threading.Thread(target=go, daemon=True).start()


def _table(m, key):
    p = panel()
    now = M.now_ist()
    if p["close"].index[-1].date() == now.date() and now.hour * 60 + now.minute < 15 * 60 + 35:
        p = {k: v.iloc[:-1] for k, v in p.items()}                # today's candle is still forming
    p = {k: v.iloc[-320:] for k, v in p.items()}
    f = features(p)
    w = np.zeros(p["close"].shape, bool)
    w[-1] = _good(f)[-1] & np.isfinite(p["close"].to_numpy(float)[-1])
    x = _rows(f, w)
    rel, top = X.predict(m["models"]["rel"], x), X.predict(m["models"]["top"], x)
    score = (_place(rel) + _place(top)) / 2
    d = {"day": str(p["close"].index[-1].date()), "syms": [s for s, k in zip(p["close"].columns, w[-1]) if k], "x": x, "rel": rel, "top": top, "score": score,
         "order": np.argsort(-score, kind="stable"), "close": p["close"].to_numpy(float)[-1][w[-1]], "atr": f["_atr"][-1][w[-1]]}
    with _LOCK:
        _TODAY.update(key=key, d=d)
    return d


def _why(m, x, top=6):
    phi, expected = X.shap_values(m["models"]["top"], x)
    mg = expected + phi.sum()
    p, p0 = 1 / (1 + math.exp(-mg)), 1 / (1 + math.exp(-expected))
    scale = (p - p0) / phi.sum() if abs(phi.sum()) > 1e-9 else 0.0
    items = []
    for j in np.argsort(-np.abs(phi))[:top]:
        k, label, fmt, mult = FEATURES[j]
        items.append({"feature": k, "label": label, "value": float(x[j]), "shown": fmt.format(x[j] * mult), "shap": round(float(phi[j]), 4), "points": round(float(phi[j] * scale * 100), 1)})
    return items, p, p0


def picks(n=20):
    """Today's best places, with a stop for a paper trade, and the model's record."""
    m = load()
    head = {"state": dict(STATE), "model": None if m is None else {k: m.get(k) for k in ("trained", "stocks", "days", "rows", "record", "version")}}
    if m is None:
        return {**head, "picks": [], "note": "The 5-day model has not been trained yet. It trains by itself after the market closes, or now with Train."}
    d = _today()
    out = []
    for place, j in enumerate(d["order"][:n], 1):
        items, _, _ = _why(m, d["x"][j], 3)
        c, a = d["close"][j], d["atr"][j]
        out.append({"rank": place, "symbol": d["syms"][j], "close": round(float(c), 2), "chance_top": round(float(d["top"][j]) * 100, 1), "chance_beat": round(float(d["rel"][j]) * 100, 1),
                    "stop": round(float(c - 2 * a), 2) if math.isfinite(a) else None, "risk_pct": round(float(200 * a / c), 1) if math.isfinite(a) else None, "why": items})
    return {**head, "day": d["day"], "ranked": len(d["syms"]), "picks": out, "trail": TRAIL.STEPS}


WHAT = "be among the best fifth of stocks over the next 5 trading days"


def edge():
    r = (load() or {}).get("record")
    if not r:
        return {"level": "unknown", "label": "Edge not measured yet", "auc": None}
    ok = r["edge"] > 0 and r["t"] >= 2
    return {"level": "weak" if ok else "none", "auc": None,
            "label": (f"Small tested edge: its top 10 made {r['edge']:+.2f}% more than the average stock per 5 days" if ok
                      else f"No reliable edge: {r['edge']:+.2f}% per 5 days against the average stock")}


def explain(sym, top=6, wait=True):
    """One stock's place and what put it there, in the same shape as ps/xai.explain (`wait` as there)."""
    m = load()
    if m and not wait:
        key = _today_key(m)
        if _kept(key) is None:
            if _WARM["failed"] == key and time.monotonic() < _WARM["until"]:
                return None
            _warm(key)
            raise X.NotYet
    d = _today() if m else None
    if not d or sym not in d["syms"]:
        return None
    j = d["syms"].index(sym)
    items, p, p0 = _why(m, d["x"][j], top)
    place = int(np.flatnonzero(d["order"] == j)[0]) + 1
    words = [f"The 5-day model puts {sym} at place {place} of {len(d['syms'])}, with a {p:.0%} chance to {WHAT} ({p0:.0%} for the average stock)."]
    for lead, side in (("Pushing it up: ", [i for i in items if i["points"] > 0][:2]), ("Pulling it down: ", [i for i in items if i["points"] < 0][:2])):
        if side:
            words.append(lead + "; ".join(f"{i['label']} at {i['shown']} ({i['points']:+.1f} points)" for i in side) + ".")
    return {"method": "SHAP", "chance": round(p, 3), "average": round(p0, 3), "what": WHAT, "items": items, "text": " ".join(words), "place": place, "of": len(d["syms"]),
            "model": {"trained": pd.Timestamp(m["trained"]).timestamp(), "rows": m["rows"], "auc": None, "stocks": m["stocks"]}, "edge": edge(), "role": X.ROLE, "note": NOTE,
            "expand": edge()["level"] == "weak"}


NOTE = "A small edge, tested on days the model never saw. It does not decide the Top 10."
