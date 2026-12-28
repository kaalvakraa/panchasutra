"""Paper trades with several targets, parts sold, trailing stops and days the app was closed."""
import csv
import json
import random
import sqlite3
import time

import numpy as np
import pandas as pd
import pytest

from ps import api as API
from ps import costs as COST
from ps import data as D
from ps import levels as L
from ps import paper as P
from ps import plan as PLAN
from sm import market as M

B = D.B


def ist(s):
    return pd.Timestamp(s, tz=M.IST)


@pytest.fixture
def book(monkeypatch, tmp_path):
    """book("2026-12-23 11:00") sets the clock, book.price(101) the live price; book.go(101, 102) checks after each price."""
    for k, v in (("DB", tmp_path / "paper.db"), ("PATH", tmp_path / "paper.json"), ("BACKUPS", tmp_path / "backups"), ("EXPORTS", tmp_path / "exports"),
                 ("_STATE", {**P._STATE, "conn": None, "db": None, "doc": None, "saved": {}, "events": [], "backup_day": None})):
        monkeypatch.setattr(P, k, v)
    for k in ("_MARK", "_LATE", "_UNSURE", "_SAVED_AT", "_REPLAY_AT", "_WAIT_DAYS", "_CANDLES", "_QUOTES", "_WAIT_FIVE", "_AT_CLOSE"):
        monkeypatch.setattr(P, k, {})
    monkeypatch.setattr(B, "ROOT", tmp_path / "bars")
    monkeypatch.setattr(P, "_ensure_loop", lambda: None)
    monkeypatch.setattr(P, "_make_live", lambda s: None)
    monkeypatch.setattr(P, "_new_scale", lambda t, q, today: False)
    monkeypatch.setattr(P.D, "fetch", lambda *a, **k: False)
    monkeypatch.setattr(M, "holidays", lambda: set())
    monkeypatch.setattr(M, "is_trading_day", lambda d, hol=None: d.weekday() < 5)
    monkeypatch.setattr(COST, "turnover", lambda s, today=None: None)
    q, now = {}, [ist("2026-12-23 11:00")]
    monkeypatch.setattr(P, "broker_quote", lambda s, _checked=False: q.get(s))
    monkeypatch.setattr(M, "now_ist", lambda: now[0].to_pydatetime())
    monkeypatch.setattr(time, "time", lambda: now[0].timestamp())

    class Book:
        candles = None

        def __call__(self, s):
            now[0] = ist(s)

        def wait(self, seconds):
            now[0] += pd.Timedelta(seconds=seconds)

        def price(self, ltp, sym="ABC", **k):
            t = now[0].timestamp()
            q[sym] = {"ltp": float(ltp), "prev": 100.0, "t": t, "recv": t, "src": "polled", **k}

        def go(self, *prices, **k):
            for x in prices:
                self.wait(1)
                self.price(x, **k)
                P.step()

        def buy(self, **k):
            body = {"symbol": "ABC", "side": "buy", "qty": 10, "stop": 95, "product": "delivery", "trail": {"mode": "off"}, **k}
            return P.place(body)["id"]

        def restart(self):
            P._save()
            for x in (P._MARK, P._SAVED_AT, P._REPLAY_AT, P._WAIT_DAYS, P._CANDLES, P._WAIT_FIVE, P._AT_CLOSE):
                x.clear()
            P._STATE["doc"] = None

        def daily(self, rows, at="2026-12-31 18:00"):
            """{day: (open, high, low, close)} as the stored daily candles, written at `at`."""
            ix = pd.DatetimeIndex([ist(d + " 09:15") for d in rows])
            B.save("ABC", "1d", pd.DataFrame(list(rows.values()), columns=["open", "high", "low", "close"], index=ix, dtype=float).assign(volume=1e6))
            ns = int(ist(at).timestamp() * 1e9)
            import os
            os.utime(B.path("ABC", "1d"), ns=(ns, ns))

        def five(self, rows, day="2026-12-23", at=None):
            """{"11:05": (open, high, low, close)} as the stored 5-minute candles of a day, downloaded at `at` (else long after)."""
            import os
            ix = pd.DatetimeIndex([ist(f"{day} {t}") for t in rows])
            B.path("ABC", "5m").parent.mkdir(parents=True, exist_ok=True)
            B.write(pd.DataFrame(list(rows.values()), columns=["open", "high", "low", "close"], index=ix, dtype=float).assign(volume=1e4), B.path("ABC", "5m"))
            s = ist(at or f"{day} 23:00").timestamp()
            os.utime(B.path("ABC", "5m"), (s, s))
            P.D._BARS.clear()

        def flat(self, a, b, price=100, **k):
            """Quiet candles from a to b (their starting times), with those of `k` ("t1105") in their place."""
            out = {f"{x:%H:%M}": (price,) * 4 for x in pd.date_range(f"2026-12-23 {a}", f"2026-12-23 {b}", freq="5min")}
            return {**out, **{t[1:3] + ":" + t[3:]: v for t, v in k.items()}}
    book = Book()
    book.q = q
    P.set_settings({"costs": False, "slippage": "off"})
    book.price(100)
    yield book
    if P._STATE["conn"] is not None:
        P._STATE["conn"].close()


def tr(i=1):
    return P._find(i)


def kinds(i=1):
    return [e["kind"] for e in P.journal(200, i)][::-1]


# ----------------------------------------------------------------------------- targets and parts
def test_three_targets_sell_three_parts_and_it_is_one_trade(book):
    i = book.buy(targets=[110, 120, 130], after_t1="leave")
    v = P.trade_view(tr(i))
    assert [g["qty"] for g in v["targets"]] == [4, 3, 3] and v["next_target"] == {"n": 1, "of": 3, "price": 110, "qty": 4} and v["target"] == 110
    book.go(110.5)
    v = P.view()
    o = v["open"][0]
    assert o["left"] == 6 and o["booked"] == 40 and o["pnl"] == 63 and o["total_pnl"] == 103 and o["next_target"]["n"] == 2 and o["target"] == 120
    assert o["r"] == round(103 / 50, 2)
    assert v["totals"]["realized"] == v["totals"]["realized_today"] == 40 and v["totals"]["unrealized"] == 63 and v["totals"]["invested"] == 600
    assert v["totals"]["closed"] == 0 and v["totals"]["win_rate"] is None and v["totals"]["free"] == P.free_capital() == 100000 + 40 - 600
    assert v["totals"]["day"] == pytest.approx(103)
    book.go(125, 131)
    t = tr(i)
    assert t["status"] == "closed" and [(p["qty"], p["price"], p["target"]) for p in t["parts"]] == [(4, 110, 1), (3, 120, 2), (3, 130, 3)]
    assert t["pnl"] == 40 + 60 + 90 and t["exit_price"] == 119 and t["exit_reason"] == "target 3 hit" and P.trade_view(t)["r"] == 3.8
    v = P.view()
    assert v["totals"]["closed"] == 1 and v["totals"]["win_rate"] == 100 and v["today"]["closed"] == 1 and v["today"]["pnl"] == 190
    assert kinds(i) == ["order", "filled", "part closed", "part closed", "closed"]


