"""STOCKS IN RADAR: your own setups and indicators on every stock's finished candles."""
import datetime as dt

import numpy as np
import pandas as pd
import pytest

from ps import api as API
from ps import pine as P
from ps import pinestore as STORE
from ps import radar as R
from ps import setups as SU
from sm import market as M

IND = '//@version=5\nindicator("t", overlay=true)\n'


def table(closes, end="2026-12-23", volume=1000.0):
    c = np.asarray(closes, float)
    o = np.r_[c[0], c[:-1]]
    ix = pd.bdate_range(end=end, periods=len(c), tz=M.IST) + pd.Timedelta(hours=9, minutes=15)
    return pd.DataFrame({"open": o, "high": np.maximum(o, c) + .5, "low": np.minimum(o, c) - .5, "close": c, "volume": np.full(len(c), volume)}, index=ix)


UP1 = [100.0] * 149 + [110.0]                    # above 105 for the first time on the last candle
UP3 = [100.0] * 147 + [110.0, 111.0, 112.0]      # above 105 for three candles
FLAT = [100.0] * 150


@pytest.fixture
def lab(tmp_path, monkeypatch):
    from ps import chartprefs as CP
    monkeypatch.setattr(STORE, "FILE", tmp_path / "pine.json")
    monkeypatch.setattr(SU, "FILE", tmp_path / "setups.json")
    monkeypatch.setattr(R, "FILE", tmp_path / "radar.json")
    monkeypatch.setattr(R, "RULES", tmp_path / "radar_rules.json")
    monkeypatch.setattr(CP, "FILE", tmp_path / "chart_prefs.json")
    for d in (R._QUEUE, R._TRIED, R._ABOUT, R._VER):
        monkeypatch.setattr(R, [k for k, v in vars(R).items() if v is d][0], {})
    data = {"NEW": table(UP1, volume=5000), "OLD": table(UP3), "FLAT": table(FLAT), "SHORT": table([100.0] * 20)}

    def save(code, **k):
        r = API.post("/api/ps/pine/save", {"code": code, **k})
        assert r["ok"], r
        return r["id"]
    run = lambda sid, d=data: R.run_one(sid, list(d), d.get, log=lambda m: None)
    return type("Lab", (), {"save": staticmethod(save), "run": staticmethod(run), "data": data, "group": staticmethod(lambda sid: R.view(sid)["groups"][0])})


def latest(body, closes=UP1):
    r = P.run(IND + body, SU._rows(table(closes)), "1d", latest=True)
    assert r["ok"], r.get("error")
    return r["latest"]


def test_an_alertcondition_is_read_and_counts_the_candles_it_is_on():
    s = latest('alertcondition(close > 105, "Above 105", "x")\nplot(close)', UP3)["signals"]
    assert s == [{"kind": "alert", "title": "Above 105", "now": True, "for": 3}]
    assert latest('alertcondition(close > 105, title="A")\nplot(close)')["signals"][0]["for"] == 1
    off = latest('alertcondition(close > 500, message="only a message")\nplot(close)')["signals"][0]
    assert off == {"kind": "alert", "title": "only a message", "now": False, "for": 0}
    assert "latest" not in P.run(IND + "plot(close)", SU._rows(table(FLAT)))
    assert P.check(IND + 'alertcondition(close > 5, "a")') == []


def test_markers_are_read_where_the_condition_was_true_not_where_they_are_drawn():
    s = latest('plotshape(close > 105, "Up", shape.triangleup, offset=-3)')["signals"][0]
    assert s["now"] and s["for"] == 1
    s = latest('plotshape(close > 105, "Up", shape.triangleup, offset=5)')["signals"][0]           # drawn past the chart's end: still true today
    assert s["now"]
    s = latest('plotshape(close[1] > 105, "Up", offset=-1)', UP1)["signals"][0]
    assert not s["now"]
    a = latest('plotarrow(close > 105 ? 1 : -1, "Turn")')["signals"]
    assert [(x["title"], x["now"]) for x in a] == [("Turn up", True), ("Turn down", False)]
    assert latest('plotshape(close > 105)')["signals"][0]["title"] == "Marker on line 3"
    assert latest('plotchar(na, "never", "x")')["signals"][0]["now"] is False


