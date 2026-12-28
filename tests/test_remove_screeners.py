"""Removing any screener, the 28 built-in ones too, and bringing them back."""
import datetime as dt
import json

import pytest

from ps import alerts as AL
from ps import api as API
from ps import data as D
from ps import indicators as I
from ps import report as REP
from ps import scanner as SC
from ps import score as SCORE
from ps import store as S
from ps import userfilters as UF
from sm import market as M

from helpers import walk

UNI = {"fno": ["AAA", "BBB"], "cash": ["AAA", "BBB", "CCC"], "fetched": 1}


@pytest.fixture(autouse=True)
def own(tmp_path, monkeypatch):
    monkeypatch.setattr(UF, "FILE", tmp_path / "my_screeners.json")
    monkeypatch.setattr(SC, "SETTINGS", tmp_path / "settings.json")
    monkeypatch.setattr(S, "DB", tmp_path / "scans.db")
    monkeypatch.setattr(S, "_READY", False)
    monkeypatch.setattr(D, "universe", lambda refresh=False: UNI)
    S.init()


def post(what, **body):
    return API.post(f"/api/ps/screeners/{what}", body)


def ids(**k):
    return {f["id"] for f in SC.filters(**k)}


def mine(title="Mine", **k):
    return UF.save({"title": title, "bias": "bull", "all": [{"field": "d.close", "op": ">", "ref": 1}], **k})


BARS = {s: walk(300, seed=i, drift=0.002) for i, s in enumerate(UNI["cash"])}


def scan(day=None):
    last = BARS["AAA"].index[-1].date()
    return SC.scan("eod", frames_fn=lambda sym, tfs: {"d": I.build(BARS[sym], False), "w": I.build(BARS[sym], False), "mo": I.build(BARS[sym], False)}, universe=UNI, today=day or last)


def test_a_removed_builtin_is_in_no_list_until_it_is_brought_back():
    r = post("remove", id=22)
    assert r["ok"] and r["removed"] == [22]
    assert 22 not in ids(all_=True) and 22 not in ids() and len(ids(all_=True)) == 27
    got = API.get("/api/ps/filters", {})
    assert 22 not in {f["id"] for f in got["filters"]} and [f["id"] for f in got["removed"]] == [22]
    assert post("bring_back", id=22)["back"] == [22]
    assert len(ids(all_=True)) == 28 and API.get("/api/ps/filters", {})["removed"] == []


def test_removing_is_not_the_switch():
    API.post("/api/ps/settings", {"disabled": [22]})
    post("remove", id=22)
    API.post("/api/ps/settings", {"disabled": [5]})                 # the list no longer shows 22, so the app does not send it
    assert SC.settings()["disabled"] == [5, 22]
    post("bring_back", id=22)
    f = next(x for x in SC.filters(all_=True) if x["id"] == 22)
    assert f["enabled"] is False
    API.post("/api/ps/settings", {"disabled": [5]})
    assert 22 in ids()


def test_an_own_screener_is_deleted_and_can_be_brought_back_as_it_was():
    a, b = mine("One"), mine("Two", in_score=True)
    post("remove", ids=[a["id"], 3])
    assert [x["id"] for x in UF.load()] == [b["id"]] and not {a["id"], 3} & ids(all_=True)
    assert [(x["id"], x["custom"]) for x in API.get("/api/ps/filters", {})["removed"]] == [(3, False), (a["id"], True)]
    assert mine("Three")["id"] > b["id"]
    assert post("bring_back", all=True)["back"] == [3, a["id"]]
    assert next(x for x in UF.load() if x["id"] == a["id"]) == a and UF.deleted() == []


def test_the_older_delete_can_be_undone_too():
    a = mine()
    assert post("delete", id=a["id"]) == {"ok": True}
    assert post("delete", id=a["id"]) == {"ok": False}
    assert mine("Next")["id"] != a["id"]                              # its number stays its own
    post("bring_back", id=a["id"])
    assert a["id"] in ids()


def test_wrong_input_is_said():
    for what, body, says in [("remove", {"id": 999}, "not in the list"), ("remove", {"id": "x"}, "number"), ("remove", {"ids": 5}, "list"), ("remove", {}, "number"),
                             ("remove", {"ids": []}, "list"), ("bring_back", {"id": 4}, "not among"), ("bring_back", {}, "all: true")]:
        with pytest.raises(ValueError, match=says):
            post(what, **body)
    post("remove", id=4)
    with pytest.raises(ValueError):
        post("remove", ids=[5, 4])                                     # one of them is gone already: nothing is half done
    assert 5 in ids()


