"""Choosing a Nifty index: its members come from NSE's lists, its scans are its own, and the scans of all stocks do not change."""
import pytest

from ps import api as A
from ps import data as D
from ps import indices as IX
from ps import scanner as SC
from ps import store as S

CSV = "Company Name,Industry,Symbol,Series,ISIN Code\nA Ltd,X,AAA,EQ,1\nB Ltd,X,BBB,EQ,2\nDummy,X,DUMMYZ,EQ,3\n"


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setattr(D, "DIR", tmp_path)
    monkeypatch.setattr(S, "DB", tmp_path / "scans.db")
    monkeypatch.setattr(S, "_READY", False)
    monkeypatch.setattr(SC, "SETTINGS", tmp_path / "settings.json")
    monkeypatch.setitem(SC._SET, "d", None)
    monkeypatch.setitem(SC._SET, "key", None)
    asked = []

    def get(url, timeout=20):
        asked.append(url)
        return CSV.encode()
    monkeypatch.setattr(IX.M, "get", get)
    return asked


def test_there_are_many_indices_and_no_name_twice():
    names = [r["name"] for r in IX.names()]
    assert len(names) == len(set(names)) >= 70 and {"Nifty 50", "Nifty Bank", "Nifty IT", "Nifty Microcap 250", "Nifty500 Momentum 50"} <= set(names)


def test_members_are_read_kept_and_used_without_internet(home, monkeypatch):
    assert IX.members("Nifty 50") == ["AAA", "BBB"] and IX.members("Nifty50 Equal Weight") == ["AAA", "BBB"]
    assert len(home) == 1                                                    # kept on disk

    def down(*a, **k):
        raise OSError("no internet")
    monkeypatch.setattr(IX.M, "get", down)
    assert IX.members("Nifty 50", refresh=True) == ["AAA", "BBB"]           # the old list serves
    with pytest.raises(ValueError, match="could not be fetched"):
        IX.members("Nifty IT")
    with pytest.raises(ValueError, match="no index"):
        IX.members("Nifty Moon")


def test_an_index_scan_looks_only_at_its_stocks_and_is_filed_apart(home):
    seen = []

    def frames(sym, tfs):
        seen.append(sym)
        return {}
    SC.scan("eod", frames_fn=frames, universe={"fno": ["ZZZ"], "cash": ["ZZZ"]}, index="Nifty 50", members=["AAA", "BBB"])
    assert set(seen) == {"AAA", "BBB"}
    assert S.latest_scan("eod") is None and S.latest_scan("eod@Nifty 50")["kind"] == "eod@Nifty 50"


def test_the_choice_is_saved_checked_and_shown(home, monkeypatch):
    monkeypatch.setattr(D, "universe", lambda refresh=False: {"fno": [], "cash": []})
    with pytest.raises(ValueError, match="not one of NSE's indices"):
        A.post("/api/ps/settings", {"scan_index_eod": "Nifty Moon"})
    A.post("/api/ps/settings", {"scan_index_eod": "Nifty IT"})
    got = A.get("/api/ps/indices", {})
    assert got["chosen"] == {"intraday": "", "eod": "Nifty IT"} and len(got["indices"]) >= 70
    assert A.get("/api/ps/scan", {"kind": "eod"})["index"] == "Nifty IT"
    assert A.get("/api/ps/scan", {"kind": "intraday"})["index"] == ""


def test_run_now_fetches_only_what_is_missing_then_scans(home, monkeypatch):
    calls = []
    monkeypatch.setattr(D, "universe", lambda refresh=False: {"fno": ["AAA"], "cash": ["AAA"]})
    monkeypatch.setattr(D, "bootstrap", lambda u, log=print, label="": calls.append(("boot", u["cash"])))
    monkeypatch.setattr(D, "refresh_eod", lambda u, log=print: calls.append(("eod", u["cash"])))
    monkeypatch.setattr(SC, "scan", lambda kind, **k: calls.append(("scan", k["index"], k["members"])) or {})
    SC.run_index("eod", "Nifty 50", log=lambda m: None)
    assert calls == [("boot", ["AAA", "BBB"]), ("eod", ["AAA", "BBB"]), ("scan", "Nifty 50", ["AAA", "BBB"])]
    calls.clear()
    SC._index_scan("eod", "Nifty 50", lambda m: None, True, fresh=["AAA"])
    assert calls[1] == ("eod", ["BBB"])
