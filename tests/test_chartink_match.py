"""The Chartink match tool, offline: reading a screener page, Chartink's answers, and comparing with our scan."""
import datetime as dt
import json

import pandas as pd

from lab import bars as B
from ps import chartink_match as CM
from ps import scanner as SC

from helpers import walk

PAGE = ('<html><head><meta name="csrf-token" content="tok123"></head><body>'
        '<textarea name="scan_clause" style="display:none">( {33489} ( latest close &gt; 1 day ago close ) )</textarea></body></html>')


def test_reads_the_scan_and_token_from_a_screener_page():
    assert CM.scan_clause(PAGE) == "( {33489} ( latest close > 1 day ago close ) )"
    assert CM.segment(CM.scan_clause(PAGE)) == "33489"
    js = '<script>var x = {"scan_clause":"( {cash} ( latest rsi( 14 ) \\u003e 60 ) )"};</script>'
    assert CM.scan_clause(js) == "( {cash} ( latest rsi( 14 ) > 60 ) )"
    assert CM.scan_clause("<html>nothing</html>") is None


def test_reads_a_backtest_answer():
    ms = int(pd.Timestamp("2026-12-15 15:30", tz="Asia/Kolkata").timestamp() * 1000)
    # Chartink's real shape: one list of stocks per trade time
    d = {"metaData": [{"tradeTimes": [ms, ms + 86400000], "groups": ["sector"]}], "aggregatedStockList": [["AAA", "BBB"], ["CCC"]],
         "groupData": [{"name": "banks", "results": [{}]}]}
    assert CM.parse_backtest(d) == {dt.date(2026, 12, 15): {"AAA", "BBB"}, dt.date(2026, 12, 16): {"CCC"}}
    # the earlier bug: every day got the first day's list
    d2 = {"metaData": [{"tradeTimes": [ms, ms + 86400000, ms + 2 * 86400000]}], "aggregatedStockList": [["AAA"], ["BBB"], []]}
    assert CM.parse_backtest(d2) == {dt.date(2026, 12, 15): {"AAA"}, dt.date(2026, 12, 16): {"BBB"}, dt.date(2026, 12, 17): set()}
    # nested one level deeper
    d3 = {"metaData": [{"tradeTimes": [ms, ms + 86400000]}], "aggregatedStockList": [[["AAA", "BBB"], ["CCC"]]]}
    assert CM.parse_backtest(d3) == {dt.date(2026, 12, 15): {"AAA", "BBB"}, dt.date(2026, 12, 16): {"CCC"}}


def test_compare_counts_misses_and_extras():
    r = CM.compare({"A", "B", "X"}, {"A", "C"}, {"A", "B", "C"})
    assert r["both"] == 1 and r["only_chartink"] == ["B"] and r["only_ours"] == ["C"] and r["outside_our_list"] == 1
    assert r["recall"] == 0.5 and r["precision"] == 0.5


def test_reads_saved_chartink_exports(tmp_path):
    (tmp_path / "7_2026-12-15.csv").write_text("Sr.,Stock Name,Symbol,% Chg\n1,Aaa Ltd,AAA,2.1\n2,Bbb Ltd,BBB,1.0\n")
    (tmp_path / "notes.csv").write_text("x\n")
    assert CM.read_csv_dir(tmp_path) == {7: {dt.date(2026, 12, 15): {"AAA", "BBB"}}}


