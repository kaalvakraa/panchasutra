"""Pine Script version 6: switch, arrays, maps, matrices, types, enums, methods, drawings, request.security. The script in
tests/pine/or_fib.pine is of the kind the client could not save: an opening range with Fibonacci targets, drawn with lines,
labels and boxes kept in arrays."""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from ps import pine as P
from ps import pinedata as PD
from ps import pinestore as PS

from helpers import walk

OR_FIB = (Path(__file__).parent / "pine/or_fib.pine").read_text(encoding="utf-8")


def rows(n, **k):
    df = walk(n, seed=4, **k)
    return [{"time": int(t.timestamp()), "open": r.open, "high": r.high, "low": r.low, "close": r.close, "volume": r.volume} for t, r in df.iterrows()]


@pytest.fixture(scope="module")
def five():
    return rows(600, freq="5min", intraday=True)


def run(body, candles, tf="5m", **k):
    return P.run('//@version=6\nindicator("x", overlay=true)\n' + body, candles, tf, "TEST", data=PD.Data("TEST", tf, daily=lambda s: None, nifty5=lambda: None), **k)


CASES = [
    ('type', 'type Pivot\n    float price = 0.0\n    int bar\n    string tag = "p"\nmethod move(Pivot this, float d = 1.0) =>\n    this.price += d\n    this\nvar p = Pivot.new(10, 3)\np.move()\np.move(d = 2)\nplot(p.price)\nplot(p.price[1])\nq = p.copy()\nq.price := -5\nplot(q.price)\nplot(p.price)',
     [1810.0, 1807.0, -5.0, 1810.0]),
    ('enum', 'enum S\n    buy = "Buy it"\n    sell\ns = input.enum(S.sell, "side")\nplot(s == S.sell ? 1 : 0)\nplot(str.length(str.tostring(S.buy)))',
     [1, 6]),
    ('map', 'm = map.new<string, float>()\nm.put("a", 1)\nmap.put(m, "b", 2.5)\nt = 0.0\nfor [k, v] in m\n    t += v\nplot(t)\nplot(m.size())\nplot(na(m.get("zz")) ? 1 : 0)',
     [3.5, 2, 1]),
    ('matrix', 'm = matrix.new<float>(2, 2, 1)\nm.set(0, 0, 3)\nplot(m.det())\nplot(m.mult(m).get(0, 0))\nplot(matrix.inv(m).get(0,0))',
     [2, 10, 0.5]),
    ('array', 'a = array.from(5, 1, 4)\na.sort(order.descending)\nplot(a.get(0))\nplot(a.get(-1))\nplot(a.avg())\nplot(a.indexof(4))\nplot(a.slice(0,2).sum())\nplot(array.new<float>(3, 2.0).sum())\nplot(a.percentile_nearest_rank(50))',
     [5, 1, 3.333333, 1, 9, 6, 4]),
    ('oob', 'a = array.new_float(0)\nplot(a.get(0))',
     'line 4: index 0 is outside'),
    ('switch', 'x = switch\n    close > 1e9 => 1\n    close > 0 =>\n        y = 5\n        y * 2\n    => 3\nplot(x)\nswitch "b"\n    "a" => x := 1\n    "b" => x := 7, x += 1\nplot(x)',
     [10, 8]),
    ('forv', 't = 0\nfor i = 0 to 10 by 5\n    t += i\nv = for i = 0 to 3\n    i * 2\nplot(t)\nplot(v)',
     [15, 6]),
    ('defaults', 'f(float x, int n = 3, string type = "a") => type == "a" ? x * n : x\nplot(f(2))\nplot(f(2, type = "b"))\nplot(f(n = 5, x = 1))',
     [6, 2, 5]),
    ('comma', 'a = 1, b = 2\nplot(a + b)\ng(x) =>\n    c = x, d = 2\n    c * d\nplot(g(4))',
     [3, 8]),
    ('cont', 'a = close > 0\n    and open > 0\n    ? 4\n    : 5\nplot(a)\nplot(math.max(1,\n    2,\n  3))',
     [4, 3]),
    ('histexpr', 'plot((close + 0)[1] == close[1] ? 1 : 0)\nplot(ta.sma(close, 3)[1] == ta.sma(close[1], 3) ? 1 : 0)',
     [1, 1]),
    ('str', 'plot(str.length(str.format("{0} {1,number,#.##} x", "ab", 1.239)))\nplot(str.tonumber("4.5"))\nplot(str.tostring(1234567.891, "#,###.0") == "1,234,567.9" ? 1 : 0)\nplot(str.tostring(0.5, "0.00") == "0.50" ? 1:0)\nplot(str.tostring(12.0) == "12" ? 1 : 0)\nplot(array.size(str.split("a,b,c", ",")))',
     [9, 4.5, 1, 1, 1, 3]),
    ('time', 'plot(timestamp(2026, 1, 1, 9, 15) == timestamp("2026-01-01T09:15:00+05:30") ? 1 : 0)\nplot(hour(timestamp("GMT+0", 2026, 1, 1, 4, 0)))\nplot(na(time("5", "0915-0920")) ? 1 : 0)\nplot(timeframe.in_seconds())',
     [1, 9, 1, 300]),
    ('point', 'p = chart.point.from_index(bar_index, close)\np.price := 5\nl = line.new(p, chart.point.now(high), color = color.red)\nplot(l.get_y1())\nplot(line.get_price(l, bar_index))\nl.delete()',
     [5.0, None]),
    ('varnames', 'line = close\ntype = 3\nlabel = open\nplot(type)\nbox myb = na\nplot(na(myb) ? 1 : 0)\nmyb.delete()',
     [3, 1]),
    ('namesake', 'label = label.new(bar_index, high, "x")\nlabel.set_text(label, "y")\nlabel.set_y(1)\nplot(label.get_y(label))\nlabel.delete(label)',
     [1]),
    ('recursionvar', 'f() =>\n    var int n = 0\n    n += 1\n    n\nplot(f())\nplot(f())',
     [600, 600]),
    ('overload', 'f(int x) => 1\nf(string x) => 2\nplot(f(5))\nplot(f("s"))',
     [1, 2]),
    ('import', 'import a/b/1 as z\nplot(close)',
     'an imported library'),
    ('negfor', 'n = 0\nfor i = 0 to -1\n    n += 1\nplot(n)',
     [2]),
]


