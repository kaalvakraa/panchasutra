"""The stock search behind the bar on Market Lab, Ctrl+K and Paper trading."""
import datetime as dt

import pytest

from lab import prices as AN
from ps import api as API
from ps import data as D
from ps import nse2000 as N
from ps import paper as P

DAY = dt.date(2026, 12, 24)


@pytest.fixture(autouse=True)
def lists(tmp_path, monkeypatch):
    from sx import universe as U
    monkeypatch.setitem(U.U, "list", {"SBIN": {"name": "State Bank of India"}, "BHARTIARTL": {"name": "Bharti Airtel Ltd."}, "TATAMOTORS": {"name": ""}, "M&M": {"name": "Mahindra & Mahindra Ltd."}})
    monkeypatch.setattr(D, "universe", lambda refresh=False: {"fno": ["SBIN", "BHARTIARTL", "TATAMOTORS"], "cash": ["SBIN", "SBICARD", "TATAELXSI"], "fetched": 1})
    monkeypatch.setattr(N, "DAYS", tmp_path / "days")
    monkeypatch.setattr(P, "_LISTED", {"day": None, "names": {}})
    monkeypatch.setattr(P, "broker_quote", lambda s, **k: None)
    monkeypatch.setattr(P, "_last_close", lambda s: None)
    row = lambda sym, name, series="EQ", isin="INE1": {"sym": sym, "series": series, "isin": isin, "name": name, "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1.0, "value": 1.0, "prev": 1.0}
    N.put(DAY, [row("TATAMOTORS", "TATA MOTORS LIMITED"), row("TINYCO", "TINY COMPANY LTD", "BE"), row("SMECO", "SMALL CO", "SM"), row("NIFTYBEES", "NIP IND ETF", isin="INF1")])


def found(q, **k):
    return [r["symbol"] for r in P.search(q, **k)["results"] if not r.get("unlisted")]


def test_by_symbol_and_by_name():
    assert found("sbi") == ["SBIN", "SBICARD"]
    assert found("airtel") == ["BHARTIARTL"] and found("state bank") == ["SBIN"] and found("  bank   of  ") == ["SBIN"]
    assert found("tata") == ["TATAMOTORS", "TATAELXSI"] and found("tata mot") == ["TATAMOTORS"]      # its name comes from NSE's file
    assert found("m&m") == ["M&M"] and found("M & M") == ["M&M"] and found("sbi card") == ["SBICARD"]


def test_every_nse_share_but_no_funds_or_sme():
    assert found("tiny") == ["TINYCO"] and found("smeco") == [] and "NIFTYBEES" not in found("nifty")


def test_indices_only_where_a_chart_opens():
    assert found("sensex", index=True) == ["SENSEX"] and found("nifty", index=True)[0] == "NIFTY" and "BANKNIFTY" in found("nifty", index=True)
    assert found("sensex") == []                                    # it cannot be paper traded
    assert API.get("/api/ps/paper/search", {"q": "sensex", "index": "1"})["results"][0]["symbol"] == "SENSEX"


def test_all_thirty_sensex_stocks_are_on_the_shipped_list():
    from pathlib import Path
    have = {x.split(",")[0].strip() for x in (Path(N.__file__).parent / "data" / "universe_fallback.csv").read_text(encoding="utf-8").splitlines()}
    sensex = "ADANIPORTS ASIANPAINT AXISBANK BAJFINANCE BAJAJFINSV BEL BHARTIARTL ETERNAL HCLTECH HDFCBANK HINDUNILVR ICICIBANK INFY ITC KOTAKBANK LT M&M MARUTI NTPC POWERGRID RELIANCE SBIN SUNPHARMA TATASTEEL TCS TECHM TITAN TRENT ULTRACEMCO INDIGO".split()
    assert [s for s in sensex if s not in have] == []


def test_a_closed_day_shows_the_last_change(monkeypatch):
    monkeypatch.setattr(P, "broker_quote", lambda s, **k: {"ltp": 110.0, "prev": 110.0, "t": 1.0, "src": "polled"})
    monkeypatch.setattr(AN, "day_base", lambda s, ltp, prev, now=None: 100.0)
    assert P.search("sbin")["results"][0]["quote"]["chg_pct"] == 10.0


def test_odd_input():
    for q in ("", "   ", None, "%", "<b>", "x" * 500, 5):
        P.search(q, index=True)
