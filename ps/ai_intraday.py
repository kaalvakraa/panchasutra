"""AI intraday trade suggestions for NSE stocks, on 5-minute candles.

What it is
    Two gradient-boosted tree models (the app's own numpy trees, ps/xai.py), one for longs and one for shorts. Each
    reads the latest closed 5-minute candle of a stock and estimates the chance that a trade entered at the next
    candle's open, with a stop 3 ATR away and a target 4.5 ATR away, ends in profit after Indian intraday charges by
    the 15:15 square-off.

Where the design comes from
    The inputs follow the Alpha158 recipe of Microsoft's open-source Qlib project (MIT licence): candle shape
    (KMID, KLEN, KUP, KLOW), returns over several bars, the close's place in its recent range (RSV), volatility,
    volume against its average and price against its averages. The labels follow the "triple barrier" method (stop,
    target or time, whichever comes first), so the model learns from trades, not from tomorrow's price. No
    pretrained model is used: none is published for NSE 5-minute candles with an honest out-of-sample record, so this
    one is trained on your own price history, and its record on days it never saw is shown with every suggestion.

Made for Indian markets
    The 09:15 to 15:30 session; nothing new after 14:30 and every trade squared off at 15:15 (brokers close intraday
    positions from about 15:20); the opening range (first 15 minutes); yesterday's high, low and close and the
    morning gap; the session's running VWAP; intraday charges from ps/costs.json (STT on the sell leg, exchange,
    SEBI, stamp duty, GST, brokerage); shorts as intraday (MIS) trades only.

What it is not
    A promise. It is checked on the last 30% of trading days, which it never trained on, and that record (trades,
    win rate, average R after charges, AUC) is shown next to its suggestions. Paper trading only: the app never
    places real orders."""
import json
import math
import threading
import time

import numpy as np
import pandas as pd

from lab import trail as TRAIL
from sm import market as M

from . import costs as COST
from . import data as D
from . import files
from . import indicators as I
from . import xai as X

FILE = D.DIR / "ai_intraday.json"
STOP_ATR, TARGET_ATR = 3.0, 4.5     # in 5-minute ATRs. One ATR is so near that charges alone cost 0.4 of the risk; at three it is about 0.13
NOTIONAL = 100_000.0                 # rupees per trade, for charges in R
ENTRY_FROM, ENTRY_TO, SQUARE_OFF = (9, 30), (14, 30), (15, 15)
TEST_SHARE = 0.30
MAX_STOCKS = 150
STEP = 2                             # every 2nd candle goes into training (neighbouring candles are near copies)
TREES = 120
PICK_SHARE = 0.12                    # the threshold: the chance the top 12% of training candles reach
STATE = {"training": False, "progress": "", "done": 0, "total": 0, "error": None}
_LOCK = threading.Lock()
_MODEL = {"m": None, "mtime": None}

FEATURES = [
    ("kmid", "Candle body, % of open"), ("klen", "Candle range, % of open"), ("kup", "Upper wick, % of open"),
    ("klow", "Lower wick, % of open"), ("ret1", "Return over 1 candle %"), ("ret3", "Return over 3 candles %"),
    ("ret6", "Return over 6 candles %"), ("ret12", "Return over 12 candles %"), ("std12", "Volatility, 12 candles"),
    ("rsv12", "Close in its 12-candle range"), ("ma20", "Close vs 20-candle average %"), ("ema9_21", "EMA 9 vs EMA 21 %"),
    ("rsi14", "RSI (14)"), ("adx14", "ADX (14)"), ("di", "+DI minus -DI"), ("vwap", "Distance from VWAP, in ATR"),
    ("atr_pct", "ATR, % of price"), ("vol_ratio", "Volume vs 20-candle average"), ("tod", "Time of day"),
    ("or_pos", "Close in the opening range"), ("day_ret", "Move since the open %"), ("gap", "Morning gap %"),
    ("pdh", "Distance from yesterday's high, in ATR"), ("pdl", "Distance from yesterday's low, in ATR"),
    ("corr10", "Price and volume moving together (10)")]
NAMES = [k for k, _ in FEATURES]


