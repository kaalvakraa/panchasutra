"""Faults found when v0.2 was reviewed: two brokers at once, connection health and failover, the request allowance, the
paper-only guard, candles, honest labels, and paper trading's rules. Each test failed before its fix."""
import datetime as dt
import math
import threading
import time
import types

import pandas as pd
import pytest

import app
from lab import brokers as B
from lab import prices as AN
from ps import ai_intraday as AI
from ps import api as API
from ps import live as LIVE
from ps import paper as P
from ps.feed import budget as BG
from ps.feed import chartdata as CD
from ps.feed import freshness as FR
from ps.feed import guard as G
from ps.feed import runtime as RT
from ps.feed.candles import CandleBuilder
from ps.feed.hub import FeedHub
from ps.feed.pool import StreamPool
from ps.feed.schema import Tick
from ps.feed.sim import day_epoch
from sm import market as M

D0 = day_epoch()


def at(h, m, s=0.0):
    return D0 + h * 3600 + m * 60 + s


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def tick(sym="X", p=100.0, t=0.0, cum=None, src="a", kind="stream", recv=None):
    return Tick(sym, p, exchange_ts=t, recv_ts=t if recv is None else recv, cum_volume=cum, source=src,
                connection_id=f"{src}#1" if kind == "stream" else f"{src}#poll", kind=kind)


# ---------------------------------------------------------------- two brokers at once
@pytest.fixture
def keys(monkeypatch, tmp_path):
    """Angel One (logs in by itself) and FYERS (a login page each day), both with saved keys."""
    monkeypatch.setattr(AN, "SETTINGS", tmp_path / "settings.json")
    monkeypatch.setattr(AN, "OLD_SECRETS", tmp_path / "none.json")
    for name in ("_SESSIONS", "_SESSION"):
        if hasattr(AN, name):
            monkeypatch.setattr(AN, name, {})
    for name in ("_LOGIN", "_REST", "_EXTRA"):
        if hasattr(RT, name):
            monkeypatch.setattr(RT, name, {})
    fill = lambda b, c: {f["key"]: c * 8 for f in B.ALL[b].fields}
    AN._write({"mode": "angel", "angel": fill("angel", "x"), "fyers": fill("fyers", "y"),
               "sessions": {"fyers": {"day": AN._day(B.ALL["fyers"]), "s": {"token": "FY"}}}})
    return AN


def test_one_brokers_login_never_replaces_anothers(keys):
    AN._keep("angel", {"token": "AN"})
    assert AN._session("fyers") == {"token": "FY"}
    assert AN._session("angel") == {"token": "AN"}
    assert RT.connected() == ("angel", ["fyers"])
    assert AN._session("angel") == {"token": "AN"}
    AN._drop("fyers")
    assert AN._session("angel") == {"token": "AN"} and AN._session("fyers") is None


def test_a_second_broker_that_can_logs_in_by_itself_once(keys, monkeypatch):
    AN.set_mode("fyers")
    calls, done = [], threading.Event()

    def login(k):
        calls.append(k)
        done.set()
        return {"token": "AN"}
    monkeypatch.setattr(B.ALL["angel"], "login", login)
    monkeypatch.setattr(AN, "_open_hours", lambda: True)
    assert RT.connected() == ("fyers", []) and not calls          # a screen that asks never starts a login
    RT.connected(login=True)
    assert done.wait(5)
    for _ in range(100):
        if AN._session("angel"):
            break
        time.sleep(0.02)
    assert RT.connected(login=True) == ("fyers", ["angel"]) and len(calls) == 1


def test_a_refused_second_login_is_not_tried_in_a_loop(keys, monkeypatch):
    AN.set_mode("fyers")
    calls = []

    def login(k):
        calls.append(1)
        raise B.Refused("wrong PIN xxxxxxxx")
    monkeypatch.setattr(B.ALL["angel"], "login", login)
    monkeypatch.setattr(AN, "_open_hours", lambda: True)
    for _ in range(5):
        RT.connected(login=True)
        for _ in range(100):
            if calls and not RT._LOGIN["angel"]["busy"]:
                break
            time.sleep(0.02)
    assert len(calls) == 1 and "xxxxxxxx" not in RT._LOGIN["angel"]["error"]


def test_asking_whether_a_broker_is_on_does_not_read_the_file_each_time(keys, monkeypatch):
    AN.enabled()
    n = []
    real = AN._unseal
    monkeypatch.setattr(AN, "_unseal", lambda d: n.append(1) or real(d))
    for _ in range(500):
        AN.enabled()
    assert len(n) <= 1
    AN.set_mode("free")                                           # and a change in the app is seen at once
    assert AN.mode() == "free" and not AN.enabled()


# ---------------------------------------------------------------- volume
def two_feeds():
    for i in range(50):
        yield "a", at(10, 0, i), 1000 + 10 * i
        yield "b", at(10, 0, i + 0.5), 1000 + 10 * i - 15          # the second broker runs a little behind


