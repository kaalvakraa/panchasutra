"""Edge cases found in the testing pass: holidays, the scan clock, stale intraday data, merging live and stored
bars, new listings with little history, the database and the live 1-minute bars."""
import datetime as dt
import sqlite3
import warnings

import numpy as np
import pandas as pd
import pytest

from lab import bars as B
from ps import data as D
from ps import live as LIVE
from ps import scanner as SC
from ps import scheduler as SCH
from ps import store as S
from sm import market as M

from helpers import walk


def ist(s):
    return pd.Timestamp(s, tz=M.IST)


# ----------------------------------------------------------------------------- holidays and the scan clock
def test_failed_holiday_download_is_not_retried_every_call(monkeypatch, tmp_path):
    calls = []

    def boom(*a, **k):
        calls.append(1)
        raise OSError("offline")
    monkeypatch.setattr(M, "HOLI", tmp_path / "none.json")
    monkeypatch.setattr(M, "get_json", boom)
    monkeypatch.setattr(M, "_HOLI_MEM", {"days": None, "until": 0.0})
    for _ in range(50):
        assert M.holidays() == M.fallback_holidays()          # v0.3: the committed NSE list when nothing else answers
    assert len(calls) == 1


def test_holiday_and_weekend_are_not_trading_days():
    hol = {"2026-12-25"}
    assert not M.is_trading_day(dt.date(2026, 12, 25), hol)
    assert not M.is_trading_day(dt.date(2026, 12, 19), hol)        # Saturday
    assert M.is_trading_day(dt.date(2026, 12, 24), hol)


def test_intraday_slots_and_next_slot(monkeypatch):
    monkeypatch.setattr(M, "holidays", lambda: set())
    assert SCH._slot(ist("2026-12-16 09:15")) is None
    assert SCH._slot(ist("2026-12-16 09:20")) == "2026-12-16 09:20"
    assert SCH._slot(ist("2026-12-16 09:22")) is None
    assert SCH._slot(ist("2026-12-16 15:30")) == "2026-12-16 15:30"
    assert SCH._slot(ist("2026-12-16 15:35")) is None
    assert SCH._next_slot(ist("2026-12-16 08:00")) == "09:20"
    assert SCH._next_slot(ist("2026-12-16 10:02")) == "10:05"
    assert SCH._next_slot(ist("2026-12-16 15:26")) == "15:30"
    assert SCH._next_slot(ist("2026-12-16 15:30")) is None           # was "15:35", after the close
    assert SCH._next_slot(ist("2026-12-19 10:00")) is None           # Saturday


def test_eod_due_only_after_its_time_on_a_trading_day(monkeypatch):
    monkeypatch.setattr(M, "holidays", lambda: {"2026-12-25"})
    monkeypatch.setattr(SC, "settings", lambda: {**SC.DEFAULTS, "eod_time": "16:15"})
    monkeypatch.setattr(S, "latest_scan", lambda kind, day=None: None)
    assert not SCH._eod_due(ist("2026-12-16 16:00"))
    assert SCH._eod_due(ist("2026-12-16 16:15"))
    assert not SCH._eod_due(ist("2026-12-25 17:00"))
    monkeypatch.setattr(S, "latest_scan", lambda kind, day=None: {"id": 1})
    assert not SCH._eod_due(ist("2026-12-16 17:00"))                 # already done today


def test_priority_puts_fno_first_without_repeats():
    assert SCH.priority({"fno": ["B", "A"], "cash": ["A", "C", "B", "D"]}) == ["B", "A", "C", "D"]


# ----------------------------------------------------------------------------- stale intraday data
def _m15(day, n=25):
    idx = pd.date_range(f"{day} 09:15", periods=n, freq="15min", tz=M.IST)
    df = pd.DataFrame({"close": np.linspace(100, 110, n), "rsi14": 50.0, "rvol": 1.0}, index=idx)
    return df


def test_intraday_scan_ignores_yesterdays_candles(monkeypatch):
    flt = [{"id": 9, "name": "x", "title": "Any close", "bias": "bull", "scan": "intraday", "universe": "nse_cash",
            "timeframe": "15m", "in_score": True, "enabled": True, "all": [{"field": "m15.close", "op": ">", "ref": 0}]}]
    monkeypatch.setattr(SC, "filters", lambda all_=False: flt)
    u = {"cash": ["OLD", "NEW"], "fno": []}
    fr = {"OLD": {"m15": _m15("2026-12-15")}, "NEW": {"m15": _m15("2026-12-16", 4)}}
    r = SC.scan("intraday", frames_fn=lambda s, t: fr[s], universe=u, today=dt.date(2026, 12, 16), save=False,
                now=ist("2026-12-16 10:05"))
    assert [h["symbol"] for h in r["hits"]] == ["NEW"]
    assert [s["symbol"] for s in r["stats"]] == ["NEW"]


