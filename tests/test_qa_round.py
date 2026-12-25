"""The QA round of 24 December 2026: the engine's side of what it found."""
import datetime as dt
import sqlite3
import time

import pandas as pd
import pytest

from lab import bars as B
from ps import api as API
from ps import data as D
from ps import eod_once as EO
from ps import ledger as LED
from ps import paper as P
from ps import plan as PLAN
from ps import scanner as SC
from ps import scheduler as SCH
from ps import store as S
from ps.feed import chartdata as CD
from sm import market as M

from test_senior_review import book, clock, daily, day5, ist, trade, written  # noqa: F401  (fixtures)

ONE = [{"id": 1, "name": "up", "title": "Up", "bias": "bull", "scan": "eod", "universe": "nse_cash", "timeframe": "1d", "in_score": True,
        "enabled": True, "all": [{"field": "d.close", "op": ">", "ref": 10}]}]


@pytest.fixture
def scans(clock, monkeypatch, tmp_path):                                # noqa: F811
    monkeypatch.setattr(S, "DB", tmp_path / "scans.db")
    monkeypatch.setattr(S, "_READY", False)
    monkeypatch.setattr(LED, "DB", tmp_path / "ledger.db")
    LED.close()
    monkeypatch.setattr(SC, "filters", lambda all_=False: ONE)
    monkeypatch.setattr(SC, "settings", lambda: {"min_daily_bars": 0, "eod_fresh_pct": 95.0, "eod_time": "16:15"})
    monkeypatch.setattr(D, "universe", lambda refresh=False: {"cash": ["AAA"], "fno": ["AAA"], "fetched": 1})
    yield clock
    LED.close()


# ------------------------------------------------------------------------------------------ first start
def test_a_first_start_without_internet_gets_its_data_when_the_internet_is_back(monkeypatch):
    lists = [{"cash": [], "fno": [], "fetched": 0}]
    got, now = [], [1000.0]
    monkeypatch.setattr(D, "universe", lambda refresh=False: lists[0])
    monkeypatch.setattr(D, "need_bootstrap", lambda u: not u["cash"] or not got)
    monkeypatch.setattr(D, "bootstrap", lambda u, log=print: got.append(u["cash"]))
    monkeypatch.setattr(D, "have_any", lambda u: bool(got))
    monkeypatch.setattr(S, "scans", lambda *a: [1])
    monkeypatch.setattr(SCH.M, "is_trading_day", lambda d: False)
    monkeypatch.setitem(SCH.STATE, "last_error", None)
    day = ist("2026-12-26 11:00").to_pydatetime()
    st = {"boot": True, "boot_at": 0.0, "u": lists[0], "u_day": day.date(), "done": set(), "filled_day": None, "eod_tried": 0.0, "symbols_day": day.date(),
          "missed_looked": 9e9}
    SCH.tick(st, day, lambda *_: None, lambda: now[0])
    assert st["boot"] and not got and "Is the internet connected" in SCH.STATE["last_error"]
    lists[0] = {"cash": ["AAA"], "fno": ["AAA"], "fetched": 1}
    now[0] += 61
    SCH.tick(st, day, lambda *_: None, lambda: now[0])
    assert got == [["AAA"]] and not st["boot"] and SCH.STATE["last_error"] is None


