"""v0.3 part 4: intraday scanning can be switched off, runs at a chosen interval, offers 1, 3 and 10-minute
timeframes, and a built-in filter can run on another timeframe (then it is left out of the Chartink match)."""
import datetime as dt

import numpy as np
import pandas as pd
import pytest

from ps import api as API, data as D, scanner as SC, scheduler as SCH
from sm import market as M


def t(hh, mm, ss=30):
    return dt.datetime(2026, 12, 22, hh, mm, ss, tzinfo=M.IST)


@pytest.fixture
def settings(monkeypatch):
    st = dict(SC.DEFAULTS)
    monkeypatch.setattr(SC, "settings", lambda: dict(st))
    monkeypatch.setattr(SC, "save_settings", lambda ch: st.update(ch) or dict(st))
    monkeypatch.setattr(M, "is_trading_day", lambda d: True)
    return st


@pytest.mark.parametrize("step,first,last,count", [(1, "09:16", "15:30", 375), (3, "09:18", "15:30", 125), (5, "09:20", "15:30", 75),
                                                   (10, "09:25", "15:25", 37), (15, "09:30", "15:30", 25), (30, "09:45", "15:15", 12),
                                                   (60, "10:15", "15:15", 6)])
def test_marks_at_every_interval_from_0915(step, first, last, count):
    marks = [f"{h:02d}:{m:02d}" for h in range(9, 16) for m in range(60) if SCH._slot(t(h, m), step)]
    assert marks[0] == first and marks[-1] == last and len(marks) == count
    assert SCH._next_slot(t(9, 0), step) == first


def test_switched_off_means_no_scheduled_scan_and_no_next_scan(settings, monkeypatch):
    started = []
    monkeypatch.setattr(SCH, "_bg", lambda fn, *a, **k: started.append(fn.__name__))
    monkeypatch.setattr(SCH, "_eod_due", lambda now: False)
    monkeypatch.setattr(SCH.LIVE, "active", lambda: False)
    st = {"done": set(), "filled_day": t(10, 0).date(), "eod_tried": 0.0, "u_day": t(10, 0).date(), "u": {}, "symbols_day": t(10, 0).date()}
    SCH.set_scanning(False, t(10, 14))
    SCH.tick(st, t(10, 15, 25), log=lambda m: None)
    assert "_intraday" not in started and SCH.STATE["next_intraday"] is None and SCH.STATE["intraday_on"] is False
    SCH.set_scanning(True, t(10, 16))
    SCH.tick(st, t(10, 20, 25), log=lambda m: None)
    assert "_intraday" in started


def test_it_can_come_back_on_at_the_next_open(settings, monkeypatch):
    monkeypatch.setattr(SCH, "_bg", lambda fn, *a, **k: None)
    monkeypatch.setattr(SCH, "_eod_due", lambda now: False)
    monkeypatch.setattr(SCH.LIVE, "active", lambda: False)
    settings.update(intraday_on=False, intraday_auto_on=True, intraday_off_day="2026-12-21")
    st = {"done": set(), "filled_day": t(9, 0).date(), "eod_tried": 0.0, "u_day": t(9, 0).date(), "u": {}, "symbols_day": t(9, 0).date()}
    SCH.tick(st, t(9, 10), log=lambda m: None)
    assert settings["intraday_on"] is False                    # before the open
    SCH.tick(st, t(9, 15), log=lambda m: None)
    assert settings["intraday_on"] is True
    settings.update(intraday_on=False, intraday_off_day="2026-12-22")   # switched off today: stays off today
    SCH.tick(st, t(11, 0), log=lambda m: None)
    assert settings["intraday_on"] is False


def test_the_switch_and_the_interval_are_checked(settings):
    with pytest.raises(ValueError):
        API.post("/api/ps/intraday", {"on": "yes"})
    with pytest.raises(ValueError):
        API.post("/api/ps/settings", {"intraday_every": 7})
    with pytest.raises(ValueError):
        API.post("/api/ps/settings", {"tf_override": {"4": "2m"}})
    assert API.post("/api/ps/intraday", {"on": False}) == {"on": False, "every": 5}
    assert API._intraday_line()["on"] is False


