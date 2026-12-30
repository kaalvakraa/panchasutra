"""The Sector Map over 1 to 60 months, and the mouse wheel over the pages."""
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import app
from sx import live as SL
from sx import periods as PD
from sx import universe as U

ROOT = Path(__file__).parent.parent
END = pd.Timestamp("2026-12-30")


def line(first, last, years=5.1, end=END):
    i = pd.bdate_range(end=end, start=end - pd.Timedelta(days=int(years * 365.25)))
    return pd.Series(np.linspace(first, last, len(i)), index=i)


@pytest.fixture
def world(monkeypatch):
    sec = next(x for x in U.SECTORS if x["name"] == "Metal")
    own = {"AAA": line(100, 300), "BBB": line(100, 200), "CCC": line(100, 150), "NEW": line(50, 60, years=.5)}
    monkeypatch.setattr(PD, "closes", own.get)
    monkeypatch.setattr(PD, "IDX", {"day": None, "s": {"NIFTY 50": line(10000, 20000), sec["index"]: line(1000, 4000)}})
    monkeypatch.setitem(U.U, "list", {s: {} for s in own})
    monkeypatch.setitem(U.U, "cls", {s: {"sector": sec["sector"][0], "industry": "X", "mcap": 1} for s in own})
    monkeypatch.setitem(U.U, "hist", {s: pd.DataFrame({"close": c[-250:], "high": c[-250:], "volume": 1.0}) for s, c in own.items()})
    monkeypatch.setitem(SL.S, "stocks", {s: {"ltp": float(c.iloc[-1]), "pct": 1.0} for s, c in own.items()})
    monkeypatch.setitem(SL.S, "indices", {sec["index"]: {"last": 4000, "pct": -0.63}, "NIFTY 50": {"last": 20000, "pct": 0.2}})
    monkeypatch.setitem(SL.S, "members", {})
    monkeypatch.setattr(app.N, "sector", lambda *a, **k: [])
    monkeypatch.setattr(app.N, "stock", lambda *a, **k: [])
    monkeypatch.setattr(U, "quote", lambda s: {})
    monkeypatch.setattr(app, "_C", {})
    return own


def test_only_1_to_60_months_are_known():
    assert [PD.months(x) for x in ("m1", "m60", "m61", "m0", "m01", "today", "", None, "m1x")] == [1, 60, None, None, None, None, None, None, None]
    assert PD.known("today") and PD.known("w1") and PD.known("m37") and not PD.known("y5")


def test_the_view_inside_a_sector_changes_with_the_period(world):
    """The client's report: Metal showed -0.63% for Today and for 3 months alike."""
    seen = {}
    for rng in ("today", "m3", "m12", "m60"):
        v = app.sector_view("Metal", rng)
        seen[rng] = (v["v"], v["middle"], v["groups"][0]["mid"], v["groups"][0]["stocks"][0]["v"], v["chart"] and len(v["chart"]["dates"]))
    assert seen["today"][0] == -0.63 and seen["today"][1] == 1.0
    for i in range(4):
        assert len({s[i] for s in seen.values()}) == 4, seen


def test_a_period_begins_on_the_last_close_before_it(world):
    c = world["AAA"]
    base = c[c.index <= END - pd.DateOffset(months=24)].iloc[-1]
    v = app.sector_view("Metal", "m24")
    row = {r["sym"]: r["v"] for g in v["groups"] for r in g["stocks"]}
    assert row["AAA"] == pytest.approx((c.iloc[-1] / base - 1) * 100, abs=.01)
    assert row["NEW"] is None and v["n"] == 4                       # listed half a year ago: shown, not counted
    assert (v["from"], v["to"]) == ("2024-12-30", "2026-12-30") and v["by_stocks"].count("Metal") == 0
    assert v["chart"]["a"][0] == 100 and len(v["chart"]["dates"]) == 260


def test_a_sector_without_index_prices_is_measured_by_its_stocks(world):
    del PD.IDX["s"]["NIFTY METAL"]
    v, h = app.sector_view("Metal", "m24"), app.horizon("m24")
    assert v["v"] == v["middle"] and "Metal" in v["by_stocks"] and "Metal" in h["by_stocks"]
    assert next(s for s in h["sectors"] if s["name"] == "Metal")["v"] == v["v"] and h["chart"]["dates"][0] == "2024-12-30"


def test_a_stock_opened_over_years(world):
    d = app.stock_view("AAA", "m36")
    assert d["against"][-1]["label"] == "36 months" and d["lines"]["m3"]["stock"] == d["against"][-1]["stock"] > 30
    assert len(d["lines"]["stock"]) == 260 and app.stock_view("NEW", "m36")["lines"] is None
    assert app.stock_view("AAA")["lines"]["m3"]["stock"] < 10


def test_old_prices_from_before_a_split_and_a_demerger():
    c = line(100, 200)
    half = c.copy(); half.iloc[:300] *= 4
    assert PD.whole(half).iloc[0] == pytest.approx(100, rel=.03)     # a split Yahoo carried only part of the way back
    gone = c.copy(); gone.iloc[600:] *= .35
    assert len(PD.whole(gone)) == len(c) - 600                       # a demerger: nothing before it can be compared
    crash = c.copy(); crash.iloc[600:] *= .70
    assert PD.whole(crash).equals(crash)                             # a real fall stays


def test_the_page_offers_every_period_in_a_list():
    s = (ROOT / "web/sector.html").read_text(encoding="utf-8")
    assert '<select id="ranges"' in s and "i <= 60" in s and "INDEX · TODAY" not in s
    assert "&range=${ST.range}" in s


def test_the_wheel_goes_through_the_browsers_own_input():
    """SendMouseInput dropped every turn away from the page's corner; tests need a real window (integration_test/wheel_test.dart)."""
    s = (ROOT / "flutter_app/packages/webview_windows/windows/webview.cc").read_text(encoding="utf-8")
    body = s[s.index("void Webview::SetScrollDelta("):]
    assert "Input.dispatchMouseEvent" in re.split(r"\n}\n", body)[0]