def test_a_first_download_with_gaps_does_not_start_over_or_hold_up_the_app(monkeypatch, tmp_path):
    monkeypatch.setattr(B, "ROOT", tmp_path)
    syms = [f"S{i:02d}" for i in range(20)]
    u = {"cash": syms, "fno": syms, "fetched": 1}
    asked = []

    def many(todo, jobs, **k):
        asked.append(list(todo))
        for s in todo:
            if s < "S10":                                              # half of them never arrive
                for tf, _ in jobs:
                    B.save(s, tf, daily("2026-12-24", 5) if tf == "1d" else day5("2026-12-24"))
    monkeypatch.setattr(D, "fetch_many", many)
    monkeypatch.setattr(D, "universe", lambda refresh=False: u)
    monkeypatch.setitem(SCH.STATE, "last_error", None)
    assert SCH._first_data({"u": u}, lambda *_: None)                  # with some of them the app starts working
    monkeypatch.setattr(SCH, "_bg", lambda fn, *a, **k: fn(*a, **{x: v for x, v in k.items() if x == "log"}))
    monkeypatch.setattr(SCH.M, "is_trading_day", lambda d: False)
    day, now = ist("2026-12-26 11:00").to_pydatetime(), [1000.0]
    st = {"boot": False, "boot_at": now[0], "u": u, "u_day": day.date(), "done": set(), "filled_day": None, "eod_tried": 0.0, "symbols_day": day.date(), "missed_looked": 9e9}
    for _ in range(360):                                               # half an hour of ticks
        now[0] += 5
        SCH.tick(st, day, lambda *_: None, lambda: now[0])
    assert 2 <= len(asked) <= 4 and all("S01" not in a for a in asked[1:])


def test_an_empty_stock_list_is_asked_for_again_soon_and_needs_a_download(monkeypatch):
    monkeypatch.setattr(D, "_UNIV_MEM", {"d": None, "until": 0.0})
    monkeypatch.setattr(D, "_universe", lambda refresh=False: {"cash": [], "fno": [], "fetched": 0})
    D.universe()
    assert D._UNIV_MEM["until"] - time.time() < 60 and D.need_bootstrap({"cash": []})


def test_a_scan_of_no_stocks_is_never_saved(scans):
    scans("2026-12-26 11:00")
    with pytest.raises(SC.NotOutYet, match="internet"):
        SC.scan("eod")
    assert S.latest_scan("eod") is None


def test_the_first_ten_minutes_of_a_day_are_not_a_computer_without_prices(scans, monkeypatch):
    """24 Dec, second QA round: from 09:20 to 09:30 the status bar said there were no prices at all."""
    f = [{**ONE[0], "scan": "intraday", "timeframe": "15m", "all": [{"field": "m15.close", "op": ">", "ref": 10}]}]
    monkeypatch.setattr(SC, "filters", lambda all_=False: f)
    monkeypatch.setitem(SC.ERRORS, "intraday", None)
    B.save("AAA", "1d", daily("2026-12-23", 300))
    B.save("AAA", "5m", day5("2026-12-23"))
    scans("2026-12-24 09:20:10")
    SC.scan("intraday")
    assert S.latest_scan("intraday")["n_symbols"] == 0
    for at in ("2026-12-26 11:00", "2026-12-24 08:50"):
        scans(at)
        with pytest.raises(ValueError, match="market opens at 09:15"):
            API.post("/api/ps/run", {"kind": "intraday"})


def test_a_first_start_that_cannot_reach_yahoo_says_so(monkeypatch):
    u = {"cash": ["AAA"], "fno": ["AAA"], "fetched": 1}
    monkeypatch.setattr(D, "need_bootstrap", lambda u: True)
    monkeypatch.setattr(D, "bootstrap", lambda u, log=print: None)
    monkeypatch.setattr(D, "have_any", lambda u: False)
    monkeypatch.setitem(SCH.STATE, "last_error", None)
    assert not SCH._first_data({"u": u}, lambda *_: None) and "Yahoo did not answer" in SCH.STATE["last_error"]


def test_a_clause_with_a_missing_bracket_says_so():
    from ps import userfilters as U
    with pytest.raises(U.ChartinkError, match="a bracket is missing: the clause opens 3 and closes 2"):
        U.parse_chartink("( {cash} ( latest close > latest sma( latest close , 200 ) )")


# ------------------------------------------------------------------------------------------ whose day a scan is about
@pytest.mark.parametrize("when,last,day", [("2026-12-26 11:00", "2026-12-24", "2026-12-24"), ("2026-12-28 08:30", "2026-12-24", "2026-12-24"),
                                           ("2026-12-24 11:02", "2026-12-24", "2026-12-23"), ("2026-12-24 22:05", "2026-12-23", "2026-12-23")])
