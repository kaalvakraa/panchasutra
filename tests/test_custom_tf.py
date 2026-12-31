"""A typed time frame: read, built from smaller candles starting at 09:15 each day, and the same on every path."""
import pandas as pd
import pytest

from lab import charttf as TF
from ps import pine as P
from ps.feed import chartdata as CD


def test_what_can_be_typed():
    got = {t: TF.norm(t) for t in ("7", "7m", "45min", "3h", "2D", "3w", "6M", "1H", "240", "60", "D", "W", "M", "4h")}
    assert got == {"7": "7m", "7m": "7m", "45min": "45m", "3h": "180m", "2D": "2d", "3w": "3wk", "6M": "6mo", "1H": "60m", "240": "4h", "60": "60m",
                   "D": "1d", "W": "1wk", "M": "1mo", "4h": "4h"}
    for bad in ("", "0", "0m", "x", "7y", "2000", "400d", "7.5m", "-3m", "61mo"):
        with pytest.raises(ValueError):
            TF.norm(bad)
    assert [TF.kind(t) for t in ("7m", "3h", "2d", "3wk", "6mo")] == ["intraday", "intraday", "1d", "1wk", "1mo"]
    assert [TF.base(t) for t in ("7m", "45m", "3h", "2d")] == ["1m", "5m", "60m", "1d"]


def frame(index):
    n = len(index)
    return pd.DataFrame({"open": range(n), "high": [v + 1 for v in range(n)], "low": [v - 1 for v in range(n)], "close": range(n), "volume": [10] * n}, index=index)


def test_minute_candles_start_at_0915_every_day_and_keep_every_minute():
    days = [pd.date_range(f"2026-12-{d} 09:15", f"2026-12-{d} 15:29", freq="min", tz="Asia/Kolkata") for d in (28, 29, 30)]
    idx = days[0].append(days[1]).append(days[2])
    out = TF.resample(frame(idx).tz_convert("UTC"), "7m").tz_convert("Asia/Kolkata")
    firsts = out[out.index.time == pd.Timestamp("09:15").time()]
    assert len(firsts) == 3 and out.volume.sum() == len(idx) * 10
    assert [str(t.time()) for t in out.index[:3]] == ["09:15:00", "09:22:00", "09:29:00"]
    assert out.index[53].time() == pd.Timestamp("15:26").time()           # 375 minutes: 53 whole candles and a last one of 4


def test_days_weeks_and_months_are_joined_from_the_start_of_the_year():
    idx = pd.bdate_range("2026-01-01", "2026-12-31", tz="Asia/Kolkata") + pd.Timedelta(hours=9, minutes=15)
    d = frame(idx.tz_convert("UTC"))
    two = TF.resample(d, "2d")
    assert len(two) == (len(idx) + 1) // 2 and two.iloc[0].close == 1
    assert len(TF.resample(d, "6mo")) == 2 and len(TF.resample(d, "3mo")) == 4
    assert TF.resample(d, "2wk").iloc[-1].close == len(idx) - 1


def test_the_chart_builds_them_from_the_stored_candles():
    idx = pd.date_range("2026-12-30 09:15", "2026-12-30 10:15", freq="5min", tz="Asia/Kolkata").tz_convert("UTC")
    assert len(CD._on(frame(idx), "25m")) == 3


def test_a_script_on_a_typed_time_frame_knows_how_long_its_candles_are():
    c = [{"time": 1798602300 + i * 420, "open": 1, "high": 2, "low": 0.5, "close": 1, "volume": 1} for i in range(40)]
    r = P.run('//@version=6\nindicator("x")\nplot(timeframe.isintraday ? timeframe.multiplier : -1)\nplot(timeframe.in_seconds())', c, "7m")
    assert r["ok"] and [p["data"][-1] for p in r["plots"]] == [7, 420]
    r = P.run('//@version=6\nindicator("x")\nplot(timeframe.isdaily ? 1 : 0)', c, "2d")
    assert r["ok"] and r["plots"][0]["data"][-1] == 1