def test_a_stock_on_two_brokers_counts_its_volume_once():
    cb = CandleBuilder()
    for src, t, cum in two_feeds():
        cb.add(tick(t=t, cum=cum, src=src))
    assert cb.current("X")[0].volume == pytest.approx(490, abs=10) and cb.stats["resets"] == 0


def test_the_scans_bars_count_it_once_too(monkeypatch):
    monkeypatch.setattr(LIVE, "BARS", {})
    monkeypatch.setattr(LIVE, "_LAST_T", {})
    LIVE._LAST_VOL.clear()
    for src, t, cum in two_feeds():
        LIVE.take("X", 100.0, cum, t, source=src)
    assert sum(r[4] for r in LIVE.BARS["X"].values()) == pytest.approx(490, abs=10)


def test_volume_traded_while_the_feed_was_out_is_not_one_minutes_volume(monkeypatch):
    monkeypatch.setattr(LIVE, "BARS", {})
    monkeypatch.setattr(LIVE, "_LAST_T", {})
    monkeypatch.setattr(LIVE, "_FEED", {"t": 0.0})                # another test's later prices would hide the gap
    LIVE._LAST_VOL.clear()
    LIVE.take("X", 100.0, 1000, at(11, 0))
    LIVE.take("X", 100.0, 1100, at(11, 0, 30))
    LIVE.take("X", 101.0, 900_000, at(12, 30))                    # an hour and a half later
    LIVE.take("X", 101.0, 900_050, at(12, 30, 10))
    bars = LIVE.BARS["X"]
    assert bars[int(at(11, 0))][4] == 100 and bars[int(at(12, 30))][4] == 50


# ---------------------------------------------------------------- connection health and failover
def test_a_closed_connection_is_gone_not_silent_for_ever():
    c = Clock(at(10, 0))
    h = FeedHub(clock=c)
    for s in ("a", "b"):
        h.on_tick(tick(t=c.t, src=s))
    h.status("b#1", "b", connected=False)
    c.t += 3600
    h.on_tick(tick(t=c.t, src="a"))
    assert h.silent() == []
    h.heard("b#1", "b")                                            # it is back
    assert h.conns["b#1"].healthy(c.t)


def test_a_polled_answer_does_not_make_a_dead_stream_look_healthy():
    c = Clock(at(10, 0))
    h = FeedHub(clock=c)
    for s in ("a", "b"):
        h.on_tick(tick(t=c.t, src=s))
    c.t += 8
    h.on_tick(tick("Y", t=c.t, src="b", kind="poll"))
    h.on_tick(tick(t=c.t, src="a"))
    assert not h.conns["b#1"].healthy(c.t) and h.silent() == ["b#1"]


@pytest.fixture
def two_streams(monkeypatch):
    """FYERS in use and Upstox as a second stream, with the connections made up."""
    c = Clock(time.time())
    hub = FeedHub(clock=c)
    monkeypatch.setattr(RT, "HUB", hub)
    monkeypatch.setattr(RT, "POOL", StreamPool(clock=c))
    for name in ("_EXTRA", "_REST"):
        monkeypatch.setattr(RT, name, {}, raising=False)
    monkeypatch.setattr(RT, "_market_open", lambda: True)
    monkeypatch.setattr(RT.time, "time", c)
    monkeypatch.setattr(AN, "_CUR", {"feed": None})
    monkeypatch.setitem(RT.PRIO, "universe", lambda: [f"S{i:03d}" for i in range(300)])
    started = []

    def start(bid, symbols, log):
        started.append((bid, len(symbols)))
        feed = types.SimpleNamespace(b=B.ALL[bid], names={s: s for s in symbols}, live_stream=set(symbols), close=lambda: None)
        hub.status(f"{bid}#1", bid, connected=True, subscribed=len(symbols))
        return {"feed": feed, "thread": types.SimpleNamespace(is_alive=lambda: True), "symbols": set(symbols), "since": c.t, "err": None}
    monkeypatch.setattr(RT, "_start_extra", start)
    return types.SimpleNamespace(clock=c, hub=hub, started=started)


def test_a_silent_second_broker_rests_and_is_then_used_again(two_streams):
    w = two_streams
    turn = lambda: (RT.rebalance("fyers", ["upstox"]), RT._sync_extra(["upstox"], lambda *_: None))
    w.hub.heard("fyers#1", "fyers")
    turn()
    assert w.started and "upstox" in RT._EXTRA
    w.clock.t += 8
    w.hub.heard("fyers#1", "fyers")                                # only the main stream still talks
    turn()
    assert "upstox" not in RT._EXTRA and not RT.POOL.conns["upstox#1"].healthy
    n = len(w.started)
    w.clock.t += 5
    w.hub.heard("fyers#1", "fyers")
    turn()
    assert len(w.started) == n                                     # not hammered
    w.clock.t += 60
    w.hub.heard("fyers#1", "fyers")
    turn()
    assert len(w.started) == n + 1 and "upstox" in RT._EXTRA       # and not given up on