def test_the_stop_goes_first_for_everything_left(book):
    i = book.buy(targets=[110, 120], after_t1="leave")
    book.go(100, 111)
    book.go(100, high=121, low=94)
    book.go(101, high=122, low=93)                    # a new day high past target 2 and a new day low past the stop, in one check
    t = tr(i)
    assert [(p["qty"], p["price"], p["why"]) for p in t["parts"]] == [(5, 110, "target 1 hit"), (5, 95, "stop hit")]
    assert "stop is taken as first" in t["note"]


def test_a_day_that_opens_past_two_targets_sells_both_at_the_open(book):
    i = book.buy(targets=[110, 120, 130], after_t1="step")
    book("2026-12-24 09:15:05")
    book.price(124, open=123, high=125, low=122)
    P.step()
    t = tr(i)
    assert [(p["target"], p["price"]) for p in t["parts"]] == [(1, 123), (2, 123)] and "at the open" in t["parts"][0]["why"]
    assert t["stop"] == 110 and t["status"] == "open"                      # behind target 2: target 1


def test_a_day_that_opens_past_the_stop_ends_all_of_it_there(book):
    i = book.buy(targets=[110, 120])
    book.go(111)
    book("2026-12-24 09:15:05")
    book.price(131, open=90, high=131, low=90)
    P.step()
    assert tr(i)["status"] == "closed" and tr(i)["parts"][-1]["price"] == 90 and tr(i)["parts"][-1]["qty"] == 5


def test_a_stop_raised_by_a_target_acts_from_the_next_check(book):
    i = book.buy(targets=[110, 120], qty=10)
    book.go(100, 100)
    book.price(100, high=112, low=99)
    P.step()                                          # target 1 was touched, and the price is back at the entry
    assert tr(i)["parts"][0]["target"] == 1 if tr(i)["parts"] else True
    book.go(111)
    assert tr(i)["status"] == "open" and tr(i)["stop"] == 100
    book.go(99.5)
    t = tr(i)
    assert t["status"] == "closed" and t["parts"][-1]["price"] == 100 and t["exit_reason"] == "stop hit (moved after target 1)"


@pytest.mark.parametrize("after, one, two", [("leave", 95, 95), ("entry", 100, 100), ("step", 100, 110)])
def test_the_stop_after_each_target(book, after, one, two):
    i = book.buy(targets=[110, 120, 130], after_t1=after)
    book.go(110)
    assert tr(i)["stop"] == one
    book.go(120)
    assert tr(i)["stop"] == two


def test_the_entry_plus_costs_really_covers_them(book):
    P.set_settings({"costs": True, "slippage": "auto"})
    i = book.buy(targets=[110, 120], qty=100, product="intraday")
    book.go(110)
    assert 100 < tr(i)["stop"] < 101
    book.go(100)
    rest = tr(i)["parts"][-1]
    assert rest["pnl"] >= -0.5 and tr(i)["status"] == "closed"


def test_shares_under_a_hundred_percent_stay_until_the_stop(book):
    i = book.buy(targets=[{"price": 110, "percent": 30}], after_t1="leave")
    book.go(111, 150)
    v = P.trade_view(tr(i))
    assert v["left"] == 7 and v["target"] is None and "next_target" not in v
    book.go(94)
    assert [p["qty"] for p in tr(i)["parts"]] == [3, 7]


def test_fewer_shares_than_targets(book):
    i = book.buy(targets=[110, 120, 130], qty=2)
    assert P.trade_view(tr(i))["next_target"]["of"] == 2
    book.go(110, 120)
    assert tr(i)["status"] == "closed" and [p["qty"] for p in tr(i)["parts"]] == [1, 1]


def test_shorts_buy_back_in_parts(book):
    i = book.buy(side="sell", product="intraday", stop=105, targets=[95, 90], after_t1="entry")
    book.go(95)
    assert tr(i)["stop"] == 100 and P._left(tr(i)) == 5
    book.go(101)
    assert tr(i)["pnl"] == 25 and tr(i)["status"] == "closed"


def test_opened_again_after_1520_the_price_of_that_moment_is_not_the_1520_price(book, monkeypatch):
    book("2026-12-23 14:00:00")
    book.price(100)
    j = book.buy(product="intraday")
    book.restart()
    book("2026-12-23 15:26:00")
    book.price(112)
    P.step()
    assert tr(j)["status"] == "open"                                       # that day's candles will tell
    book.five(book.flat("13:55", "15:15", t1520=(104, 120, 80, 112)))
    book("2026-12-23 15:31:00")
    P.step()
    assert tr(j)["status"] == "closed" and tr(j)["exit_price"] == 104 and tr(j)["note"].startswith("Closed late")


def test_a_stop_passed_while_the_pc_slept_comes_before_the_square_off(book):
    book("2026-12-23 14:00:00")
    book.price(100)
    j, k = book.buy(product="intraday", targets=[130]), book.buy(product="intraday", stop=80, targets=[108, 130])
    book.price(100, high=101, low=99)
    P.step()
    book("2026-12-23 15:20:01")
    book.price(104, high=109, low=90)
    P.step()
    assert tr(j)["status"] == "open"                                       # its candles are asked for, three minutes at most
    book("2026-12-23 15:23:02")
    book.price(70, high=140, low=70)                                       # after 15:20: of no use here
    P.step()
    assert tr(j)["exit_reason"] == "stop hit" and tr(j)["exit_price"] == 95
    assert [(p["qty"], p["price"]) for p in tr(k)["parts"]] == [(5, 108), (5, 104)]


def test_closed_late_after_a_split_the_price_is_on_the_scale_of_the_fill(book, monkeypatch):
    from ps import adjust as ADJ
    book.price(100)
    j = book.buy(product="intraday")
    book("2026-12-24 09:20:00")                                            # 1:5 this morning: yesterday's candles were rescaled
    book.price(20.4)
    book.five({k: tuple(x / 5 for x in v) for k, v in book.flat("10:55", "15:15", 100, t1520=(101, 101, 101, 101)).items()})
    monkeypatch.setattr(ADJ, "_read", lambda: [{"symbol": "ABC", "ex_date": "2026-12-24", "factor": .2, "timeframes": ["1d", "5m"]}])
    P.step()
    assert tr(j)["status"] == "closed" and tr(j)["exit_price"] == 101 and tr(j)["pnl"] == 10


def test_an_intraday_stop_passed_while_the_app_was_closed_is_found_in_the_candles(book):
    i = book.buy(product="intraday", targets=[110])
    book.restart()
    book.five(book.flat("10:55", "14:10", t1300=(97, 98, 90, 92)))
    book("2026-12-23 14:30")
    book.price(104, high=105, low=90)
    P.step()
    t = tr(i)
    assert t["exit_reason"] == "stop hit" and t["exit_price"] == 95 and t["exit_time"] == "2026-12-23 13:05:00" and "worked out later from the 5-minute candles" in t["note"]
    e = next(e for e in P.journal(50, i) if e["kind"] == "missed days")
    assert e["first"] == "2026-12-23 11:00" and e["sold"] and "not_known" not in e


