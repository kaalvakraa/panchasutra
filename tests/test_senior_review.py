"""The senior review of 24 December 2026: one test for each defect it proved."""
import datetime as dt
import os
import sqlite3
import threading
import time

import numpy as np
import pandas as pd
import pytest

from lab import bars as B
from lab import brokers as LB
from lab import prices as AN
from lab import swing_live as SL
from ps import adjust as ADJ
from ps import ai_intraday as AI
from ps import chartprefs as CP
from ps import connectors as CN
from ps import data as D
from ps import files
from ps import forecast as FO
from ps import heal as HEAL
from ps import ledger as LED
from ps import live as LIVE
from ps import marketcheck as MC
from ps import paper as P
from ps import scanner as SC
from ps import scheduler as SCH
from ps import store as S
from ps.feed import budget as BG
from ps.feed import chartdata as CD
from ps.feed import hub as HB
from ps.feed import runtime as RT
from ps.feed.schema import Tick
from sm import market as M


def ist(s):
    return pd.Timestamp(s, tz=M.IST)


def day5(day, start="09:15", end="15:30", price=100.0):
    ix = pd.date_range(f"{day} {start}", f"{day} {end}", freq="5min", tz=M.IST, inclusive="left")
    return pd.DataFrame({"open": price, "high": price * 1.001, "low": price * .999, "close": price, "volume": 1000.0}, index=ix)


def daily(end, n, price=100.0):
    ix = pd.bdate_range(end=end, periods=n).tz_localize(M.IST) + pd.Timedelta(hours=9, minutes=15)
    return pd.DataFrame({"open": price, "high": price * 1.01, "low": price * .99, "close": price, "volume": 1e6}, index=ix)


def written(sym, tf, at):
    ns = int(ist(at).timestamp() * 1e9)
    os.utime(B.path(sym, tf), ns=(ns, ns))


@pytest.fixture
def clock(monkeypatch, tmp_path):
    monkeypatch.setattr(B, "ROOT", tmp_path / "bars")
    monkeypatch.setattr(ADJ, "PATH", tmp_path / "adjustments.json")
    monkeypatch.setattr(ADJ, "_MORNING", {"day": None, "seen": set()})
    monkeypatch.setattr(M, "is_trading_day", lambda d, hol=None: d.weekday() < 5)
    for k, v in (("BARS", {}), ("_FEED", {"t": 0.0}), ("_WM", {"t": 0.0})):
        monkeypatch.setattr(LIVE, k, v)
    monkeypatch.setattr(AN, "HUB", {})

    def at(s):
        t = ist(s)
        monkeypatch.setattr(M, "now_ist", lambda: t.to_pydatetime())
        monkeypatch.setattr(time, "time", lambda: t.timestamp())
        return t.timestamp()
    at.patch = monkeypatch
    return at


@pytest.fixture
def book(clock, monkeypatch, tmp_path):
    monkeypatch.setattr(P, "DB", tmp_path / "paper.db")
    monkeypatch.setattr(P, "PATH", tmp_path / "paper.json")
    monkeypatch.setattr(P, "BACKUPS", tmp_path / "backups")
    for k, v in (("_STATE", {**P._STATE, "conn": None, "db": None, "doc": None, "saved": {}, "events": [], "backup_day": None}), ("_MARK", {}), ("_LATE", {}), ("_UNSURE", {})):
        monkeypatch.setattr(P, k, v)
    monkeypatch.setattr(P, "_ensure_loop", lambda: None)
    monkeypatch.setattr(P, "_make_live", lambda s: None)
    monkeypatch.setattr(P.COST, "slippage_pct", lambda s, t=None: (0.0, "none"))
    q = {}
    monkeypatch.setattr(P, "broker_quote", lambda s, _checked=False: q.get(s))

    def price(ltp, **k):
        q["ABC"] = {"ltp": ltp, "prev": 100.0, "t": time.time(), "recv": time.time(), "src": "polled", **k}
    clock.price, clock.q = price, q
    yield clock
    if P._STATE["conn"] is not None:
        P._STATE["conn"].close()


def trade():
    return P._doc()["trades"][0]


# ------------------------------------------------------------------------------------------ paper trading
@pytest.mark.parametrize("price,stop,target,opens", [(100, 98, 104, 92), (106, 104, 110, 112)])
def test_an_order_the_opening_price_jumped_past_its_stop_or_target_is_not_filled(book, price, stop, target, opens):
    book("2026-12-22 18:00")
    book.price(103)
    P.place({"symbol": "ABC", "side": "buy", "qty": 100, "price": price, "stop": stop, "target": target, "product": "delivery"})
    book("2026-12-23 09:15:02")
    book.price(opens, open=opens, high=opens, low=opens)
    P.step()
    assert trade()["status"] == "cancelled" and "already passed" in trade()["note"] and not trade().get("pnl")


