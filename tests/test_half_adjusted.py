"""A split that Yahoo put into only a part of the daily history (TRENT, 2026) is put right with NSE's own files."""
import datetime as dt

import numpy as np
import pandas as pd
import pytest

from lab import bars as B
from ps import adjust as ADJ
from ps import nse2000 as N


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(B, "path", lambda s, tf: tmp_path / tf / f"{s}.pkl")
    monkeypatch.setattr(ADJ, "PATH", tmp_path / "adjustments.json")
    (tmp_path / "1d").mkdir()
    days = [d.date() for d in pd.bdate_range("2025-12-01", periods=30)]
    nse = {}

    def stock(sym, stored, raw):
        i = pd.DatetimeIndex([pd.Timestamp(d) + pd.Timedelta(hours=9, minutes=15) for d in days]).tz_localize("Asia/Kolkata")
        x = np.asarray(stored, float)
        B.write(pd.DataFrame({"open": x, "high": x * 1.01, "low": x * .99, "close": x, "volume": 1000.0}, index=i), B.path(sym, "1d"))
        nse[sym] = raw

    def read(day):
        k = days.index(day)
        return {"sym": np.array(list(nse)), "series": np.array(["EQ"] * len(nse)), "close": np.array([v[k] for v in nse.values()], float)}
    monkeypatch.setattr(N, "have", lambda: list(days))
    monkeypatch.setattr(N, "_read_day", read)
    return stock


def closes(sym):
    return B.read(B.path(sym, "1d"))["close"].round(4).tolist()


def test_only_the_days_yahoo_forgot_are_rescaled_and_only_once(world):
    world("HALF", [4200] * 20 + [2800] * 10, [4200] * 30)          # NSE: no jump; the split came months later
    assert ADJ.half_adjusted(log=lambda *_: None) == ["HALF"]
    assert closes("HALF") == [2800] * 30
    assert B.read(B.path("HALF", "1d"))["volume"].iloc[0] == pytest.approx(1500)
    assert ADJ.half_adjusted(log=lambda *_: None) == [] and closes("HALF") == [2800] * 30


def test_real_moves_are_left_alone(world):
    world("DEMERGER", [700] * 20 + [350] * 10, [700] * 20 + [350] * 10)     # NSE's price halved too
    world("FINE", [100] * 30, [200] * 20 + [100] * 10)                      # a split that is right in the stored candles
    world("ODD", [100] * 20 + [57] * 10, [100] * 30)                        # no split has this ratio: not guessed at
    was = {s: closes(s) for s in ("DEMERGER", "FINE", "ODD")}
    assert ADJ.half_adjusted(log=lambda *_: None) == []
    assert was == {s: closes(s) for s in was}


def test_without_nse_files_nothing_is_touched(world, monkeypatch):
    world("HALF", [4200] * 20 + [2800] * 10, [4200] * 30)
    monkeypatch.setattr(N, "have", lambda: [dt.date(2025, 12, 1)])
    assert ADJ.half_adjusted(log=lambda *_: None) == [] and closes("HALF")[0] == 4200