def test_the_missed_candles_are_taken_in_order_and_a_moved_stop_counts_from_the_next(book):
    i = book.buy(product="intraday", targets=[110, 130], trail={"mode": "percent", "value": 1, "start": "now"})
    before = tr(i)["stop"]
    # target 1 and back to the entry in one candle, then under the moved stop
    book.five(book.flat("10:55", "11:25", 104, t1105=(100, 111, 99, 108), t1115=(103, 104, 99, 101)))
    book("2026-12-23 11:45")
    book.price(101, high=111, low=99)
    P.step()
    assert before == 95 and [(p["qty"], p["price"], p["time"]) for p in tr(i)["parts"]] == [(5, 110, "2026-12-23 11:10:00"), (5, 100, "2026-12-23 11:20:00")]
    j = book.buy(product="intraday", targets=[110])
    book.five(book.flat("11:40", "12:10", t1150=(100, 112, 94, 100)))
    book("2026-12-23 12:30")
    book.price(100, high=112, low=94)
    P.step()
    assert tr(j)["exit_reason"] == "stop hit" and "both touched" in tr(j)["note"]


def test_after_the_candles_the_live_price_goes_on_and_the_trail_did_not_move(book):
    book.price(100, high=101, low=99)
    i = book.buy(product="intraday", trail={"mode": "percent", "value": 2, "start": "now"})
    book.five(book.flat("10:55", "11:25", t1110=(100, 109, 100, 100)))
    book("2026-12-23 11:45")
    book.price(100.5, high=109, low=99.9)
    P.step()
    t = tr(i)
    assert t["status"] == "open" and t["trail_from"]["best"] == 100.5 and t["stop"] == 98.49
    assert not any("not_known" in e for e in P.journal(50, i))
    n = len(P.journal(50, i))
    book.go(100.5, 100.5)
    assert len(P.journal(50, i)) == n                                     # told once


def test_the_candle_of_the_last_check_counts_only_for_what_came_after_it(book):
    book("2026-12-23 11:02")
    book.price(100, high=112, low=94)
    i, j = book.buy(product="intraday", targets=[110]), book.buy(product="intraday", stop=90, targets=[115])
    P.step()
    book.five(book.flat("10:55", "11:25", t1100=(100, 112, 89, 100)))       # its high is from before the check, its low is new
    book("2026-12-23 11:45")
    book.price(100, high=112, low=89)
    P.step()
    assert tr(i)["exit_reason"] == tr(j)["exit_reason"] == "stop hit"
    k = book.buy(product="intraday", stop=88.5, targets=[111])
    book.five(book.flat("11:40", "12:10", t1145=(100, 112, 95, 100)))
    book("2026-12-23 12:30")
    book.price(100, high=112, low=89)
    P.step()
    assert tr(k)["status"] == "open" and next(e for e in P.journal(50, k) if e["kind"] == "missed days")["not_known"][0] == "11:45"


def test_missing_candles_are_waited_for_and_then_said_to_be_unknown(book, monkeypatch):
    asked = []
    monkeypatch.setattr(P.D, "fetch", lambda *a, **k: asked.append(a[:2]))
    i = book.buy(product="intraday", targets=[130])
    q = P.place({"symbol": "ABC", "side": "buy", "qty": 1, "price": 90, "product": "intraday"})["id"]
    book("2026-12-23 13:00")
    book.price(101, high=102, low=99)
    P.step()
    time_up = tr(i)["checked"]["hm"]
    book.wait(170)
    book.price(101, high=102, low=99)
    P.step()
    assert time_up == tr(i)["checked"]["hm"] == "11:00" and set(asked) == {("ABC", "5m")} and len(asked) == 2
    book.wait(20)
    book.price(101, high=102, low=99)
    P.step()
    e = next(e for e in P.journal(50, i) if e["kind"] == "missed days")
    assert tr(i)["status"] == "open" and tr(i)["checked"]["hm"] == "13:03" and e["not_known"] == ["11:00 to 13:03"] and "Not known" in e["note"]
    assert tr(q)["status"] == "pending"


def test_an_unfinished_candle_is_not_used_and_a_waiting_order_is_not_filled_by_candles(book):
    i = book.buy(product="intraday")
    q = P.place({"symbol": "ABC", "side": "buy", "qty": 1, "price": 90, "product": "intraday"})["id"]
    book.five(book.flat("10:55", "11:25", t1125=(100, 100, 80, 99)), at="2026-12-23 11:32")       # its last candle was still on its way
    book("2026-12-23 11:45")
    book.price(100, high=101, low=99)
    P.step()
    assert tr(i)["status"] == "open" and tr(q)["status"] == "pending"


def test_opened_the_next_day_the_stop_comes_before_the_1520_price(book):
    i, j = book.buy(product="intraday"), book.buy(product="intraday", stop=80, targets=[120])
    book.restart()
    book.five(book.flat("10:55", "15:20", 104, t1300=(97, 98, 90, 92), t1520=(107, 125, 70, 80)))
    book("2026-12-24 09:20")
    book.price(150)
    P.step()
    assert tr(i)["exit_reason"] == "stop hit" and tr(i)["exit_price"] == 95 and tr(i)["exit_time"].startswith("2026-12-23 13:05")
    assert tr(j)["exit_reason"].startswith("intraday square-off") and tr(j)["exit_price"] == 107


def test_before_your_own_change_the_missed_time_belongs_to_the_old_levels(book):
    i, j, k = (book.buy(product="intraday") for _ in range(3))
    tr(k).pop("checked")                                                  # a trade of the version before: nothing is made up
    book.five(book.flat("10:55", "11:25", t1110=(97, 98, 90, 92)))
    book("2026-12-23 11:45")
    book.price(104, high=105, low=90)
    with pytest.raises(ValueError, match="has ended: stop hit"):
        P.modify({"id": i, "stop": 80})
    with pytest.raises(ValueError, match="has ended: stop hit"):
        P.close({"id": j})
    P._MARK.pop(k)
    P.step()
    assert tr(k)["status"] == "open" and tr(k)["checked"]["hm"] == "11:45"


def test_a_short_trade_is_worked_out_from_the_candles_too(book):
    i = book.buy(side="sell", product="intraday", stop=105, targets=[95, 90])
    book.five(book.flat("10:55", "11:25", 97, t1105=(100, 101, 94, 96), t1115=(96, 106, 96, 97)))
    book("2026-12-23 11:45")
    book.price(97, high=106, low=94)
    P.step()
    assert [(p["qty"], p["price"]) for p in tr(i)["parts"]] == [(5, 95), (5, 100)]


def test_your_own_close_and_the_square_off_end_what_is_left(book):
    i, j = book.buy(targets=[110, 120], product="intraday"), book.buy(targets=[110, 120], product="intraday")
    book.go(111)
    P.close({"id": i})
    assert tr(i)["parts"][-1]["qty"] == 5 and tr(i)["parts"][-1]["price"] == 111
    book("2026-12-23 15:19:00")
    tr(j)["checked"]["hm"] = "15:19"                                       # the app was open all the time
    book("2026-12-23 15:20:01")
    book.price(112)
    P.step()
    assert tr(j)["status"] == "closed" and tr(j)["exit_reason"].startswith("intraday square-off") and [p["qty"] for p in tr(j)["parts"]] == [5, 5]


# ----------------------------------------------------------------------------- charges
def test_the_entry_is_charged_once_and_each_part_is_an_order(book):
    P.set_settings({"costs": True})
    i = book.buy(targets=[200, 300, 400], qty=30000, product="intraday", stop=50, after_t1="leave")
    book.go(200, 300, 400)
    t = tr(i)
    assert t["costs"]["brokerage"] == pytest.approx(80, abs=.02)                        # Rs 20 for the entry and for each of three exits
    whole = COST.charges("intraday", 3e6, sum(p["qty"] * p["price"] for p in t["parts"]))
    for k in ("stt", "stamp", "exchange", "sebi"):
        assert t["costs"][k] == pytest.approx(whole[k], abs=.03)
    assert t["pnl"] == pytest.approx(sum(p["pnl"] for p in t["parts"])) and t["pnl"] == round(t["gross_pnl"] - t["costs"]["total"], 2)