@pytest.mark.parametrize("stored", [True, False])
def test_a_bonus_overnight_is_not_a_loss(book, stored):
    if stored:
        B.save("ABC", "1d", daily("2026-12-22", 60, 1000.0))
    book("2026-12-22 11:00")
    book.price(1000.0, prev=1000.0)
    P.place({"symbol": "ABC", "side": "buy", "qty": 20, "stop": 950, "target": 1100, "product": "delivery"})
    book("2026-12-22 15:25")
    book.price(1001.0, prev=1000.0)
    P.step()
    now = book("2026-12-23 09:15:02")
    book.price(501.0, prev=500.0, open=500.0, high=502.0, low=500.0)
    AN.HUB["ABC"] = {"ltp": 501.0, "prev": 500.0, "rt": now}
    P.step()
    t = trade()
    assert t["status"] == "open" and t["qty"] == 40 and t["fill_price"] == 500.0 and (t["stop"], t["target"]) == (475.0, 550.0)
    assert "Split or bonus" in t["note"]
    P.step()
    assert trade()["qty"] == 40                                       # once


def test_a_fall_is_not_a_bonus(book):
    """The app closed at 11:00 (or for two evenings) and the stock fell by a fifth: neither the trade nor the history changes."""
    B.save("ABC", "1d", daily("2026-12-21", 60, 1000.0))               # stored two sessions ago
    written("ABC", "1d", "2026-12-21 18:00")
    book.patch.setattr(P.D, "fetch", lambda *a: False)
    book("2026-12-21 11:00")
    book.price(1000.0, prev=1000.0)
    P.place({"symbol": "ABC", "side": "buy", "qty": 100, "stop": 700, "product": "delivery"})
    P.step()
    for at, status in (("2026-12-23 09:15:02", "open"), ("2026-12-23 09:19", "open")):
        now = book(at)
        book.price(801.0, prev=800.0, open=800.0, high=802.0, low=799.0)
        AN.HUB["ABC"] = {"ltp": 801.0, "prev": 800.0, "rt": now}
        P.step()
        assert trade()["qty"] == 100 and trade()["stop"] == 700 and trade()["status"] == status
    assert D._load("ABC", "1d")["close"].iloc[-1] == 1000.0 and not ADJ._read()


def test_a_stop_is_never_ignored_for_long_when_it_cannot_be_told(book):
    B.save("ABC", "1d", daily("2026-12-22", 60, 1000.0))
    written("ABC", "1d", "2026-12-22 18:00")
    book.patch.setattr(P.D, "fetch", lambda *a: False)
    book("2026-12-22 11:00")
    book.price(1000.0, prev=1000.0)
    P.place({"symbol": "ABC", "side": "buy", "qty": 10, "stop": 950, "product": "delivery"})
    for at, status in (("09:15:02", "open"), ("09:16", "open"), ("09:18:30", "closed")):
        book("2026-12-23 " + at)
        book.price(690.0, prev=None, open=700.0, high=700.0, low=690.0)      # this broker never says yesterday's close
        P.step()
        assert trade()["status"] == status
    assert trade()["exit_price"] == 700.0


def test_a_stop_entry_past_its_own_target_is_not_filled(book):
    book("2026-12-23 10:00")
    book.price(98.0)
    P.place({"symbol": "ABC", "side": "buy", "qty": 100, "price": 100, "stop": 96, "target": 104, "product": "delivery"})
    P._MARK.clear()                                                    # the app was restarted; the price ran away meanwhile
    book("2026-12-23 11:00")
    book.price(110.0)
    P.step()
    assert trade()["status"] == "cancelled" and "target was already passed" in trade()["note"]


def test_a_late_close_waits_for_the_internet_and_asks_far_enough_back(book, monkeypatch):
    book("2026-12-01 11:00")
    book.price(100.0)
    P.place({"symbol": "ABC", "side": "buy", "qty": 10, "product": "intraday"})
    B.save("ABC", "5m", day5("2026-12-01", end="11:00", price=150.0))
    asked, up = [], [False]

    def fetch(sym, tf, rng, log=print):
        asked.append(rng)
        if up[0]:
            B.save("ABC", "5m", day5("2026-12-01", price=100.0))
        return up[0]
    monkeypatch.setattr(P.D, "fetch", fetch)
    base = ist("2026-12-23 10:00").timestamp()
    book.q.clear()
    for k in range(8):                                                 # eight minutes without internet: still waiting
        book(str(pd.Timestamp(base + k * 61, unit="s", tz="UTC").tz_convert(M.IST).tz_localize(None)))
        P.step()
        for _ in range(100):
            if not P._LATE.get(1, {}).get("busy"):
                break
            threading.Event().wait(0.01)
    assert trade()["status"] == "open" and "Waiting for that day" in trade()["wait"] and set(asked) == {"60d"}
    up[0] = True
    for k in (9, 10):
        book(str(pd.Timestamp(base + k * 61, unit="s", tz="UTC").tz_convert(M.IST).tz_localize(None)))
        P.step()
        threading.Event().wait(0.1)
    assert trade()["status"] == "closed" and trade()["exit_price"] == 100.0