def test_opening_a_chart_does_not_reconnect_the_second_broker(two_streams):
    w, quiet = two_streams, lambda *_: None
    assign = RT.POOL.plan.assign
    assign.update({"fyers#1": {"A", "B"}, "upstox#1": {"C"}})
    RT._sync_extra(["upstox"], quiet)
    assert w.started == [("upstox", 1)]
    w.clock.t += 40
    for c in ("fyers", "upstox"):
        w.hub.heard(f"{c}#1", c)
    assign["upstox#1"] = {"C", "A"}                                # the open chart's stock, a second time: FYERS has it
    RT._sync_extra(["upstox"], quiet)
    assert len(w.started) == 1
    assign["upstox#1"] = {"A"}                                     # one stock fewer is no reason either
    RT._EXTRA["upstox"]["symbols"] = {"C", "A"}
    RT._sync_extra(["upstox"], quiet)
    assert len(w.started) == 1
    assign["upstox#1"] = {"C", "D"}                                # but a stock nothing else carries is
    RT._sync_extra(["upstox"], quiet)
    assert w.started[1:] == [("upstox", 2)]


def test_the_status_line_says_live_only_for_what_streams_now(two_streams, monkeypatch):
    w = two_streams
    RT.rebalance("fyers", [])
    assert RT.STATE["text"].startswith("Polled 300")                # planned to stream is not streaming
    feed = types.SimpleNamespace(b=B.ALL["fyers"], names={}, live_stream={"S000", "S001"}, restream=lambda: None)
    monkeypatch.setattr(AN, "_CUR", {"feed": feed})
    w.hub.heard("fyers#1", "fyers")
    RT.rebalance("fyers", [])
    assert RT.STATE["text"].startswith("Live 2 · polled 298") and RT.STATE["text"].endswith("FYERS")
    monkeypatch.setattr(RT, "_market_open", lambda: False)
    RT.rebalance("fyers", [])
    assert "Live" not in RT.STATE["text"] and "Market closed" in RT.STATE["text"]


def test_the_indices_take_their_places_out_of_a_connections_room():
    c = RT.conns_for("fyers", [])[0]
    assert c.room + len(AN.INDEX_TOKENS) == B.ALL["fyers"].stream_limit() == 95


def test_the_broker_in_use_does_not_ask_for_what_another_streams(monkeypatch):
    asked = []

    class Rest:
        id, name, kind, stream, stream_also_poll, gap, every, closed_every = "t", "T", "rest", False, False, 0, 0, 0

        def sweep(self, keys, s, w, memo):
            asked.append(set(w))
            yield [(x, {"ltp": 1.0}) for x in w]
    f = AN.Feed.__new__(AN.Feed)
    f.b, f.keys, f.log, f.status = Rest(), {}, lambda *_: None, {}
    f.names, f.off, f.got, f.live_stream, f.stream_thread = {"A": "A", "B": "B"}, threading.Event(), 0, set(), None
    monkeypatch.setitem(AN.POLL_SKIP, "fn", lambda: {"B"})
    monkeypatch.setattr(AN, "_store", lambda *a, **k: f.off.set())
    f._run_rest({})
    assert asked == [{"A"}]


def test_an_ended_feed_closes_its_stream_thread(monkeypatch):
    closed = []

    class F:
        def __init__(self, *a):
            pass

        def run(self, s):
            raise ValueError("the polling broke off")

        def close(self):
            closed.append(1)
    monkeypatch.setattr(AN, "Feed", F)
    monkeypatch.setattr(AN, "mode", lambda: "fyers")
    monkeypatch.setattr(AN, "saved", lambda b, d=None: True)
    monkeypatch.setattr(AN, "_session", lambda b: {"token": "x"})

    class Stop(BaseException):
        pass

    def wait(*a):
        raise Stop
    monkeypatch.setattr(AN, "_WAKE", types.SimpleNamespace(clear=lambda: None, is_set=lambda: False, wait=wait))
    monkeypatch.setattr(AN, "STATUS", dict(AN.STATUS))
    with pytest.raises(Stop):
        AN.run(lambda: [], log=lambda *_: None)
    assert closed == [1]


# ---------------------------------------------------------------- the request allowance
def test_a_spent_allowance_answers_at_once_instead_of_hanging(monkeypatch):
    c = Clock(at(10, 0))
    b = BG.Budget("fyers", "standard", clock=c)
    b.on_429()
    b.on_429()
    monkeypatch.setattr(BG, "BUDGETS", {("fyers", "standard"): b})
    slept = []
    monkeypatch.setattr(RT.time, "sleep", slept.append)
    with pytest.raises(B.Later) as e:
        RT.before_call("FYERS", "https://api-t1.fyers.in/data/quotes?symbols=X")
    assert e.value.wait == math.inf and not slept
    b2 = BG.Budget("fyers", "standard", clock=c)
    b2.win["day"].hits.extend([c.t - 3600] * 4500)
    assert b2.wait("poll") == math.inf


