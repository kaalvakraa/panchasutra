"""The signal ledger: one row per signal, never edited; outcomes played out on the stored bars; the scorecard."""
import datetime as dt
import sqlite3

import pandas as pd
import pytest

from ps import ledger as L
from ps import score as SCORE
from sm import market as M

F_BULL = {"id": 4, "title": "Intraday bullish breakout", "bias": "bull", "timeframe": "15m", "scan": "eod", "all": [{"field": "d.close"}]}
F_BEAR = {"id": 23, "title": "Weak RSI", "bias": "bear", "timeframe": "1d", "scan": "eod", "all": [{"field": "d.rsi14"}]}
PLAN_BUY = {"entry": 101.0, "stop": 99.0, "target1": 104.0, "qty": 50}
PLAN_SELL = {"entry": 99.0, "stop": 101.0, "target1": 96.0, "qty": 50}


def daily(rows, start="2026-12-14"):
    idx = pd.DatetimeIndex([pd.Timestamp(start) + pd.offsets.BDay(i) for i in range(len(rows))]).tz_localize(M.IST)
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=idx)


@pytest.fixture
def ledger(monkeypatch, tmp_path):
    monkeypatch.setattr(L, "DB", tmp_path / "ledger.db")
    L.close()
    bars = {}
    monkeypatch.setattr(L, "_bars", lambda sym, tf: bars.get((sym, tf)))
    monkeypatch.setattr(L, "_isin_of", lambda: {"AAA": "INE000A01011"})
    yield bars
    L.close()


def hit(sym, fid, close=100.0, **det):
    return {"symbol": sym, "filter_id": fid, "bias": "bull", "details": {"close": close, "conditions": [], **det}}


def plans(p):
    return lambda sym, kind, bias, s: dict(p)


def test_one_signal_per_filter_stock_and_day_and_it_cannot_be_edited(ledger):
    n = L.record("eod", [hit("AAA", 4, verified="official")], [F_BULL], "2026-12-14", plan_fn=plans(PLAN_BUY))
    again = L.record("eod", [hit("AAA", 4)], [F_BULL], "2026-12-14", plan_fn=plans(PLAN_BUY))
    assert (n, again) == (1, 0)
    s = L.signals()[0]
    assert s["isin"] == "INE000A01011" and s["family"] == "breakout" and s["direction"] == "long"
    assert s["entry"] == 101.0 and s["quality"] == {"verified": "official"} and s["filter_version"] == L.version(F_BULL)
    c = L._conn()
    with pytest.raises(sqlite3.DatabaseError):
        c.execute("UPDATE signal SET entry=1")
    with pytest.raises(sqlite3.DatabaseError):
        c.execute("DELETE FROM signal")


def test_a_changed_filter_gets_a_new_version():
    assert L.version(F_BULL) != L.version({**F_BULL, "all": [{"field": "d.open"}]})
    assert L.version(F_BULL) == L.version({**F_BULL, "title": "renamed"})


def test_play_stop_first_gaps_and_entries():
    b = daily([[100, 100.5, 99.5, 100]])                       # never reaches the entry
    assert L.play("long", 101, 99, 104, b)[0] is None
    b = daily([[100, 102, 98, 101], [101, 105, 100, 104]])     # fills and touches the stop on one bar: stop first
    assert L.play("long", 101, 99, 104, b)[:2] == ("stop", 99)
    b = daily([[100, 102, 100, 101.5], [97, 98, 96, 97]])      # opens under the stop: out at the open
    assert L.play("long", 101, 99, 104, b)[:2] == ("gap stop", 97)
    b = daily([[100, 102, 100, 101.5], [101, 104.5, 100.5, 104]])
    assert L.play("long", 101, 99, 104, b)[:2] == ("target", 104)
    b = daily([[100, 102, 100, 101.5], [106, 107, 105, 106]])  # opens past the target: out at the open, as a fill would be
    assert L.play("long", 101, 99, 104, b)[:2] == ("target", 106)
    b = daily([[100, 100, 98, 98.5], [98, 98.2, 95.5, 96]])
    assert L.play("short", 99, 101, 96, b)[:2] == ("target", 96)
    b = daily([[100, 102, 100, 101.5], [101.5, 102, 101, 101.8]])
    assert L.play("long", 101, 99, 104, b)[:2] == ("time", 101.8)


