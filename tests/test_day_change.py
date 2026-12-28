"""The day's change while no session is on: a broker's previous close has then moved on to the session's own close."""
from datetime import datetime

import pandas as pd
import pytest

from lab import bars, prices as AN
from sm import market as M

FRI = pd.date_range("2026-12-17", periods=6, freq="B", tz=M.IST)              # Thu 17 ... Thu 24


def at(s):
    return datetime.fromisoformat(s).replace(tzinfo=M.IST)


@pytest.fixture(autouse=True)
def stored(monkeypatch):
    AN._BASES.clear()
    monkeypatch.setattr(M, "holidays", lambda: {"2026-12-25"})
    d = pd.DataFrame({"close": [100, 101, 102, 103, 104, 110.0]}, index=FRI)
    monkeypatch.setattr(bars, "load", lambda s, tf: d if s == "ABC" else None)
    yield
    AN._BASES.clear()


@pytest.mark.parametrize("when", ["2026-12-27T00:24:00", "2026-12-25T11:00:00", "2026-12-26T10:00:00", "2026-12-28T08:30:00", "2026-12-24T18:00:00"])
def test_closed_market_keeps_the_last_sessions_change(when):
    assert AN.day_base("ABC", 110.0, 110.0, at(when)) == 104.0             # the broker rolled on
    assert AN.day_base("ABC", 110.0, 104.0, at(when)) == 104.0             # it has not
    assert AN.day_base("ABC", 110.0, 110.02, at(when)) == 104.0


def test_during_the_session_the_broker_is_right():
    assert AN.day_base("ABC", 110.0, 110.0, at("2026-12-28T09:20:00")) == 110.0
    assert AN.day_base("ABC", 111.0, 110.0, at("2026-12-28T12:00:00")) == 110.0


def test_nothing_stored_gives_no_change_not_zero():
    assert AN.day_base("NEW", 50.0, 50.0, at("2026-12-27T00:24:00")) is None
    assert AN.day_base("NEW", 50.0, 48.0, at("2026-12-27T00:24:00")) == 48.0
    assert AN.day_base("NEW", 50.0, None, at("2026-12-27T00:24:00")) is None


def test_split_between_the_stored_candles_and_the_price():
    assert AN.day_base("ABC", 22.0, 22.0, at("2026-12-27T00:24:00")) == 22.0  # 110 stored, 1:5 since: nothing to go by


def test_streamed_prices_carry_it(monkeypatch):
    monkeypatch.setattr(M, "now_ist", lambda: at("2026-12-27T00:24:00"))
    monkeypatch.setitem(AN.HUB, "ABC", {"ltp": 110.0, "prev": 110.0, "seq": 1})
    assert AN.snapshot()["ABC"]["prev"] == 104.0 and AN.HUB["ABC"]["prev"] == 110.0       # split checks still see the broker's own


def test_an_unchanged_stock_shows_zero(monkeypatch):
    d = pd.DataFrame({"close": [104, 104.0]}, index=FRI[-2:])
    monkeypatch.setattr(bars, "load", lambda s, tf: d)
    assert AN.day_base("ABC", 104.0, 104.0, at("2026-12-27T00:24:00")) == 104.0