def test_a_screen_waits_only_as_long_as_it_said(monkeypatch):
    c = Clock(at(10, 0))
    b = BG.Budget("fyers", "standard", clock=c)
    b.win["min"].hits.extend([c.t] * 30)                            # polling has most of this minute
    monkeypatch.setattr(BG, "BUDGETS", {("fyers", "standard"): b})

    def sleep(s):
        c.t += s
    monkeypatch.setattr(RT.time, "sleep", sleep)
    with RT.kind("backfill", patience=6), pytest.raises(B.Later):
        RT.before_call("FYERS", "https://api-t1.fyers.in/data/history?symbol=X")
    with RT.kind("backfill", patience=120):
        RT.before_call("FYERS", "https://api-t1.fyers.in/data/history?symbol=X")     # with time, its turn comes
    assert b.spent["backfill"] == 1


def test_work_keeps_the_mark_its_caller_gave_it():
    me = threading.get_ident()
    with RT.kind("eod"):
        with RT.kind("backfill", default=True):
            assert RT.CALL_KIND[me][0] == "eod"
        assert RT.CALL_KIND[me][0] == "eod"
        with RT.kind("verify"):
            assert RT.CALL_KIND[me][0] == "verify"
        assert RT.CALL_KIND[me][0] == "eod"
    assert me not in RT.CALL_KIND


def test_past_candles_wait_behind_prices(monkeypatch):
    from ps import brokerdata as BD
    seen = []
    monkeypatch.setattr(BD, "_take", lambda *a, **k: True)
    BD._get("X", "5m", 0, 1, (10, 10), lambda *a: seen.append(RT.CALL_KIND[threading.get_ident()][0]) or [])
    assert seen == ["backfill"]


def test_a_prime_plan_replaces_the_standard_allowance_and_keeps_the_count(monkeypatch):
    monkeypatch.setattr(BG, "BUDGETS", {})
    a = BG.get("fyers", "standard")
    assert a.take("poll")
    b = BG.get("fyers", "prime")
    assert BG.for_broker("fyers") is b and b.limits["min"] == 500 and b.meter()["day"][0] == 1


def test_a_restart_does_not_hand_out_the_days_allowance_again(monkeypatch, tmp_path):
    monkeypatch.setattr(BG, "BUDGETS", {})
    monkeypatch.setattr(BG, "STORE", {"path": None, "saved": 0.0, "d": {}})
    f = tmp_path / "b.json"
    BG.use_store(f)
    a = BG.get("fyers", "standard")
    for _ in range(4):
        assert a.take("poll")
    a.on_429()
    a.on_429()
    BG.BUDGETS.clear()
    BG.STORE["d"] = {}
    BG.use_store(f)
    b = BG.get("fyers", "standard")
    assert b.frozen() and b.win["day"].used(time.time()) == 4 and b.win["min"].used(time.time()) == 4


def test_a_broker_with_one_request_a_second_still_gets_through_after_a_429():
    c = Clock(at(10, 0))
    b = BG.Budget("zerodha", clock=c)
    b.on_429()
    assert b.take("poll") and not b.take("poll")
    c.t += 1.1
    assert b.take("poll")


def test_the_1520_close_may_use_its_reserve(monkeypatch):
    c = Clock(at(15, 19))
    b = BG.Budget("fyers", "standard", clock=c)
    b.on_429()
    b.on_429()
    monkeypatch.setattr(BG, "BUDGETS", {("fyers", "standard"): b})
    monkeypatch.setattr(RT.time, "time", c)
    monkeypatch.setitem(RT.PRIO, "paper", lambda: ["TCS"])
    RT.before_call("FYERS", "https://api-t1.fyers.in/data/quotes?symbols=X")
    assert b.spent["close"] == 1


# ---------------------------------------------------------------- paper only
@pytest.mark.parametrize("url", [
    "https://apiconnect.angelone.in/rest/secure/angelbroking/user/v1/getRMS", "https://api.dhan.co/v2/fundlimit",
    "https://Openapi.5paisa.com/VendorsAPI/Service1.svc/V1/PlaceOrderRequest", "https://Openapi.5paisa.com/VendorsAPI/Service1.svc/V2/NetPositionNetWise",
    "https://Openapi.5paisa.com/VendorsAPI/Service1.svc/V4/Margin", "https://Openapi.5paisa.com/VendorsAPI/Service1.svc/V3/Holding",
    "https://api.shoonya.com/NorenWClientTP/PositionBook", "https://api.shoonya.com/NorenWClientTP/SingleOrdHist",
    "https://api.shoonya.com/NorenWClientTP/PlaceOrder", "https://api.shoonya.com/NorenWClientTP/Limits",
    "wss://api-order-update.dhan.co", "wss://socket.fyers.in/trade/v3", "https://api.mstock.trade/openapi/typea/user/fundsummary",
    "https://api.iiflcapital.com/v1/marketdata/../orders", "https://api.kite.trade/%6Frders/regular", "https://api.kite.trade/%256Frders",
])
def test_more_order_position_and_funds_addresses_are_refused(url):
    with pytest.raises(G.Blocked):
        G.check_url(url)


