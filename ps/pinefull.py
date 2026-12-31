"""The rest of TradingView's built-ins, after ps/pine.py and ps/pinemore.py: candle plots, the remaining ta.*, matrix
algebra, lower timeframes, Heikin Ashi, the strategy's trade lists and figures, and requests for data the app does not
have (company results, dividends, economics), which give na with a warning so the rest of the script still runs."""
import math
import random
import re

import numpy as np

from . import pine as P
from . import pinemore as M
from . import pinestrat as PS
from .pine import CONST, HANDLERS, Color, PineError, handler, isna, num, truthy
from .pinemore import Arr, Mat, _arr, _mat, fn

# ---------------------------------------------------------------------------------------------------- constants
CONST.update({f"currency.{q}": q for q in ("AUD", "CAD", "CHF", "EUR", "GBP", "HKD", "JPY", "NZD", "NOK", "RUB", "SEK", "SGD", "TRY", "ZAR", "CNY", "BTC", "ETH", "USDT")})
CONST.update({"chart.is_kagi": False, "chart.is_linebreak": False, "chart.is_pnf": False, "chart.is_range": False, "syminfo.basecurrency": "",
              "syminfo.industry": None, "syminfo.sector": None, "settlement_as_close.inherit": "inherit", "settlement_as_close.on": "on",
              "settlement_as_close.off": "off", "backadjustment.inherit": "inherit", "backadjustment.on": "on", "backadjustment.off": "off",
              "dividends.gross": "gross", "dividends.net": "net", "earnings.actual": "actual", "earnings.estimate": "estimate",
              "earnings.standardized": "standardized", "splits.denominator": "denominator", "splits.numerator": "numerator"})


# ---------------------------------------------------------------------------------------------------- candles of the script's own
@handler("plotcandle", "plotbar")
def _candles(r, x):
    a = M.bind(r, x, ["open", "high", "low", "close", "title", "color", "wickcolor", "editable", "show_last", "bordercolor", "display", "format",
                      "precision", "force_overlay"] if x.fn == "plotcandle" else
               ["open", "high", "low", "close", "title", "color", "editable", "show_last", "display", "format", "precision", "force_overlay"])
    q = [num(a.get(k)) for k in ("open", "high", "low", "close")]
    c = r.candles.setdefault(x.id, {"kind": "candle" if x.fn == "plotcandle" else "bar", "title": str(a.get("title") or ""), "data": [None] * r.n})
    if None in q or a.get("display") == "none":
        return None
    col = a.get("color")
    plain = "#089981" if q[3] >= q[0] else "#F23645"
    css = lambda v, d: v.css() if isinstance(v, Color) else d
    body = css(col, plain) if "color" not in a or isinstance(col, Color) else "rgba(0,0,0,0)"
    c["data"][r.i] = [*(round(float(v), 6) for v in q), body, css(a.get("wickcolor"), body), css(a.get("bordercolor"), body)]


def candles(r):
    return [{**c, "data": c["data"]} for c in r.candles.values() if any(c["data"])]


# ---------------------------------------------------------------------------------------------------- ta
@handler("ta.cog")
def _cog(r, x):
    src, n = r.argv(x, ["source", "length"], 2)
    s = r.series(x)
    s.push(num(src))
    w = s.window(P._len(n))
    total = sum(w) if w else 0
    return -sum(v * (k + 1) for k, v in enumerate(reversed(w))) / total if total else None


@handler("ta.rci")
def _rci(r, x):
    src, n = r.argv(x, ["source", "length"], 2)
    s, n = r.series(x), P._len(n)
    s.push(num(src))
    w = s.window(n)
    if not w or n < 2:
        return None
    order = sorted(range(n), key=lambda i: w[i])
    price = [0.0] * n
    i = 0
    while i < n:                                     # equal prices share a rank
        j = i
        while j + 1 < n and w[order[j + 1]] == w[order[i]]:
            j += 1
        for k in range(i, j + 1):
            price[order[k]] = (i + j) / 2 + 1
        i = j + 1
    d = sum((t + 1 - price[t]) ** 2 for t in range(n))
    return (1 - 6 * d / (n * (n * n - 1))) * 100


