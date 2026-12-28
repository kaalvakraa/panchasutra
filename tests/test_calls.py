"""Your own calls: any number of targets for a stock, saved for many stocks at once, and the PDF of all of them."""
import base64
import json
import re
import shutil
import struct
import subprocess
import zlib
from pathlib import Path

import pytest

from ps import api as API
from ps import calls as C
from ps import levels as L
from ps import notes as NOTES
from ps import paper as PAPER

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
NODE = shutil.which("node")
ST = {"capital": 100000.0, "risk_pct": 1.0, "costs": True, "slippage": "auto", "max_position_pct": 100.0, "capital_set": True}


@pytest.fixture(autouse=True)
def own_files(tmp_path, monkeypatch):
    monkeypatch.setattr(NOTES, "FILE", tmp_path / "notes.json")
    monkeypatch.setattr(NOTES, "export_dir", lambda: tmp_path / "out")
    monkeypatch.setattr(NOTES, "show", lambda p: pytest.fail("a test must never open a PDF"))
    monkeypatch.setattr(PAPER, "settings", lambda: dict(ST))
    monkeypatch.setattr(C, "_prices", lambda s: {x: {"ltp": 101.0, "label": "Delayed", "tag": "delayed", "t": 1_797_400_000} for x in s})
    C.JOBS.clear()
    yield
    for j in list(C.JOBS):
        C._drop(j)


def row(**k):
    return {"symbol": "TCS", "kind": "eod", "side": "buy", "entry": 100, "stop": 95, "targets": [{"price": 110}, {"price": 120}], **k}


# ------------------------------------------------------------------------------------------------ rules
def test_a_call_is_cleaned_and_split():
    c = C.check(row(symbol="tcs", entry="₹1,00.00", targets=["110", {"price": "120"}, {"price": ""}], trail={"mode": "percent", "value": "4", "start": "t1"}, qty="25"))
    assert (c["symbol"], c["entry"], c["qty"], c["after_t1"], c["own_shares"], c["complete"]) == ("TCS", 100.0, 25, "entry", False, True)
    assert c["targets"] == [{"price": 110.0, "percent": 50.0}, {"price": 120.0, "percent": 50.0}]
    assert c["trail"] == {"mode": "percent", "value": 4.0, "start": "t1"}
    assert C.check(row(side="short", stop=105, targets=[90, 80]))["side"] == "sell"


@pytest.mark.parametrize("change, box, says", [
    ({"entry": ""}, "entry", "buy price"), ({"entry": "abc"}, "entry", "number"), ({"entry": -4}, "entry", "more than 0"), ({"entry": float("nan")}, "entry", "more than 0"),
    ({"entry": 1e9}, "entry", "too large"), ({"entry": .001}, "entry", "more than 0"), ({"entry": True}, "entry", "number"),
    ({"stop": None}, "stop", "stop loss"), ({"stop": 100}, "stop", "below"), ({"stop": 130}, "stop", "below"), ({"side": "sell"}, "stop", "above"), ({"side": "hold"}, "side", "buy or sell"),
    ({"targets": []}, "target1", "at least one"), ({"targets": [90]}, "target1", "above the entry"), ({"targets": [110, 105]}, "target2", "above target 1"),
    ({"targets": [110, "", 120]}, "target2", "empty"), ({"targets": [110, "x"]}, "target2", "number"), ({"targets": list(range(101, 112))}, "targets", "At most 10"), ({"targets": "110"}, "targets", "list"),
    ({"targets": [{"price": 110, "percent": 60}, {"price": 120, "percent": 60}]}, "targets", "add up"), ({"targets": [{"price": 110, "percent": 60}, {"price": 120}]}, "targets", "every target"),
    ({"trail": {"mode": "rupees"}}, "trail", "rupees"), ({"trail": {"mode": "percent", "value": 90}}, "trail", "20"), ({"trail": {"mode": "magic"}}, "trail", "one of"), ({"trail": {"mode": ["a"]}}, "trail", "one of"),
    ({"after_t1": "sell all"}, "after_t1", "target 1"), ({"qty": 1.5}, "qty", "whole"), ({"qty": -1}, "qty", "more than 0"), ({"qty": "many"}, "qty", "number"), ({"note": "x" * 20001}, "note", "20000"),
])
def test_what_is_wrong_names_its_box(change, box, says):
    with pytest.raises(C.CallError, match=says) as e:
        C.check(row(**change))
    assert e.value.box == box
    assert C.listing()["calls"] == []