def test_a_real_crash_is_not_taken_for_a_split(book):
    B.save("ABC", "1d", daily("2026-12-22", 60, 1000.0))
    book("2026-12-22 11:00")
    book.price(1000.0, prev=1000.0)
    P.place({"symbol": "ABC", "side": "buy", "qty": 20, "stop": 950, "product": "delivery"})
    now = book("2026-12-23 09:15:02")
    book.price(500.0, prev=1000.0, open=500.0, high=500.0, low=500.0)
    AN.HUB["ABC"] = {"ltp": 500.0, "prev": 1000.0, "rt": now}
    P.step()
    assert trade()["status"] == "closed" and trade()["pnl"] < -9900


def test_the_square_off_never_uses_a_price_from_before_the_app_was_closed(book, monkeypatch):
    B.save("ABC", "5m", day5("2026-12-22", end="10:00", price=101.0))
    book("2026-12-22 09:50")
    book.price(101.0)
    P.place({"symbol": "ABC", "side": "buy", "qty": 10, "product": "intraday"})
    asked = []

    def fetch(sym, tf, rng, log=print):                               # the whole day arrives with the next download
        asked.append(sym)
        B.save("ABC", "5m", day5("2026-12-22", price=85.0))
    monkeypatch.setattr(P.D, "fetch", fetch)
    P._MARK.clear()
    book("2026-12-23 09:20")
    book.q.clear()
    P.step()
    for _ in range(100):
        if asked and not P._LATE.get(1, {}).get("busy"):
            break
        threading.Event().wait(0.02)
    P.step()
    assert trade()["status"] == "closed" and trade()["exit_price"] == 85.0 and asked == ["ABC"]


def test_a_pc_that_slept_through_1520_does_not_use_the_old_price(book):
    old = book("2026-12-23 11:00")
    book.price(200.0)
    P.place({"symbol": "ABC", "side": "buy", "qty": 10, "product": "intraday"})
    book("2026-12-23 15:25")
    book.q["ABC"].update(t=old, recv=old)
    P.step()
    assert trade()["status"] == "open"                                # that day's candles will tell the price of 15:20


def test_the_first_price_of_a_day_does_not_carry_yesterdays_open(clock):
    clock("2026-12-22 15:00")
    AN._store("ABC", {"ltp": 105.0, "open": 101.0, "high": 106.0, "low": 100.0, "prev": 99.0}, "poll", "kotak")
    clock("2026-12-23 09:15:03")
    AN._store("ABC", {"ltp": 106.0}, "poll", "kotak")
    k = AN.HUB["ABC"]
    assert k["ltp"] == 106.0 and not any(k.get(a) for a in ("open", "high", "low", "prev"))
    AN._store("ABC", {"open": 105.5, "prev": 105.0}, "poll", "kotak")
    assert AN.HUB["ABC"]["open"] == 105.5


def test_figures_from_before_the_open_do_not_count_as_todays(clock):
    clock("2026-12-23 08:45")
    AN._store("ABC", {"ltp": 105.0, "open": 101.0, "high": 106.0, "low": 100.0, "prev": 104.0}, "poll", "kotak")
    clock("2026-12-23 09:15:03")
    AN._store("ABC", {"ltp": 106.0}, "poll", "kotak")
    assert not any(AN.HUB["ABC"].get(a) for a in ("open", "high", "low")) and AN.HUB["ABC"]["prev"] == 104.0


def test_the_day_change_is_from_yesterdays_close(clock):
    d = daily("2026-12-23", 5)
    d["close"] = [90.0, 95.0, 98.0, 100.0, 110.0]
    B.save("ABC", "1d", d)
    B.save("ABC", "5m", day5("2026-12-24", end="11:00", price=110.0))
    clock("2026-12-24 11:16")
    assert P._last_close("ABC")["prev"] == 110.0


