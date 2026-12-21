"""ps/feed: the tick schema, broker limits, the paper-only guard, REST budgets, the stream pool, candles from ticks,
freshness tags, the push coalescer, the trading calendar and failover. No network: synthetic ticks only."""
import datetime as dt
import math
import re
from pathlib import Path

import pytest

from ps.feed import budget as BG
from ps.feed import freshness as FR
from ps.feed import guard as G
from ps.feed import limits as LM
from ps.feed.candles import CandleBuilder
from ps.feed.coalesce import Coalescer, Subscriber
from ps.feed.hub import FeedHub
from ps.feed.pool import Conn, StreamPool, priorities
from ps.feed.schema import Tick, from_hub
from ps.feed.sim import FeedSim, day_epoch

ROOT = Path(__file__).resolve().parents[1]
D0 = day_epoch(2026, 12, 21)


def at(hh, mm, ss=0.0):
    return D0 + hh * 3600 + mm * 60 + ss


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


# ---------------------------------------------------------------- schema and limits
def test_from_hub_normalises_and_drops_empty_prices():
    t = from_hub("TCS", {"ltp": "3500.5", "vol": 1200, "t": 1.0, "prev": 3400, "bid": 3500.4, "ask": 3500.6, "lq": 5}, "fyers")
    assert (t.symbol, t.ltp, t.cum_volume, t.prev_close, t.bid, t.ask, t.last_qty, t.connection_id) == \
        ("TCS", 3500.5, 1200.0, 3400.0, 3500.4, 3500.6, 5.0, "fyers")
    assert from_hub("TCS", {"ltp": 0}, "fyers") is None
    assert from_hub("TCS", {"vol": 10}, "fyers") is None


def test_every_limit_has_a_source_and_a_check_date():
    for broker, plans in LM.LIMITS.items():
        for plan, v in plans.items():
            assert v["source"].startswith("https://"), (broker, plan)
            assert re.match(r"\d{4}-\d{2}-\d{2}$", v["checked"]), (broker, plan)
            assert "verified" in v


def test_fyers_limits_match_the_published_plan():
    s, p = LM.limit("fyers", "standard"), LM.limit("fyers", "prime")
    assert (s["stream_symbols"], s["rest_per_s"], s["rest_per_min"], s["rest_per_day"], s["quote_batch"]) == (100, 5, 50, 5000, 50)
    assert (p["stream_symbols"], p["rest_per_s"], p["rest_per_min"], p["rest_per_day"], p["quote_batch"]) == (5000, 10, 500, 500000, 1000)
    assert LM.stream_cap("fyers", "standard") == 95          # filled to 95%, never more
    assert LM.limit("zerodha")["per_connection"] == 3000 and LM.limit("zerodha")["connections"] == 3
    assert LM.limit("upstox", "plus")["connections"] == 5


# ---------------------------------------------------------------- paper only
@pytest.mark.parametrize("url", [
    "https://api-t1.fyers.in/api/v3/orders/sync", "https://api.kite.trade/orders/regular", "https://api.kite.trade/portfolio/positions",
    "https://apiconnect.angelbroking.com/rest/secure/angelbroking/order/v1/placeOrder", "https://api.upstox.com/v2/order/place",
    "https://api.dhan.co/v2/orders", "https://api.kite.trade/user/margins", "https://api.iiflcapital.com/v1/orders",
    "https://api.iiflcapital.com/v1/holdings", "https://api.upstox.com/v2/portfolio/short-term-positions",
    "https://api-t1.fyers.in/api/v3/funds", "https://api.kite.trade/gtt/triggers",
])
def test_guard_refuses_order_position_and_funds_addresses(url):
    with pytest.raises(G.Blocked):
        G.check_url(url)


@pytest.mark.parametrize("url", [
    "https://api-t1.fyers.in/data/quotes?symbols=NSE:SBIN-EQ", "https://api.iiflcapital.com/v1/marketdata/marketquotes",
    "https://api.iiflcapital.com/v1/marketdata/historicaldata", "https://api.kite.trade/instruments/historical/738561/minute",
    "https://api.upstox.com/v2/market-quote/quotes", "https://api.iiflcapital.com/v1/contractfiles/NSEEQ.csv",
])
def test_guard_lets_market_data_through(url):
    assert G.check_url(url) == url


