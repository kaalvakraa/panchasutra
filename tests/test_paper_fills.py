"""Paper trading that does not flatter the results: ranges between checks, stop first, opening gaps, charges,
slippage, and the SQLite journal with its backups and export."""
import datetime as dt
import json
import sqlite3

import pytest

from ps import costs as COST
from ps import paper as P
from sm import market as M

DAY = dt.datetime(2026, 12, 16, 11, 0, tzinfo=M.IST)
YESTERDAY = "2026-12-15 14:00:00"


@pytest.fixture
def book(monkeypatch, tmp_path):
    monkeypatch.setattr(P, "PATH", tmp_path / "paper.json")
    monkeypatch.setattr(P, "DB", tmp_path / "paper.db")
    monkeypatch.setattr(P, "BACKUPS", tmp_path / "backups")
    monkeypatch.setattr(P, "EXPORTS", tmp_path / "exports")
    P._STATE["doc"] = None
    P._STATE["backup_day"] = None
    P._QUOTES.clear()
    P._MARK.clear()
    P.D.B.path("AAA", "1d").unlink(missing_ok=True)        # another test's candles: this stock has none
    quotes = {}

    def q(sym, fetch=False):
        v = quotes.get(sym)
        return dict(v, t=DAY.timestamp(), src="live", prev=None) if v else None

    monkeypatch.setattr(P, "broker_quote", q)
    monkeypatch.setattr(P, "quote", q)
    monkeypatch.setattr(P, "_ensure_loop", lambda: None)
    monkeypatch.setattr(P, "_make_live", lambda s: None)
    monkeypatch.setattr(M, "market_status", lambda t=None: "open")
    monkeypatch.setattr(M, "is_open", lambda: True)
    monkeypatch.setattr(M, "holidays", lambda: set())
    monkeypatch.setattr(M, "now_ist", lambda: DAY)
    monkeypatch.setattr(P, "_now", DAY.timestamp)          # run before 09:15, the real clock would call every check an early one
    P.set_settings({"costs": False, "slippage": "off"})
    return quotes


def test_a_target_touched_between_two_checks_counts(book):
    book["AAA"] = {"ltp": 100.0, "high": 101.0, "low": 99.0, "open": 99.5}
    t = P.place({"symbol": "AAA", "side": "buy", "qty": 10, "stop": 95, "target": 110})
    book["AAA"] = {"ltp": 104.0, "high": 111.0, "low": 99.0, "open": 99.5}     # the day high went past 110 and came back
    assert P.step(DAY)
    tr = P._find(t["id"])
    assert tr["exit_reason"] == "target hit" and tr["exit_price"] == 110.0


def test_when_stop_and_target_both_touch_the_stop_goes_first(book):
    book["AAA"] = {"ltp": 100.0, "high": 101.0, "low": 99.0, "open": 99.5}
    t = P.place({"symbol": "AAA", "side": "buy", "qty": 10, "stop": 95, "target": 110})
    book["AAA"] = {"ltp": 102.0, "high": 112.0, "low": 94.0, "open": 99.5}
    P.step(DAY)
    tr = P._find(t["id"])
    assert tr["exit_reason"] == "stop hit" and tr["exit_price"] == 95.0 and "stop is taken as first" in tr["note"]


def test_an_old_day_high_does_not_trigger_after_a_restart(book):
    book["AAA"] = {"ltp": 100.0, "high": 120.0, "low": 90.0, "open": 99.5}
    t = P.place({"symbol": "AAA", "side": "buy", "qty": 10, "stop": 95, "target": 110})
    P._MARK.clear()                                  # the app restarted: nothing is known about what happened before
    P.step(DAY)
    assert P._find(t["id"])["status"] == "open"


def test_a_gap_past_the_stop_exits_at_the_open(book):
    book["AAA"] = {"ltp": 100.0}
    t = P.place({"symbol": "AAA", "side": "buy", "qty": 10, "stop": 95, "target": 110, "product": "delivery"})
    tr = P._find(t["id"])
    tr["fill_time"] = YESTERDAY                      # bought yesterday; today opened at 90
    P._MARK.clear()
    book["AAA"] = {"ltp": 91.0, "high": 92.0, "low": 89.0, "open": 90.0}
    P.step(DAY)
    assert tr["exit_price"] == 90.0 and "opened past the stop" in tr["exit_reason"]


