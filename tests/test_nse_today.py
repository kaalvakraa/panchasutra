"""NSE cash 2000 on the newest data: NSE's newest file before every run, and today's prices from the broker."""
import datetime as dt
import urllib.error

import numpy as np
import pandas as pd
import pytest

from lab import brokers as B
from lab import prices as AN
from ps import nse2000 as N
from ps import nse_today as T
from ps import pinedata as PD
from sm import market as M
from tests.test_nse2000_start import done, fresh  # noqa: F401

DAYS = [d.date() for d in pd.bdate_range(end="2026-12-23", periods=40)]
TODAY = dt.date(2026, 12, 24)


def at(h, m, d=24):
    return dt.datetime(2026, 12, d, h, m, tzinfo=M.IST)


def line(sym, close, series="EQ", vol=1e6, prev=None, **k):
    return {"sym": sym, "series": series, "isin": f"INE{sym}", "name": sym, "open": close, "high": close * 1.01, "low": close * .99, "close": close, "volume": vol, "value": vol * close,
            "prev": prev or close, **k}


@pytest.fixture
def market(monkeypatch, fresh):  # noqa: F811
    monkeypatch.setattr(M, "holidays", lambda: {"2026-12-25"})
    clock = {"now": at(11, 30)}
    monkeypatch.setattr(M, "now_ist", lambda: clock["now"])
    monkeypatch.setattr(PD, "_daily", lambda s: None)
    monkeypatch.setattr(N, "_get", lambda day: (_ for _ in ()).throw(urllib.error.HTTPError("", 404, "", {}, None)))
    for i, d in enumerate(DAYS):
        N.put(d, [line("UP", 100 + i, vol=1e6 + i), line("FLAT", 50, series="BE", vol=2e5), line("SPLIT", 1000, vol=3e5), line("QUIET", 70, vol=4e5 + (i == len(DAYS) - 1))])
    N._set_meta(on=True)
    monkeypatch.setattr(N, "missing", lambda now=None, want=N.WANT: [TODAY] if clock["now"] >= at(18, 15) and TODAY not in N.have() else [])
    T._LAST["key"] = None
    fy = B.ALL["fyers"]
    monkeypatch.setattr(fy, "prime", False, raising=False)
    monkeypatch.setattr(AN, "mode", lambda: "fyers")
    monkeypatch.setattr(AN, "saved", lambda *a, **k: True)
    monkeypatch.setattr(AN, "_session", lambda b: {"token": "t"})
    monkeypatch.setattr(AN, "_keys", lambda b, d=None: {"api_key": "K", "api_secret": "S"})
    quotes = {"NSE:UP-EQ": (150, 140, 152, 139, 139, 9e5), "NSE:FLAT-BE": (50, 50, 51, 49, 50, 1e5), "NSE:SPLIT-EQ": (201, 200, 205, 198, 200, 9e5),
              "NSE:QUIET-EQ": (70, 70, 70 * 1.01, 70 * .99, 70, 4e5 + 1)}
    asked = []

    def call(who, url, headers=None, body=None, **k):
        from urllib.parse import parse_qs, urlparse
        names = parse_qs(urlparse(url).query)["symbols"][0].split(",")
        asked.append(names)
        if clock.get("fail"):
            raise clock["fail"]
        return {"s": "ok", "d": [{"n": n, "s": "ok", "v": dict(zip(("lp", "open_price", "high_price", "low_price", "prev_close_price", "volume"), quotes[n]))} if n in quotes
                                 else {"n": n, "s": "error", "v": {}} for n in names]}
    monkeypatch.setattr(B, "call", call)
    monkeypatch.setattr(N.D, "universe", lambda refresh=False: {"fno": ["UP"], "cash": ["UP"], "fetched": 1})
    return {"clock": clock, "quotes": quotes, "asked": asked}


def test_when_todays_prices_are_wanted(monkeypatch):
    monkeypatch.setattr(M, "holidays", lambda: {"2026-12-25"})
    y = dt.date(2026, 12, 23)
    assert not T.wanted(y, at(9, 10)) and T.wanted(y, at(9, 16)) and T.wanted(y, at(17, 0)) and not T.wanted(TODAY, at(19, 0))
    assert not T.wanted(y, at(12, 0, 25)) and not T.wanted(y, at(12, 0, 26))              # a holiday, a Saturday
    assert not T.final(at(15, 31)) and T.final(at(15, 32))


def test_todays_candle_beside_the_finished_ones(market):
    p = N.panel()
    q, only, left, about = N._with_today(p)
    assert market["asked"] == [["NSE:UP-EQ", "NSE:SPLIT-EQ", "NSE:QUIET-EQ", "NSE:FLAT-BE"]] or sorted(market["asked"][0]) == sorted(["NSE:UP-EQ", "NSE:SPLIT-EQ", "NSE:QUIET-EQ", "NSE:FLAT-BE"])
    assert about["from"] == "FYERS" and about["final"] is False and about["stocks"] == 3
    up = q.frame("UP")
    assert up.index[-1].date() == TODAY and list(up.iloc[-1]) == [140, 152, 139, 150, 9e5] and len(p.frame("UP")) == len(up) - 1
    assert q.at["QUIET"] not in only and left["no_candle"] == 1                             # not traded today: the broker still sends yesterday's
    s = q.frame("SPLIT")["close"]
    assert s.iloc[-1] == 201 and s.iloc[-2] == pytest.approx(200) and p.frame("SPLIT")["close"].iloc[-1] == 1000      # 1:5 today
    assert N.have()[-1] == DAYS[-1]                                                         # nothing of it is kept as a file


