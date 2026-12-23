"""Your own trade setups: strategy() scripts, how their orders fill, and the test over all stocks."""
import numpy as np
import pandas as pd
import pytest

from ps import pine as P
from ps import pinestore as STORE
from ps import pinestrat as PS
from ps import setups as SU

HEAD = '//@version=5\nstrategy("t", overlay=true)\n'


def candles(closes, step=86400, t0=1700000000 // 86400 * 86400 + 13500, spread=0.5, opens=None):
    out, prev = [], closes[0]
    for i, c in enumerate(closes):
        o = opens[i] if opens and opens[i] is not None else prev
        out.append({"time": t0 + i * step, "open": o, "high": max(o, c) + spread, "low": min(o, c) - spread, "close": c, "volume": 1000})
        prev = c
    return out


def run(body, cs, tf="1d", smart=False, cost=0.0):
    r = P.run(HEAD + body, cs, tf, "TCS", smart, cost)
    assert r["ok"], r.get("error")
    return r


def test_market_orders_fill_at_the_next_open():
    cs = candles([100] * 5 + [101, 102, 103, 104, 105])
    r = run('if bar_index == 5\n    strategy.entry("L", strategy.long)\nif bar_index == 7\n    strategy.close("L")', cs)
    t = r["strategy"]["trades"]
    assert len(t) == 1 and t[0]["p_in"] == cs[6]["open"] and t[0]["p_out"] == cs[8]["open"] and t[0]["t_in"] == cs[6]["time"]


def test_stop_before_target_and_gap_fills_at_the_open():
    cs = candles([100] * 25)
    cs[12].update(high=120, low=80)
    body = 'if bar_index == 9\n    strategy.entry("L", strategy.long)\nstrategy.exit("X", "L", stop=95, limit=110)'
    t = run(body, cs)["strategy"]["trades"][0]
    assert t["p_out"] == 95 and t["reason"] == "stop" and t["R"] == -1.0
    cs = candles([100] * 25)
    cs[12].update(open=90, high=91, low=89, close=90)
    assert run(body, cs)["strategy"]["trades"][0]["p_out"] == 90
    cs = candles([100] * 25)
    cs[12].update(high=115)
    t = run(body, cs)["strategy"]["trades"][0]
    assert t["p_out"] == 110 and t["reason"] == "target" and t["R"] == 2.0


def test_stop_entries_wait_and_can_be_cancelled():
    cs = candles([100, 100, 100, 100, 104, 106])
    t = run('if bar_index == 1\n    strategy.entry("L", strategy.long, stop=103)', cs)["strategy"]["trades"][0]
    assert t["p_in"] == 103 and t["status"] == "OPEN"
    r = run('if bar_index == 1\n    strategy.entry("L", strategy.long, stop=103)\nif bar_index == 2\n    strategy.cancel("L")', cs)
    assert r["strategy"]["trades"] == []


def test_position_size_and_history_can_be_read():
    cs = candles([100 + i for i in range(12)])
    r = run('if strategy.position_size == 0 and bar_index < 3\n    strategy.entry("L", strategy.long)\nplot(strategy.position_size, "size")\n'
            'plot(strategy.position_size[1], "before")', cs)
    size = next(p for p in r["plots"] if p["title"] == "size")["data"]
    before = next(p for p in r["plots"] if p["title"] == "before")["data"]
    assert size[0] == 0 and size[1] == 1 and before[2] == 1 and before[1] == 0


def test_daily_shorts_are_left_out_but_close_a_long():
    cs = candles([100] * 12)
    r = run('if bar_index == 2\n    strategy.entry("L", strategy.long)\nif bar_index == 5\n    strategy.entry("S", strategy.short)', cs)
    assert [t["side"] for t in r["strategy"]["trades"]] == [1] and any("sold short" in w for w in r["warnings"])


def test_intraday_trades_are_reversed_and_squared_off():
    cs = candles([100] * 75, step=300, t0=1700019900 // 86400 * 86400 + 13500)          # 09:15 IST on
    body = 'if bar_index == 5\n    strategy.entry("L", strategy.long)\nif bar_index == 10\n    strategy.entry("S", strategy.short)'
    t = run(body, cs, "5m")["strategy"]["trades"]
    assert [x["side"] for x in t] == [1, -1] and t[0]["t_out"] == t[1]["t_in"]
    assert t[1]["reason"] == "15:15 square-off" and (t[1]["t_out"] + 19800) % 86400 // 60 == 15 * 60 + 10


def test_the_smart_stop_locks_in_a_profit():
    up = [100] * 20 + [100 + 2 * i for i in range(1, 16)] + [130 - 4 * i for i in range(1, 10)]
    body = 'if bar_index == 19\n    strategy.entry("L", strategy.long)\nstrategy.exit("X", "L", stop=96)'
    own = run(body, candles(up), smart=False)["strategy"]["trades"][0]
    smart = run(body, candles(up), smart=True)["strategy"]["trades"][0]
    assert smart["reason"] == "trail" and smart["pct"] > 10 and smart["pct"] > own["pct"]


def test_signal_open_trade_and_costs():
    cs = candles([100 + i * .5 for i in range(40)])
    sig = run('if barstate.islast\n    strategy.entry("L", strategy.long)\n    strategy.exit("X", "L", stop=close - 5, limit=close + 10)', cs)["strategy"]
    assert sig["state"]["state"] == "SIGNAL" and sig["trades"][-1]["stop"] == pytest.approx(cs[-1]["close"] - 5)
    opened = run('if bar_index == 20\n    strategy.entry("L", strategy.long)', cs, smart=True, cost=.002)["strategy"]
    assert opened["state"]["state"] == "OPEN" and opened["trades"][-1]["trail_note"]
    assert opened["summary"]["n"] == 0


def test_results_do_not_change_with_later_candles():
    rng = np.random.default_rng(3)
    cs = candles(list(100 * np.exp(np.cumsum(rng.normal(.0005, .02, 400)))))
    for i, k in enumerate(cs):
        k["volume"] = 1000 + 900 * (i % 5)
    a = P.run(PS.EXAMPLE.replace("200", "50"), cs[:300], "1d", "X", True, .002)["strategy"]["trades"]
    b = P.run(PS.EXAMPLE.replace("200", "50"), cs, "1d", "X", True, .002)["strategy"]["trades"]
    closed = [t for t in a if t["status"] == "CLOSED"]
    assert closed and closed == b[:len(closed)]


def test_an_average_inside_a_condition_sees_every_candle():
    cs = candles([100 + (i % 7) for i in range(60)])
    src = 'indicator("v")\nx = close > 104 and close > ta.sma(close, 10)\ns = ta.sma(close, 10)\ny = close > 104 and close > s\nplot(x ? 1 : 0, "x")\nplot(y ? 1 : 0, "y")'
    a, b = P.run("//@version=5\n" + src, cs)["plots"]
    assert a["data"] == b["data"] and sum(a["data"]) > 3


def test_mistakes_are_named():
    assert "never enters" in P.check(HEAD + "plot(close)")[0]
    assert P.check(PS.EXAMPLE) == [] and P.is_strategy(PS.EXAMPLE) and not P.is_strategy(P.EXAMPLE)
    r = P.run('//@version=5\nindicator("i")\nstrategy.entry("L", strategy.long)', candles([1, 2, 3]))
    assert not r["ok"] and 'strategy("...")' in r["error"]
    assert "needs strategy" in P.run('//@version=5\nindicator("i")\nplot(strategy.position_size)', candles([1, 2, 3]))["error"]


@pytest.fixture
def saved(tmp_path, monkeypatch):
    from ps import changelog as CL
    monkeypatch.setattr(STORE, "FILE", tmp_path / "pine.json")
    monkeypatch.setattr(SU, "FILE", tmp_path / "setups.json")
    monkeypatch.setattr(CL, "LOG", tmp_path / "log.jsonl")
    monkeypatch.setattr(CL, "CONF", tmp_path / "conf.json")
    return STORE.post("/api/ps/pine/save", {"code": PS.EXAMPLE.replace("200", "50")})


def _df(seed, n=400):
    c = 100 * np.exp(np.cumsum(np.random.default_rng(seed).normal(.001, .02, n)))
    o = np.r_[c[0], c[:-1]]
    ix = pd.bdate_range(end="2026-12-23", periods=n, tz="Asia/Kolkata") + pd.Timedelta(hours=9, minutes=15)
    v = np.random.default_rng(seed + 50).uniform(500, 3000, n)
    return pd.DataFrame({"open": o, "high": np.maximum(o, c) * 1.005, "low": np.minimum(o, c) * .995, "close": c, "volume": v}, index=ix)


def test_a_setup_is_saved_and_tested_on_every_stock(saved):
    assert saved["ok"] and saved["kind"] == "strategy" and STORE.load()[0]["name"] == "My breakout setup"
    data = {f"S{i}": _df(i) for i in range(8)}
    row = SU.test_all(saved["id"], list(data), data.get, log=lambda m: None)
    assert row["stocks"] == 8 and row["summary"]["n"] > 5 and row["older"]["n"] + row["recent"]["n"] == row["summary"]["n"]
    assert SU.listing()["setups"][0]["result"]["summary"] == row["summary"]
    r = SU.on_chart(saved["id"], "S1", "1d", SU._rows(data["S1"]))
    assert r["custom"] == saved["id"] and r["trades"] and r["all"]["stocks"] == 8 and r["exit"] == "smart"
    assert SU.on_chart(saved["id"], "S1", "1d", SU._rows(data["S1"]), "script")["exit"] == "script"
    assert "no longer saved" in SU.on_chart(99, "S1", "1d", [])["note"]


def test_a_changed_setup_is_tested_again(saved, monkeypatch):
    data = {"S1": _df(1)}
    SU.test_all(saved["id"], ["S1"], data.get, log=lambda m: None)
    assert SU.stale() == []
    s = STORE.load()[0]
    STORE._write([{**s, "updated": s["updated"] + 5}])
    assert SU.stale() == [saved["id"]]