def test_eod_scan_still_uses_the_last_daily_bar(monkeypatch):
    flt = [{"id": 8, "name": "x", "title": "Any close", "bias": "bull", "scan": "eod", "universe": "nse_cash",
            "timeframe": "1d", "in_score": True, "enabled": True, "all": [{"field": "d.close", "op": ">", "ref": 0}]}]
    monkeypatch.setattr(SC, "filters", lambda all_=False: flt)
    d = pd.DataFrame({"close": [5.0], "rvol": [1.0]}, index=pd.DatetimeIndex(["2026-12-15"]))
    r = SC.scan("eod", frames_fn=lambda s, t: {"d": d}, universe={"cash": ["A"], "fno": []}, today=dt.date(2026, 12, 16), save=False)
    assert len(r["hits"]) == 1


# ----------------------------------------------------------------------------- bars: stored, live and merged
def test_live_bars_take_volume_from_cumulative_and_survive_a_reset():
    LIVE.BARS.clear()
    LIVE._LAST_VOL.clear()
    t0 = ist("2026-12-16 10:00:05").timestamp()
    LIVE.take("ABC", 100, 1000, t0)          # first sample: no volume yet
    LIVE.take("ABC", 102, 1300, t0 + 20)
    LIVE.take("ABC", 99, 1350, t0 + 40)
    LIVE.take("ABC", 101, 900, t0 + 61)      # the broker restarted its day counter: no negative volume
    LIVE.take("ABC", 0, 950, t0 + 62)        # no price: ignored
    b = LIVE.bars_1m("ABC")
    assert list(b.index.strftime("%H:%M")) == ["10:00", "10:01"]
    assert b.iloc[0].tolist() == [100, 102, 99, 99, 350]
    assert b.iloc[1]["volume"] == 0
    assert LIVE.bars_1m("NONE") is None


