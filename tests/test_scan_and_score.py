import datetime as dt

import pandas as pd
import pytest

from ps import data as D
from ps import scanner as SC
from ps import score as SCORE
from ps import store as S

FILTERS = [
    {"id": 1, "name": "above-10", "title": "Above 10", "bias": "bull", "scan": "eod", "universe": "nse_cash", "timeframe": "1d",
     "in_score": True, "rank_by": "rvol", "all": [{"field": "d.close", "op": ">", "ref": 10}]},
    {"id": 2, "name": "strong-rsi", "title": "Strong RSI", "bias": "bull", "scan": "eod", "universe": "nse_cash", "timeframe": "1d",
     "in_score": True, "all": [{"field": "d.close", "op": ">", "ref": 10}, {"field": "d.rsi14", "op": ">", "ref": 60}]},
    {"id": 3, "name": "below-5", "title": "Below 5", "bias": "bear", "scan": "eod", "universe": "nse_cash", "timeframe": "1d",
     "in_score": True, "all": [{"field": "d.close", "op": "<", "ref": 5}]},
    {"id": 4, "name": "price-list", "title": "Price list", "bias": "neutral", "scan": "eod", "universe": "nse_cash", "timeframe": "1d",
     "in_score": False, "all": [{"field": "d.close", "op": ">", "ref": 0}]},
    {"id": 5, "name": "fno-only", "title": "F&O only", "bias": "bull", "scan": "intraday", "universe": "fno_stocks", "timeframe": "15m",
     "in_score": True, "all": [{"field": "m15.close", "op": ">", "ref": 0}]},
]
BARS = {"AAA": (20, 70, 2.0), "BBB": (20, 50, 1.0), "CCC": (3, 30, 3.0), "DDD": (8, 50, 1.0)}
UNIVERSE = {"cash": list(BARS), "fno": ["AAA"]}


def frames(sym, tfs):
    close, rsi, rvol = BARS[sym]
    d = pd.DataFrame({"close": [close], "rsi14": [rsi], "rvol": [rvol]}, index=pd.DatetimeIndex(["2026-12-15"]))
    return {"d": d, "m15": d}


@pytest.fixture(autouse=True)
def setup(monkeypatch, tmp_path):
    monkeypatch.setattr(S, "DB", tmp_path / "scans.db")                 # its own: other tests file scans of the same days
    monkeypatch.setattr(S, "_READY", False)
    monkeypatch.setattr(SC, "filters", lambda all_=False: [dict(f, enabled=True) for f in FILTERS])
    monkeypatch.setattr(D, "universe", lambda: UNIVERSE)
    S.init()


def test_scan_hits_counts_and_near_misses():
    r = SC.scan("eod", frames_fn=frames, universe=UNIVERSE, today=dt.date(2026, 12, 15), save=False)
    got = sorted((h["symbol"], h["filter_id"]) for h in r["hits"])
    assert got == [("AAA", 1), ("AAA", 2), ("AAA", 4), ("BBB", 1), ("BBB", 4), ("CCC", 3), ("CCC", 4), ("DDD", 4)]
    st = {s["symbol"]: s for s in r["stats"]}
    assert (st["AAA"]["matched"], st["AAA"]["bull"], st["AAA"]["bear"]) == (2, 2, 0)   # #4 not counted
    assert st["DDD"]["matched"] == 0
    assert [n["filter_id"] for n in st["BBB"]["near"]] == [2]                           # one condition short
    assert "RSI" in st["BBB"]["near"][0]["missing"] or "rsi" in st["BBB"]["near"][0]["missing"].lower()
    aaa = next(h for h in r["hits"] if h["symbol"] == "AAA" and h["filter_id"] == 2)
    assert len(aaa["details"]["conditions"]) == 2 and aaa["rank_value"] == 2.0


def test_universe_limits_which_stocks_a_filter_sees():
    r = SC.scan("intraday", frames_fn=frames, universe=UNIVERSE, today=dt.date(2026, 12, 15), save=False)
    assert {h["symbol"] for h in r["hits"]} == {"AAA"}


def test_score_ranks_and_explains_top_stocks():
    SC.scan("eod", frames_fn=frames, universe=UNIVERSE, today=dt.date(2026, 12, 15))
    res = SCORE.top("eod", n=10)
    order = [e["symbol"] for e in res["top"]]
    assert order[0] == "AAA" and set(order) == {"AAA", "BBB", "CCC"}                    # DDD matched nothing
    # BBB and CCC tie on one family: the tie-break is the rank value, then liquidity, and the leader says which decided
    bb, cc = (next(e for e in res["top"] if e["symbol"] == s) for s in ("BBB", "CCC"))
    first, second = (bb, cc) if order.index("BBB") < order.index("CCC") else (cc, bb)
    assert (first["rank_pct"], first["liquidity"]) >= (second["rank_pct"], second["liquidity"])
    assert first.get("tie_break") and second["symbol"] in first["tie_break"]
    a = res["top"][0]
    assert a["rank"] == 1 and a["lean"] == "bullish" and a["of"] == 3
    assert "AAA: long score 2 of 2 EOD filter families" in a["explanation"] and "In filters: 2 of 3 that apply" in a["explanation"]
    assert a["direction"] == "long" and a["trade"]["tag"] == "cash long"
    assert "Strong RSI" in a["explanation"]
    b = next(e for e in res["top"] if e["symbol"] == "BBB")
    assert "Close to Strong RSI" in b["explanation"]
    c = next(e for e in res["top"] if e["symbol"] == "CCC")
    assert c["lean"] == "bearish"


