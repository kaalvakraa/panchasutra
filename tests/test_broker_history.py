import datetime as dt

import pandas as pd
import pytest

from lab import brokers as LB
from ps import brokerdata as BD
from ps import data as D
from sm import market as M


@pytest.fixture(autouse=True)
def fresh_usage():
    BD.USAGE.unlink(missing_ok=True)
    BD._STAMPS.clear()
    yield
    BD.USAGE.unlink(missing_ok=True)


def ist(h, m, day=dt.date(2026, 12, 16)):
    return dt.datetime.combine(day, dt.time(h, m), tzinfo=M.IST)


def candles(start, n, step=300, price=100.0):
    t0 = int(start.timestamp())
    return [[t0 + i * step, price + i, price + i + 1, price + i - 1, price + i + 0.5, 1000 + i] for i in range(n)]


def test_to_frame_makes_ist_ohlcv():
    df = BD.to_frame(candles(ist(9, 15), 3))
    assert list(df.columns) == ["open", "high", "low", "close", "volume"]
    assert str(df.index[0]) == "2026-12-16 09:15:00+05:30" and len(df) == 3
    assert BD.to_frame([]) is None


def test_budget_per_minute_and_per_day():
    t = {"now": 1000.0}
    slept = []
    clock = lambda: t["now"]

    def sleep(s):
        slept.append(s)
        t["now"] += s
    for _ in range(3):
        assert BD._take(3, 10, sleep, clock)
    assert not slept
    assert BD._take(3, 10, sleep, clock)          # fourth in the same minute waits for the first to age out
    assert slept and 59 < slept[0] <= 60.1
    BD._STAMPS.clear()
    for _ in range(6):
        BD._take(100, 10, sleep, clock)
    assert not BD._take(100, 10, sleep, clock)     # 10 a day used up


def test_fill_today_downloads_saves_and_skips_done():
    saved, asked = {}, []

    def history(sym, tf, start, end):
        asked.append((sym, tf, int(start)))
        return candles(ist(9, 15), 12)

    now = ist(10, 17)
    n = BD.fill_today(["AAA", "BBB"], history=history, budget=(100, 100), save=lambda s, tf, df: saved.setdefault(s, df), now=now)
    assert n == 2 and set(saved) == {"AAA", "BBB"}
    assert asked[0] == ("AAA", "5m", int(ist(9, 15).timestamp()))
    assert BD.fill_today(["AAA", "BBB", "CCC"], history=history, budget=(100, 100), save=lambda *a: None, now=now) == 1   # only CCC
    assert BD.filled_today() == {"AAA", "BBB", "CCC"}


def test_fill_today_stops_when_allowance_is_spent():
    n = BD.fill_today([f"S{i}" for i in range(5)], history=lambda *a: candles(ist(9, 15), 2), budget=(100, 3),
                      save=lambda *a: None, now=ist(11, 0))
    assert n == 3 and "allowance" in BD.STATE["error"]


def test_nothing_before_the_open():
    assert BD.fill_today(["AAA"], history=lambda *a: [], budget=(10, 10), save=lambda *a: None, now=ist(9, 10)) == 0


def test_live_candles_take_over_after_the_broker_filled_morning(monkeypatch):
    stored = BD.to_frame(candles(ist(9, 15), 14, price=100))           # broker candles 09:15 .. 10:20
    monkeypatch.setattr(D, "_load", lambda sym, tf: stored)
    idx = pd.date_range(ist(10, 2), ist(10, 31), freq="1min")          # live since 10:02
    live = pd.DataFrame({"open": 200.0, "high": 201.0, "low": 199.0, "close": 200.5, "volume": 10.0}, index=idx)
    m5 = D.intraday_5m("AAA", live)
    assert m5.loc[ist(10, 0), "close"] < 150                            # 10:00 slot from the broker, not the partial live one
    assert m5.loc[ist(10, 5), "close"] == 200.5                         # live from the first full slot
    assert m5.index.is_unique and m5.index[0] == ist(9, 15) and m5.index[-1] == ist(10, 30)


def test_without_broker_fill_live_follows_yahoo_history(monkeypatch):
    yday = BD.to_frame(candles(ist(9, 15, dt.date(2026, 12, 15)), 75))
    monkeypatch.setattr(D, "_load", lambda sym, tf: yday)
    idx = pd.date_range(ist(10, 2), ist(10, 10), freq="1min")
    live = pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1.0}, index=idx)
    m5 = D.intraday_5m("AAA", live)
    assert m5.index[len(yday)] == ist(10, 0)                            # partial first slot kept when nothing better


def test_fyers_history_request_and_answers(monkeypatch):
    seen = {}

    def fake_call(who, url, headers=None, **k):
        seen["url"], seen["h"] = url, headers
        return {"s": "ok", "candles": candles(ist(9, 15), 2)}
    monkeypatch.setattr(LB, "call", fake_call)
    f = LB.ALL["fyers"]
    out = f.history({"api_key": "APP-100", "api_secret": "x"}, {"token": "TOK"}, "NSE:SBIN-EQ", "5m", 1, 2)
    assert len(out) == 2
    assert seen["url"].startswith("https://api-t1.fyers.in/data/history?") and "resolution=5" in seen["url"] and "symbol=NSE%3ASBIN-EQ" in seen["url"]
    assert seen["h"]["Authorization"] == "APP-100:TOK"
    monkeypatch.setattr(LB, "call", lambda *a, **k: {"s": "no_data"})
    assert f.history({"api_key": "A"}, {"token": "T"}, "NSE:X-EQ", "1d", 1, 2) == []
    monkeypatch.setattr(LB, "call", lambda *a, **k: {"s": "error", "code": -429, "message": "limit"})
    with pytest.raises(ValueError, match="slow down"):
        f.history({"api_key": "A"}, {"token": "T"}, "NSE:X-EQ", "1d", 1, 2)


def test_fyers_budget_follows_plan():
    f = LB.ALL["fyers"]
    f.prime = False
    assert f.history_budget() == (25, 400)
    f.prime = True
    assert f.history_budget()[0] > 100
    f.prime = None
    assert not f.deep_history() if f.prime is False else True
    for bid in ("kotak", "paytm"):               # no history download in their APIs
        assert LB.ALL[bid].history_budget() == (0, 0) and not LB.ALL[bid].history_tfs