@pytest.mark.parametrize("topic", ["prod/updates/order/123", "prod/updates/trade/123", "updates/order", "x/orders/1"])
def test_guard_refuses_order_and_trade_topics(topic):
    with pytest.raises(G.Blocked):
        G.check_topic(topic)


def test_guard_lets_market_feed_topics_through():
    assert G.check_topic("prod/marketfeed/mw/v1/nseeq/2885")
    assert G.check_topic("prod/marketfeed/index/v1/nseeq/26000")


def test_no_order_address_is_reachable_from_the_app():
    """Every https/wss address written anywhere in the engine must pass the guard (a new order call fails this test)."""
    bad = []
    for f in list((ROOT / "lab").glob("*.py")) + list((ROOT / "ps").rglob("*.py")) + list((ROOT / "sm").glob("*.py")) + [ROOT / "app.py"]:
        if f.name == "guard.py":
            continue
        for url in re.findall(r"(?:https|wss)://[A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_./\-{}]*)?", f.read_text(encoding="utf-8")):
            host = re.match(r"(?:https|wss)://([^/]+)", url).group(1)
            if not any(h in host for h in ("fyers", "kite", "angel", "upstox", "dhan", "groww", "kotak", "5paisa", "mstock", "shoonya",
                                           "flattrade", "paytm", "iifl", "noren", "mis.kotak")):
                continue                     # docs, Yahoo, NSE, GitHub
            if any(x in url for x in ("/docs", "developer", "support", "forum", "/signup", "trade-api", "api-docs", "/apps")):
                continue                     # a help page for the user, not an API call
            try:
                G.check_url(url)
            except G.Blocked:
                bad.append((f.name, url))
    assert not bad, bad


def test_broker_call_passes_the_guard_before_any_network():
    from lab import brokers as B
    with pytest.raises(G.Blocked):
        B.call("Zerodha", "https://api.kite.trade/orders/regular", body={"x": 1})


# ---------------------------------------------------------------- REST budget
class FakeBroker:
    """FYERS's published limits; answers 429 on any request over a real limit."""

    def __init__(self, lim):
        self.lim, self.hits, self.e429, self.minute_breaches = lim, [], 0, 0

    def request(self, t):
        self.hits.append(t)
        n1 = sum(1 for x in self.hits if x > t - 1)
        n60 = sum(1 for x in self.hits[-200:] if x > t - 60)
        if n1 > self.lim["rest_per_s"] or n60 > self.lim["rest_per_min"] or len(self.hits) > self.lim["rest_per_day"]:
            self.e429 += 1
            if n60 > self.lim["rest_per_min"]:
                self.minute_breaches += 1
            return 429
        return 200


def test_fyers_standard_budget_plans_inside_every_limit():
    b = BG.Budget("fyers", "standard", clock=Clock(at(9, 15)))
    assert (b.win["s"].cap, b.win["min"].cap, b.win["day"].cap) == (4, 40, 4500)
    assert sum(b.reserve.values()) == 500


def test_a_full_fyers_standard_day_stays_inside_every_limit_with_zero_429():
    """Stream 95, poll the other 425 within the budget all day, plus a late-open backfill, the 15:20 close and the EOD work."""
    clock = Clock(at(9, 15))
    b = BG.Budget("fyers", "standard", clock=clock)
    fake = FakeBroker(LM.limit("fyers", "standard"))
    polled, batch = 425, 50
    per_round = math.ceil(polled / batch)
    next_round, queue = at(9, 15), []
    backfill_left = 120
    t, end = at(9, 15), at(16, 30)
    rounds = 0
    while t < end:
        clock.t = t
        ist = (t + 19800) % 86400
        if t <= at(15, 30) and t >= next_round and not queue:
            queue = ["poll"] * per_round
            next_round = t + b.poll_interval(polled, ist)
            rounds += 1
        if queue and b.take("poll"):
            assert fake.request(t) == 200
            queue.pop()
        if backfill_left and b.take("backfill"):
            assert fake.request(t) == 200
            backfill_left -= 1
        if at(15, 20) <= t < at(15, 20, 30) and b.take("close"):
            assert fake.request(t) == 200
        if t >= at(16, 15) and b.take("eod"):
            assert fake.request(t) == 200
        t += 0.25
    assert fake.e429 == 0 and fake.minute_breaches == 0
    assert len(fake.hits) <= 4500
    assert backfill_left == 0                          # the backfill finished, behind polling
    assert rounds >= 300                               # every 60 s or so, all session
    m = b.meter()
    assert m["day"][0] == len(fake.hits) and m["429_today"] == 0