@pytest.mark.parametrize("url", [
    "https://api.mstock.trade/openapi/typeb/instruments/historical", "https://authapi.flattrade.in/trade/apitoken",
    "https://mis.kotaksecurities.com/login/1.0/tradeApiLogin", "https://piconnect.flattrade.in/PiConnectTP/TPSeries",
    "https://api.upstox.com/v3/historical-candle/NSE_EQ%7CINE002A01018/minutes/5", "wss://socket.fyers.in/hsm/v1-5/prod",
    "wss://smartapisocket.angelone.in/smart-stream", "wss://api-feed.dhan.co?version=2", "wss://ws.kite.trade?api_key=x",
    "https://Openapi.5paisa.com/VendorsAPI/Service1.svc/V1/MarketFeed", "https://api.groww.in/v1/live-data/ohlc?segment=CASH",
])
def test_the_addresses_prices_come_from_still_pass(url):
    assert G.check_url(url) == url


# ---------------------------------------------------------------- candles
def test_a_late_first_trade_is_the_candles_open():
    cb = CandleBuilder()
    cb.add(tick(p=101, t=at(10, 0, 5)))
    cb.add(tick(p=100, t=at(10, 0, 1)))
    c = cb.current("X")[0]
    assert (c.open, c.close, c.low) == (100, 101, 100)


def test_a_stock_that_did_not_trade_in_the_last_minute_still_gets_its_candle():
    cb = CandleBuilder()
    for m in range(4):
        cb.add(tick(t=at(10, m, 5)))
    cb.advance(at(10, 30))
    assert cb.rollup("X", 5) == []                                  # no later trade, and nobody said what time it is
    assert len(cb.rollup("X", 5, now=at(10, 5, 3))) == 1
    cb.add(tick(t=at(10, 6, 1)))
    cb.advance(at(10, 30))
    assert [c.start for c in cb.rollup("X", 5)] == [int(at(10, 0))]


def test_a_stocks_old_last_trade_makes_no_candle_when_the_stream_starts():
    c = Clock(at(11, 0))
    h = FeedHub(clock=c)
    h.on_tick(tick("BUSY", t=c.t))
    h.on_tick(tick("QUIET", t=at(10, 40), recv=c.t))                # its last trade was twenty minutes ago
    assert h.candles.current("QUIET") == [] and h.latest["QUIET"].ltp == 100


def test_a_pc_clock_that_is_minutes_fast_loses_no_candles():
    c = Clock(at(10, 0) + 180)
    h = FeedHub(clock=c)
    for i in range(30):
        c.t = at(10, 0, i) + 180.2
        h.on_tick(tick(p=100 + i, t=at(10, 0, i), recv=c.t))
    assert h.market_now() == pytest.approx(at(10, 0, 29), abs=1)
    assert h.candles.current("X")[0].ticks == 30


def test_the_engine_closes_candles_and_starts_each_day_empty(monkeypatch):
    c = Clock(at(10, 0, 30))
    h = FeedHub(clock=c)
    monkeypatch.setattr(RT, "HUB", h)
    st = {"day": None}
    h.on_tick(tick(t=c.t))
    c.t = at(10, 1, 4)
    h.on_tick(tick("Y", t=c.t))
    RT._close_candles(st)
    assert [x.final for x in h.candles.finalised("X")] == [True]
    c.t += 86400
    RT._close_candles(st)
    assert h.candles.finalised("X") == []


def bars(rows):
    return CD.frame([[r[0], r[1], r[2], r[3], r[4], r[5]] for r in rows])


def test_the_chart_has_no_hole_after_a_gap_in_the_stream():
    five = lambda h, m: int(at(h, m))
    hist = bars([[five(10, 5 * i), 100, 102, 99, 101, 1000] for i in range(5)])        # 10:00 to 10:20, asked at 10:22
    live = bars([[five(10, 0), 101, 101, 101, 101, 5], [five(10, 20), 100, 105, 100, 104, 700], [five(10, 25), 104, 106, 103, 105, 50]])
    out = CD.with_live(hist, live, "5m", at(10, 22))
    assert [int(t.timestamp()) for t in out.index] == [five(10, 5 * i) for i in range(6)]
    assert out.iloc[0][["open", "volume"]].tolist() == [100, 1000]                     # closed: the broker's own candle stays
    assert out.iloc[4][["open", "high", "low", "close", "volume"]].tolist() == [100, 105, 99, 104, 1000]   # forming: both together
    assert out.iloc[5]["close"] == 105