def test_a_second_run_soon_after_asks_nothing_and_after_the_close_asks_again(market):
    N._with_today(N.panel())
    N._with_today(N.panel())
    assert len(market["asked"]) == 1
    market["clock"]["now"] = at(15, 45)
    assert N._with_today(N.panel())[3]["final"] is True and len(market["asked"]) == 2


@pytest.mark.parametrize("why, change", [
    ("Connect your broker", lambda mp: (mp.setattr(AN, "mode", lambda: "free"), mp.setattr(AN, "saved", lambda *a, **k: False))),
    ("Log in to FYERS", lambda mp: mp.setattr(AN, "_session", lambda b: None))])
def test_without_a_broker_the_finished_candles_are_used_and_it_says_so(market, monkeypatch, why, change):
    change(monkeypatch)
    p = N.panel()
    q, only, _, about = N._with_today(p)
    assert q is p and only is None and why in about["why"] and not market["asked"]


@pytest.mark.parametrize("fail", [ValueError("FYERS asked to slow down"), B.Refused("FYERS refused: token"), B.Later("FYERS: today's request allowance is used up", 9)])
def test_a_broker_that_fails_does_not_stop_the_run(market, fail):
    market["clock"]["fail"] = fail
    p = N.panel()
    q, _, _, about = N._with_today(p)
    assert q is p and about["why"].startswith("FYERS") and "from" not in about


def test_too_few_prices_are_not_used(market):
    for k in list(market["quotes"])[1:]:
        del market["quotes"][k]
    assert "only 1 of 4" in N._with_today(N.panel())[3]["why"]


def test_one_bad_request_among_many(market, monkeypatch):
    stocks = [{"sym": f"S{i}", "series": "EQ"} for i in range(200)]
    n = {"i": 0}

    def call(who, url, *a, **k):
        from urllib.parse import parse_qs, urlparse
        n["i"] += 1
        if n["i"] == 2:
            raise ValueError("Could not reach FYERS")
        return {"s": "ok", "d": [{"n": x, "v": {"lp": 10, "open_price": 10, "high_price": 11, "low_price": 9, "prev_close_price": 10, "volume": 5}} for x in parse_qs(urlparse(url).query)["symbols"][0].split(",")]}
    monkeypatch.setattr(B, "call", call)
    rows, name, _ = T.fetch(stocks)
    assert n["i"] == 4 and len(rows) == 150 and name == "FYERS"


def run(picks=("f:1",)):
    assert N.run(list(picks), log=lambda *a: None)
    done()
    return N.result()


def test_a_run_in_market_hours_then_the_evening_file(market, monkeypatch):
    r = run(["w:20-day breakout"])
    v = N.view()["result"]
    assert r["day"] == "2026-12-24" and v["today"]["from"] == "FYERS" and v["old"] is False
    x = N.rows(min_crore=0)["rows"]
    assert all("not finished" in y["no_plan"] and y["plan"] is None for y in x)
    market["clock"]["now"] = at(19, 0)
    monkeypatch.setattr(N, "_get", lambda day: day)
    monkeypatch.setattr(N.BH, "table", lambda raw, day: [line("UP", 151, prev=139), line("FLAT", 50, series="BE"), line("SPLIT", 201, prev=200), line("QUIET", 70)])
    r = run(["w:20-day breakout"])                                                           # the newest file first, then the run on it
    assert N.have()[-1] == TODAY and r["day"] == "2026-12-24" and r["today"] is None and r["note"] is None
    assert N.view()["result"]["old"] is False


def test_a_list_made_from_live_prices_is_old_once_the_file_is_here(market):
    run()
    N.put(TODAY, [line("UP", 151), line("FLAT", 50, series="BE")])
    assert N.view()["result"]["old"] is True


def test_the_newest_file_cannot_be_had(market):
    market["clock"]["now"] = at(19, 0)
    r = run()
    assert r["day"] == "2026-12-24" and r["today"]["final"] is True and "not out yet" in r["note"]      # the broker's closing prices stand in
    assert N.STATE["error"] is None


def test_why_it_matched_uses_the_same_prices(market):
    run()
    assert N.why("UP", "f:1")["conditions"]
    N._TODAY.update(p=None, time=None)
    with pytest.raises(ValueError, match="Press Run now"):
        N.why("UP", "f:1")


def test_stop_while_the_prices_come(market, monkeypatch):
    def slow(*a, **k):
        N.STATE["cancel"] = True
        raise InterruptedError
    monkeypatch.setattr(T, "fetch", slow)
    N.run(["f:1"], log=lambda *a: None)
    done()
    assert N.STATE["text"] == "stopped" and N.result() is None


def test_nifty_has_today_too(market, monkeypatch):
    ix = pd.DatetimeIndex([pd.Timestamp(d).tz_localize(M.IST) + pd.Timedelta(hours=9, minutes=15) for d in DAYS])
    d = pd.DataFrame({k: np.linspace(24000, 25000, len(ix)) for k in ("open", "high", "low", "close", "volume")}, index=ix)
    monkeypatch.setattr(PD, "_daily", lambda s: d)
    monkeypatch.setitem(AN.HUB, "NIFTY", {"ltp": 25100.0, "open": 25010.0, "high": 25120.0, "low": 24990.0})
    n = T.nifty(TODAY)
    assert n.index[-1].date() == TODAY and n["close"].iloc[-1] == 25100 and len(d) == len(DAYS)
    monkeypatch.setitem(AN.HUB, "NIFTY", {})
    assert T.nifty(TODAY)["close"].iloc[-1] == 25000                                          # not known: the last one stands in


def test_the_evening_file_that_is_not_out_yet_is_no_error(market):
    market["clock"]["now"] = at(18, 20)
    N._TRIED["at"] = 0.0
    assert N.look(at(18, 20), log=lambda *a: None) is True
    done()
    assert N.STATE["error"] is None and N.have()[-1] == DAYS[-1]
