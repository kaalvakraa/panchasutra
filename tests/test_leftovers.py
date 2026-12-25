"""25 December 2026: three small things left over from the reviews."""
import json
import re
import shutil
import subprocess
import urllib.error
from pathlib import Path

import pytest

from ps import data as D
from ps import heal as H
from ps import paper as P
from ps import symbols as SYM

WEB = Path(__file__).resolve().parent.parent / "web"


@pytest.fixture
def yahoo(monkeypatch, tmp_path):
    monkeypatch.setattr(H, "LOG_DIR", tmp_path)
    monkeypatch.setitem(H.SOURCES, "yahoo", {"state": "ok", "since": None, "why": None})
    monkeypatch.setitem(D._YAHOO, "silent", 0)
    monkeypatch.setitem(D.STATE, "errors", 0)
    state = lambda: H.SOURCES["yahoo"]["state"]

    def ask(answer, times=1):
        def get(*a):
            if answer is not None:
                raise answer
        monkeypatch.setattr(D, "_download", get)
        for _ in range(times):
            D.fetch("ABC", "1d", "1mo", lambda *_: None)
        return state()
    return ask


def test_health_says_so_when_yahoo_does_not_answer_and_when_it_is_back(yahoo):
    assert yahoo(OSError("no route"), 2) == "ok"                            # one hiccup is not an outage
    assert yahoo(OSError("no route")) == "down"
    assert yahoo(None) == "ok"


def test_a_stock_yahoo_does_not_know_is_an_answer(yahoo):
    assert yahoo(urllib.error.HTTPError("u", 404, "Not Found", {}, None), 6) == "ok"


def test_a_full_disk_is_not_yahoos_fault(yahoo, monkeypatch):
    from ps import adjust as ADJ
    monkeypatch.setattr(D, "_download", lambda *a: [1])
    monkeypatch.setattr(ADJ, "save", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    for _ in range(5):
        D.fetch("ABC", "1d", "1mo", lambda *_: None)
    assert H.SOURCES["yahoo"]["state"] == "ok"


def test_a_paper_trade_follows_its_stock_to_the_new_symbol(monkeypatch):
    doc = {"trades": [{"id": 1, "symbol": "OLD", "status": "open"}, {"id": 2, "symbol": "OLD", "status": "closed"},
                      {"id": 3, "symbol": "TCS", "status": "open"}, {"id": 4, "symbol": "REUSED", "status": "open"}]}
    saved, told = [], []
    monkeypatch.setattr(P, "_doc", lambda: doc)
    monkeypatch.setattr(P, "_save", lambda: saved.append(1))
    monkeypatch.setattr(P, "_event", lambda t, what, **k: told.append((t["id"], what, k)))
    monkeypatch.setattr(D, "universe", lambda refresh=False: {"cash": ["TCS"], "fno": []})
    monkeypatch.setattr(SYM, "_instruments", lambda: {"NEW": ["1", "I1"], "TCS": ["2", "I2"], "REUSED": ["3", "I3"], "OTHER": ["4", "I4"]})
    monkeypatch.setattr(SYM, "check", lambda *a, **k: {"unmapped": [], "renamed": [{"old": "OLD", "new": "NEW"}, {"old": "REUSED", "new": "OTHER"}]})
    SYM.daily(lambda m: pytest.fail(m))
    assert [t["symbol"] for t in doc["trades"]] == ["NEW", "OLD", "TCS", "REUSED"]          # what is closed keeps its name
    assert saved == [1] and told == [(1, "renamed", {"old": "OLD", "new": "NEW"})]
    SYM.daily(lambda m: pytest.fail(m))
    assert saved == [1]


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node")
def test_an_impossible_length_is_put_right_and_said_and_good_ones_are_left_alone():
    s = (WEB / "studies.js").read_text(encoding="utf-8")
    fn = re.search(r"function setFix\(t\) \{.*?\n\}\n", s, re.S)[0]
    js = """let SETT=0,said=[];const setLive=()=>{},toast=m=>said.push(m);
    const SET={spec:{inputs:[{key:'len',label:'Length',type:'int',min:1,max:1000},{key:'mult',label:'Mult',type:'float',min:0.001,max:1000,step:0.1},{key:'free',label:'Free',type:'float'}],now:{inputs:{}}}};
    """ + fn + """
    const out=[['len','-5'],['len','0'],['len','99999'],['len','14.6'],['len','14'],['mult','2.05'],['free','-3.3'],['len','']].map(([k,v])=>{
      const t={type:'number',value:v,dataset:{in:k}};said=[];SET.spec.now.inputs={};setFix(t);return [String(t.value),said.length,SET.spec.now.inputs[k]??null]});
    console.log(JSON.stringify(out));process.exit(0)"""
    got = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30, check=True).stdout)
    assert got == [["1", 1, 1], ["1", 1, 1], ["1000", 1, 1000], ["15", 1, 15], ["14", 0, None], ["2.05", 0, None], ["-3.3", 0, None], ["", 0, None]]
    assert "setFix(e.target); setClose(true)" in s and 'addEventListener("change", e => setFix(e.target))' in s
