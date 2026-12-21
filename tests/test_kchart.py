"""The stock chart on KLineChart: the numbers it draws are the scans' own, the library is the published one, and what it
needs is served and shipped."""
import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from ps import indicators as I
from sm import market as M

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
LIB = WEB / "vendor" / "klinecharts-10.1.1.min.js"
NODE = shutil.which("node")


def bars(n=420, seed=5):
    rng = np.random.default_rng(seed)
    c = 1000 * np.exp(np.cumsum(rng.normal(0.0003, 0.015, n)))
    o = np.r_[1000.0, c[:-1]] * (1 + rng.normal(0, 0.003, n))
    h, l = np.maximum(o, c) * (1 + rng.uniform(0, 0.01, n)), np.minimum(o, c) * (1 - rng.uniform(0, 0.01, n))
    idx = pd.bdate_range("2025-01-01", periods=n).tz_localize(M.IST) + pd.Timedelta(hours=9, minutes=15)
    return pd.DataFrame({"open": o, "high": h, "low": l, "close": c, "volume": rng.integers(1000, 90000, n).astype(float)}, index=idx)


def node(js, *args):
    r = subprocess.run([NODE, "-e", js, *map(str, args)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr[-600:]
    return json.loads(r.stdout)


@pytest.mark.skipif(NODE is None, reason="needs Node to run the chart's own code")
def test_the_charts_own_indicators_are_the_scans(tmp_path):
    d = bars()
    f = tmp_path / "b.json"
    f.write_text(json.dumps([{"timestamp": int(t.timestamp() * 1000), **{k: float(r[k]) for k in ("open", "high", "low", "close", "volume")}} for t, r in d.iterrows()]))
    got = node("const K=require(process.argv[1]),b=JSON.parse(require('fs').readFileSync(process.argv[2]));console.log(JSON.stringify("
               "{macd:K.macd(b,[12,26,9]),atr:K.atr(b,[14]),st:K.supertrend(b,[10,3]),stoch:K.stoch(b,[14,3,3])}))", WEB / "kindicators.js", f)
    t = I.build(d, False)

    def same(ours, theirs, from_=0, tol=1e-6):
        a, b = np.asarray(ours, float)[from_:], np.array([np.nan if v is None else v for v in theirs], float)[from_:]
        assert np.array_equal(np.isnan(a), np.isnan(b))
        assert np.nanmax(np.abs(a - b)) <= tol
    col = lambda name: np.asarray(I.param_column(name, t), float)
    get = lambda rows, k: [r.get(k) for r in rows]
    same(t["macd"], get(got["macd"], "macd"), 150, 0.01)                # the first bars differ only in how the average starts
    same(t["macds"], get(got["macd"], "signal"), 150, 0.01)
    assert got["macd"][-1]["hist"] == pytest.approx(got["macd"][-1]["macd"] - got["macd"][-1]["signal"])      # not doubled
    same(col("atr_14"), get(got["atr"], "atr"), 150, 0.01)
    same(col("supertrend_10_3"), [r.get("up", r.get("down")) for r in got["st"]], 150, 0.05)
    same(col("stochk_14_3"), get(got["stoch"], "k"), 30)
    same(col("stochd_14_3_3"), get(got["stoch"], "d"), 30)


@pytest.mark.skipif(NODE is None, reason="needs Node to load the library")
def test_every_indicator_and_tool_in_the_menus_exists():
    names = set(node("globalThis.window=globalThis;const k=require(process.argv[1]);console.log(JSON.stringify(k.getSupportedIndicators().concat(k.getSupportedOverlays())))", LIB))
    page = (WEB / "kchart.js").read_text(encoding="utf-8")
    names |= set(re.findall(r'K\.register(?:Indicator|Overlay)\(\{\s*name: "(\w+)"', page))
    listed = set(re.findall(r'\["([A-Z]+)", "[^"]+", (?:true|false), \[', page))
    tools = set(re.findall(r'"(\w+)"', re.search(r"const TOOLS = \[(.*?)\]", page)[1]))
    assert len(listed) == 15 and listed <= names and tools <= names


def test_the_library_is_the_published_file_with_its_licence():
    """Its RSI, EMA, ADX and DI were compared with the scans on real prices for this very file: another version needs that again."""
    assert hashlib.sha256(LIB.read_bytes()).hexdigest() == "18fc369aa3ba17a9e190559e12c2c8b60270087817d3b06df78fd7dc77977ad3"
    assert "Apache License" in (WEB / "vendor" / "klinecharts-LICENSE.txt").read_text(encoding="utf-8")
    notice = (WEB / "vendor" / "klinecharts-NOTICE.txt").read_text(encoding="utf-8")
    assert "KLineChart" in notice and "lihu" in notice
    for f in ("THIRD_PARTY_NOTICES.txt", "packaging/third_party_notices.py"):
        assert "KLineChart" in (ROOT / f).read_text(encoding="utf-8"), f


def test_the_stock_window_needs_no_chart_library_from_the_internet():
    page = (WEB / "stock.html").read_text(encoding="utf-8")
    assert "unpkg.com" not in page and "LightweightCharts" not in page + (WEB / "stockwin.js").read_text(encoding="utf-8")
    for src in re.findall(r'<script src="/([^"]+)"', page):
        assert (WEB / src).exists(), src


def test_the_tools_and_candle_kinds_the_page_offers_can_be_saved():
    from ps import chartprefs as CP
    page = (WEB / "kchart.js").read_text(encoding="utf-8")
    assert set(re.findall(r'"(\w+)"', re.search(r"const TOOLS = \[(.*?)\]", page)[1])) == set(CP.TOOLS)
    kinds = re.search(r"const types = \[(.*?)\];", (WEB / "stockwin.js").read_text(encoding="utf-8"))[1]
    assert set(re.findall(r'\["(\w+)",', kinds)) == set(CP.TYPES)
