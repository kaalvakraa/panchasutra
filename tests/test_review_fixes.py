"""Tests for the fixes from the review plan: closed bars only (S1), the family score (S3), trading tags (S2), the
model's edge badge (M1) and split adjustment (D1)."""
import datetime as dt

import numpy as np
import pandas as pd
import pytest

from lab import bars as B
from ps import adjust as ADJ
from ps import data as D
from ps import nse as NSE
from ps import scanner as SC
from ps import score as SCORE
from ps import store as S
from ps import tradable as TR
from ps import xai as XAI
from sm import market as M

IST = M.IST


def ts(s):
    return pd.Timestamp(s).tz_localize(IST)


# ----------------------------------------------------------------------------- S1: closed bars only
def bars(start, n, minutes):
    idx = pd.date_range(ts(start), periods=n, freq=f"{minutes}min")
    return pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0, "close": np.arange(n, dtype=float), "volume": 1.0}, index=idx)


def test_the_forming_15_minute_bar_is_left_out_until_it_closes_plus_grace():
    m15 = bars("2026-12-17 09:15", 4, 15)                      # 09:15, 09:30, 09:45, 10:00
    assert list(D.sealed(m15, 15, ts("2026-12-17 10:10")).index.strftime("%H:%M")) == ["09:15", "09:30", "09:45"]
    assert len(D.sealed(m15, 15, ts("2026-12-17 10:15"))) == 4  # 10:00 bar closes at 10:15
    assert len(D.sealed(m15, 15, ts("2026-12-17 09:29:40"))) == 0  # 09:20 scan: the first candle is still forming
    assert D.sealed(m15, 15, None) is m15                       # early mode: everything


def test_the_last_hourly_bar_of_the_day_closes_at_1530():
    assert D.bar_end(ts("2026-12-17 15:15"), 60) == ts("2026-12-17 15:30")
    assert D.bar_end(ts("2026-12-17 14:15"), 60) == ts("2026-12-17 15:15")
    h1 = bars("2026-12-17 13:15", 3, 60)                        # 13:15, 14:15, 15:15
    assert len(D.sealed(h1, 60, ts("2026-12-17 15:30:30"))) == 3


def test_intraday_hits_carry_the_candle_close_and_a_forming_flag(monkeypatch):
    flt = [{"id": 4, "name": "x", "title": "Up", "bias": "bull", "scan": "intraday", "universe": "nse_cash", "timeframe": "15m",
            "in_score": True, "enabled": True, "family": "breakout", "all": [{"field": "m15.close", "op": ">", "ref": 0}]}]
    monkeypatch.setattr(SC, "filters", lambda all_=False: flt)
    m15 = pd.DataFrame({"close": [5.0]}, index=pd.DatetimeIndex([ts("2026-12-17 10:00")]))
    u = {"cash": ["A"], "fno": []}
    r = SC.scan("intraday", frames_fn=lambda s, t: {"m15": m15}, universe=u, today=dt.date(2026, 12, 17), save=False,
                now=ts("2026-12-17 10:20:30"))
    det = r["hits"][0]["details"]
    assert det["bar_close"].startswith("2026-12-17 10:15") and det["forming"] is False
    r = SC.scan("intraday", frames_fn=lambda s, t: {"m15": m15}, universe=u, today=dt.date(2026, 12, 17), save=False,
                now=ts("2026-12-17 10:05:30"))
    assert r["hits"][0]["details"]["forming"] is True           # only possible in early mode, and tagged


def test_a_hit_keeps_the_time_it_was_first_seen(monkeypatch):
    flt = [{"id": 8, "name": "x", "title": "Any", "bias": "bull", "scan": "eod", "universe": "nse_cash", "timeframe": "1d",
            "in_score": True, "enabled": True, "all": [{"field": "d.close", "op": ">", "ref": 0}]}]
    monkeypatch.setattr(SC, "filters", lambda all_=False: flt)
    d = pd.DataFrame({"close": [5.0]}, index=pd.DatetimeIndex(["2026-12-14"]))
    u = {"cash": ["FSEEN"], "fno": []}
    S.init()
    SC.scan("eod", frames_fn=lambda s, t: {"d": d}, universe=u, today=dt.date(2026, 12, 14))
    first = S.hits(S.latest_scan("eod", "2026-12-14")["id"])[0]["details"]["first_seen"]
    SC.scan("eod", frames_fn=lambda s, t: {"d": d}, universe=u, today=dt.date(2026, 12, 14))
    assert S.hits(S.latest_scan("eod", "2026-12-14")["id"])[0]["details"]["first_seen"] == first