def test_repeat_scan_marks_only_new_hits():
    day = dt.date(2026, 12, 16)
    SC.scan("eod", frames_fn=frames, universe=UNIVERSE, today=day)
    first = S.hits(S.latest_scan("eod", "2026-12-15")["id"])        # filed under the day of its candles
    assert all(h["is_new"] for h in first)
    SC.scan("eod", frames_fn=frames, universe=UNIVERSE, today=day)
    second = S.hits(S.latest_scan("eod", "2026-12-15")["id"])        # filed under the day of its candles
    assert second and not any(h["is_new"] for h in second)


def test_lean_labels():
    assert SCORE._lean(3, 0) == "bullish" and SCORE._lean(0, 2) == "bearish"
    assert SCORE._lean(2, 1) == "mostly bullish" and SCORE._lean(1, 1) == "mixed" and SCORE._lean(0, 0) == "neutral"


def test_all_28_definitions_run_on_synthetic_bars():
    """Every real filter evaluates end to end on built indicator tables without errors."""
    import json
    from pathlib import Path
    from ps import engine as E
    from ps import indicators as I
    from tests.helpers import walk
    fl = json.loads((Path(__file__).resolve().parent.parent / "ps" / "filters" / "panchasutra_filters.json").read_text())
    d = I.build(walk(300, seed=7), False)
    w = I.build(walk(120, freq="W", seed=8), False)
    mo = I.build(walk(80, seed=9), False)
    intr = I.build(walk(600, intraday=True, seed=10), True)
    fr = {"d": d, "w": w, "mo": mo, "m15": intr, "h1": intr}
    for f in fl:
        for flt in (f, E.apply_fix(f)):
            r = E.evaluate(fr, flt)
            assert r["total"] == len(flt["all"]) and not r["missing"], f["name"]


# ---------------------------------------------------------------- F9: families, range squeeze, the tie-break
def test_one_narrow_range_day_adds_no_points_and_is_a_range_squeeze():
    from ps import score as SCORE
    hits = [{"bias": "neutral", "family": SCORE.family({"id": i})} for i in (6, 11, 12)]
    lng, sht, fam = SCORE.side_scores(hits)
    assert (lng, sht) == (0, 0) and fam["setup"] == ["range"]
    assert SCORE.direction(lng, sht, fam["setup"]) == "setup"


def test_each_family_counts_once_per_direction_and_gfs_is_its_own_family():
    from ps import score as SCORE
    f = lambda i, b: {"bias": b, "family": SCORE.family({"id": i})}
    lng, sht, fam = SCORE.side_scores([f(1, "bull"), f(10, "bull"), f(3, "bull"), f(23, "bull"), f(25, "bull"), f(28, "bear")])
    assert lng == 3 and sht == 1                       # DMI once (#1, #10), RSI range shift (#3), GFS once (#23, #25)
    assert fam["long"] == ["dmi", "rsi", "gfs"]


def test_the_tie_break_is_families_then_rank_value_then_liquidity():
    from ps import score as SCORE
    rows = [{"symbol": "C", "score": 2, "direction": "long", "rank_pct": 0.5, "liquidity": 9e9},
            {"symbol": "A", "score": 2, "direction": "long", "rank_pct": 0.9, "liquidity": 1e6},
            {"symbol": "B", "score": 2, "direction": "long", "rank_pct": 0.5, "liquidity": 5e9},
            {"symbol": "D", "score": 3, "direction": "long", "rank_pct": 0.1, "liquidity": 1.0}]
    assert [r["symbol"] for r in sorted(rows, key=SCORE._order)] == ["D", "A", "C", "B"]
    pct = SCORE._percentiles([{"filter_id": 1, "symbol": "X", "rank_value": 10}, {"filter_id": 1, "symbol": "Y", "rank_value": 30}])
    assert pct[(1, "Y")] == 1.0 and pct[(1, "X")] == 0.5


def test_filter_list_carries_the_last_hit_time(monkeypatch):
    from ps import api, store as S
    monkeypatch.setattr(S, "last_hit_times", lambda: {1: "2026-12-18T15:25:00+05:30"})
    rows = {r["id"]: r for r in api.filter_list()}
    assert rows[1]["last_hit"] == "2026-12-18T15:25:00+05:30"
    assert rows[2]["last_hit"] is None


def test_last_hit_times_reads_the_newest_scan_with_hits():
    import time
    from ps import store as S
    S.save_scan("eod", time.time(), "2026-12-17", "test", [{"filter_id": 9001, "symbol": "AAA", "bias": "bull", "details": {}}], [])
    S.save_scan("eod", time.time(), "2026-12-18", "test", [{"filter_id": 9001, "symbol": "BBB", "bias": "bull", "details": {}}], [])
    assert S.last_hit_times()[9001] == "2026-12-18"