def test_the_last_signal_is_seen_after_five_thousand_markers():
    cs = [{"time": 1700019900 + i * 86400, "open": 100, "high": 101, "low": 99, "close": 100, "volume": 1} for i in range(3000)]
    r = P.run(IND + 'plotshape(true, "a")\nplotshape(true, "b")\nplotshape(barstate.islast, "late")', cs, "1d", latest=True)
    assert len(r["shapes"]) == 5000 and r["latest"]["signals"][2]["now"]


def test_an_alert_goes_before_a_marker_and_a_marker_before_a_rule(lab):
    rule = {"a": R.CLOSE, "op": "crosses_above", "b": 105.0}
    both = latest('alertcondition(close > 105, "The alert")\nplotshape(close > 105, "The marker")')
    assert [x["title"] for x in R.picked(both, rule, [100, 110])] == ["The alert"]
    marker = latest('alertcondition(close > 500, "The alert")\nplotshape(close > 105, "The marker")')
    assert [x["title"] for x in R.picked(marker, rule, [100, 110])] == ["The marker"]
    neither = latest('alertcondition(close > 500, "The alert")\nplot(close)')
    assert R.picked(neither, rule, [100, 110]) == [{"title": "the close crosses above 105", "for": 1}]
    assert R.picked(neither, None, [100, 110]) == []


def test_an_indicator_lists_new_and_continuing_stocks_apart(lab):
    sid = lab.save(IND + 'alertcondition(close > 105, "Above 105")\nplot(close)')
    row = lab.run(sid)
    assert (row["stocks"], row["n_short"], row["n_new"], row["n_on"], row["n_failed"]) == (3, 1, 1, 1, 0)
    g = lab.group(sid)
    new, on = g["result"]["new"][0], g["result"]["on"][0]
    assert new["sym"] == "NEW" and new["signals"] == [{"title": "Above 105", "for": 1}]
    assert new["close"] == 110 and new["chg"] == 10.0 and new["value"] == 550_000
    assert dt.datetime.fromtimestamp(new["day"], M.IST).date() == dt.date(2026, 12, 23)
    assert on["sym"] == "OLD" and on["signals"][0]["for"] == 3
    assert not g["needs_rule"] and not g["old"]


def test_a_stock_without_the_days_candle_says_nothing_about_the_day(lab):
    sid = lab.save(IND + 'alertcondition(close > 105, "Above 105")\nplot(close)')
    row = lab.run(sid, {"A": table(FLAT), "B": table(FLAT), "LATE": table(UP1, end="2026-12-22")})
    assert row["n_new"] == 0 and row["n_behind"] == 1 and row["stocks"] == 2


def test_a_script_without_a_signal_asks_for_a_rule_and_is_not_guessed(lab):
    sid = lab.save(IND + 'f = ta.ema(close, 3)\nplot(f, "Fast")\nplot(ta.sma(close, 20), "Slow")\nplot(close, "Slow")')
    assert lab.run(sid) is None
    g = lab.group(sid)
    assert g["needs_rule"] and g["result"] is None and g["lines"] == ["Fast", "Slow", "Slow (2)"] and sid not in R.stale()
    API.post("/api/ps/radar/rule", {"id": sid, "rule": {"a": "Fast", "op": "crosses_above", "b": "Slow"}})
    assert sid in R._QUEUE and sid in R.stale()
    lab.run(sid)
    g = lab.group(sid)
    assert not g["needs_rule"] and [x["sym"] for x in g["result"]["new"]] == ["NEW"] and g["rule_words"] == '"Fast" crosses above "Slow"'
    API.post("/api/ps/radar/rule", {"id": sid, "rule": None})
    assert lab.group(sid)["needs_rule"] and lab.group(sid)["result"] is None


@pytest.mark.parametrize("rule, says", [
    ({"a": "Nope", "op": "crosses_above", "b": 5}, "left side"), ({"a": "Fast", "op": "over", "b": 5}, "above or below"),
    ({"a": "Fast", "op": "crosses_above", "b": "Fast"}, "cross itself"), ({"a": "Fast", "op": "crosses_above", "b": "abc"}, "type a number"),
    ({"a": "Fast", "op": "crosses_above", "b": float("nan")}, "number"), ({"a": "Fast", "op": "crosses_above", "b": "inf"}, "number"),
    ({"a": "Fast", "op": "crosses_above"}, "number"), ("x", "above or below")])