def test_the_numbers_are_the_shared_ones():
    c = C.public(C.check(row(targets=[110, 120, 130])), ST)
    assert c["risk_share"] == 5 and c["qty_used"] == 200 and c["qty_from"] == "risk" and c["risk_rupees"] == 1000 and c["capital_needed"] == 20000
    assert [t["r"] for t in c["targets"]] == [2, 4, 6]
    assert [t["qty"] for t in c["targets"]] == L.quantities(200, c["targets"]) == [80, 60, 60]
    assert all(0 < t["r"] - t["r_net"] < .3 for t in c["targets"]) and c["r_stop_net"] < -1 and c["loss_rupees"] > 1000
    assert c["trail_words"] == "Stop stays where it is" and "entry plus charges" in c["after_words"]
    free = C.public(C.check(row()), {**ST, "costs": False})
    assert free["targets"][0]["r_net"] == 2 and free["costs_included"] is False
    none = C.public(C.check(row()), {**ST, "capital_set": False})
    assert none["qty_used"] is None and "capital" in none["qty_note"] and none["risk_rupees"] is None and none["targets"][0]["qty"] is None
    assert C.public(C.check(row(qty=7)), {**ST, "capital_set": False})["risk_rupees"] == 35


def test_what_to_know_is_said():
    st = {**ST, "capital": 1000.0}
    says = lambda s=ST, **k: " ".join(C.public(C.check(row(**k)), s)["warnings"])
    assert "same day" in says(side="sell", stop=105, targets=[90]) and "same day" not in says(side="sell", stop=105, targets=[90], kind="intraday")
    assert "does not cover the charges" in says(targets=[100.05])
    assert "40% has no target" in says(targets=[{"price": 110, "percent": 60}])
    assert "whole capital" in says(st, qty=50) and "only the nearest" in says(qty=1)
    c = {**C.check(row()), "updated": "2026-11-02T10:00:00+05:30"}
    assert "split or bonus" in " ".join(C.public(c, ST, [{"symbol": "TCS", "ex_date": "2026-11-20"}])["warnings"])
    assert not C.public(c, ST, [{"symbol": "TCS", "ex_date": "2026-10-20"}, {"symbol": "INFY", "ex_date": "2026-11-20"}])["warnings"]


def test_targets_as_multiples_of_each_rows_own_risk():
    r = C.from_r({"r": ["1", 2, 3.5], "rows": [row(), row(side="sell", entry=1500, stop=1530), row(stop=""), row(side="sell", entry=10, stop=19)]})["rows"]
    assert r[0]["targets"] == [105, 110, 117.5] and r[1]["targets"] == [1470, 1440, 1395]
    assert r[2] == {"ok": False, "problem": "Give the stop loss.", "box": "stop"} and not r[3]["ok"] and "below zero" in r[3]["problem"]
    for bad in ([], [2, 1], [0], ["x"], [101], list(range(1, 12)), None):
        with pytest.raises(ValueError):
            C.from_r({"r": bad, "rows": [row()]})


# ------------------------------------------------------------------------------------------------ keeping them
def test_good_rows_are_saved_and_bad_ones_come_back():
    r = C.save_all({"rows": [row(), row(symbol="INFY", stop=200), row(symbol="SBIN", kind="intraday"), row(symbol="../x")]})
    assert r["saved"] == 2 and [x["ok"] for x in r["rows"]] == [True, False, True, False]
    assert r["rows"][1]["box"] == "stop" and "below the entry" in r["rows"][1]["problem"]
    assert {(c["symbol"], c["kind"]) for c in C.listing()["calls"]} == {("TCS", "eod"), ("SBIN", "intraday")}
    assert [c["symbol"] for c in C.listing("intraday")["calls"]] == ["SBIN"]
    assert C.listing()["totals"]["capital_needed"] == 40000
    with pytest.raises(ValueError):
        C.save_all({"rows": "TCS"})
    with pytest.raises(ValueError):
        C.save_all({"rows": [row()] * 101})


