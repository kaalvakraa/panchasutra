"""Company figures in screeners, and scripts that name another country's time zone."""
import time

import pytest

from ps import chartexpr as X
from ps import data as D
from ps import engine as E
from ps import fundamentals as FU
from ps import indicators as I
from ps import pine as P
from ps import userfilters as UF

from helpers import walk


@pytest.fixture
def figures(tmp_path, monkeypatch):
    monkeypatch.setattr(D, "DIR", tmp_path)
    monkeypatch.setattr(FU, "_MEM", {})
    day = __import__("datetime").date
    quarters = [{"date": day.fromordinal(day(2025, 3, 31).toordinal() + 91 * i).isoformat(), "income": 100.0 + 10 * i, "profit": 10.0 + i, "pbt": 12.0 + i, "eps": 1.0 + i}
                for i in range(8)]
    df = I.build(walk(60, seed=1), False)
    df_close = df.close.iloc[-1]
    FU._MEM["AAA"] = {"fetched": time.time(), "shares": 1e8, "float_shares": 5e7, "pe": 99, "sector_pe": 20, "delivery": 45.0, "price": float(df_close), "quarters": quarters}
    df.attrs["sym"] = "AAA"
    return {"d": df}


def value(frames, text):
    r = X.check(frames, f"{text} > -1000000000")
    return r["values"].get("lhs") if r["ok"] is not None else None


def test_figures_are_worked_out_from_nses_quarters(figures):
    close = float(figures["d"].close.iloc[-1])
    assert value(figures, "latest market cap") == round(1e8 * close / 1e7, 2)
    assert value(figures, "latest eps") == 5 + 6 + 7 + 8 and value(figures, "latest pe ratio") == 99
    assert value(figures, "quarterly net profit after tax") == 17 and value(figures, "1 quarter ago net profit") == 16
    assert value(figures, "latest net sales") == 140 + 150 + 160 + 170 and value(figures, "1 year ago net sales") == 100 + 110 + 120 + 130
    assert value(figures, "1 year ago quarterly net profit") == 13 and value(figures, "1 year ago market cap") is None
    assert value(figures, "latest sales growth") == round((620 / 460 - 1) * 100, 2)
    FU._MEM["AAA"]["quarters"] = FU._MEM["AAA"]["quarters"][1:]           # seven quarters: three pairs
    assert value(figures, "latest sales growth") == round((480 / 360 - 1) * 100, 2)
    assert value(figures, "latest industry pe") == 20 and value(figures, "latest delivery percentage") == 45


@pytest.mark.parametrize("name,want", [("quarterly net profit/reported profit after tax", 17), ("quarterly gross sales", 170),
                                        ("yearly eps after extraordinary items basic", 26), ("ttm eps", 26)])
def test_chartinks_own_names(figures, name, want):
    assert value(figures, name) == want


def test_a_screener_of_company_figures_is_read_and_checked(figures, monkeypatch):
    d = UF.from_chartink("( {cash} ( latest market cap > 1 and quarterly net profit after tax > 1 year ago quarterly net profit after tax and latest close > 1 ) )", "T")
    assert E.company_figures(d) and E.evaluate(figures, d)["match"]
    assert not E.company_figures(UF.from_chartink("latest close > 1", "T"))


def test_a_stock_without_figures_never_matches(figures):
    figures["d"].attrs["sym"] = "ZZZ"
    assert value(figures, "latest market cap") is None


@pytest.mark.parametrize("text", ["latest debt to equity < 1", "latest return on equity > 10", "latest promoter holding > 50", "latest price to book < 1"])
def test_what_nse_does_not_give_is_said(text):
    with pytest.raises(ValueError, match="does not give"):
        UF.from_chartink(text, "T")


def test_fetching_stops_when_nse_does_not_answer(tmp_path, monkeypatch):
    monkeypatch.setattr(D, "DIR", tmp_path)
    monkeypatch.setattr(FU, "_MEM", {})
    monkeypatch.setattr(FU, "PAUSE", 0)
    asked = []

    def down(s):
        asked.append(s)
        raise OSError("no internet")
    assert FU.prefetch([f"S{i}" for i in range(50)], log=lambda m: None, fetch_fn=down) == 0 and len(asked) == 8


# five-minute candles of one NSE day
DAY = [{"time": 1798602300 + i * 300, "open": 10, "high": 11, "low": 9, "close": 10, "volume": 1} for i in range(75)]
AUTO, WRITTEN = {"__tz": "Automatic"}, {"__tz": "As written"}
SRC = '//@version=6\nindicator("x")\nplot(na(time(timeframe.period, "0930-1600", "America/New_York")) ? 0 : 1)\nplot(na(time(timeframe.period, "0915-0930", "Asia/Kolkata")) ? 0 : 1)'


def test_by_default_every_zone_a_script_names_is_read_as_india():
    r = P.run(SRC, DAY, "5m")
    assert r["ok"] and sum(r["plots"][0]["data"]) == 72 and sum(r["plots"][1]["data"]) == 3 and not r["warnings"]      # 09:30 to 16:00 India
    row = next(q for q in r["inputs"] if q["key"] == "__tz")
    assert row["options"] == ["Indian market time", "Automatic", "As written"] and row["value"] == "Indian market time"
    assert sum(P.run(SRC, DAY, "5m", inputs=WRITTEN)["plots"][0]["data"]) == 0          # New York's 09:30 is never an NSE candle
    auto = P.run(SRC, DAY, "5m", inputs=AUTO)
    assert sum(auto["plots"][0]["data"]) == 72 and any("read as Indian time" in w for w in auto["warnings"])
    assert P.run('//@version=6\nindicator("x")\nplot(close)', DAY, "5m")["inputs"] == []


