"""Screeners you build yourself: Chartink's scan clauses read into conditions, indicators with your own settings
worked out like the built-in ones, crosses and "or" groups checked correctly, saved screeners run in the scans."""
import numpy as np
import pandas as pd
import pytest

from ps import data as D
from ps import engine as E
from ps import indicators as I
from ps import scanner as SC
from ps import userfilters as UF

from helpers import walk


@pytest.fixture(autouse=True)
def own_file(tmp_path, monkeypatch):
    monkeypatch.setattr(UF, "FILE", tmp_path / "my_screeners.json")
    monkeypatch.setattr(D, "universe", lambda refresh=False: {"fno": ["AAA", "BBB"], "cash": ["AAA", "BBB", "CCC"], "fetched": 1})


@pytest.mark.parametrize("text,rows", [
    ("( {cash} ( latest close > latest sma( latest close , 200 ) and latest rsi( 14 ) crossed above 60 ) )",
     ["daily close > daily SMA(close, 200)", "daily RSI(14) crossed above 60"]),
    ("( {33489} ( [0] 15 minute close > [0] 15 minute vwap and [-1] 15 minute close <= [-1] 15 minute vwap ) )",
     ["15-min close > 15-min VWAP", "15-min close one bar earlier <= 15-min VWAP one bar earlier"]),
    ("daily ema( daily close , 9 ) crossed above daily ema( daily close , 21 ) and ( latest adx( 14 ) > 25 or latest adx di positive( 14 ) > latest adx di negative( 14 ) )",
     ["daily EMA(close, 9) crossed above daily EMA(close, 21)", "one of: daily ADX(14) > 25", "one of: daily +DI(14) > daily -DI(14)"]),
    ("latest close > 1 day ago high and latest supertrend( 7 , 3 ) < latest close and latest macd line( 26 , 12 , 9 ) > latest macd signal( 26 , 12 , 9 )",
     ["daily close > daily high one bar earlier", "daily Supertrend(7, 3) < daily close", "daily MACD line(12, 26) > daily MACD signal(12, 26, 9)"]),
    ("latest close > latest upper bollinger band( 20 , 2.5 ) and weekly rsi( 14 ) > 50 and latest close >= latest max( 20 , latest high ) * 0.98",
     ["daily close > daily upper Bollinger band(20, 2.5)", "weekly RSI(14) > 50", "daily close >= 0.98 x daily highest high of 20 bars"]),
    ("1.5 * latest sma( latest volume , 20 ) < latest volume", ["daily volume > 1.5 x daily 20-bar average volume"]),
    ("latest slow stochastic %k( 14 , 3 ) crossed above latest slow stochastic %d( 14 , 3 ) and latest williams %r( 14 ) < -80",
     ["daily Stochastic %K(14, 3) crossed above daily Stochastic %D(14, 3, 3)", "daily Williams %R(14) < -80"]),
])
def test_chartink_clauses_are_read_into_rows(text, rows):
    d = UF.from_chartink(text, "T")
    assert [r["text"] for r in UF.view(d)["rows"]] == rows


def test_scan_and_universe_follow_the_clause():
    d = UF.from_chartink("( {cash} ( latest close > 100 ) )", "T")
    assert (d["scan"], d["timeframe"], d["universe"]) == ("eod", "1d", "nse_cash")
    d = UF.from_chartink("( {33489} ( [0] 5 minute close > [0] 5 minute vwap and latest close > 50 ) )", "T")
    assert (d["scan"], d["timeframe"], d["universe"]) == ("intraday", "5m", "fno_stocks")


@pytest.mark.parametrize("text,want", [
    ("latest close > latest parabolic sar( 0.02 , 0.02 , 0.2 )", "parabolic sar"),
    ("latest close - latest open > 5", "adding or subtracting"),
    ("latest close > 3 minute close", "3 minute candles are not offered"),
    ("latest close", "expected a comparison"),
    ("( latest close > 5 or latest close < 2 ) and ( latest rsi( 14 ) > 50 or latest rsi( 14 ) < 20 )", "only one group of 'or'"),
    ("latest sma( latest rsi( 14 ) , 5 ) > 50", "not supported"),
    ("latest close > [1] 15 minute close", "latest candle or earlier"),
])
def test_what_the_reader_cannot_take_is_named(text, want):
    with pytest.raises(ValueError) as e:
        UF.from_chartink(text, "T")
    assert want in str(e.value)


