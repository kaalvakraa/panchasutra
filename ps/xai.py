"""Explainable AI for the top 10: SHAP values from a small model trained on your own price history.

The 28 filters are fixed rules, so they have nothing for SHAP to explain by themselves. This module trains a
model that estimates how likely a stock is to close higher a while later, from the same indicators the filters
check (RSI, ADX and DMI, MACD, the moving averages, the Ichimoku cloud, volume, the day's range):

    end of day: will the close 5 trading days later be higher than today's close?   (daily bars)
    intraday:   will the close one hour later be higher than this hour's close?      (hourly bars)

The model is gradient-boosted decision trees (depth 3), written here with numpy so the app needs no extra
library. Each top-10 stock then gets exact SHAP values (Shapley values computed tree by tree, over every subset
of the features a tree uses, with the training data's split proportions standing in for the missing
features: the "path-dependent" TreeSHAP definition). They say which indicators pushed the stock's chance above
or below the average stock's, and by how much. The values add up exactly to the model's output minus its
average output.

The model only explains: the ranking stays the number of filters a stock matches. It is retrained once a week
after the end-of-day scan, and each training is checked on the most recent 15% of the dates it never saw; that
score (AUC, where 0.5 is a coin toss) is shown next to every explanation so you can judge how much to read into it.
Nothing leaves your computer."""
import json
import math
import threading
import time

import numpy as np
import pandas as pd

from sm import market as M

from . import data as D
from . import files
from . import indicators as I

DIR = M.DATA / "ps"
KINDS = {
    "eod": {"tf": "1d", "frame": "d", "ahead": 5, "bars": 1000, "what": "close higher 5 trading days later"},
    "intraday": {"tf": "60m", "frame": "h1", "ahead": 1, "bars": 1200, "what": "close higher one hour later"},
}
STATE = {"training": None, "error": None, "progress": "", "done": 0, "total": 0}
_LOCK = threading.Lock()
_MODELS = {}
_CACHE = {}


def _pct(a, b):
    return (a / b.replace(0, np.nan) - 1) * 100


# key, label, how to show the value, fn(indicator table) -> Series
FEATURES = [
    ("rsi14", "RSI (14)", "{:.0f}", lambda f: f["rsi14"]),
    ("adx14", "ADX (14)", "{:.0f}", lambda f: f["adx14"]),
    ("di_spread", "+DI minus -DI", "{:+.1f}", lambda f: f["pdi14"] - f["mdi14"]),
    ("macd_hist", "MACD histogram, % of price", "{:+.2f}%", lambda f: (f["macd"] - f["macds"]) / f["close"] * 100),
    ("vs_ema20", "Price vs 20 EMA", "{:+.1f}%", lambda f: _pct(f["close"], f["ema20"])),
    ("vs_ema50", "Price vs 50 EMA", "{:+.1f}%", lambda f: _pct(f["close"], f["ema50"])),
    ("ema20_vs_50", "20 EMA vs 50 EMA", "{:+.1f}%", lambda f: _pct(f["ema20"], f["ema50"])),
    ("vs_ema89h", "Price vs 89 EMA of highs", "{:+.1f}%", lambda f: _pct(f["close"], f["ema89_high"])),
    ("vs_cloud_top", "Price vs Ichimoku cloud top", "{:+.1f}%", lambda f: _pct(f["close"], f["cloud_top"])),
    ("vs_cloud_bottom", "Price vs Ichimoku cloud bottom", "{:+.1f}%", lambda f: _pct(f["close"], f["cloud_bottom"])),
    ("conv_vs_base", "Ichimoku conversion vs base line", "{:+.1f}%", lambda f: _pct(f["conversion"], f["base"])),
    ("range_pos", "Where the close sits in the bar's range", "{:.0%}", lambda f: f["range_pos"]),
    ("range_vs_min20", "Bar's range vs the narrowest of the last 20", "{:.1f}x", lambda f: f["range"] / f["min_range_prev20"].replace(0, np.nan)),
    ("rvol", "Volume vs its 20-bar average", "{:.1f}x", lambda f: f["rvol"]),
    ("vol5_vs_20", "5-bar volume vs 20-bar volume", "{:.2f}x", lambda f: f["vol_sma5"] / f["vol_sma20"].replace(0, np.nan)),
    ("ret1", "Change over the last bar", "{:+.1f}%", lambda f: f["close"].pct_change() * 100),
    ("ret5", "Change over the last 5 bars", "{:+.1f}%", lambda f: f["close"].pct_change(5) * 100),
    ("vs_high10", "Price vs the 10-bar high", "{:+.1f}%", lambda f: _pct(f["close"], f["max_high10"])),
    ("vs_low10", "Price vs the 10-bar low", "{:+.1f}%", lambda f: _pct(f["close"], f["min_low10"])),
]
NAMES = [k for k, *_ in FEATURES]