def test_scheduler_waits_for_the_seal_grace():
    from ps import scheduler as SCH
    assert SCH._grace() == 20


# ----------------------------------------------------------------------------- S3: one vote per family
def test_filters_of_one_family_count_once_and_sides_are_not_netted():
    fl = [{"bias": "bull", "family": "dmi"}, {"bias": "bull", "family": "dmi"}, {"bias": "bull", "family": "rsi"},
          {"bias": "bear", "family": "ichimoku"}, {"bias": "neutral", "family": "range"}]
    lng, sht, fam = SCORE.side_scores(fl)
    assert (lng, sht) == (2, 1) and fam == {"long": ["dmi", "rsi"], "short": ["ichimoku"], "setup": ["range"]}
    assert SCORE.direction(lng, sht, fam["setup"]) == "conflict"
    assert SCORE.direction(0, 0, ["range"]) == "setup"


def test_every_builtin_filter_has_a_family():
    import json
    fl = json.loads(SC.BUILTIN.read_text())
    for f in fl:
        if f.get("in_score", True):
            assert f["family"] in SCORE.FAMILIES, f["id"]
            assert SCORE.FAMILY_BY_ID[f["id"]] == f["family"]


def test_the_score_ranks_by_families_not_by_filter_count(monkeypatch):
    """AAA hits three DMI filters (one family, long score 1). BBB hits one DMI and one RSI filter (long score 2) and
    ranks first. CCC hits RSI and the bearish Ichimoku filter: a conflict, shown with both scores."""
    def f(i, fam, bias="bull"):
        return {"id": 100 + i, "name": f"f{i}", "title": f"F{i}", "bias": bias, "scan": "eod", "universe": "nse_cash",
                "timeframe": "1d", "in_score": True, "family": fam, "all": [{"field": f"d.k{i}", "op": ">", "ref": 0}]}
    flt = [f(1, "dmi"), f(2, "dmi"), f(3, "dmi"), f(4, "rsi"), f(5, "ichimoku", "bear")]
    monkeypatch.setattr(SC, "filters", lambda all_=False: [dict(x, enabled=True) for x in flt])
    hits = {"AAA": {1, 2, 3}, "BBB": {1, 4}, "CCC": {4, 5}}
    u = {"cash": list(hits), "fno": ["CCC"]}
    monkeypatch.setattr(D, "universe", lambda: u)
    day = dt.date(2026, 12, 11)

    def frames(sym, tfs):
        row = {f"k{i}": [1.0 if i in hits[sym] else 0.0] for i in range(1, 6)}
        return {"d": pd.DataFrame({**row, "close": [10.0], "rvol": [1.0]}, index=pd.DatetimeIndex([day.isoformat()]))}
    S.init()
    SC.scan("eod", frames_fn=frames, universe=u, today=day)
    res = SCORE.top("eod", n=10)
    by = {e["symbol"]: e for e in res["top"]}
    assert [e["symbol"] for e in res["top"]] == ["BBB", "AAA", "CCC"]
    assert by["AAA"]["matched"] == 3 and by["AAA"]["long_score"] == 1 and by["AAA"]["direction"] == "long"
    assert by["BBB"]["long_score"] == 2 and by["BBB"]["families"]["long"] == ["dmi", "rsi"]
    assert (by["CCC"]["long_score"], by["CCC"]["short_score"], by["CCC"]["direction"]) == (1, 1, "conflict")
    assert "not netted" in by["CCC"]["explanation"] and by["CCC"]["trade"]["tag"] == "watch only"
    assert by["BBB"]["trade"]["tag"] == "cash long" and by["BBB"]["families_of"] == 3