def test_the_demat_charge_is_taken_once_per_stock_and_day(book):
    P.set_settings({"costs": True})
    i, j = book.buy(targets=[110, 120, 130], after_t1="leave"), book.buy(targets=[110], after_t1="leave")
    book.go(110, 121)
    dp = [p["costs"]["dp"] for x in (i, j) for p in tr(x)["parts"]]
    assert sorted(dp) == [0, 0, 15.34]
    book("2026-12-24 10:00")
    book.price(121)
    P._MARK[i] = P._mark_of(book.q["ABC"], "2026-12-24")
    book.go(130)
    assert tr(i)["parts"][-1]["costs"]["dp"] == 15.34 and tr(i)["costs"]["dp"] in (15.34, 30.68)


def test_an_old_closed_trades_demat_charge_counts(book):
    P.set_settings({"costs": True})
    book.buy()
    P._doc()["trades"].append({"id": 99, "symbol": "ABC", "side": "buy", "qty": 1, "product": "delivery", "status": "closed", "fill_price": 100, "exit_price": 101,
                               "exit_time": "2026-12-23 10:00:00", "pnl": -15, "costs": {"total": 16, "dp": 15.34}})
    P.close({"id": 1})
    assert tr(1)["costs"]["dp"] == 0
    assert P.view()["totals"]["closed"] == 2


# ----------------------------------------------------------------------------- trailing stops
def candles(monkeypatch, atr=2.0, lows=(97, 98), highs=(103, 104), bar="2026-12-23 11:15"):
    b = {"atr": atr, "lows": np.array(lows, float), "highs": np.array(highs, float), "bar": bar}
    monkeypatch.setattr(PLAN, "_bars", lambda s, tf: dict(b))
    return b


@pytest.mark.parametrize("trail, prices, want", [
    ({"mode": "percent", "value": 2, "start": "now"}, (110,), 107.8), ({"mode": "percent", "value": 2, "start": "r", "start_r": 3}, (110,), 95),
    ({"mode": "rupees", "value": 4, "start": "now"}, (110, 107), 106), ({"mode": "atr", "value": 3, "start": "r", "start_r": 1}, (108,), 102),
    ({"mode": "step", "value": 1, "by": .5, "start": "now"}, (111,), 100), ({"mode": "smart"}, (110,), 102), (True, (110,), 102), (False, (110,), 95),
    ({"mode": "off"}, (110,), 95)])
@pytest.mark.parametrize("product", ["intraday", "delivery"])
def test_each_trail_long(book, monkeypatch, trail, prices, want, product):
    candles(monkeypatch)
    i = book.buy(trail=trail, product=product)
    book.go(*prices)
    assert tr(i)["stop"] == pytest.approx(want)
    assert P.trade_view(tr(i))["trail"]["mode"] == (trail["mode"] if isinstance(trail, dict) else "smart" if trail else "off")


def test_a_trail_that_waits_for_target_1(book):
    i = book.buy(targets=[110, 130], after_t1="leave", trail={"mode": "rupees", "value": 5, "start": "t1"})
    book.go(109)
    assert tr(i)["stop"] == 95 and "waits for target 1" in P.trade_view(tr(i))["trail_note"]
    book.go(112)
    assert tr(i)["stop"] == 107
    book.go(106)
    assert tr(i)["exit_reason"] == "trailing stop hit"


def test_candle_and_atr_trails_read_finished_candles_and_refresh(book, monkeypatch):
    b = candles(monkeypatch, bar="2026-12-23 10:30", lows=(98, 99))
    i = book.buy(product="intraday", trail={"mode": "candle", "value": 2, "start": "now"})
    j = book.buy(product="intraday", trail={"mode": "atr", "value": 2, "start": "now"})
    book.go(103)
    assert tr(i)["stop"] == 95                             # that candle finished before the fill: it says nothing about this trade
    assert tr(j)["stop"] == 99
    b.update(bar="2026-12-23 11:00", lows=np.array([99.0, 100.0]), atr=1.0)
    book.go(103)
    assert tr(i)["stop"] == 95                             # looked up every 15 seconds
    book.wait(20)
    book.go(103)
    assert tr(i)["stop"] == 98.99 and tr(j)["stop"] == 101


def test_no_trailing_on_a_delayed_price(book):
    i = book.buy(trail={"mode": "rupees", "value": 2, "start": "now"})
    book.q["ABC"].update(ltp=120.0, src="delayed")
    P.step()
    assert tr(i)["stop"] == 95 and tr(i)["trail_from"]["best"] == 100


def test_you_may_loosen_the_stop_and_it_stays_until_a_new_best(book):
    i = book.buy(trail={"mode": "rupees", "value": 5, "start": "now"})
    book.go(110)
    assert tr(i)["stop"] == 105
    P.modify({"id": i, "stop": 98})
    book.go(109, 110)
    assert tr(i)["stop"] == 98 and "your own stop" in P.trade_view(tr(i))["trail_note"]
    assert P.journal(1, i)[0] == {**P.journal(1, i)[0], "kind": "changed", "stop": 98}
    book.go(112)
    assert tr(i)["stop"] == 107


def test_a_trail_chosen_later_knows_the_best_price_since_the_fill(book):
    i = book.buy()
    book.go(115, 111)
    P.modify({"id": i, "trail": {"mode": "rupees", "value": 5, "start": "now"}})
    book.go(111)
    assert tr(i)["stop"] == 110


def test_a_stop_given_later_is_what_the_trail_measures(book):
    i = book.buy(stop=None)
    with pytest.raises(ValueError, match="stop loss first"):
        P.modify({"id": i, "trail": {"mode": "percent"}})
    P.modify({"id": i, "stop": 90, "trail": {"mode": "step", "value": 1, "by": 1, "start": "now"}})
    book.go(110)
    assert tr(i)["stop"] == 100 and P.trade_view(tr(i))["r"] is None          # R is of the first stop, and there was none
    with pytest.raises(ValueError, match="stop loss first"):
        P.modify({"id": i, "stop": ""})


# ----------------------------------------------------------------------------- changing an open trade
def test_targets_can_be_added_moved_and_removed_while_open(book):
    i = book.buy(targets=[110, 120], after_t1="leave")
    book.go(110)
    P.modify({"id": i, "filled": 1, "targets": [{"price": 118, "percent": 20}, {"price": 125, "percent": 20}, {"price": 140, "percent": 10}]})
    t = tr(i)
    assert [(g["price"], g["qty"], bool(g.get("done"))) for g in t["targets"]] == [(110, 5, True), (118, 2, False), (125, 2, False), (140, 1, False)]
    book.go(118.5)
    P.modify({"id": i, "targets": []})
    assert P._left(tr(i)) == 3 and tr(i)["target"] is None
    P.modify({"id": i, "targets": [130]})
    assert tr(i)["targets"][-1] == {"price": 130, "percent": 30, "qty": 3}
    book.go(131)
    assert tr(i)["status"] == "closed" and [p["target"] for p in tr(i)["parts"]] == [1, 2, 3]