def test_the_ai_reads_finished_candles_only():
    idx = pd.date_range("2026-12-16 10:00", periods=4, freq="5min", tz=M.IST)
    df = pd.DataFrame({"close": range(4)}, index=idx)
    assert len(AI.closed_only(df, dt.datetime(2026, 12, 16, 10, 17, tzinfo=M.IST))) == 3
    assert len(AI.closed_only(df, dt.datetime(2026, 12, 16, 10, 20, tzinfo=M.IST))) == 4


# ---------------------------------------------------------------- honest labels
def test_yesterdays_price_is_not_live_this_morning():
    now = at(9, 15, 5)
    assert FR.tag("live", now - 17.8 * 3600, now - 17.8 * 3600, now=now)["tag"] == "last_close"
    assert FR.tag("polled", now - 17.8 * 3600, now - 17.8 * 3600, now=now)["tag"] == "last_close"
    assert FR.tag("live", now - 2, now - 1, now=now)["tag"] == "live"


def test_the_open_chart_and_the_visible_rows_do_not_wipe_each_other(monkeypatch):
    monkeypatch.setattr(RT, "FOCUS", {"window": None, "visible": [], "t": 0.0})
    API.post("/api/ps/live/focus", {"window": "TCS"})
    API.post("/api/ps/live/focus", {"visible": ["INFY", "bad symbol"]})
    assert RT.FOCUS["window"] == "TCS" and RT.FOCUS["visible"] == ["INFY"]
    RT.FOCUS["t"] = time.time() - 1000
    assert RT.current_priorities().get("TCS") != 2                  # long unseen: it is not on screen any more
    RT.window_seen("TCS")
    assert RT.current_priorities()["TCS"] == 2
    API.post("/api/ps/live/focus", {"window": None})
    assert RT.FOCUS["window"] is None and RT.FOCUS["visible"] == ["INFY"]


def test_tagging_a_long_list_looks_at_the_whole_feed_once(monkeypatch):
    n = []
    monkeypatch.setattr(RT.HUB, "ticked_frac", lambda *_a, **_k: n.append(1) or 1.0)
    q = {"ltp": 1.0, "src": "live", "t": time.time(), "recv": time.time()}
    out = RT.tag_quotes({f"S{i}": q for i in range(300)}, market_open=True)
    assert len(out) == 300 and out["S1"]["tag"] == "live" and len(n) == 1


def test_the_tray_waits_for_the_evening_work_to_finish(monkeypatch):
    from ps import scanner as SC
    from ps import store as S
    monkeypatch.setattr(S, "latest_scan", lambda kind, day=None: {"id": 1})
    monkeypatch.setitem(SC.RUNNING, "eod", True)                    # saved, but its results are still being recorded
    assert API._today()["eod_done"] is False
    monkeypatch.setitem(SC.RUNNING, "eod", False)
    monkeypatch.setitem(AI.STATE, "training", True)
    assert API._today()["eod_done"] is False
    monkeypatch.setitem(AI.STATE, "training", False)
    assert API._today()["eod_done"] is True


def test_the_feed_soak_runs_on_this_system():
    from ps.feed import soak
    r = soak.run(symbols=5, minutes=1)
    assert r["ticks"] > 0 and r["process_rss_peak_mb"] > 1


# ---------------------------------------------------------------- two brokers: prices that disagree, and what the second one needs
def test_brokers_that_keep_disagreeing_put_the_stock_in_doubt():
    c, said = Clock(at(10, 0)), []
    h = FeedHub(clock=c)
    h.on_suspect = lambda sym, why: said.append(sym)
    for i in range(3):
        c.t += 5
        h.on_tick(tick(p=100.0, t=c.t, src="a"))
        assert said == []
        h.on_tick(tick(p=101.0, t=c.t + 0.5, recv=c.t, src="b"))
    assert said == ["X"]


def test_prices_seconds_apart_are_not_a_disagreement():
    c = Clock(at(10, 0))
    h = FeedHub(clock=c)
    h.on_tick(tick(p=100.0, t=c.t, src="a"))
    c.t += 6
    h.on_tick(tick(p=101.0, t=c.t, src="b"))                       # the stock moved; broker a has not sent it yet
    assert not h.suspects


def test_a_doubt_reaches_the_scans_signals(monkeypatch):
    from ps import heal as HEAL
    HEAL.reset()
    try:
        RT._doubt("TCS", "angel 100 vs upstox 101 (1.00% apart)")
        RT._doubt("TCS", "angel 100 vs upstox 101 (1.00% apart)")
        assert "two live sources disagree" in HEAL.suspect("TCS")
        assert HEAL.COUNTS.get("sources_apart") == 1
    finally:
        HEAL.reset()