def feature_table(ind):
    """The model's inputs from an indicator table (ps.indicators.build)."""
    if ind is None or not len(ind):
        return pd.DataFrame(columns=NAMES)
    out = pd.DataFrame({k: fn(ind) for k, _, _, fn in FEATURES}, index=ind.index)
    return out.replace([np.inf, -np.inf], np.nan)


# ----------------------------------------------------------------------------- gradient-boosted trees (numpy)
def _bins(X, n=64):
    edges = []
    for j in range(X.shape[1]):
        q = np.unique(np.quantile(X[:, j], np.linspace(0, 1, n + 1)[1:-1]))
        edges.append(q)
    B = np.empty(X.shape, dtype=np.uint8, order="F")      # column by column: each feature's bins are contiguous
    for j, e in enumerate(edges):
        B[:, j] = np.searchsorted(e, X[:, j], side="right")
    return B, edges


def _grow(B, edges, g, h, idx, depth, max_depth, min_leaf, lam, lr, tree):
    """Add the node for rows `idx` to `tree` (lists f, t, l, r, v, c) and return its position."""
    from . import cpu
    cpu.gate()                                     # background work: keeps to its share of the processor
    pos = len(tree["f"])
    gi, hi = g[idx], h[idx]                        # gathered once per node, not once per feature (same trees, 25% less time)
    G, H = gi.sum(), hi.sum()
    for k in ("f", "t", "l", "r"):
        tree[k].append(-1)
    tree["v"].append(float(-G / (H + lam) * lr))
    tree["c"].append(float(len(idx)))
    if depth >= max_depth or len(idx) < 2 * min_leaf:
        return pos
    best = (0.0, None, None)
    base = G * G / (H + lam)
    for j in range(B.shape[1]):
        nb = len(edges[j]) + 1
        if nb < 2:
            continue
        bj = B[:, j][idx]
        gs = np.bincount(bj, weights=gi, minlength=nb).cumsum()[:-1]
        hs = np.bincount(bj, weights=hi, minlength=nb).cumsum()[:-1]
        cs = np.bincount(bj, minlength=nb).cumsum()[:-1]
        ok = (cs >= min_leaf) & (len(idx) - cs >= min_leaf)
        if not ok.any():
            continue
        gain = gs ** 2 / (hs + lam) + (G - gs) ** 2 / (H - hs + lam) - base
        gain[~ok] = -np.inf
        b = int(np.argmax(gain))
        if gain[b] > best[0]:
            best = (float(gain[b]), j, b)
    if best[1] is None:
        return pos
    j, b = best[1], best[2]
    go_left = B[:, j][idx] <= b
    tree["f"][pos], tree["t"][pos] = j, float(edges[j][b])
    tree["l"][pos] = _grow(B, edges, g, h, idx[go_left], depth + 1, max_depth, min_leaf, lam, lr, tree)
    tree["r"][pos] = _grow(B, edges, g, h, idx[~go_left], depth + 1, max_depth, min_leaf, lam, lr, tree)
    return pos


def _tree_out(tree, X):
    out = np.zeros(len(X))
    node = np.zeros(len(X), dtype=int)
    f, t, l, r, v = (np.asarray(tree[k]) for k in ("f", "t", "l", "r", "v"))
    for _ in range(16):
        leaf = f[node] < 0
        if leaf.all():
            break
        go = ~leaf
        x = X[np.arange(len(X))[go], f[node[go]]]
        node[go] = np.where(x <= t[node[go]], l[node[go]], r[node[go]])
    out[:] = v[node]
    return out


