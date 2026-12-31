"""The "All NSE stocks" list: every share of NSE's cash market; the prices of those outside the app's own list come when a
screener asks for them."""
import os
import time

import pytest

from lab import bars as B
from ps import data as D
from ps import userfilters as UF

U = {"fno": ["A"], "cash": ["A", "B"], "all": ["A", "B", "C", "D"]}


def test_chartinks_cash_is_every_nse_share():
    assert D.members(U, "nse_all") == ["A", "B", "C", "D"] and D.members(U, "nse_cash") == ["A", "B"] and D.members(U, "fno_stocks") == ["A"]
    assert D.members({"fno": ["A"], "cash": ["A", "B"]}, "nse_all") == ["A", "B"]          # a list kept by an older version
    assert UF.from_chartink("( {cash} ( latest close > 1 ) )", "x")["universe"] == "nse_all"
    assert UF.from_chartink("( {fno} ( latest close > 1 ) )", "x")["universe"] == "fno_stocks"
    assert [u["key"] for u in UF.catalog()["universes"]] == ["fno_stocks", "nse_cash", "nse_all"]


def test_only_stocks_outside_the_own_list_are_downloaded_and_only_what_is_missing_or_old(tmp_path, monkeypatch):
    monkeypatch.setattr(B, "ROOT", tmp_path)
    for k in ("1d", "60m", "5m"):
        (tmp_path / k).mkdir()
    (tmp_path / "60m" / "C.pkl").write_bytes(b"x")                                    # C: hourly is fresh
    (tmp_path / "60m" / "D.pkl").write_bytes(b"x")
    old = time.time() - 3 * 3600
    os.utime(tmp_path / "60m" / "D.pkl", (old, old))                                  # D: hourly is old
    got = dict(D.extras_wanted(U, U["all"], {"h1", "d"}))
    assert "A" not in got and "B" not in got
    assert got["C"] == [("1d", "5y")] and sorted(got["D"]) == [("1d", "5y"), ("60m", "5d")]
    assert D.extras_wanted(U, U["all"], {"m5"})[0][1] == [("5m", "1mo")]


def test_fetching_the_extras_asks_for_each_stock_once_and_one_run_at_a_time(monkeypatch):
    asked = []
    monkeypatch.setattr(D, "fetch_many", lambda syms, jobs, **k: asked.append((sorted(syms), list(jobs))))
    todo = [("C", [("1d", "5y")]), ("D", [("1d", "5y")]), ("E", [("60m", "5d")])]
    assert D.fetch_extras(todo, log=lambda m: None) == 3
    assert (["C", "D"], [("1d", "5y")]) in asked and (["E"], [("60m", "5d")]) in asked
    D._EXTRA["running"] = True
    try:
        assert D.fetch_extras(todo) == 0
    finally:
        D._EXTRA["running"] = False