def test_the_disagreement_limit_is_a_checked_setting(monkeypatch, tmp_path):
    from ps import scanner as SC
    monkeypatch.setattr(SC, "SETTINGS", tmp_path / "s.json")
    assert SC.settings()["feed_apart_pct"] == 0.5
    assert API.post("/api/ps/settings", {"feed_apart_pct": "0.8"})["settings"]["feed_apart_pct"] == 0.8
    for bad in ("x", 0, 50):
        with pytest.raises(ValueError, match="feed_apart_pct"):
            API.post("/api/ps/settings", {"feed_apart_pct": bad})


def test_a_second_broker_says_what_it_needs(keys, monkeypatch):
    AN._drop("fyers")
    AN._keep("angel", {"token": "AN"})
    got = RT.second_brokers()
    assert [(b["id"], b["login"]) for b in got] == [("fyers", True)] and "today's login" in got[0]["text"]
    monkeypatch.setattr(M, "is_trading_day", lambda d, hol=None: True)
    assert API._second_login(dt.datetime(2026, 12, 21, 8, 30, tzinfo=M.IST)) == ["FYERS"]
    assert API._second_login(dt.datetime(2026, 12, 21, 18, 0, tzinfo=M.IST)) == []
    AN._keep("fyers", {"token": "FY"})
    assert RT.second_brokers() == []
    monkeypatch.setattr(RT, "_REST", {"fyers": {"until": time.time() + 300, "wait": 300, "why": "it sent nothing while the others did"}})
    assert "trying again in about 5 min" in RT.second_brokers()[0]["text"]


def test_a_quick_restart_carries_on_counting(tmp_path, monkeypatch):
    monkeypatch.setattr(LIVE, "LIVE", tmp_path)
    day = dt.date(2026, 12, 21)
    LIVE._load_day(day)
    LIVE.take("X", 100.0, 1000, at(11, 0), source="a")
    LIVE._save()
    LIVE._load_day(day)
    LIVE.take("X", 100.0, 1040, at(11, 0, 20), source="a")
    LIVE._save()
    LIVE._load_day(day)
    LIVE.take("X", 100.0, 900_000, at(13, 0), source="a")          # and after two hours it does not
    assert [r[4] for r in LIVE.BARS["X"].values()] == [40, 0]
    LIVE._load_day(dt.date(2026, 12, 22))


# ---------------------------------------------------------------- paper trading
DAY = dt.datetime(2026, 12, 16, 11, 0, tzinfo=M.IST)


@pytest.fixture
def book(monkeypatch, tmp_path):
    w = types.SimpleNamespace(now=DAY, status=None, q={})
    for name, f in (("PATH", "paper.json"), ("DB", "paper.db"), ("BACKUPS", "backups"), ("EXPORTS", "exports")):
        monkeypatch.setattr(P, name, tmp_path / f)
    P._STATE["doc"] = None
    P._QUOTES.clear()
    P._MARK.clear()

    def quote(sym, fetch=False):
        v = w.q.get(sym)
        return {"src": "live", "prev": None, "t": w.now.timestamp(), "recv": w.now.timestamp(), **v} if v else None
    monkeypatch.setattr(P, "broker_quote", quote)
    monkeypatch.setattr(P, "quote", quote)
    monkeypatch.setattr(P, "_ensure_loop", lambda: None)
    monkeypatch.setattr(P, "_make_live", lambda s: None)
    monkeypatch.setattr(P, "_now", lambda: w.now.timestamp())
    monkeypatch.setattr(P, "_last_close", lambda s: None)
    monkeypatch.setattr(M, "now_ist", lambda: w.now)
    monkeypatch.setattr(M, "is_trading_day", lambda d, hol=None: d.weekday() < 5)
    P.set_settings({"costs": False, "slippage": "off"})
    w.q["AAA"] = {"ltp": 100.0}
    yield w
    P._STATE["doc"] = None


def buy(**k):
    return P.place({"symbol": "AAA", "side": "buy", "qty": 10, **k})["id"]


def test_a_refused_change_leaves_the_trade_as_it_was(book):
    i = buy(stop=95, target=110)
    for bad in ({"stop": 105}, {"target": 90}, {"stop": -5}, {"stop": 96, "target": 99}):
        with pytest.raises(ValueError):
            P.modify({"id": i, **bad})
        assert (P._find(i)["stop"], P._find(i)["target"]) == (95, 110)
    P.step(book.now)
    assert P._find(i)["status"] == "open"


def test_a_stop_may_lock_in_a_profit_but_not_pass_the_price(book):
    i = buy(stop=95)
    book.q["AAA"] = {"ltp": 112.0}
    P.modify({"id": i, "stop": 105})
    with pytest.raises(ValueError, match="below the price now"):
        P.modify({"id": i, "stop": 113})
    book.q["AAA"] = {"ltp": 104.0}
    P.step(book.now)
    t = P._find(i)
    assert t["exit_reason"] == "stop hit" and t["exit_price"] == 105 and t["pnl"] == 50


