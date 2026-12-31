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


NOTES = r"""
const fs = require("fs"), src = fs.readFileSync(process.argv[1], "utf8");
const el = {}, $ = id => el[id] = el[id] || {value: "", textContent: "", className: "", innerHTML: "", disabled: false, on: {}, focus() {}, addEventListener(t, f) { this.on[t] = f; }};
const document = {querySelectorAll: () => []}, MTF = "1d", esc = x => x, SQ = new URLSearchParams();
const plan = (entry, targets, note) => ({side: "buy", entry, stop: 9, targets: targets.map(price => ({price, percent: 50})), own_shares: false, note, complete: true, updated: "2026-12-01T10:00:00+05:30"});
const sent = [], kept = {B: {eod: plan(10, [12, 14], "note of B"), intraday: plan(11, [13], "today")}}, left = {};
const jget = async u => ({calls: kept[decodeURIComponent(u.split("symbol=")[1])] || {}});
const jpost = async (path, body, last) => { sent.push([body.symbol, body.kind, body.note, body.entry, body.targets.map(t => t.price), !!last]); return {ok: true, call: {...body, complete: true}}; };
const addEventListener = (t, f) => { left[t] = f; }, KC = {ready: false}, CV = x => x;
let MSYM = "A", DRAWN = null, TR = null;
const cut = (a, b) => src.slice(src.indexOf(a), src.indexOf(b, src.indexOf(a)));
eval(cut("const num = ", "const money") + "const tfDaily = tf => /^\\d+(d|wk|mo)$/.test(tf);" + cut("let PLAN = ", '$("pfill").onclick') + ";(" + async function () {
  const wait = ms => new Promise(r => setTimeout(r, ms)), type = (id, v) => { $(id).value = v; $(id).on.input(); };
  await planLoad();
  type("pnote", "an idea about A"); type("pbuy", "1,235.50");
  MSYM = "B"; await planLoad(); await wait(900);              // another stock before the pause is over
  const shown = $("pnote").value;
  type("pnote", "about B"); left.pagehide(); await wait(900); // the window closes before the pause is over
  const click = data => $("ptgts").on.click({target: {closest: () => ({dataset: data})}}), box = (t, k, v) => $("ptgts").on.input({target: {dataset: {t, k}, value: v}});
  click({add: "1"}); box(2, "price", "1,600"); await wait(900); // a third target
  const kind = v => { $("pkind").value = v; $("pkind").on.input(); };
  kind("intraday"); const other = [$("pnote").value, $("pbuy").value, PLAN.tg.map(t => t.price)];
  type("pbuy", "11.5"); kind("eod"); const back = PLAN.tg.map(t => t.price); kind("intraday"); const kept2 = $("pbuy").value; await wait(900);
  console.log(JSON.stringify({sent, shown, other, back, kept2}));
} + ")()");
"""


@pytest.mark.skipif(NODE is None, reason="needs Node to run the chart's own code")
def test_a_note_is_kept_for_the_stock_it_was_typed_on():
    r = node(NOTES, WEB / "stockwin.js")
    assert r["sent"][:2] == [["A", "eod", "an idea about A", 1235.5, [None], False], ["B", "eod", "about B", 10, [12, 14], True]]      # once each, B's own never overwritten
    assert r["shown"] == "note of B"
    assert r["sent"][2] == ["B", "eod", "about B", 10, [12, 14, 1600], False]                # any number of targets
    assert r["other"] == ["today", 11, ["13"]] and r["back"] == ["12", "14", "1600"] and r["kept2"] in (11.5, "11.5")      # each kind keeps its own
    assert r["sent"][3:] == [["B", "intraday", "today", 11.5, [13], False]]


def test_only_the_chart_asked_for_last_is_drawn():
    for page, fn in (("stock.html", "loadChart"),):
        s = (WEB / page).read_text(encoding="utf-8")
        body = s[s.index(f"async function {fn}()"):]
        body = body[:body.index("\n}\n")]
        assert body.index("++LSEQ") < body.index("await fetch") < body.index("seq !== LSEQ") < body.index("MD = d;"), page
        assert "MD = null" in body, page                                       # an error leaves no other stock's candles on show


