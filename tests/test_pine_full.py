"""Everything TradingView documents is known to the engine, with its time zones and kinds of input."""
from pathlib import Path

import pytest

from ps import pine as P
from ps import pinedata as PD

HERE = Path(__file__).parent / "pine"
CANDLES = [{"time": 1700019900 + i * 300, "open": 100 + i % 7, "high": 102 + i % 7, "low": 99 + i % 7, "close": 101 + i % 7, "volume": 1000} for i in range(60)]


def run(body, head='indicator("x")', **k):
    return P.run(f"//@version=6\n{head}\n{body}", CANDLES, "5m", "TEST", data=PD.Data("TEST", "5m", daily=lambda s: None, nifty5=lambda: None), **k)


def last(body, **k):
    r = run(body, **k)
    assert r["ok"], r.get("error")
    return [p["data"][-1] for p in r["plots"]]


def test_no_built_in_is_unknown():
    missing = []
    for name in (HERE / "builtins_functions.txt").read_text().split():
        if name in ("indicator", "strategy", "library"):
            continue
        e = run(f"{name}()\nplot(close)", 'strategy("x")').get("error") or ""           # crashing here fails the test too
        if "unknown function" in e or "not supported" in e or "unknown name" in e:
            missing.append(name)
    for name in (HERE / "builtins_variables.txt").read_text().split():
        e = run(f"x = {name}\nplot(close)", 'strategy("x")').get("error")
        if e:
            missing.append(f"{name}: {e}")
    assert not missing


def test_time_zones_by_name_follow_their_summer_time():
    got = last('plot(hour(timestamp("2026-01-15 12:00 +0000"), "America/New_York"))\nplot(hour(timestamp("2026-07-15 12:00 +0000"), "America/New_York"))\n'
               'plot(hour(timestamp("Europe/London", 2026, 7, 1, 12, 0), "UTC"))\nplot(hour(timestamp("2026-07-15 12:00 +0000"), "GMT+5:30"))\n'
               'plot(na(time(timeframe.period, "0930-1600", "America/New_York")) ? 0 : 1)', inputs={"__tz": "As written"})
    assert got[:4] == [7, 8, 11, 17] and got[4] in (0, 1)
    assert "is not a time zone" in run('plot(hour(time, "Mars/Base"))')["error"]


def test_methods_on_text_and_numbers():
    assert last('s = "abc"\nx = close\nplot(s.length())\nplot(x.abs())\nplot(close.round())\nplot(str.length(x.tostring()))') == [3, 104, 104, 3]


def test_every_kind_of_input_is_listed_and_can_be_changed():
    src = ('a = input.int(5, "n", 1, 20, 2, "tip", "row", "Group A")\nb = input.string("x", "s", ["x", "y"])\n'
           'c = input.time(timestamp("2026-01-01"), "from", group = "Group A")\nd = input.timeframe("D", "tf")\ne = input.session("0915-1530", "ses")\n'
           'f = input.text_area("note", "text")\ng = input.symbol("NSE:NIFTY", "sym")\nh = input.price(100, "level")\n'
           'plot(a)\nplot(b == "y" ? 1 : 0)\nplot(c)\nplot(str.length(d + e + f + g))\nplot(h)')
    r = run(src)
    rows = {q["title"]: q for q in r["inputs"]}
    assert {q["type"] for q in rows.values()} == {"int", "string", "time", "timeframe", "session", "text_area", "symbol", "price"}
    assert (rows["n"]["minval"], rows["n"]["maxval"], rows["n"]["step"], rows["n"]["group"]) == (1, 20, 2, "Group A") and rows["s"]["options"] == ["x", "y"]
    over = {"n": 50, "s": "y", "from": 1800000000000, "tf": "60", "level": 7}
    got = last(src, inputs=over)
    assert got[0] == 20 and got[1] == 1 and got[2] == 1800000000000 and got[4] == 7


def test_candles_of_the_scripts_own():
    r = run("plotcandle(open, high, low, close, color = color.red)\nplotbar(open, high, low, close)", 'indicator("x", overlay = true)')
    assert r["ok"] and [c["kind"] for c in r["candles"]] == ["candle", "bar"] and r["candles"][0]["data"][-1][4] == "rgba(242,54,69,1.0)"


def test_requests_without_data_give_na_and_say_so():
    r = run('x = request.financial("NSE:TCS", "EPS", "FQ")\nplot(nz(x, 7))\nplot(nz(request.dividends("TCS"), 3))')
    assert [p["data"][-1] for p in r["plots"]] == [7, 3] and any("no data" in w for w in r["warnings"])


def test_heikin_ashi_and_smaller_candles():
    got = last('h = request.security(ticker.heikinashi(syminfo.tickerid), "", close)\nplot(h)\nplot((open + high + low + close) / 4)')
    assert got[0] == pytest.approx(got[1])
    assert last('a = request.security_lower_tf("", "5", close)\nplot(a.size())\nplot(a.get(0) - close)') == [1, 0]


def test_the_strategys_trades_can_be_read():
    src = ('if bar_index == 10\n    strategy.entry("L", strategy.long)\nif bar_index == 20\n    strategy.close("L")\n'
           'plot(strategy.closedtrades)\nplot(strategy.closedtrades.entry_bar_index(0))\nplot(str.length(strategy.closedtrades.entry_id(0)))\n'
           'plot(strategy.grossprofit + strategy.grossloss)\nplot(strategy.closedtrades.profit(0))')
    n, bar, idlen, gross, profit = last(src, head='strategy("x")')
    assert n == 1 and bar == 11 and idlen == 1 and gross == pytest.approx(abs(profit))