def test_several_zones_are_all_read_as_india_and_the_script_runs():
    src = ('//@version=6\nindicator("x")\nplot(hour(time, "America/New_York"))\nplot(hour(time, "Europe/London"))\nplot(hour(time, "Asia/Tokyo"))\n'
           'plot(na(time(timeframe.period, "0800-1700", "Europe/London")) ? 0 : 1)')
    r = P.run(src, DAY, "5m")
    assert r["ok"] and not r["warnings"]
    assert [p["data"][0] for p in r["plots"][:3]] == [9, 9, 9] and [p["data"][-1] for p in r["plots"][:3]] == [15, 15, 15] and sum(r["plots"][3]["data"]) == 75
    written = P.run(src, DAY, "5m", inputs=WRITTEN)
    assert [p["data"][0] for p in written["plots"][:3]] == [22, 3, 12]                   # each in its own clock


def test_a_foreign_session_that_does_meet_nse_hours_is_left_as_written_in_automatic():
    r = P.run('//@version=6\nindicator("x")\nplot(na(time(timeframe.period, "0800-1700", "Europe/London")) ? 0 : 1)', DAY, "5m", inputs=AUTO)
    assert r["ok"] and not r["warnings"] and 0 < sum(r["plots"][0]["data"]) < 75          # London opens at 13:30 India


def test_an_instant_converted_to_a_zone_is_not_moved():
    r = P.run('//@version=6\nindicator("x")\nplot(hour(timestamp("2026-01-15 12:00 +0000"), "America/New_York"))', DAY, "5m")
    assert r["ok"] and r["plots"][0]["data"][-1] == 7


def test_a_zone_the_script_means_as_market_hours_is_read_as_india_everywhere():
    """time() with a New York session, and hour() and dayofweek() in that zone, all read Indian time."""
    src = ('//@version=6\nindicator("x")\ninS = not na(time(timeframe.period, "0930-1600", "America/New_York"))\n'
           'plot(inS ? 1 : 0)\nplot(hour(time, "America/New_York"))\nplot(dayofweek(time, "America/New_York"))')
    for inputs in (None, AUTO):
        r = P.run(src, DAY, "5m", inputs=inputs)
        assert r["ok"] and sum(r["plots"][0]["data"]) == 72 and r["plots"][1]["data"][0] == 9 and r["plots"][1]["data"][-1] == 15
    asw = P.run(src, DAY, "5m", inputs=WRITTEN)
    assert sum(asw["plots"][0]["data"]) == 0 and asw["plots"][1]["data"][0] != 9 and not asw["warnings"]


def test_a_script_reading_only_a_foreign_clock_works_by_default_and_is_warned_in_automatic():
    src = '//@version=6\nindicator("x")\nplot(hour(time, "America/New_York") == 9 ? 1 : 0)'
    r = P.run(src, DAY, "5m")
    assert r["ok"] and sum(r["plots"][0]["data"]) == 9 and not r["warnings"]               # 09:15 to 09:55 is the hour 9
    auto = P.run(src, DAY, "5m", inputs=AUTO)
    assert sum(auto["plots"][0]["data"]) == 0 and any("America/New_York" in w and "Indian market time" in w for w in auto["warnings"])


def test_figures_with_a_missing_quarter_or_no_history_are_not_guessed(figures):
    q = FU._MEM["AAA"]["quarters"]
    assert value(figures, "latest net sales") == 140 + 150 + 160 + 170
    del q[5]                                           # NSE lacks a quarter: no sum that would cross the gap
    assert value(figures, "latest net sales") is None and value(figures, "quarterly net sales") == 170
    assert value(figures, "2 quarter ago net sales") is None
    assert value(figures, "1 day ago market cap") is None and value(figures, "weekly market cap") is None

def test_the_figures_of_a_stock_in_an_hourly_screener_use_its_own_latest_close(tmp_path, monkeypatch):
    monkeypatch.setattr(D, "DIR", tmp_path)
    monkeypatch.setattr(FU, "_MEM", {"AAA": {"fetched": time.time(), "shares": 1e8, "price": 50.0, "pe": 10.0, "quarters": []}})
    h = I.build(walk(60, seed=2, freq="60min", intraday=True), True)
    h.attrs["sym"] = "AAA"
    got = X.check({"h1": h}, "[0] 1 hour market cap > -1")["values"]["lhs"]
    assert got == round(1e8 * float(h.close.iloc[-1]) / 1e7, 2)

def test_preview_says_what_sales_means(figures, monkeypatch):
    monkeypatch.setattr(D, "universe", lambda *a, **k: {"fno": ["AAA"], "cash": ["AAA"], "all": ["AAA"]})
    monkeypatch.setattr(D, "frames", lambda *a, **k: figures)
    d = UF.from_chartink("quarterly net sales > 1", "T")
    r = UF.preview(d, symbols=["AAA"], frames_fn=lambda s, t: figures)
    assert r["count"] == 1
    r2 = UF.preview(UF.from_chartink("quarterly net sales > 1", "T"), symbols=["AAA"])
    assert "total income" in (r2["note"] or "")
