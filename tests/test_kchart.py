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


CASES = [("SMA", {"len": 20}, "ma", "sma_close_20"), ("SMA", {"len": 10, "src": "high"}, "ma", "sma_high_10"), ("EMA", {"len": 21}, "ma", "ema_close_21"), ("WMA", {"len": 15}, "ma", "wma_close_15"),
         ("RSI", {"len": 14}, "rsi", "rsi_14"), ("ATR", {"len": 14}, "atr", "atr_14"), ("DMI", {"len": 14, "smooth": 14}, "adx", "adx_14"), ("DMI", {}, "plus", "pdi_14"),
         ("DMI", {}, "minus", "mdi_14"), ("CCI", {"len": 20}, "cci", "cci_20"), ("MFI", {"len": 14}, "mfi", "mfi_14"), ("WR", {"len": 14}, "wr", "willr_14"), ("ROC", {"len": 12}, "roc", "roc_12"),
         ("STOCH", {}, "k", "stochk_14_3"), ("STOCH", {}, "d", "stochd_14_3_3"), ("BOLL", {}, "up", "bbu_20_2"), ("BOLL", {}, "lo", "bbl_20_2"), ("DC", {"len": 20}, "up", "maxhigh_20"),
         ("DC", {"len": 20}, "lo", "minlow_20"), ("VOL", {"len": 20}, "ma", "volsma_20"), ("MACD", {}, "macd", "macd_12_26"), ("MACD", {}, "signal", "macds_12_26_9"),
         ("MACD", {}, "hist", "macdh_12_26_9"), ("OBV", {}, "obv", "obv"), ("ST", {}, None, "supertrend_10_3")]


@pytest.fixture(scope="module")
def candles(tmp_path_factory):
    d = bars()
    f = tmp_path_factory.mktemp("k") / "b.json"
    f.write_text(json.dumps([{"timestamp": int(t.timestamp() * 1000), **{k: float(r[k]) for k in ("open", "high", "low", "close", "volume")}} for t, r in d.iterrows()]))
    return d, f


@pytest.mark.skipif(NODE is None, reason="needs Node to run the chart's own code")
def test_the_charts_own_indicators_are_the_scans(candles):
    d, f = candles
    got = node("const K=require(process.argv[1]),b=JSON.parse(require('fs').readFileSync(process.argv[2])),c=JSON.parse(process.argv[3]);"
               "console.log(JSON.stringify(c.map(([k,i])=>K.run(k,b,i))))", WEB / "kindicators.js", f, json.dumps([[k, i] for k, i, _, _ in CASES]))
    t = I.build(d, False)
    checked = 0
    for (kind, _, plot, column), r in zip(CASES, got):
        try:
            want = np.asarray(t["obv"] if column == "obv" and "obv" in t else I.param_column(column, t), float)
        except (ValueError, TypeError) as e:
            pytest.fail(f"{column}: {e}")
        ours = r[plot] if plot else [u if u is not None else dn for u, dn in zip(r["up"], r["down"])]
        ours = np.array([np.nan if v is None else v for v in ours], float)
        both = ~np.isnan(ours) & ~np.isnan(want)
        assert both[150:].all(), (kind, plot)
        assert np.max(np.abs(ours - want)[150:] / np.maximum(1, np.abs(want[150:]))) < 1e-4, (kind, plot)
        checked += 1
    assert checked == len(CASES)


@pytest.mark.skipif(NODE is None, reason="needs Node to run the chart's own code")
def test_every_indicator_runs_with_every_choice_and_never_looks_ahead(candles):
    _, f = candles
    out = node("""const K=require(process.argv[1]),b=JSON.parse(require('fs').readFileSync(process.argv[2])),bad=[];let runs=0;
      for(const [k,c] of Object.entries(K.CAT)){
        const tries=[{}];c.inputs.forEach(q=>(q.type==='source'?K.SOURCES:q.type==='select'?q.options:[q.min,q.def,q.type==='int'?7:q.def]).forEach(v=>tries.push({[q.k]:v})));
        for(const i of tries){runs++;
          const all=K.run(k,b,i),part=K.run(k,b.slice(0,300),i);
          for(const p of c.plots){const x=all[p.k],y=part[p.k];if(x===undefined)continue;
            if(x.some(v=>v!==null&&!Number.isFinite(v)))bad.push([k,i,p.k,'not a number']);
            if(k!=='ICHI'&&!(i.off<0))for(let j=0;j<Math.min(300,y.length);j++)if((x[j]??null)!==(y[j]??null)&&Math.abs(x[j]-y[j])>1e-6){bad.push([k,i,p.k,j]);break;}}
        }
        for(const g of [...(c.fills||[])])for(const e of [g.a,g.b])if(!c.plots.some(p=>p.k===e)&&!(c.levels||[]).some(p=>p.k===e))bad.push([k,'fill',e]);
      }console.log(JSON.stringify({bad:bad.slice(0,8),runs,n:Object.keys(K.CAT).length}))""", WEB / "kindicators.js", f)
    assert out["bad"] == [] and out["n"] >= 30 and out["runs"] > 200


@pytest.mark.skipif(NODE is None, reason="needs Node to run the chart's own code")
def test_wrong_settings_fall_back_to_the_usual_ones():
    got = node("const K=require(process.argv[1]);console.log(JSON.stringify([K.inputs('SMA',{len:'x',src:'nosuch',off:9999}),K.inputs('BOLL',{len:-3,mult:2.5,mtype:'EMA'})]))", WEB / "kindicators.js")
    assert got[0] == {"len": 20, "src": "close", "off": 500} and got[1]["len"] == 1 and got[1]["mult"] == 2.5 and got[1]["mtype"] == "EMA"


@pytest.mark.skipif(NODE is None, reason="needs Node to load the library")
def test_every_indicator_and_tool_in_the_menus_exists():
    names = set(node("globalThis.window=globalThis;const k=require(process.argv[1]);console.log(JSON.stringify(k.getSupportedOverlays()))", LIB))
    page = (WEB / "kchart.js").read_text(encoding="utf-8")
    names |= set(re.findall(r'K\.registerOverlay\(\{\s*name: "(\w+)"', page))
    assert set(re.findall(r'"(\w+)"', re.search(r"const TOOLS = \[(.*?)\]", page)[1])) <= names
    from ps import chartprefs as CP
    kinds = node("const K=require(process.argv[1]);console.log(JSON.stringify([Object.keys(K.CAT),K.SOURCES]))", WEB / "kindicators.js")
    assert CP._studies([{"id": f"s{i}", "kind": k} for i, k in enumerate(kinds[0])]) and all(re.fullmatch(r"[A-Z0-9]{2,12}", k) for k in kinds[0])
    assert set(kinds[1]) == set(CP.SOURCES)
    css = (WEB / "polish.css").read_text(encoding="utf-8")
    for name in set(re.findall(r'"(--[\w-]+)"', (WEB / "kindicators.js").read_text(encoding="utf-8"))):
        assert name + ":" in css, name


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
    kinds = re.search(r"const types = \[(.*?)\];", (WEB / "studies.js").read_text(encoding="utf-8"))[1]
    assert set(re.findall(r'\["(\w+)",', kinds)) == set(CP.TYPES)
