"""Chartink's whole language: maths between indicators, nested "or", counting, other time frames and any indicator of any
value. The conditions the rows cannot hold are kept as written and worked out from the candles."""
import numpy as np
import pytest

from ps import chartexpr as X
from ps import data as D
from ps import engine as E
from ps import indicators as I
from ps import userfilters as UF

from helpers import walk

CLIENT = ("( {cash} ( [0] 1 hour close > [0] 1 hour ichimoku cloud top ( 9 , 26 , 52 ) and [0] 1 hour close > [0] 1 hour open and [0] 1 hour close > [0] 1 hour high - "
          "( [0] 1 hour high - [0] 1 hour low ) * 0.25 and [-1] 1 hour close <= [-1] 1 hour ichimoku cloud top ( 9 , 26 , 52 ) and [0] 1 hour rsi ( 14 ) > 60 and [-1] 1 hour rsi ( 14 ) < 60 "
          "and [0] 1 hour ichimoku span a ( 9 , 26 , 52 ) > [0] 1 hour ichimoku span b ( 9 , 26 , 52 ) and [0] 1 hour volume > [-1] 1 hour sma ( [0] 1 hour volume , 5 ) and "
          "[0] 1 hour adx di positive ( 14 ) > [0] 1 hour adx di negative ( 14 ) and [0] 1 hour adx di positive ( 14 ) > [-1] 1 hour adx di positive ( 14 ) ) )")


@pytest.fixture(scope="module")
def frames():
    d = walk(500, seed=3)
    i5 = walk(500, seed=5, freq="5min", intraday=True)
    h = walk(400, seed=6, freq="60min", intraday=True)
    return {"d": I.build(d, False), "w": I.build(D._period(d, "W-FRI"), False), "mo": I.build(D._period(d, "M"), False),
            "m5": I.build(i5, True), "h1": I.build(h, True), "m1": I.build(i5, True)}


def fresh(frames):
    return {k: v.copy() for k, v in frames.items()}


def holds(frames, text):
    d = UF.from_chartink(text, "T")
    r = E.evaluate(fresh(frames), d)
    assert not r["missing"], (text, r["conditions"])
    return r["match"]


def test_the_clients_ichimoku_clause_is_read_and_worked_out(frames):
    d = UF.from_chartink(CLIENT, "client")
    assert (d["timeframe"], d["scan"], d["universe"]) == ("1h", "intraday", "nse_all") and len(d["all"]) == 10
    r = E.evaluate(fresh(frames), d)
    assert not r["missing"] and r["total"] == 10
    t = frames["h1"]
    first = r["conditions"][0]
    assert first["ok"] == (t.close.iloc[-1] > t.cloud_top.iloc[-1]) and first["values"] == {"lhs": round(t.close.iloc[-1], 2), "rhs": round(t.cloud_top.iloc[-1], 2)}
    rng = t.high.iloc[-1] - t.low.iloc[-1]
    assert r["conditions"][2]["ok"] == (t.close.iloc[-1] > t.high.iloc[-1] - rng * .25)


@pytest.mark.parametrize("name,column", [("ichimoku cloud top( 9 , 26 , 52 )", "cloud_top"), ("ichimoku cloud bottom( 9 , 26 , 52 )", "cloud_bottom"),
                                         ("ichimoku base line( 9 , 26 , 52 )", "base"), ("ichimoku conversion line( 9 , 26 , 52 )", "conversion"),
                                         ("ichimoku span a( 9 , 26 , 52 )", "span_a"), ("ichimoku span b( 9 , 26 , 52 )", "span_b")])
def test_ichimoku_is_the_one_the_built_in_screeners_use(frames, name, column):
    v = X.check(fresh(frames), f"latest {name} > -1000000")["values"]["lhs"]
    assert v == round(float(frames["d"][column].iloc[-1]), 2)


def test_formulas_that_match_chartink(frames):
    """Settled by comparing stock lists with Chartink's own on 506 stocks: its ATR is an exponential average of the true
    range, and its plain Stochastic RSI is not smoothed."""
    t = frames["d"]
    pc = t.close.shift()
    tr = np.fmax(np.fmax(t.high - t.low, (t.high - pc).abs()), (t.low - pc).abs())
    assert X.check(fresh(frames), "latest avg true range( 14 ) > 0")["values"]["lhs"] == round(float(tr.ewm(span=14, adjust=False).mean().iloc[-1]), 2)
    r = I.param_column("rsi_14", t)
    r = r if hasattr(r, "rolling") else __import__("pandas").Series(r)
    raw = 100 * (r - r.rolling(14).min()) / (r.rolling(14).max() - r.rolling(14).min())
    assert X.check(fresh(frames), "latest stochrsi( 14 ) > -1")["values"]["lhs"] == round(float(raw.iloc[-1]), 2)


def test_maths_counting_and_any_series(frames):
    c = frames["d"].close.to_numpy()
    assert holds(frames, "latest close - latest open > -10000")
    assert X.check(fresh(frames), "( latest close - 1 day ago close ) / 1 day ago close * 100 > -1000")["values"]["lhs"] == round((c[-1] - c[-2]) / c[-2] * 100, 2)
    r = X.check(fresh(frames), "latest sma( latest rsi( 14 ) , 5 ) > -1")
    assert r["values"]["lhs"] == round(float(I.param_column("rsi_14", frames["d"])[-5:].mean()), 2)
    n = sum(c[-i] > c[-i - 1] for i in range(1, 6))
    assert holds(frames, f"latest count( 5 , 1 where latest close > 1 day ago close ) = {n}")
    assert holds(frames, "latest max( 5 , latest close * 2 ) >= latest close * 2")
    assert holds(frames, "latest close > 1 candle ago close") == bool(c[-1] > c[-2])
    assert holds(frames, "abs( latest open - latest close ) >= 0")


