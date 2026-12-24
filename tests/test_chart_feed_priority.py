"""24 Dec 2026, live market: with FYERS logged in, every chart opened said "Delayed · Yahoo". The morning's download of
500 stocks kept its half of the minute's requests full, the opened chart waited in the same queue and gave up after six
seconds, and a chart that had opened on Yahoo never asked the broker again. And no list, colour box or question opened
inside the app."""
import re
import threading
import time
from pathlib import Path

import pandas as pd
import pytest

from lab import prices as AN
from lab.brokers import Later
from ps.feed import budget as BG
from ps.feed import chartdata as CD
from ps.feed.hub import HUB

WEB = Path(__file__).parent.parent / "web"
DAY = 86400


class Fyers:
    id, name = "fyers", "FYERS"
    history_tfs = ("1m", "5m", "60m", "1d")
    history_span = {"1m": 100, "5m": 100, "60m": 100, "1d": 366}


@pytest.fixture
def broker(monkeypatch, tmp_path):
    monkeypatch.setattr(CD, "DB", tmp_path / "chart.db")
    for k in ("_LAST", "_GOT", "_FAILED", "_BUSY"):
        monkeypatch.setattr(CD, k, {})
    monkeypatch.setattr(CD, "_FULL", set())
    monkeypatch.setattr(AN, "enabled", lambda: True)
    monkeypatch.setattr(AN, "mode", lambda: "fyers")
    monkeypatch.setattr(AN, "history_broker", lambda: Fyers())
    monkeypatch.setitem(AN.STATUS, "state", "live")
    monkeypatch.setattr(HUB.candles, "current", lambda sym: [])
    return monkeypatch