# ------------------------------------------------------------------------------------------------ inputs
def _session(df):
    """Only the regular session's candles (09:15 to 15:25 starts), in India time, oldest first."""
    if df is None or not len(df):
        return None
    idx = df.index
    if idx.tz is None:
        idx = idx.tz_localize(M.IST)
    else:
        idx = idx.tz_convert(M.IST)
    df = df.set_axis(idx).sort_index()
    m = idx.hour * 60 + idx.minute
    df = df[(m >= 555) & (m <= 925)]
    df = df[~df.index.duplicated(keep="last")]
    return df.dropna(subset=["open", "high", "low", "close"])


def features(df):
    """The model's inputs for every 5-minute candle of `df` (session candles, IST)."""
    o, h, l, c, v = (df[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close", "volume"))
    ind = I.build(df, True)
    day = df.index.normalize()
    new_day = np.r_[True, day[1:] != day[:-1]]
    first = np.flatnonzero(new_day)[np.cumsum(new_day) - 1]
    f = {}
    with np.errstate(divide="ignore", invalid="ignore"):
        f["kmid"] = (c - o) / o * 100
        f["klen"] = (h - l) / o * 100
        f["kup"] = (h - np.fmax(o, c)) / o * 100
        f["klow"] = (np.fmin(o, c) - l) / o * 100
        for n in (1, 3, 6, 12):
            f[f"ret{n}"] = (c / I._shift(c, n) - 1) * 100
        r1 = np.r_[np.nan, np.diff(np.log(c))]
        f["std12"] = I._roll(r1, 12, np.std) * 100
        hh, ll = I._roll(h, 12, np.max), I._roll(l, 12, np.min)
        f["rsv12"] = (c - ll) / np.where(hh == ll, np.nan, hh - ll)
        f["ma20"] = (c / I._roll(c, 20, np.mean) - 1) * 100
        f["ema9_21"] = (I._ema(c, 9) / I._ema(c, 21) - 1) * 100
        f["rsi14"] = ind["rsi14"].to_numpy()
        f["adx14"] = ind["adx14"].to_numpy()
        f["di"] = (ind["pdi14"] - ind["mdi14"]).to_numpy()
        atr = I._wilder(I._tr(h, l, c), 14)
        f["vwap"] = (c - ind["vwap"].to_numpy()) / atr
        f["atr_pct"] = atr / c * 100
        f["vol_ratio"] = v / I._roll(I._shift(v, 1), 20, np.mean)
        mins = df.index.hour * 60 + df.index.minute
        f["tod"] = (np.asarray(mins) - 555) / 375
        # opening range: the first three candles (09:15 to 09:30)
        k = np.arange(len(c)) - first
        orh = pd.Series(np.where(k < 3, h, np.nan)).groupby(first).transform("max").to_numpy()
        orl = pd.Series(np.where(k < 3, l, np.nan)).groupby(first).transform("min").to_numpy()
        f["or_pos"] = np.where(k >= 2, (c - orl) / np.where(orh == orl, np.nan, orh - orl), np.nan)
        f["day_ret"] = (c / o[first] - 1) * 100
        # yesterday's high / low / close from the 5-minute candles themselves
        g = pd.DataFrame({"h": h, "l": l, "c": c, "d": first})
        daily = g.groupby("d").agg(h=("h", "max"), l=("l", "min"), c=("c", "last"))
        prev = daily.shift(1)
        pdh, pdl, pdc = (prev[col].reindex(first).to_numpy() for col in ("h", "l", "c"))
        f["gap"] = (o[first] / pdc - 1) * 100
        f["pdh"] = (c - pdh) / atr
        f["pdl"] = (c - pdl) / atr
        lv = pd.Series(np.log1p(v))
        f["corr10"] = pd.Series(c).rolling(10).corr(lv).to_numpy()
    out = pd.DataFrame(f, index=df.index)[NAMES]
    return out.replace([np.inf, -np.inf], np.nan), atr


# ------------------------------------------------------------------------------------------------ labels: trades
def _cost_r(entry, stop):
    risk = abs(entry - stop)
    if not risk or not entry:
        return 0.0
    qty = NOTIONAL / entry
    return COST.charges("intraday", NOTIONAL, NOTIONAL)["total"] / (qty * risk)


def trades_for_day(o, h, l, c, mins, atr, side):
    """For every candle of one day: the net R (after charges) of a trade entered at the next candle's open with the
    stop and target set from this candle's ATR, ended at the stop, the target or the 15:15 square-off.
    -> (net R array with NaN where no trade can start, exit index array, exit price array)."""
    n = len(o)
    R = np.full(n, np.nan)
    xi = np.full(n, -1)
    xp = np.full(n, np.nan)
    sq = np.flatnonzero(mins <= SQUARE_OFF[0] * 60 + SQUARE_OFF[1] - 5)
    if not len(sq):
        return R, xi, xp
    last = sq[-1]                                    # the candle that closes at 15:15
    can = (mins >= ENTRY_FROM[0] * 60 + ENTRY_FROM[1] - 5) & (mins <= ENTRY_TO[0] * 60 + ENTRY_TO[1]) & ~np.isnan(atr)
    idx = np.flatnonzero(can & (np.arange(n) + 1 <= last))
    if not len(idx):
        return R, xi, xp
    e = idx + 1
    entry = o[e]
    risk = atr[idx] * STOP_ATR
    stop = entry - side * risk
    tgt = entry + side * atr[idx] * TARGET_ATR
    j = np.arange(n)
    live = (j[None, :] >= e[:, None]) & (j[None, :] <= last)
    if side > 0:
        hit_s = live & (l[None, :] <= stop[:, None])
        hit_t = live & (h[None, :] >= tgt[:, None])
    else:
        hit_s = live & (h[None, :] >= stop[:, None])
        hit_t = live & (l[None, :] <= tgt[:, None])
    js = np.where(hit_s.any(1), hit_s.argmax(1), n + 1)
    jt = np.where(hit_t.any(1), hit_t.argmax(1), n + 1)
    stop_first = (js <= jt) & (js <= last)
    tgt_first = (jt < js) & (jt <= last)
    exit_i = np.where(stop_first, js, np.where(tgt_first, jt, last))
    # a gap through the stop fills at that candle's open, not at the stop
    gap_fill = np.where(side > 0, np.minimum(stop, o[np.minimum(exit_i, n - 1)]), np.maximum(stop, o[np.minimum(exit_i, n - 1)]))
    exit_p = np.where(stop_first, np.where(exit_i > e, gap_fill, stop), np.where(tgt_first, tgt, c[last]))
    gross = side * (exit_p - entry) / risk
    cost = np.array([_cost_r(a, b) for a, b in zip(entry, stop)])
    R[idx] = gross - cost
    xi[idx] = exit_i
    xp[idx] = exit_p
    return R, xi, xp


def smart_exit(o, h, l, c, atr, mins, i, side):
    """The trade from candle i managed by the app's smart trailing stop (lab/trail.py) instead of the fixed target.
    -> (net R, exit index, exit price) or None."""
    e = i + 1
    day_end = np.flatnonzero(np.diff(mins[e:]) < 0)
    end = e + (int(day_end[0]) if len(day_end) else len(mins) - 1 - e)
    sq = [j for j in range(e, end + 1) if mins[j] <= SQUARE_OFF[0] * 60 + SQUARE_OFF[1] - 5]
    if not sq or not math.isfinite(atr[i]):
        return None
    stop = o[e] - side * atr[i] * STOP_ATR
    j, px, _, _ = TRAIL.follow(o, h, l, c, atr, e, stop, side, sq[-1], COST.charges("intraday", NOTIONAL, NOTIONAL)["total"] / NOTIONAL)
    return side * (px - o[e]) / abs(o[e] - stop) - _cost_r(o[e], stop), j, px


def stock_rows(df):
    """(feature table, long R, short R, ATR, exit info) for one stock's 5-minute history."""
    df = _session(df)
    if df is None or len(df) < 300:
        return None
    F, atr = features(df)
    o, h, l, c = (df[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    mins = np.asarray(df.index.hour * 60 + df.index.minute)
    day = df.index.normalize()
    RL, RS = np.full(len(df), np.nan), np.full(len(df), np.nan)
    XL, XS = np.full(len(df), -1), np.full(len(df), -1)
    PL, PS = np.full(len(df), np.nan), np.full(len(df), np.nan)
    starts = np.flatnonzero(np.r_[True, day[1:] != day[:-1]])
    ends = np.r_[starts[1:], len(df)]
    for a, b in zip(starts, ends):
        for side, R_, X_, P_ in ((1, RL, XL, PL), (-1, RS, XS, PS)):
            r, xi, xp = trades_for_day(o[a:b], h[a:b], l[a:b], c[a:b], mins[a:b], atr[a:b], side)
            R_[a:b] = r
            X_[a:b] = np.where(xi >= 0, xi + a, -1)
            P_[a:b] = xp
    return {"df": df, "F": F, "RL": RL, "RS": RS, "XL": XL, "XS": XS, "PL": PL, "PS": PS, "atr": atr}


# ------------------------------------------------------------------------------------------------ training
def _symbols():
    u = D.universe()
    syms = [s for s in D.members(u, "fno_stocks") if D._load(s, "5m") is not None]
    return syms[:MAX_STOCKS]


MODEL_VERSION = "ai-intraday-3"   # bumped when the inputs, labels or trees change
SEED = 20261220                   # fixed, so the same candles always train the same model


def data_source():
    """Where the stored 5-minute candles came from: the broker's history when one filled them, else Yahoo."""
    try:
        from . import brokerdata as BD
        if BD.STATE.get("intraday_days") or BD.STATE.get("filled"):
            return "broker history and Yahoo 5-minute candles"
    except Exception:
        pass
    return "Yahoo 5-minute candles (stored on this computer)"


def train(symbols=None, loader=None, log=print):
    """Train both models on the stored 5-minute candles and check them on the most recent 30% of days."""
    with _LOCK:
        if STATE["training"]:
            return {"busy": True}
        STATE.update(training=True, error=None, done=0, progress="reading candles")
    try:
        loader = loader or (lambda s: D._load(s, "5m"))
        syms = symbols if symbols is not None else _symbols()
        STATE["total"] = len(syms) + 2 * TREES
        rows = []
        from . import cpu
        for k, s in enumerate(syms):
            cpu.gate()
            STATE.update(done=k, progress=f"reading {s}")
            try:
                r = stock_rows(loader(s))
            except Exception:
                r = None
            if r:
                d = pd.DataFrame(r["F"]).assign(RL=r["RL"], RS=r["RS"], day=r["df"].index.normalize())
                rows.append(d.iloc[::STEP])
        if not rows:
            raise RuntimeError("no stored 5-minute candles yet: run an intraday scan or wait for the download")
        T = pd.concat(rows)
        T = T[T[NAMES].notna().sum(axis=1) >= len(NAMES) - 4]
        days = np.sort(T["day"].unique())
        if len(days) < 10:
            raise RuntimeError(f"only {len(days)} days of 5-minute candles; at least 10 are needed")
        cut = days[int(len(days) * (1 - TEST_SHARE))]          # by date: the earliest 70% of days train, the latest 30% test
        tr, te = T[T["day"] < cut], T[T["day"] >= cut]
        np.random.seed(SEED)
        out = {"trained": M.now_ist().isoformat(timespec="seconds"), "test_from": str(pd.Timestamp(cut).date()), "stocks": len(rows),
               "days": len(days), "train_days": int((days < cut).sum()), "test_days": int((days >= cut).sum()),
               "version": MODEL_VERSION, "seed": SEED, "source": data_source(), "rows_train": int(len(tr)), "rows_test": int(len(te)), "stop_atr": STOP_ATR, "target_atr": TARGET_ATR,
               "features": FEATURES, "models": {}, "threshold": {}, "test": {}}
        done = [len(syms)]

        def tick(n, total):
            done[0] += 1
            STATE.update(done=done[0])
        for side, col in (("long", "RL"), ("short", "RS")):
            STATE["progress"] = f"training the {side} model"
            a = tr[tr[col].notna()]
            b = te[te[col].notna()]
            Xa = np.nan_to_num(a[NAMES].to_numpy(float), nan=0.0)
            ya = (a[col].to_numpy() > 0).astype(float)
            model = X.fit(Xa, ya, trees=TREES, on_tree=tick)
            pa = X.predict(model, Xa)
            thr = float(np.quantile(pa, 1 - PICK_SHARE)) if len(pa) else 0.5
            Xb = np.nan_to_num(b[NAMES].to_numpy(float), nan=0.0)
            pb = X.predict(model, Xb) if len(Xb) else np.array([])
            yb = (b[col].to_numpy() > 0).astype(float)
            pick = pb >= thr
            rb = b[col].to_numpy()
            out["models"][side] = model
            out["threshold"][side] = round(thr, 4)
            out["test"][side] = {"auc": round(float(X.auc(yb, pb)), 3) if len(pb) and 0 < yb.sum() < len(yb) else None,
                                 "picked": int(pick.sum()), "win": round(float((rb[pick] > 0).mean() * 100), 1) if pick.any() else None,
                                 "avg_r": round(float(rb[pick].mean()), 3) if pick.any() else None,
                                 "all_avg_r": round(float(np.nanmean(rb)), 3) if len(rb) else None,
                                 "base_win": round(float((rb > 0).mean() * 100), 1) if len(rb) else None}
        files.write(FILE, json.dumps(out))
        _MODEL.update(m=None, mtime=None)
        log(f"panchasutra: AI intraday model trained on {out['stocks']} stocks, {out['days']} days; test {out['test']}")
        return {k: v for k, v in out.items() if k != "models"}
    except Exception as e:
        STATE["error"] = str(e)[:200]
        log(f"panchasutra: AI intraday training failed: {e}")
        return {"error": str(e)[:200]}
    finally:
        STATE.update(training=False, progress="")


def load():
    try:
        mt = FILE.stat().st_mtime
    except OSError:
        return None
    if _MODEL["m"] is None or _MODEL["mtime"] != mt:
        try:
            _MODEL.update(m=json.loads(FILE.read_text(encoding="utf-8")), mtime=mt)
        except Exception:
            return None
    return _MODEL["m"]


def status():
    m = load()
    return {**{k: v for k, v in STATE.items()}, "model": None if m is None else {k: m.get(k) for k in
            ("trained", "test_from", "stocks", "days", "train_days", "test_days", "version", "source", "threshold", "test",
             "rows_train", "rows_test")}}


def train_in_background(log=print):
    """Train in a background thread, accounted as background work (ps/cpu.py)."""
    if STATE["training"]:
        return False

    def go():
        from . import cpu
        with cpu.job("train.ai_intraday", "background"):
            train(log=log)
    threading.Thread(target=go, daemon=True).start()
    return True


def due(days=7):
    m = load()
    if m is None or m.get("version") != MODEL_VERSION:
        return True
    try:
        return (M.now_ist() - pd.Timestamp(m["trained"])).days >= days
    except Exception:
        return True


# ------------------------------------------------------------------------------------------------ one stock, for the chart
def _why(model, x, top=4):
    """The inputs that pushed this candle's chance up or down the most (SHAP values from ps/xai.py)."""
    try:
        sv = X.shap_values(model, x)[0]
    except Exception:
        return []
    order = np.argsort(-np.abs(sv))[:top]
    lab = dict(FEATURES)
    def shown(j):
        v = float(x[j])
        if not math.isfinite(v):
            return "unknown"
        if NAMES[j] == "tod":                         # the share of the session gone by, said as a clock time
            m = 555 + round(v * 375 / 5) * 5
            return f"{m // 60}:{m % 60:02d}"
        return f"{v:.2f}"
    return [{"feature": lab[NAMES[j]], "shown": shown(j), "value": None if not math.isfinite(x[j]) else round(float(x[j]), 2), "push": round(float(sv[j]), 3)}
            for j in order]


def closed_only(df, now=None):
    """Without the candle still forming: the model learned from finished candles, and a suggestion read from an
    unfinished one would come and go with every tick."""
    if df is None or not len(df) or df.index.tz is None:
        return df
    t = pd.Timestamp(now if now is not None else M.now_ist())
    t = t.tz_convert(df.index.tz) if t.tzinfo else t.tz_localize(M.IST).tz_convert(df.index.tz)
    return df[df.index + pd.Timedelta(minutes=5) <= t]


def verdict(m=None):
    """In plain words, whether the picks made money on the days the model never saw: "practice" when they did not."""
    m = m or load()
    if not m:
        return None
    got = [(k, v) for k, v in (m.get("test") or {}).items() if v.get("picked") and v.get("avg_r") is not None]
    if not got:
        return {"level": "unknown", "text": "Not checked yet."}
    n = sum(v["picked"] for _, v in got)
    r = sum(v["picked"] * v["avg_r"] for _, v in got) / n
    base = sum(v["picked"] * (v.get("all_avg_r") or 0) for _, v in got) / n
    where = f"on {m.get('test_days')} days it never saw"
    if r > 0.03 and (m.get("test_days") or 0) >= 20:
        return {"level": "some", "avg_r": round(r, 2), "text": f"Its picks made {r:+.2f}R on average after charges {where}."}
    return {"level": "practice", "avg_r": round(r, 2),
            "text": (f"Its picks made {r:+.2f}R on average after charges {where}" + (f" (any candle: {base:+.2f}R)" if base else "")
                     + (". Too few days to rely on." if r > 0 else ". It lost money in the test: do not use it for real trades."))}


_PICKS = {"key": None, "d": None, "busy": False}


def picks(now=None, wait=False):
    """The latest reading of every F&O stock, strongest first, and the model's record. Worked out in the background once
    per 5-minute candle, and only when somebody looks."""
    now = pd.Timestamp(now or M.now_ist())
    m = load()
    out = {"status": status(), "verdict": verdict(m), "paper_only": True, "stop_atr": STOP_ATR, "target_atr": TARGET_ATR}
    if m is None:
        return {**out, "picks": [], "note": "The intraday model is not trained yet. It trains by itself after 15:35, or now with Train."}
    key = (m["trained"], int(now.timestamp() // 300))

    def go():
        from . import cpu
        try:
            with cpu.job("ai.picks", "periodic"):
                d = _read_all(m, now)
            _PICKS.update(key=key, d=d)
        except Exception as e:
            _PICKS.update(key=key, d={"picks": [], "note": f"The stocks could not be read: {str(e)[:120]}"})
        finally:
            _PICKS["busy"] = False
    if _PICKS["key"] != key and not _PICKS["busy"]:
        _PICKS["busy"] = True
        if wait:
            go()
        else:
            threading.Thread(target=go, daemon=True).start()
    return {**out, "reading": _PICKS["busy"], **(_PICKS["d"] or {"picks": []})}


FRESH_MIN = 10         # minutes after its candle closed that a reading still counts as a signal


def _read_all(m, now):
    from . import cpu
    rows, last = [], None
    for s in _symbols():
        cpu.gate()
        try:
            df = closed_only(D.now_5m(s), now)
            df = _session(df)
            r = features(df.iloc[-450:]) if df is not None and len(df) >= 60 else None
            r = r[0] if isinstance(r, tuple) else r
        except Exception:
            r = None
        if r is None or not len(r):
            continue
        rows.append((s, df.index[-1], np.nan_to_num(r[NAMES].to_numpy(float)[-1], nan=0.0), float(df["close"].iloc[-1]), _atr_now(df)))
        last = max(last, df.index[-1]) if last is not None else df.index[-1]
    # a stock a candle or two behind (a quiet one, asked for once a minute) still counts; an older one says nothing about now
    rows = [x for x in rows if x[1] >= last - pd.Timedelta(minutes=10) and x[1].date() == last.date() and x[4]]
    if not rows:
        return {"picks": [], "note": "No 5-minute candles yet."}
    x = np.vstack([q[2] for q in rows])
    p = {1: X.predict(m["models"]["long"], x), -1: X.predict(m["models"]["short"], x)}
    need = {1: m["threshold"]["long"], -1: m["threshold"]["short"]}
    t = last.tz_convert(M.IST) if last.tzinfo else last
    mins = t.hour * 60 + t.minute
    today = t.date() == pd.Timestamp(now).date()
    age = pd.Timestamp(now) - (last + pd.Timedelta(minutes=5))
    old = today and M.market_status(pd.Timestamp(now).to_pydatetime()) == "open" and age > pd.Timedelta(minutes=FRESH_MIN)
    can = today and not old and ENTRY_FROM[0] * 60 + ENTRY_FROM[1] - 5 <= mins <= ENTRY_TO[0] * 60 + ENTRY_TO[1]
    out = []
    for i, (s, _, xi, c, a) in enumerate(rows):
        side = 1 if p[1][i] - need[1] >= p[-1][i] - need[-1] else -1
        ch = float(p[side][i])
        out.append({"symbol": s, "side": "buy" if side > 0 else "sell", "price": round(c, 2), "stop": round(c - side * a * STOP_ATR, 2), "target": round(c + side * a * TARGET_ATR, 2),
                    "chance": round(ch * 100, 1), "need": round(need[side] * 100, 1), "over": round((ch - need[side]) * 100, 1), "signal": bool(can and ch >= need[side]), "_i": i})
    out.sort(key=lambda q: -q["over"])
    for q in out[:20]:
        q["why"] = _why(m["models"]["long" if q["side"] == "buy" else "short"], x[q["_i"]], 3)
    for q in out:
        q.pop("_i")
    note = None if can else (f"The newest candle closed at {t + pd.Timedelta(minutes=5):%H:%M}, too long ago for a signal"
                             " (free prices come about 15 minutes late). For study only." if old else
                             "New intraday trades start from 09:30 to 14:30 on a trading day. This is the last candle's reading." if today
                             else f"No candle from today yet. This is the reading at the close of {t:%d %b}.")
    return {"picks": out[:20], "bar": t.isoformat(), "stocks": len(rows), "signals": sum(q["signal"] for q in out), "note": note}


def _atr_now(df, n=14):
    h, l, c = (df[k].to_numpy(float)[-120:] for k in ("high", "low", "close"))
    a = I.wilder(pd.Series(np.maximum(h[1:] - l[1:], np.maximum(np.abs(h[1:] - c[:-1]), np.abs(l[1:] - c[:-1])))), n).iloc[-1]
    return float(a) if a == a and a > 0 else None


def trades_for(sym, df=None, now=None, exit_mode=None):
    """exit_mode "smart": the same entries, managed by the smart trailing stop instead of the fixed target.
    What the stock window's trade panel shows for "AI intraday": this stock's trades on the days the model never
    trained on, and a suggestion for the next 5-minute candle (or why there is none)."""
    m = load()
    smart = exit_mode == "smart"
    base = {"sym": sym, "strat": "AI intraday · 5-minute", "exit": "smart" if smart else "", "swing": False, "ai": True,
            "exit_name": (f"stop {STOP_ATR:g} ATR, then the smart trailing stop, out by 15:15" if smart
                          else f"stop {STOP_ATR:g} ATR, target {TARGET_ATR:g} ATR, out by 15:15")}
    if m is None:
        from . import cpu
        if not STATE["training"] and not cpu.background_allowed():     # market hours: no minute of training unasked
            return {**base, "trades": [], "training": False, "train_now": True,
                    "note": "The AI model trains after market hours (from 15:35), or now if you choose Train now."}
        started = train_in_background()
        return {**base, "trades": [], "training": True,
                "note": ("Training the AI intraday model on your stored 5-minute candles. This takes a few minutes the first time."
                         if started or STATE["training"] else "The AI intraday model is not trained yet.") + (f" {STATE['error']}" if STATE.get("error") else "")}
    df = closed_only(df if df is not None else D.now_5m(sym), now)
    r = stock_rows(df)
    if r is None:
        return {**base, "trades": [], "note": f"Not enough 5-minute candles for {sym} yet."}
    F = np.nan_to_num(r["F"][NAMES].to_numpy(float), nan=0.0)
    PLong, PShort = X.predict(m["models"]["long"], F), X.predict(m["models"]["short"], F)
    tl, ts = m["threshold"]["long"], m["threshold"]["short"]
    idx = r["df"].index
    times = np.array([int(t.timestamp()) for t in idx])
    test_from = pd.Timestamp(m["test_from"]).tz_localize(M.IST)
    trades, busy_until = [], -1
    on = pd.Timestamp(now or M.now_ist())
    on = (on.tz_convert(M.IST) if on.tzinfo else on.tz_localize(M.IST)).date()
    before_square_off = idx[-1].date() == on and idx[-1].hour * 60 + idx[-1].minute < SQUARE_OFF[0] * 60 + SQUARE_OFF[1] - 5
    cost_pct = COST.charges("intraday", NOTIONAL, NOTIONAL)["total"] / NOTIONAL * 100
    c = r["df"]["close"].to_numpy()
    o = r["df"]["open"].to_numpy()
    hi, lo = r["df"]["high"].to_numpy(), r["df"]["low"].to_numpy()
    minutes = np.asarray(idx.hour * 60 + idx.minute)
    for i in range(len(F)):
        if idx[i] < test_from or i <= busy_until:
            continue
        for side, P, thr, Rk, Xk, Pk in ((1, PLong, tl, "RL", "XL", "PL"), (-1, PShort, ts, "RS", "XS", "PS")):
            R = r[Rk][i]
            if P[i] < thr or not math.isfinite(R) or r[Xk][i] < 0:
                continue
            e = i + 1
            entry, a = o[e], r["atr"][i]
            j, px = int(r[Xk][i]), float(r[Pk][i])
            if smart:
                got = smart_exit(o, hi, lo, c, r["atr"], minutes, i, side)
                if got is None:
                    continue
                R, j, px = got
            # neither stop nor target yet, and the day is not over: it still runs, and its numbers are those at the latest price
            running = before_square_off and j == len(F) - 1 and px == c[j]
            trades.append({"t_in": int(times[e]), "p_in": round(float(entry), 2), "side": side, "status": "OPEN" if running else "CLOSED",
                           "stop": round(float(entry - side * a * STOP_ATR), 2),
                           "target": None if smart else round(float(entry + side * a * TARGET_ATR), 2),
                           "t_out": int(times[j]), "p_out": round(px, 2), "R": round(float(R), 2),
                           "pct": round(float(side * (px / entry - 1) * 100) - cost_pct, 2), "chance": round(float(P[i]) * 100, 1)})
            busy_until = j
            break
    done = [t for t in trades if t["status"] == "CLOSED"]
    n = len(done)
    wins = sum(1 for t in done if t["R"] > 0)
    summary = {"n": n, "win": round(wins / n * 100) if n else None, "totR": round(sum(t["R"] for t in done), 2),
               "avgR": round(sum(t["R"] for t in done) / n, 2) if n else None, "pct": round(sum(t["pct"] for t in done), 2)}
    # the suggestion for the next candle, from the last closed one
    now = now or M.now_ist()
    k = len(F) - 1
    last_t = idx[k]
    mins = last_t.hour * 60 + last_t.minute
    pl, ps_ = float(PLong[k]), float(PShort[k])
    side = 1 if (pl - tl) >= (ps_ - ts) else -1
    p, thr = (pl, tl) if side > 0 else (ps_, ts)
    a = float(r["atr"][k]) if math.isfinite(r["atr"][k]) else None
    today = pd.Timestamp(now).tz_convert(M.IST).date() if pd.Timestamp(now).tzinfo else pd.Timestamp(now).date()
    in_window = last_t.date() == today and ENTRY_FROM[0] * 60 + ENTRY_FROM[1] - 5 <= mins <= ENTRY_TO[0] * 60 + ENTRY_TO[1]
    state = {"state": "NONE", "chance_long": round(pl * 100, 1), "chance_short": round(ps_ * 100, 1), "bar": str(last_t),
             "need_long": round(tl * 100, 1), "need_short": round(ts * 100, 1)}
    model = m["models"]["long" if side > 0 else "short"]
    state["why"] = _why(model, F[k])
    if a and p >= thr and in_window:
        entry = float(c[k])
        state.update(state="SIGNAL", side=side, p_in=round(entry, 2), stop=round(entry - side * a * STOP_ATR, 2),
                     target=None if smart else round(entry + side * a * TARGET_ATR, 2), chance=round(p * 100, 1))
    elif not in_window:
        state["reason"] = ("new intraday trades start from 09:30 to 14:30 on a trading day; this is the last candle's reading"
                           if last_t.date() == today else "no candle from today yet: the reading is from the last session")
    else:
        state["reason"] = f"the best chance is {p * 100:.0f}%, below the {thr * 100:.0f}% the model needs for a trade"
    tst = m.get("test", {})
    return {**base, "trades": trades, "summary": summary, "state": state, "cost_pct": round(cost_pct, 3),
            "model": {"trained": m.get("trained"), "test_from": m.get("test_from"), "stocks": m.get("stocks"), "days": m.get("days"),
                      "train_days": m.get("train_days"), "test_days": m.get("test_days"), "version": m.get("version"),
                      "source": m.get("source"),
                      "test": tst}}