def test_a_stop_at_the_cost_of_the_trade_covers_the_cost(book):
    book("2026-12-23 10:00")
    book.price(1000.0)
    P.place({"symbol": "ABC", "side": "buy", "qty": 40, "stop": 990, "product": "intraday"})
    for x in (1005, 1009, 1012, 1015):
        book.price(float(x))
        P.step()
    assert trade()["trail_from"]["moved"] and trade()["stop"] > 1000
    book.price(trade()["stop"] - 0.05)
    P.step()
    assert trade()["status"] == "closed" and trade()["pnl"] >= -1.5


def test_a_refused_save_leaves_no_ghost_trade(book, monkeypatch):
    book("2026-12-23 10:00")
    book.price(100.0)
    P.place({"symbol": "ABC", "side": "buy", "qty": 1, "product": "delivery"})
    real = P._conn()

    class Full:
        def execute(self, q, *a):
            if q == "COMMIT":
                real.execute("ROLLBACK")
                raise sqlite3.OperationalError("database or disk is full")
            return real.execute(q, *a)

        def executemany(self, *a):
            return real.executemany(*a)
    with monkeypatch.context() as m:
        m.setattr(P, "_conn", lambda: Full())
        with pytest.raises(ValueError, match="disk full"):
            P.place({"symbol": "ABC", "side": "buy", "qty": 1, "product": "delivery"})
    assert len(P._doc()["trades"]) == 1


# ------------------------------------------------------------------------------------------ readings of this moment
def test_ai_picks_read_the_live_candles_and_an_old_one_is_no_signal(clock, monkeypatch):
    syms = ["AAA", "BBB", "CCC"]
    for s in syms:
        old = [day5(d) for d in ("2026-12-21", "2026-12-22", "2026-12-23")]
        B.save(s, "5m", pd.concat([*old, day5("2026-12-24", end="09:40")]))
    t = clock("2026-12-24 13:00:05")
    monkeypatch.setattr(AI, "_symbols", lambda: syms)
    monkeypatch.setattr(AI.X, "predict", lambda m, x: np.full(len(x), 0.9))
    monkeypatch.setattr(AI, "_why", lambda *a: [])
    monkeypatch.setattr(M, "market_status", lambda now=None: "open")
    m = {"models": {"long": 1, "short": 1}, "threshold": {"long": 0.5, "short": 0.5}}
    d = AI._read_all(m, pd.Timestamp(M.now_ist()))
    assert d["signals"] == 0 and "too long ago" in d["note"]           # nothing but the morning's file
    start = int(ist("2026-12-24 09:40").timestamp())
    for s in syms:
        LIVE.BARS[s] = {k: [90.0, 90.1, 89.9, 90.0, 50.0] for k in range(start, int(t) - 5, 60)}
    LIVE._FEED["t"] = t
    d = AI._read_all(m, pd.Timestamp(M.now_ist()))
    assert d["bar"].startswith("2026-12-24T12:5") and d["signals"] == 3 and d["picks"][0]["price"] == 90.0
    for k in [k for k in LIVE.BARS["CCC"] if k > t - 500]:              # one stock without a trade in the last minutes
        del LIVE.BARS["CCC"][k]
    assert len(AI._read_all(m, pd.Timestamp(M.now_ist()))["picks"]) == 3


def test_the_candle_the_app_opened_in_is_whole_in_the_scan(clock):
    d = pd.concat([day5("2026-12-23"), day5("2026-12-24", end="10:05")])
    B.save("ABC", "5m", d)
    ix = pd.date_range("2026-12-24 10:02", "2026-12-24 10:12", freq="1min", tz=M.IST)
    live = pd.DataFrame({"open": 100.0, "high": 110.0, "low": 100.0, "close": 108.0, "volume": 10.0}, index=ix)
    m5 = D.intraday_5m("ABC", live)
    assert m5.loc[ist("2026-12-24 10:00"), ["high", "close"]].tolist() == [110.0, 108.0]


# ------------------------------------------------------------------------------------------ unfinished days
def test_a_daily_candle_stored_before_the_close_is_not_that_days_close(clock):
    for s in ("ABC", "NIFTY"):
        B.save(s, "1d", daily("2026-12-24", 300))
        written(s, "1d", "2026-12-24 11:00")
    clock("2026-12-24 16:15")
    day = dt.date(2026, 12, 24)
    assert D.eod_coverage(["ABC"], day) == (0, 1, ["ABC"])
    assert MC._closed(D._load("NIFTY", "1d"), M.now_ist(), "NIFTY").index[-1].date() == dt.date(2026, 12, 23)
    assert LED._after_signal(D._load("ABC", "1d"), "2026-12-22", M.now_ist(), "ABC").index[-1].date() == dt.date(2026, 12, 23)
    for s in ("ABC", "NIFTY"):
        written(s, "1d", "2026-12-24 15:50")
    assert D.eod_coverage(["ABC"], day) == (1, 1, [])