MAX_ROWS = 100_000      # training rows at most: a fixed-seed sample of the rest (about 4 times quicker, same AUC)


def fit(X, y, trees=150, max_depth=3, min_leaf=None, lam=1.0, lr=0.1, on_tree=None, max_rows=MAX_ROWS):
    """Logistic-loss gradient boosting. Returns a model dict (JSON-safe). Above `max_rows` rows it trains on a
    random sample of that many (seed 0, so the same data gives the same model)."""
    X, y = np.asarray(X, float), np.asarray(y, float)
    if max_rows and len(X) > max_rows:
        keep = np.sort(np.random.default_rng(0).choice(len(X), max_rows, replace=False))
        X, y = X[keep], y[keep]
    min_leaf = min_leaf or max(50, len(X) // 400)
    B, edges = _bins(X)
    p0 = min(max(y.mean(), 1e-4), 1 - 1e-4)
    base = math.log(p0 / (1 - p0))
    margin = np.full(len(X), base)
    model = {"base": base, "trees": []}
    idx = np.arange(len(X))
    for n_tree in range(trees):
        if on_tree:
            on_tree(n_tree, trees)
        p = 1 / (1 + np.exp(-margin))
        g, h = p - y, np.maximum(p * (1 - p), 1e-6)
        tree = {k: [] for k in ("f", "t", "l", "r", "v", "c")}
        _grow(B, edges, g, h, idx, 0, max_depth, min_leaf, lam, lr, tree)
        margin += _tree_out(tree, X)
        model["trees"].append(tree)
    return model


def margin(model, X):
    X = np.atleast_2d(np.asarray(X, float))
    return model["base"] + sum(_tree_out(t, X) for t in model["trees"])


def predict(model, X):
    return 1 / (1 + np.exp(-margin(model, X)))


def _cond_exp(tree, x, S, node=0):
    """E[tree output | features in S fixed to x], others averaged by the training cover (path-dependent)."""
    f = tree["f"][node]
    if f < 0:
        return tree["v"][node]
    l, r = tree["l"][node], tree["r"][node]
    if f in S:
        return _cond_exp(tree, x, S, l if x[f] <= tree["t"][node] else r)
    cl, cr = tree["c"][l], tree["c"][r]
    return (cl * _cond_exp(tree, x, S, l) + cr * _cond_exp(tree, x, S, r)) / (cl + cr)


def _leaves(tree):
    """[(value, expected share, {feature: [(threshold, went left)], ...}, {feature: cover share})] for every leaf."""
    out, todo = [], [(0, {}, {})]
    while todo:
        n, tests, share = todo.pop()
        f = tree["f"][n]
        if f < 0:
            out.append((tree["v"][n], [(j, tests[j], share[j]) for j in tests]))
            continue
        l, r = tree["l"][n], tree["r"][n]
        cl, cr = tree["c"][l], tree["c"][r]
        for child, left, c in ((l, True, cl), (r, False, cr)):
            todo.append((child, {**tests, f: tests.get(f, ()) + ((tree["t"][n], left),)}, {**share, f: share.get(f, 1.0) * c / (cl + cr)}))
    return out


_WEIGHTS = {k: [math.factorial(s) * math.factorial(k - s - 1) / math.factorial(k) for s in range(k)] for k in range(1, 9)}
_LEAVES = {}


def shap_values(model, x):
    """Exact SHAP values for one row: phi[j] for every feature, plus the expected margin.
    sum(phi) + expected == margin(model, x). Worked out leaf by leaf: a leaf depends only on the few features on its
    way down, and the features that are not on it get nothing from it."""
    x = np.asarray(x, float)
    key = id(model["trees"])
    kept = _LEAVES.get(key)
    if kept is None or kept[0] is not model["trees"]:
        if len(_LEAVES) > 8:
            _LEAVES.clear()
        kept = _LEAVES[key] = (model["trees"], [_leaves(t) for t in model["trees"]])
    phi = [0.0] * len(x)
    expected = model["base"]
    row = x.tolist()
    for leaves in kept[1]:
        for value, path in leaves:
            z = [q for _, _, q in path]
            expected += value * math.prod(z)
            k = len(path)
            if not k or not value:
                continue
            o = [1.0 if all((row[j] <= t) == left for t, left in tests) else 0.0 for j, tests, _ in path]
            w = _WEIGHTS[k]
            for i in range(k):
                # by[n]: the sum over the groups of n other features on this path of what reaches the leaf
                by = [1.0]
                for m in range(k):
                    if m != i:
                        nxt = [0.0] * (len(by) + 1)
                        for n, q in enumerate(by):
                            nxt[n] += q * z[m]
                            nxt[n + 1] += q * o[m]
                        by = nxt
                phi[path[i][0]] += value * (o[i] - z[i]) * sum(q * w[n] for n, q in enumerate(by))
    return np.array(phi), expected


def auc(y, s):
    y, s = np.asarray(y), np.asarray(s)
    pos, neg = y == 1, y == 0
    if not pos.any() or not neg.any():
        return None
    r = pd.Series(s).rank().to_numpy()
    return float((r[pos].sum() - pos.sum() * (pos.sum() + 1) / 2) / (pos.sum() * neg.sum()))


# ----------------------------------------------------------------------------- training on your history
def _path(kind):
    return DIR / f"xai_{kind}.json"


def training_rows(kind, symbols, log=print):
    k = KINDS[kind]
    xs, ys, ts, te = [], [], [], []
    for i, sym in enumerate(symbols):
        if i % 20 == 0:
            STATE.update(progress=f"{kind}: reading {i} of {len(symbols)} stocks", done=i, total=2 * len(symbols))
        try:
            df = D._load(sym, k["tf"])
        except Exception:
            df = None
        if df is None or len(df) < 120:
            continue
        df = df.iloc[-k["bars"]:]
        ft = feature_table(I.build(df, k["tf"] != "1d"))
        fwd = df["close"].shift(-k["ahead"])
        y = (fwd > df["close"]).astype(float)
        ok = ft.notna().all(axis=1) & fwd.notna()
        if ok.sum() < 50:
            continue
        xs.append(ft[ok].to_numpy(float))
        ys.append(y[ok].to_numpy(float))
        ts.append(np.asarray(df.index[ok].asi8))
        # when each row's answer is known: the time of the bar `ahead` bars later
        te.append(pd.Series(df.index.asi8, index=df.index).shift(-k["ahead"])[ok].to_numpy("int64"))
    if not xs:
        return None
    return np.vstack(xs), np.concatenate(ys), np.concatenate(ts), np.concatenate(te)


def split(t, t_end, test=0.15):
    """(train mask, test mask): test = the newest `test` share of rows; train = rows whose answer was known by then."""
    cut = np.quantile(t, 1 - test)
    return t_end <= cut, t > cut


def train(kind, symbols=None, log=print):
    """Train and save the model for `kind`. Returns its summary."""
    symbols = symbols if symbols is not None else D.universe()["cash"]
    rows = training_rows(kind, symbols, log)
    if rows is None:
        raise ValueError(f"Not enough {kind} price history yet to train the explanation model.")
    X, y, t, t_end = rows
    # Train on the older 85% and test on the newer 15%. A training row whose answer (the price `ahead` bars later)
    # falls after the cut would let the test period leak into training, so those rows are left out of both.
    tr, te = split(t, t_end)
    STATE["progress"] = f"{kind}: training on {int(tr.sum())} rows"
    half = int(STATE.get("total") or 0) // 2
    model = fit(X[tr], y[tr], on_tree=lambda i, n: STATE.update(done=half + round(half * i / n)))
    score = auc(y[te], margin(model, X[te])) if te.any() else None
    model["dist"] = distribution(X[tr])
    model.update({"kind": kind, "features": NAMES, "trained": time.time(), "rows": int(tr.sum()), "test_rows": int(te.sum()),
                  "auc": round(score, 3) if score is not None else None, "rate": round(float(y.mean()), 3),
                  "what": KINDS[kind]["what"], "stocks": len(set(symbols))})
    DIR.mkdir(parents=True, exist_ok=True)
    files.write(_path(kind), json.dumps(model))
    with _LOCK:
        _MODELS[kind] = model
        _CACHE.clear()
    log(f"panchasutra: {kind} explanation model trained on {model['rows']} rows, test AUC {model['auc']}")
    return summary(kind)


def distribution(X, bins=10):
    """Per feature: decile edges of the training rows and the share of rows in each bin (to spot drift later)."""
    out = {}
    for j, name in enumerate(NAMES):
        col = X[:, j][np.isfinite(X[:, j])]
        if len(col) < bins * 5:
            continue
        inner = np.unique(np.quantile(col, np.linspace(0, 1, bins + 1)[1:-1]))
        edges = np.concatenate([[-1e300], inner, [1e300]])
        h = np.histogram(col, bins=edges)[0].astype(float)
        out[name] = {"edges": [float(e) for e in edges], "shares": [float(x) for x in h / h.sum()], "mean": float(col.mean())}
    return out


def recent_rows(kind, symbols, since=None, window=None, max_stocks=150):
    """Recent feature rows for the drift check: (X of the last `window` bars of up to `max_stocks` stocks, and the rows
    after `since` whose answer is already known as (X, y) for the recent hit rate)."""
    k = KINDS[kind]
    window = window or (20 if kind == "eod" else 60)
    syms = list(symbols)
    if len(syms) > max_stocks:
        syms = [syms[i] for i in np.linspace(0, len(syms) - 1, max_stocks).astype(int)]
    xs, xl, yl = [], [], []
    for sym in syms:
        try:
            df = D._load(sym, k["tf"])
        except Exception:
            df = None
        if df is None or len(df) < 120:
            continue
        df = df.iloc[-400:]
        ft = feature_table(I.build(df, k["tf"] != "1d"))
        ok = ft.notna().all(axis=1)
        xs.append(ft[ok].iloc[-window:].to_numpy(float))
        if since:
            fwd = df["close"].shift(-k["ahead"])
            after = pd.Series(df.index.asi8, index=df.index) > int(since * 1e9)
            lab = ok & fwd.notna() & after
            if lab.any():
                xl.append(ft[lab].to_numpy(float))
                yl.append((fwd[lab] > df["close"][lab]).astype(float).to_numpy())
    if not xs:
        return None
    X = np.vstack(xs)
    lab = (np.vstack(xl), np.concatenate(yl)) if xl else (None, None)
    return X, lab[0], lab[1]


def importance(model, X, rows=120):
    """Mean absolute SHAP value per feature over a sample of rows: how much the model leans on each."""
    if model is None or X is None or not len(X):
        return {}
    idx = np.linspace(0, len(X) - 1, min(rows, len(X))).astype(int)
    tot = np.zeros(len(NAMES))
    for i in idx:
        phi, _ = shap_values(model, X[i])
        tot += np.abs(phi)
    return {n: float(v / len(idx)) for n, v in zip(NAMES, tot)}


def load(kind):
    with _LOCK:
        if kind not in _MODELS:
            try:
                m = json.loads(_path(kind).read_text())
                _MODELS[kind] = m if m.get("features") == NAMES else None
            except Exception:
                _MODELS[kind] = None
        return _MODELS[kind]


def edge(auc_):
    """A plain badge for how much the model can tell apart, from its out-of-sample AUC (0.5 is a coin toss). The
    explanations describe what the model looked at; they are not a forecast to trade on."""
    if auc_ is None:
        return {"level": "unknown", "label": "Edge not measured yet", "auc": None}
    if auc_ < 0.55:
        lv, lb = "none", "No real edge"
    elif auc_ < 0.60:
        lv, lb = "weak", "Weak edge"
    elif auc_ < 0.70:
        lv, lb = "some", "Some edge"
    else:
        lv, lb = "strong", "Strong edge (check it)"
    return {"level": lv, "label": f"{lb}: test AUC {auc_:.2f}", "auc": auc_}


ROLE = "What the 5-day model sees"
NOTE = "This model is only slightly better than chance; it does not decide the Top 10."
EXPAND_AUC = 0.55            # below this test AUC the panel starts folded (a setting: shap_expand_auc)


def summary(kind):
    m = load(kind)
    if not m:
        return None
    out = {k: m.get(k) for k in ("trained", "rows", "test_rows", "auc", "rate", "what", "stocks")}
    out["edge"] = edge(m.get("auc"))
    out["role"] = ROLE
    out["note"] = NOTE
    return out


def _expand_at():
    try:
        from . import scanner as SC
        return float(SC.settings().get("shap_expand_auc", EXPAND_AUC))
    except Exception:
        return EXPAND_AUC


def due(kind, days=7):
    m = load(kind)
    return not m or time.time() - m.get("trained", 0) > days * 86400


def train_due(log=print, force=False):
    """Retrain the models older than a week (or missing). Run in the background."""
    if STATE["training"]:
        return
    try:
        for kind in KINDS:
            if force or due(kind):
                STATE["training"] = kind
                try:
                    train(kind, log=log)
                    STATE["error"] = None
                except Exception as e:
                    STATE["error"] = str(e)[:200]
                    log(f"panchasutra: {kind} explanation model not trained: {e}")
    finally:
        STATE["training"], STATE["progress"] = None, ""


def status():
    return {"training": STATE["training"], "progress": STATE["progress"], "error": STATE["error"],
            "models": {k: summary(k) for k in KINDS}}


# ----------------------------------------------------------------------------- one stock's explanation
class NotYet(Exception):
    """The explanation is being worked out in the background."""


def explain(sym, kind, top=6, wait=True):
    """SHAP explanation of the model's chance for `sym` now, or None when there is no model or no data. Without `wait`,
    NotYet when it needs work that takes a while; that work is then started."""
    kind = "eod" if kind == "combined" else kind
    if kind == "eod":                              # the 5-day model that ranks all stocks, once it is trained
        try:
            from . import forecast as FO
            better = FO.explain(sym, top, wait)
        except NotYet:
            raise
        except Exception:
            better = None
        if better:
            return better
    m = load(kind)
    if not m:
        return None
    key = (kind, sym, m["trained"])
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < 120:
        return hit[1]
    k = KINDS[kind]
    from . import live as LIVE
    fr = D.frames(sym, {k["frame"]}, live_1m=LIVE.bars_1m(sym, final_only=True)).get(k["frame"])
    ft = feature_table(fr)
    if not len(ft):
        return None
    row = ft.iloc[-1]
    if row.isna().any():
        row = row.fillna(ft.median())
    if row.isna().any():
        return None
    x = row.to_numpy(float)
    phi, expected = shap_values(m, x)
    mg = expected + phi.sum()
    p, p0 = 1 / (1 + math.exp(-mg)), 1 / (1 + math.exp(-expected))
    # SHAP values are in log-odds; share the change in chance out in the same proportions, so the points add up
    scale = (p - p0) / phi.sum() if abs(phi.sum()) > 1e-9 else 0.0
    items = []
    for j in np.argsort(-np.abs(phi))[:top]:
        key_, label, fmt, _ = FEATURES[j]
        try:
            shown = fmt.format(x[j])
        except (ValueError, TypeError):
            shown = f"{x[j]:.2f}"
        items.append({"feature": key_, "label": label, "value": float(x[j]), "shown": shown, "shap": round(float(phi[j]), 4),
                      "points": round(float(phi[j] * scale * 100), 1)})
    up = [i for i in items if i["points"] > 0][:2]
    down = [i for i in items if i["points"] < 0][:2]
    words = [f"The model gives {sym} a {p:.0%} chance to {m['what']}, against {p0:.0%} for the average stock."]
    if up:
        words.append("Pushing it up: " + "; ".join(f"{i['label']} at {i['shown']} ({i['points']:+.1f} points)" for i in up) + ".")
    if down:
        words.append("Pulling it down: " + "; ".join(f"{i['label']} at {i['shown']} ({i['points']:+.1f} points)" for i in down) + ".")
    out = {"method": "SHAP", "chance": round(p, 3), "average": round(p0, 3), "what": m["what"], "items": items, "text": " ".join(words),
           "model": {k: m.get(k) for k in ("trained", "rows", "auc", "stocks")}, "edge": edge(m.get("auc")), "role": ROLE,
           "note": NOTE, "expand": bool(m.get("auc") is not None and m.get("auc") >= _expand_at())}
    _CACHE[key] = (time.time(), out)
    return out
