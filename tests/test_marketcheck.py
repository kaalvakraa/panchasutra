"""The market's condition (Nifty's trend, India VIX) and what it does to the suggested quantities."""
import datetime as dt
import json

import numpy as np
import pandas as pd
import pytest

from ps import api as API
from ps import marketcheck as MC
from ps import plan as PLAN
from sm import market as M

NOW = dt.datetime(2026, 12, 21, 10, 0, tzinfo=M.IST)          # a Monday morning


def series(values, end="2026-12-18"):
    idx = pd.bdate_range(end=end, periods=len(values)).tz_localize(M.IST) + pd.Timedelta(hours=9, minutes=15)
    c = np.asarray(values, float)
    return pd.DataFrame({"open": c, "high": c * 1.005, "low": c * 0.995, "close": c, "volume": 0.0}, index=idx)


UP, DOWN = np.linspace(20000, 26000, 300), np.linspace(26000, 20000, 300)
CALM = np.linspace(20, 12, 300)
WILD = np.r_[13.0 + np.arange(299) % 3, 28.0]


@pytest.fixture
def store(monkeypatch, tmp_path):
    from ps import scanner as SC
    bars = {}
    monkeypatch.setattr(MC.D, "_load", lambda s, tf: bars.get(s))
    monkeypatch.setattr(MC, "_MEM", {"key": None, "st": None})
    monkeypatch.setattr(MC, "_RUN", {"done": None, "tried": 0.0})
    monkeypatch.setattr(SC, "SETTINGS", tmp_path / "settings.json")
    return bars


@pytest.mark.parametrize("nifty,vix,trend,high,long_,short", [
    (UP, CALM, "up", False, 1.0, 1.0), (DOWN, CALM, "down", False, 0.5, 1.0),
    (UP, WILD, "up", True, 1.0, 0.5), (DOWN, WILD, "down", True, 0.5, 0.5)])
def test_the_condition_and_what_it_does(store, nifty, vix, trend, high, long_, short):
    store.update(NIFTY=series(nifty), INDIAVIX=series(vix))
    s = MC.state(NOW)
    assert (s["known"], s["trend"], s["vix_high"], s["long"]["factor"], s["short"]["factor"]) == (True, trend, high, long_, short)
    assert s["as_of"] == "2026-12-18" and s["as_of_text"] == "18 Dec"
    assert f"VIX {vix[-1]:.1f} ({'high' if high else 'normal'})" in s["text"]


def test_a_dip_in_a_rising_market_is_mixed_and_cuts_nothing(store):
    store.update(NIFTY=series(np.r_[np.linspace(20000, 26000, 290), np.full(10, 25200.0)]), INDIAVIX=series(CALM))
    s = MC.state(NOW)
    assert s["trend"] == "mixed" and s["long"]["why"] is None and s["short"]["why"] is None
    assert "Nifty mixed, above its 200-day average" in s["text"]


def test_todays_unfinished_candle_does_not_count(store):
    store.update(NIFTY=series(np.r_[UP, 5000.0], end="2026-12-21"), INDIAVIX=series(CALM))      # a crash still going on
    s = MC.state(NOW)
    assert s["as_of"] == "2026-12-18" and s["trend"] == "up"
    after = MC.state(NOW.replace(hour=15, minute=31))
    assert after["as_of"] == "2026-12-21" and after["trend"] != "up"


def test_old_or_missing_prices_change_nothing(store):
    assert MC.state(NOW)["known"] is False
    store.update(NIFTY=series(DOWN, end="2026-12-10"), INDIAVIX=series(WILD, end="2026-12-10"))
    s = MC.state(NOW)
    assert not s["known"] and "10 Dec 2026" in s["text"]
    p = {"side": "buy", "qty": 10, "risk": 2.0, "entry": 100.0}
    assert MC.sized(p, s) is p
    store["NIFTY"] = series(DOWN)                                                 # Nifty is fresh, VIX is not
    s = MC.state(NOW)
    assert s["known"] and s["vix"] is None and s["vix_high"] is None and "VIX not known" in s["text"]
    assert s["long"]["factor"] == 0.5 and s["short"]["factor"] == 1.0