def test_a_refused_change_changes_nothing(book):
    i = book.buy(targets=[110, 120, 130], after_t1="leave")
    book.go(110, 108)
    before = json.dumps(tr(i), sort_keys=True)
    for body, says in (({"targets": [107]}, "above the price now"), ({"targets": [115, 112]}, "Target 3 must be above target 2"),
                       ({"targets": [{"price": 115, "percent": 70}]}, "at most 100%"), ({"targets": "x"}, "must be a list"), ({"targets": [{"price": "a"}]}, "number"),
                       ({"stop": 109}, "stop must be below"), ({"trail": {"mode": "percent", "value": 50}}, "20 or less"), ({"after_t1": "up"}, "After target 1"),
                       ({"filled": 0, "targets": [115]}, "target was hit"), ({"stop": 97, "targets": [90]}, "target must be above"),
                       ({"targets": [{"price": 115, "percent": 10}], "stop": None}, "give a stop"), ({"targets": [111 + k for k in range(10)]}, "At most 10")):
        with pytest.raises(ValueError, match=says):
            P.modify({"id": i, **body})
        assert json.dumps(tr(i), sort_keys=True) == before, body


def test_the_old_one_target_change_still_works(book):
    i = book.buy(target=110)
    assert tr(i)["targets"] == [{"price": 110, "percent": 100, "qty": 10}]
    P.modify({"id": i, "target": 115, "trail": True})
    assert tr(i)["target"] == 115 and tr(i)["trail"] == {"mode": "smart"}
    P.modify({"id": i, "target": ""})
    assert tr(i)["target"] is None and tr(i)["targets"] == []
    P.modify({"id": i, "target": 112})
    book.go(113)
    assert tr(i)["exit_reason"] == "target hit" and tr(i)["exit_price"] == 112
    j = book.buy(targets=[130, 140], stop=100)
    P.modify({"id": j, "target": None})
    assert [(g["price"], g["qty"]) for g in tr(j)["targets"]] == [(140, 10)]


def test_wrong_orders_name_the_box(book):
    for body, says in (({"targets": [99]}, "Target 1 must be above the entry"), ({"targets": [110, 105]}, "Target 2"), ({"targets": 5}, "must be a list"),
                       ({"targets": [{"price": 110, "percent": 50}], "stop": None}, "stop loss"), ({"trail": {"mode": "atr"}, "stop": None}, "stop loss first"),
                       ({"trail": "sideways"}, "one of"), ({"after_t1": "x"}, "After target 1"), ({"targets": [101 + k for k in range(11)]}, "At most 10"),
                       ({"targets": [None, {"price": True}]}, "number")):
        with pytest.raises(ValueError, match=says):
            book.buy(**body)
    assert not P._doc()["trades"]


def test_a_waiting_orders_levels_can_change(book):
    i = book.buy(price=105, targets=[110, 120], stop=100)
    P.modify({"id": i, "targets": [112, 118, 125], "trail": {"mode": "percent"}, "after_t1": "step"})
    with pytest.raises(ValueError, match="target must be above the entry"):
        P.modify({"id": i, "price": 115})
    P.modify({"id": i, "price": 106})
    book.go(106)
    assert tr(i)["status"] == "open" and len(tr(i)["targets"]) == 3 and tr(i)["risk"] == 6


# ----------------------------------------------------------------------------- settings, old files, export
def test_the_usual_trail_is_kept_apart_for_intraday_and_delivery(book):
    s = P.settings()
    assert s["trail_intraday"] == s["trail_delivery"] == {"mode": "smart"} and s["after_t1"] == "entry"
    P.set_settings({"trail": "off"})
    assert P.settings()["trail_delivery"] == {"mode": "off"} and P.settings()["trail"] == "off"
    s = P.set_settings({"trail_intraday": {"mode": "percent"}, "after_t1": "step"})
    assert s["trail_intraday"] == {"mode": "percent", "value": 1.0, "start": "r", "start_r": 1.0} and s["trail_delivery"] == {"mode": "off"} and s["trail"] == "smart"
    body = {"symbol": "ABC", "side": "buy", "qty": 1, "stop": 95}
    assert P.place({**body, "product": "intraday"})["trail"]["mode"] == "percent" and P.place({**body, "product": "delivery"})["trail"]["mode"] == "off"
    assert P.place({**body, "product": "intraday", "stop": None})["trail"]["mode"] == "off"                # nothing to measure it from
    assert tr(1)["after_t1"] == "step"
    for bad in ({"trail_intraday": {"mode": "percent", "value": 90}}, {"after_t1": 5}, {"trail": "up"}):
        with pytest.raises(ValueError):
            P.set_settings(bad)
    P._STATE["doc"]["settings"].update(trail_intraday="rubbish", trail_delivery=[1], after_t1=None)
    assert P.settings()["trail_intraday"]["mode"] in L.MODES and P.settings()["after_t1"] == "entry"


def test_trades_of_the_version_before_are_read(book, tmp_path):
    P._conn()
    old = {"id": 1, "symbol": "ABC", "side": "buy", "qty": 10, "product": "delivery", "price": None, "stop": 95.0, "target": 110.0, "source": "manual", "origin": "",
           "created": "2026-12-22 10:00:00", "status": "open", "dir": None, "slippage_pct": 0.0, "trail": True, "atr": 2.0, "fill_price": 100.0,
           "fill_time": "2026-12-22 10:00:00", "trail_from": {"entry": 100.0, "risk": 5.0, "best": 104.0, "atr": 2.0, "first_stop": 95.0}}
    done = {"id": 2, "symbol": "XYZ", "side": "buy", "qty": 5, "product": "intraday", "stop": None, "target": 20.0, "created": "2026-12-23 09:20:00", "status": "closed", "fill_price": 10.0,
            "fill_time": "2026-12-23 09:20:00", "exit_price": 20.0, "exit_time": "2026-12-23 10:00:00", "exit_reason": "target hit", "gross_pnl": 50.0, "pnl": 48.0,
            "costs": {"total": 2.0}, "trail": False}
    bad = {**old, "id": 3, "trail": {"mode": 7}, "targets": "x", "parts": None, "target": None, "trail_from": None, "status": "pending", "price": 90.0, "dir": "down", "fill_price": None}
    db = sqlite3.connect(str(P.DB))
    db.executemany("INSERT INTO trades VALUES (?, ?)", [(t["id"], json.dumps(t)) for t in (old, done, bad)])
    db.commit()
    db.close()
    P._STATE["doc"] = None
    v = P.view()
    o = v["open"][0]
    assert o["targets"] == [{"price": 110.0, "percent": 100.0, "qty": 10}] and o["trail"] == {"mode": "smart"} and o["left"] == 10 and o["r"] == 0
    assert v["history"][0]["trail"] == {"mode": "off"} and v["totals"]["realized"] == v["totals"]["realized_today"] == 48 and v["totals"]["costs"] == 2
    assert v["pending"][0]["targets"] == [] and v["pending"][0]["trail"] == {"mode": "off"}
    book.price(104)
    P._MARK[1] = P._mark_of(book.q["ABC"], "2026-12-23")
    book.go(110)
    assert tr(1)["exit_reason"] == "target hit" and tr(1)["pnl"] == 100
    P.export_csv()