EARLY = r"""
const fs = require("fs"), src = fs.readFileSync(process.argv[1], "utf8");
const el = {}, $ = id => el[id] = el[id] || {value: "", textContent: "", className: "", innerHTML: "", disabled: false, on: {}, focus() {}, addEventListener(t, f) { this.on[t] = f; }};
const document = {querySelectorAll: () => []}, MTF = "1d", esc = x => x, SQ = new URLSearchParams();
const sent = [], said = [], loaded = []; let up = false, drew = null;
const jget = async u => { if (!up) throw 1; return u.includes("drawings") ? {items: ["saved"]} : {calls: {eod: {side: "buy", note: "the saved note", targets: []}}}; };
const jpost = async (path, body) => { sent.push(path); return {ok: true}; };
const addEventListener = () => {}, CV = x => x, toolbar = () => {}, toast = t => said.push(t), HIDDEN = false;
const KC = {ready: false, onDraw: f => { drew = f; }, drawLoad: i => loaded.push(...i)}, setTimeout = (f, ms) => globalThis.setTimeout(f, ms / 20);
let MSYM = "A", TR = null, DSAVE = 0, DRAWN = null, DRAWN_OK = null;
const cut = (a, b) => src.slice(src.indexOf(a), src.indexOf(b, src.indexOf(a)));
eval(cut("const num = ", "const money") + "const tfDaily = tf => /^\\d+(d|wk|mo)$/.test(tf);" + cut("KC.onDraw(", "const candlesForRun") + cut("let PLAN = ", '$("pfill").onclick') + ";(" + async function () {
  const wait = ms => new Promise(r => globalThis.setTimeout(r, ms));
  planLoad(); drawingsLoad("A"); await wait(60);
  const shut = $("pnote").disabled; drew(["new"]); await wait(60);
  const early = sent.length;
  up = true; await wait(400);
  drew(["saved", "new"]); await wait(60);
  console.log(JSON.stringify({shut, early, said: said.length, loaded, open: !$("pnote").disabled, note: $("pnote").value, sent}));
} + ")()");
"""


@pytest.mark.skipif(NODE is None, reason="needs Node to run the chart's own code")
def test_saved_notes_and_drawings_are_never_replaced_before_they_were_read():
    r = node(EARLY, WEB / "stockwin.js")
    assert r["shut"] and r["early"] == 0 and r["said"] == 1                        # the engine did not answer yet: nothing is written
    assert r["open"] and r["note"] == "the saved note" and r["loaded"] == ["saved"]     # asked again until it did
    assert r["sent"] == ["/api/ps/chart/drawings"]


LIVE = r"""
const fs = require("fs"), src = fs.readFileSync(process.argv[1], "utf8").replace(/\r/g, ""), at = src.indexOf("async function liveCandle"), frames = src.slice(src.indexOf("const TFB = "), src.indexOf("function tfButtons")), code = frames + src.slice(at, src.indexOf("\n}\n", at) + 2);
let drawn = 0; const window = {}, KC = {update() { drawn++; }}; let MD, MSYM = "A", MTF, shown = [];
const price = p => shown.push(p), t = s => Date.parse(s + "+05:30") / 1000, ist = s => new Date((s + 19800) * 1000).toISOString().slice(0, 16);
eval(code + ";(" + async function () {
  const run = async (tf, first, ticks) => {
    MTF = tf; MD = {sym: "A", tf, candles: [{time: t(first), open: 10, high: 11, low: 9, close: 10}]};
    for (const [when, ltp] of ticks) await liveCandle({ltp, time: t(when), prev: 10});
    return MD.candles.map(c => [ist(c.time), c.open, c.high, c.close]);
  };
  const out = {
    five: await run("5m", "2026-12-28T15:20", [["2026-12-28T15:29:59", 12], ["2026-12-28T15:30:05", 13], ["2026-12-28T16:00:00", 14], ["2026-12-29T09:07:00", 15], ["2026-12-29T09:15:01", 16]]),
    late: await run("5m", "2026-12-28T12:00", [["2026-12-28T11:45:00", 99]]),
    day: await run("1d", "2026-12-28T09:15", [["2026-12-28T15:31:00", 12], ["2026-12-29T09:05:00", 15], ["2026-12-29T09:15:02", 16]]),
    week: await run("1wk", "2026-12-28T00:00", [["2027-01-01T15:00:00", 12], ["2027-01-04T09:16:00", 13]]),
    month: await run("1mo", "2026-12-01T00:00", [["2026-12-31T15:00:00", 12], ["2027-01-01T09:16:00", 13]])};
  drawn = 0; await run("5m", "2026-12-28T12:00", [["2026-12-28T12:01:00", 10.5], ["2026-12-28T12:01:01", 10.5], ["2026-12-28T12:01:02", 10.5], ["2026-12-28T12:01:03", 10.6]]); out.drawn = drawn;
  MSYM = "B"; MD = {sym: "A", tf: "1mo", candles: [{time: 0, open: 1, high: 1, low: 1, close: 1}]}; shown = [];       // B is still loading
  await liveCandle({ltp: 500, time: t("2026-12-28T12:00"), prev: 10}); out.other = [MD.candles.length, MD.candles[0].close, shown.length];
  console.log(JSON.stringify(out));
} + ")()");
"""