def yahoo(_y, _t):
    idx = pd.date_range("2026-12-24 03:45", periods=40, freq="5min", tz="UTC")
    return pd.DataFrame({"open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 10}, index=idx), {}


def bars(a, z, step):
    return [[t, 10, 11, 9, 10.5, 100] for t in range(-(-int(a) // step) * step, int(z) + 1, step)]


def test_an_opened_chart_goes_ahead_of_the_bulk_download():
    clk = [1798104600.0]
    b = BG.Budget("fyers", "standard", clock=lambda: clk[0])
    while clk[0] < 1798104600 + 130:                     # the download takes every slot it may have, polling asks as usual
        b.take("backfill")
        if int(clk[0]) % 6 == 0 and clk[0] % 1 == 0:
            b.take("poll")
        clk[0] += 0.25
    assert not b.take("backfill")
    clk[0] += 1
    assert b.take("chart")


@pytest.mark.parametrize("broker_id,plan", [("fyers", "standard"), ("fyers", "prime"), ("angel", None), ("upstox", None)])
def test_charts_leave_room_for_live_prices_and_stay_under_the_limit(broker_id, plan):
    clk = [1798104600.0]
    b = BG.Budget(broker_id, plan, clock=lambda: clk[0])
    n = 0
    for _ in range(4 * 55):
        while b.take("chart"):
            n += 1
        clk[0] += 0.25
    assert 0 < n < b.win["min"].cap < b.limits["min"] and b.take("poll")


def test_the_chart_marks_its_requests_as_a_chart(broker):
    from ps.feed import runtime as RT
    seen = []

    def fetch(sym, tf, a, z):
        seen.append(RT.CALL_KIND[threading.get_ident()])
        return bars(max(a, z - 3000), z, 300)
    CD.candles("TCS", "5m", fetch=fetch)
    assert seen == [("chart", RT.PATIENCE["chart"])] and RT.PATIENCE["chart"] <= 10


def test_a_chart_turned_away_says_why_and_soon_gets_the_brokers_candles(broker):
    now, asked = time.time(), []

    def full(*a):
        asked.append(a)
        raise Later("FYERS: the app is keeping inside the broker's request limit; trying again shortly.", 20)
    _, src = CD.candles("SAGILITY", "5m", now=now, fetch=full, yahoo=yahoo)
    assert src["broker"] is None and src["retry"] and "waiting for FYERS" in src["label"] and "Yahoo" in src["label"]
    _, src = CD.candles("SAGILITY", "5m", now=now + src["retry"], fetch=lambda s, t, a, z: bars(z - 3000, z, 300), yahoo=yahoo)
    assert src["broker"] == "fyers" and "retry" not in src


def test_a_real_refusal_is_not_asked_again_at_once(broker):
    now, asked = time.time(), []

    def no(*a):
        asked.append(a)
        raise ValueError("FYERS answered with an error: Invalid symbol provided")
    for dt in (0, 30, 60):
        CD.candles("X", "5m", now=now + dt, fetch=no, yahoo=yahoo)
    assert len(asked) == 1


@pytest.mark.parametrize("state,words", [("login", "log in to FYERS"), ("connecting", "connecting to FYERS"), ("reconnecting", "connecting to FYERS"), ("error", "not answering")])
def test_the_label_says_why_it_is_yahoo(broker, state, words):
    broker.setitem(AN.STATUS, "state", state)
    _, src = CD.candles("TCS", "5m", yahoo=yahoo)
    assert words in src["label"] and src["retry"]


def test_a_daily_chart_keeps_the_newest_years_when_older_ones_are_refused(broker):
    """FYERS' free plan has five years of daily candles; ten were asked for, the oldest first."""
    now = 1798104600.0

    def five_years(sym, tf, a, z):
        if a < now - 5 * 366 * DAY:
            raise ValueError("FYERS history: Invalid input")
        return bars(a, z, DAY)
    df, src = CD.candles("TCS", "1d", now=now, fetch=five_years, yahoo=yahoo)
    assert src["broker"] == "fyers" and len(df) > 1500


def test_older_candles_cut_short_by_the_limit_come_in_later(broker):
    now, left = 1798104600.0, [3]

    def limited(sym, tf, a, z):
        if not left[0]:
            raise Later("busy", 10)
        left[0] -= 1
        return bars(a, z, DAY)
    df, src = CD.candles("TCS", "1d", now=now, fetch=limited, yahoo=yahoo)
    assert src["broker"] == "fyers" and src["retry"] and len(df) > 1000
    left[0] = 50
    df, src = CD.candles("TCS", "1d", now=now + 30, fetch=limited, yahoo=yahoo)
    assert "retry" not in src and len(df) > 3600 and df.index.to_series().diff().max() == pd.Timedelta(days=1)


def test_a_newer_piece_never_leaves_a_hole(broker):
    now = 1798104600.0
    CD.store("TCS", "1d", bars(now - 3650 * DAY, now - 800 * DAY, DAY), "fyers")
    n = [0]

    def one_then_busy(sym, tf, a, z):
        n[0] += 1
        if n[0] > 1:
            raise Later("busy", 10)
        return bars(a, z, DAY)
    df, src = CD.candles("TCS", "1d", now=now, fetch=one_then_busy, yahoo=yahoo)
    assert src["retry"] and df.index.to_series().diff().max() == pd.Timedelta(days=1)


def test_chart_trades_and_ai_asking_together_make_one_request(broker):
    asked, got = [], []

    def slow(sym, tf, a, z):
        asked.append(1)
        time.sleep(0.3)
        return bars(z - 3000, z, 300)
    ts = [threading.Thread(target=lambda: got.append(CD.candles("TCS", "5m", fetch=slow, yahoo=yahoo)[1]["broker"])) for _ in range(3)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(asked) == 1 and got == ["fyers"] * 3


def test_no_page_opens_a_browser_question():
    """confirm() and prompt() open a window of their own, which the app's off-screen pages do not have."""
    for f in [*WEB.glob("*.html"), *WEB.glob("*.js")]:
        code = re.sub(r"(?m)^\s*//.*$", "", f.read_text(encoding="utf-8"))
        assert not re.search(r"(?<![\w.$])(confirm|prompt)\(", code), f.name


def test_every_broker_has_its_own_limits_and_name():
    """5paisa's were filed under "5paisa" while the app asks for "fivepaisa": it ran on the smallest guess (30 a minute)."""
    from lab import brokers as LB
    from ps.feed import limits as L
    from ps.feed.pool import NAMES
    assert set(LB.ALL) == set(L.LIMITS) and set(LB.ALL) <= set(NAMES)
    assert L.limit("fivepaisa")["rest_per_min"] == 60


@pytest.mark.parametrize("bid,tf,words", [("kotak", "5m", "no past candles"), ("paytm", "1d", "no past candles"), ("shoonya", "1d", "no past daily candles")])
def test_a_broker_without_candles_is_named_and_not_asked_again(broker, bid, tf, words):
    from lab import brokers as LB
    broker.setattr(AN, "mode", lambda: bid)
    broker.setattr(AN, "history_broker", lambda: LB.ALL[bid] if LB.ALL[bid].history_tfs else None)
    _, src = CD.candles("TCS", tf, yahoo=yahoo)
    assert words in src["label"] and LB.ALL[bid].name in src["label"] and "retry" not in src