def test_the_export_tells_the_parts(book):
    i = book.buy(targets=[110, 120], trail={"mode": "percent", "value": 5})
    book.go(110, 120)
    row = next(csv.DictReader(open(P.export_csv(), encoding="utf-8")))
    assert row["parts"].startswith("5 at 110 on 2026-12-23") and "target 2 hit" in row["parts"] and row["targets"].startswith("110 (5 shares, hit)")
    assert row["r"] == "3.0" and row["trail"].startswith("Trails 5%") and row["pnl"] == "150.0" and i == 1


def test_the_export_has_whole_prices_and_opens_in_excel(book):
    book.price(143500.55)
    book.buy(stop=140000.55, targets=[145123.45, 150000.65], trail={"mode": "rupees", "value": 12345.67})
    book.go(145123.45)
    raw = open(P.export_csv(), "rb").read()
    row = next(csv.DictReader(raw.decode("utf-8-sig").splitlines()))
    assert raw.startswith(b"\xef\xbb\xbf")
    assert "at 145123.45 on" in row["parts"] and row["targets"] == "145123.45 (5 shares, hit); 150000.65 (5 shares)" and "₹12345.67" in row["trail"]
    assert row["status"] == "open" and row["pnl"] == row["r"] == ""        # no result yet: the screen's R counts the shares still held too


class FullDisk:
    def __init__(self, conn, on):
        self.conn, self.on = conn, on

    def __getattr__(self, name):
        def call(sql, *a):
            if sql.startswith(self.on):
                raise sqlite3.OperationalError("database or disk is full")
            return getattr(self.conn, name)(sql, *a)
        return call if name in ("execute", "executemany") else getattr(self.conn, name)


def test_a_stop_hit_while_the_disk_was_full_is_not_forgotten(book):
    i = book.buy(product="intraday", targets=[110])
    book.go(100)
    real = P._STATE["conn"]
    P._STATE["conn"] = FullDisk(real, "INSERT")
    with pytest.raises(ValueError, match="Not saved"):
        book.go(94)
    P._STATE["conn"] = real
    book.go(101)                                                         # room again, and the price is back above the stop
    P._STATE["doc"] = None                                               # as on file
    assert tr(i)["exit_reason"] == "stop hit" and tr(i)["exit_price"] == 95 and kinds(i) == ["order", "filled", "closed"]


def test_an_order_that_could_not_be_saved_does_not_exist(book):
    real = P._conn()
    P._STATE["conn"] = FullDisk(real, "BEGIN")                             # another program holds the file
    with pytest.raises(ValueError, match="Not saved"):
        book.buy()
    P._STATE["conn"] = real
    assert P.view()["open"] == [] and book.buy() == 1


def test_a_split_after_a_part_was_sold(monkeypatch, book):
    monkeypatch.undo()                                    # only the pure change of scale is wanted here
    t = {"id": 1, "symbol": "ABC", "side": "buy", "qty": 10, "product": "delivery", "status": "open", "fill_price": 1000.0, "stop": 950.0, "price": None, "atr": 20.0,
         "target": 1200.0, "risk": 50.0, "fill_time": "2026-12-22 10:00:00", "slippage_pct": 0, "after_t1": "leave", "trail": {"mode": "rupees", "value": 30.0, "start": "now"},
         "targets": [{"price": 1100.0, "percent": 50, "qty": 5, "done": True}, {"price": 1200.0, "percent": 50, "qty": 5}],
         "parts": [{"qty": 5, "price": 1100.0, "time": "2026-12-22 11:00:00", "why": "target 1 hit", "target": 1, "gross": 500.0, "costs": {"total": 0.0}, "pnl": 500.0}],
         "trail_from": {"entry": 1000.0, "risk": 50.0, "best": 1110.0, "atr": 20.0, "first_stop": 950.0, "hold": {"best": 1110.0}},
         "checked": {"day": "2026-12-22", "hm": "15:29", "ltp": 1100.0, "low": 990.0, "high": 1110.0}}
    from ps import adjust as ADJ
    monkeypatch.setattr(ADJ, "morning", lambda *a, **k: None)
    monkeypatch.setattr(ADJ, "factor_since", lambda *a: 0.5)
    monkeypatch.setattr(P.D, "_load", lambda s, tf: None)
    monkeypatch.setattr(P, "_event", lambda *a, **k: None)
    assert P._new_scale(t, {"ltp": 550.0, "prev": 550.0}, "2026-12-23") is True
    assert t["qty"] == 20 and P._left(t) == 10 and t["parts"][0]["qty"] == 10 and t["parts"][0]["price"] == 550 and t["parts"][0]["pnl"] == 500
    assert [(g["price"], g["qty"]) for g in t["targets"]] == [(550, 10), (600, 10)] and t["target"] == 600 and t["stop"] == 475
    assert t["risk"] == 25 and t["trail"]["value"] == 15 and t["checked"]["ltp"] == 550 and t["trail_from"]["hold"]["best"] == 555
    assert P._result_r(t) == 1.0                           # 500 rupees for 500 at risk, before and after


# ----------------------------------------------------------------------------- days the app was closed
def seen_at(book, price=100.0, high=101.0, low=99.0, at="2026-12-21 15:29"):
    """The last check before the app was closed."""
    book(at)
    book.price(price, high=high, low=low, open=100.0)
    P.step()


def test_a_stop_crossed_while_the_app_was_closed(book):
    book("2026-12-21 11:00")
    i = book.buy(targets=[110, 120], after_t1="leave")
    seen_at(book)
    book.restart()
    book.daily({"2026-12-21": (100, 101, 99, 100), "2026-12-22": (100, 111, 96, 108), "2026-12-23": (107, 121, 94, 107)}, at="2026-12-23 18:00")
    book("2026-12-24 09:20")
    book.price(125, open=124, high=125, low=124)          # today it stands above both targets: too late
    P.step()
    t = tr(i)
    assert [(p["qty"], p["price"], p["time"][:10], p["target"]) for p in t["parts"]] == [(5, 110, "2026-12-22", 1), (5, 95, "2026-12-23", None)]
    assert "app was closed" in t["note"] and t["exit_time"].startswith("2026-12-23")
    e = next(e for e in P.journal(20, i) if e["kind"] == "missed days")
    assert (e["first"], e["last"], e["days"], e["sold"]) == ("2026-12-22", "2026-12-23", 2, True)


def test_a_missed_day_that_opened_past_the_stop_ends_at_its_open(book):
    book("2026-12-21 11:00")
    i = book.buy()
    seen_at(book)
    book.restart()
    book.daily({"2026-12-21": (100, 101, 99, 100), "2026-12-22": (90, 99, 89, 98)}, at="2026-12-22 18:00")
    book("2026-12-22 19:00")                               # opened in the evening, with the day's candle already in
    book.q.clear()
    P.step()
    assert tr(i)["status"] == "closed" and tr(i)["exit_price"] == 90


def test_missed_days_move_no_trail_but_a_target_still_moves_the_stop(book):
    book("2026-12-21 11:00")
    i = book.buy(targets=[110, 200], trail={"mode": "rupees", "value": 3, "start": "now"})
    seen_at(book)
    stop = tr(i)["stop"]
    assert stop == 97
    book.restart()
    book.daily({"2026-12-21": (100, 101, 99, 100), "2026-12-22": (103, 115, 102, 114), "2026-12-23": (114, 116, 99.5, 115)}, at="2026-12-23 18:00")
    book("2026-12-24 09:20")
    book.price(115, open=115, high=115, low=115)
    P.step()
    t = tr(i)
    assert [p["price"] for p in t["parts"]] == [110, 100]        # target 1 moved the stop to the entry, which the next day hit


