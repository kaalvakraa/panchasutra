"""The stock chart: clean at first, with the same layers and indicators on every stock, and any number of indicators."""
import json
import re
from pathlib import Path

import pytest

from ps import api as API
from ps import chartprefs as CP
from ps import pinestore as PST

WEB = Path(__file__).resolve().parent.parent / "web"


@pytest.fixture
def prefs(monkeypatch, tmp_path):
    monkeypatch.setattr(CP, "FILE", tmp_path / "chart_prefs.json")
    monkeypatch.setattr(PST, "FILE", tmp_path / "pine.json")
    monkeypatch.setattr(CP, "DRAWINGS", tmp_path / "drawings")
    return tmp_path / "chart_prefs.json"


EMPTY = {"layers": [], "pine": [], "studies": [], "defaults": {}, "pine_set": {}, "type": "candle_solid"}
RSI = {"id": "s1", "kind": "RSI", "inputs": {"len": 21, "src": "hl2"}, "style": {"rsi": {"on": True, "c": ["#aa00ff"], "op": 60, "w": 3, "line": "dotted"}, "hi": {"v": 75}},
       "precision": 1, "spans": ["days", "weeks"], "hidden": False, "label": True, "values": False}


def test_a_chart_starts_with_nothing_on_and_then_remembers(prefs):
    assert API.get("/api/ps/chart/prefs", {}) == {**EMPTY, "saved": False}
    assert API.post("/api/ps/chart/prefs", {"layers": ["vwap", "ob"]})["layers"] == ["ob", "vwap"]
    r = API.post("/api/ps/chart/prefs", {"pine": [3, 1, 3]})                    # only what is named changes
    assert r["ok"] and r["layers"] == ["ob", "vwap"] and r["pine"] == [3, 1]
    two = [RSI, {"id": "s2", "kind": "RSI", "inputs": {}, "style": {}}]              # the same indicator twice, each its own way
    API.post("/api/ps/chart/prefs", {"studies": two, "type": "ohlc"})
    API.post("/api/ps/chart/prefs", {"defaults": {"RSI": {"inputs": {"len": 9}, "style": {}}}, "pine_set": {"3": {"inputs": {"Fast EMA": 5}, "style": {}, "hidden": True}}})
    assert API.get("/api/ps/chart/prefs", {}) == {"layers": ["ob", "vwap"], "pine": [3, 1], "studies": two, "defaults": {"RSI": {"inputs": {"len": 9}, "style": {}}},
                                                  "pine_set": {"3": {"inputs": {"Fast EMA": 5}, "style": {}, "hidden": True}}, "type": "ohlc", "saved": True}


def test_indicators_of_an_earlier_version_are_kept(prefs):
    prefs.write_text(json.dumps({"layers": [], "pine": [], "ind": {"MA": [20, 50], "BOLL": [20, 2.5], "RSI": [14]}, "type": "area"}), encoding="utf-8")
    assert [(s["kind"], s["inputs"]) for s in CP.load()["studies"]] == [("SMA", {"len": 20}), ("SMA", {"len": 50}), ("BOLL", {"len": 20, "mult": 2.5}), ("RSI", {"len": 14})]


def test_parts_of_a_style_that_make_no_sense_are_left_out(prefs):
    s = CP.save({"studies": [{"id": "a", "kind": "SMA", "inputs": {"len": 5, "x": [1], "y": float("nan")},
                              "style": {"ma": {"c": ["red;}", "#00FF00"], "op": 400, "w": 2, "line": "wavy"}, "z": 3}, "precision": 99, "spans": ["days", "never"]}]})["studies"][0]
    assert s == {"id": "a", "kind": "SMA", "inputs": {"len": 5}, "style": {"ma": {"c": [None, "#00FF00"], "w": 2}}, "spans": ["days"]}


@pytest.mark.parametrize("bad", [{"layers": ["nosuch"]}, {"layers": "ob"}, {"pine": ["1"]}, {"pine": [True]}, {"pine": 3}, {"studies": {"RSI": 1}}, {"studies": [{"id": "s1", "kind": "rsi"}]},
                                 {"studies": [{"kind": "RSI"}]}, {"studies": [RSI, RSI]}, {"defaults": {"no way": {}}}, {"pine_set": {"x": {}}}, {"type": "pie"}])