PIVOTS = ("Traditional", "Fibonacci", "Woodie", "Classic", "DM", "Camarilla")


@handler("ta.pivot_point_levels")
def _pivots(r, x):
    """[P, R1, S1, ... R5, S5] from the candles between the last two times `anchor` was true."""
    kind, anchor, developing = r.argv(x, ["type", "anchor", "developing"], 2)
    st = r.st(x, lambda: {"cur": None, "prev": None, "open": None})
    i, b = r.i, r.b
    o, h, l, c = b["open"][i], b["high"][i], b["low"][i], b["close"][i]
    if truthy(anchor) and st["cur"] is not None:
        st["prev"], st["cur"] = st["cur"], None
        st["open"] = o
    st["cur"] = [o, h, l, c] if st["cur"] is None else [st["cur"][0], max(st["cur"][1], h), min(st["cur"][2], l), c]
    q = st["cur"] if truthy(developing) else st["prev"]
    out = [None] * 11
    if q:
        po, H, L, C = q
        p, rng = (H + L + C) / 3, H - L
        now = st["open"] if st["open"] is not None else po
        lv = []
        if kind == "Traditional":
            lv = [(2 * p - L, 2 * p - H), (p + rng, p - rng), (2 * p + (H - 2 * L), 2 * p - (2 * H - L)), (3 * p + (H - 3 * L), 3 * p - (3 * H - L)), (4 * p + (H - 4 * L), 4 * p - (4 * H - L))]
        elif kind == "Fibonacci":
            lv = [(p + .382 * rng, p - .382 * rng), (p + .618 * rng, p - .618 * rng), (p + rng, p - rng)]
        elif kind == "Woodie":
            p = (H + L + 2 * now) / 4
            r1, s1 = 2 * p - L, 2 * p - H
            r3, s3 = H + 2 * (p - L), L - 2 * (H - p)
            lv = [(r1, s1), (p + rng, p - rng), (r3, s3), (r3 + rng, s3 - rng)]
        elif kind == "Classic":
            lv = [(2 * p - L, 2 * p - H), (p + rng, p - rng), (p + 2 * rng, p - 2 * rng), (p + 3 * rng, p - 3 * rng)]
        elif kind == "DM":
            k = H + 2 * L + C if C < po else 2 * H + L + C if C > po else H + L + 2 * C
            p, lv = k / 4, [(k / 2 - L, k / 2 - H)]
        elif kind == "Camarilla":
            r5 = H / L * C
            lv = [(C + rng * 1.1 / 12, C - rng * 1.1 / 12), (C + rng * 1.1 / 6, C - rng * 1.1 / 6), (C + rng * 1.1 / 4, C - rng * 1.1 / 4),
                  (C + rng * 1.1 / 2, C - rng * 1.1 / 2), (r5, C - (r5 - C))]
        else:
            raise PineError(f"the pivot type must be one of {', '.join(PIVOTS)}")
        out[0] = p
        for k, (up, dn) in enumerate(lv):
            out[1 + 2 * k], out[2 + 2 * k] = up, dn
    return Arr(out)


def running(b, nm):
    out, acc = [], None
    for i in range(len(b["close"])):
        o, h, l, c, v = (b[k][i] for k in ("open", "high", "low", "close", "volume"))
        pc = b["close"][i - 1] if i else c
        pv = b["volume"][i - 1] if i else v
        if nm == "ta.iii":
            acc = (2 * c - h - l) / ((h - l) * v) if h != l and v else 0.0
        elif nm in ("ta.nvi", "ta.pvi"):
            acc = 1.0 if acc is None else acc
            if (v < pv if nm == "ta.nvi" else v > pv) and pc:
                acc += (c - pc) / pc * acc
        elif nm == "ta.wad":
            acc = (acc or 0.0) + (c - min(l, pc) if c > pc else c - max(h, pc) if c < pc else 0.0)
        else:                                        # ta.wvad
            acc = (c - o) / (h - l) * v if h != l else 0.0
        out.append(acc)
    return out