def test_indicators_with_your_settings_match_the_built_in_ones():
    df = walk(400, seed=2)
    t = I.build(df, False)
    np.testing.assert_allclose(I.param_column("rsi_14", t), t["rsi14"], equal_nan=True)
    np.testing.assert_allclose(I.param_column("ema_close_20", t), t["ema20"], equal_nan=True)
    np.testing.assert_allclose(I.param_column("adx_14", t), t["adx14"], equal_nan=True)
    np.testing.assert_allclose(I.param_column("macds_12_26_9", t), t["macds"], equal_nan=True)
    np.testing.assert_allclose(I.param_column("maxhigh_10", t), t["max_high10"], equal_nan=True)
    np.testing.assert_allclose(I.param_column("volsma_20", t), t["vol_sma20"], equal_nan=True)
    c = df["close"].to_numpy()
    np.testing.assert_allclose(I.param_column("sma_close_50", t)[49:], pd.Series(c).rolling(50).mean().to_numpy()[49:])
    bb = I.param_column("bbu_20_2p5", t)
    np.testing.assert_allclose(bb[19:], (pd.Series(c).rolling(20).mean() + 2.5 * pd.Series(c).rolling(20).std(ddof=0)).to_numpy()[19:])
    st = I.param_column("supertrend_10_3", t)
    assert np.isnan(st[:9]).all() and not np.isnan(st[20:]).any()
    assert ((st[20:] < c[20:]) | (st[20:] > c[20:])).all()                      # always on one side of the price


def test_crosses_and_or_groups_are_checked_on_both_candles():
    idx = pd.bdate_range("2026-01-01", periods=5)
    t = pd.DataFrame({"close": [10.0, 11, 12, 13, 14], "open": 1.0, "high": 1.0, "low": 1.0, "volume": 1.0,
                      "ema20": [12.0, 12, 12, 12.5, 13.5]}, index=idx)
    fr = {"d": t}
    up = {"field": "d.close", "op": "crosses_above", "ref": "d.ema20"}
    assert E.check(fr, up)["ok"] is False                                     # above on both candles: not a cross
    t.loc[idx[-2], "close"] = 12.4
    assert E.check(fr, up)["ok"] is True                                      # at or below, then above
    assert E.check(fr, {"field": "d.close", "op": "crosses_above", "ref": 14})["ok"] is False
    assert E.check(fr, {"field": "d.close", "op": "crosses_above", "ref": 13})["ok"] is True
    f = {"name": "x", "timeframe": "1d", "all": [{"field": "d.close", "op": ">", "ref": 1}],
         "any": [{"field": "d.close", "op": ">", "ref": 100}, {"field": "d.close", "op": "<", "ref": 20}]}
    r = E.evaluate(fr, f)
    assert r["match"] and r["total"] == 2 and r["passed"] == 2
    f["any"][1]["ref"] = 5
    assert not E.evaluate(fr, f)["match"]


def test_saved_screeners_run_in_the_scan_and_preview(monkeypatch):
    s = UF.save({"title": "Above the 50 EMA", "bias": "bull", "all": [{"field": "d.close", "op": ">", "ref": "d.ema_close_50"}]})
    assert s["id"] == 1001 and s["scan"] == "eod" and s["custom"] and not s["in_score"]
    names = [f["title"] for f in SC.filters(all_=True)]
    assert names[-1] == "Above the 50 EMA" and len(names) == 29
    up, down = walk(300, seed=1, drift=0.004), walk(300, seed=1, drift=-0.004)
    bars = {"AAA": up, "BBB": down}
    frames = lambda sym, tfs: {"d": I.build(bars[sym], False)} if sym in bars else {}
    p = UF.preview(s, frames_fn=frames)
    assert [m["symbol"] for m in p["matches"]] == ["AAA"] and p["checked"] == 2
    today = up.index[-1].date()
    res = SC.scan("eod", frames_fn=frames, today=today, save=False)
    assert any(h["filter_id"] == 1001 and h["symbol"] == "AAA" for h in res["hits"])
    assert not any(h["filter_id"] == 1001 and h["symbol"] == "BBB" for h in res["hits"])


def test_the_builder_checks_what_it_saves():
    with pytest.raises(ValueError, match="give the screener a name"):
        UF.save({"title": "", "all": [{"field": "d.close", "op": ">", "ref": 1}]})
    with pytest.raises(ValueError, match="unknown field"):
        UF.save({"title": "x", "all": [{"field": "d.nosuch_3", "op": ">", "ref": 1}]})
    with pytest.raises(ValueError, match="bad reference"):
        UF.save({"title": "x", "all": [{"field": "d.close[1]", "op": ">", "ref": 1}]})
    with pytest.raises(ValueError, match="add at least one condition"):
        UF.save({"title": "x", "all": []})
    a = UF.save({"title": "x", "all": [{"field": "m15.rsi_7", "op": "<", "ref": 30}]})
    b = UF.save({"id": a["id"], "title": "y", "all": [{"field": "m15.rsi_7", "op": "<", "ref": 25}]})
    assert b["id"] == a["id"] and [x["title"] for x in UF.load()] == ["y"] and b["scan"] == "intraday"
    assert UF.delete(a["id"]) and UF.load() == []


def test_catalog_names_round_trip():
    for ind in UF.catalog()["indicators"]:
        nums = [p["default"] for p in ind["params"] if p["type"] != "source"]
        src = "close" if any(p["type"] == "source" for p in ind["params"]) else None
        name = I.param_name(ind["key"], *nums, src=src)
        assert I.is_param(name) and UF.explain(f"d.{name}")["kind"] == ind["key"], name