def test_only_trades_against_the_market_are_halved(store):
    store.update(NIFTY=series(DOWN), INDIAVIX=series(CALM))
    s = MC.state(NOW)
    buy, sell = PLAN.make("buy", 102, 99, 101.5, 3.0), PLAN.make("sell", 102, 99, 99.5, 3.0)
    b = MC.sized(buy, s)
    assert b["qty"] == buy["qty"] // 2 and b["qty_full"] == buy["qty"]
    assert b["risk_rupees"] == round(b["qty"] * buy["risk"], 2) and b["capital_needed"] == round(b["qty"] * buy["entry"], 2)
    assert b["risk_of_capital_pct"] == 0.5 and "Half the usual" in b["market_note"] and "downtrend" in b["market_note"]
    assert {k: b[k] for k in ("entry", "stop", "target1", "target2")} == {k: buy[k] for k in ("entry", "stop", "target1", "target2")}
    assert MC.sized(sell, s) is sell and "market_note" not in buy                  # the plan itself is never changed
    assert MC.sized({**buy, "qty": 1}, s)["qty"] == 1
    assert MC.sized({**buy, "qty": None}, s)["qty"] is None                        # no capital set yet: only the note


def test_the_setting_turns_the_smaller_quantity_off_but_still_says_so(store):
    store.update(NIFTY=series(DOWN), INDIAVIX=series(CALM))
    assert API.post("/api/ps/settings", {"market_sizing": False})["settings"]["market_sizing"] is False
    p = PLAN.make("buy", 102, 99, 101.5, 3.0)
    got = MC.sized(p, MC.state(NOW))
    assert got["qty"] == p["qty"] and got["market_note"] == "Against the market: Nifty is in a downtrend"
    with pytest.raises(ValueError, match="market_sizing"):
        API.post("/api/ps/settings", {"market_sizing": "yes"})


def test_the_status_carries_it_and_a_fault_does_not_break_the_screens(store, monkeypatch):
    store.update(NIFTY=series(UP), INDIAVIX=series(CALM))
    monkeypatch.setattr(M, "now_ist", lambda: NOW)
    assert API._market()["trend"] == "up"
    monkeypatch.setattr(MC, "state", lambda now=None: 1 / 0)
    assert API._market() is None and MC.sized({"side": "buy", "qty": 4}, None) == {"side": "buy", "qty": 4}


def test_the_ledger_keeps_the_full_plan_and_notes_the_condition(store, monkeypatch, tmp_path):
    from ps import ledger as LED
    store.update(NIFTY=series(DOWN), INDIAVIX=series(CALM))
    monkeypatch.setattr(M, "now_ist", lambda: NOW)
    monkeypatch.setattr(LED, "DB", tmp_path / "ledger.db")
    f = {"id": 1, "bias": "bull", "family": "dmi", "all": [], "timeframe": "1d", "scan": "eod"}

    def plan(sym, kind, bias, st):
        return {"entry": 100.0, "stop": 95.0, "target1": 107.5, "qty": 200}
    try:
        assert LED.record("eod", [{"filter_id": 1, "symbol": "TCS", "details": {}}], [f], NOW.date(), plan_fn=plan) == 1
        qty, q = LED._conn().execute("SELECT qty, quality FROM signal").fetchone()
        assert qty == 200 and json.loads(q)["market"] == {"trend": "down", "vix_high": False, "as_of": "2026-12-18"}
    finally:
        LED.close()


def test_the_two_series_are_kept_fresh(store):
    asked = []

    def fetch(s, tf, rng, log=None):
        asked.append((s, tf, rng))
        return True
    store["NIFTY"] = series(UP)
    assert MC.refresh(fetch=fetch, now=NOW) and asked == [("NIFTY", "1d", "1mo"), ("INDIAVIX", "1d", "2y")]
    assert not MC.refresh(fetch=lambda *a, **k: False, now=NOW)
    t = 10_000.0
    morning = MC.due(NOW, clock=lambda: t)
    assert morning == (NOW.date(), False)
    MC._RUN.update(done=morning, tried=t)
    assert MC.due(NOW, clock=lambda: t + 5000) is None                             # once is enough
    evening = NOW.replace(hour=16)
    assert MC.due(evening, clock=lambda: t + 60) is None                           # not again within 20 minutes
    assert MC.due(evening, clock=lambda: t + 1300) == (NOW.date(), True)


def test_market_labs_table_still_shows_only_yesterday(monkeypatch):
    from lab import regime as RG
    n, v = series(UP), series(WILD)
    monkeypatch.setattr(RG.B, "load", lambda s, tf: {"NIFTY": n, "INDIAVIX": v}[s])
    a, b = RG.table(), RG.daily(n, v)
    assert a["vix"].iloc[-1] == b["vix"].iloc[-2] != b["vix"].iloc[-1]
    assert set(a) >= {"n_up", "n_dn", "er10", "rng5", "ret5", "vix", "vix_chg5"}
