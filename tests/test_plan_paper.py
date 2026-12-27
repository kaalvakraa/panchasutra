"""Trade plans (entry, stop, targets, quantity) and paper trading (orders, fills, stops, targets, square-off)."""
import datetime as dt

import pytest

from ps import paper as P
from ps import plan as PLAN
from sm import market as M


# ----------------------------------------------------------------------------- plan
def test_long_plan_buys_above_the_high_and_stops_under_the_low():
    p = PLAN.make("buy", high=102.0, low=99.0, close=101.5, atr=3.0, capital=100000, risk_pct=1.0)
    assert p["entry"] == 102.01                   # one tick over the high (Rs 0.01 under Rs 250)
    assert p["stop"] == 99.0                      # the bar's low: 3.01 away, within 0.5 to 1.5 ATR
    assert p["target1"] == pytest.approx(102.01 + 1.5 * 3.01, abs=0.011)
    assert p["target2"] == pytest.approx(102.01 + 3.0 * 3.01, abs=0.011)
    assert p["qty"] == int(1000 // 3.01)          # 1% of Rs 1,00,000 at risk
    assert p["risk_rupees"] <= 1000


def test_short_plan_is_the_mirror():
    p = PLAN.make("sell", high=510.0, low=500.0, close=501.0, atr=8.0)
    assert p["entry"] == 499.95                   # one tick (Rs 0.05 over Rs 250) under the low
    assert p["stop"] > p["entry"] and p["target1"] < p["entry"] and p["target2"] < p["target1"]
    assert p["stop"] == pytest.approx(510.0, abs=0.06)


def test_stop_distance_is_kept_between_half_and_one_and_a_half_atr():
    tiny = PLAN.make("buy", high=100.2, low=100.0, close=100.1, atr=4.0)
    assert tiny["risk"] >= 2.0 - 0.02              # half an ATR at least
    huge = PLAN.make("buy", high=120.0, low=90.0, close=118.0, atr=4.0)
    assert huge["risk"] <= 6.0 + 0.02              # one and a half ATR at most


def test_quantity_never_costs_more_than_the_capital():
    p = PLAN.make("buy", high=5000.0, low=4999.0, close=5000.0, atr=10.0, capital=20000, risk_pct=5)
    assert p["qty"] * p["entry"] <= 20000


def test_prices_sit_on_the_tick():
    for side in ("buy", "sell"):
        p = PLAN.make(side, high=1234.56, low=1201.13, close=1220.0, atr=17.3)
        for k in ("entry", "stop", "target1", "target2"):
            assert round(p[k] / 0.05, 6) == round(p[k] / 0.05), (side, k, p[k])


def test_bad_bars_give_no_plan():
    assert PLAN.make("buy", high=0, low=0, close=0, atr=1) is None
    assert PLAN.make("buy", high=9, low=10, close=9.5, atr=1) is None


def test_plan_from_stored_bars(monkeypatch):
    import numpy as np
    import pandas as pd
    from ps import data as D
    idx = pd.date_range("2026-12-01", periods=40, freq="1D", tz=M.IST)
    c = np.linspace(100, 140, 40)
    df = pd.DataFrame({"open": c - 1, "high": c + 2, "low": c - 2, "close": c, "volume": 1000.0}, index=idx)
    monkeypatch.setattr(D, "_load", lambda sym, tf: df if tf == "1d" else None)
    monkeypatch.setattr(PLAN, "_stamp", lambda sym, tf: ("fixed", sym))
    p = PLAN.for_symbol("ZZZ", "eod", "bull")
    assert p["side"] == "buy" and p["entry"] == pytest.approx(142.01, abs=0.01) and p["timeframe"] == "1d"
    assert "Buy above" in p["basis"]
    assert PLAN.for_symbol("ZZZ", "eod", "bear")["side"] == "sell"


# ----------------------------------------------------------------------------- paper trading
OPEN_DAY = dt.datetime(2026, 12, 16, 11, 0, tzinfo=M.IST)          # a Wednesday, market open


@pytest.fixture
def paper(monkeypatch, tmp_path):
    monkeypatch.setattr(P, "PATH", tmp_path / "paper.json")
    monkeypatch.setattr(P, "DB", tmp_path / "paper.db")
    monkeypatch.setattr(P, "BACKUPS", tmp_path / "backups")
    monkeypatch.setattr(P, "EXPORTS", tmp_path / "exports")
    P._STATE["doc"] = None
    P._STATE["backup_day"] = None
    P._QUOTES.clear()
    P._MARK.clear()
    prices = {}

    def quote(sym, fetch=False):
        return {"ltp": prices[sym], "prev": None, "t": 1.0, "src": "live"} if sym in prices else None

    monkeypatch.setattr(P, "broker_quote", quote)
    monkeypatch.setattr(P, "quote", quote)
    monkeypatch.setattr(P, "_ensure_loop", lambda: None)
    monkeypatch.setattr(P, "_make_live", lambda s: None)
    monkeypatch.setattr(M, "market_status", lambda t=None: "open")
    monkeypatch.setattr(M, "is_open", lambda: True)
    monkeypatch.setattr(M, "holidays", lambda: set())
    monkeypatch.setattr(M, "now_ist", lambda: OPEN_DAY)
    P.set_settings({"costs": False, "slippage": "off"})       # these tests check prices; costs have their own tests
    return prices


def test_market_order_fills_now_and_pnl_follows_the_price(paper):
    paper["TCS"] = 3500.0
    t = P.place({"symbol": "tcs", "side": "buy", "qty": 10, "product": "intraday"})
    assert t["status"] == "open" and t["fill_price"] == 3500.0
    paper["TCS"] = 3512.5
    v = P.view()
    assert v["open"][0]["pnl"] == 125.0 and v["open"][0]["src"] == "live"
    assert v["totals"]["unrealized"] == 125.0 and v["totals"]["invested"] == 35000.0


def test_order_at_a_price_waits_then_fills_when_touched(paper):
    paper["INFY"] = 1500.0
    t = P.place({"symbol": "INFY", "side": "buy", "qty": 5, "price": 1510, "stop": 1495, "target": 1540, "source": "suggested"})
    assert t["status"] == "pending" and t["dir"] == "up" and t["source"] == "suggested"
    paper["INFY"] = 1505.0
    assert not P.step(OPEN_DAY)
    paper["INFY"] = 1512.0
    assert P.step(OPEN_DAY)
    tr = P._find(t["id"])
    assert tr["status"] == "open" and tr["fill_price"] == 1510.0        # the price passed 1510 between the checks
    paper["INFY"] = 1541.0
    assert P.step(OPEN_DAY)
    tr = P._find(t["id"])
    assert tr["status"] == "closed" and tr["exit_reason"] == "target hit" and tr["exit_price"] == 1540.0
    assert tr["pnl"] == pytest.approx((1540 - 1510) * 5)


def test_stop_closes_a_short(paper):
    paper["SBIN"] = 800.0
    t = P.place({"symbol": "SBIN", "side": "sell", "qty": 20, "stop": 810, "target": 780})
    paper["SBIN"] = 811.0
    P.step(OPEN_DAY)
    tr = P._find(t["id"])
    assert tr["exit_reason"] == "stop hit" and tr["exit_price"] == 810.0 and tr["pnl"] == -200.0


def test_intraday_trades_square_off_at_1520(paper):
    paper["ITC"] = 400.0
    a = P.place({"symbol": "ITC", "side": "buy", "qty": 10})
    b = P.place({"symbol": "ITC", "side": "buy", "qty": 10, "price": 390})
    c = P.place({"symbol": "ITC", "side": "buy", "qty": 10, "product": "delivery"})
    paper["ITC"] = 402.0
    P.step(OPEN_DAY.replace(hour=15, minute=21))
    assert P._find(a["id"])["exit_reason"] == "intraday square-off at 15:20"
    assert P._find(b["id"])["status"] == "cancelled"
    assert P._find(c["id"])["status"] == "open"


def test_wrong_orders_are_refused(paper):
    paper["TCS"] = 3500.0
    with pytest.raises(ValueError, match="stop must be below"):
        P.place({"symbol": "TCS", "side": "buy", "qty": 1, "stop": 3600})
    with pytest.raises(ValueError, match="target must be above"):
        P.place({"symbol": "TCS", "side": "buy", "qty": 1, "target": 3400})
    with pytest.raises(ValueError, match="whole number"):
        P.place({"symbol": "TCS", "side": "buy", "qty": 1.5})
    with pytest.raises(ValueError, match="intraday only"):
        P.place({"symbol": "TCS", "side": "sell", "qty": 1, "product": "delivery"})
    with pytest.raises(ValueError, match="NSE symbol"):
        P.place({"symbol": "../etc", "side": "buy", "qty": 1})
    with pytest.raises(ValueError, match="No price"):
        P.place({"symbol": "NOSUCH", "side": "buy", "qty": 1})


def test_close_cancel_modify_and_totals(paper):
    paper["HDFCBANK"] = 1700.0
    a = P.place({"symbol": "HDFCBANK", "side": "buy", "qty": 10})
    b = P.place({"symbol": "HDFCBANK", "side": "buy", "qty": 10, "price": 1650})
    P.modify({"id": a["id"], "stop": 1680, "target": 1750})
    assert P._find(a["id"])["stop"] == 1680
    with pytest.raises(ValueError):
        P.modify({"id": a["id"], "stop": 1720})
    P.cancel({"id": b["id"]})
    paper["HDFCBANK"] = 1710.0
    P.close({"id": a["id"]})
    v = P.view()
    assert v["totals"]["realized"] == 100.0 and v["totals"]["closed"] == 1 and v["totals"]["win_rate"] == 100
    assert [t["status"] for t in v["history"]] == ["cancelled", "closed"]


def test_trades_survive_a_restart(paper):
    paper["TCS"] = 3500.0
    P.place({"symbol": "TCS", "side": "buy", "qty": 2})
    P._STATE["doc"] = None
    assert P.view()["open"][0]["symbol"] == "TCS"


def test_settings_change_the_plans_quantity(paper):
    P.set_settings({"capital": 500000, "risk_pct": 2})
    assert {k: P.settings()[k] for k in ("capital", "risk_pct")} == {"capital": 500000.0, "risk_pct": 2.0}
    with pytest.raises(ValueError):
        P.set_settings({"risk_pct": 50})
    p = PLAN.make("buy", 102, 99, 101.5, 3.0, **{k: v for k, v in zip(("capital", "risk_pct"), (500000, 2))})
    assert p["qty"] == int(10000 // p["risk"])


def test_open_paper_stocks_stream_first(paper):
    from lab import prices as AN
    paper["ZOMATO"] = 200.0
    P.place({"symbol": "ZOMATO", "side": "buy", "qty": 1})
    old = dict(AN.STREAM_FIRST), dict(AN.STREAM_PRIORITY)
    try:
        AN.STREAM_FIRST["fn"] = P.open_symbols
        AN.STREAM_PRIORITY["fn"] = lambda: ["AAA", "BBB"]
        got = AN.choose_stream(["AAA", "BBB", "ZOMATO", "CCC"], 2)
        assert got[0] == "ZOMATO"
    finally:
        AN.STREAM_FIRST.update(old[0])
        AN.STREAM_PRIORITY.update(old[1])


def test_search_finds_symbols_and_allows_unlisted(paper, monkeypatch):
    from ps import data as D
    monkeypatch.setattr(D, "universe", lambda: {"cash": ["RELIANCE", "RELAXO", "TCS"], "fno": ["RELIANCE"]})
    monkeypatch.setattr(P, "_last_close", lambda s: None)
    r = P.search("rel")["results"]
    assert [x["symbol"] for x in r][:2] == ["RELIANCE", "RELAXO"]          # F&O stocks first
    assert r[-1]["unlisted"] and r[-1]["symbol"] == "REL"
    assert P.search("")["results"] == []