def test_a_scan_in_the_first_minutes_after_the_close_does_not_count(clock, monkeypatch):
    day = dt.date(2026, 12, 24)
    for at, done in (("15:32", False), ("15:46", True)):
        monkeypatch.setattr(S, "latest_scan", lambda k, d=None, at=at: {"id": 1, "started": ist(f"2026-12-24 {at}").timestamp(), "as_of": "2026-12-24"})
        assert SCH.eod_done(day) is done
    monkeypatch.setattr(S, "latest_scan", lambda k, d=None: None)
    monkeypatch.setattr(SC, "settings", lambda: {"eod_time": "15:30"})
    assert not SCH._eod_due(ist("2026-12-24 15:35")) and SCH._eod_due(ist("2026-12-24 15:45"))


def test_a_missed_evening_is_made_up_for_outside_market_hours(monkeypatch):
    monkeypatch.setattr(M, "is_trading_day", lambda d, hol=None: d.weekday() < 5 and str(d) != "2026-12-25")
    scans = {"2026-12-21": {"id": 1, "started": ist("2026-12-21 16:20").timestamp(), "as_of": "2026-12-21"}}
    monkeypatch.setattr(S, "latest_scan", lambda k, d=None: scans.get(d) if d else max(scans.values(), key=lambda x: x["started"]))
    f = lambda s: SCH.missed_evening(ist(s))                          # noqa: E731
    assert f("2026-12-22 08:30") is None                               # Monday evening's is there
    assert f("2026-12-23 08:30") == dt.date(2026, 12, 22)
    assert f("2026-12-23 11:00") is None                               # not while the market trades
    assert f("2026-12-26 11:00") == dt.date(2026, 12, 24)              # Saturday, after a holiday
    scans["2026-12-24"] = {"id": 2, "started": ist("2026-12-26 11:05").timestamp(), "as_of": "2026-12-24"}
    assert f("2026-12-26 11:10") is None


def test_the_swing_list_waits_for_closing_prices(clock, monkeypatch):
    got = []

    def download(sym, tf):
        got.append(M.now_ist().strftime("%H:%M"))
        d = daily("2026-12-24", 300)
        d.iloc[-1, 3] = 104.0 if len(got) == 1 else 96.0
        return d
    monkeypatch.setattr(B, "download", download)
    clock("2026-12-24 10:30")
    assert SL._load("ABC").index[-1].date() == dt.date(2026, 12, 23)
    written("ABC", "1d", "2026-12-24 10:30")
    clock("2026-12-24 16:00")
    SL._load("ABC")
    written("ABC", "1d", "2026-12-24 16:00")
    assert SL._load("ABC")["close"].iloc[-1] == 96.0 and got == ["10:30", "16:00"]


def test_the_five_day_list_is_worked_out_again_after_the_evening_scan(clock, monkeypatch):
    B.save("RELIANCE", "1d", daily("2026-12-24", 5))
    clock("2026-12-24 16:20")
    ids = [1]
    monkeypatch.setattr(S, "latest_scan", lambda k, d=None: {"id": ids[0]})
    a = FO._today_key({"trained": "x"})
    ids[0] = 2
    assert FO._today_key({"trained": "x"}) != a


# ------------------------------------------------------------------------------------------ the signals' record
def _sig(**k):
    return {"id": 1, "kind": "intraday", "symbol": "ABC", "day": "2026-12-23", "direction": "long", "entry": 100.05, "stop": 98.0, "target": 105.0,
            "price": 100.0, "qty": 10, "bar_close": "2026-12-23 09:30:00+05:30", "bar_time": None, **k}


def test_an_outcome_waits_for_the_whole_day(clock):
    clock("2026-12-23 16:20")
    B.save("ABC", "5m", day5("2026-12-23", end="10:20"))
    assert LED._resolve_plan(_sig(entry=100.05), dt.date(2026, 12, 23), M.now_ist()) is None
    whole = day5("2026-12-23")
    whole.loc[ist("2026-12-23 11:00"), "low"] = 97.0
    B.save("ABC", "5m", whole)
    assert LED._resolve_plan(_sig(), dt.date(2026, 12, 23), M.now_ist())["result"] == "stop"


def test_an_outcome_after_a_bonus_is_measured_on_one_scale(clock):
    clock("2026-12-30 18:00")
    B.save("ABC", "1d", daily("2026-12-30", 60, 500.0))                # the stored candles are on the new scale
    written("ABC", "1d", "2026-12-30 17:00")
    ADJ.record("ABC", "2026-12-24", 0.5, "test", ["1d"])
    for side in ("long", "short"):
        o = LED._resolve_days(_sig(kind="eod", day="2026-12-22", price=1000.0, entry=1010.0, stop=955.0, direction=side), 3, M.now_ist())
        assert abs(o["ret_pct"]) < 0.01, side