def test_end_to_end_against_a_fake_chartink(monkeypatch):
    flt = [{"id": 1, "title": "Close up", "scan": "eod", "universe": "fno_stocks", "timeframe": "1d", "bias": "bull",
            "in_score": True, "enabled": True, "source": "https://chartink.com/screener/x",
            "all": [{"field": "d.close", "op": ">", "ref": "d.close[-1]"}]}]
    monkeypatch.setattr(SC, "filters", lambda all_=False: flt)
    today = dt.date(2026, 12, 16)
    monkeypatch.setattr(CM.M, "now_ist", lambda: pd.Timestamp("2026-12-16 16:30", tz="Asia/Kolkata"))
    monkeypatch.setattr(CM.M, "holidays", lambda *a, **k: set())
    up = []
    for i, s in enumerate(["CMA", "CMB", "CMC", "CMD"]):
        d = walk(300, start="2025-10-01", seed=40 + i)
        d.index = pd.DatetimeIndex(d.index)
        d = d[d.index.date <= today]
        B.path(s, "1d").unlink(missing_ok=True)
        B.save(s, "1d", d)
        if d["close"].iloc[-1] > d["close"].iloc[-2]:
            up.append(s)

    class Fake:
        def __init__(self, pause=1.0):
            pass

        def page(self, url):
            return PAGE

        def results(self, clause, referer):
            if "latest close > 0" in clause:
                return {"CMA", "CMB", "CMC", "CMD"}
            return set(up[:1]) | {"ZZZ"}              # Chartink lists one of ours and one we don't have

        def backtest(self, clause, referer):
            return {}
    monkeypatch.setattr(CM, "Chartink", Fake)
    monkeypatch.setattr(CM, "VARIANTS", {1: ("close above 0", "d.close[-1]", [{"field": "d.close", "op": ">", "ref": 0}])})
    monkeypatch.setattr(CM, "prepare", lambda syms, log=print, workers=4: None)
    monkeypatch.setattr(CM.D, "universe", lambda: {"fno": ["CMA", "CMB", "CMC", "CMD"], "cash": []})
    rep = CM.run(log=lambda *a: None)
    day = rep["filters"][1]["days"]["2026-12-16"]
    assert day["chartink"] == 2 and day["ours"] == len(up) and day["both"] == min(1, len(up))
    assert day["only_ours"] == sorted(up[1:])
    v = rep["variants"][1]["days"]["2026-12-16"]
    assert v["ours"] == 4 and v["both"] == 1           # the other reading lists every stock
    text = CM.summarize(json.loads(json.dumps(rep, default=str)))
    assert "Chartink match" in text and "#1 read with close above 0: Chartink 2, ours 4, both 1" in text


def test_day_alignment_check_spots_a_one_day_shift():
    d1, d2, d3 = dt.date(2026, 12, 14), dt.date(2026, 12, 15), dt.date(2026, 12, 16)
    ck = {d1: {1: {"A"}}, d2: {1: {"B"}}, d3: {1: {"C"}}}
    us = {d1: {1: {"B"}}, d2: {1: {"C"}}, d3: {1: {"D"}}}       # ours is a day early
    r = CM.shift_check(ck, us)
    assert r["0"]["recall"] == 0 and r["-1"]["recall"] == 1.0


def test_describes_an_answer_shape():
    lines = CM.describe({"metaData": [{"tradeTimes": [1, 2]}], "aggregatedStockList": [["A", "B"]]})
    assert lines[0] == "answer: dict with 2 keys" and any("tradeTimes" in x for x in lines)


def test_gap_causes_name_the_failing_condition(monkeypatch):
    flt = {"id": 1, "title": "Close up", "scan": "eod", "universe": "fno_stocks", "timeframe": "1d", "bias": "bull",
           "all": [{"field": "d.close", "op": ">", "ref": "d.close[-1]"}]}
    d = walk(300, start="2025-10-01", seed=77)
    d.index = pd.DatetimeIndex(d.index)
    day = d.index[-2].date()
    d = d[d.index.date <= day]
    down = d["close"].iloc[-1] <= d["close"].iloc[-2]
    B.path("GAPX", "1d").unlink(missing_ok=True)
    B.save("GAPX", "1d", d)
    side = "only_chartink" if down else "only_ours"
    rep = {"today": "2099-01-01", "filters": {1: {"title": "Close up", "scan": "eod", "days": {
        day.isoformat(): {"only_chartink": ["GAPX"] if down else [], "only_ours": [] if down else ["GAPX"], "no_prices": []}}}}}
    g = CM.gap_causes(rep, {1: flt})[1]
    if side == "only_chartink":
        assert g["missed"] == 1 and g["missed_fails"][0]["stocks"] == 1
        assert "failed" in CM.gap_text(g)
    else:
        assert g["extra"] == 1 and "only the app listed" in CM.gap_text(g)
    out = CM.per_filter({**rep, "gaps": {1: g}, "filters": {1: {"days": {day.isoformat(): {
        "chartink": 1, "ours": 0, "both": 0, "no_prices": []}}}}})
    assert out["filters"]["1"]["gap"]