def test_a_gap_past_a_waiting_buy_above_fills_at_the_open(book):
    book["AAA"] = {"ltp": 100.0}
    t = P.place({"symbol": "AAA", "side": "buy", "qty": 10, "price": 105, "product": "delivery"})
    tr = P._find(t["id"])
    tr["created"] = YESTERDAY
    P._MARK.clear()
    book["AAA"] = {"ltp": 109.0, "high": 109.5, "low": 107.5, "open": 108.0}
    P.step(DAY)
    assert tr["status"] == "open" and tr["fill_price"] == 108.0 and tr["fill_kind"] == "at the open"


def test_charges_for_an_intraday_round_trip():
    c = COST.charges("intraday", 100000.0, 101000.0)
    assert c["brokerage"] == 40.0                    # Rs 20 cap on each order
    assert c["stt"] == 25.25                          # 0.025% of the sell
    assert c["stamp"] == 3.0                          # 0.003% of the buy
    assert c["exchange"] == pytest.approx(6.17, abs=0.01)
    assert c["gst"] == pytest.approx(0.18 * (40 + 6.1707 + 0.201), abs=0.01)
    assert c["total"] == pytest.approx(82.97, abs=0.02)


def test_delivery_pays_stt_both_ways_and_a_dp_charge_on_the_sale():
    c = COST.charges("delivery", 50000.0, 52000.0)
    assert c["brokerage"] == 0 and c["stt"] == pytest.approx(102.0) and c["dp"] == 15.34 and c["stamp"] == 7.5


def test_costs_and_slippage_come_off_a_closed_trade(book, monkeypatch):
    monkeypatch.setattr(COST, "turnover", lambda sym, today=None: 10e7)     # Rs 10 crore a day: thin, 0.10%
    P.set_settings({"costs": True, "slippage": "auto"})
    book["THIN"] = {"ltp": 1000.0}
    t = P.place({"symbol": "THIN", "side": "buy", "qty": 100, "target": 1050, "stop": 950})
    tr = P._find(t["id"])
    assert tr["slippage_pct"] == 0.10 and tr["fill_price"] == 1001.0       # a market buy pays a little more
    v = P.view()["open"][0]
    assert v["gross_pnl"] == pytest.approx(-100.0) and v["pnl"] < v["gross_pnl"] and v["costs_est"] > 0
    book["THIN"] = {"ltp": 1051.0}
    P.step(DAY)
    assert tr["exit_price"] == 1050.0                                    # a target fills at its price
    assert tr["gross_pnl"] == pytest.approx(4900.0)
    assert tr["pnl"] == pytest.approx(4900.0 - tr["costs"]["total"]) and tr["costs"]["total"] > 0
    tot = P.view()["totals"]
    assert tot["realized"] == pytest.approx(tr["pnl"]) and tot["costs"] == pytest.approx(tr["costs"]["total"])


def test_a_stop_exit_gets_slippage(book, monkeypatch):
    monkeypatch.setattr(COST, "turnover", lambda sym, today=None: 1e9)       # liquid: 0.03%
    P.set_settings({"slippage": "auto"})
    book["LIQ"] = {"ltp": 1000.0, "high": 1001.0, "low": 999.0}
    t = P.place({"symbol": "LIQ", "side": "buy", "qty": 10, "price": 990, "stop": 980})   # a limit buy below
    book["LIQ"] = {"ltp": 989.0, "high": 1001.0, "low": 989.0}
    P.step(DAY)
    tr = P._find(t["id"])
    assert tr["fill_price"] == 990.0 and tr["fill_kind"] == "limit"         # no slippage on a limit fill
    book["LIQ"] = {"ltp": 979.0, "high": 1001.0, "low": 979.0}
    P.step(DAY)
    assert tr["exit_price"] == pytest.approx(round(980 * (1 - 0.0003), 2))