def test_a_quiet_stock_gets_its_outcome_once_the_day_was_stored_after_the_close(clock):
    clock("2026-12-23 18:00")
    B.save("ABC", "5m", day5("2026-12-23", end="14:50"))                # no trade after 14:50
    written("ABC", "5m", "2026-12-23 14:52")
    assert LED._resolve_plan(_sig(entry=100.05), dt.date(2026, 12, 23), M.now_ist()) is None
    written("ABC", "5m", "2026-12-23 16:20")
    assert LED._resolve_plan(_sig(entry=100.05), dt.date(2026, 12, 23), M.now_ist())["result"] == "time"


# ------------------------------------------------------------------------------------------ split mornings and charts
def test_a_split_morning_puts_the_stored_candles_on_todays_scale(clock):
    for s in ("BON", "PLAIN", "CRASH"):
        B.save(s, "1d", daily("2026-12-23", 60, 1000.0))
        B.save(s, "5m", day5("2026-12-23", price=1000.0))
    now = clock("2026-12-24 09:20")
    AN.HUB.update({"BON": {"ltp": 503.0, "prev": 500.0, "rt": now}, "PLAIN": {"ltp": 1010.0, "prev": 1000.0, "rt": now},
                   "CRASH": {"ltp": 500.0, "prev": 1000.0, "rt": now}})
    assert ADJ.morning(log=lambda *_: None) == ["BON"]
    assert D._load("BON", "1d")["close"].iloc[-1] == 500.0 and D._load("BON", "5m")["close"].iloc[-1] == 500.0
    assert D._load("PLAIN", "1d")["close"].iloc[-1] == D._load("CRASH", "1d")["close"].iloc[-1] == 1000.0
    assert ADJ.morning(log=lambda *_: None) == [] and ADJ.factor_since("BON", "2026-12-23") == 0.5
    assert ADJ.factor_since("BON", "2026-12-24") == 1.0


def test_an_unadjusted_download_does_not_undo_a_recorded_split(clock):
    clock("2026-12-24 18:00")
    raw = daily("2026-12-24", 61, 1000.0)                              # Yahoo has not adjusted yet: only today is on the new scale
    raw.iloc[-1, :4] = [500.0, 505.0, 495.0, 500.0]
    B.save("ABC", "1d", daily("2026-12-23", 60, 500.0))                # put right in the morning
    ADJ.record("ABC", "2026-12-24", 0.5, "broker's previous close", ["1d"])
    ADJ.save("ABC", "1d", raw)
    assert set(D._load("ABC", "1d")["close"].round(2)) == {500.0} and ADJ.factor_since("ABC", "2026-12-01") == 0.5
    from ps import nse as N
    N.merge("ABC", raw.iloc[-40:])                                     # NSE's days are never adjusted
    assert set(D._load("ABC", "1d")["close"].round(2)) == {500.0} and ADJ.factor_since("ABC", "2026-10-01") == 0.5


@pytest.fixture
def chart(monkeypatch, tmp_path):
    monkeypatch.setattr(CD, "DB", tmp_path / "chart.db")
    for k in ("_LAST", "_GOT", "_FAILED", "_BUSY"):
        monkeypatch.setattr(CD, k, {})
    monkeypatch.setattr(CD, "_FULL", set())
    monkeypatch.setattr(CD, "_CHECKED", set())
    monkeypatch.setattr(AN, "history_broker", lambda: LB.ALL["fyers"])
    return tmp_path


DAY = 86400


