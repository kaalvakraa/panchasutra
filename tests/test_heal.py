"""Self-healing: bad prices, a silent stream, a stuck stock, gaps, disagreeing sources, suspect signals, model drift."""
import datetime as dt

import numpy as np
import pandas as pd
import pytest

from ps import heal as H
from ps import scanner as SC
from ps import xai as XAI

T0 = pd.Timestamp("2026-12-16 10:00", tz="Asia/Kolkata").timestamp()


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    H.reset()
    monkeypatch.setattr(SC, "settings", lambda: {**SC.DEFAULTS})
    yield
    H.reset()


def kinds():
    return [e["kind"] for e in H.EVENTS]


def test_a_bad_print_is_dropped_and_a_real_move_kept():
    assert H.guard("AAA", 100.0, 10, T0) == [(T0, 100.0, 10)]
    assert H.guard("AAA", 100.5, 20, T0 + 1) == [(T0 + 1, 100.5, 20)]
    assert H.guard("AAA", 120.0, 30, T0 + 2) == []              # a 19% jump is held
    assert H.guard("AAA", 100.6, 40, T0 + 3) == [(T0 + 3, 100.6, 40)]  # back to normal: the jump was a bad print
    assert kinds() == ["bad_price"]
    assert H.guard("AAA", 110.0, 50, T0 + 4) == []              # a real 9% move
    out = H.guard("AAA", 110.5, 60, T0 + 5)                     # confirmed by the next price
    assert out == [(T0 + 4, 110.0, 50), (T0 + 5, 110.5, 60)]
    assert kinds() == ["bad_price", "big_move"]
    assert H.guard("AAA", 0.0, 60, T0 + 6) == [] and kinds()[-1] == "bad_price"


def test_healing_off_passes_every_price(monkeypatch):
    monkeypatch.setattr(SC, "settings", lambda: {**SC.DEFAULTS, "heal": False})
    H.guard("BBB", 100.0, 1, T0)
    assert H.guard("BBB", 150.0, 2, T0 + 1) == [(T0 + 1, 150.0, 2)]
    assert H.suspect("BBB") is None and H.broker_ok()


def test_a_silent_stream_is_restarted_and_scans_fall_back_until_it_is_steady():
    calls = []
    snap = {"AAA": {"ltp": 100, "vol": 1, "t": T0}, "BBB": {"ltp": 50, "vol": 1, "t": T0}}
    H.watch(now=T0 + 5, snapshot=snap, market_open=True, broker_on=True, reconnect=lambda: calls.append(1))
    assert H.broker_ok() and not calls
    H.watch(now=T0 + 90, snapshot=snap, market_open=True, broker_on=True, reconnect=lambda: calls.append(1))
    assert not H.broker_ok() and calls == [1] and kinds() == ["stream_down"]
    snap = {k: {**v, "t": T0 + 200} for k, v in snap.items()}
    H.watch(now=T0 + 200, snapshot=snap, market_open=True, broker_on=True, reconnect=lambda: calls.append(1))
    assert not H.broker_ok()                                   # prices again, but not yet steady
    for s in range(210, 340, 10):
        snap = {k: {**v, "t": T0 + s} for k, v in snap.items()}
        H.watch(now=T0 + s + 1, snapshot=snap, market_open=True, broker_on=True, reconnect=lambda: calls.append(1))
    assert H.broker_ok() and kinds() == ["stream_down", "stream_back"]


def test_a_stuck_stock_is_marked_and_refilled(monkeypatch):
    asked = []
    monkeypatch.setattr(H, "refill", lambda syms, now=None, fetch=None: asked.extend(syms))
    for i in range(0, 900, 30):
        for s, p in (("AAA", 100 + i / 1000), ("BBB", 50 + i / 1000), ("CCC", 70 + i / 1000)):
            H.guard(s, p, i, T0 + i)
        H.guard("DDD", 30.0, 5, T0 + i)                        # never changes
        H.watch(now=T0 + i + 1, snapshot={"AAA": {"t": T0 + i}}, market_open=True, broker_on=True, reconnect=lambda: None)
    assert asked == ["DDD"] and H.suspect("DDD", now=T0 + 900).startswith("no new prices")
    assert H.suspect("AAA", now=T0 + 900) is None
    H.guard("DDD", 30.5, 6, T0 + 901)                          # moving again
    assert H.suspect("DDD", now=T0 + 901) is None and "stock_back" in kinds()


def _m1(start, minutes, skip=()):
    idx = pd.date_range(pd.Timestamp(start, tz="Asia/Kolkata"), periods=minutes, freq="1min")
    df = pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 10.0}, index=idx)
    return df.drop(df.index[list(skip)])


def test_finds_gaps_and_fills_them_from_stored_candles():
    lv = _m1("2026-12-16 09:15", 120, skip=range(40, 52))       # 09:55 to 10:06 missing
    g = H.gaps(lv, pd.Timestamp("2026-12-16 11:15", tz="Asia/Kolkata"))
    assert len(g) == 1 and g[0][1] == 12
    from ps import data as D
    lv5 = D._resample(lv, "5min")
    stored = D._resample(_m1("2026-12-16 09:15", 120), "5min")
    stored["close"] = 105.0
    out, n = H.fill_5m(lv5, stored, lv.index[0])
    assert n == 2 and len(out) == len(stored) and out.loc[pd.Timestamp("2026-12-16 10:00", tz="Asia/Kolkata"), "close"] == 105.0


