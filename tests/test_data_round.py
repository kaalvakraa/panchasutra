"""Data and scanning under trouble: damaged day files, a wrong clock, a broker that answers late or partly, a used-up allowance."""
import datetime as dt
import urllib.error

import pytest

from lab import brokers as B
from ps import nse2000 as N
from ps import nse_today as T
from sm import market as M
from tests.test_nse2000_start import done, fresh, rows  # noqa: F401
from tests.test_nse_today import DAYS, at, market, run  # noqa: F401

quiet = lambda *a: None


@pytest.mark.parametrize("cut", ["half", "tail", "head"])
def test_a_half_written_day_is_deleted_so_it_is_fetched_again(fresh, cut):  # noqa: F811
    day = dt.date(2026, 12, 24)
    N.put(day, rows(day))
    raw = N._path(day).read_bytes()
    N._path(day).write_bytes({"half": raw[:len(raw) // 2], "tail": raw[:-30], "head": b"PK\x03\x04rubbish"}[cut])
    assert N._read_day(day) is None and N.have() == [] and day in N.missing()


def test_a_run_on_nothing_but_damaged_files_says_so(market):  # noqa: F811
    for d in N.have():
        N._path(d).write_bytes(b"PK\x03\x04rubbish")
    assert N.run(["f:1"], log=quiet)
    done()
    assert "damaged" in N.STATE["error"] and "NoneType" not in N.STATE["error"]


def test_days_asked_for_with_a_wrong_clock_are_asked_for_again(fresh, monkeypatch):  # noqa: F811
    """The clock five days ahead: NSE has no files of days still to come. They must not count as holidays for good."""
    clock = {"now": dt.datetime(2026, 12, 23, 20, 0, tzinfo=M.IST)}
    out = {d for d in DAYS if d <= clock["now"].date()}
    monkeypatch.setattr(M, "now_ist", lambda: clock["now"])

    def get(day):
        if day not in out:
            raise urllib.error.HTTPError("", 404, "", {}, None)
        return day
    monkeypatch.setattr(N.BH, "table", lambda raw, day: rows(day))
    monkeypatch.setattr(N, "WANT", 5)
    N.fetch_days(N.missing(want=5), get=get, log=quiet)
    clock["now"] = dt.datetime(2026, 12, 31, 20, 0, tzinfo=M.IST)
    N.fetch_days(N.missing(want=5), get=get, log=quiet)
    clock["now"] = dt.datetime(2026, 12, 28, 20, 0, tzinfo=M.IST)                       # right again; NSE has the days by now
    assert N.missing(want=5)[:3] == [dt.date(2026, 12, 28), dt.date(2026, 12, 25), dt.date(2026, 12, 24)]
    out |= {dt.date(2026, 12, 28), dt.date(2026, 12, 24)}
    N.fetch_days(N.missing(want=5), get=get, log=quiet)
    assert N.have()[-2:] == [dt.date(2026, 12, 24), dt.date(2026, 12, 28)]
    clock["now"] = dt.datetime(2026, 12, 29, 20, 0, tzinfo=M.IST)
    assert N.missing(want=5)[0] == dt.date(2026, 12, 29)


def _answers(monkeypatch, step):
    """FYERS answering for made-up stocks; step(i) is called with the number of each request and may raise or move the clock."""
    n = {"i": 0}

    def call(who, url, *a, **k):
        from urllib.parse import parse_qs, urlparse
        n["i"] += 1
        step(n["i"])
        return {"s": "ok", "d": [{"n": x, "v": {"lp": 10, "open_price": 10, "high_price": 11, "low_price": 9, "prev_close_price": 10, "volume": 5}} for x in parse_qs(urlparse(url).query)["symbols"][0].split(",")]}
    monkeypatch.setattr(B, "call", call)
    return n


@pytest.fixture
def many(market, monkeypatch):  # noqa: F811
    for i, d in enumerate(DAYS):
        N.put(d, [{**x, "volume": 1e6 + i} for x in rows(d, 200)])
    return market


def test_prices_asked_for_before_the_close_are_not_called_closing_prices(many, monkeypatch):
    many["clock"]["now"] = at(15, 29)
    _answers(monkeypatch, lambda i: many["clock"].update(now=at(15, 34)))                      # the request waited its turn over the close
    assert N._with_today(N.panel())[3]["final"] is False


def test_prices_that_take_over_midnight_stay_on_their_day(many, monkeypatch):
    many["clock"]["now"] = at(23, 59)
    _answers(monkeypatch, lambda i: many["clock"].update(now=at(0, 1, 25)))
    assert N._with_today(N.panel())[0].days[-1] == dt.date(2026, 12, 24)


def test_a_login_that_ends_in_the_middle_is_said_and_not_kept(many, monkeypatch):
    def step(i):
        if i in (3, 4):
            raise B.Refused("FYERS refused: token expired")
    n = _answers(monkeypatch, step)
    _, there, left, about = N._with_today(N.panel())
    assert len(there) == 100 == about["stocks"] and left["unpriced"] == 100 and left["no_candle"] == 0
    assert dict(N.WHY_OUT)["unpriced"].startswith("without a price of today")
    _, there, left, _ = N._with_today(N.panel())                                              # logged in again: the next run asks for all of them
    assert n["i"] == 8 and len(there) == 200 and left["unpriced"] == 0


def test_many_runs_leave_the_live_prices_their_requests(many, monkeypatch):
    """FYERS's free plan has 5,000 requests a day. Pressing Run now again and again used them up, and the live prices of
    every stock without a stream stopped for the rest of the day."""
    from lab import prices as AN
    from ps.feed import budget as BG
    now = lambda: many["clock"]["now"].timestamp()
    b = BG.Budget("fyers", "standard", clock=now)
    monkeypatch.setattr(BG, "BUDGETS", {("fyers", "standard"): b})
    monkeypatch.setitem(AN.STATUS, "polled", 410)
    n = _answers(monkeypatch, lambda i: None)
    many["clock"]["now"] = at(14, 0)
    b.load({"day": "2026-12-24", "used": 3500})                                               # 500 left outside the reserve; 9 a round, 45 rounds to go
    assert N._with_today(N.panel())[3]["from"] == "FYERS" and n["i"] == 4
    b.load({"day": "2026-12-24", "used": 3700})
    T._LAST["key"] = None
    p = N.panel()
    q, _, _, about = N._with_today(p)
    assert q is p and "kept for the live prices" in about["why"] and n["i"] == 4
    many["clock"]["now"] = at(15, 40)                                                         # the market is closed: nothing to keep them for
    assert N._with_today(p)[3]["final"] is True


def test_a_price_far_from_its_own_previous_close_is_not_used(market):  # noqa: F811
    """In paise, or another share's: it would enter the lists as a breakout after a 100:1 split."""
    market["quotes"]["NSE:UP-EQ"] = (15000, 14000, 15200, 13900, 139, 9e5)
    q, there, left, _ = N._with_today(N.panel())
    assert q.at["UP"] not in there and left["unpriced"] == 1 and len(q.frame("UP")) == len(DAYS)


def test_a_silent_yahoo_is_not_waited_for_1500_times(monkeypatch):
    """Each request waits up to 30 seconds. A missed evening made up at 08:50 held the scheduler, and with it the intraday
    scans, until noon."""
    from ps import data as D
    asked = []

    def silent(sym, tf, rng):
        asked.append(sym)
        if D._YAHOO["silent"] < 0 or sym in answers:
            return None
        raise TimeoutError("timed out")
    answers = set()
    monkeypatch.setattr(D, "_download", silent)
    monkeypatch.setitem(D._YAHOO, "silent", 5)                      # out since the batch before
    syms = [f"S{i}" for i in range(300)]
    D.fetch_many(syms, [("60m", "5d"), ("5m", "5d")], log=quiet, pause=0)
    assert D.SILENT <= len(asked) <= D.SILENT + 6 and D.STATE["running"] is False
    asked.clear()
    answers |= set(syms[::5])                                       # some answer: the others may be only that stock's trouble
    D.fetch_many(syms, [("1d", "5d")], log=quiet, pause=0)
    assert len(asked) == 300


def test_a_full_disk_is_not_called_an_internet_problem(fresh, monkeypatch):  # noqa: F811
    monkeypatch.setattr(N.BH, "table", lambda raw, day: rows(day))
    monkeypatch.setattr(N, "put", lambda *a: (_ for _ in ()).throw(OSError(28, "No space left on device")))
    asked = []
    N.fetch_days(DAYS[::-1], get=lambda d: asked.append(d), log=quiet)
    assert "disk full" in N.STATE["error"] and "internet" not in N.STATE["error"] and len(asked) == 4


def test_a_clock_set_back_does_not_stop_the_budget():
    """An hour ahead until Windows corrected it: the last minute's requests then stood an hour in the future."""
    from ps.feed import budget as BG
    t = {"now": 1_798_430_000.0}
    b = BG.Budget("fyers", "standard", clock=lambda: t["now"])
    for _ in range(10):
        while not b.take("poll"):
            t["now"] += 1
        assert b.take("poll") and b.take("poll") and b.take("poll")
    assert not b.take("poll")
    t["now"] -= 3600
    assert b.wait("poll") <= 60
    t["now"] += 61
    assert b.take("poll") and b.win["day"].used(t["now"]) == 41


def test_a_clock_set_back_does_not_hold_up_the_evening(monkeypatch):
    from ps import scheduler as SCH
    asked, now = [], {"t": dt.datetime(2026, 12, 28, 19, 20, tzinfo=M.IST)}
    clock = lambda: now["t"].timestamp()
    monkeypatch.setattr(SCH, "_bg", lambda *a, **k: None)
    monkeypatch.setattr(SCH, "missed_evening", lambda now: None)
    monkeypatch.setattr(SCH, "eod_done", lambda day: False)
    monkeypatch.setattr(SCH.D, "universe", lambda *a, **k: {"fno": ["A"], "cash": ["A"]})

    def scan(kind, **k):
        asked.append(now["t"].strftime("%H:%M"))
        raise SCH.SC.NotOutYet("waiting")
    monkeypatch.setattr(SCH.SC, "run_now", scan)
    st = {"done": set(), "filled_day": None, "eod_tried": 0.0, "u_day": now["t"].date(), "u": {"fno": ["A"], "cash": ["A"]}}

    def tick():
        try:
            SCH.tick(st, now["t"], quiet, clock)
        except SCH.SC.NotOutYet:
            pass
    tick()
    now["t"] -= dt.timedelta(hours=2)
    for _ in range(30):
        tick()
        now["t"] += dt.timedelta(minutes=1)
    assert asked == ["19:20", "17:41"]


def test_a_clock_set_back_does_not_hold_up_the_evening_file(market):  # noqa: F811
    N._TRIED["at"] = at(23, 0).timestamp()
    try:
        assert N.look(now=at(19, 0), log=quiet, clock=lambda: at(19, 0).timestamp()) is False         # nothing missing yet
        market["clock"]["now"] = at(19, 0)
        assert N.look(now=at(19, 0), log=quiet, clock=lambda: at(19, 0).timestamp()) is True
        done()
    finally:
        N._TRIED["at"] = 0.0


def test_a_candle_of_a_day_nobody_traded_is_not_a_candle(monkeypatch, tmp_path):
    """Yahoo's daily candles have 15 Jan 2026, a holiday: the last close four times, no volume. The scans, the radar and the
    chart read it as a day; NSE cash 2000 and the brokers' candles do not have it."""
    import pandas as pd
    from lab import bars
    from lab import charttf as TF
    monkeypatch.setattr(bars, "ROOT", tmp_path)
    ix = pd.DatetimeIndex(["2026-01-14 09:15", "2026-01-15 09:00", "2026-01-16 09:15"]).tz_localize(M.IST)
    d = pd.DataFrame({"open": [100, 101, 102.0], "high": [102, 101, 103.0], "low": [99, 101, 101.0], "close": [101, 101, 102.0], "volume": [5e5, 0, 6e5]}, index=ix)
    bars.save("AAA", "1d", d)
    assert [t.day for t in bars.load("AAA", "1d").index] == [14, 16]
    bars.write(d, bars.path("BBB", "1d"))                             # stored by an earlier version
    assert [t.day for t in bars.load("BBB", "1d").index] == [14, 16]
    q = {k: list(d[k]) for k in d}
    got, _ = TF.yahoo("AAA.NS", "1d", lambda url: {"chart": {"result": [{"timestamp": [int(t.timestamp()) for t in ix], "indicators": {"quote": [q]}}]}})
    assert len(got) == 2
    index = d.assign(volume=0.0, high=[102, 102, 103.0])              # an index has no volume, and its candles are real
    assert len(bars.traded(index)) == 3


def test_a_script_is_not_stopped_because_the_computer_is_busy(monkeypatch):
    """The seconds a script may take were counted on the wall clock: with every core busy, or the clock corrected, a script that is fine stopped."""
    import time
    from ps import pine as P
    real, t = time.time, {"add": 0.0}

    def slow():
        t["add"] += 10
        return real() + t["add"]
    monkeypatch.setattr(time, "time", slow)
    code = '//@version=5\nindicator("x")\n' + "\n".join(f"a{i} = ta.ema(close, {i + 2}) + ta.sma(close, {i + 2}) * 2 - 1" for i in range(12)) + "\nplot(a1)\n"
    candles = [{"time": 1700019900 + i * 86400, "open": 100, "high": 101, "low": 99, "close": 100 + i % 7, "volume": 1000} for i in range(800)]
    r = P.run(code, candles, "1d")
    assert r["ok"], r["error"]
    monkeypatch.setattr(P, "MAX_SECONDS", 0.0)                        # and one that works too long still does
    assert "took longer" in P.run(code, candles, "1d")["error"]


def test_fyers_prime_with_only_a_few_stocks_left_to_ask_for(monkeypatch):
    """On Prime nearly every stock is streamed. The answer for the last few was taken for no answer, and after five of those
    the whole feed was dropped and connected again."""
    fy = B.ALL["fyers"].__class__()
    monkeypatch.setattr(B, "call", lambda who, url, headers=None, body=None, **k: {"s": "ok", "d": [{"n": n, "v": {"lp": 10.0}} for n in body["symbols"]]})
    memo = {}
    key = {"api_key": "K", "api_secret": "S"}
    assert len(list(fy.sweep(key, {"token": "t"}, {f"S{i}": f"NSE:S{i}-EQ" for i in range(500)}, memo))[0]) == 500 and memo["prime"] is True
    assert len(list(fy.sweep(key, {"token": "t"}, {f"S{i}": f"NSE:S{i}-EQ" for i in range(7)}, memo))[0]) == 7