def test_the_two_kinds_of_a_stock_are_apart_and_the_note_stays():
    C.save(row(note="daily idea"))
    C.save(row(kind="intraday", entry=101))
    C.save_all({"rows": [row(entry=102)]})                      # the table sends no note: the saved one stays
    got = C.for_stock("tcs")["calls"]
    assert got["eod"]["entry"] == 102 and got["eod"]["note"] == "daily idea" and got["intraday"]["entry"] == 101 and got["intraday"]["note"] == ""
    C.delete({"symbol": "TCS", "kind": "eod"})
    assert C.for_stock("TCS")["calls"]["eod"] is None and C.for_stock("TCS")["calls"]["intraday"]
    with pytest.raises(ValueError, match="no longer"):
        C.delete({"symbol": "TCS", "kind": "eod"})


def test_saving_many_calls_with_long_notes_is_not_too_large_for_the_engine():
    import app
    most = C.MAX_ROWS * (NOTES.MAX_TEXT * 4 + 2000)                      # letters of other scripts take three or four bytes each
    assert app.BIG_BODIES["/api/ps/calls/save_all"] >= most


def test_the_price_belongs_to_the_levels(monkeypatch):
    first = C.save(row())["call"]
    monkeypatch.setattr(C, "_prices", lambda s: {"TCS": {"ltp": 150.0}})
    c = C.save(row(note="more words"))["call"]
    assert c["saved_price"]["ltp"] == 101 and c["created"] == first["created"]              # only the note changed
    assert C.save(row(entry=99))["call"]["saved_price"]["ltp"] == 150


def test_a_split_is_said_until_the_levels_change(monkeypatch):
    from datetime import datetime
    from sm import market as M
    now = [datetime(2026, 12, 21, 10, tzinfo=M.IST)]
    monkeypatch.setattr(M, "now_ist", lambda: now[0])
    monkeypatch.setattr(C, "_splits", lambda: [{"symbol": "TCS", "ex_date": "2026-12-22"}])
    C.save(row())
    now[0] = datetime(2026, 12, 23, 10, tzinfo=M.IST)
    says = lambda: any("split" in w for w in C.for_stock("TCS")["calls"]["eod"]["warnings"])
    assert says()
    C.save_all({"rows": [row()]})                                        # "Edit all", nothing changed, "Save all"
    assert says() and C.one("TCS", "eod")["updated"].startswith("2026-12-21")
    C.save(row(note="still holding"))                                    # only a note: the levels are as old as before
    assert says() and C.one("TCS", "eod")["updated"].startswith("2026-12-23")
    C.save(row(note="still holding", entry=99))
    assert not says()


def test_a_half_finished_plan_is_a_draft_with_the_reason():
    r = C.save(row(stop="", targets=[{"price": "11O"}], qty="ten", draft=True))["call"]
    assert r["complete"] is False and r["box"] == "stop" and "stop loss" in r["problem"]
    assert r["targets"] == [{"price": "11O", "percent": None}] and r["qty"] == "ten" and r["entry"] == 100         # as typed
    with pytest.raises(ValueError):
        C.save(row(stop=""))                                                # without "draft" it is refused
    assert C.save(row(draft=True))["call"]["complete"]
    empty = {"symbol": "TCS", "kind": "eod", "draft": True, "targets": [{"price": "", "percent": ""}], "note": " "}
    assert C.save(empty) == {"ok": True, "call": None} and C.listing()["calls"] == []
    assert C.save({**empty, "note": "just a thought"})["call"]["note"] == "just a thought"
    for odd in ({"targets": 5}, {"trail": 5}, {"trail": {"mode": "percent", "value": [1], "start": {}}}, {"side": 7}, {"entry": {}}, {"after_t1": []}):
        assert C.save(row(draft=True, **odd))["call"]["complete"] in (True, False)


