"""25 December 2026: the review of the last fixes, which nobody had checked yet. One test for each thing it found."""
import pandas as pd

from lab import bars as B
from lab import prices as AN
from ps import adjust as ADJ
from ps import data as D
from ps import live as LIVE

from test_plan_whole_candle import DAY, app  # noqa: F401  (fixtures)
from test_senior_review import clock, daily, day5, ist  # noqa: F401


def test_the_opening_price_of_the_pre_open_session_is_kept(clock):      # noqa: F811
    """NSE sets the day's open at about 09:08. A stream that sends only what changed (Shoonya, Flattrade) says it once."""
    clock("2026-12-23 08:45")
    AN._store("ABC", {"ltp": 105.0, "open": 101.0, "high": 106.0, "low": 100.0, "vol": 9e5, "prev": 104.0}, "stream", "shoonya")      # yesterday's
    clock("2026-12-23 09:08:10")
    AN._store("ABC", {"open": 108.0, "ltp": 108.0}, "stream", "shoonya")
    k = AN.HUB["ABC"]
    assert k["open"] == 108.0 and not k.get("high") and not k.get("low")          # yesterday's range is gone with it
    clock("2026-12-23 09:15:02")
    AN._store("ABC", {"ltp": 109.0}, "stream", "shoonya")
    assert AN.HUB["ABC"]["open"] == 108.0 and AN.HUB["ABC"]["prev"] == 104.0


def test_a_price_alone_in_the_pre_open_does_not_make_yesterdays_open_todays(clock):      # noqa: F811
    clock("2026-12-23 08:45")
    AN._store("ABC", {"ltp": 105.0, "open": 101.0, "high": 106.0, "low": 100.0}, "poll", "kotak")
    clock("2026-12-23 09:10")
    AN._store("ABC", {"ltp": 105.5}, "poll", "kotak")
    clock("2026-12-23 09:15:03")
    AN._store("ABC", {"ltp": 106.0}, "poll", "kotak")
    assert not any(AN.HUB["ABC"].get(a) for a in ("open", "high", "low"))


def test_a_candle_after_a_restart_in_its_middle_is_not_a_signal_bar(app):      # noqa: F811
    """Closed at 11:00 and opened again at 13:07: the day's first live minute is 09:15, and the 13:00 candle is still half seen."""
    app.store([], "09:10")
    app.live([(f"{h:02d}:{m:02d}", 153, 153.2, 152.8, 153) for h in (9, 10) for m in range(60) if (h, m) >= (9, 15)]
             + [(f"13:{m:02d}", 150, 150.1, 149.9, 150) for m in range(7, 17)], "13:17")
    app.clock("13:17:10")
    assert app.plan()["bar"] != DAY + "13:00"


def test_closed_and_opened_again_inside_one_candle(app):      # noqa: F811
    """13:00 to 13:02 and 13:10 to 13:15: eight minutes of its high and low are missing."""
    app.store([], "09:10")
    app.live([(f"{h}:{m:02d}", 150, 150.1, 149.9, 150) for h, m in [(12, x) for x in range(40, 60)] + [(13, x) for x in (0, 1, *range(10, 17))]], "13:17")
    app.clock("13:17:10")
    assert app.plan()["bar"] == DAY + "12:45"


def test_a_quiet_stock_does_not_lose_its_candle(app):      # noqa: F811
    """Not traded for a quarter of an hour, with the app open all along: the others' prices came."""
    app.store([], "09:10")
    app.live([(f"{h}:{m:02d}", 150, 150.1, 149.9, 150) for h, m in ((12, 50), (13, 21), (13, 24), (13, 28), (13, 30))], "13:31")
    LIVE.BARS["BUSY"] = {int(ist(DAY + "12:30").timestamp()) + 60 * i: [9, 9, 9, 9, 1.0] for i in range(61)}
    app.clock("13:31:10")
    assert app.plan()["bar"] == DAY + "13:15"


def test_a_false_split_record_does_not_spoil_a_fresh_download(clock):      # noqa: F811
    """Rows an earlier version recorded by mistake are put right by downloading the history again: that must win."""
    clock("2026-12-24 18:00")
    B.save("ABC", "1d", daily("2026-12-24", 60, 100.0))                 # rescaled by mistake; the true price is 1000
    ADJ.record("ABC", "2026-12-23", 0.1, "yahoo 1d", ["1d"])
    rows = ADJ._read()
    rows[0]["rule"] = 1
    ADJ.PATH.write_text(pd.Series(rows).to_json(orient="values"))
    ADJ.save("ABC", "1d", daily("2026-12-24", 60, 1000.0))
    assert D._load("ABC", "1d")["close"].round(2).eq(1000.0).all()


def test_an_old_split_record_is_not_used_for_ever(clock):      # noqa: F811
    clock("2026-12-24 18:00")
    B.save("ABC", "1d", daily("2026-06-30", 60, 100.0))
    ADJ.record("ABC", "2026-06-15", 0.1, "yahoo 1d", ["1d"])
    new = daily("2026-06-30", 60, 1000.0)
    assert ADJ.on_scale("ABC", D._load("ABC", "1d"), new)["close"].eq(1000.0).all()


def test_a_stock_cut_off_in_its_first_download_is_finished(monkeypatch, tmp_path):
    monkeypatch.setattr(B, "ROOT", tmp_path)
    B.save("DONE", "1d", daily("2026-12-24", 5))
    B.save("DONE", "60m", day5("2026-12-24"))
    B.save("DONE", "5m", day5("2026-12-24"))
    B.save("HALF", "1d", daily("2026-12-24", 5))                       # the app was closed between its daily and its hourly candles
    asked = []
    monkeypatch.setattr(D, "fetch_many", lambda syms, jobs, **k: asked.extend(syms))
    D.bootstrap({"cash": ["DONE", "HALF", "NONE"], "fno": []}, log=lambda *_: None)
    assert "HALF" in asked and "NONE" in asked and "DONE" not in asked


def test_the_sector_map_blames_the_internet_only_when_nothing_moves():
    from pathlib import Path
    s = (Path(__file__).parent.parent / "web/sector.html").read_text(encoding="utf-8")
    line = next(x for x in s.splitlines() if "Preparing the map" in x)
    assert "performance.now()" not in line and "mapStuck(st.progress)" in line