@pytest.mark.skipif(NODE is None, reason="needs Node to run the chart's own code")
def test_live_prices_make_candles_of_the_session_only_and_of_their_own_chart():
    r = node(LIVE, WEB / "stock.html")
    assert r["five"] == [["2026-12-28T15:20", 10, 11, 10], ["2026-12-28T15:25", 12, 12, 12], ["2026-12-29T09:15", 16, 16, 16]]       # none at 15:30, 16:00 or 09:05
    assert r["late"] == [["2026-12-28T12:00", 10, 11, 10]]                         # a price 15 minutes late does not change the newer candle
    assert r["day"] == [["2026-12-28T09:15", 10, 12, 12], ["2026-12-29T09:15", 16, 16, 16]]           # opens at the open, not at a pre-open price
    assert r["week"] == [["2026-12-28T00:00", 10, 12, 12], ["2027-01-04T00:00", 13, 13, 13]]
    assert r["month"] == [["2026-12-01T00:00", 10, 12, 12], ["2027-01-01T00:00", 13, 13, 13]]
    assert r["other"] == [1, 1, 0]
    assert r["drawn"] == 2                                                         # the same price again draws nothing (a closed market, every second)


OLD = r"""
const fs = require("fs"), src = fs.readFileSync(process.argv[1], "utf8").replace(/\r/g, ""), cut = (a, b) => src.slice(src.indexOf(a), src.indexOf(b, src.indexOf(a)));
const window = {}, PINE = {on: new Set()}, said = [], srcTag = s => said.push(s.label), MSYM = "A"; let up = true, now = 1e12;
const Date0 = Date; Date = class extends Date0 { static now() { return now; } };
const jget = async () => { if (!up) throw 1; return {ltp: 10, tag: "live", label: "Live"}; };
let liveCandle = async () => {}, MD = {candles: [1], source: {tag: "live", label: "at first", broker: "x", every: 1, history: "X"}};
eval(cut("let QOK", "// background colours") + ";(" + async function () {
  await liveCandle(); up = false; now += 4000; await liveCandle(); const soon = said.length;
  now += 8000; await liveCandle(); now += 1000; await liveCandle(); const lost = said.slice(soon);
  up = true; await liveCandle();
  console.log(JSON.stringify({soon, lost, back: said.at(-1)}));
} + ")()");
"""


@pytest.mark.skipif(NODE is None, reason="needs Node to run the chart's own code")
def test_a_price_is_not_called_live_once_the_engine_stopped_answering():
    r = node(OLD, WEB / "stockwin.js")
    assert r["soon"] == 1                                                          # a missed answer or two is nothing
    assert len(r["lost"]) == 1 and r["lost"][0].startswith("No new price since")
    assert r["back"] == "Live · X"


PEER = r"""
const fs = require("fs"), src = fs.readFileSync(process.argv[1], "utf8").replace(/\r/g, ""), cut = (a, b) => src.slice(src.indexOf(a), src.indexOf(b, src.indexOf(a)));
const sent = [], left = {}, jpost = async (path, body) => { sent.push([path, body.window]); }, addEventListener = (t, f) => { left[t] = f; };
eval(cut("let FIRST", "const _loadChart") + "streamFirst('TCS'); streamFirst('TCS'); streamFirst('INFY'); left.pagehide();");
console.log(JSON.stringify(sent));
"""


@pytest.mark.skipif(NODE is None, reason="needs Node to run the chart's own code")
def test_the_stock_on_the_chart_is_the_one_streamed_first():
    way = "/api/ps/live/focus"
    assert node(PEER, WEB / "stockwin.js") == [[way, "TCS"], [way, "INFY"], [way, None]]          # a peer too, and none once it is closed
    s = (WEB / "stockwin.js").read_text(encoding="utf-8")
    assert "streamFirst(MSYM)" in s[s.index("loadChart = async function"):s.index("function feedAgain")]
    assert 'MSYM === FIRST ? SQ.get("sub")' in s                                 # "From NR7" is not said of a peer