def test_poll_interval_stretches_to_fit_the_day():
    clock = Clock(at(9, 15))
    b = BG.Budget("fyers", "standard", clock=clock)
    assert b.poll_interval(425, 9 * 3600 + 15 * 60) == 60
    for _ in range(3000):
        b.win["day"].take(clock.t, 1)                  # most of the day's budget gone already
    assert b.poll_interval(425, 9 * 3600 + 15 * 60) > 60


def test_a_429_halves_the_rate_for_ten_minutes_and_two_freeze_all_but_the_close():
    clock = Clock(at(10, 0))
    logged = []
    b = BG.Budget("fyers", "standard", clock=clock, log=logged.append)
    b.on_429()
    assert b.scale(clock.t) == 0.5 and logged
    assert sum(b.take() for _ in range(10)) == 2      # 4 a second, halved
    clock.t += 601
    assert b.scale(clock.t) == 1.0
    b.on_429()
    assert b.frozen()
    clock.t += 2
    assert not b.take("poll") and b.take("close")


def test_polling_never_eats_the_reserve():
    clock = Clock(at(10, 0))
    b = BG.Budget("fyers", "standard", clock=clock)
    b.win["day"].hits.extend([clock.t - 100] * 4000)  # 4,000 of 4,500 used
    clock.t += 1
    assert not b.take("poll")
    assert b.take("close")


# ---------------------------------------------------------------- stream pool
def universe(n=520):
    return [f"S{i:03d}" for i in range(n)]


def test_enough_capacity_streams_every_symbol():
    pool = StreamPool(clock=Clock(0))
    pool.set_connections([Conn("angel#1", "angel", 1000), Conn("fyers#1", "fyers", 100)])
    pool.set_priorities(priorities(paper=["S001"], universe=universe()))
    p = pool.rebalance()
    assert len(p.streamed) == 520 and not p.polled
    assert all(len(s) <= int(c * 0.95) for s, c in ((p.assign["angel#1"], 1000), (p.assign["fyers#1"], 100)))
    assert pool.status_text() == "Live 520/520 · Angel One + FYERS"


def test_fyers_standard_alone_streams_95_by_priority_and_polls_the_rest():
    pool = StreamPool(clock=Clock(0))
    pool.set_connections([Conn("fyers#1", "fyers", 100)])
    u = universe()
    pool.set_priorities(priorities(paper=["S500", "S501"], window=["S502"], top10=u[400:410], universe=u))
    p = pool.rebalance()
    assert len(p.streamed) == 95 and len(p.polled) == 425
    assert {"S500", "S501", "S502"} | set(u[400:410]) <= p.streamed
    assert pool.status_text(60) == "Live 95 · polled 425 (every 60 s) · FYERS"
    assert pool.short_of_room()


def test_spare_room_doubles_priorities_one_to_three_on_another_broker():
    pool = StreamPool(clock=Clock(0))
    pool.set_connections([Conn("angel#1", "angel", 1000), Conn("upstox#1", "upstox", 2000)])
    pool.set_priorities(priorities(paper=["A"], window=["B"], top10=["C"], hits=["D"], universe=universe(50)))
    p = pool.rebalance()
    assert p.doubled == {"A", "B", "C"}
    for s in ("A", "B", "C"):
        assert {c.split("#")[0] for c in p.where(s)} == {"angel", "upstox"}
    assert len(p.where("D")) == 1


def test_a_symbol_moves_at_most_once_in_30_seconds():
    clock = Clock(0)
    pool = StreamPool(clock=clock)
    pool.set_connections([Conn("fyers#1", "fyers", 10)])                    # room for 9
    u = universe(20)
    pool.set_priorities(priorities(universe=u))
    p1 = pool.rebalance()
    assert p1.streamed == set(u[:9])
    clock.t = 5
    pool.set_priorities(priorities(top10=u[10:19], universe=u))             # nine new symbols jump ahead
    p2 = pool.rebalance()
    assert p2.streamed == set(u[10:19])                                     # first move: allowed
    clock.t = 15
    pool.set_priorities(priorities(universe=u))                             # back again 10 s later
    p3 = pool.rebalance()
    assert p3.streamed == set(u[10:19])                                     # held: moved less than 30 s ago
    clock.t = 40
    p4 = pool.rebalance()
    assert p4.streamed == set(u[:9])