def test_wrong_choices_are_refused_and_change_nothing(prefs, bad):
    CP.save({"layers": ["fvg"], "pine": [2]})
    with pytest.raises(ValueError):
        API.post("/api/ps/chart/prefs", bad)
    assert CP.load() == {**EMPTY, "layers": ["fvg"], "pine": [2], "saved": True}


def test_a_damaged_file_is_an_empty_choice_not_an_error(prefs):
    for text in ("{", "[]", json.dumps({"layers": ["x", "ob"], "pine": ["a", 4, None]})):
        prefs.write_text(text, encoding="utf-8")
        assert CP.load()["pine"] in ([], [4]) and set(CP.load()["layers"]) <= {"ob"}


LINE = {"name": "segment", "points": [{"timestamp": 1.7e12, "value": 100.5}, {"timestamp": 1.71e12, "value": 104}]}


def test_drawings_are_kept_per_stock(prefs):
    note = {"name": "psText", "points": [{"timestamp": 1.7e12, "value": 90}], "text": "x" * 500}
    r = API.post("/api/ps/chart/drawings", {"sym": "tcs", "items": [LINE, note]})
    assert r["ok"] and API.get("/api/ps/chart/drawings", {"sym": "TCS"})["items"][0] == LINE
    assert len(API.get("/api/ps/chart/drawings", {"sym": "TCS"})["items"][1]["text"]) == 300
    assert API.get("/api/ps/chart/drawings", {"sym": "INFY"}) == {"items": []}
    API.post("/api/ps/chart/drawings", {"sym": "M&M", "items": [LINE]})
    API.post("/api/ps/chart/drawings", {"sym": "M_M", "items": []})               # a name that only looks the same is another stock
    assert len(CP.drawings("M&M")) == 1 and CP.drawings("^NSEI") == []
    API.post("/api/ps/chart/drawings", {"sym": "TCS", "items": []})
    assert CP.drawings("TCS") == [] and not (CP.DRAWINGS / "TCS.json").exists()


@pytest.mark.parametrize("sym,items", [("../x", [LINE]), ("", [LINE]), ("TCS", "x"), ("TCS", [LINE] * 301), ("TCS", [{"name": "nosuch", "points": LINE["points"]}]),
                                       ("TCS", [{"name": "segment", "points": []}]), ("TCS", [{"name": "segment", "points": [{"value": "9"}]}]), ("TCS", ["x"])])
def test_wrong_drawings_are_refused(prefs, sym, items):
    CP.save_drawings("TCS", [LINE])
    with pytest.raises(ValueError):
        API.post("/api/ps/chart/drawings", {"sym": sym, "items": items})
    assert CP.drawings("TCS") == [LINE]


def test_there_is_no_small_limit_on_saved_indicators(prefs):
    code = '//@version=5\nindicator("n", overlay=true)\nplot(close)'
    ids = [PST.post("/api/ps/pine/save", {"name": f"i{k}", "code": code})["id"] for k in range(45)]
    assert len(set(ids)) == 45 and len(PST.listing()["scripts"]) == 45
    assert CP.save({"pine": ids})["pine"] == ids                                 # and all of them can be on at once


def test_the_pages_open_light_and_clean():
    for name in ("stock.html", "smart.html"):
        page = (WEB / name).read_text(encoding="utf-8")
        assert "const LAY = {ob: false, fvg: false, structure: false, liquidity: false, vwap: false}" in page, name
    for name in ("index.html", "stock.html", "smart.html", "panchasutra.html"):
        assert '"ml-theme") !== "light"' not in (WEB / name).read_text(encoding="utf-8"), name
    page = (WEB / "stock.html").read_text(encoding="utf-8")
    head = page[page.index('class="acts"'):page.index('id="mtfs"')]
    assert "Export PDF" in head                                                   # at the top, in sight without scrolling


def test_every_layer_in_the_page_can_be_remembered():
    page = (WEB / "stock.html").read_text(encoding="utf-8")
    bar = page[page.index('$("mlay").innerHTML = '):]
    assert set(re.findall(r'\["(\w+)", "', bar[:bar.index(".map(")])) == set(CP.LAYERS)