def test_a_filter_on_another_timeframe_is_marked_and_left_out_of_the_match():
    f = {"id": 4, "scan": "intraday", "timeframe": "15m", "title": "x",
         "all": [{"field": "m15.close", "op": ">", "ref": "m15.high[-1]"}, {"field": "m15.close", "op": ">", "ref": "d.ema89_high"}]}
    g = SC.override_tf(f, "5m")
    assert g["timeframe"] == "5m" and g["custom_tf"] and "not comparable with Chartink" in g["note"]
    assert g["all"][0] == {"field": "m5.close", "op": ">", "ref": "m5.high[-1]"} and g["all"][1]["ref"] == "d.ema89_high"
    assert SC._base_tf(g) == "m5" and f["all"][0]["field"] == "m15.close"


def test_the_screener_builder_offers_1_3_and_10_minutes():
    from ps import engine as E, userfilters as UF
    keys = [x["key"] for x in UF.options()["timeframes"]] if hasattr(UF, "options") else UF.TF_ORDER
    assert {"m1", "m3", "m10"} <= set(keys) and E.parse("m3.close[-1]") == ("m3", "close", -1)


def test_1_3_and_10_minute_tables_come_from_the_1_minute_bars(monkeypatch):
    idx = pd.date_range("2026-12-22 09:15", periods=120, freq="1min", tz=M.IST)
    c = 100 + np.cumsum(np.random.default_rng(1).normal(0, 0.1, 120))
    live = pd.DataFrame({"open": c, "high": c + .1, "low": c - .1, "close": c, "volume": 100.0}, index=idx)
    monkeypatch.setattr(D, "_load", lambda s, tf: None)
    fr = D.frames("X", {"m1", "m3", "m10"}, live_1m=live, today=idx[0].date(), build=lambda df, intraday: df)
    assert len(fr["m1"]) == 120 and len(fr["m3"]) == 40 and len(fr["m10"]) == 12
    assert fr["m10"].index[0].strftime("%H:%M") == "09:15" and fr["m10"].index[1].strftime("%H:%M") == "09:25"


def test_closed_candles_on_the_new_timeframes():
    assert SCH.closed_keys(t(9, 25, 5), {"m1", "m3", "m10"}) == {"m1": 10, "m3": 3, "m10": 1}


def test_a_scan_makes_no_broker_request(monkeypatch):
    """A scan reads only the local candle store: no broker or website request, whatever the interval."""
    from lab import brokers as B
    from ps import live as LIVE
    calls = []
    monkeypatch.setattr(B, "call", lambda *a, **k: calls.append(a) or {})
    monkeypatch.setattr(M, "get", lambda *a, **k: calls.append(a) or b"")
    idx = pd.date_range("2026-11-01", periods=300, freq="B", tz=M.IST)
    c = 100 + np.cumsum(np.random.default_rng(2).normal(0, 1, 300))
    daily = pd.DataFrame({"open": c, "high": c + 1, "low": c - 1, "close": c, "volume": 1e5}, index=idx)
    i5 = pd.date_range("2026-12-21 09:15", periods=150, freq="5min", tz=M.IST)
    c5 = 100 + np.cumsum(np.random.default_rng(3).normal(0, .2, 150))
    m5 = pd.DataFrame({"open": c5, "high": c5 + .2, "low": c5 - .2, "close": c5, "volume": 1e3}, index=i5)
    monkeypatch.setattr(D, "_load", lambda s, tf: {"1d": daily, "5m": m5}.get(tf))
    monkeypatch.setattr(LIVE, "bars_1m", lambda *a, **k: None)
    u = {"fno": ["AAA", "BBB"], "cash": ["AAA", "BBB"]}
    SC.scan("intraday", universe=u, today=dt.date(2026, 12, 22), now=pd.Timestamp("2026-12-22 10:15:30", tz=M.IST), save=False)
    assert calls == []