def test_failover_moves_symbols_off_an_unhealthy_connection_at_once():
    clock = Clock(0)
    pool = StreamPool(clock=clock)
    pool.set_connections([Conn("angel#1", "angel", 1000), Conn("upstox#1", "upstox", 1000)])
    pool.set_priorities(priorities(universe=universe(600)))
    p = pool.rebalance()
    assert len(p.streamed) == 600
    clock.t = 3
    pool.mark("angel#1", False)
    p = pool.rebalance()
    assert not p.assign.get("angel#1") and len(p.assign["upstox#1"]) == 600 and not p.polled


# ---------------------------------------------------------------- candles from ticks
def tk(sym, p, ts, cum=None, src="fyers"):
    return Tick(sym, p, exchange_ts=ts, recv_ts=ts + 0.1, cum_volume=cum, source=src, connection_id=f"{src}#1")


def test_candles_use_the_exchange_time_and_skip_pre_open():
    cb = CandleBuilder()
    assert cb.add(tk("A", 100, at(9, 10), 10)) == "preopen"
    assert cb.add(tk("A", 101, at(9, 14, 59), 20)) == "preopen"
    cb.add(Tick("A", 102, exchange_ts=at(9, 15, 1), recv_ts=at(9, 16, 30), cum_volume=30, source="fyers"))   # arrived late, counted by exchange time
    cb.add(tk("A", 104, at(9, 15, 30), 50))
    cb.add(tk("A", 103, at(9, 15, 59), 60))
    cb.advance(at(9, 16, 2))
    c = cb.finalised("A")
    assert len(c) == 1 and c[0].start == at(9, 15)
    assert (c[0].open, c[0].high, c[0].low, c[0].close) == (102, 104, 102, 103)
    assert c[0].volume == 30                     # 30 -> 60; the pre-open count is only the base


def test_grace_folds_late_ticks_in_and_drops_later_ones():
    cb, logs = CandleBuilder(log=lambda m: logs.append(m)), []
    cb.add(tk("A", 100, at(9, 15, 10), 10))
    cb.add(tk("A", 101, at(9, 16, 0.5), 20))
    assert cb.add(tk("A", 99, at(9, 15, 59.9), 15), now=at(9, 16, 1.5)) == "late"     # inside the grace: folded in
    cb.advance(at(9, 16, 2.1))
    first = cb.finalised("A")[0]
    assert first.low == 99 and first.close == 99
    assert cb.add(tk("A", 50, at(9, 15, 59.95), 16)) == "dropped"                     # after the grace: ignored, logged
    assert cb.finalised("A")[0].low == 99 and logs


def test_cumulative_volume_reset_never_makes_negative_volume():
    cb = CandleBuilder()
    cb.add(tk("A", 100, at(9, 20, 1), 1000))
    cb.add(tk("A", 100, at(9, 20, 20), 1500))
    cb.add(tk("A", 101, at(9, 20, 40), 200))           # the broker restarted its count
    cb.add(tk("A", 101, at(9, 20, 50), 260))
    cb.advance(at(9, 21, 3))
    c = cb.finalised("A")[0]
    assert c.volume == 560 and cb.stats["resets"] == 1


def test_duplicate_and_out_of_order_ticks():
    cb = CandleBuilder()
    cb.add(tk("A", 100, at(9, 30, 1), 100))
    assert cb.add(tk("A", 100, at(9, 30, 1), 100)) == "dupe"
    cb.add(tk("A", 102, at(9, 30, 20), 200))
    cb.add(tk("A", 98, at(9, 30, 10), 150))             # older than the newest: widens the range, adds no volume
    cb.advance(at(9, 31, 3))
    c = cb.finalised("A")[0]
    assert (c.high, c.low, c.close, c.volume) == (102, 98, 102, 100)