OVER = r"""
const fs = require("fs"), src = fs.readFileSync(process.argv[1], "utf8").replace(/\r/g, ""), at = src.indexOf("window.__psChart = function"), code = src.slice(at, src.indexOf("\n})();", at));
const on = {}, told = [], inside = [], location = {origin: "o"}; let there = null, covered = false, loaded = false;
const addEventListener = (t, f) => { on[t] = f; }, removeEventListener = t => { delete on[t]; }, check = () => {}, Event = function (t) { this.type = t; };
const window = {dispatchEvent: e => told.push(e.type)}, view = {KeyboardEvent: function (t, d) { this.key = d.key; }};
const page = {getElementById: () => ({}), body: {dispatchEvent: e => inside.push(e.key)}, defaultView: view};
const frame = {focus() {}, get contentDocument() { return loaded ? page : null; }}, button = {remove() {}};
const document = {documentElement: {style: {}}, body: {appendChild: w => { there = w; }}, getElementById: () => there, createElement: () => ({style: {}, remove() { there = null; }, querySelector: s => s === "iframe" ? frame : button})};
eval(code);
const press = () => on.keydown({key: "Escape"}), out = {};
window.__psChart("M&M"); out.src = there.innerHTML.match(/src="([^"]*)"/)[1]; press(); out.early = [!!there, covered, inside.length, told.length];
loaded = true; window.__psChart("NIFTY"); press(); out.later = [!!there, covered, inside.length];
on.message({origin: "elsewhere", data: "ps-close"}); out.stranger = !!there; on.message({origin: "o", data: "ps-close"}); out.closed = [!!there, covered, told.length, Object.keys(on).length];
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(NODE is None, reason="needs Node to run the chart's own code")
def test_escape_beside_the_chart_lets_the_chart_ask_about_unsaved_code():
    r = node(OVER, WEB / "polish.js")
    assert r["src"] == "/stock.html?sym=M%26M&tf=1d"
    assert r["early"] == [False, False, 0, 1]                                      # not loaded yet: closed at once
    assert r["later"] == [True, True, 1]                                           # loaded: the chart gets the key and decides
    assert r["stranger"] and r["closed"] == [False, False, 2, 0]
    assert 'addEventListener("ps-chart-closed"' in (WEB / "lab.html").read_text(encoding="utf-8")           # however it was closed


SAVE = r"""
const fs = require("fs"), src = fs.readFileSync(process.argv[1], "utf8").replace(/\r/g, ""), cut = (a, b) => src.slice(src.indexOf(a), src.indexOf(b, src.indexOf(a)));
const el = {}, $ = id => el[id] = el[id] || {value: "", textContent: "", className: "", innerHTML: "", disabled: false, style: {}, dataset: {}, focus() {}, addEventListener() {}};
const window = {}, PINE = {list: [], on: new Set()}, esc = x => x, LAY = {trades: true}, bar = () => {}, builtinShow = () => {}, pineSaveOn = () => {}, pineRefresh = () => {}, toast = () => {}, sent = [];
const pineList = async () => { PINE.list = [{id: 7, name: sent[0].name, code: sent[0].code}]; };
const jpost = async (path, body) => { sent.push(body); await new Promise(r => setTimeout(r, 30)); return {ok: true, id: 7}; };
let MSYM = "A";
eval(cut("let PINE_WAS", 'const pineDirty') + cut("const pineDirty", "async function pineLeave") + cut("function pineOpen", '$("pclose")') + cut("function pmsg", '$("prun")') + cut('$("psave").onclick', '$("pdel").onclick').replace(/^/, "") + ";(" + async function () {
  const out = {}, wait = ms => new Promise(r => setTimeout(r, ms));
  pineOpen(null); $("pcode").value = "one"; let p = $("psave").onclick(); out.shut = $("psave").disabled; $("pcode").value += " two"; await p;
  out.typed = [$("pcode").value, $("pcode").dataset.id, pineDirty()];
  sent.length = 0; $("pcode").value = "three"; p = $("psave").onclick(); await p; out.plain = [$("pcode").value, sent[0].id, pineDirty()];
  p = $("psave").onclick(); pineClose(); await p; out.closed = $("pined").style.display;
  console.log(JSON.stringify(out));
} + ")()");
"""


@pytest.mark.skipif(NODE is None, reason="needs Node to run the chart's own code")
def test_what_is_typed_while_a_script_is_being_saved_stays():
    r = node("let PINE_OPEN = false;" + SAVE, WEB / "stockwin.js")
    assert r["shut"]                                                               # a second press cannot save a new script twice
    assert r["typed"] == ["one two", 7, True]
    assert r["plain"] == ["three", 7, False] and r["closed"] == "none"