def test_the_journal_keeps_every_step_and_cannot_be_edited(book):
    book["AAA"] = {"ltp": 100.0}
    t = P.place({"symbol": "AAA", "side": "buy", "qty": 1})
    P.close({"id": t["id"]})
    kinds = [e["kind"] for e in P.journal(trade_id=t["id"])][::-1]
    assert kinds == ["order", "filled", "closed"]
    con = sqlite3.connect(str(P.DB))
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("UPDATE events SET kind = 'x'")
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("DELETE FROM events")
    con.close()


def test_old_json_trades_move_into_the_database(book):
    P.PATH.write_text(json.dumps({"settings": {"capital": 250000.0, "risk_pct": 1.5}, "next_id": 8,
                                  "trades": [{"id": 7, "symbol": "TCS", "side": "buy", "qty": 1, "product": "delivery",
                                              "status": "closed", "fill_price": 3000.0, "exit_price": 3100.0, "pnl": 100.0,
                                              "created": "2026-12-01 10:00:00", "exit_time": "2026-12-02 10:00:00"}]}))
    P._STATE["conn"].close()                          # a fresh install: no database yet
    P._STATE["conn"] = None
    for f in P.DB.parent.glob("paper.db*"):
        f.unlink()
    P._STATE["doc"] = None
    v = P.view()
    assert v["history"][0]["id"] == 7 and v["settings"]["capital"] == 250000.0
    assert not P.PATH.exists() and P.PATH.with_suffix(".json.migrated").exists()
    P._STATE["doc"] = None
    assert P._doc()["next_id"] == 8 and len(P._doc()["trades"]) == 1        # read back from the database


def test_backup_once_a_day_and_csv_export(book):
    book["AAA"] = {"ltp": 100.0}
    P.place({"symbol": "AAA", "side": "buy", "qty": 1, "origin": "=HYPERLINK(1)"})
    b = P.backup()
    assert b.exists() and b.name == "paper-2026-12-16.db"
    con = sqlite3.connect(str(b))
    assert con.execute("SELECT COUNT(*) FROM trades").fetchone()[0] == 1
    con.close()
    for i in range(20):
        (P.BACKUPS / f"paper-2026-11-{i + 1:02d}.db").write_bytes(b"")
    P._STATE["backup_day"] = None
    P.backup()
    assert len(list(P.BACKUPS.glob("paper-*.db"))) == P.KEEP_BACKUPS
    path = P.export_csv()
    text = path.read_text(encoding="utf-8")
    assert text.splitlines()[0].lstrip("\ufeff").startswith("id,symbol,side")
    assert "'=HYPERLINK(1)" in text                   # a spreadsheet will not run it


# ---------------------------------------------------------------- F13: fresh prices only; F6: the intraday cutoff
def test_a_market_order_on_a_delayed_price_waits_for_a_live_one(book, monkeypatch):
    book["AAA"] = {"ltp": 100.0, "high": 101.0, "low": 99.0, "open": 99.5}
    real = P.broker_quote
    monkeypatch.setattr(P, "broker_quote", lambda s: None)                           # only Yahoo's delayed price
    monkeypatch.setattr(P, "quote", lambda s, fetch=False: {"ltp": 100.0, "t": DAY.timestamp(), "src": "delayed", "prev": None})
    t = P.place({"symbol": "AAA", "side": "buy", "qty": 10})
    assert t["status"] == "pending" and t["wait"] == P.WAIT_LIVE
    P.step(DAY)
    assert P._find(t["id"])["status"] == "pending"
    monkeypatch.setattr(P, "broker_quote", real)                                     # the broker's stream comes back
    P.step(DAY)
    tr = P._find(t["id"])
    assert tr["status"] == "open" and tr["fill_price"] == 100.0 and "wait" not in tr


def test_polled_prices_fill_only_while_a_minute_old_and_say_so(book, monkeypatch):
    now = {"t": 1_000_000.0}
    monkeypatch.setattr(P, "_now", lambda: now["t"])
    q = {"ltp": 100.0, "src": "polled", "recv": now["t"] - 30, "t": now["t"] - 30, "prev": None, "high": 101.0, "low": 99.0}
    monkeypatch.setattr(P, "broker_quote", lambda s: dict(q))
    monkeypatch.setattr(P, "quote", lambda s, fetch=False: dict(q))
    t = P.place({"symbol": "AAA", "side": "buy", "qty": 10})
    tr = P._find(t["id"])
    assert tr["status"] == "open" and "Polled fill" in tr["note"]
    q["recv"] = q["t"] = now["t"] - 61                                               # older than a minute
    t2 = P.place({"symbol": "AAA", "side": "buy", "qty": 10})
    assert P._find(t2["id"])["status"] == "pending"