def test_old_plans_become_end_of_day_calls_and_the_old_file_stays(tmp_path):
    old = {"TCS": {"text": "Breakout. नमस्ते ₹", "side": "long", "buy": 4100.0, "target": 4300.0, "stop": 4020.0, "updated": "2026-12-01T10:00:00+05:30"},
           "INFY": {"text": "only words", "side": "long", "buy": None, "target": None, "stop": None, "updated": "2026-12-02T10:00:00+05:30"},
           "SBIN": {"text": "", "side": "short", "buy": 800.0, "target": 900.0, "stop": 700.0, "updated": None}, "bad sym!": {}, "X": 5}
    (tmp_path / "notes.json").write_text(json.dumps(old), encoding="utf-8")
    calls = {c["symbol"]: c for c in C.listing()["calls"]}
    t = calls["TCS"]
    assert t["complete"] and t["kind"] == "eod" and t["targets"][0]["price"] == 4300 and t["targets"][0]["percent"] == 100 and t["note"].endswith("₹") and t["updated"] == "2026-12-01T10:00:00+05:30"
    assert calls["INFY"]["note"] == "only words" and not calls["INFY"]["complete"]
    assert (calls["SBIN"]["entry"], calls["SBIN"]["stop"], calls["SBIN"]["targets"][0]["price"], calls["SBIN"]["side"]) == (800, 700, 900, "sell") and not calls["SBIN"]["complete"]
    C.delete({"symbol": "TCS", "kind": "eod"})
    assert {c["symbol"] for c in C.listing()["calls"]} == {"INFY", "SBIN"}                   # and it does not come back
    assert json.loads((tmp_path / "notes.json").read_text(encoding="utf-8")) == old


def test_damaged_files_do_not_stop_anything(tmp_path):
    for text in ("{oops", "[]", '{"calls": 5}', '{"calls": {"TCS|eod": {"symbol": "TCS", "kind": "eod", "complete": true}, "Y": 3}}'):
        (tmp_path / "calls.json").write_text(text)
        for c in C.listing()["calls"]:
            assert not c["complete"] and "cannot be read" in c["problem"]
        assert C.for_stock("INFY")["calls"] == {"eod": None, "intraday": None}
    C.save(row())
    assert C.for_stock("TCS")["calls"]["eod"]["complete"]


def test_the_first_versions_save_changes_only_the_first_target():
    C.save(row(targets=[110, 120, 130], trail="smart"))
    NOTES.save({"symbol": "TCS", "side": "long", "buy": 100, "stop": 95, "target": 112, "text": "w"})
    c = C.for_stock("TCS")["calls"]["eod"]
    assert [t["price"] for t in c["targets"]] == [112, 120, 130] and c["trail"]["mode"] == "smart" and c["note"] == "w"


def test_live_numbers_keep_nothing_and_total_against_the_capital():
    r = C.check_rows({"rows": [row(qty=600), row(symbol="INFY", qty=600), row(symbol="SBIN", targets=[90])]})
    assert [x["ok"] for x in r["rows"]] == [True, True, False] and r["rows"][2]["box"] == "target1" and r["rows"][2]["risk_share"] == 5
    assert r["totals"]["calls"] == 2 and r["totals"]["capital_needed"] == 120000 and r["totals"]["risk_rupees"] == 6000 and r["totals"]["risk_pct"] == 6
    assert "₹1,20,000" in r["totals"]["warnings"][0] and "₹1,00,000" in r["totals"]["warnings"][0]
    assert C.listing()["calls"] == []


# ------------------------------------------------------------------------------------------------ the PDF
def png(w=4, h=3, colour=2, shade=200):
    def part(n, d):
        return struct.pack(">I", len(d)) + n + d + struct.pack(">I", zlib.crc32(n + d))
    wide = {2: 3, 6: 4}[colour] * w
    return (b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, colour, 0, 0, 0)) + part(b"IDAT", zlib.compress((b"\0" + bytes([shade]) * wide) * h)[:9])
            + part(b"IDAT", zlib.compress((b"\0" + bytes([shade]) * wide) * h)[9:]) + part(b"IEND", b""))