def test_a_split_does_not_stay_on_the_chart(chart):
    now = 1798000000 // DAY * DAY
    scale = [1000.0]
    ask = lambda s, tf, a, z: [[t, scale[0], scale[0], scale[0], scale[0], 1] for t in range(-(-a // DAY) * DAY, z + 1, DAY)]      # noqa: E731
    CD.broker_history("ABC", "1d", now, ask)
    scale[0] = 500.0
    rows = CD.broker_history("ABC", "1d", now + DAY, ask)
    assert {r[4] for r in rows} == {500.0} and len(rows) > 3000


def test_a_damaged_chart_cache_is_replaced(chart):
    now = 1798000000 // DAY * DAY
    ask = lambda s, tf, a, z: [[t, 1, 1, 1, 1, 1] for t in range(-(-a // DAY) * DAY, z + 1, DAY)]      # noqa: E731
    assert CD.broker_history("ABC", "1d", now, ask)
    CD.DB.write_bytes(b"\0" * 8192)
    assert len(CD.broker_history("ABC", "1d", now + 10, ask)) > 3000


@pytest.mark.parametrize("error,again", [("Could not reach FYERS (URLError). Check your internet connection.", True), ("FYERS asked to slow down (too many requests). Trying again in a moment.", True),
                                         ("FYERS answered with an error: Invalid symbol provided", False)])
def test_a_lost_connection_is_tried_again_soon_a_refusal_is_not(chart, error, again):
    n = []

    def ask(*a):
        n.append(1)
        raise ValueError(error)
    CD.broker_history("ABC", "1d", 1798000000, ask)
    CD.broker_history("ABC", "1d", 1798000000 + CD.RETRY_S, ask)
    assert (len(n) == 2) is again


# ------------------------------------------------------------------------------------------ files
def test_a_settings_file_held_by_another_program_is_never_written_over(tmp_path, monkeypatch):
    import pathlib
    for mod, name in ((SC, "SETTINGS"), (CP, "FILE"), (CN, "FILE")):
        monkeypatch.setattr(mod, name, tmp_path / f"{mod.__name__}.json")
    monkeypatch.setattr(SC, "_SET", {"key": None, "d": None, "looked": 0.0, "ver": 0})
    monkeypatch.setattr(files, "WAIT", 0.05)
    SC.save_settings({"disabled": [3, 7]})
    CP.save({"layers": [CP.LAYERS[0]]})
    CN.FILE.write_text('{"connectors": [{"name": "mine", "url": "https://x.example/mcp"}]}')
    before = {f: f.read_bytes() for f in tmp_path.glob("*.json")}
    real, held = pathlib.Path.read_text, [True]

    def read_text(self, *a, **k):
        if held[0] and self in before:
            raise PermissionError(13, "in use")
        return real(self, *a, **k)
    monkeypatch.setattr(pathlib.Path, "read_text", read_text)
    SC._SET.update(looked=0.0, key=None)
    assert SC.settings()["disabled"] == [3, 7]                         # what was known stays
    for save in (lambda: SC.save_settings({"notify_sound": True}), lambda: CP.save({"type": CP.TYPES[0]}), lambda: CN.remove("other")):
        with pytest.raises(OSError):
            save()
    held[0] = False
    assert {f: f.read_bytes() for f in before} == before


def test_a_damaged_database_is_set_aside_and_the_backup_used(tmp_path):
    db, good, bad = tmp_path / "paper.db", tmp_path / "paper-2026-12-23.db", tmp_path / "paper-2026-12-24.db"
    c = sqlite3.connect(good)
    c.execute("CREATE TABLE t (x)")
    c.execute("INSERT INTO t VALUES (7)")
    c.commit()
    c.close()
    bad.write_bytes(b"\0" * 4096)
    assert files.sound_db(db) is None and files.sound_db(good) is None
    db.write_bytes(b"\0" * 8192)
    assert "restored the copy paper-2026-12-23.db" in files.sound_db(db, [good, bad])
    c = sqlite3.connect(db)
    assert c.execute("SELECT x FROM t").fetchone() == (7,)
    c.close()
    assert (tmp_path / "paper.db.damaged").exists()


def test_paper_trading_comes_back_from_its_backup(book):
    book("2026-12-23 10:00")
    book.price(100.0)
    P.place({"symbol": "ABC", "side": "buy", "qty": 3, "product": "delivery"})
    P.backup()
    P._STATE["conn"].execute("PRAGMA wal_checkpoint(TRUNCATE)")
    P._STATE["conn"].close()
    P._STATE.update(conn=None, doc=None, db=None, saved={})
    P.DB.write_bytes(b"\0" * 8192)
    assert trade()["qty"] == 3 and "restored" in P.NOTICE["damaged"]
    P.NOTICE["damaged"] = None


def test_the_scheduler_starts_without_paper_trading(monkeypatch, tmp_path):
    class Enough(BaseException):
        pass
    monkeypatch.setattr(S, "DB", tmp_path / "p.db")
    S.DB.write_bytes(b"\0" * 8192)
    monkeypatch.setattr(S, "_READY", False)
    monkeypatch.setattr(SCH, "_start_feed", lambda log: None)
    monkeypatch.setattr(P, "start", lambda: (_ for _ in ()).throw(sqlite3.DatabaseError("file is not a database")))
    monkeypatch.setattr(SCH, "_bg", lambda *a, **k: None)
    monkeypatch.setattr(SCH.D, "universe", lambda *a: (_ for _ in ()).throw(Enough()))
    monkeypatch.setattr(LIVE.AN, "STREAM_PRIORITY", {"fn": None})
    monkeypatch.setattr(LIVE.AN, "STREAM_FIRST", {"fn": None})
    with pytest.raises(Enough):                                        # it got past both damaged files
        SCH.run(log=lambda *_: None)
    assert (tmp_path / "p.db.damaged").exists()


# ------------------------------------------------------------------------------------------ requests, logins, clock
def test_a_scans_check_does_not_wait_for_the_bulk_download():
    clk = [1798104600.0]
    b = BG.Budget("fyers", "standard", clock=lambda: clk[0])
    done, polls = 0, 0
    while done < 12 and clk[0] < 1798104600 + 300:
        b.take("backfill")
        if int(clk[0] * 4) % 24 == 0:
            polls += b.take("poll")
        done += b.take("verify")
        clk[0] += 0.25
    assert done == 12 and clk[0] - 1798104600 < 30


@pytest.mark.parametrize("bid,cap,secs", [("upstox", 2000, 1800), ("angel", 5000, 3600)])
def test_the_long_limits_hold(bid, cap, secs):
    clk = [1798104600.0]
    b = BG.Budget(bid, clock=lambda: clk[0])
    n = 0
    while clk[0] < 1798104600 + secs - 1:
        while b.take("poll"):
            n += 1
        clk[0] += 1
    assert 0.7 * cap < n < cap
    again = BG.Budget(bid, clock=lambda: clk[0])                       # and a restart does not start it anew
    again.load(b.state())
    assert not again.take("poll")


def test_a_login_goes_through_after_two_429s():
    b = BG.Budget("angel", clock=lambda: 1798104600.0)
    b.on_429()
    b.on_429()
    assert b.frozen() and not b.take("poll") and b.take("login") and b.wait("login") < 5
    seen = []

    class Broker:
        def login(self, keys):
            seen.append(RT.CALL_KIND[threading.get_ident()][0])
            return "ok"
    assert AN._login(Broker(), {}) == "ok" and seen == ["login"]


def test_prices_are_asked_for_again_at_0855(clock):
    for at, want in (("08:50:00", 301), ("08:54:30", 31), ("03:00:00", 21301)):
        clock(f"2026-12-24 {at}")
        assert AN._until_open() == want
    clock("2026-12-24 16:00:00")
    assert AN._until_open() == float("inf")


@pytest.mark.parametrize("now,trade", [("2026-12-24 08:39", "2026-12-23 15:29"), ("2026-12-24 09:10", "2026-12-24 09:07"), ("2026-12-24 18:00", "2026-12-24 15:29")])
def test_an_old_trade_is_not_a_wrong_clock(now, trade):
    hub = type(HB.HUB)(clock=lambda: ist(now).timestamp())
    for i in range(5):
        hub._note_lag(Tick(f"S{i}", 100, exchange_ts=ist(trade).timestamp() + i, recv_ts=ist(now).timestamp(), source="angel"))
    assert hub.clock_off() == 0.0


def test_charts_and_logins_go_ahead_of_downloads_in_the_long_window():
    clk = [1798104600.0]
    b = BG.Budget("upstox", clock=lambda: clk[0])
    while clk[0] < 1798104600 + 900:
        while b.take("backfill"):
            pass
        clk[0] += 1
    assert not b.take("backfill") and b.take("chart") and b.take("login")


@pytest.mark.parametrize("off", [0, 90, 180, -180])
def test_a_wrong_pc_clock_does_not_stop_the_live_candles(clock, monkeypatch, off):
    true = ist("2026-12-24 11:00:00").timestamp()
    now = [true + off - 300]
    hub = type(HB.HUB)()
    monkeypatch.setattr(HB, "HUB", hub)
    monkeypatch.setattr(hub, "clock", lambda: now[0], raising=False)
    monkeypatch.setattr(LIVE, "_Q", type(LIVE._Q)())
    for i in range(300):
        now[0] = true - 300 + i + off + 0.3
        t = Tick("AAA", 100 + i % 7 * .1, exchange_ts=true - 300 + i, recv_ts=now[0], source="angel")
        hub._note_lag(t)
        LIVE._Q.append(t)
    assert abs(hub.clock_off() - off) < 1.5
    assert all(abs((k.recv_ts - k.ts) - hub.clock_off()) < 120 for k in LIVE._Q)
    HEAL.reset()
    HEAL.watch(now=now[0], snapshot={"AAA": {"t": true - 1}}, market_open=True, broker_on=True, reconnect=lambda: None)
    assert HEAL.SOURCES["broker"]["state"] == "ok"
    told = [e for e in HEAL.EVENTS if e["kind"] == "pc_clock"]
    assert bool(told) is (abs(off) >= 45) and (not told or ("fast" if off > 0 else "slow") in told[0]["what"])
    HEAL.reset()