def test_a_wrong_rule_is_refused(lab, rule, says):
    sid = lab.save(IND + 'plot(ta.ema(close, 3), "Fast")')
    with pytest.raises(ValueError, match=says):
        R.set_rule(sid, rule)
    assert R.rules() == {}


def test_a_rule_whose_line_is_gone_says_so(lab):
    sid = lab.save(IND + 'plot(ta.ema(close, 3), "Fast")')
    R.set_rule(sid, {"a": "Fast", "op": "crosses_above", "b": "105"})
    assert R.rules()[str(sid)]["b"] == 105.0
    lab.save(IND + 'plot(ta.ema(close, 3), "Quick")', id=sid)
    assert "no longer draws" in lab.run(sid)["error"]
    g = lab.group(sid)
    assert "choose the rule again" in g["error"] and g["result"] is None


def test_a_script_that_cannot_run_is_not_shown_as_no_stocks(lab):
    sid = lab.save(IND + 'x = 0\nwhile close > 1\n    x := x + 1\nalertcondition(x > 1, "a")\nplot(x)')
    assert "error" in lab.run(sid)
    g = lab.group(sid)
    assert g["error"] and g["result"] is None
    s = lab.save('//@version=5\nstrategy("s")\nx = 0\nwhile close > 1\n    x := x + 1\nif x > 1\n    strategy.entry("L", strategy.long)')
    lab.run(s, {f"S{i}": table(FLAT) for i in range(8)})
    assert "loop" in lab.group(s)["error"]


def test_some_stocks_that_fail_are_counted(lab):
    sid = lab.save(IND + 'n = close > 105 ? 20000 : 1\nx = 0\nfor i = 0 to n\n    x += 1\nalertcondition(x > 0, "a")\nplot(x)')
    row = lab.run(sid)
    assert row["n_failed"] == 2 and row["stocks"] == 1 and "loop" in row["failed"]


def test_a_setup_shows_new_entries_and_open_trades_apart(lab):
    code = '//@version=5\nstrategy("mine")\nif ta.crossover(close, 105)\n    strategy.entry("L", strategy.long)\n    strategy.exit("X", "L", stop=close - 5, limit=close + 50)'
    sid = lab.save(code)
    lab.run(sid)
    g = lab.group(sid)["result"]
    assert [x["sym"] for x in g["new"]] == ["NEW"] and [x["sym"] for x in g["on"]] == ["OLD"]
    assert g["new"][0]["close"] == 110 and g["on"][0]["t_in"] and g["n_new"] == g["n_on"] == 1 and g["stocks"] == 3 and g["n_short"] == 1


def test_long_lists_are_cut_but_the_counts_are_true(lab):
    code = '//@version=5\nstrategy("mine")\nif close > 105\n    strategy.entry("L", strategy.long)'
    sid, many = lab.save(code), {f"S{i:03d}": table(UP1, volume=1000 + i) for i in range(90)}
    lab.run(sid, many)
    g = R.view()["groups"][0]["result"]
    assert g["n_new"] == 90 and len(g["new"]) == R.SHOW and g["new"][0]["sym"] == "S089"
    assert len(R.view(sid)["groups"][0]["result"]["new"]) == 90
    assert len(SU.listing()["setups"][0]["result"]["signals"]) == SU.KEEP and SU.listing()["setups"][0]["result"]["n_signals"] == 90


def test_a_builtins_changed_version_is_a_group_and_an_intraday_one_says_why_not(lab):
    b = STORE.builtin("swing:20-day breakout")
    sid = lab.save(b["code"], base=b["base"], name=b["name"])
    lab.run(sid)
    assert lab.group(sid)["base"] == b["base"] and lab.group(sid)["result"]["stocks"] == 3
    b = STORE.builtin("intraday:VWAP reclaim")
    day = lab.save(b["code"], base=b["base"], name=b["name"])
    assert "within the day" in lab.group(day)["note"] and lab.run(day) is None and day not in R.stale()


def test_a_save_a_setting_and_a_new_day_make_a_list_old(lab, monkeypatch):
    sid = lab.save(IND + 'n = input.float(105, "Level")\nalertcondition(close > n, "a")\nplot(close)')
    assert sid in R._QUEUE and R.view()["groups"][0]["waiting"]
    R._QUEUE.clear()
    lab.run(sid)
    assert R.stale() == []
    API.post("/api/ps/chart/prefs", {"pine_set": {str(sid): {"inputs": {"Level": 111}, "style": {}}}})
    assert sid in R._QUEUE and lab.group(sid)["old"]
    assert lab.run(sid)["n_new"] == 1 and R.stale() == []                        # OLD went above 111 today
    monkeypatch.setattr(SU, "candles_day", lambda: "2026-12-23")
    assert R.stale() == []
    monkeypatch.setattr(SU, "candles_day", lambda: "2026-12-24")
    assert R.stale() == [sid]


