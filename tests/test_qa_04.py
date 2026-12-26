"""Faults the QA round of the targets, trails and NSE cash 2000 features found."""
import datetime as dt

import pandas as pd
import pytest

from lab import bars, prices as AN
from ps import nse2000 as N
from ps import paper as P
from ps import plan as PLAN
from sm import market as M
from tests.test_paper_fills import DAY, book  # noqa: F401


def buy(book, **k):
    book["AAA"] = {"ltp": 100.0, "high": 100.0, "low": 100.0, "open": 100.0}
    t = P._find(P.place({"symbol": "AAA", "side": "buy", "qty": 10, "product": "delivery", "stop": 95, **k})["id"])
    return t


def test_a_stop_raised_yesterday_is_in_the_market_today(book, monkeypatch):
    t = buy(book, targets=[110, 130], trail="off")
    book["AAA"] = {"ltp": 99.0, "high": 111.0, "low": 99.0, "open": 100.0}
    P.step(DAY)                                                      # target 1, then the price fell under the raised stop
    raised = t["stop"]
    assert raised >= 100 and t["trail_from"]["past"]
    P._MARK.clear()
    nxt = DAY + dt.timedelta(days=1)
    t["fill_time"] = "2026-12-16 10:00:00"                               # the journal's clock is the real one
    t["checked"] = {"day": DAY.date().isoformat(), "hm": "15:29", "ltp": 99.0, "low": 99.0, "high": 111.0}
    monkeypatch.setattr(M, "now_ist", lambda: nxt)
    q = {"ltp": 97.0, "high": 105.5, "low": 97.0, "open": 105.0, "t": nxt.timestamp(), "src": "live", "prev": None}
    for f in ("quote", "broker_quote"):
        monkeypatch.setattr(P, f, lambda sym, fetch=False: dict(q))
    P.step(nxt)
    assert t["status"] == "closed" and t["parts"][-1]["price"] == raised              # not 97: the day opened above the stop


@pytest.fixture
def files_only(monkeypatch):
    """A stock only NSE's daily files have."""
    ix = pd.date_range(end="2026-12-15", periods=60, freq="B", tz=M.IST)
    f = pd.DataFrame({"open": 100.0, "high": 104.0, "low": 98.0, "close": 100.0, "volume": 1e5}, index=ix)
    monkeypatch.setattr(N, "frame", lambda s: f if s == "AAA" else None)
    PLAN._CACHE.clear(); P._CANDLES.clear()
    yield f
    PLAN._CACHE.clear(); P._CANDLES.clear()


def test_trails_read_the_daily_files(book, files_only):
    t = buy(book, trail={"mode": "atr", "value": 3, "start": "now"})
    assert t["atr"] == pytest.approx(6.0) and P._days_of("AAA")[1] is False


def test_a_trail_without_candles_is_refused_not_made_up(book, monkeypatch):
    monkeypatch.setattr(N, "frame", lambda s: None)
    PLAN._CACHE.clear()
    for mode in ("atr", "candle"):
        with pytest.raises(ValueError, match="no daily candles of AAA"):
            buy(book, trail={"mode": mode})
    P.set_settings({"trail_delivery": {"mode": "atr"}})
    assert P._cfg(buy(book))["mode"] == "smart"
    t = buy(book, trail={"mode": "percent", "value": 5})
    with pytest.raises(ValueError, match="no daily candles"):
        P.modify({"id": t["id"], "trail": {"mode": "candle", "value": 2}})


def test_a_closed_day_compares_the_stop_with_the_last_price(book, monkeypatch):
    t = buy(book)
    monkeypatch.setattr(M, "market_status", lambda now=None: "closed")
    book["AAA"] = {"ltp": 120.0, "high": 120.0, "low": 100.0, "open": 100.0}
    P.modify({"id": t["id"], "stop": 110})
    assert t["stop"] == 110


def test_the_day_change_is_one_days_move(monkeypatch):
    AN._BASES.clear()
    monkeypatch.setattr(M, "holidays", lambda: {"2026-12-25"})
    d = pd.DataFrame({"close": [88, 90.0]}, index=pd.DatetimeIndex(["2026-12-16", "2026-12-17"]).tz_localize(M.IST))
    monkeypatch.setattr(bars, "load", lambda s, tf: d)
    sunday = dt.datetime(2026, 12, 27, 0, 24, tzinfo=M.IST)
    assert AN.day_base("ABC", 102.0, 102.0, sunday) is None                      # 90 is a week old
    AN._BASES.clear()
    hol = pd.DataFrame({"close": [90.0, 100.0]}, index=pd.DatetimeIndex(["2026-12-24", "2026-12-28"]).tz_localize(M.IST))
    monkeypatch.setattr(bars, "load", lambda s, tf: hol)
    assert AN.day_base("ABC", 100.0, 100.0, dt.datetime(2026, 12, 28, 23, 0, tzinfo=M.IST)) == 90.0    # over a holiday and a weekend
    AN._BASES.clear()


def test_a_target_without_a_whole_share_still_counts_for_the_stop(book):
    t = buy(book, qty=1, targets=[{"price": 110, "percent": 50}], trail={"mode": "rupees", "value": 5, "start": "t1"})
    assert t["targets"][0]["qty"] == 0
    book["AAA"] = {"ltp": 111.0, "high": 111.0, "low": 100.0, "open": 100.0}
    P.step(DAY)
    assert t["status"] == "open" and not t["parts"] and t["targets"][0]["done"] and t["stop"] == 106