for _n in ("ta.iii", "ta.nvi", "ta.pvi", "ta.wad", "ta.wvad"):
    M.NAMES[_n] = lambda r, n=_n: r.pre(n)[r.i]
    M.HISTORY[_n] = lambda r, j, n=_n: r.pre(n)[j]
RUNNING = ("ta.iii", "ta.nvi", "ta.pvi", "ta.wad", "ta.wvad")


# ---------------------------------------------------------------------------------------------------- math, text
@handler("math.random")
def _random(r, x):
    """The same numbers each time the chart is drawn: from the seed (or the call) and the candle."""
    lo, hi, seed = r.argv(x, ["min", "max", "seed"])
    lo, hi = 0 if lo is None else num(lo), 1 if hi is None else num(hi)
    st = r.st(x, lambda: random.Random(int(num(seed)) if num(seed) is not None else x.id))
    return lo + (hi - lo) * st.random()


@fn("str.match", ["source", "regex"], 2)
def _match(s, rx):
    s, rx = M._s(s), M._s(rx)
    if len(rx) > 200 or re.search(r"[+*}]\)[+*{]", rx):
        raise PineError("that pattern is too complex")
    try:
        m = re.search(rx, s[:2000])
    except re.error:
        raise PineError("str.match() was given a pattern that is not valid") from None
    return m.group(0) if m else ""