def test_a_failure_is_not_tried_all_day(lab, monkeypatch):
    sid = lab.save(IND + 'alertcondition(close > 1, "a")\nplot(close)')
    R._QUEUE.clear()
    monkeypatch.setattr(SU, "candles_day", lambda: "2026-12-24")
    R.after_close()
    assert sid in R._QUEUE
    R._QUEUE.clear()
    R.after_close()
    assert not R._QUEUE
    monkeypatch.setattr(SU, "candles_day", lambda: "2026-12-28")
    R.after_close()
    assert sid in R._QUEUE


def test_a_change_during_a_run_stops_it_and_a_deleted_script_leaves_nothing(lab):
    sid = lab.save(IND + 'plot(close, "c")')
    R.set_rule(sid, {"a": R.CLOSE, "op": "crosses_above", "b": 105})
    lab.run(sid)

    def meanwhile(sym):
        R.changed(sid)
        return lab.data["NEW"]
    assert R.scan(sid, ["A", "B"], meanwhile, log=lambda m: None) is None and sid in R._QUEUE
    assert R.STATE["running"] is None
    API.post("/api/ps/pine/delete", {"id": sid})
    assert R.results() == {} and R.rules() == {} and not R._QUEUE and R.view()["groups"] == []


def test_the_queue_runs_what_was_asked(lab, monkeypatch):
    ran = []
    monkeypatch.setattr(R, "run_one", lambda sid, log=print: ran.append(sid) or (1 / 0 if sid == 1 else None))
    R.ask([1, 2, 1])
    R._work(log=lambda m: None)
    assert sorted(ran) == [1, 2]
    assert not R._QUEUE


def test_damaged_files_do_not_stop_the_page(lab):
    sid = lab.save(IND + 'alertcondition(close > 105, "a")\nplot(close)')
    for f in (R.FILE, R.RULES, SU.FILE):
        f.write_text("{not json")
    assert R.view()["groups"][0]["id"] == sid
    R.RULES.write_text('{"1": 5, "2": {"op": "crosses_above"}}')
    assert R.rules() == {}
    with pytest.raises(ValueError):
        R.view("x")
    with pytest.raises(ValueError):
        R.view(99)


def test_the_day_whose_candles_are_in(monkeypatch):
    from ps import store as S
    at = lambda d, h, m: dt.datetime(2026, 12, d, h, m, tzinfo=M.IST).timestamp()
    rows = [{"as_of": "2026-12-23", "started": at(23, 15, 35)}, {"as_of": "2026-12-22", "started": at(22, 16, 15)}]
    monkeypatch.setattr(S, "scans", lambda kind, n: rows)
    assert SU.candles_day() == "2026-12-22"             # the scan at 15:35 read prices that were not final
    rows.insert(0, {"as_of": "2026-12-23", "started": at(23, 16, 15)})
    assert SU.candles_day() == "2026-12-23"


def test_a_script_of_markers_only_runs_on_a_stock_that_never_had_one(lab):
    sid = lab.save(IND + 'plotshape(close > 105, "Up")')
    row = lab.run(sid)
    assert row["n_failed"] == 0 and row["stocks"] == 3 and row["n_new"] == 1


def test_the_scheduler_looks_every_two_minutes_and_not_at_the_start(monkeypatch):
    from ps import scheduler as SCH
    began, now = [], dt.datetime(2026, 12, 27, 12, 0, tzinfo=M.IST)                 # a Sunday
    monkeypatch.setattr(SCH, "_bg", lambda fn, *a, **k: began.append(fn))
    monkeypatch.setattr(SCH, "missed_evening", lambda now: None)
    st = {"done": set(), "filled_day": now.date(), "eod_tried": 0.0, "u_day": now.date(), "u": {}, "symbols_day": now.date()}
    for t in (1000, 1100, 1121, 1200, 1245):
        SCH.tick(st, now, log=lambda m: None, clock=lambda: t)
    assert began == [SCH._radar, SCH._nse2000] * 2