def test_stops_and_targets_never_trigger_on_delayed_prices(book, monkeypatch):
    book["AAA"] = {"ltp": 100.0, "high": 101.0, "low": 99.0, "open": 99.5}
    t = P.place({"symbol": "AAA", "side": "buy", "qty": 10, "stop": 95, "target": 110})
    monkeypatch.setattr(P, "broker_quote", lambda s: None)
    P._QUOTES["AAA"] = {"ltp": 90.0, "high": 101.0, "low": 89.0, "t": DAY.timestamp(), "src": "delayed"}
    P.step(DAY)
    assert P._find(t["id"])["status"] == "open"


def test_the_1520_close_uses_the_last_live_price_seen(book, monkeypatch):
    book["AAA"] = {"ltp": 100.0, "high": 101.0, "low": 99.0, "open": 99.5}
    t = P.place({"symbol": "AAA", "side": "buy", "qty": 10})
    book["AAA"] = {"ltp": 103.0, "high": 103.0, "low": 99.0, "open": 99.5}
    P.step(DAY)                                                                    # checked on a live 103
    monkeypatch.setattr(P, "broker_quote", lambda s: None)                          # the stream drops before 15:20
    monkeypatch.setattr(P, "quote", lambda s, fetch=False: {"ltp": 80.0, "t": 1, "src": "delayed", "prev": None})
    P.step(DAY.replace(hour=15, minute=21))
    tr = P._find(t["id"])
    assert tr["status"] == "closed" and tr["exit_price"] == 103.0


def test_no_intraday_paper_ticket_after_the_cutoff(book, monkeypatch):
    book["AAA"] = {"ltp": 100.0, "high": 101.0, "low": 99.0, "open": 99.5}
    monkeypatch.setattr(M, "now_ist", lambda: DAY.replace(hour=15, minute=16))
    with pytest.raises(ValueError, match="after 15:15"):
        P.place({"symbol": "AAA", "side": "buy", "qty": 10, "product": "intraday"})
    assert P.place({"symbol": "AAA", "side": "buy", "qty": 10, "product": "delivery"})["status"] == "open"
    P.set_settings({"intraday_cutoff": "15:18"})
    assert P.place({"symbol": "AAA", "side": "buy", "qty": 1, "product": "intraday"})["status"] == "open"


def test_late_intraday_signals_are_info_only(monkeypatch):
    from ps import api as API
    monkeypatch.setattr(M, "is_trading_day", lambda d, hol=None: True)
    monkeypatch.setattr(P, "settings", lambda: dict(P.DEFAULTS))
    assert API.intraday_info_only(now=DAY.replace(hour=15, minute=10)) is None
    msg = API.intraday_info_only(now=DAY.replace(hour=15, minute=16))
    assert msg.startswith("Info only") and "15:15" in msg and "15:20" in msg


def test_charges_preview_before_the_fill():
    from ps import api
    r = api.get("/api/ps/paper/charges", {"side": "buy", "product": "intraday", "qty": "10", "entry": "1000", "stop": "990", "target": "1030"})
    assert r["target"]["gross"] == 300.0 and r["stop"]["gross"] == -100.0
    if r["costs_on"]:
        assert 0 < r["target"]["charges"]["total"] < 50
        assert r["target"]["net"] == round(300.0 - r["target"]["charges"]["total"], 2)
    s = api.get("/api/ps/paper/charges", {"side": "sell", "product": "intraday", "qty": "5", "entry": "200", "target": "190"})
    assert s["target"]["gross"] == 50.0 and "stop" not in s


def test_view_has_a_daily_summary(monkeypatch):
    from ps import paper as P
    monkeypatch.setattr(P, "_ensure_loop", lambda: None)      # no background price loop (it would ask Yahoo)
    v = P.view()
    s = v["today"]
    assert set(s) >= {"closed", "won", "lost", "costs", "pnl", "best", "worst"}
    assert s["closed"] >= s["won"] + s["lost"]
