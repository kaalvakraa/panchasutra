"""The app's own trade strategies as scripts you can change (ps/strategies.py): an unchanged copy gives the original's signals."""
import functools

import numpy as np
import pandas as pd
import pytest

from helpers import walk
from lab import engine as EN
from lab import features as F
from lab import live as LV
from lab import strategies as ST
from lab import swing as S
from lab import swing_live as SW
from ps import strategies as BI
from ps import pine as P
from ps import pinedata as PD
from ps import pinestore as STORE
from ps import pinestrat as PS
from ps import setups as SU
from sm import market as M


def _ist(d):
    d.index = pd.DatetimeIndex(d.index).tz_localize(M.IST) + pd.Timedelta(hours=9, minutes=15)
    return d


def _jumpy(d, seed, size):
    """Made-up candles with the gaps, volume days and trends the rarer strategies wait for."""
    r = np.random.default_rng(seed)
    n = len(d)
    k = np.exp(np.cumsum(np.where(r.random(n) < .04, r.normal(0, size, n), 0) + np.repeat(r.normal(0, size / 12, n // 40 + 1), 40)[:n]))
    d = d.copy()
    for c in ("open", "high", "low", "close"):
        d[c] = d[c] * k
    d["volume"] = d["volume"] * np.where(r.random(n) < .1, 4, 1)
    return d


DAILY = {f"S{i}": _jumpy(_ist(walk(700, seed=i, drift=.0012)), i, .05) for i in range(5)}
NIFTY = _ist(walk(700, seed=99, drift=.0004, base=20000))
FIVE = {s: _jumpy(walk(75 * 34, seed=s, intraday=True, base=20000), s, .004) for s in range(3)}
FIVE_DAILY = _ist(walk(300, seed=7, base=20000, start="2025-11-24", drift=.001))


def _stored(sym):
    return NIFTY if sym == "NIFTY" else DAILY.get(sym)


def _nifty_table():
    c = NIFTY.close
    return pd.DataFrame({"c": c.values, "sma200": c.rolling(200).mean().values, "roc63": c.pct_change(63).values * 100}, index=[x.date() for x in NIFTY.index])


@functools.lru_cache(None)
def _swing_features(sym):
    return S.features(DAILY[sym], _nifty_table())


@functools.lru_cache(None)
def _five_features(seed):
    """An index's candles (no volume) as the originals read them: for longs, and upside down for shorts."""
    d = FIVE[seed].assign(volume=0.0)
    return d, F.build(d, FIVE_DAILY, 5, None, 1), F.build(F.mirror(d), F.mirror(FIVE_DAILY), 5, None, -1)


def _plots(r):
    assert r["ok"], r.get("error")
    return {p["title"]: np.array([np.nan if v is None else v for v in p["data"]], float) for p in r["plots"]}


def test_every_built_in_can_be_changed():
    assert set(BI.SWING) == set(S.STRATS) and set(BI.INTRADAY) == set(ST.STRATEGIES)
    for kind, names in (("swing", BI.SWING), ("intraday", BI.INTRADAY)):
        for n in names:
            assert P.check(BI.code(f"{kind}:{n}")) == [], n
            b = STORE.builtin(f"{kind}:{n}")
            titles = [q["title"] for q in b["inputs"]]
            assert len(titles) >= 5 and len(set(titles)) == len(titles), n
            for q in b["inputs"]:                             # its own values fit the limits it gives
                if q["type"] in ("int", "float"):
                    assert q["minval"] <= q["value"] <= q["maxval"], (n, q)


@pytest.mark.parametrize("name", list(S.STRATS))
def test_a_daily_copy_gives_the_originals_signals(name):
    code, seen = BI.code("swing:" + name) + '\nplot(buy ? 1 : 0, "B")\nplot(stopAt, "S")\n', 0
    for sym, d in DAILY.items():
        want, stop = S.STRATS[name][0](_swing_features(sym))
        got = _plots(P.run(code, SU._rows(d), "1d", sym, False, 0.0, None, PD.Data(sym, "1d", daily=_stored)))
        want = np.asarray(want, bool)[300:]
        assert np.array_equal(want, got["B"][300:] == 1), sym
        assert np.allclose(np.asarray(stop, float)[300:][want], got["S"][300:][want], rtol=1e-6)
        seen += want.sum()
    assert seen or name in ("Golden cross", "Bull flag", "Volatility squeeze break")


@pytest.mark.parametrize("name", list(ST.STRATEGIES))
def test_an_intraday_copy_gives_the_originals_signals(name):
    code = BI.code("intraday:" + name) + '\nplot(longSig ? 1 : 0, "L")\nplot(longStop, "LS")\nplot(shortSig ? 1 : 0, "H")\nplot(shortStop, "HS")\nplot(upOk ? 1 : 0, "U")\nplot(downOk ? 1 : 0, "D")\n'
    for seed in FIVE:
        d, up, down = _five_features(seed)
        got = _plots(P.run(code, SU._rows(d), "5m", "NIFTY", False, 0.0, None, PD.Data("NIFTY", "5m", 5, daily=lambda s: FIVE_DAILY, nifty5=lambda: d)))
        kind = "I" if name == "ORB 15m" else "DI"
        for g, sig, at, ok, sign in ((up, "L", "LS", "U", 1), (down, "H", "HS", "D", -1)):
            want, stop = ST.STRATEGIES[name](g)
            want = np.asarray(want, bool)[600:]
            if name != "RS pullback":                         # its copy compares with Nifty's daily close, the original with its last 5-minute one
                assert np.array_equal(want, got[sig][600:] == 1), sig
                assert np.allclose(sign * np.asarray(stop, float)[600:][want], got[at][600:][want], rtol=1e-6)
            assert np.array_equal(EN.trend_mask(g, kind)[600:], got[ok][600:] == 1), ok


def test_a_daily_copy_gives_the_originals_trades(monkeypatch):
    """Entry, stop and exit of every trade. Only one that ran its longest hold differs: it is sold at the next open, so the
    next entry can shift with it."""
    n = late = 0
    monkeypatch.setattr(S, "nifty_table", _nifty_table)
    for sym, d in DAILY.items():
        monkeypatch.setattr(SW, "_load", lambda s, d=d: d)
        for name, exit_mode in (("VCP tightening break", "rr3_40"), ("20-day breakout", "trail3"), ("Pullback to 20 EMA", "trail3"), ("RSI(2) dip", "trail3")):
            want = {t["t_in"]: t for t in SW.trades_for(sym, name, exit_mode)["trades"] if t["status"] == "CLOSED"}
            r = P.run(BI.code("swing:" + name), SU._rows(d), "1d", sym, False, S.COST, {"Buy only while Nifty is above its 200-day average": False}, PD.Data(sym, "1d", daily=_stored))
            got = {t["t_in"]: t for t in r["strategy"]["trades"] if t["status"] == "CLOSED"}
            longest, n = S.MAX_DAYS[exit_mode], n + len(want)
            held = [k for k, t in want.items() if t["days"] >= longest]
            late += len(held)
            for k, a in want.items():
                if held and k > min(held) and k not in got:
                    continue
                b = got[k]
                assert abs(a["p_in"] - b["p_in"]) < .011 and abs(a["stop"] - b["stop"]) < .011
                assert b["days"] == longest + 1 if k in held else abs(a["p_out"] - b["p_out"]) < .011 and a["days"] == b["days"]
    assert n > 60 and 0 < late < .15 * n, (n, late)


def test_the_settings_change_what_is_traded():
    d = DAILY["S1"]
    run = lambda i: P.run(BI.code("swing:20-day breakout"), SU._rows(d), "1d", "S1", False, 0.0, i, PD.Data("S1", "1d", daily=_stored))["strategy"]["trades"]
    a, b = run({}), run({"Target, times the risk (0 = none)": 2, "Trailing stop, ATRs below the best close (0 = none)": 0})
    assert a and b and a != b and all(t["target"] for t in b) and not any(t["target"] for t in a)
    assert all(abs(t["target"] - t["p_in"] - 2 * (t["p_in"] - t["stop"])) < .04 for t in b if t["days"] > 1)
    assert run({"Longest hold, trading days": 3}) != a and max(t["days"] for t in run({"Longest hold, trading days": 3})) <= 4


def test_the_target_is_counted_from_the_price_paid():
    d = SU._rows(DAILY["S1"])
    r = lambda rows: P.run(BI.code("swing:20-day breakout"), rows, "1d", "S1", False, 0.0, {"Target, times the risk (0 = none)": 1}, PD.Data("S1", "1d", daily=_stored))["strategy"]["trades"]
    t = r(d)[0]
    k = t["bar"]
    up = t["target"] * 1.02 / d[k]["open"]                    # the next day opens over where the target was at the signal
    gap = d[:k] + [{**c, **{x: c[x] * up for x in ("open", "high", "low", "close")}} for c in d[k:]]
    g = next(x for x in r(gap) if x["bar"] == k)
    assert g["target"] > g["p_in"] and not (g["days"] == 1 and g["p_out"] == g["p_in"])


def test_long_only_and_short_only():
    run = lambda i: P.run(BI.code("intraday:VWAP reclaim"), SU._rows(FIVE[1]), "5m", "NIFTY", False, 0.0, {"Only with the daily trend (yesterday's close, EMA 20 and EMA 50)": False, **i})["strategy"]["trades"]
    assert {t["side"] for t in run({})} == {1, -1}
    assert {t["side"] for t in run({"Take short trades": False})} == {1} and {t["side"] for t in run({"Take long trades": False})} == {-1}


def test_nifty_filter_needs_nifty_and_says_so():
    d = DAILY["S0"]
    r = P.run(BI.code("swing:VCP tightening break"), SU._rows(d), "1d", "S0", data=PD.Data("S0", "1d", daily=lambda s: None))
    assert r["ok"] and r["strategy"]["trades"] == [] and any("Nifty prices are not stored" in w for w in r["warnings"])


# ------------------------------------------------------------------------------------------- Nifty's and the daily prices
def test_outside_prices_never_come_from_later():
    d, times = DAILY["S0"], lambda x: [r["time"] for r in SU._rows(x)]
    day = PD.Data("S0", "1d", daily=_stored).over(times(d))
    assert day.column("nifty.close") == pytest.approx(list(NIFTY.close))                       # a daily candle: its own day
    assert day.column("daily.close")[1:] == pytest.approx(list(d.close[:-1])) and day.column("daily.close")[0] is None
    five = FIVE[0]
    x = PD.Data("S", "5m", 5, daily=lambda s: FIVE_DAILY, nifty5=lambda: five).over(times(five))
    assert x.column("nifty.close") == pytest.approx(list(five.close))
    before = [FIVE_DAILY.close[FIVE_DAILY.index.normalize() < t.normalize()].iloc[-1] for t in five.index]
    assert x.column("daily.close") == pytest.approx(before)
    want = FIVE_DAILY.close.rolling(50).mean()
    assert x.column("nifty.sma", 50) == pytest.approx([want[want.index.normalize() < t.normalize()].iloc[-1] for t in five.index])
    late = PD.Data("S", "5m", 5, daily=lambda s: FIVE_DAILY, nifty5=lambda: five.iloc[:80]).over(times(five))
    assert late.column("nifty.close")[79] is not None and late.column("nifty.close")[150] is None      # not a price of days ago


def test_outside_names_read_as_any_other():
    r = P.run('//@version=5\nindicator("x")\nplot(nifty.close[1], "a")\nplot(nifty.sma(5), "b")\nplot(daily.high, "c")', SU._rows(DAILY["S0"]), "1d", "S0", data=PD.Data("S0", "1d", daily=_stored))
    p = _plots(r)
    assert np.allclose(p["a"][1:], NIFTY.close[:-1]) and np.allclose(p["c"][1:], DAILY["S0"].high[:-1]) and np.allclose(p["b"][5:], NIFTY.close.rolling(5).mean()[5:])
    assert "at least 1" in P.run('//@version=5\nindicator("x")\nplot(nifty.sma(0))', SU._rows(DAILY["S0"]), "1d")["error"]


def test_sample_deviation_is_used_when_asked_for():
    d = DAILY["S0"]
    p = _plots(P.run('//@version=5\nindicator("x")\nplot(ta.stdev(close, 20, false), "s")\nplot(ta.stdev(close, 20), "p")\nplot(ta.variance(close, 20, false), "v")', SU._rows(d), "1d"))
    assert np.allclose(p["s"][20:], d.close.rolling(20).std()[20:]) and np.allclose(p["p"][20:], d.close.rolling(20).std(ddof=0)[20:]) and np.allclose(p["v"][20:], p["s"][20:] ** 2)


# ------------------------------------------------------------------------------------------- saving
@pytest.fixture
def shelf(tmp_path, monkeypatch):
    from ps import changelog as LOG
    from ps import chartprefs as CP
    monkeypatch.setattr(STORE, "FILE", tmp_path / "pine.json")
    monkeypatch.setattr(SU, "FILE", tmp_path / "setups.json")
    monkeypatch.setattr(CP, "FILE", tmp_path / "prefs.json")
    monkeypatch.setattr(LOG, "note", lambda *a: None)
    monkeypatch.setattr(LOG, "last_id", lambda *a: 0)
    return tmp_path


def _keep(name):
    b = STORE.builtin(name)
    return b, STORE.post("/api/ps/pine/save", {"base": b["base"], "name": b["name"], "code": b["code"]})


def test_your_version_is_kept_beside_the_original(shelf):
    b, r = _keep("swing:candidate")
    assert b["base"] == "swing:VCP tightening break" and b["mine"] is None and r["ok"]
    assert STORE.builtin("swing:VCP tightening break")["mine"] == r["id"] and STORE.builtin("intraday:candidate")["base"] == "intraday:ORB 15m"
    again = STORE.post("/api/ps/pine/save", {"base": b["base"], "name": "x", "code": b["code"]})
    assert not again["ok"] and "already" in again["error"]
    STORE.post("/api/ps/pine/save", {"id": r["id"], "name": "Mine", "code": b["code"] + "\n// changed"})      # still a version of it
    assert STORE.load()[0]["base"] == b["base"] and SU.listing()["setups"][0]["base"] == b["base"]
    assert STORE.post("/api/ps/pine/delete", {"id": r["id"]})["ok"] and STORE.builtin("swing:VCP tightening break")["mine"] is None
    for bad in ("", "swing:nosuch", "nosuch:ORB 15m", None):
        with pytest.raises(ValueError):
            STORE.builtin(bad)
        assert bad is None or not STORE.post("/api/ps/pine/save", {"base": bad, "code": b["code"]})["ok"]


def test_your_version_starts_with_the_originals_exits(shelf, monkeypatch):
    _, r = _keep("swing:20-day breakout")
    rows = SU._rows(DAILY["S1"])
    assert SU.on_chart(r["id"], "S1", "1d", rows)["exit"] == "script" and SU.on_chart(r["id"], "S1", "1d", rows, "smart")["exit"] == "smart"
    row = SU.test_all(r["id"], list(DAILY), DAILY.get, log=lambda m: None)
    chart = SU.on_chart(r["id"], "S1", "1d", rows)
    one = SU.test_all(r["id"], ["S1"], DAILY.get, log=lambda m: None)
    assert row["summary"]["n"] > one["summary"]["n"] and one["summary"] == chart["summary"]


def test_an_intraday_version_is_not_tested_on_daily_candles(shelf):
    _, r = _keep("intraday:candidate")
    assert SU.test_all(r["id"], ["S1"], DAILY.get) is None and SU.stale() == []
    assert "5m chart" in SU.on_chart(r["id"], "NIFTY", "1d", SU._rows(DAILY["S1"]))["note"]
    assert SU.on_chart(r["id"], "NIFTY", "5m", SU._rows(FIVE[1]))["trades"]


# ------------------------------------------------------------------------------------------- what the comparison turned up
def test_opening_drive_can_trade(monkeypatch):
    d = FIVE[2].copy()
    first = np.flatnonzero(np.r_[True, d.index.date[1:] != d.index.date[:-1]])
    px = [d.columns.get_loc(k) for k in ("open", "high", "low", "close")]
    for i in first[10:]:                                      # every day opens with a strong candle, and goes on from there
        lo = d.iloc[i - 1]["close"]
        d.iloc[i + 1:, px] = d.iloc[i + 1:, px].to_numpy() * (lo * 1.03 / d.iloc[i + 1]["open"])
        d.iloc[i, px] = [lo, lo * 1.0301, lo * .9999, lo * 1.03]
    f = F.build(d, FIVE_DAILY, 5, None, 1)
    ok, _ = EN.windows(f, "Opening drive")
    assert ok[first].all() and not EN.windows(f, "ORB 15m")[0][first].any()
    monkeypatch.setattr(LV, "bars", lambda s, tf: d)
    monkeypatch.setattr(LV, "daily", lambda s: FIVE_DAILY)
    trades = LV.chart_trades("NIFTY", "5m", "Opening drive", "I", "rr2")["trades"]
    assert trades and all((t["t_in"] + 19800) % 86400 == (9 * 60 + 20) * 60 for t in trades)


def test_todays_daily_trend_does_not_wait_for_todays_candle():
    d = FIVE[1]
    last = d.index[-1].date()
    whole = FIVE_DAILY[[x.date() <= last for x in FIVE_DAILY.index]]
    short = whole[[x.date() < last for x in whole.index]]     # this morning: today's daily candle is not stored
    assert len(short) == len(whole) - 1
    a, b = F.build(d, whole, 5, None, 1), F.build(d, short, 5, None, 1)
    for k in ("dup", "ddn", "nr7", "datr_pct", "d_ret5"):
        assert np.array_equal(a[k], b[k], equal_nan=a[k].dtype != bool), k


def test_stored_index_candles_do_without_yahoo(monkeypatch):
    def down(*a, **k):
        raise OSError("no internet")
    monkeypatch.setattr(LV.M, "get_json", down)
    monkeypatch.setattr(LV, "_CACHE", {})
    monkeypatch.setattr(LV.B, "load", lambda s, tf: FIVE[1] if tf == "5m" else FIVE_DAILY)
    monkeypatch.setattr(LV, "daily", lambda s: FIVE_DAILY)
    assert LV.chart_trades("NIFTY", "5m", "VWAP reclaim", "I")["trades"]
    half = FIVE[1].iloc[:-30]                                 # stored in the middle of a day
    monkeypatch.setattr(LV.B, "load", lambda s, tf: half)
    monkeypatch.setattr(LV, "_CACHE", {})
    assert LV.bars("NIFTY", "5m").index[-1].strftime("%H:%M") == "15:25"
    monkeypatch.setattr(LV.B, "load", lambda s, tf: None)
    monkeypatch.setattr(LV, "_CACHE", {})
    with pytest.raises(OSError):
        LV.chart_trades("NIFTY", "5m")


# ------------------------------------------------------------------------------------------- arguments that were taken and not used
def test_vwap_from_an_anchor_and_its_bands():
    d = FIVE[0].iloc[:400]
    src = '//@version=5\nindicator("x")\n[m, up, dn] = ta.vwap(hlc3, bar_index % 100 == 0, 2)\nplot(m, "m")\nplot(up, "u")\nplot(dn, "l")\nplot(ta.vwap(hlc3), "d")'
    p = _plots(P.run(src, SU._rows(d), "5m"))
    tp, v = (d.high + d.low + d.close).to_numpy() / 3, d.volume.to_numpy()
    for by, got in ((np.arange(400) // 100, p["m"]), (pd.factorize(d.index.date)[0], p["d"])):
        g = pd.DataFrame({"pv": tp * v, "v": v, "p2": tp * tp * v}).groupby(by).cumsum()
        assert np.allclose(got, g.pv / g.v)
    g = pd.DataFrame({"pv": tp * v, "v": v, "p2": tp * tp * v}).groupby(np.arange(400) // 100).cumsum()
    dev = np.sqrt(np.maximum(0, g.p2 / g.v - (g.pv / g.v) ** 2))
    assert np.allclose(p["u"] - p["m"], 2 * dev, atol=.02) and np.allclose(p["m"] - p["l"], 2 * dev, atol=.02)


def test_a_scripts_own_timeframe_is_not_dropped_quietly():
    r = P.run('//@version=5\nindicator("x", timeframe="D")\nplot(close)', SU._rows(FIVE[0].iloc[:50]), "5m")
    assert r["ok"] and any("timeframe (D) is not used" in w for w in r["warnings"])


def test_odd_values_are_answered_and_do_not_crash():
    from ps import api as API
    for path in ("/api/ps/paper/close", "/api/ps/paper/cancel", "/api/ps/paper/modify"):
        with pytest.raises(ValueError, match="number"):
            API.post(path, {"id": float("inf")})
    assert API.post("/api/ps/live/latency", {"samples": 5})["ok"]


def test_a_target_reached_on_the_candle_it_was_bought_in():
    rows = [{"time": 1798070400 + 13500 + i * 300, "open": 100, "high": 100.5, "low": 99.5, "close": 100.2, "volume": 5} for i in range(30)]
    body = lambda how: f'//@version=5\nstrategy("s")\nif bar_index == 10\n    strategy.entry("L", strategy.long{how})\n    strategy.exit("X", "L", stop=98, limit=103)\n'
    run = lambda how: P.run(body(how), rows, "5m", "X", False)["strategy"]["trades"][0]
    rows[11].update(high=104)
    t = run("")                                               # bought at the open: the whole candle comes after it
    assert t["p_out"] == 103 and t["reason"] == "target" and t["days"] == 1
    rows[11].update(low=97)
    assert run("")["p_out"] == 98                             # both were touched: the stop counts
    rows[11].update(low=99.5)
    assert run(", stop=102")["reason"] != "target"            # bought inside the candle: its high may have come first
    assert run(", stop=100")["p_out"] == 103                  # a waiting order the open already reached


# ------------------------------------------------------------------------------------------- candles that are not finished
ALWAYS = '//@version=5\nstrategy("s", overlay=true)\nif close > open\n    strategy.entry("L", strategy.long)\n    strategy.exit("X", "L", stop=close * 0.9, limit=close * 1.5)\nif close < open * 0.99\n    strategy.close("L")\n'


@pytest.mark.parametrize("tf,step", [("5m", 300), ("1d", 86400)])
def test_a_candle_still_forming_gives_no_signal(tf, step):
    t0 = 1798070400 + 13500 - 86400 * (3 if tf == "1d" else 0)                                 # 09:15 on Thursday 24 December 2026, or three days before
    rows = [{"time": t0 + i * step, "open": 100, "high": 102, "low": 99.5, "close": 99.9, "volume": 5} for i in range(3)]
    rows.append({"time": t0 + 3 * step, "open": 100, "high": 102, "low": 99.5, "close": 101, "volume": 5})
    ends = rows[-1]["time"] + (300 if tf == "5m" else 22500)
    state = lambda now: P.run(ALWAYS, rows, tf, "X", False, now=now)["strategy"]
    assert state(ends - 60)["state"]["state"] == "NONE" and state(ends - 60)["trades"] == []      # it may close anywhere yet
    assert state(ends)["state"]["state"] == "SIGNAL" and state(None)["state"]["state"] == "SIGNAL"
    rows.append({"time": rows[-1]["time"] + step, "open": 101, "high": 101.5, "low": 95, "close": 96, "volume": 5})
    ends += step
    a, b = state(ends - 60), state(ends)                                                       # the entry of the candle before is filled in this one
    assert a["state"]["state"] == b["state"]["state"] == "OPEN" and a["state"]["p_in"] == 101
    assert "leave" not in a["state"] and b["state"]["leave"] is True


def test_a_day_saved_half_way_is_not_read_as_closed(monkeypatch):
    import datetime as dt
    import os
    d = DAILY["S0"]
    last = d.index[-1]
    path = SU.B.path("HALF", "1d")
    path.parent.mkdir(parents=True, exist_ok=True)
    SU.B.save("HALF", "1d", d)
    try:
        def saved(h, m):
            t = last.replace(hour=h, minute=m).timestamp()
            os.utime(path, (t, t))
        monkeypatch.setattr(M, "now_ist", lambda: last.replace(hour=20, minute=0))
        saved(12, 0)
        assert SU.finished("HALF").index[-1] == d.index[-2]
        saved(16, 0)
        assert SU.finished("HALF").index[-1] == last
        monkeypatch.setattr(M, "now_ist", lambda: last.replace(hour=13, minute=0))
        assert SU.finished("HALF").index[-1] == d.index[-2]
        monkeypatch.setattr(M, "now_ist", lambda: last + dt.timedelta(days=1))
        saved(12, 0)
        assert SU.finished("HALF").index[-1] == last          # yesterday's: nothing better is stored
    finally:
        path.unlink()