def test_the_rest_of_the_day_the_app_was_closed_on(book):
    book("2026-12-21 11:00")
    i = book.buy()
    seen_at(book, price=99, high=101, low=98, at="2026-12-21 12:00")
    book.restart()
    book.daily({"2026-12-21": (100, 101, 94, 97), "2026-12-22": (97, 99, 96, 98)}, at="2026-12-22 18:00")
    book("2026-12-23 09:20")
    book.price(98, open=98, high=98, low=98)
    P.step()
    assert tr(i)["status"] == "closed" and tr(i)["exit_time"].startswith("2026-12-21")         # the low of 94 came after the check that saw 98


def test_what_cannot_be_known_is_said_and_sells_nothing(book):
    book("2026-12-21 11:00")
    i = book.buy()                                           # filled at 100 by a feed that gives no day low
    book.restart()
    book.daily({"2026-12-21": (100, 101, 94, 99), "2026-12-22": (99, 100, 97, 98)}, at="2026-12-22 18:00")
    book("2026-12-23 09:20")
    book.price(98, open=98, high=98, low=98)
    P.step()
    assert tr(i)["status"] == "open"                        # 94 may have been before the fill
    e = next(e for e in P.journal(20, i) if e["kind"] == "missed days")
    assert e["not_known"] == ["2026-12-21"] and "do not tell" in e["note"]
    n = len(P.journal(100, i))
    book.go(98, 98)
    assert len(P.journal(100, i)) == n                      # said once


def test_missing_candles_are_waited_for_and_then_let_go(book, monkeypatch):
    asked = []
    monkeypatch.setattr(P.D, "fetch", lambda s, tf, rng, log=None: asked.append((tf, rng)))
    book("2026-12-21 11:00")
    i = book.buy()
    seen_at(book)
    book.restart()
    book.daily({"2026-12-21": (100, 101, 99, 100)}, at="2026-12-21 18:00")
    for at, status in (("09:15:05", "open"), ("09:17", "open"), ("09:18:30", "closed")):
        book("2026-12-23 " + at)
        book.price(93, open=94, high=94, low=93)
        P.step()
        assert tr(i)["status"] == status
    assert tr(i)["exit_price"] == 94 and asked == [("1d", "1mo")]


def test_a_split_seen_only_in_the_candles_sells_nothing_while_the_market_is_shut(book):
    book("2026-12-21 11:00")
    i = book.buy()
    seen_at(book)
    book.restart()
    book.daily({"2026-12-21": (100, 101, 99, 100), "2026-12-22": (50, 51, 49, 50)}, at="2026-12-22 18:00")
    book("2026-12-22 19:00")
    P.step()
    assert tr(i)["status"] == "open" and not tr(i).get("replayed")


def test_levels_changed_in_the_evening_are_not_tried_on_the_day_before(book):
    book("2026-12-21 11:00")
    i = book.buy(stop=80)
    seen_at(book, price=99, high=101, low=98, at="2026-12-21 13:00")
    book.restart()
    book("2026-12-21 19:00")
    P.modify({"id": i, "stop": 97})
    book.daily({"2026-12-21": (100, 101, 90, 99), "2026-12-22": (99, 100, 98, 99)}, at="2026-12-22 18:00")
    book("2026-12-23 09:20")
    book.price(99, open=99, high=99, low=99)
    P.step()
    assert tr(i)["status"] == "open" and tr(i)["stop"] == 97


def test_a_restart_in_the_day_does_not_try_a_raised_stop_on_the_morning(book):
    book("2026-12-21 11:00")
    i = book.buy(trail={"mode": "rupees", "value": 5, "start": "now"})
    seen_at(book)
    book("2026-12-22 09:16")
    for px, low in ((99, 97), (110, 97)):
        book.wait(1)
        book.price(px, open=99, high=max(px, 99), low=low)
        P.step()
    assert tr(i)["stop"] == 105
    book.restart()
    book("2026-12-22 10:00")
    book.price(108, open=99, high=110, low=97)
    P.step()
    assert tr(i)["status"] == "open"                       # the morning's 97 was before the stop came up


# ----------------------------------------------------------------------------- the routes
def test_the_charges_of_every_target_before_the_order(book):
    P.set_settings({"costs": True})
    r = API.get("/api/ps/paper/charges", {"side": "buy", "product": "delivery", "qty": "10", "entry": "100", "stop": "95", "symbol": "ABC",
                                          "targets": json.dumps([{"price": 110, "percent": 50}, {"price": 120, "percent": 50}]), "trail": '{"mode": "percent", "value": 0.1, "start": "now"}'})
    assert [x["qty"] for x in r["targets"]] == [5, 5] and r["all"]["gross"] == 150 and r["all"]["net"] == round(sum(x["net"] for x in r["targets"]), 2)
    assert r["all"]["charges"]["dp"] == 15.34 and r["all"]["r"] == round(r["all"]["net"] / 50, 2) and r["stop"]["gross"] == -50
    assert "charges" in r["trail"]["warnings"][0] and r["trail"]["words"].startswith("Trails 0.1%")
    for bad in ({"targets": "{"}, {"targets": "5"}, {"targets": "[90]"}, {"trail": '{"mode": "x"}'}):
        with pytest.raises(ValueError):
            API.get("/api/ps/paper/charges", {"qty": "10", "entry": "100", "stop": "95", **bad})


def test_the_quote_carries_the_usual_trails_and_the_journal_of_one_trade(book, monkeypatch):
    monkeypatch.setattr(API, "_market", lambda: None)
    d = API.get("/api/ps/paper/quote", {"symbol": "ABC"})
    assert d["trails"] == {"intraday": {"mode": "smart"}, "delivery": {"mode": "smart"}} and d["after_t1"] == "entry" and d["trail"] is True
    book.buy()
    book.buy()
    assert {e["trade"] for e in API.get("/api/ps/paper/journal", {"trade": "2"})["journal"]} == {2}
    with pytest.raises(ValueError):
        API.get("/api/ps/paper/journal", {"trade": "x"})


# ----------------------------------------------------------------------------- many made-up trades
def _random_trade(r, book):
    side = r.choice(("buy", "sell"))
    sgn, entry = (1 if side == "buy" else -1), book.q["ABC"]["ltp"]
    risk = r.uniform(.5, 6)
    n = r.randint(0, 10)
    px, targets = entry, []
    for _ in range(n):
        px = px + sgn * r.uniform(.3, 5)
        targets.append(round(px, 2))
    mode = r.choice(L.MODES)
    trail = {"mode": mode, "value": r.choice((1, 2, 3)), "by": r.choice((.25, .5, 1)), "start": r.choice(("now", "r", "t1")), "start_r": r.choice((.5, 1, 2))}
    if n and r.random() < .3:                                # shares that do not add up to 100
        targets = [{"price": p, "percent": r.uniform(1, 100 / n)} for p in targets]
    if n and min(sgn * (p["price"] if isinstance(p, dict) else p) for p in targets) <= sgn * entry:
        targets = []
    return {"symbol": "ABC", "side": side, "qty": r.choice((1, 2, 3, 7, 10, 33, 250, 999)), "stop": round(entry - sgn * risk, 2), "targets": targets, "trail": trail,
            "after_t1": r.choice(L.AFTER_T1), "product": "intraday" if side == "sell" else r.choice(("intraday", "delivery"))}