@pytest.mark.parametrize("name,body,want", CASES, ids=[c[0] for c in CASES])
def test_the_language(five, name, body, want):
    """The last value of each plot(), or what the message says. Time zones are read as written here: this is the language's own
    arithmetic (the app reads every named zone as Indian time by default, tested in test_fundamentals.py)."""
    r = run(body, five, inputs={"__tz": "As written"})
    if isinstance(want, str):
        return pytest.fail("it ran") if r["ok"] else None if want in r["error"] else pytest.fail(r["error"])
    assert r["ok"], r.get("error")
    assert [p["data"][-1] for p in r["plots"]] == [None if w is None else pytest.approx(w, abs=1e-5) for w in want]


def test_the_opening_range_script_is_saved_and_draws(five, tmp_path, monkeypatch):
    monkeypatch.setattr(PS, "FILE", tmp_path / "pine.json")
    assert PS.post("/api/ps/pine/save", {"code": OR_FIB})["ok"]
    r = P.run(OR_FIB, five, "5m", "RELIANCE")
    assert r["ok"], r.get("error")
    d, day = r["drawings"], [(c["time"] + 19800) // 86400 for c in five]
    # today and the session before: high, low, middle and four targets each way, with their names
    done = [k for k in dict.fromkeys(day) if day.count(k) >= 15][-2:]
    assert len(d["lines"]) == 22 and len(d["labels"]) == 20 and len(d["boxes"]) == 2
    for n, k in enumerate(done):
        first = [c for c, q in zip(five, day) if q == k][:15]
        hi, lo = max(c["high"] for c in first), min(c["low"] for c in first)
        want = [hi, lo, (hi + lo) / 2] + [v for f in (1.272, 1.618, 2.618, 3.618) for v in (lo + (hi - lo) * f, hi - (hi - lo) * f)]
        got = d["lines"][n * 11:n * 11 + 11]
        assert [q["y1"] for q in got] == pytest.approx(want, abs=1e-4)
        assert got[0]["x1"] == day.index(k) and got[3]["style"] == "dashed" and got[2]["style"] == "dotted"
    assert d["lines"][-1]["x2"] == len(five) - 1                        # today's lines reach the latest candle
    assert d["labels"][-1]["text"].startswith("Target 3 ▼ ") and d["labels"][-1]["style"] == "label_left"
    assert [c["text"] for c in d["tables"][0]["cells"]][:3] == ["Opening range", "RELIANCE", "OR High"]
    assert P.run(OR_FIB, five, "5m", "RELIANCE", inputs={"Fib Line Style": "Dotted"})["drawings"]["lines"][3]["style"] == "dotted"


def test_a_script_with_nothing_to_draw_on_these_candles_says_so():
    r = run('if false\n    line.new(bar_index, low, bar_index, high)', rows(60), "1d")
    assert r["ok"] and r["drawings"] == {} and "nothing to draw" in r["warnings"][0]


def test_drawings_stop_at_their_number_and_know_time(five):
    r = run("line.new(bar_index, low, bar_index, high)", five)
    assert len(r["drawings"]["lines"]) == 50 and r["drawings"]["lines"][0]["x1"] == 550          # the oldest go first
    t = five[-1]["time"] * 1000
    r = run(f"if barstate.islast\n    line.new({t - 600000}, 1, {t + 600000}, 2, xloc = xloc.bar_time, extend = extend.right)\n"
            "    label.new(bar_index, na, \"hi\", yloc = yloc.abovebar, size = size.huge, color = na)", five)
    q, b = r["drawings"]["lines"][0], r["drawings"]["labels"][0]
    assert (q["x1"], q["x2"], q["extend"]) == (597, 601, "right")
    assert b["y"] == five[-1]["high"] and b["size"] == 24 and b["color"] is None


def test_fills_lines_between_and_polylines(five):
    r = run('a = plot(high)\nb = plot(low)\nfill(a, b, close > open ? color.new(color.red, 80) : na)\nh1 = hline(1)\nh2 = hline(2)\nfill(h1, h2, color = color.blue)\n'
            "if barstate.islast\n    polyline.new(array.from(chart.point.from_index(1, 5), chart.point.from_index(9, 7)), closed = true)\n"
            "    linefill.new(line.new(1, 1, 2, 2), line.new(1, 3, 2, 4), color.blue)", five)
    assert [(f["a"], f["b"]) for f in r["fills"]] == [("p1", "p2"), ("h0", "h1")] and None in r["fills"][0]["colors"]
    assert r["drawings"]["polylines"][0]["points"] == [(1, 5.0), (9, 7.0)] and len(r["drawings"]["fills"]) == 1


def test_other_timeframes_never_show_what_was_not_known_yet(five):
    r = run('plot(request.security(syminfo.tickerid, "60", ta.sma(close, 3)))\nplot(request.security("", "D", high[1], lookahead = barmerge.lookahead_on))\n'
            '[o, c] = request.security("", "D", [open, close])\nplot(c)\nf(tf, e) => request.security(syminfo.tickerid, tf, e)\nplot(f("D", close))', five)
    assert r["ok"], r.get("error")
    df = pd.DataFrame(five)
    t = df.time + 19800
    day = t // 86400
    hour = day * 1440 + ((t % 86400) // 60 - 555) // 60

    def shown(values, key):                                  # a candle's own value on its last candle here, before that the one before it
        prev = values.shift(1)
        return [values[k] if last else prev[k] for k, last in zip(key, key != key.shift(-1))]
    got = [np.array([np.nan if v is None else v for v in p["data"]]) for p in r["plots"]]
    np.testing.assert_allclose(got[0], shown(df.groupby(hour).close.last().rolling(3).mean(), hour), atol=1e-5)
    np.testing.assert_allclose(got[1], day.map(df.groupby(day).high.max().shift(1)), atol=1e-5)
    np.testing.assert_allclose(got[2], shown(df.groupby(day).close.last(), day), atol=1e-5)
    np.testing.assert_allclose(got[3], got[2])
    n = 400                                                  # and none of it changes when later candles come
    early = run('plot(request.security(syminfo.tickerid, "60", ta.sma(close, 3)))', five[:n])["plots"][0]["data"]
    assert early[:-1] == r["plots"][0]["data"][:n - 1]


def test_smaller_candles_and_unknown_prices_are_named(five):
    assert "cannot be made" in run('plot(request.security("", "3", close))', five)["error"]
    r = run('plot(nz(request.security("NSE:NOSUCH", "D", close), 1))', five)
    assert r["ok"] and "NOSUCH" in r["warnings"][0]