def test_intraday_candles_heal_a_gap_and_a_cut(tmp_path):
    from lab import bars as B
    from ps import data as D
    sym = "HEALX"
    day = "2026-12-16"
    full = _m1(f"{day} 09:15", 180)
    stored = D._resample(full, "5min")
    B.save(sym, "5m", stored)
    lv = full.drop(full.index[60:75]).iloc[:150]               # a 15-minute gap, then the feed stops at 12:00
    m5 = D.intraday_5m(sym, lv)
    today = m5[m5.index.date == dt.date(2026, 12, 16)]
    assert len(today) == 36                                     # every slot from 09:15 to 12:10
    assert H.take_filled() == {sym: 3 + 3}             # 10:15-10:25 from the gap, 12:00-12:10 after the cut


def test_broker_and_yahoo_apart_marks_suspect_until_they_agree():
    from ps import data as D
    lv5 = D._resample(_m1("2026-12-16 09:15", 60), "5min")
    st = lv5.copy()
    st["close"] = 103.0
    assert H.check_sources("AAA", lv5, st, now=T0) > H.APART
    assert H.suspect("AAA", now=T0 + 1).startswith("broker and Yahoo")
    H.check_sources("AAA", lv5, lv5.copy(), now=T0 + 60)
    assert H.suspect("AAA", now=T0 + 61) is None and kinds() == ["sources_apart", "sources_agree"]


def test_signals_on_suspect_prices_are_marked_or_held(monkeypatch):
    H.mark_suspect("AAA", "no new prices for 12 minutes", now=T0)
    hits = [{"symbol": "AAA", "filter_id": 1, "details": {}}, {"symbol": "BBB", "filter_id": 1, "details": {}}]
    keep, held = H.guard_hits([dict(h, details={}) for h in hits], "intraday", now=T0 + 5)
    assert len(keep) == 2 and not held and keep[0]["details"]["suspect"].startswith("no new prices")
    monkeypatch.setattr(SC, "settings", lambda: {**SC.DEFAULTS, "heal_hold": True})
    keep, held = H.guard_hits([dict(h, details={}) for h in hits], "intraday", now=T0 + 5)
    assert [h["symbol"] for h in keep] == ["BBB"] and [h["symbol"] for h in held] == ["AAA"]
    keep, held = H.guard_hits([dict(h, details={}) for h in hits], "eod", now=T0 + 5)
    assert len(keep) == 2 and not held                          # an intraday doubt does not touch the EOD scan


def test_end_of_day_close_far_from_the_last_candle_is_suspect():
    day = dt.date(2026, 12, 16)
    daily = pd.DataFrame({"open": [1.0], "high": [1.0], "low": [1.0], "close": [110.0], "volume": [1.0]},
                         index=pd.DatetimeIndex([pd.Timestamp(day)]))
    m5 = _m1("2026-12-16 15:00", 25)
    ok = daily.copy()
    ok["close"] = 100.2
    data = {("BAD", "1d"): daily, ("BAD", "5m"): m5, ("OK", "1d"): ok, ("OK", "5m"): m5}
    bad = H.check_eod(["BAD", "OK"], day, load=lambda s, tf: data[(s, tf)], now=T0)
    assert [b[0] for b in bad] == ["BAD"] and H.suspect("BAD", "eod", now=T0 + 1) and not H.suspect("BAD", "intraday", now=T0 + 1)


def test_nse_down_and_back_are_logged_once():
    H.source_state("nse", "down", "timed out", now=T0)
    H.source_state("nse", "down", "timed out", now=T0 + 1)
    H.source_state("nse", "ok", now=T0 + 2)
    assert kinds() == ["nse_down", "nse_back"]


def test_model_drift_is_spotted_and_explained():
    rng = np.random.default_rng(3)
    X = rng.normal(size=(3000, len(XAI.NAMES)))
    y = (X[:, 0] + 0.5 * rng.normal(size=3000) > 0).astype(float)
    m = XAI.fit(X[:2000], y[:2000], trees=20)
    m.update({"features": XAI.NAMES, "dist": XAI.distribution(X[:2000]), "auc": XAI.auc(y[2000:], XAI.margin(m, X[2000:]))})
    same = H.drift(m, X[2000:], X[2000:], y[2000:])
    assert not same["drift"]
    shifted = X[2000:].copy()
    shifted[:, 1] += 2.0
    r = H.drift(m, shifted)
    assert r["drift"] and r["features"][0][0] == XAI.NAMES[1]
    flipped = H.drift(m, X[2000:], X[2000:], 1 - y[2000:])      # the model's calls stopped working
    assert flipped["drift"] and flipped["auc_recent"] < 0.5
    m2 = XAI.fit(X[:2000], (X[:2000, 2] > 0).astype(float), trees=20)
    m2.update({"auc": 0.9})
    text = H.describe_change(XAI.importance(m, X[:100]), XAI.importance(m2, X[:100]), m, m2)
    assert XAI.FEATURES[2][1] in text and "less on" in text


def test_health_view_lists_events_and_suspects():
    H.event("bad_price", "AAA: a bad price", "dropped it", symbol="AAA", now=T0)
    H.mark_suspect("BBB", "broker and Yahoo prices differ by 3.0%")
    v = H.view()
    assert v["on"] and v["events"][0]["kind"] == "bad_price" and v["suspect"][0]["symbol"] == "BBB"
    assert set(v["sources"]) >= {"broker", "yahoo", "nse"}


def test_benchmark_healing_cuts_false_and_missed_signals():
    from ps import healbench as HB
    r = HB.run(stocks=8, every=6, tick_every=5.0, log=lambda *a: None)
    on, off = r["on"], r["off"]
    assert on["false"] <= off["false"] and on["missed"] <= off["missed"]
    assert {"bad_price", "stock_stuck", "stream_down", "sources_apart"} <= set(on["events"])
    assert not off["events"]
    assert "Healing on" in HB.summarize(r)