def test_rollups_are_anchored_at_9_15_and_only_complete_buckets_count():
    cb = CandleBuilder()
    for i in range(17):                                  # 09:15 .. 09:31
        cb.add(tk("A", 100 + i, at(9, 15 + i, 5), 10 * (i + 1)))
    cb.advance(at(9, 32, 3))
    r5 = cb.rollup("A", 5)
    assert [time_of(c.start) for c in r5] == ["09:15", "09:20", "09:25"]
    assert r5[0].open == 100 and r5[0].close == 104 and r5[0].high == 104
    r15 = cb.rollup("A", 15)
    assert [time_of(c.start) for c in r15] == ["09:15"]
    assert cb.rollup("A", 60) == []


def time_of(ts):
    return dt.datetime.fromtimestamp(ts + 19800, dt.timezone.utc).strftime("%H:%M")


def test_disconnect_mid_candle_and_backfill_marks_filled_minutes():
    cb = CandleBuilder()
    cb.add(tk("A", 100, at(9, 15, 5), 10))
    cb.add(tk("A", 101, at(9, 16, 30), 20))             # then silence: the connection dropped
    cb.add(tk("A", 103, at(9, 20, 10), 50))
    cb.advance(at(9, 21, 3))
    gap = cb.missing("A", at(9, 21, 3))
    assert [time_of(m) for m in gap] == ["09:17", "09:18", "09:19"]
    rows = [[m, 101, 102, 100, 101.5, 7] for m in gap] + [[at(9, 15), 1, 1, 1, 1, 1]]   # the 09:15 row must not overwrite
    assert cb.backfill("A", rows, "fyers") == 3
    c = cb.finalised("A")
    assert [time_of(x.start) for x in c] == ["09:15", "09:16", "09:17", "09:18", "09:19", "09:20"]
    assert [x.backfilled for x in c] == [False, False, True, True, True, False]
    assert c[0].open == 100


def test_two_live_sources_that_disagree_mark_the_candle_suspect():
    clock = Clock(at(9, 40, 1))
    hub = FeedHub(clock=clock, suspect_pct=0.5)
    hub.on_tick(Tick("A", 100.0, exchange_ts=at(9, 40, 1), recv_ts=clock.t, source="angel", connection_id="angel#1"))
    clock.t += 0.5
    hub.on_tick(Tick("A", 101.2, exchange_ts=at(9, 40, 1.5), recv_ts=clock.t, source="upstox", connection_id="upstox#1"))
    hub.candles.advance(at(9, 41, 3))
    c = hub.candles.finalised("A")[0]
    assert "angel" in c.suspect and "upstox" in c.suspect
    assert hub.health()["suspects"]


# ---------------------------------------------------------------- freshness and failover
def test_freshness_tags():
    now = at(10, 0)
    assert FR.tag("stream", now - 2, now - 0.5, now=now)["tag"] == "live"
    assert FR.tag("stream", now - 2, now - 0.5, now=now, conn_healthy=False)["tag"] == "stale"
    assert FR.tag("stream", now - 70, now - 70, now=now, ticked_frac=0.9)["tag"] == "stale"
    assert FR.tag("stream", now - 70, now - 70, now=now, ticked_frac=0.5)["tag"] == "live"     # an illiquid stock, quiet market
    p = FR.tag("poll", now - 42, now - 42, now=now)
    assert p["tag"] == "polled" and p["label"] == "Polled · 42 s"
    assert FR.tag("delayed", now - 900, now=now)["label"] == "Delayed · Yahoo · ~15 min"
    assert FR.tag("stream", now - 2, now - 1, now=now, market_open=False)["tag"] == "last_close"
    assert FR.tag("close", now=now)["tag"] == "last_close"
    live = FR.tag("stream", now - 3, now - 0.2, now=now)
    assert live["label"] == "Live · traded 3 s ago" and live["icon"] == "●"


def test_a_silent_connection_is_found_within_five_seconds():
    clock = Clock(at(10, 0))
    hub = FeedHub(clock=clock)
    for cid in ("angel#1", "upstox#1"):
        hub.status(cid, cid.split("#")[0], connected=True)
    clock.t += 6
    hub.heard("upstox#1", "upstox")
    assert hub.silent(market_open=True) == ["angel#1"]
    assert hub.silent(market_open=False) == []