# ----------------------------------------------------------------------------- S2: trading tags
def test_trading_tags_follow_the_short_routes():
    fno = {"SBIN"}
    assert TR.tag("TCS", "long", "eod", fno)["tag"] == "cash long"
    assert TR.tag("SBIN", "short", "intraday", fno)["tag"] == "intraday short"
    assert TR.tag("SBIN", "short", "eod", fno)["tag"] == "futures short"
    assert TR.tag("SMALL", "short", "eod", fno) == {**TR.tag("SMALL", "short", "eod", fno), "tag": "watch only", "tradable": False}
    assert TR.tag("SMALL", "short", "intraday", fno)["tag"] == "watch only"
    assert TR.tag("SBIN", "conflict", "eod", fno)["tag"] == "watch only"


def test_trading_tags_warn_about_thin_stocks_gaps_and_splits():
    w = TR.tag("X", "long", "eod", set(), {"turnover": 3e7, "gap_pct": -6.2}, [{"ex_date": "2026-12-10", "factor": 0.5}])["warnings"]
    assert w[0].startswith("Very thin trading: ₹3.0 crore") and "Opened -6.2%" in w[1] and "2026-12-10" in w[2]
    assert TR.tag("X", "long", "eod", set(), {"turnover": 1.5e8})["warnings"] == ["Thin trading: ₹15.0 crore a day on average"]
    assert TR.tag("X", "long", "eod", set(), {"turnover": 5e9, "gap_pct": 1.0})["warnings"] == []


# ----------------------------------------------------------------------------- M1: explains, does not predict
def test_the_model_edge_badge_reads_the_test_auc():
    assert XAI.edge(0.54)["level"] == "none" and "0.54" in XAI.edge(0.54)["label"]
    assert XAI.edge(0.57)["level"] == "weak" and XAI.edge(0.65)["level"] == "some"
    assert XAI.edge(None)["level"] == "unknown"
    assert XAI.ROLE == "What the 5-day model sees" and "does not decide the Top 10" in XAI.NOTE


# ----------------------------------------------------------------------------- D1: splits and bonuses
def daily(start, closes):
    idx = pd.date_range(ts(start) + pd.Timedelta(hours=9, minutes=15), periods=len(closes), freq="B")
    c = np.array(closes, dtype=float)
    return pd.DataFrame({"open": c, "high": c * 1.01, "low": c * 0.99, "close": c, "volume": 1000.0}, index=idx)


def test_a_yahoo_download_after_a_split_rescales_the_stored_history():
    """A 1:5 split. Stored bars are at the old scale (around 1000). Yahoo's new month of bars, rescaled after the
    split, overlaps them at around 200. Every stored bar ends up on one scale with no 80% "crash"."""
    sym = "SPLITCO"
    for tf in ("1d", "60m", "5m"):
        p = B.path(sym, tf)
        if p.exists():
            p.unlink()
    old = daily("2026-10-01", [1000 + i for i in range(30)])          # to about 2026-11-11
    B.save(sym, "1d", old)
    hourly = pd.DataFrame({"open": 1000.0, "high": 1001.0, "low": 999.0, "close": 1000.0, "volume": 10.0},
                          index=pd.date_range(ts("2026-11-02 09:15"), periods=7, freq="60min"))
    B.save(sym, "60m", hourly)
    new = daily("2026-11-05", [(1000 + 25 + i) / 5 for i in range(5)] + [205 + i for i in range(10)])
    new = new[new.index > old.index[-6]]                                # overlaps the last 5 stored days
    f = ADJ.save(sym, "1d", new, "yahoo")
    assert f == pytest.approx(0.2, rel=1e-6)
    got = pd.read_pickle(B.path(sym, "1d"))
    jumps = (got["close"] / got["close"].shift(1)).dropna()
    assert jumps.min() > 0.9 and jumps.max() < 1.1                     # no split jump left
    assert got["close"].iloc[0] == pytest.approx(200.0)
    assert got["volume"].iloc[0] == pytest.approx(5000.0)
    rows = ADJ.recent(sym, days=400, today="2026-12-18")
    assert rows and rows[0]["factor"] == pytest.approx(0.2) and set(rows[0]["timeframes"]) >= {"1d", "60m"}
    assert pd.read_pickle(B.path(sym, "60m"))["close"].iloc[0] == pytest.approx(200.0)   # hourly bars brought along
    assert ADJ.save(sym, "1d", new, "yahoo") is None                    # the same download again changes nothing