def test_an_end_of_day_scan_is_filed_under_the_day_of_its_candles(scans, when, last, day):
    B.save("AAA", "1d", daily(last, 300))
    written("AAA", "1d", when)
    scans(when)
    SC.scan("eod")
    s = S.latest_scan("eod")
    assert s["as_of"] == day and [r[0] for r in LED._conn().execute("SELECT DISTINCT day FROM signal")] == [day]
    if when[:10] != day:
        assert not SCH.eod_done(dt.date.fromisoformat(when[:10]))         # that day's own scan is still to come
    SC.scan("eod")
    assert LED._conn().execute("SELECT count(*) FROM signal").fetchone()[0] == 1      # the same signal once, not once a day
    assert not S.hits(S.latest_scan("eod")["id"])[0]["is_new"]


def test_an_earlier_scan_keeps_its_own_levels(scans, monkeypatch):
    B.save("AAA", "1d", daily("2026-12-23", 300, 100.0))
    written("AAA", "1d", "2026-12-23 18:00")
    scans("2026-12-23 18:05")
    SC.scan("eod")
    first = S.latest_scan("eod")["id"]
    B.save("AAA", "1d", daily("2026-12-24", 300, 200.0))
    written("AAA", "1d", "2026-12-24 18:00")
    scans("2026-12-24 18:05")
    SC.scan("eod")
    monkeypatch.setattr(API, "_market", lambda: None)
    monkeypatch.setattr(API.TR, "tag", lambda *a: {})
    entry = lambda i=None: API.scan_view("eod", i)["filters"][0]["hits"][0]["plan"]["entry"]      # noqa: E731
    assert entry(first) == pytest.approx(101.01, abs=0.02) and entry() == pytest.approx(202.01, abs=0.05)


# ------------------------------------------------------------------------------------------ paper trading
@pytest.mark.parametrize("placed", ["2026-12-23 08:50", "2026-12-22 18:00"])
def test_an_order_from_before_the_open_fills_at_the_opening_price(book, placed):      # noqa: F811
    book(placed)
    book.price(100.0, open=99.0, high=101.0, low=98.0)
    P.place({"symbol": "ABC", "side": "buy", "qty": 10, "price": 105, "stop": 98, "product": "delivery"})
    P.step()
    book("2026-12-23 09:15:02")
    book.price(111.0, open=112.0, high=112.5, low=110.8)
    P.step()
    assert trade()["fill_price"] == 112.0


def test_the_first_price_seen_past_a_stop_entry_is_what_it_costs(book, monkeypatch):      # noqa: F811
    book("2026-12-23 11:00")
    monkeypatch.setitem(P._QUOTES, "ABC", {"ltp": 100.0, "prev": 99.0, "t": time.time(), "src": "delayed"})
    P.place({"symbol": "ABC", "side": "buy", "qty": 10, "price": 105, "stop": 98, "product": "delivery"})
    book("2026-12-23 11:05")
    book.price(111.0, open=99.0, high=112.0, low=98.0)
    P.step()
    assert trade()["fill_price"] == 111.0


def test_todays_profit_is_todays(book):                                  # noqa: F811
    book("2026-12-21 10:00")
    book.price(100.0, prev=100.0)
    P.place({"symbol": "ABC", "side": "buy", "qty": 100, "product": "delivery"})
    book("2026-12-23 11:00")
    book.price(150.0, prev=149.0)
    v = P.view()["totals"]
    assert v["day"] == 100.0 and v["unrealized"] > 4900


def test_nothing_is_closed_while_the_market_is_shut(book):               # noqa: F811
    book("2026-12-24 11:00")
    book.price(100.0)
    i = P.place({"symbol": "ABC", "side": "buy", "qty": 1, "product": "delivery"})["id"]
    book("2026-12-26 11:00")
    with pytest.raises(ValueError, match="market is closed"):
        P.close({"id": i})