def test_latency_percentiles():
    hub = FeedHub()
    hub.report_latency([0.1] * 90 + [0.9] * 10 + ["x", -1, 500])
    lat = hub.latency()
    assert lat["n"] == 100 and lat["p50"] == 0.1 and lat["p95"] == 0.9


# ---------------------------------------------------------------- push channel
def test_coalescer_sends_at_most_one_update_per_symbol_per_second():
    clock = Clock(100.0)
    c = Coalescer(clock=clock)
    for p in (1, 2, 3):
        c.put("A", p)
    assert c.drain() == {"A": 3}
    c.put("A", 4)
    clock.t += 0.5
    assert c.drain() == {}
    clock.t += 0.6
    assert c.drain() == {"A": 4}


def test_subscriber_only_gets_its_own_symbols():
    clock = Clock(0.0)
    s = Subscriber(["A"], clock=clock)
    v1 = {"ltp": 1}
    assert s.pick({"A": v1, "B": {"ltp": 2}}) == {"A": v1}
    assert s.pick({"A": v1}) == {}
    clock.t = 1.2
    v2 = {"ltp": 3}
    assert s.pick({"A": v2}) == {"A": v2}


# ---------------------------------------------------------------- calendar
def test_calendar_special_sessions_and_holidays():
    from ps.feed import calendar as CAL
    hol = {"2026-12-25"}
    extra = {"2026-11-08": {"open": "18:00", "close": "19:00", "name": "Muhurat trading"}}
    assert CAL.session(dt.date(2026, 12, 21), hol, extra) == ("09:15", "15:30")
    assert CAL.session(dt.date(2026, 12, 25), hol, extra) is None
    assert CAL.session(dt.date(2026, 12, 26), hol, extra) is None             # Saturday
    assert CAL.session(dt.date(2026, 11, 8), hol, extra) == ("18:00", "19:00")  # a Sunday Muhurat session
    t = dt.datetime(2026, 11, 8, 18, 30)
    assert CAL.is_open(t, hol, extra)
    assert not CAL.is_open(dt.datetime(2026, 11, 8, 10, 0), hol, extra)


# ---------------------------------------------------------------- simulator with faults
def test_simulated_morning_with_faults_builds_clean_candles():
    sim = FeedSim(symbols=60, seed=3, day=D0)
    cb = CandleBuilder()
    for t, ticks in sim.run(at(9, 14, 30), at(9, 30), faults={"drop": 0.05, "dupe": 0.05, "swap": 0.05}):
        for x in ticks:
            cb.add(x, now=x.recv_ts)
        cb.advance(t + 1)
    cb.advance(at(9, 30, 3))
    assert cb.stats["preopen"] > 0 and cb.stats["dupes"] > 0
    for s in sim.syms[:10]:
        c = cb.finalised(s)
        assert len(c) == 15                              # 09:15 .. 09:29, each final
        assert all(x.volume >= 0 and x.low <= x.open <= x.high and x.low <= x.close <= x.high for x in c)


def test_runtime_hook_turns_stored_ticks_into_hub_ticks(monkeypatch):
    from ps.feed import runtime as RT
    from ps.feed.hub import HUB
    got = []
    monkeypatch.setattr(HUB, "on_tick", got.append)
    RT.on_store("TCS", {"ltp": 3500.0, "vol": 10, "t": at(10, 0)}, "stream", "angel")
    RT.on_store("TCS", {"ltp": 3500.0}, "poll", None)          # no broker named: not a broker tick
    assert len(got) == 1 and got[0].source == "angel" and got[0].connection_id == "angel#1" and got[0].kind == "stream"


def test_runtime_budget_hook_waits_then_lets_a_request_through(monkeypatch):
    from ps.feed import runtime as RT
    clock = Clock(at(10, 0))
    b = BG.Budget("fyers", "standard", clock=clock)
    monkeypatch.setitem(BG.BUDGETS, ("fyers", "standard"), b)
    sleeps = []

    def fake_sleep(s):
        sleeps.append(s)
        clock.t += s
    monkeypatch.setattr(RT.time, "sleep", fake_sleep)
    for _ in range(6):
        RT.before_call("FYERS", "https://api-t1.fyers.in/data/quotes?symbols=X")
    assert sleeps                                            # the fifth request waited for the next second
    with pytest.raises(G.Blocked):
        RT.before_call("FYERS", "https://api-t1.fyers.in/api/v3/orders")