def test_a_bad_download_that_differs_unevenly_is_left_alone():
    old = daily("2026-10-01", [100.0] * 10)
    new = old.copy()
    new["close"] = [100.0] * 5 + [150.0, 70.0, 100.0, 100.0, 100.0]
    out, f, ex = ADJ.reconcile(old, new)
    assert f is None and out is old


def test_nse_raw_days_after_a_bonus_are_recorded():
    sym = "BONUSCO"
    p = B.path(sym, "1d")
    if p.exists():
        p.unlink()
    B.save(sym, "1d", daily("2026-11-02", [400.0 + i for i in range(10)]))
    raw = daily("2026-11-16", [205.0, 206.0, 207.0])                    # a 1:1 bonus: the price halves overnight
    NSE.merge(sym, raw)
    rows = [r for r in ADJ.recent(sym, days=400, today="2026-12-18")]
    assert rows and rows[0]["factor"] == pytest.approx(0.5, rel=0.01) and rows[0]["source"] == "nse 1d jump"


# ----------------------------------------------------------------------------- D4: check hits on the broker's candles
def test_polled_hits_are_checked_on_the_brokers_candles_and_dropped_when_they_do_not_hold():
    from ps import verify as VER
    flt = {4: {"id": 4, "timeframe": "15m", "all": [{"field": "m15.close", "op": ">", "ref": 100}]}}
    hits = [{"filter_id": 4, "symbol": s, "details": {}} for s in ("STR", "POLL_OK", "POLL_BAD", "POLL_LATE")]
    official = {"POLL_OK": 105.0, "POLL_BAD": 95.0}
    calls, saved = [], []

    def history(sym, tf, start, end):
        calls.append(sym)
        return [[int(start), 1, 1, 1, official[sym], 10]]

    def frames(sym, tfs):
        return {"m15": pd.DataFrame({"close": [official[sym]]}, index=pd.DatetimeIndex([ts("2026-12-17 10:00")]))}
    VER.MAX_PER_SCAN, old = 2, VER.MAX_PER_SCAN
    try:
        kept, dropped = VER.verify(hits, flt, dt.date(2026, 12, 17), sources={"STR": "stream", "POLL_OK": "poll", "POLL_BAD": "poll", "POLL_LATE": "poll"},
                                   live=True, history=history, budget=(1000, 1000), save=lambda *a: saved.append(a[0]), frames=frames,
                                   now=ts("2026-12-17 10:20"), sleep=lambda s: None, log=lambda *a: None)
    finally:
        VER.MAX_PER_SCAN = old
    tags = {h["symbol"]: h["details"]["verified"] for h in kept}
    assert tags == {"STR": "streamed", "POLL_OK": "official", "POLL_LATE": "sampled"}
    assert [h["symbol"] for h in dropped] == ["POLL_BAD"] and calls == ["POLL_OK", "POLL_BAD"] and saved == calls


def test_without_a_broker_hits_are_tagged_delayed():
    from ps import verify as VER
    kept, dropped = VER.verify([{"filter_id": 4, "symbol": "X", "details": {}}], {4: {"id": 4, "all": []}}, dt.date(2026, 12, 17),
                               sources={}, live=False, log=lambda *a: None)
    assert kept[0]["details"]["verified"] == "delayed" and not dropped


# ----------------------------------------------------------------------------- D2: renamed and missing stocks
def test_a_renamed_stock_is_found_by_its_isin_and_keeps_its_history():
    from ps import symbols as SYM
    if SYM.PATH.exists():
        SYM.PATH.unlink()
    B.save("OLDNAME", "1d", daily("2026-11-02", [10.0, 11.0]))
    SYM.check(["OLDNAME", "TCS"], instruments={"OLDNAME": ["1", "INE000A01"], "TCS": ["2", "INE467B01"]})
    r = SYM.check(["OLDNAME", "TCS", "GONE"], instruments={"NEWNAME": ["1", "INE000A01"], "TCS": ["2", "INE467B01"]})
    assert r["renamed"][0]["old"] == "OLDNAME" and r["renamed"][0]["new"] == "NEWNAME" and r["renamed"][0]["history_copied"] == ["1d"]
    assert {x["symbol"]: x["now"] for x in r["unmapped"]} == {"GONE": None, "OLDNAME": "NEWNAME"}
    assert B.path("NEWNAME", "1d").exists() and SYM.view()["unmapped"]