@handler("timeframe.from_seconds")
def _from_seconds(r, x):
    s = int(num(r.argv(x, ["seconds"], 1)[0]) or 0)
    if s >= 2628003:
        return f"{s // 2628003}M"
    if s >= 604800:
        return f"{s // 604800}W"
    if s >= 86400:
        return f"{s // 86400}D"
    return str(max(1, -(-s // 60)))


fn("syminfo.ticker", ["symbol"], 1)(lambda s: None if s is None else str(s).split(":")[-1])
fn("syminfo.prefix", ["symbol"], 1)(lambda s: None if s is None else str(s).split(":")[0] if ":" in str(s) else "NSE")


# ---------------------------------------------------------------------------------------------------- matrices
def _np(m, square=False):
    m = _mat(m)
    a = np.array([[np.nan if num(q) is None else float(q) for q in row] for row in m.v], dtype=float).reshape(len(m.v), m.wide)
    if not a.size or np.isnan(a).any() or max(a.shape) > 300 or square and a.shape[0] != a.shape[1]:
        raise PineError("this needs a " + ("square " if square else "") + "matrix of numbers")
    return a


def _out(a):
    return Mat([[float(q) for q in row] for row in a], a.shape[1] if a.ndim > 1 else 1)


def _is(name, test, square=True):
    def f(m):
        m = _mat(m)
        if square and len(m.v) != m.wide:
            return False
        return test([[num(q) for q in row] for row in m.v], len(m.v), m.wide)
    fn(f"matrix.{name}", ["id"], 1)(f)


_is("is_zero", lambda a, n, w: all(q == 0 for row in a for q in row), False)
_is("is_binary", lambda a, n, w: all(q in (0, 1) for row in a for q in row), False)
_is("is_diagonal", lambda a, n, w: all(a[i][j] == 0 for i in range(n) for j in range(w) if i != j))
_is("is_identity", lambda a, n, w: all(a[i][j] == (i == j) for i in range(n) for j in range(w)))
_is("is_antidiagonal", lambda a, n, w: all(a[i][j] == 0 for i in range(n) for j in range(w) if i + j != n - 1))
_is("is_symmetric", lambda a, n, w: all(a[i][j] == a[j][i] for i in range(n) for j in range(w)))
_is("is_antisymmetric", lambda a, n, w: all(a[i][j] is not None and a[j][i] == -a[i][j] for i in range(n) for j in range(w)))
_is("is_triangular", lambda a, n, w: all(a[i][j] == 0 for i in range(n) for j in range(w) if i > j) or all(a[i][j] == 0 for i in range(n) for j in range(w) if i < j))
_is("is_stochastic", lambda a, n, w: all(q is not None and q >= 0 for row in a for q in row) and all(abs(sum(row) - 1) < 1e-9 for row in a), False)
fn("matrix.rank", ["id"], 1)(lambda m: int(np.linalg.matrix_rank(_np(m))))
fn("matrix.pinv", ["id"], 1)(lambda m: _out(np.linalg.pinv(_np(m))))
fn("matrix.eigenvalues", ["id"], 1)(lambda m: Arr(float(q.real) for q in np.linalg.eigvals(_np(m, True))))
fn("matrix.eigenvectors", ["id"], 1)(lambda m: _out(np.linalg.eig(_np(m, True))[1].real))


@fn("matrix.pow", ["id", "power"], 2)
def _x_pow(m, k):
    k = M.whole(k, "the power")
    if not 0 <= k <= 100:
        raise PineError("the power must be from 0 to 100")
    return _out(np.linalg.matrix_power(_np(m, True), k))


@fn("matrix.kron", ["id1", "id2"], 2)
def _x_kron(a, b):
    a, b = _np(a), _np(b)
    if a.size * b.size > 100_000:
        raise PineError("the matrices are too large")
    return _out(np.kron(a, b))


@fn("matrix.reshape", ["id", "rows", "columns"], 3)
def _x_reshape(m, n, w):
    m, n, w = _mat(m), M.whole(n), M.whole(w)
    flat = [q for row in m.v for q in row]
    if n * w != len(flat) or n < 0 or w < 0:
        raise PineError("the new shape must hold the same number of items")
    m.v, m.wide = [flat[i * w:(i + 1) * w] for i in range(n)], w


@fn("matrix.reverse", ["id"], 1)
def _x_reverse(m):
    m = _mat(m)
    m.v = [row[::-1] for row in m.v[::-1]]


@fn("matrix.swap_columns", ["id", "column1", "column2"], 3)
def _x_swapc(m, a, b):
    a, b = M._cell(m, 0, a)[1], M._cell(m, 0, b)[1]
    for row in m.v:
        row[a], row[b] = row[b], row[a]


@fn("matrix.concat", ["id1", "id2"], 2)
def _x_concat(a, b):
    a, b = _mat(a), _mat(b)
    if a.v and a.wide != b.wide:
        raise PineError("the two matrices must have the same number of columns")
    a.v.extend([list(q) for q in b.v])
    a.wide = b.wide
    M._grow(a.v)
    return a


# ---------------------------------------------------------------------------------------------------- data the app does not have
def _no_data(r, x):
    for a in list(x.args[0]) + list(x.args[1].values()):
        r.quiet(a)
    r.warn(f"{x.fn}() has no data in this app, so it gives na")
    return None


for _n in ("request.financial", "request.dividends", "request.earnings", "request.splits", "request.economic", "request.quandl", "request.seed",
           "request.currency_rate", "request.footprint"):
    HANDLERS[_n] = _no_data


@handler("ticker.heikinashi")
def _ha(r, x):
    s = r.argv(x, ["symbol"], 1)[0]
    return f"{M._symbol(s, r.b.get('sym', ''))}#HA"


@handler("ticker.modify", "ticker.inherit")
def _modify(r, x):
    a = r.argv(x, ["tickerid", "session", "adjustment", "backadjustment", "settlement_as_close"] if x.fn == "ticker.modify" else ["from_tickerid", "symbol"], 1)
    return a[0] if x.fn == "ticker.modify" else (a[1] or a[0])


@handler("ticker.renko", "ticker.kagi", "ticker.linebreak", "ticker.pointfigure")
def _other_chart(r, x):
    r.warn(f"{x.fn}() charts are not made here, so a request for one gives na")
    return "#NA"


def heikinashi(got):
    """{period: [time, o, h, l, c, v]} as Heikin Ashi candles."""
    out, was = {}, None
    for k in sorted(got):
        t, o, h, l, c, v = got[k]
        hc = (o + h + l + c) / 4
        ho = (o + c) / 2 if was is None else (was[0] + was[1]) / 2
        was = (ho, hc)
        out[k] = [t, ho, max(h, ho, hc), min(l, ho, hc), hc, v]
    return out


# ---------------------------------------------------------------------------------------------------- lower timeframes
@handler("request.security_lower_tf")
def _lower(r, x):
    """For each candle of the chart, an array of the values on the smaller candles inside it (from the stored 5-minute ones)."""
    from lab import bars as B
    names = ["symbol", "timeframe", "expression", "ignore_invalid_symbol", "currency", "ignore_invalid_timeframe", "calc_bars_count"]
    pos, kw = x.args
    node = {**dict(zip(names, pos)), **kw}
    if not {"symbol", "timeframe", "expression"} <= set(node):
        raise PineError("request.security_lower_tf() needs a symbol, a timeframe and an expression")
    want = node["expression"]
    if r.rec is not None:
        v = r.ev(want)
        r.rec.setdefault((r.ctx, x.id), {})[r.i] = v
        return [Arr([q]) for q in v] if isinstance(v, list) else Arr([v])       # the script goes on there too: it expects arrays
    sym, tf, mine = M._symbol(r.ev(node["symbol"]), r.b.get("sym", "")), M.timeframe(r.ev(node["timeframe"]), r.tf), M.timeframe("", r.tf)
    many = len(want.items) if want.k == "tuple" else 0
    key = ("lower", sym, tf)
    if key not in r.sec:
        got = {}
        if tf == mine:
            got = M._candles(r, sym, tf)
        elif tf[0] == "m" and tf[1] >= 5 and tf[1] % 5 == 0:
            got = M._gather(M._table(B.load(sym, "5m")), tf)
        if not got:
            r.warn(f"request.security_lower_tf() is empty: the app stores no candles smaller than 5 minutes, or none for {sym}")
        run, keys = M._other(r, sym, tf, got) if got else (None, [])
        inside = {}
        for i, k in enumerate(keys):
            t = run.b["time"][i]
            inside.setdefault(M.period(t, mine), []).append(i)
        r.sec[key] = (run, inside)
    run, inside = r.sec[key]
    vals = run.rec.get((r.ctx, x.id), {}) if run else {}
    here = [vals.get(i) for i in inside.get(M.period(r.b["time"][r.i], mine), [])]
    if many:
        return [Arr((v or [None] * many)[k] for v in here) for k in range(many)]
    return Arr(here)


# ---------------------------------------------------------------------------------------------------- the strategy's own figures
TRADES = ("commission", "entry_bar_index", "entry_comment", "entry_id", "entry_price", "entry_time", "exit_bar_index", "exit_comment", "exit_id",
          "exit_price", "exit_time", "max_drawdown", "max_runup", "profit", "profit_percent", "size", "max_drawdown_percent", "max_runup_percent")


def _trade(r, book, t, what):
    """One field of a trade: `t` a finished row, or the open one."""
    b = r.b
    open_ = "p_out" not in t
    i0 = t["i"] if open_ else t["bar"]
    i1 = r.i if open_ else min(r.i, i0 + t["days"] - 1)
    side, entry = t["side"], t["p_in"]
    out = b["close"][r.i] if open_ else t["p_out"]
    pct = side * (out / entry - 1) * 100 if open_ else t["pct"]
    size = book.capital / entry
    hi, lo = max(b["high"][i0:i1 + 1]), min(b["low"][i0:i1 + 1])
    worst, best = (lo, hi) if side > 0 else (hi, lo)
    down, up = max(0.0, side * (entry - worst)), max(0.0, side * (best - entry))
    return {"commission": 0.0, "entry_bar_index": i0, "entry_comment": "", "entry_id": str(t["id"] if open_ else t["name"]), "entry_price": entry,
            "entry_time": b["time"][i0] * 1000, "exit_bar_index": None if open_ else i1, "exit_comment": "" if open_ else t["reason"],
            "exit_id": "" if open_ else t["reason"], "exit_price": None if open_ else out, "exit_time": None if open_ else b["time"][i1] * 1000,
            "max_drawdown": down * size, "max_runup": up * size, "profit": pct / 100 * book.capital, "profit_percent": pct, "size": side * size,
            "max_drawdown_percent": down / entry * 100, "max_runup_percent": up / entry * 100}[what]


def _trade_fn(which, what):
    def h(r, x):
        n = r.argv(x, ["trade_num"], 1)[0]
        book = P._book(r, x)
        rows = book.trades if which == "closedtrades" else ([book.t] if book.t else [])
        n = M.whole(n, "the trade number")
        return _trade(r, book, rows[n], what) if 0 <= n < len(rows) else None
    HANDLERS[f"strategy.{which}.{what}"] = h


for _w in ("closedtrades", "opentrades"):
    for _q in TRADES:
        _trade_fn(_w, _q)

MORE_NAMES = ("eventrades", "netprofit_percent", "openprofit_percent", "grossprofit", "grossloss", "grossprofit_percent", "grossloss_percent", "max_drawdown",
              "max_drawdown_percent", "max_runup", "max_runup_percent", "avg_trade", "avg_winning_trade", "avg_losing_trade", "account_currency",
              "margin_liquidation_price")
PS.NAMES.update(f"strategy.{q}" for q in MORE_NAMES)
_value = PS.Book.value


def _more_value(self, nm, i):
    q = nm.partition(".")[2]
    if q not in MORE_NAMES:
        return _value(self, nm, i)
    money = [t["pct"] / 100 * self.capital for t in self.trades]
    win, loss = [v for v in money if v > 0], [-v for v in money if v < 0]
    if q == "account_currency":
        return "INR"
    if q == "margin_liquidation_price":
        return None
    if q in ("max_drawdown", "max_drawdown_percent", "max_runup", "max_runup_percent"):
        eq, peak, low, dd, ru = self.capital, self.capital, self.capital, 0.0, 0.0
        for v in money:
            eq += v
            peak, low = max(peak, eq), min(low, eq)
            dd, ru = max(dd, peak - eq), max(ru, eq - low)
        v = dd if "drawdown" in q else ru
        return v / self.capital * 100 if q.endswith("percent") else v
    open_ = _value(self, "strategy.openprofit", i)
    return {"eventrades": sum(v == 0 for v in money), "netprofit_percent": self.realised / self.capital * 100, "openprofit_percent": open_ / self.capital * 100,
            "grossprofit": sum(win), "grossloss": sum(loss), "grossprofit_percent": sum(win) / self.capital * 100, "grossloss_percent": sum(loss) / self.capital * 100,
            "avg_trade": sum(money) / len(money) if money else None, "avg_winning_trade": sum(win) / len(win) if win else None,
            "avg_losing_trade": sum(loss) / len(loss) if loss else None}[q]


PS.Book.value = _more_value
fn("strategy.convert_to_account", ["value"], 1)(lambda v: v)
fn("strategy.convert_to_symbol", ["value"], 1)(lambda v: v)


@handler("strategy.default_entry_qty")
def _qty(r, x):
    px = num(r.argv(x, ["fill_price"], 1)[0])
    return P._book(r, x).capital / px if px else None


@handler("strategy.margin_call")
def _margin(r, x):
    r.argv(x, ["action"])
    r.warn("Margin is not simulated")