def url(raw, kind="png"):
    return f"data:image/{kind};base64," + base64.b64encode(raw).decode()


def start(*syms, **k):
    C.save_all({"rows": [row(symbol=s) for s in syms]})
    return C.pdf_start({"keys": [[s, "eod"] for s in syms], **k})


def test_pages_come_one_at_a_time_and_the_summary_goes_first(tmp_path):
    j = start("TCS", "INFY")
    assert [c["symbol"] for c in j["calls"]] == ["TCS", "INFY"] and j["calls"][0]["price_now"]["ltp"] == 101 and j["totals"]["calls"] == 2
    for n, shade in ((2, 20), (3, 30), (1, 10), (1, 10)):                    # the first page is drawn last, and one is sent twice
        C.pdf_page({"job": j["job"], "n": n, "image": url(png(shade=shade))})
    r = C.pdf_finish({"job": j["job"], "open": False})
    assert r["pages"] == 3 and re.fullmatch(r"Panchasutra_calls_\d{4}-\d\d-\d\d_\d{4}\.pdf", Path(r["path"]).name) and Path(r["path"]).parent == tmp_path / "out"
    pdf = Path(r["path"]).read_bytes()
    kids = [int(x) for x in re.search(rb"/Kids \[(.*?)\]", pdf)[1].split()[::3]]
    offs = {i: int(o) for i, o in enumerate(re.findall(rb"(\d{10}) 00000 n", pdf), 1)}
    assert all(pdf[o:].startswith(b"%d 0 obj" % i) for i, o in offs.items())
    seen = []
    for k in kids:
        img = int(re.search(rb"/Im (\d+) 0 R", pdf[offs[k]:])[1])
        body = pdf[offs[img]:]
        size = int(re.search(rb"/Length (\d+)", body)[1]); a = body.index(b"stream\n") + 7
        rows = zlib.decompress(body[a:a + size])                            # the PNG's own rows, whole
        assert len(rows) == 3 * (1 + 4 * 3) and b"/Predictor 15" in body[:a]
        seen.append(rows[1])
    assert seen == [10, 20, 30]
    assert not list((tmp_path / "pdf_parts").iterdir()) and not C.JOBS
    with pytest.raises(ValueError, match="no longer"):
        C.pdf_finish({"job": j["job"]})


def test_only_complete_calls_go_in():
    C.save(row(symbol="BAD", stop="", draft=True))
    C.save(row())
    j = C.pdf_start({"keys": [["BAD", "eod"], ["TCS", "eod"], ["tcs", "eod"], ["GONE", "eod"]]})
    assert [c["symbol"] for c in j["calls"]] == ["TCS"] and j["left_out"] == ["BAD (end of day)", "GONE (end of day)"]
    for keys in ([["BAD", "eod"]], [], None, ["TCS"], [["TCS"]]):
        with pytest.raises(ValueError):
            C.pdf_start({"keys": keys})
    one = C.pdf_start({"symbol": "BAD", "kind": "eod"})                      # the stock window's own export shows what there is
    assert one["calls"][0]["problem"] and C.pdf_start({"symbol": "NEW", "kind": "eod"})["calls"] == []


def test_cancel_and_bad_pages(tmp_path):
    j = start("TCS")["job"]
    for image in (url(png(colour=6)), url(b"nope"), url(b"\xff\xd8", "png"), url(b"x", "jpeg"), "data:image/gif;base64,AAAA", None, 5, "data:image/png;base64,A"):
        with pytest.raises(ValueError):
            C.pdf_page({"job": j, "n": 1, "image": image})
    for n in (None, -1, "1", True, 1.5):
        with pytest.raises(ValueError):
            C.pdf_page({"job": j, "n": n, "image": url(png())})
    with pytest.raises(ValueError, match="nothing"):
        C.pdf_finish({"job": j, "open": False})
    C.pdf_page({"job": j, "n": 1, "image": url(png())})
    assert C.pdf_cancel({"job": j})["cancelled"] and not C.pdf_cancel({"job": j})["cancelled"]
    assert not list((tmp_path / "pdf_parts").iterdir()) and not (tmp_path / "out").exists()
    with pytest.raises(ValueError, match="no longer"):
        C.pdf_page({"job": j, "n": 2, "image": url(png())})