def test_groups_of_or_and_screener_style_text(frames):
    assert holds(frames, "( latest close > 0 or latest close < 0 ) and ( latest rsi( 14 ) > 100 or latest close > 0 )")
    assert not holds(frames, "( latest close < 0 or latest close < 0 ) and latest close > 0")
    assert holds(frames, "close > 0 && sma(close, 20) > 0 AND volume >= 0")
    d = UF.from_chartink("close > sma(close, 20) and rsi(14) > 60", "T")
    assert [r["text"] for r in UF.view(d)["rows"]] == ["daily close > daily SMA(close, 20)", "daily RSI(14) > 60"]


def test_other_time_frames(frames):
    d = UF.from_chartink("[0] 45 minute close > 0 and 2 hour rsi( 14 ) > 0 and quarterly close > 0 and yearly high > 0", "T")
    assert d["scan"] == "intraday" and X.needed(d["all"][0]["expr"]) == {"m5"} and E.timeframes(d) >= {"m5", "h1", "d"}
    assert not E.evaluate(fresh(frames), d)["missing"]


def test_every_name_can_be_worked_out(frames):
    bad = []
    for name, (kind, defaults, series) in X.NAMES.items():
        if kind in ("count", "countstreak"):
            text = f"latest {name}( 10 , 1 where latest close > latest open ) >= 0"
        elif kind.startswith("math_"):
            text = f"latest {name}( latest close ) > 0"
        elif kind in ("greatest", "least"):
            text = f"latest {name}( latest close , latest open ) > 0"
        elif series:
            text = f"latest {name}( latest close , {defaults[0]} ) > -1000000"
        elif defaults:
            text = f"latest {name}( {' , '.join(map(str, defaults))} ) > -1000000"
        else:
            text = f"latest {name} > -100000000"
        if X.check(fresh(frames), text)["ok"] is None and not kind.startswith("f_"):     # company figures need a real stock
            bad.append(name)
        UF.from_chartink(text, "x")
    assert not bad and len(X.NAMES) > 200


def test_expression_conditions_are_saved_shown_and_checked(tmp_path, monkeypatch):
    monkeypatch.setattr(UF, "FILE", tmp_path / "s.json")
    s = UF.save({"title": "x", **{k: v for k, v in UF.from_chartink(CLIENT, "x").items() if k in ("all", "any")}})
    assert [r["text"] for r in UF.view(UF.load()[0])["rows"]][0].startswith("[0] 1 hour close > [0] 1 hour ichimoku")
    with pytest.raises(ValueError, match="did not understand"):
        UF.save({"title": "y", "all": [{"expr": "latest banana > 1"}]})
    assert s["scan"] == "intraday"


@pytest.mark.parametrize("text", ["latest close > 5%", "latest close > 5 %", "latest close > 5 ] [", "latest close > 5 ~", "latest close > 5 \x00", "\u0935\u0939 close > 5",
                                  "latest close > 1.5 day ago close", "latest close > '5'", "latest close > 5 foo", "latest close > 5 #"])
def test_nothing_unread_is_dropped_silently(text):
    with pytest.raises(ValueError):
        UF.from_chartink(text, "x")


@pytest.mark.parametrize("text", ["latest close > 5;", "latest\u00a0close > 5", "latest close > 5\u200b", "\u202elatest close > 5", "latest close \u2265 5", "LATEST CLOSE > 5", "latest  close\t>\n5"])
def test_copied_text_noise_is_harmless(text):
    assert UF.from_chartink(text, "x")["all"] == [{"field": "d.close", "op": ">" if "\u2265" not in text else ">=", "ref": 5.0}]


def test_small_numbers_are_not_shown_as_zero(frames):
    assert X.check(fresh(frames), "latest close > 0.0000123")["values"]["rhs"] == 1.23e-05


def test_parabolic_sar_follows_wilders_steps(frames):
    """Start 0.02, step 0.02, top 0.2: the SAR moves toward the extreme by af, af grows on each new extreme, and the trend flips
    when price crosses it."""
    t = frames["d"]
    h, l = t.high.to_numpy(float), t.low.to_numpy(float)
    up, sar, ep, af = True, l[0], h[0], .02
    for i in range(1, len(h)):
        sar += af * (ep - sar)
        if up and l[i] < sar:
            up, sar, ep, af = False, ep, l[i], .02
        elif not up and h[i] > sar:
            up, sar, ep, af = True, ep, h[i], .02
        elif up and h[i] > ep:
            ep, af = h[i], min(af + .02, .2)
        elif not up and l[i] < ep:
            ep, af = l[i], min(af + .02, .2)
    assert X.check(fresh(frames), "latest parabolic sar( 0.02 , 0.02 , 0.2 ) > -1000000")["values"]["lhs"] == round(float(sar), 2)


def test_a_long_scan_is_kept_whole_and_too_long_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(UF, "FILE", tmp_path / "s.json")
    long_text = " and ".join(["latest close > 1"] * 6 + ["latest rsi( 14 ) > latest sma( latest close , 20 ) + " + " + ".join(["1"] * 700)])
    assert len(long_text) > 2000
    s = UF.save({"title": "big", "all": [{"expr": long_text}]})
    assert UF.load()[0]["all"][0]["expr"] == long_text and s
    with pytest.raises(ValueError, match="longer than"):
        UF.save({"title": "huge", "all": [{"expr": "latest close > " + " + ".join(["1"] * 12000)}]})