def test_moving_a_waiting_order_past_the_price_makes_it_wait_for_the_rise(book):
    i = buy(price=95)
    P.modify({"id": i, "price": 105})
    P.step(book.now)
    assert P._find(i)["status"] == "pending"                        # it used to fill at once, at 105 with the price at 100
    book.q["AAA"] = {"ltp": 105.5}
    P.step(book.now)
    assert P._find(i)["status"] == "open" and P._find(i)["fill_kind"] == "stop entry"


def test_nothing_fills_while_the_market_is_shut(book):
    book.now = DAY.replace(hour=20)
    i = buy()
    assert P._find(i)["status"] == "pending"
    book.now = DAY.replace(day=17, hour=9, minute=15)
    assert P.step(book.now) and P._find(i)["status"] == "open"


def test_a_stream_that_ended_fills_nothing(book):
    old = DAY.replace(day=15, hour=15, minute=29).timestamp()
    q = {"ltp": 100.0, "src": "live", "t": old, "recv": old, "via": "nosuch"}
    assert not P.fresh(q, DAY.timestamp())                          # yesterday's
    now = DAY.timestamp()
    assert not P.fresh({**q, "recv": now - 300}, now)               # five minutes old, and its connection is gone
    assert P.fresh({**q, "recv": now - 20}, now)


def test_a_market_order_past_its_own_stop_is_not_filled(book):
    book.now = DAY.replace(hour=20)
    i = buy(stop=97)
    book.now = DAY.replace(day=17, hour=9, minute=16)
    book.q["AAA"] = {"ltp": 92.0}                                   # it opened below the stop
    P.step(book.now)
    t = P._find(i)
    assert t["status"] == "cancelled" and "stop was already passed" in t["note"] and not t.get("pnl")


def test_an_intraday_trade_left_open_closes_at_that_days_1520_price(book, monkeypatch):
    i = buy(stop=90)
    idx = pd.date_range("2026-12-16 09:15", "2026-12-16 15:25", freq="5min", tz=M.IST)
    df = pd.DataFrame({"open": 103.0, "high": 104.0, "low": 102.0, "close": 103.5, "volume": 1.0}, index=idx)
    monkeypatch.setattr(P.D, "_load", lambda sym, tf: df if tf == "5m" else None)
    book.now = DAY.replace(day=17, hour=9, minute=20)               # the app was closed at 15:20
    book.q["AAA"] = {"ltp": 80.0}
    assert P.step(book.now)
    t = P._find(i)
    assert t["status"] == "closed" and t["exit_price"] == 103.0 and t["exit_src"] == "stored candle" and "not running" in t["note"]


def test_it_closes_the_same_evening_too(book, monkeypatch):
    monkeypatch.setattr(P, "LATE_TRIES", 0)                         # that day's candles cannot be had
    monkeypatch.setattr(P.D, "fetch", lambda *a, **k: False)
    i = buy()
    j = P.place({"symbol": "AAA", "side": "buy", "qty": 1, "product": "delivery"})["id"]
    for m in (0, 4):                                                # three minutes for the candles since the last check
        book.now = DAY.replace(hour=18, minute=m)
        P.step(book.now)
    assert P._find(i)["status"] == "closed" and P._find(j)["status"] == "open"


def test_a_waiting_intraday_order_lapses_at_the_cutoff(book):
    i = buy(price=105)
    book.now = DAY.replace(hour=15, minute=16)
    book.q["AAA"] = {"ltp": 106.0}
    P.step(book.now)
    t = P._find(i)
    assert t["status"] == "cancelled" and "15:15" in t["note"]


def test_an_order_placed_in_the_evening_is_for_the_next_session(book):
    book.now = DAY.replace(day=18, hour=19)                         # a Friday evening
    i = buy(price=105)
    book.now = DAY.replace(day=20, hour=12)                         # Sunday: still waiting
    P.step(book.now)
    assert P._find(i)["status"] == "pending"
    book.now = DAY.replace(day=21, hour=10)
    book.q["AAA"] = {"ltp": 106.0}
    P.step(book.now)
    assert P._find(i)["status"] == "open"


def test_two_429s_at_the_same_instant_both_survive_a_restart(monkeypatch, tmp_path):
    # Windows' clock can give two calls the same time; a restart must still see both and stay frozen
    monkeypatch.setattr(BG, "BUDGETS", {})
    monkeypatch.setattr(BG, "STORE", {"path": None, "saved": 0.0, "d": {}})
    monkeypatch.setattr(BG.time, "time", lambda: 1797400000.0)
    f = tmp_path / "b.json"
    BG.use_store(f)
    a = BG.get("fyers", "standard")
    a.clock = lambda: 1797400000.0
    a.on_429()
    a.on_429()
    assert a.frozen()
    BG.BUDGETS.clear()
    BG.STORE["d"] = {}
    BG.use_store(f)
    b = BG.get("fyers", "standard")
    b.clock, b.day = (lambda: 1797400000.0), None          # the same moment, as on a fast restart
    b.load(BG.STORE["d"].get("fyers"))
    assert len(b.e429) == 2 and b.frozen()