def test_a_forgotten_pdf_is_thrown_away(tmp_path, monkeypatch):
    first = start("TCS")["job"]
    C.JOBS[first]["at"] -= C.JOB_AGE + 1
    second = start("TCS")["job"]
    assert first not in C.JOBS and second in C.JOBS and len(list((tmp_path / "pdf_parts").iterdir())) == 1
    for _ in range(6):
        start("TCS")
    assert len(C.JOBS) <= 4


def test_without_documents_the_pdf_goes_next_to_the_data(tmp_path, monkeypatch):
    def shut():
        raise PermissionError("Documents is protected")
    monkeypatch.setattr(NOTES, "export_dir", shut)
    j = start("TCS")["job"]
    C.pdf_page({"job": j, "n": 1, "image": url(png())})
    assert Path(C.pdf_finish({"job": j, "open": False})["path"]).parent == tmp_path / "exports"


def test_two_pdfs_ready_at_the_same_moment_are_two_files(monkeypatch):
    import threading
    import time
    free = NOTES.new_path

    def slowly(*a):
        p = free(*a)
        time.sleep(.1)                                                   # the other export looks for a free name now
        return p
    monkeypatch.setattr(NOTES, "new_path", slowly)
    jobs, out = [start("TCS")["job"], start("TCS")["job"]], []
    for j in jobs:
        C.pdf_page({"job": j, "n": 1, "image": url(png())})
    ts = [threading.Thread(target=lambda j=j: out.append(C.pdf_finish({"job": j, "open": False})["path"])) for j in jobs]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(set(out)) == 2 and all(Path(p).exists() for p in out)


def test_every_route_answers():
    assert API.post("/api/ps/calls/save_all", {"rows": [row()]})["saved"] == 1
    assert API.get("/api/ps/calls", {})["calls"] and API.get("/api/ps/calls", {"symbol": "TCS"})["calls"]["eod"]
    job = API.post("/api/ps/calls/pdf/start", {"keys": [["TCS", "eod"]]})["job"]
    assert API.get("/api/ps/calls/pdf", {"job": job})["pages"] == 0
    assert API.post("/api/ps/calls/pdf/cancel", {"job": job})["ok"] and API.post("/api/ps/calls/nothing", {}) is None
    with pytest.raises(ValueError):
        API.get("/api/ps/calls", {"kind": "weekly"})
    import app
    assert app.BIG_BODIES["/api/ps/calls/pdf/page"] >= NOTES.MAX_PAGE_BYTES * 4 / 3


# ------------------------------------------------------------------------------------------------ the drawing code
DRAW = r"""
const fs = require("fs"); global.window = global; window.ResizeObserver = class {}; global.CF = n => "#" + n.slice(4);
const P = new Function(fs.readFileSync(process.argv[1], "utf8") + "; return CALLPDF;")();
const g = {measureText: s => ({width: [...new Intl.Segmenter().segment(s)].length * 10})};
const flat = [{low: 100, high: 110}, {low: 98, high: 108}];
const call = (n, more) => ({symbol: "S" + n, kind: "eod", targets: Array.from({length: n}, (_, i) => ({price: 100 + i})), ...more});
console.log(JSON.stringify({
  ratio: P.RATIO, width: P.W * P.K, height: P.H * P.K,
  labels: P.apart([50, 51, 52, 300, 299], 18, 10, 310), edge: P.apart([9, 9, 9], 18, 10, 400, [-30, -500, -90]),
  near: P.inRange([{v: 104}, {v: 120}, {v: 90}, {v: 5000}], flat), none: P.inRange([{v: 1}], []),
  marks: P.marks({side: "sell", entry: 100, stop: "10x", targets: [{price: 90, percent: 50}, {price: null}, {price: 80, percent: 50}]}).map(m => [m.t, m.v, m.t2]),
  wrap: P.wrap(g, "one two three\n\nनमस्तेनमस्तेनमस्ते", 60), plan: P.summaryPlan(Array.from({length: 60}, () => call(10)), ["X"]).map(p => p.length)}));
"""


