"""The Pine Script interpreter: the indicators it computes match the scans' own (and so Chartink's conventions), the
language parts work bar by bar as in Pine, and anything it does not support is named with its line."""
import numpy as np
import pytest

from ps import indicators as I
from ps import pine as P
from ps import pinestore as PS

from helpers import walk


@pytest.fixture(scope="module")
def candles():
    df = walk(900, freq="5min", seed=4, intraday=True)
    return [{"time": int(t.timestamp()), "open": r.open, "high": r.high, "low": r.low, "close": r.close, "volume": r.volume}
            for t, r in df.iterrows()], df


def series(res, k):
    return np.array([np.nan if v is None else v for v in res["plots"][k]["data"]])


def test_indicators_match_the_scans_own(candles):
    cs, df = candles
    src = """//@version=5
indicator("check")
plot(ta.rsi(close, 14))
plot(ta.ema(close, 20))
[m, s, h] = ta.macd(close, 12, 26, 9)
plot(m)
plot(s)
[p, mi, a] = ta.dmi(14, 14)
plot(p)
plot(mi)
plot(a)
plot(ta.sma(close, 50))
plot(ta.atr(14))
[st, d] = ta.supertrend(3, 10)
plot(st)
plot(ta.vwap)
"""
    r = P.run(src, cs, "5m")
    assert r["ok"], r.get("error")
    c, h, l = (df[k].to_numpy() for k in ("close", "high", "low"))
    ind = I.build(df, True)
    ref = [I._rsi(c, 14), I._ema(c, 20), I._ema(c, 12) - I._ema(c, 26), ind["macds"].to_numpy(), *I._dmi(h, l, c, 14),
           I._roll(c, 50, np.mean), I.param_column("atr_14", df), I.param_column("supertrend_10_3", df), ind["vwap"].to_numpy()]
    for k, want in enumerate(ref):
        got = series(r, k)
        both = ~np.isnan(got) & ~np.isnan(want)
        assert both.sum() > 700, k
        assert np.nanmax(np.abs(got[both] - want[both])) < 1e-4, k
        assert np.isnan(got).sum() == np.isnan(want).sum(), k          # the same warm-up candles are empty


def test_language_parts_run_bar_by_bar(candles):
    cs, df = candles
    src = """//@version=5
indicator("parts", overlay=true)
len = input.int(5, "Length")
var float top = na
top := na(top) ? high : math.max(top, high)
avg(x, n) =>
    s = 0.0
    for i = 0 to n - 1
        s := s + x[i]
    s / n
mine = avg(close, len)
side = if close > mine
    1
else
    -1
count = 0
k = 0
while k < 3
    k += 1
    count += 1
plot(mine, "mine")
plot(ta.sma(close, len), "sma")
plot(top, "top")
plot(side, "side")
plot(count, "count")
plot(ta.sma(close, 5)[2], "lagged")
plot(close[1], "prev")
plotshape(ta.crossover(close, mine), "up", shape.triangleup, location.belowbar, color.green)
hline(100, "level")
bgcolor(close > open ? color.new(color.green, 85) : na)
"""
    r = P.run(src, cs, "5m")
    assert r["ok"], r.get("error")
    c, h = df["close"].to_numpy(), df["high"].to_numpy()
    assert r["overlay"] is True and [(q["title"], q["value"]) for q in r["inputs"]] == [("Length", 5)]
    np.testing.assert_allclose(series(r, 0)[10:], series(r, 1)[10:], atol=1e-6)        # a user function = ta.sma
    np.testing.assert_allclose(series(r, 2), np.maximum.accumulate(h), atol=1e-6)       # var keeps its value
    assert set(series(r, 3)[5:]) <= {1.0, -1.0}
    assert (series(r, 4) == 3).all()
    np.testing.assert_allclose(series(r, 5)[10:], I._roll(c, 5, np.mean)[8:-2], atol=1e-6)   # a call's history
    np.testing.assert_allclose(series(r, 6)[1:], c[:-1], atol=1e-6)
    assert r["shapes"] and all(s["shape"] == "arrowUp" for s in r["shapes"])
    assert r["hlines"] == [{"price": 100.0, "title": "level", "color": "#787B86", "style": "dashed"}]
    assert len(r["bgcolors"]) == len(cs) and any(r["bgcolors"])