# ------------------------------------------------------------------------------------------ plans, email, charts, values
def test_model_picks_have_no_quantity_until_the_capital_is_set(monkeypatch):
    d = {"picks": [{"symbol": "AAA", "price": 100.0, "stop": 98.0, "target": 103.0, "side": "buy"}]}
    monkeypatch.setattr(API, "_market", lambda: None)
    for is_set, qty in ((False, None), (True, 500)):
        monkeypatch.setattr(P, "settings", lambda is_set=is_set: {"capital": 100000, "risk_pct": 1.0, "max_position_pct": 100.0, "capital_set": is_set})
        assert API._with_plan(d, "price")["picks"][0]["plan"]["qty"] == qty


def test_in_both_a_stock_the_daily_filters_found_has_a_daily_plan(monkeypatch):
    top = [{"symbol": "DAY", "intraday": False}, {"symbol": "NOW", "intraday": True}]
    for e in top:
        e.update(direction="long", long_score=1, short_score=0, score=1, families_of=4, matched=1, of=5, bull=1, bear=0)
    monkeypatch.setattr(API.SCORE, "top", lambda *a, **k: {"top": top, "scans": [{"kind": "eod"}, {"kind": "intraday"}]})
    monkeypatch.setattr(PLAN, "for_symbol", lambda s, kind, b, st=None: {"side": "buy", "timeframe": "15m" if kind == "intraday" else "1d", "entry": 1, "stop": 0.5, "qty": 1})
    monkeypatch.setattr(API, "_market", lambda: None)
    assert [(e["plan_kind"], e["plan"]["timeframe"]) for e in API.score_view("combined", 10)["top"]] == [("eod", "1d"), ("intraday", "15m")]


def test_the_email_cannot_be_on_without_an_address(monkeypatch, tmp_path):
    monkeypatch.setattr(EO, "_file", lambda: tmp_path / "email.json")
    with pytest.raises(ValueError, match="address and token first"):
        EO.save_pc(on=True)
    assert not EO.pc_settings()["on"]
    assert EO.save_pc(url="https://script.google.com/macros/s/x/exec", token="made-up", on=True)["on"]


def test_a_chart_without_internet_shows_the_stored_prices(clock, monkeypatch):      # noqa: F811
    clock("2026-12-24 18:00")
    monkeypatch.setattr(CD, "_why_yahoo", lambda base: None)
    B.save("ABC", "1d", daily("2026-12-23", 60))
    B.save("ABC", "5m", day5("2026-12-23"))

    def down(y, t):
        raise OSError("[Errno 11001] getaddrinfo failed")
    for tf, n in (("1d", 60), ("5m", 75), ("15m", 25), ("1wk", 12)):
        df, src = CD.candles("ABC", tf, yahoo=down)
        assert abs(len(df) - n) <= 1 and "no connection" in src["label"] and src["retry"]
    with pytest.raises(LookupError, match="Check the internet"):
        CD.candles("NEW", "1d", yahoo=down)


def test_a_damaged_scan_history_or_record_does_not_stop_the_app(scans, monkeypatch):
    for db in (S.DB, LED.DB):
        db.write_bytes(b"\0" * 8192)
    assert S.latest_scan("eod") is None and LED._conn().execute("SELECT count(*) FROM signal").fetchone() == (0,)
    assert S.DB.with_name("scans.db.damaged").exists() and LED.DB.with_name("ledger.db.damaged").exists()
    assert sqlite3.connect(S.DB).execute("PRAGMA quick_check").fetchone() == ("ok",)


def test_a_condition_on_a_number_shows_it_once():
    from ps import engine as E
    fr = {"d": pd.DataFrame({"close": [72.11]}, index=pd.DatetimeIndex(["2026-12-24"]))}
    t = E.evaluate(fr, {"all": [{"field": "d.close", "op": ">", "ref": 50}]})["conditions"][0]["text"]
    assert t.endswith("72.11 > 50")
    assert isinstance(M.IST, object)