def test_damaged_settings_and_files_do_not_hide_everything(tmp_path):
    SC.SETTINGS.write_text(json.dumps({"removed": "all"}))
    assert len(ids(all_=True)) == 28
    SC.SETTINGS.write_text(json.dumps({"removed": [1, "2", None, True, 777]}))
    SC._SET.update(d=None)
    assert len(ids(all_=True)) == 27
    UF._trash().write_text('[1, {"id": "x"}, {"id": 1005}]')
    assert UF.deleted() == [] and API.get("/api/ps/filters", {})["removed"][0]["id"] == 1


def test_the_last_filter_of_a_family_is_said():
    r = post("remove", id=2)
    assert r["families_gone"] == [] and r["text"] == ""
    assert next(f for f in API.get("/api/ps/filters", {})["filters"] if f["id"] == 3)["last_of"] == "RSI range shift"
    r = post("remove", id=3)
    assert r["families_gone"] == ["RSI range shift"] and "no longer looks at RSI range shift: that was its last" in r["text"]
    API.post("/api/ps/settings", {"disabled": [18]})
    assert "other screeners are switched off" in post("remove", id=17)["text"]
    assert post("remove", id=22)["text"] == ""                          # it never counted in the score


def test_a_scan_the_score_and_the_email_leave_a_removed_screener_out(monkeypatch):
    a, b = mine("In the score", in_score=True), mine("Also", in_score=True)
    scan()
    before = {e["symbol"]: e for e in SCORE.top("eod", 10)["top"]}
    assert before["AAA"]["matched"] == len(before["AAA"]["filters"])
    post("remove", id=a["id"])
    after = {e["symbol"]: e for e in SCORE.top("eod", 10)["top"]}
    assert all(f["id"] != a["id"] for e in after.values() for f in e["filters"])
    assert after["AAA"]["matched"] == before["AAA"]["matched"] - 1 and after["AAA"]["bull"] == before["AAA"]["bull"] - 1
    d = REP.gather(M.now_ist().date(), "cloud", (3, 3), "test")
    assert not any(f["title"] == "In the score" for f in d["filters"])
    post("remove", id=b["id"])
    scan()
    assert not {a["id"], b["id"]} & {h["filter_id"] for h in S.hits(S.latest_scan("eod")["id"])}


def test_an_earlier_scan_still_shows_what_it_found():
    a = mine("Old one")
    first = scan()["id"]
    post("remove", id=a["id"])
    now = API.scan_view("eod")
    assert a["id"] not in {g["id"] for g in now["filters"]}
    scan()
    g = next(x for x in API.scan_view("eod", first)["filters"] if x["id"] == a["id"])
    assert g["removed"] and g["title"] == "Old one" and len(g["hits"]) == 2
    assert a["id"] not in {x["id"] for x in API.scan_view("eod")["filters"]}


def test_todays_alerts_lose_a_removed_screener():
    a = mine()
    now = M.now_ist().replace(hour=11, minute=0)
    AL.on_scan(1, [{"filter_id": a["id"], "symbol": "AAA", "bias": "bull", "details": {}}, {"filter_id": 4, "symbol": "BBB", "bias": "bull", "details": {}}], SC.filters(all_=True), now=now)
    assert len(AL.today(now)) == 2
    post("remove", id=a["id"])
    assert [x["filter_id"] for x in AL.today(now)] == [4]


def test_all_of_them_removed_is_an_empty_scan_with_a_reason_and_nothing_breaks():
    scan()
    r = post("remove", ids=sorted(ids(all_=True)))
    assert len(r["families_gone"]) >= 7 and ids(all_=True) == set()
    res = scan()
    assert res["hits"] == 0 and res["id"]
    s = S.latest_scan("eod")
    assert s["as_of"][:10] == BARS["AAA"].index[-1].date().isoformat() and "nothing to look for" in s["note"]
    v = API.scan_view("eod")
    assert v["filters"] == [] and v["none_left"] is True
    assert API.score_view("eod", 10, why=False)["top"] == []
    assert SC.scan("intraday", frames_fn=lambda *a: {}, universe=UNI, today=dt.date(2026, 12, 15))["hits"] == 0
    assert API.score_view("combined", 10, why=False)["top"] == []
    rep = REP.build(REP.gather(M.now_ist().date(), "cloud", (3, 3), "test"))
    assert "0 long" in rep["subject"]
    assert AL.on_scan(1, [], []) is None
    post("bring_back", all=True)
    assert len(ids()) == 28 and scan()["hits"] > 0


def test_an_empty_computer_is_still_said_to_be_empty(monkeypatch):
    post("remove", ids=sorted(ids(all_=True)))
    monkeypatch.setattr(D, "have_any", lambda u: False)
    with pytest.raises(SC.NoPrices):
        SC.scan("eod")