@pytest.mark.parametrize("src,want", [
    ("plot(close", "line 1"),
    ('indicator("x")\nx := 1\nplot(x)', "line 2: 'x' has not been declared"),
    ('indicator("x")\nplot(request.security("TCS", "D", close))', "line 2 (request.* (other symbols or timeframes))"),
    ('indicator("s")\nstrategy.entry("L", strategy.long)', "needs strategy("),
    ('indicator("x")\nplot(nosuch)', "line 2: unknown name 'nosuch'"),
    ('indicator("x")\nwhile true\n    a = 1\nplot(close)', "loop ran more than"),
    ('indicator("x")\nline.new(bar_index, low, bar_index, high)\nplot(close)', "not supported"),
    ('indicator("x")\na = 1', "drew nothing"),
])
def test_what_it_cannot_do_is_named_with_the_line(candles, src, want):
    r = P.run(src, candles[0])
    assert not r["ok"] and want in r["error"]


def test_a_runaway_script_is_stopped(candles, monkeypatch):
    monkeypatch.setattr(P, "MAX_STEPS", 50_000)
    src = 'indicator("x")\ns = 0.0\nfor i = 0 to 500\n    s := s + i\nplot(s)'
    r = P.run(src, candles[0])
    assert not r["ok"] and "too much work" in r["error"]


def test_bad_candles_are_refused():
    assert "no candles" in P.run('plot(close)', [])["error"]
    assert "not a number" in P.run('plot(close)', [{"time": 1, "open": 1, "high": float("nan"), "low": 1, "close": 1}])["error"]


def test_saved_indicators(tmp_path, monkeypatch, candles):
    monkeypatch.setattr(PS, "FILE", tmp_path / "pine.json")
    bad = PS.post("/api/ps/pine/save", {"code": 'indicator("x")\nplot(foo('})
    assert not bad["ok"] and "line 2" in bad["error"]
    ok = PS.post("/api/ps/pine/save", {"code": P.EXAMPLE})
    assert ok["ok"] and ok["scripts"][0]["name"] == "EMA cross with RSI filter"
    run = PS.post("/api/ps/pine/run", {"id": ok["id"], "candles": candles[0], "tf": "5m", "sym": "TCS"})
    assert run["ok"] and len(run["plots"]) == 2 and run["title"] == "EMA cross with RSI filter"
    again = PS.post("/api/ps/pine/save", {"id": ok["id"], "name": "Renamed", "code": P.EXAMPLE})
    assert again["ok"] and [s["name"] for s in again["scripts"]] == ["Renamed"]
    gone = PS.post("/api/ps/pine/delete", {"id": ok["id"]})
    assert gone["ok"] and gone["scripts"] == []
    assert PS.post("/api/ps/pine/run", {"id": ok["id"], "candles": candles[0]})["ok"] is False


def test_version_6_scripts_run_and_older_ones_are_asked_to_convert(candles):
    v6 = P.EXAMPLE.replace("//@version=5", "//@version=6")
    r = P.run(v6, candles[0])
    assert r["ok"] and r["version"] == 6
    old = P.run(P.EXAMPLE.replace("//@version=5", "//@version=4"), candles[0])
    assert not old["ok"] and "version 4" in old["error"] and "convert" in old["error"]
    assert P.check(P.EXAMPLE.replace("//@version=5", "//@version=6")) == []


def test_every_unsupported_line_is_listed_at_once(candles):
    src = ('//@version=6\nindicator("x")\nh = request.security(syminfo.tickerid, "D", high)\nlabel.new(bar_index, high, "x")\n'
           'a = array.new_float(0)\nplot(close)')
    r = P.run(src, candles[0])
    assert not r["ok"]
    for want in ("line 3 (request.*", "line 4 (drawings", "line 5 (arrays"):
        assert want in r["error"]
    assert P.check(src) == [r["error"]]


def test_inputs_can_be_changed_from_the_settings_box(candles):
    src = 'indicator("x")\nn = input.int(5, "Length", minval=2, maxval=50)\ns = input.source(close, "Source")\nk = input.string("SMA", "Kind", options=["SMA", "EMA"])\nplot(k == "SMA" ? ta.sma(s, n) : ta.ema(s, n), "v")'
    r = P.run(src, candles[0])
    assert [(q["key"], q["type"], q["value"]) for q in r["inputs"]] == [("Length", "int", 5), ("Source", "source", "close"), ("Kind", "string", "SMA")]
    got = P.run(src, candles[0], inputs={"Length": 9, "Source": "high", "Kind": "EMA"})["plots"][0]["data"]
    want = P.run('indicator("x")\nplot(ta.ema(high, 9), "v")', candles[0])["plots"][0]["data"]
    assert got == want
    plain = r["plots"][0]["data"]
    assert P.run(src, candles[0], inputs={"Length": "9", "Source": "nosuch", "Kind": "HMA", "Other": 1})["plots"][0]["data"] == plain      # what does not fit is not used
    assert P.run(src, candles[0], inputs={"Length": 1})["plots"][0]["data"] == P.run(src, candles[0], inputs={"Length": 2})["plots"][0]["data"]