def _sum_up(t, capital=None):
    parts, sgn = t["parts"], P._sgn(t)
    assert all(p["qty"] >= 1 for p in parts) and sum(p["qty"] for p in parts) + P._left(t) == t["qty"]
    # the money, from the shares and prices alone
    gross = sum(sgn * (p["price"] - t["fill_price"]) * p["qty"] for p in parts)
    assert sum(p["gross"] for p in parts) == pytest.approx(gross, abs=.01 * len(parts) + .001)
    if t["status"] == "closed":
        assert P._left(t) == 0 and sum(p["qty"] for p in parts) == t["qty"]
        assert t["pnl"] == pytest.approx(t["gross_pnl"] - t["costs"]["total"], abs=.006)
        assert t["pnl"] == pytest.approx(sum(p["gross"] for p in parts) - sum(p["costs"]["total"] for p in parts), abs=.01)
        if t["costs"]["total"]:                              # the entry charged once, each exit as an order of its own
            entry, out, slack = t["fill_price"] * t["qty"], [p["price"] * p["qty"] for p in parts], .006 * len(parts) + .006
            legs = (entry, sum(out)) if sgn > 0 else (sum(out), entry)
            want = COST.charges(t["product"], *legs)
            for k in ("stt", "stamp", "exchange", "sebi"):
                assert t["costs"][k] == pytest.approx(want[k], abs=slack), k
            assert t["costs"]["brokerage"] == pytest.approx(sum(COST.charges(t["product"], x, 0)["brokerage"] for x in [entry, *out]), abs=2 * slack)
        if t["risk"]:
            assert P._result_r(t) == round(t["pnl"] / (t["qty"] * t["risk"]), 2)
    stops = [k for k, p in enumerate(parts) if p["target"] is None]
    assert stops in ([], [len(parts) - 1])                   # one end at most, after every target
    hit = [p["target"] for p in parts if p["target"]]
    assert hit == sorted(set(hit))                            # each target once, nearest first
    for p in parts:
        if p["target"]:
            g = t["targets"][p["target"] - 1]
            assert g["done"] and g["qty"] == p["qty"] and sgn * (p["price"] - g["price"]) >= -1e-9


@pytest.mark.parametrize("seed", range(6))
def test_many_random_trades_add_up(book, monkeypatch, seed):
    r = random.Random(seed)
    monkeypatch.setattr(P, "_save", lambda keep=False: None)             # the file has its own tests; this one is about the arithmetic
    monkeypatch.setattr(P, "_event", lambda *a, **k: None)
    P._doc()["settings"].update(costs=seed % 3 != 0, slippage="auto" if seed % 2 else "off")
    bars = candles(monkeypatch)
    ended = 0
    for k in range(70):
        book("2026-12-21 10:00")
        px = r.uniform(40, 3000) if r.random() < .5 else 100.0
        scale = px / 100
        book.price(px, open=px, high=px, low=px)
        body = _random_trade(r, book)
        try:
            i = P.place(body)["id"]
        except ValueError as e:                             # random shares may ask for something that is refused, never crash
            assert any(w in str(e) for w in ("Target", "shares", "step", "number")), e
            continue
        t = tr(i)
        if t["status"] == "cancelled":                       # slippage took the fill past its own stop or target
            continue
        sgn = P._sgn(t)
        day, high, low = 0, px, px
        for n in range(r.randint(5, 80)):
            if t["status"] != "open":
                break
            stop, left, parts = t["stop"], P._left(t), len(t["parts"])
            was = px
            if t["product"] == "delivery" and r.random() < .06:             # a new day, sometimes far from the last price
                day += 1
                book(str((ist("2026-12-21 09:15:05") + pd.offsets.BDay(day)).tz_localize(None)))
                gap = max(1.0, px + r.gauss(0, 5) * scale)
                px = max(1.0, gap + r.gauss(0, 1) * scale)
                high, low = max(gap, px), min(gap, px)
                seen = [gap, high, low, px]
                book.price(px, open=gap, high=high, low=low)
            else:
                book.wait(1)
                px = max(1.0, px + r.gauss(0, 1.2) * scale)
                spike = r.random() < .1
                old = high, low
                high, low = max(high, px + (r.uniform(0, 4) * scale if spike else 0)), min(low, px - (r.uniform(0, 4) * scale if spike else 0))
                low = max(.5, low)
                gap, seen = None, [was, px] + ([high] if high > old[0] else []) + ([low] if low < old[1] else [])
                book.price(px, open=px, high=high, low=low)
            if r.random() < .2:
                bars.update(atr=r.uniform(.3, 3) * scale, lows=np.array([low, low]), highs=np.array([high, high]), bar="2099-01-01 10:00")
                P._CANDLES.clear()
            own = r.random() < .05
            P.step()
            if n % 7 == 0:
                booked = sum(p["pnl"] for x in P._doc()["trades"] for p in x["parts"])
                assert P.free_capital() == pytest.approx(100000 + booked - t["fill_price"] * P._left(t), abs=.02)
            if t["status"] == "open" and stop is not None:
                assert sgn * (t["stop"] - stop) >= 0, "a stop loosened by itself"
            new = t["parts"][parts:]
            touched = min(seen) if sgn > 0 else max(seen)
            if left and stop is not None and sgn * (touched - stop) <= 0:
                assert t["status"] == "closed", "the stop was touched and something is still held"
                end = new[-1]
                if gap is not None and end["target"]:         # the open was past every target: all of it went there, before the low
                    assert all(p["price"] == round(gap, 2) for p in new)
                    _sum_up(t)
                    break
                # out at the old stop, or worse when the day opened past it or the price had run back; slippage only adds to that
                slack = t["slippage_pct"] / 100 * end["price"] * 1.01 + .011
                assert sgn * (end["price"] - stop) <= slack and end["qty"] == left - sum(p["qty"] for p in new[:-1])
                if gap is None:
                    assert len(new) == 1, "a stop and a target for the same shares"
            elif t["status"] == "closed":
                assert all(p["target"] for p in new)
            _sum_up(t)
            if own and t["status"] == "open":
                far = px - sgn * r.uniform(.1, 8) * scale
                try:
                    P.modify({"id": i, "stop": round(far, 2), "targets": [round(px + sgn * r.uniform(.1, 9) * scale, 2)] if r.random() < .5 else None})
                except ValueError:
                    pass
                _sum_up(t)
        if t["status"] == "open":
            P.close({"id": i})
        ended += t["status"] == "closed"
        _sum_up(t)
    ts = [t for t in P._doc()["trades"] if t["status"] == "closed"]
    assert ended == len(ts) > 40
    made = sum(p["pnl"] for t in ts for p in t["parts"])
    book.price(100)
    v = P.view()["totals"]
    assert P.free_capital() == pytest.approx(100000 + made, abs=.02) and v["realized"] == pytest.approx(made, abs=.02) and v["free"] == pytest.approx(P.free_capital(), abs=.02)
    assert v["closed"] == len(ts) and v["win_rate"] == round(100 * sum(1 for t in ts if t["pnl"] > 0) / len(ts))