def test_intraday_5m_switches_from_stored_to_live_without_a_partial_candle(monkeypatch):
    stored = walk(150, intraday=True)                 # 2026-11-02 and 03, full days, then part of the 4th
    day = stored.index[-1].date()
    stored = stored[stored.index < ist(f"{day} 10:30")]
    monkeypatch.setattr(D, "_load", lambda s, tf: stored)
    one = pd.date_range(ist(f"{day} 10:27"), ist(f"{day} 10:44"), freq="1min")
    live = pd.DataFrame({"open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 10.0}, index=one)
    m5 = D.intraday_5m("X", live)
    assert m5.index.is_monotonic_increasing and not m5.index.duplicated().any()
    at, kept = ist(f"{day} 10:25"), stored.loc[ist(f"{day} 10:25")]        # the app opened in it: each part saw some of it
    assert (m5.loc[at, "open"], m5.loc[at, "high"], m5.loc[at, "low"], m5.loc[at, "close"]) == (kept["open"], kept["high"], 0.5, 1.5)
    later = pd.concat([stored, stored.iloc[-1:].set_axis([ist(f"{day} 10:30")])])       # downloaded after it had closed: whole
    monkeypatch.setattr(D, "_load", lambda s, tf: later)
    assert D.intraday_5m("X", live).loc[at, "close"] == kept["close"]
    assert m5.loc[ist(f"{day} 10:30"), "volume"] == 50                                           # first full live one
    assert m5.index[-1] == ist(f"{day} 10:40")


def test_daily_with_today_adds_or_updates_todays_bar(monkeypatch):
    d = walk(30)
    monkeypatch.setattr(D, "_load", lambda s, tf: d)
    today = (d.index[-1] + pd.offsets.BDay(1)).date()
    m5 = pd.DataFrame({"open": [10, 11], "high": [12, 13], "low": [9, 10], "close": [11, 12.5], "volume": [5, 6]},
                      index=pd.DatetimeIndex([ist(f"{today} 09:15"), ist(f"{today} 09:20")]))
    out = D.daily_with_today("X", m5, today)
    assert out.index[-1].date() == today and out.iloc[-1].tolist() == [10, 13, 9, 12.5, 11]
    same = D.daily_with_today("X", m5, d.index[-1].date())          # Yahoo already has a bar for the day
    assert len(same) == len(d) and same.iloc[-1]["close"] == d.iloc[-1]["close"]


def test_frames_for_a_new_listing_give_missing_data_not_false_hits(monkeypatch):
    young = walk(8)                                        # listed eight sessions ago
    monkeypatch.setattr(D, "_load", lambda s, tf: young if tf == "1d" else None)
    fr = D.frames("NEWCO", {"d", "w", "mo"}, today=young.index[-1].date())
    from ps import engine as E
    r = E.evaluate(fr, {"all": [{"field": "d.rsi14", "op": ">", "ref": 0}, {"field": "mo.rsi14", "op": ">", "ref": 0}]})
    assert not r["match"] and r["missing"]


def test_frames_with_no_data_at_all(monkeypatch):
    monkeypatch.setattr(D, "_load", lambda s, tf: None)
    assert D.frames("GONE", {"m15", "h1", "d", "w", "mo"}, today=dt.date(2026, 12, 16)) == {}


def test_weekly_and_monthly_bars_from_daily():
    d = walk(70, start="2026-09-01")
    w = D._period(d, "W-FRI")
    mo = D._period(d, "M")
    assert w["high"].max() == d["high"].max() and w["volume"].sum() == d["volume"].sum()
    assert len(mo) == 4 and mo.iloc[0]["open"] == d.iloc[0]["open"]


def test_stored_bars_round_trip_and_bad_ticks_are_dropped(monkeypatch):
    df = walk(10)
    df.iloc[3, df.columns.get_loc("close")] = np.nan
    B.save("ROUNDTRIP", "1d", df.dropna())
    back = D._load("ROUNDTRIP", "1d")
    assert len(back) == 9 and back.index.tz is not None


# ----------------------------------------------------------------------------- database
def test_store_closes_its_connections():
    S.init()
    with warnings.catch_warnings():
        warnings.simplefilter("error", ResourceWarning)
        for _ in range(20):
            S.scans("eod", 1)
            S.latest_scan("eod")
    with S.conn() as c:
        pass
    with pytest.raises(sqlite3.ProgrammingError):
        c.execute("SELECT 1")


def test_store_rolls_back_a_failed_block():
    S.init()
    before = len(S.scans(None, 1000))
    with pytest.raises(RuntimeError):
        with S.conn() as c:
            c.execute("INSERT INTO scans(kind, as_of) VALUES ('eod', '2000-01-01')")
            raise RuntimeError("stop")
    assert len(S.scans(None, 1000)) == before


# ----------------------------------------------------------------------------- a whole day of the scheduler loop
def _sim_day(monkeypatch, eod_fails=0, start="2026-12-16 08:00", end="2026-12-16 23:59"):
    runs, clock = [], {"t": 0.0}
    fails = {"left": eod_fails}
    done_days = set()

    def run_now(kind, log=print, **k):
        if kind == "eod" and fails["left"]:
            fails["left"] -= 1
            raise OSError("network down")
        runs.append((kind, clock["now"].strftime("%H:%M")))
        if kind == "eod":
            done_days.add(clock["now"].date().isoformat())

    monkeypatch.setattr(M, "holidays", lambda: {"2026-12-25"})
    monkeypatch.setattr(SC, "settings", lambda: {**SC.DEFAULTS, "eod_time": "16:15"})
    monkeypatch.setattr(SC, "run_now", run_now)
    monkeypatch.setattr(S, "latest_scan", lambda kind, day=None: {"id": 1} if day in done_days else None)
    # the intraday mark goes through the scheduler's _intraday (which may carry a scan with no new candle forward)
    monkeypatch.setattr(SCH, "_bg", lambda fn, *a, **k: fn(*a, **k) if fn in (run_now, SC.run_quiet, SCH._intraday) else None)
    monkeypatch.setattr(LIVE, "active", lambda: False)
    monkeypatch.setattr(D, "universe", lambda: {"fno": [], "cash": []})
    t0 = ist(start)
    st = {"done": set(), "filled_day": None, "eod_tried": 0.0, "u_day": t0.date(), "u": {}}
    now, errors = t0, []
    while now <= ist(end):
        clock["now"], clock["t"] = now, (now - t0).total_seconds() + 10_000
        try:
            SCH.tick(st, now, log=lambda *a: None, clock=lambda: clock["t"])
        except OSError as e:
            errors.append(str(e))
        now += pd.Timedelta(seconds=5)
    return runs, errors


def test_a_trading_day_runs_75_intraday_scans_and_one_eod(monkeypatch):
    runs, errors = _sim_day(monkeypatch)
    intra = [t for k, t in runs if k == "intraday"]
    assert len(intra) == 75 and intra[0] == "09:20" and intra[-1] == "15:30" and len(set(intra)) == 75
    assert [t for k, t in runs if k == "eod"] == ["16:15"] and not errors


def test_a_failed_eod_run_waits_before_trying_again(monkeypatch):
    runs, errors = _sim_day(monkeypatch, eod_fails=2)
    assert len(errors) == 2                                          # not one failure every 5 seconds
    assert [t for k, t in runs if k == "eod"] == ["16:55"]           # 16:15 failed, 16:35 failed, 16:55 worked


def test_a_holiday_runs_no_scans(monkeypatch):
    runs, _ = _sim_day(monkeypatch, start="2026-12-25 08:00", end="2026-12-25 23:59")
    assert runs == []


def test_the_next_day_starts_fresh(monkeypatch):
    runs, _ = _sim_day(monkeypatch, start="2026-12-16 15:00", end="2026-12-17 09:31")
    intra = [t for k, t in runs if k == "intraday"]
    assert intra.count("09:20") == 1 and intra.count("09:30") == 1 and intra.count("15:30") == 1
    assert [t for k, t in runs if k == "eod"] == ["16:15"]


def _eod_flt(monkeypatch):
    flt = [{"id": 8, "name": "x", "title": "Any close", "bias": "bull", "scan": "eod", "universe": "nse_cash",
            "timeframe": "1d", "in_score": True, "enabled": True, "all": [{"field": "d.close", "op": ">", "ref": 0}]}]
    monkeypatch.setattr(SC, "filters", lambda all_=False: flt)


def test_eod_scan_waits_when_todays_closing_prices_are_not_in(monkeypatch):
    _eod_flt(monkeypatch)
    old = pd.DataFrame({"close": [5.0], "rvol": [1.0]}, index=pd.DatetimeIndex(["2026-12-15"]))
    new = pd.DataFrame({"close": [5.0], "rvol": [1.0]}, index=pd.DatetimeIndex(["2026-12-16"]))
    u = {"cash": ["A", "B", "C"], "fno": []}
    stale = {"A": old, "B": old, "C": new}
    with pytest.raises(SC.NotOutYet):
        SC.scan("eod", frames_fn=lambda s, t: {"d": stale[s]}, universe=u, today=dt.date(2026, 12, 16), save=False, need_today=True)
    fresh = {"A": new, "B": new, "C": old}
    with pytest.raises(SC.NotOutYet, match="missing C"):          # 2 of 3 is under the 98% gate, and C is named
        SC.scan("eod", frames_fn=lambda s, t: {"d": fresh[s]}, universe=u, today=dt.date(2026, 12, 16), save=False, need_today=True)
    r = SC.scan("eod", frames_fn=lambda s, t: {"d": new}, universe=u, today=dt.date(2026, 12, 16), save=False, need_today=True)
    assert len(r["hits"]) == 3


def test_a_partial_eod_scan_leaves_out_stocks_without_the_days_candle(monkeypatch):
    """The last try of the evening (need_today off) runs anyway, but a stock still on yesterday's candle is left out
    and named, never scored on yesterday's prices, and the scan is marked partial."""
    monkeypatch.setattr(M, "now_ist", lambda: ist("2026-12-16 21:00"))       # from 22:00 on the note says so: the test failed at night
    _eod_flt(monkeypatch)
    old = pd.DataFrame({"close": [5.0], "rvol": [1.0]}, index=pd.DatetimeIndex(["2026-12-15"]))
    new = pd.DataFrame({"close": [5.0], "rvol": [1.0]}, index=pd.DatetimeIndex(["2026-12-16"]))
    fr = {"A": new, "B": new, "C": old}
    u = {"cash": ["A", "B", "C"], "fno": []}
    r = SC.scan("eod", frames_fn=lambda s, t: {"d": fr[s]}, universe=u, today=dt.date(2026, 12, 16), save=False)
    assert {h["symbol"] for h in r["hits"]} == {"A", "B"} and r["missing"] == ["C"] and r["session"] == "2026-12-16"
    S.init()
    SC.scan("eod", frames_fn=lambda s, t: {"d": fr[s]}, universe=u, today=dt.date(2026, 12, 16))
    last = S.latest_scan("eod", "2026-12-16")
    assert last["missing"] == ["C"] and last["note"].startswith("coverage 2/3 stocks, no data today: 1 of 3")


def test_a_failed_background_scan_shows_why_and_clears_after_a_good_run(monkeypatch):
    calls = {"n": 0}

    def scan(kind, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise SC.NotOutYet("not out yet")
        return {"id": 1}
    monkeypatch.setattr(SC, "scan", scan)
    monkeypatch.setattr(D, "universe", lambda: {"fno": [], "cash": []})
    monkeypatch.setattr(D, "refresh_eod", lambda u, log=print: None)
    monkeypatch.setattr(M, "holidays", lambda: set())
    assert SC.run_quiet("eod", log=lambda *a: None) == {"error": "not out yet"}
    assert SC.ERRORS["eod"] == "not out yet" and not SC.RUNNING["eod"]
    assert SC.run_quiet("eod", log=lambda *a: None) == {"id": 1}
    assert SC.ERRORS["eod"] is None