def test_outcomes_after_charges_and_the_scorecard(ledger, monkeypatch):
    monkeypatch.setattr(M, "now_ist", lambda: dt.datetime(2026, 12, 23, 20, 0, tzinfo=M.IST))
    L.record("eod", [hit("AAA", 4)], [F_BULL], "2026-12-14", plan_fn=plans(PLAN_BUY))
    L.record("eod", [hit("BBB", 4)], [F_BULL], "2026-12-14", plan_fn=plans(PLAN_BUY))
    L.record("eod", [{**hit("CCC", 23), "bias": "bear"}], [F_BEAR], "2026-12-14", plan_fn=plans(PLAN_SELL))
    # AAA reaches its target on day 2; BBB hits its stop on day 1; CCC never starts
    ledger[("AAA", "1d")] = daily([[100, 100, 99, 100], [100, 101.5, 100, 101.2], [101.2, 104.5, 101, 104], [104, 105, 103, 104.5],
                                   [104, 104, 103, 103.5], [103.5, 104, 103, 103.8]])
    ledger[("BBB", "1d")] = daily([[100, 100, 99, 100], [100, 101.5, 98.5, 99], [99, 99, 97, 97], [97, 98, 96, 97], [97, 97, 96, 96],
                                   [96, 96, 95, 95]])
    ledger[("CCC", "1d")] = daily([[100, 100, 99, 100]] + [[100, 100.5, 99.5, 100]] * 5)
    added = L.resolve(today=dt.date(2026, 12, 23), now=M.now_ist())
    assert added == 3 * 4
    by = {s["symbol"]: s["outcomes"] for s in L.signals()}
    assert by["AAA"]["plan"]["result"] == "target" and 1.0 < by["AAA"]["plan"]["r"] < 1.5     # 1.5 R less charges (DP fee bites on 50 shares)
    assert by["BBB"]["plan"]["result"] == "stop" and -1.4 < by["BBB"]["plan"]["r"] < -1.0
    assert by["CCC"]["plan"]["result"] == "not started" and by["CCC"]["plan"]["r"] is None
    assert by["AAA"]["1d"]["ret_pct"] == 1.2 and by["AAA"]["3d"]["best_pct"] == 5.0
    assert by["CCC"]["5d"]["ret_pct"] == 0.0
    assert L.resolve(today=dt.date(2026, 12, 23), now=M.now_ist()) == 0                       # nothing twice
    with pytest.raises(sqlite3.DatabaseError):
        L._conn().execute("DELETE FROM outcome")
    monkeypatch.setattr("ps.scanner.filters", lambda all_=False: [F_BULL, F_BEAR])
    sc = L.scorecard()
    f4 = sc["filters"]["4"]
    assert (f4["signals"], f4["resolved"], f4["started"], f4["win_rate"]) == (2, 2, 2, 50)
    assert f4["avg_r"] == f4["expectancy"]
    assert sc["filters"]["23"]["started"] == 0 and sc["filters"]["23"]["win_rate"] is None
    fam = sc["families"]["breakout"]
    assert fam["label"] == SCORE.family_label("breakout") and fam["enough"] is False
    assert abs(fam["weight"]) < abs(fam["avg_r"])                                             # shrunk toward no edge
    assert SCORE.WEIGHTS == {}                                                                # shown, not used


def test_an_unfinished_plan_waits_for_more_days(ledger):
    L.record("eod", [hit("AAA", 4)], [F_BULL], "2026-12-14", plan_fn=plans(PLAN_BUY))
    ledger[("AAA", "1d")] = daily([[100, 100, 99, 100], [100, 101.5, 100, 101.2]])          # started, not finished
    L.resolve(today=dt.date(2026, 12, 15), now=dt.datetime(2026, 12, 15, 20, 0, tzinfo=M.IST))
    o = L.signals()[0]["outcomes"]
    assert "plan" not in o and "1d" in o and "3d" not in o


def test_an_intraday_plan_squares_off_and_waits_for_the_session_to_end(ledger):
    L.record("intraday", [hit("AAA", 4, bar_close="2026-12-16 10:00:00+05:30")], [F_BULL], "2026-12-16", plan_fn=plans(PLAN_BUY))
    idx = pd.date_range("2026-12-16 10:00", "2026-12-16 15:25", freq="5min", tz=M.IST)
    m5 = pd.DataFrame({"open": 100.0, "high": 100.5, "low": 99.8, "close": 100.2}, index=idx)
    m5.loc[idx[3], ["high", "close"]] = [101.4, 101.3]           # fills at 101 at 10:15, never hits stop or target
    m5.loc[idx[-1], ["high", "close"]] = [110.0, 109.0]          # after 15:20: does not count
    ledger[("AAA", "5m")] = m5
    assert L.resolve(today=dt.date(2026, 12, 16), now=dt.datetime(2026, 12, 16, 14, 0, tzinfo=M.IST)) == 0
    L.resolve(today=dt.date(2026, 12, 16), now=dt.datetime(2026, 12, 16, 16, 0, tzinfo=M.IST))
    p = L.signals()[0]["outcomes"]["plan"]
    assert p["result"] == "time" and p["exit_price"] == 100.2 and "15:20" in p["exit_time"]