@pytest.mark.skipif(NODE is None, reason="needs Node to run the page's own code")
def test_the_pages_are_300_dots_an_inch_and_nothing_overlaps():
    r = subprocess.run([NODE, "-e", DRAW, str(WEB / "callpdf.js")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr[-800:]
    d = json.loads(r.stdout)
    assert (d["width"], d["height"]) == (2480, 3508) and 2 <= d["ratio"] <= 3
    ys = sorted(d["labels"])
    assert all(b - a >= 18 - 1e-9 for a, b in zip(ys, ys[1:])) and ys[0] >= 10 and ys[-1] <= 310
    assert d["edge"][1] < d["edge"][2] < d["edge"][0]                        # off the chart: still in the order of their prices
    assert sorted(d["near"]) == [90, 104, 120] and d["none"] == []           # one far away does not press the candles flat
    assert d["marks"] == [["SELL", 100, None], ["T1", 90, "50%"], ["T3", 80, "50%"]]
    assert "".join(d["wrap"][4:]) == "नमस्तेनमस्तेनमस्ते" and all(not x or x[0] not in "्ेा" for x in d["wrap"])       # never cut inside a letter
    assert d["wrap"][:4] == ["one", "two", "three", ""]
    assert sum(d["plan"]) == 60 and len(d["plan"]) > 1


FIRST_PAGE = r"""
const fs = require("fs"); global.window = global; window.ResizeObserver = class {}; global.CF = n => "#" + n.slice(4);
const said = []; let font = 0, row = false;
const g = {scale() {}, fillRect() {}, beginPath() {}, moveTo() {}, lineTo() {}, stroke() {}, textAlign: "left", set font(f) { font = parseFloat(f.split(" ")[1]); }, get font() { return ""; },
  fillText(t, x, y, most) { const w = Math.min([...t].length * font * .6, most || 1e9); said.push([t, y, this.textAlign === "right" ? x - w : x, this.textAlign === "right" ? x : x + w]); }};
global.document = {createElement: () => ({getContext: () => { g.canvas = {}; return g; }})};
const P = new Function(fs.readFileSync(process.argv[1], "utf8") + "; return CALLPDF;")();
const c = {symbol: "MRF", kind: "eod", side: "buy", entry: 143500.55, stop: 140000.55, targets: [{price: 145123.45}, {price: 150000.65}, {price: 155000.65}], qty_used: 10000000, risk_rupees: 35000000000, now: {ltp: 143510.5}};
P.summary([c], {}, async () => {}).then(() => { const y = said.find(s => s[0] === "1,43,500.55")[1]; console.log(JSON.stringify(said.filter(s => s[1] === y))); });
"""


@pytest.mark.skipif(NODE is None, reason="needs Node to run the page's own code")
def test_prices_over_a_lakh_do_not_run_into_each_other_on_the_first_page():
    r = subprocess.run([NODE, "-e", FIRST_PAGE, str(WEB / "callpdf.js")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr[-800:]
    line = sorted(json.loads(r.stdout), key=lambda s: s[2])
    assert len(line) == 7                                                 # side, entry, stop, targets, shares, at risk, price now
    assert all(a[3] <= b[2] for a, b in zip(line, line[1:])), line


def test_one_drawing_code_for_one_stock_and_for_all():
    many, one = (WEB / "callspdf.html").read_text(encoding="utf-8"), (WEB / "stock.html").read_text(encoding="utf-8")
    assert '"/callpdf.js"' in many and '"/callpdf.js"' in one
    assert "CALLPDF.callPages(" in (WEB / "callspdf.js").read_text(encoding="utf-8") and "CALLPDF.callPages(" in (WEB / "stockwin.js").read_text(encoding="utf-8")
    foot = (WEB / "callpdf.js").read_text(encoding="utf-8")
    assert "My own plan, not investment advice. Levels are plans, not results." in foot
