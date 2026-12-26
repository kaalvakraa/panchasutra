// Panchasutra's stock window, on top of Market Lab's chart (stock.html): your Pine Script indicators in a menu next
// to the layers, the AI intraday suggestion in the trade menu, your trade plan and notes, and Export PDF.
// It wraps the chart's own functions (loadChart, bar, over, tload, tsel, tpanel, tmarks) rather than changing them.
"use strict";
const SQ = new URLSearchParams(location.search);
const HOST = window.chrome && window.chrome.webview ? window.chrome.webview : null;
const jget = path => fetch(path).then(r => r.json());
const jpost = (path, body, last) => fetch(path, {method: "POST", keepalive: !!last, headers: {"Content-Type": "application/json", "X-Requested-With": "marketlab"},
  body: JSON.stringify(body || {})}).then(r => r.json());
const num = v => { v = String(v ?? "").replace(/[₹,\s]/g, ""); return v === "" || !isFinite(+v) ? null : +v; };      // 1,235.50 is a price too
const money = v => v == null ? "–" : "₹" + Number(v).toLocaleString("en-IN", {minimumFractionDigits: 2, maximumFractionDigits: 2});

// ---------------------------------------------------------------------------------------------- the window itself
closeChart = function () {
  clearInterval(MQ);
  keepNow();
  if (window.parent !== window) window.parent.postMessage("ps-close", location.origin);        // opened over a Market Lab page
  else if (HOST) HOST.postMessage({type: "close"});
  else if (history.length > 1) history.back();
  else window.close();
};
$("mx").onclick = closeChart;
$("modal").onclick = null;
let PINE_OPEN = false, FEEDT = 0;
addEventListener("keydown", e => {             // Escape closes the editor first, and never the window while you type
  if (e.key !== "Escape" || document.querySelector(".psask")) return;         // a question answers to Escape itself
  if (SET) { e.stopImmediatePropagation(); return setClose(false); }
  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test((e.target && e.target.tagName) || "");
  if (KC.drawing()) { e.stopImmediatePropagation(); KC.stop(); toolbar(); return; }
  if (MENU_OPEN || IND_OPEN || NOTE_OPEN) { e.stopImmediatePropagation(); pineMenu(false); indMenu(false); noteBox(false); return; }
  if (PINE_OPEN || typing) { e.stopImmediatePropagation(); if (PINE_OPEN) pineLeave(pineClose); }
}, true);

const _loadChart = loadChart;
loadChart = async function () {
  planLoad();
  clearTimeout(FEEDT);
  const asked = MSYM + MTF, ok = await _loadChart();
  if (!ok) {                                    // no candles, or another chart was asked for meanwhile
    if (!MD && asked === MSYM + MTF) FEEDT = setTimeout(() => { if (!MD && asked === MSYM + MTF) loadChart(); }, 20000);      // no connection: again by itself
    return;
  }
  $("msub").textContent = SQ.get("sub") || "";
  const ch = MD.prev ? MD.ltp / MD.prev - 1 : 0;
  $("mbox").style.borderLeftColor = ch >= 0 ? "var(--up)" : "var(--down)";
  document.title = `${MSYM} · Panchasutra`;
  // where the candles come from and how fresh they are; the last candle moves every second on a broker's ticks,
  // every 30 seconds on Yahoo (whose prices are about 15 minutes late anyway)
  const src = MD.source || {tag: "delayed", label: "Delayed · Yahoo · ~15 min", every: 30};
  let tagEl = $("psrc");
  if (!tagEl) { tagEl = document.createElement("div"); tagEl.id = "psrc"; tagEl.style.cssText = "font-size:12px;margin-top:2px"; $("mprice").after(tagEl); }
  srcTag(src);
  clearInterval(MQ); MQ = setInterval(liveCandle, Math.max(1, src.every || 30) * 1000);
  feedAgain(src);
  planLines();
  pineRefresh();
  indApply();
  if (DRAWN_FOR !== MSYM) { DRAWN_FOR = MSYM; drawingsLoad(MSYM); }
};

// The engine had to answer with less than the broker can give (Yahoo's candles while the broker connects or its request
// limit is full): ask again, and change over in place. The zoom, the drawings and the open boxes stay as they are.
function feedAgain(src) {
  clearTimeout(FEEDT);
  if (!src || !src.retry) return;
  const sym = MSYM, tf = MTF, seq = LSEQ, same = () => sym === MSYM && tf === MTF && seq === LSEQ && MD;
  FEEDT = setTimeout(async () => {
    if (!same()) return;
    if (__psIsHidden() || KC.drawing()) return feedAgain(src);
    let d = null; try { d = await jget(`/api/sm/chart?sym=${encodeURIComponent(sym)}&tf=${tf}`); } catch (e) {}
    if (!same()) return;
    if (!d || d.error || !d.candles || !d.candles.length || KC.drawing()) return feedAgain(src);
    const {realFrom, realTo} = KC.range(), by = d.candles.length - MD.candles.length, now = d.source || src;
    MD = d;
    KC.load(sym, tf, d.candles); KC.view(realFrom + by, realTo + by);
    price(d.ltp, d.prev); layers(); levels(); srcTag(now); planLines(); pineRefresh(); indApply();
    clearInterval(MQ); MQ = setInterval(liveCandle, Math.max(1, now.every || 30) * 1000);
    if (now.broker) tload();                     // the AI's reading and the setups on the live candles
    feedAgain(now);
  }, src.retry * 1000);
}

// ---------------------------------------------------------------------------------------------- what every chart shows
// The layers and indicators that are on, kept by the engine: the same for every stock, and there again next time.
let PREFS = {layers: [], pine: [], studies: [], defaults: {}, pine_set: {}, type: "candle_solid"};
const prefSave = part => { Object.assign(PREFS, part); return jpost("/api/ps/chart/prefs", part).catch(() => {}); };
async function prefLoad() {
  try { PREFS = await jget("/api/ps/chart/prefs"); } catch (e) {}
  if (!PREFS.saved) {                        // indicators switched on in an earlier version were remembered by the browser only
    try { PREFS.pine = (JSON.parse(localStorage.getItem("ps-pine-on") || "[]") || []).map(Number).filter(Number.isInteger); } catch (e) {}
  }
  (PREFS.layers || []).forEach(k => { LAY[k] = true; });
  (PREFS.pine || []).forEach(id => PINE.on.add(id));
  PREFS.studies = PREFS.studies || [];
  KC.setType(PREFS.type || "candle_solid");
}
$("mlay").addEventListener("click", e => {
  const k = e.target.dataset.l; if (!k) return;                    // the page has already switched the layer
  const on = new Set(PREFS.layers || []); if (LAY[k]) on.add(k); else on.delete(k);
  prefSave({layers: [...on]});
});

// The strip of today's events under the chart follows the layers too: with none on, there is none.
const EVENT_LAYER = [[/order block/i, "ob"], [/FVG|fair value/i, "fvg"], [/BOS|CHoCH/i, "structure"], [/swept|PDH|PDL|opening range/i, "liquidity"], [/VWAP/i, "vwap"]];
const _layers = layers;
layers = function () { _layers(); eventStrip(); };
const _levels = levels;
levels = function () { _levels(); eventStrip(); };
function eventStrip() {
  const el = $("mev"), all = (MD && MD.read && MD.read.events) || [];
  const show = all.filter(e => { const m = EVENT_LAYER.find(([re]) => re.test(e.text)); return m ? LAY[m[1]] : Object.values(LAY).some(Boolean); });
  el.style.display = show.length ? "" : "none";
  el.innerHTML = '<span style="border:none;padding-left:0" class="muted">TODAY</span>' + show.map(e => `<span>${e.time} ${esc(e.text)}</span>`).join("");
}

// ---------------------------------------------------------------------------------------------- the Pine menu
const PINE = {list: [], on: new Set(), res: {}, drawn: 0, seq: 0, lastN: 0};
const pineSaveOn = () => prefSave({pine: [...PINE.on]});

async function pineList() {
  let got = null;
  try { got = (await jget("/api/ps/pine")).scripts; } catch (e) {}
  if (got) {                                                        // when the engine did not answer, forget nothing
    PINE.list = got; PINE.ready = true;
    [...PINE.on].forEach(id => { if (!PINE.list.some(s => s.id === id)) PINE.on.delete(id); });
  }
  bar(); pineMenu();
}
const _bar = bar;
bar = function () {
  _bar();
  const n = PINE.on.size, names = PINE.list.filter(s => PINE.on.has(s.id)).map(s => s.name).join(", ");
  $("mlay").insertAdjacentHTML("beforeend", ` <button data-pinemenu="1" class="${n ? "on" : ""}" aria-haspopup="menu" aria-expanded="${MENU_OPEN}" title="${n ? "On: " + esc(names) : "Your own Pine Script indicators"}">ƒ Pine${n ? ` (${n})` : ""} ▾</button>`);
};
let MENU_OPEN = false, IND_OPEN = false, NOTE_OPEN = false;
function place(el, b) {                                              // a menu under its button, inside the window
  el.style.display = "block";
  if (!b) return;
  const r = b.getBoundingClientRect();
  el.style.top = Math.max(8, Math.min(r.bottom + 6, innerHeight - Math.min(el.offsetHeight, innerHeight * .6) - 8)) + "px";
  el.style.left = Math.max(12, Math.min(r.left, innerWidth - el.offsetWidth - 12)) + "px";
}
function pineMenu(open) {
  if (open !== undefined) MENU_OPEN = open;
  const el = $("pmenu"), b = document.querySelector("#mlay button[data-pinemenu]");
  if (b) b.setAttribute("aria-expanded", MENU_OPEN);
  if (!MENU_OPEN) { el.style.display = "none"; return; }
  const keep = el.scrollTop;
  el.innerHTML = `<div class="ph"><b>My Pine scripts</b><span class="muted">shown on every chart</span></div>`
    + (PINE.list.map(s => {
      const r = PINE.res[s.id], bad = PINE.on.has(s.id) && r && !r.ok;
      return `<div class="pi"><label title="${bad ? esc(r.error) : esc(s.name)}"><input type="checkbox" data-on="${s.id}" ${PINE.on.has(s.id) ? "checked" : ""}><span>${esc(s.name)}${s.kind === "strategy" ? ' <span class="muted">setup</span>' : ""}</span>${bad ? '<b class="bad">did not run</b>' : ""}</label>`
        + `<button type="button" data-edit="${s.id}" title="Edit ${esc(s.name)}">Edit</button></div>`;
    }).join("") || '<div class="muted" style="padding:4px 6px 8px;font-size:12px">None yet. Add one and it is kept here for every stock.</div>')
    + `<div class="pf"><button type="button" data-pineedit="1">＋ Indicator</button><button type="button" data-pineedit="strategy">＋ Trade setup</button>${PINE.on.size ? '<button type="button" data-alloff="1">Switch all off</button>' : ""}</div>`;
  place(el, b);
  el.scrollTop = keep;
}
$("mlay").addEventListener("click", e => { if (e.target.closest("button[data-pinemenu]")) pineMenu(!MENU_OPEN); });
$("pmenu").addEventListener("change", e => {
  const id = +e.target.dataset.on; if (!id) return;
  if (e.target.checked) PINE.on.add(id); else PINE.on.delete(id);
  pineSaveOn(); bar(); pineMenu(); pineRefresh();                   // the menu stays open: switch on as many as you like
  const again = document.querySelector(`#pmenu input[data-on="${id}"]`); if (again) again.focus();
});
$("pmenu").addEventListener("click", e => {
  const b = e.target.closest("button"); if (!b) return;
  if (b.dataset.alloff) { PINE.on.clear(); pineSaveOn(); bar(); pineMenu(); pineRefresh(); return; }
  pineMenu(false);
  if (b.dataset.pineedit) pineOpen(null, b.dataset.pineedit === "strategy");
  else if (b.dataset.edit) pineOpen(PINE.list.find(s => s.id === +b.dataset.edit) || null);
});
addEventListener("mousedown", e => {
  if (MENU_OPEN && !e.target.closest("#pmenu, button[data-pinemenu]")) pineMenu(false);
  if (IND_OPEN && !e.target.closest("#imenu, button[data-indmenu]")) indMenu(false);
  if (NOTE_OPEN && !e.target.closest("#tnote, button[data-tool=psText]")) noteBox(false);
});
addEventListener("resize", () => { pineMenu(); indMenu(); });

// ---------------------------------------------------------------------------------------------- drawing tools, kept per stock
let DRAWN_FOR = null, DRAWN_OK = null, DSAVE = 0, DRAWN = null, MAGNET = false, HIDDEN = false, TOOL = null;
const ICON = {
  segment: ['Trend line', '<path d="M4 18 20 6"/><circle cx="4" cy="18" r="1.6"/><circle cx="20" cy="6" r="1.6"/>'], rayLine: ['Ray', '<path d="M4 18 21 5"/><circle cx="4" cy="18" r="1.6"/><path d="M17 5h4v4"/>'],
  straightLine: ['Extended line', '<path d="M2 20 22 4"/><circle cx="9" cy="14.4" r="1.6"/><circle cx="15" cy="9.6" r="1.6"/>'], horizontalStraightLine: ['Horizontal line', '<path d="M2 12h20"/><circle cx="12" cy="12" r="1.6"/>'],
  verticalStraightLine: ['Vertical line', '<path d="M12 2v20"/><circle cx="12" cy="12" r="1.6"/>'], parallelStraightLine: ['Parallel channel', '<path d="M3 15 17 4M7 20 21 9"/>'], psRect: ['Rectangle', '<rect x="4" y="6" width="16" height="12" rx="1"/>'],
  fibonacciLine: ['Fibonacci levels', '<path d="M3 4h18M3 9.5h18M3 13.5h18M3 20h18"/>'], psRisk: ['Risk and reward: click entry, stop, target', '<rect x="5" y="3" width="14" height="10"/><rect x="5" y="13" width="14" height="7" fill="currentColor" fill-opacity=".25"/>'],
  brush: ['Brush', '<path d="M4 20c4 0 3-5 7-7l7-8 2 2-8 7c-2 4-7 3-8 6z"/>'], psText: ['Text', '<path d="M5 5h14M12 5v15M9 20h6"/>']};
const EXTRA = {magnet: ['Magnet: snap to a candle\'s open, high, low or close', '<path d="M6 3v9a6 6 0 0 0 12 0V3M6 7h4M14 7h4M10 3v9a2 2 0 0 0 4 0V3"/>'], hide: ['Hide or show your drawings', '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>'],
  bin: ['Delete the chosen drawing, or all of them on this stock', '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/>']};
function toolbar() {
  if (!KC.drawing()) TOOL = null;
  const btn = (k, [t, p], on) => `<button type="button" data-tool="${k}" class="${on ? "on" : ""}" title="${t}" aria-label="${t}" aria-pressed="${!!on}"><svg viewBox="0 0 24 24">${p}</svg></button>`;
  $("mtools").innerHTML = KC.TOOLS.map(k => btn(k, ICON[k], TOOL === k)).join("") + "<i></i>" + btn("magnet", EXTRA.magnet, MAGNET) + btn("hide", EXTRA.hide, HIDDEN) + btn("bin", EXTRA.bin, false);
}
function noteBox(open) { NOTE_OPEN = open; const b = document.querySelector("#mtools [data-tool=psText]"); if (!open) { $("tnote").style.display = "none"; return; } $("tnotev").value = ""; place($("tnote"), b); $("tnotev").focus(); }
$("tnotev").addEventListener("keydown", e => { if (e.key === "Enter" && e.target.value.trim()) { const t = e.target.value.trim(); noteBox(false); KC.draw("psText", t); TOOL = "psText"; toolbar(); } });
$("mtools").addEventListener("click", e => {
  const b = e.target.closest("button"); if (!b || !KC.ready) return;
  const k = b.dataset.tool;
  if (k === "magnet") { MAGNET = !MAGNET; KC.magnet(MAGNET); }
  else if (k === "hide") { HIDDEN = !HIDDEN; KC.visible(!HIDDEN); }
  else if (k === "bin") {
    const sym = MSYM;
    if (!KC.erase(false) && KC.drawings().length) __psAsk(`Delete all ${KC.drawings().length} drawings on ${sym}?`, "Delete all").then(yes => { if (yes && sym === MSYM) { KC.erase(true); toolbar(); } });
  }
  else if (TOOL === k) KC.stop();                                     // the same tool again: put it down
  else if (k === "psText") { KC.stop(); return noteBox(!NOTE_OPEN); }
  else { if (HIDDEN) { HIDDEN = false; KC.visible(true); } KC.draw(k); TOOL = k; toolbar(); return; }
  toolbar();
});
addEventListener("keydown", e => {
  if ((e.key === "Delete" || e.key === "Backspace") && KC.picked() && !/^(INPUT|TEXTAREA|SELECT)$/.test((e.target && e.target.tagName) || "")) { e.preventDefault(); KC.erase(false); }
});
KC.onDraw(items => {
  toolbar();
  const sym = MSYM; clearTimeout(DSAVE);
  if (DRAWN_OK !== sym) return toast("Not saved: your saved drawings on this stock have not been read yet. Draw it again in a moment.");      // it would replace them all
  DRAWN = async closing => {
    clearTimeout(DSAVE); DRAWN = null;
    const r = await jpost("/api/ps/chart/drawings", {sym, items}, closing === true && JSON.stringify(items).length < 50000).catch(() => null);
    if (!r || r.ok === false) toast("The drawing was not saved: " + ((r && r.error) || "the engine did not answer"));
  };
  DSAVE = setTimeout(DRAWN, 250);
});
async function drawingsLoad(sym) {
  let items = null; DRAWN_OK = null;
  while (sym === MSYM && !items) {
    try { items = (await jget("/api/ps/chart/drawings?sym=" + encodeURIComponent(sym))).items; } catch (e) {}
    if (!Array.isArray(items)) { items = null; await new Promise(r => setTimeout(r, 3000)); }
  }
  if (sym !== MSYM) return;
  DRAWN_OK = sym;
  KC.drawLoad(items); if (HIDDEN) KC.visible(false); toolbar();
}

const candlesForRun = () => (MD && MD.candles ? MD.candles : []).map(c => ({time: c.time, open: c.open, high: c.high, low: c.low, close: c.close, volume: c.volume || 0}));

async function pineRefresh() {
  if (!MD) return;
  const seq = ++PINE.seq, ids = [...PINE.on], candles = candlesForRun();
  PINE.lastN = candles.length;
  const out = {};
  await Promise.all(ids.map(async id => {
    try { out[id] = await jpost("/api/ps/pine/run", {id, candles, tf: MTF, sym: MSYM, inputs: ((PREFS.pine_set || {})[id] || {}).inputs}); } catch (e) { out[id] = {ok: false, error: "the engine did not answer"}; }
  }));
  if (seq !== PINE.seq) return;
  PINE.res = out;
  pineDraw();
  if (MENU_OPEN) pineMenu();
}

// Light or dark: the app is told, so the next chart opens the same way.
addEventListener("click", e => {
  if (HOST && e.target.closest("#themebtn")) setTimeout(() => HOST.postMessage({type: "theme", value: document.documentElement.classList.contains("dark") ? "dark" : "light"}), 0);
});

function pineDraw() {
  if (!KC.ready || !MD) return;
  const errs = [], keep = new Set(), look = ({title, type, color, colors, linewidth, data}) => ({title, type, color, colors, linewidth, data});
  PINE.drawn = 0;
  for (const id of PINE.on) {
    const r = PINE.res[id], s = PINE.list.find(x => x.id === id);
    if (!r) continue;
    if (!r.ok) { errs.push(`${s ? s.name : "Indicator"}: ${r.error}`); continue; }
    const plots = r.plots.filter(p => !p.hidden).map(look);
    KC.study("pine_" + id, pineLook(id, {title: s ? s.name : r.title, overlay: r.overlay, times: r.times, plots, hlines: r.hlines.map(h => ({...h}))}));       // under the price: a panel of its own
    keep.add("pine_" + id); PINE.drawn += plots.length;
  }
  KC.studies("pine_").forEach(i => { if (!keep.has(i)) KC.unstudy(i); });
  // candle colours a script asked for (barcolor)
  const bc = [...PINE.on].map(id => PINE.res[id]).find(r => r && r.ok && r.barcolors), col = new Map();
  if (bc) bc.times.forEach((t, i) => { if (bc.barcolors[i]) col.set(t, bc.barcolors[i]); });
  KC.paint(col);
  $("pineerr").textContent = errs.join(" · ");
  $("pineerr").style.display = errs.length ? "" : "none";
  tmarks();
}

const _tmarks = tmarks;
tmarks = function () {
  _tmarks();
  if (!KC.ready || !MD) return;
  const have = new Set(MD.candles.map(c => c.time)), extra = [];
  for (const id of PINE.on) {
    const r = PINE.res[id];
    if (!r || !r.ok) continue;
    r.shapes.forEach(s => { const t = r.times[s.i]; if (have.has(t)) extra.push({time: t, position: s.position, color: s.color, shape: s.shape, text: s.text || ""}); });
  }
  if (!extra.length) return;
  MARKS = MARKS.concat(extra).sort((a, b) => a.time - b.time);
};

const TAGS = {live: ["●", "var(--up)", "Live"], polled: ["◷", CV("--x-3b82f6"), "Polled"], delayed: ["◔", CV("--x-d97706"), "Delayed"],
              stale: ["▲", "var(--down)", "Stale"], last_close: ["■", "var(--muted)", "Last close"]};
function srcTag(src) {
  const el = $("psrc"); if (!el || !src) return;
  const [ic, col, word] = TAGS[src.tag] || TAGS.last_close;
  el.innerHTML = `<span style="color:${col}">${ic} ${esc(src.label || word)}</span>`;
  el.title = {live: "On a live broker stream with a healthy connection", polled: "A price asked from your broker, with its age",
              delayed: "Yahoo Finance, about 15 minutes late", stale: "The broker stream is unhealthy or this stock went quiet",
              last_close: "Market closed or no price today"}[src.tag] || "";
}
const _liveCandle = liveCandle;
liveCandle = async function (given) {
  let q = given;                          // one question a second gives both the candle's price and its freshness
  if (!q && MD && MD.candles.length && !(window.RT && RT[MSYM])) {
    const sym = MSYM;
    try { q = await jget(`/api/sm/quote?sym=${encodeURIComponent(sym)}`); } catch (e) { return; }
    if (!q || !q.ltp || sym !== MSYM) return;
  }
  await _liveCandle(q);
  if (q && q.tag && MD && MD.source && MD.source.broker) srcTag({tag: q.tag, label: `${q.label} · ${MD.source.history}`});
  if (MD && PINE.on.size && MD.candles.length !== PINE.lastN) pineRefresh();      // a new candle: run the scripts again
};

// background colours (bgcolor) and the AI's suggested levels, drawn on the chart's overlay
const _overDraw = overDraw;
overDraw = function () {
  _overDraw();
  if (!MD || !KC.ready) return;
  const x = $("mo").getContext("2d"), pw = KC.width(), H = KC.height();
  x.save(); x.beginPath(); x.rect(0, 0, pw, H); x.clip();
  for (const id of PINE.on) {
    const r = PINE.res[id];
    if (!r || !r.ok || !r.bgcolors) continue;
    const {realFrom, realTo} = KC.range(), step = Math.max(1, KC.xi(1) - KC.xi(0));
    for (let i = Math.max(0, realFrom); i < Math.min(r.bgcolors.length, realTo + 1); i++) if (r.bgcolors[i]) { x.fillStyle = r.bgcolors[i]; x.fillRect(KC.xi(i) - step / 2, 0, step, H); }
  }
  if (LAY.trades && TR && TR.ai && TR.sym === MSYM && TR.state && TR.state.state === "SIGNAL" && !TR.state.delayed) {
    const st = TR.state, now = performance.now();
    [[st.p_in, CV("--x-2563eb"), `AI ${st.side > 0 ? "BUY" : "SELL"} ~${st.p_in} · ${st.chance}%`], [st.stop, CV("--x-dc2626"), `STOP ${st.stop}`], [st.target, CV("--x-16a34a"), `TARGET ${st.target}`]].filter(q => q[0] != null).forEach(([p, col, lab]) => {
      const y = KC.y(p); if (y == null) return;
      x.setLineDash([6, 4]); x.strokeStyle = col; x.lineWidth = 1.2; x.beginPath(); x.moveTo(pw * .55, y); x.lineTo(pw, y); x.stroke(); x.setLineDash([]);
      x.font = "700 10px JetBrains Mono, monospace"; const w = x.measureText(lab).width + 10;
      x.globalAlpha = .6 + .4 * Math.abs(Math.sin(now / 500)); x.fillStyle = col; x.fillRect(pw * .55, y - 15, w, 14); x.globalAlpha = 1;
      OV.until = Math.max(OV.until, now + 100); over();  // the label pulses while a signal is on
      x.fillStyle = CV("--x-ffffff"); x.textBaseline = "middle"; x.fillText(lab, pw * .55 + 5, y - 8);
    });
  }
  x.restore();
};

// ---------------------------------------------------------------------------------------------- the Pine editor
// Code that was typed and not saved is not thrown away without a question.
let PINE_WAS = "", PINE_NAME = "", PINE_ASK = false;
const pineDirty = () => PINE_OPEN && ($("pcode").value !== PINE_WAS && $("pcode").value.trim() !== "" || $("pname").value !== PINE_NAME);
async function pineLeave(then) {
  if (PINE_ASK) return;
  if (pineDirty()) {
    PINE_ASK = true;
    const go = await __psAsk("This script has changes that are not saved. Leave them?", "Leave without saving");
    PINE_ASK = false;
    if (!go) return $("pcode").focus();
  }
  then();
}
function pineOpen(s, setup) {
  PINE_OPEN = true;
  $("pined").style.display = "flex";
  $("pname").value = s ? s.name : "";
  $("pcode").value = s ? s.code : (setup ? window.SETUP_EXAMPLE : window.PINE_EXAMPLE) || "";
  PINE_WAS = $("pcode").value; PINE_NAME = $("pname").value;
  $("pcode").dataset.setup = (s ? s.kind === "strategy" : setup) ? "1" : "";
  $("pcode").dataset.id = s && s.id || "";
  $("pcode").dataset.base = s && !s.id && s.base || "";                // one of the app's own strategies, not saved as yours yet
  $("pdel").style.display = s && s.id ? "" : "none";
  $("pmsg").textContent = ""; $("pmsg").className = "pmsg";
  $("plist").innerHTML = PINE.list.map(x => `<button data-id="${x.id}" class="${s && s.id === x.id ? "on" : ""}">${x.kind === "strategy" ? "◆" : "ƒ"} ${esc(x.name)}</button>`).join("") || '<span class="muted">Nothing saved yet.</span>';
  setTimeout(() => $("pcode").focus(), 30);
}
function pineClose() { PINE_OPEN = false; $("pined").style.display = "none"; }
$("pclose").onclick = () => pineLeave(pineClose);
let PINE_DOWN = null;                          // a selection dragged out of the box and let go there is not a click beside it
$("pined").addEventListener("mousedown", e => { PINE_DOWN = e.target; });
$("pined").onclick = e => { if (e.target.id === "pined" && PINE_DOWN && PINE_DOWN.id === "pined") pineLeave(pineClose); };
$("plist").onclick = e => { const b = e.target.closest("button[data-id]"); if (b) pineLeave(() => pineOpen(PINE.list.find(x => x.id === +b.dataset.id))); };
$("pnew").onclick = () => pineLeave(() => pineOpen(null));
$("pnews").onclick = () => pineLeave(() => pineOpen(null, true));
$("pex").onclick = () => pineLeave(() => { $("pcode").dataset.base = ""; PINE_WAS = $("pcode").value = ($("pcode").dataset.setup ? window.SETUP_EXAMPLE : window.PINE_EXAMPLE) || ""; });
$("pcode").addEventListener("keydown", e => {
  if (e.key !== "Tab") return;
  e.preventDefault();
  const t = e.target, a = t.selectionStart, b = t.selectionEnd;
  t.value = t.value.slice(0, a) + "    " + t.value.slice(b); t.selectionStart = t.selectionEnd = a + 4;
});
function pmsg(text, ok) { $("pmsg").textContent = text; $("pmsg").className = "pmsg " + (ok ? "ok" : "bad"); }
const NO_ENGINE = {ok: false, error: "The engine did not answer. Nothing was changed; try again."};
$("prun").onclick = async () => {
  pmsg("Running on this chart…", true);
  const r = await jpost("/api/ps/pine/run", {code: $("pcode").value, candles: candlesForRun(), tf: MTF, sym: MSYM}).catch(() => NO_ENGINE);
  if (!r.ok) return pmsg(r.error, false);
  if (r.strategy) {
    const s = r.strategy.summary, n = s.n;
    return pmsg(`It runs: ${n} finished trade${n === 1 ? "" : "s"} on ${r.bars} candles` + (n ? `, ${s.win}% won, ${s.avgR > 0 ? "+" : ""}${s.avgR}R on average before charges` : "")
      + (r.warnings.length ? ". " + r.warnings.join(". ") : "") + ". Save it to put it in the trade list.", true);
  }
  pmsg(`It runs: ${r.plots.length} line${r.plots.length === 1 ? "" : "s"}, ${r.shapes.length} marker${r.shapes.length === 1 ? "" : "s"} on ${r.bars} candles`
    + (r.overlay ? ", drawn on the price chart" : ", drawn under the chart") + (r.warnings.length ? ". " + r.warnings.join(". ") : "") + ". Save it to keep it in the Pine menu.", true);
};
$("psave").onclick = async () => {
  const id = $("pcode").dataset.id;
  const r = await jpost("/api/ps/pine/save", {id: id ? +id : null, base: id ? undefined : $("pcode").dataset.base || undefined, name: $("pname").value, code: $("pcode").value}).catch(() => NO_ENGINE);
  if (!r.ok) return pmsg(r.error, false);
  if (r.kind === "strategy") {                     // a trade setup: into the trade list, chosen and shown
    await pineList();
    pineOpen(PINE.list.find(x => x.id === r.id));
    pmsg("Saved. It is in the trade list on every stock's chart, and shown on this one.", true);
    if (!LAY.trades) { LAY.trades = true; bar(); }
    return builtinShow(r.id);
  }
  PINE.on.add(r.id); pineSaveOn();
  await pineList();
  pineOpen(PINE.list.find(x => x.id === r.id));
  pmsg("Saved. It is in the Pine menu of every stock's chart, and switched on.", true);
  pineRefresh();
};
$("pdel").onclick = async () => {
  const id = +$("pcode").dataset.id; if (!id) return;
  if (!await __psAsk(`Delete "${$("pname").value}"?`, "Delete")) return;
  const e = await pineGone(id); if (e) return pmsg(e, false);
  pineOpen(null); pineDraw();
  if (TSTRAT === "custom:" + id) TSTRAT = "candidate";
  tload();                                                     // the trade list without it
};
async function pineGone(id) {                                      // delete a script and its settings; what went wrong, or ""
  const r = await jpost("/api/ps/pine/delete", {id}).catch(() => null);
  if (!r || r.error) return (r && r.error) || "Not deleted: the engine did not answer.";      // already gone is fine
  const left = {...(PREFS.pine_set || {})}; delete left[id];       // a later script may get this number: it starts with its own settings
  PINE.on.delete(id); prefSave({pine: [...PINE.on], pine_set: left}); delete PINE.res[id];
  await pineList();
  return "";
}

// ---------------------------------------------------------------------------------------------- changing one of the app's own strategies
// Your version is kept beside the original (ps/strategies.py): its numbers in the settings box, its rules in the editor.
const baseKind = s => s && s.base ? s.base.split(":")[0] : "";
const mineOf = sel => isMine(sel) ? PINE.list.find(s => "custom:" + s.id === sel) : null;
async function builtinEdit(rules) {
  const sym = MSYM, sel = TSTRAT, b = await jget("/api/ps/builtin?name=" + encodeURIComponent((isIdx(sym) ? "intraday:" : "swing:") + sel)).catch(() => null);
  if (sym !== MSYM || sel !== TSTRAT) return;                        // another chart or strategy was chosen meanwhile
  if (!b || !b.ok) return toast((b && b.error) || "The engine did not answer. Nothing was changed; try again.");
  if (b.mine) {                                                      // changed before: go on with your version
    await builtinShow(b.mine);
    if (rules) pineOpen(PINE.list.find(s => s.id === b.mine)); else setOpen("setup_" + b.mine);
  } else if (rules) pineOpen({name: b.name, code: b.code, base: b.base, kind: "strategy"});
  else setDraft(b);
}
async function builtinShow(id) {
  TSTRAT = "custom:" + id; TEXIT = "";
  if (baseKind(mineOf(TSTRAT)) === "intraday" && /^1(d|wk|mo)$/.test(MTF)) { MTF = "5m"; loadChart(); }      // it trades within the day
  await tload();
}
async function builtinSave(b, inputs) {
  const r = await jpost("/api/ps/pine/save", {base: b.base, name: b.name, code: b.code}).catch(() => NO_ENGINE);
  if (!r.ok) return toast(r.error);
  await prefSave({pine_set: {...(PREFS.pine_set || {}), [r.id]: {inputs, style: {}}}});
  await pineList(); await builtinShow(r.id);
  toast(`Saved as your version of ${b.name}. The original stays in the list.`);
}
async function builtinBack(id) {
  const s = PINE.list.find(x => x.id === id); if (!s) return;
  if (!await __psAsk(`Go back to the app's original? Your version, "${s.name}", is deleted.`, "Delete my version")) return;
  const e = await pineGone(id); if (e) return toast(e);
  if (TSTRAT === "custom:" + id) TSTRAT = baseKind(s) === (isIdx(MSYM) ? "intraday" : "swing") ? s.base.slice(s.base.indexOf(":") + 1) : "candidate";
  TEXIT = ""; pineDraw(); tload();
}

// ---------------------------------------------------------------------------------------------- the AI intraday choice
const AI_KEY = "ai_intraday";
const _tsel = tsel;
tsel = function (idx) {
  _tsel(idx);
  const sel = $("tstrat"), here = idx ? "intraday" : "swing", all = PINE.list.filter(s => s.kind === "strategy");
  const mine = all.filter(s => {                                     // your version of a listed strategy goes right under it
    const at = baseKind(s) === here && [...sel.options].find(o => o.value === s.base.slice(s.base.indexOf(":") + 1));
    if (!at) return true;
    const o = document.createElement("option"); o.value = "custom:" + s.id; o.textContent = "✎ My version · " + s.name;
    at.after(o); return false;
  });
  if (!idx) {
    const o = document.createElement("option");
    o.value = AI_KEY; o.textContent = "◆ AI intraday · 5-minute";
    sel.insertBefore(o, sel.options[1] || null);
  }
  sel.insertAdjacentHTML("beforeend", `<optgroup label="My trade setups">${mine.map(s => `<option value="custom:${s.id}">Mine · ${esc(s.name)}</option>`).join("")}<option value="new">＋ Add custom trade (Pine Script)…</option></optgroup>`);
  sel.value = TSTRAT;
  const only = TSTRAT === AI_KEY ? [["", "Target and stop"], ["smart", "Smart trailing stop"]] : baseKind(mineOf(TSTRAT)) ? [["", "Its own exits"], ["smart", "Its exits + smart trailing stop"]] : isMine(TSTRAT) ? [["", "My exits + smart trailing stop"], ["script", "My script's exits only"]] : null;
  if (only) { $("texit").innerHTML = only.map(([k, l]) => `<option value="${k}">${l}</option>`).join(""); if (!only.some(([k]) => k === TEXIT)) TEXIT = ""; $("texit").value = TEXIT; }
};
const isMine = s => /^custom:\d+$/.test(s || "");
$("tstrat").onchange = e => {
  if (e.target.value === "new") { e.target.value = TSTRAT; return pineOpen(null, true); }
  if ((isMine(TSTRAT) || TSTRAT === AI_KEY) !== (isMine(e.target.value) || e.target.value === AI_KEY) || e.target.value !== TSTRAT) TEXIT = "";
  TSTRAT = e.target.value;
  if ((TSTRAT === AI_KEY && MTF !== "5m") || (baseKind(mineOf(TSTRAT)) === "intraday" && /^1(d|wk|mo)$/.test(MTF))) { MTF = "5m"; loadChart(); } else tload();
};
const _tload = tload;
tload = async function () {
  const own = isMine(TSTRAT);
  if (own && PINE.ready && !PINE.list.some(s => "custom:" + s.id === TSTRAT)) { TSTRAT = "candidate"; return _tload(); }
  if (!own && (TSTRAT !== AI_KEY || isIdx(MSYM))) { if (TSTRAT === AI_KEY) TSTRAT = "candidate"; return _tload(); }
  tbtn(LAY.trades);
  if (!LAY.trades) { TSEQ++; TR = null; tpanel(); tmarks(); return; }
  const seq = ++TSEQ, sym = MSYM;
  try {
    if (!SLIST) { const s = await jget("/api/lab/swing"); SLIST = s.list || []; SEXITS = s.exits || {}; }
  } catch (e) { SLIST = SLIST || []; }
  try { if (isIdx(sym) && !TLIST) TLIST = (await jget("/api/lab/summary")).list || []; } catch (e) { TLIST = TLIST || []; }
  tsel(isIdx(sym));
  let r;
  try { r = await jget(`/api/lab/trades?sym=${encodeURIComponent(sym)}&strat=${encodeURIComponent(TSTRAT)}&tf=${own ? MTF : "5m"}&exit=${TEXIT}`); } catch (e) { r = {sym, ai: !own, custom: own ? 1 : 0, trades: [], note: "The engine did not answer."}; }
  if (seq !== TSEQ || sym !== MSYM) return;
  if (!TR || TR.sym !== r.sym || TR.strat !== r.strat || TR.exit !== r.exit) TT0 = performance.now();
  TR = r; tpanel(); tmarks();
  if (KC.ready) KC.room(r.state && /SIGNAL|OPEN/.test(r.state.state) ? 18 : 6);
  if (r.training) setTimeout(() => { if (TSTRAT === AI_KEY && MSYM === sym) tload(); }, 15000);
};
const _tpanel = tpanel;
// one of my own setups: its state now, its record on this stock and on every stock
let SETRUN = 0;
async function setupTest(id) {
  const r = await jpost("/api/ps/setups/test", {id}).catch(() => null);
  if (!r || !r.ok) return toast((r && r.error) || "The engine did not answer.");
  if (!r.started) toast("Another setup is being tested: this one can start when it is done.");
  setupWatch();
}
async function setupWatch() {
  clearTimeout(SETRUN);
  let d; try { d = await jget("/api/ps/setups"); } catch (e) { return; }
  const st = d.state || {}, el = $("setall");
  if (st.running) {
    if (el) { el.disabled = true; el.textContent = `Testing on every stock… ${st.done} of ${st.total || "?"}`; }
    SETRUN = setTimeout(setupWatch, 2000);
  } else { if (st.error) toast("The test stopped: " + st.error); if (isMine(TSTRAT)) tload(); }
}
function setupPanel() {
  const el = $("tpanel"), id = +TSTRAT.slice(7), day = TR.tf === "1d", s = TR.summary || {}, st = TR.state || {}, a = TR.all;
  const sign = (v, u) => v == null ? "–" : `<span class="${v >= 0 ? "up" : "down"}">${v > 0 ? "+" : ""}${v}${u}</span>`;
  const base = baseKind(TR), was = TR.base ? TR.base.slice(TR.base.indexOf(":") + 1) : "";
  const says = v => v === true ? "on" : v === false ? "off" : v;
  const given = (TR.inputs || []).filter(q => q.now != null && q.now !== q.value);
  const head = `<div class="tt"><span>${base ? "MY VERSION" : "MY TRADE SETUP"}</span><span>${TR.cost_pct ? "after " + TR.cost_pct + "% costs" : ""}</span></div>
    <div class="tn">◆ ${esc(TR.strat || "")} <span style="${base ? "display:block;margin:5px 0" : "float:right"}">${(TR.inputs || []).length ? `<button type="button" class="btn" id="setin" title="Settings of this setup">⚙ ${base ? "Settings" : "Inputs"}</button> ` : ""}<button type="button" class="btn" id="setedit">${base ? "Edit rules" : "Edit"}</button></span><div class="muted" style="font-size:12px;clear:both">${esc(TR.exit_name || "")}</div></div>`
    + (base ? `<div class="muted" style="font-size:12px">Changed from the app's ${esc(was)}${given.length ? ": " + given.map(q => `${esc(q.title)} ${esc(says(q.value))} → <b>${esc(says(q.now))}</b>`).join("; ") : ""}. <button type="button" class="btn" id="setback">Back to the original</button></div>` : "");
  const wire = () => { $("setedit").onclick = () => pineOpen(PINE.list.find(x => x.id === id) || null, true); if ($("setin")) $("setin").onclick = () => setOpen("setup_" + id); if ($("setall")) $("setall").onclick = () => setupTest(id); if ($("setback")) $("setback").onclick = () => builtinBack(id); };
  if (TR.note || TR.error) { el.innerHTML = head + `<div class="warn">${esc(TR.note || TR.error)}</div>`; return wire(); }
  const side = st.side > 0 ? "BUY" : "SELL SHORT";
  const now = st.state === "SIGNAL" ? `<div class="st sig"><b>${side} ${st.waits ? "when the price reaches ₹" + st.p_in : "at the next open"}</b><div>~₹${st.p_in} · Stop ${money(st.stop)} · ${tgtText(st)}</div>${st.stop ? rrbar(st.p_in, st.stop, st.target) : ""}</div>`
    : st.state === "OPEN" ? `<div class="st open"><b>${st.leave ? "OPEN: the setup says leave at the next open" : "OPEN TRADE"}</b><div>${st.side > 0 ? "Long" : "Short"} from ₹${st.p_in} · Stop now ${money(st.trail ?? st.stop)} · ${tgtText(st)}</div>${st.trail_note ? `<div class="muted">${esc(st.trail_note)}</div>` : ""}</div>`
    : '<div class="st none"><b>No entry on the latest candle</b></div>';
  const rec = (t, l) => `<div>${l}<b>${t.n ? `${t.win}%` : "–"}</b>${t.n || 0} trades · ${sign(t.avgR, "R")}</div>`;
  const tm = t => new Date(t * 1000).toLocaleString("en-IN", day ? {timeZone: "Asia/Kolkata", day: "2-digit", month: "short", year: "2-digit"} : {timeZone: "Asia/Kolkata", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit"});
  const list = (TR.trades || []).map((t, i) => [t, i]).reverse();
  const names = (l, n) => l.slice(0, 12).map(x => esc(x.sym)).join(", ") + (n > 12 ? ` and ${n - 12} more` : "");
  el.innerHTML = head + now + `<div class="ts"><div>Trades<b>${s.n || 0}</b></div><div>Win rate<b>${s.win != null ? s.win + "%" : "–"}</b></div><div>Avg / trade<b>${sign(s.avgR, "R")}</b></div></div>
    <div class="tl">${list.map(([t, i]) => `<div class="tr ${t.status !== "CLOSED" ? "live" : ""}" data-i="${i}"><span>${tm(t.t_in)} <b class="${t.side > 0 ? "up" : "down"}">${t.side > 0 ? "LONG" : "SHORT"}</b></span><span>${t.status === "CLOSED" ? `${t.p_in} → ${t.p_out} <b>${sign(t.R, "R")}</b>` : `<b style="color:var(--x-2563eb)">${t.status}</b> ${t.p_in} · SL ${t.trail ?? t.stop ?? "–"}`}</span></div>`).join("") || '<div class="muted" style="font-size:12px;margin:4px 0">No trades on this stock and timeframe.</div>'}</div>
    ${base === "intraday" ? "" : `<div class="tt" style="margin-top:8px"><span>ON EVERY STOCK · DAILY</span><span>${a ? a.stocks + " stocks" : ""}</span></div>
    ${a ? `<div class="ts">${rec(a.summary, "All")}${rec(a.older, "Older 70%")}${rec(a.recent, "Latest 30%")}</div>${a.n_signals ? `<div style="font-size:12px">New entries at the last close: <b>${names(a.signals, a.n_signals)}</b></div>` : '<div class="muted" style="font-size:12px">No new entries at the last close.</div>'}` : '<div class="muted" style="font-size:12px;margin-top:3px">Not tested yet. It takes a few minutes in the background.</div>'}
    <button class="ton" id="setall" type="button">${a ? "Test again on every stock" : "Test on every stock"}</button>`}
    ${(TR.warnings || []).map(w => `<div class="warn">${esc(w)}</div>`).join("")}
    <div class="warn">Your rules on past candles. A setup changed until it fits the past often fails afterwards: compare the latest 30% with the rest. Paper trading only.</div>`;
  wire();
  el.querySelectorAll(".tr").forEach(rw => {
    const t = TR.trades[+rw.dataset.i];
    rw.onmouseenter = () => { TH = t; }; rw.onmouseleave = () => { TH = null; };
    rw.onclick = () => { if (!MD) return; const k = MD.candles.findIndex(c => c.time >= t.t_in); if (k >= 0) KC.view(k - 60, k + 60); };
  });
}
tpanel = function () {
  if (LAY.trades && TR && isMine(TSTRAT) && TR.sym === MSYM) return setupPanel();
  if (!(LAY.trades && TR && TR.ai)) {
    _tpanel();
    const at = LAY.trades && TR && TR.sym === MSYM && $("tpanel").querySelector(".tt");
    if (!at) return;
    at.insertAdjacentHTML("afterend", '<div style="margin:5px 0"><button type="button" class="btn" id="bset" title="Change its numbers: lengths, stop, target">⚙ Settings</button> <button type="button" class="btn" id="brules" title="Change its rules in Pine Script">Edit rules</button></div>');
    $("bset").onclick = () => builtinEdit(false); $("brules").onclick = () => builtinEdit(true);
    return;
  }
  const el = $("tpanel");
  const head = `<div class="tt"><span>AI INTRADAY · 5-MINUTE</span><span>${TR.cost_pct ? "after " + TR.cost_pct + "% charges" : ""}</span></div>`;
  if (TR.note || TR.error) {
    el.innerHTML = head + `<div class="muted" style="font-size:12px;margin-top:4px">${esc(TR.note || TR.error)}</div>`
      + (TR.train_now ? `<button class="btn" id="trainnow" style="margin-top:6px">Train now</button>` : "");
    if (TR.train_now) $("trainnow").onclick = async () => {
      $("trainnow").disabled = true; $("trainnow").textContent = "Training…";
      try { await jpost("/api/ps/ai/train", {}); } catch (e) {}
      setTimeout(() => { if (TSTRAT === AI_KEY) tload(); }, 3000);
    };
    return;
  }
  const s = TR.summary || {}, st = TR.state || {}, mdl = TR.model || {}, tst = mdl.test || {};
  const side = st.side > 0 ? "long" : "short", t1 = tst[side] || tst.long || {};
  const why = (st.why || []).map(w => `<div class="aiw"><span>${esc(w.feature)}${w.value != null ? ` <span class="muted">${w.value}</span>` : ""}</span><b class="${w.push >= 0 ? "up" : "down"}">${w.push >= 0 ? "▲" : "▼"}</b></div>`).join("");
  const feed = TR.feed && TR.feed.tag !== "live" && TR.feed.tag !== "polled" ? `<div class="muted" style="font-size:12px">On ${esc(TR.feed.label || "delayed prices")}</div>` : "";
  const stHtml = st.state === "SIGNAL" && st.delayed
    ? `<div class="st none"><b>Delayed: leaning ${st.side > 0 ? "long" : "short"} · chance ${st.chance}%</b><div>${esc(st.reason || "")}</div>${feed}</div>`
    : st.state === "SIGNAL"
    ? `<div class="st sig"><b>${st.side > 0 ? "BUY" : "SELL SHORT"} at the next candle's open · chance ${st.chance}%</b><div>~${money(st.p_in)} · Stop ${money(st.stop)} · ${tgtText(st)}</div>${rrbar(st.p_in, st.stop, st.target)}<div class="muted" style="margin-top:3px">Square off by 15:15. ${st.side < 0 ? "Shorts are intraday (MIS) only." : ""}</div></div>`
    : `<div class="st none"><b>No AI trade on this candle</b><div>${esc(st.reason || "")}</div><div class="muted">Long ${st.chance_long ?? "–"}% (needs ${st.need_long ?? "–"}%) · Short ${st.chance_short ?? "–"}% (needs ${st.need_short ?? "–"}%)</div></div>`;
  const tm = t => new Date(t * 1000).toLocaleString("en-IN", {timeZone: "Asia/Kolkata", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit"});
  const list = (TR.trades || []).map((t, i) => [t, i]).reverse();
  el.innerHTML = head + `<div class="tn">◆ AI intraday <span class="muted">· ${esc(TR.exit_name || "")}</span></div>${stHtml}
    ${why ? `<div class="aiwhy"><div class="muted">What moved this reading</div>${why}</div>` : ""}
    <div class="ts"><div>Trades<b>${s.n || 0}</b></div><div>Win rate<b>${s.win != null ? s.win + "%" : "–"}</b></div><div>Net<b class="${(s.totR || 0) >= 0 ? "up" : "down"}">${(s.totR || 0) > 0 ? "+" : ""}${s.totR || 0}R</b></div>
      <div>Avg / trade<b class="${(s.avgR || 0) >= 0 ? "up" : "down"}">${s.avgR != null ? (s.avgR > 0 ? "+" : "") + s.avgR + "R" : "–"}</b></div><div>Model AUC<b>${t1.auc ?? "–"}</b></div><div>Checked from<b style="font-size:12px">${esc(mdl.test_from || "–")}</b></div></div>
    ${mdl.train_days ? `<div class="muted" style="font-size:12px;margin-top:3px">Trained on ${mdl.train_days} days · tested on ${mdl.test_days} days it never saw${mdl.source ? " · " + esc(mdl.source) : ""}${mdl.version ? " · " + esc(mdl.version) : ""}</div>` : ""}
    <div class="tl">${list.map(([t, i]) => `<div class="tr" data-i="${i}"><span>${tm(t.t_in)} <b class="${t.side > 0 ? "up" : "down"}">${t.side > 0 ? "LONG" : "SHORT"}</b></span><span>${t.status === "OPEN" ? '<b style="color:var(--x-2563eb)">OPEN</b> ' : ""}${t.p_in} → ${t.p_out} <b class="${t.R > 0 ? "up" : "down"}">${t.R > 0 ? "+" : ""}${t.R}R</b></span></div>`).join("") || '<div class="muted" style="font-size:12px;margin:4px 0">No AI picks for this stock on the days the model never saw.</div>'}</div>
    <div class="warn">These trades are on the days from ${esc(mdl.test_from || "–")}, which the model never trained on. Across all stocks on those days its ${side} picks won ${t1.win ?? "–"}% at ${t1.avg_r ?? "–"}R on average after charges (AUC ${t1.auc ?? "–"}; 0.5 is a coin toss). Paper trading only: past results do not predict future ones.</div>`;
  el.querySelectorAll(".tr").forEach(rw => {
    const t = TR.trades[+rw.dataset.i];
    rw.onmouseenter = () => { TH = t; }; rw.onmouseleave = () => { TH = null; };
    rw.onclick = () => { if (!MD) return; const k = MD.candles.findIndex(c => c.time >= t.t_in); if (k >= 0) KC.view(k - 60, k + 60); };
  });
};

// ---------------------------------------------------------------------------------------------- my trade plan and notes
let PLAN = {sym: null, lines: [], timer: null, save: null};
const PBOXES = ["pbuy", "ptgt", "pstop", "pside", "pnote", "pfill"];
async function planLoad() {
  if (PLAN.sym === MSYM) return;
  if (PLAN.save) PLAN.save();                  // typed a moment ago for the last stock: kept under that one's name
  PLAN.sym = MSYM;
  ["pbuy", "ptgt", "pstop"].forEach(k => $(k).value = "");
  $("pnote").value = ""; $("pside").value = "long"; $("psaved").textContent = "";
  const sym = MSYM, lock = on => PBOXES.forEach(k => $(k).disabled = on);
  lock(true);                                  // what is typed before the saved note is here would replace it
  let n = null;
  while (sym === PLAN.sym && !n) {
    try { n = await jget("/api/ps/notes?symbol=" + encodeURIComponent(sym)); } catch (e) {}
    if (!n || n.error) { n = null; if (sym === PLAN.sym) { $("psaved").textContent = "Your saved note could not be read. Trying again…"; $("psaved").className = "down"; } await new Promise(r => setTimeout(r, 3000)); }
  }
  if (sym !== PLAN.sym) return;
  lock(false); $("psaved").className = "muted";
  {
    $("pside").value = n.side || "long";
    $("pbuy").value = n.buy ?? ""; $("ptgt").value = n.target ?? ""; $("pstop").value = n.stop ?? "";
    $("pnote").value = n.text || "";
    $("psaved").textContent = n.updated ? "Saved " + new Date(n.updated).toLocaleString("en-IN", {day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit"}) : "";
    planLines(); planRR();
  }
}
function planVals() { return {side: $("pside").value, buy: num($("pbuy").value), target: num($("ptgt").value), stop: num($("pstop").value)}; }
function planRR() {
  const p = planVals();
  $("prr").innerHTML = p.buy && p.target && p.stop ? rrbar(p.buy, p.stop, p.target) : "";
  $("psell").textContent = p.side === "short" ? "Sell" : "Buy";
}
function planLines() {
  if (!KC.ready) return;
  PLAN.lines.forEach(KC.unline);
  PLAN.lines = [];
  const p = planVals(), long = p.side !== "short";
  [[p.buy, long ? "MY BUY" : "MY SELL", CV("--x-2563eb")], [p.target, "MY TARGET", CV("--x-16a34a")], [p.stop, "MY STOP LOSS", CV("--x-dc2626")]].forEach(([v, t, c]) => {
    if (v) PLAN.lines.push(KC.line(v, {color: c, width: 2, title: t}));
  });
}
function planSave() {
  clearTimeout(PLAN.timer);
  $("psaved").textContent = "Saving…"; $("psaved").className = "muted";
  const sym = PLAN.sym || MSYM, body = {symbol: sym, text: $("pnote").value, ...planVals()};
  [["buy", "pbuy"], ["target", "ptgt"], ["stop", "pstop"]].forEach(([k, id]) => { if (body[k] == null) body[k] = $(id).value.trim(); });   // not a number: the engine says so
  PLAN.save = async closing => {
    clearTimeout(PLAN.timer); PLAN.save = null;
    try {
      const r = await jpost("/api/ps/notes", body, closing === true && body.text.length < 15000);      // sent even while the page goes
      if (sym !== PLAN.sym || PLAN.save) return;                        // another stock is open, or more was typed since
      $("psaved").textContent = r.ok ? "Saved" + (r.warning ? ` · note: ${r.warning}` : "") : (r.error || "Not saved");
      $("psaved").className = r.ok && !r.warning ? "muted" : "down";
    } catch (e) { if (sym === PLAN.sym && !PLAN.save) { $("psaved").textContent = "Not saved: the engine did not answer"; $("psaved").className = "down"; } }
  };
  PLAN.timer = setTimeout(PLAN.save, 700);
}
function keepNow() { if (PLAN.save) PLAN.save(true); if (DRAWN) DRAWN(true); }      // what is still waiting for its pause is saved now
["pagehide", "blur"].forEach(t => addEventListener(t, keepNow));
["pbuy", "ptgt", "pstop", "pside"].forEach(k => $(k).addEventListener("input", () => { planLines(); planRR(); planSave(); }));
$("pnote").addEventListener("input", planSave);
$("pfill").onclick = () => {
  const st = TR && TR.sym === MSYM ? TR.state : null;
  let v = null;
  if (st && st.state === "FORMING") v = {side: "long", buy: st.trigger, stop: st.stop, target: st.target};
  else if (st && !st.delayed && (st.state === "SIGNAL" || st.state === "OPEN")) v = {side: st.side < 0 ? "short" : "long", buy: st.p_in, stop: st.trail ?? st.stop, target: st.target ?? ""};
  if (!v) { $("psaved").textContent = "The trade system shown has no levels right now: switch on Trades or pick another system above."; $("psaved").className = "down"; return; }
  $("pside").value = v.side; $("pbuy").value = v.buy; $("pstop").value = v.stop; $("ptgt").value = v.target;
  planLines(); planRR(); planSave();
};

// ---------------------------------------------------------------------------------------------- Export PDF
async function chartPicture() {
  const img = new Image(); img.src = KC.picture(C.chartBg || CV("--card")); await img.decode();       // candles, every panel, lines and drawings
  const ov = $("mo"), out = document.createElement("canvas");
  out.width = img.naturalWidth; out.height = img.naturalHeight;
  const g = out.getContext("2d");
  g.drawImage(img, 0, 0);
  g.drawImage(ov, 0, 0, ov.width, ov.height, 0, 0, out.width, out.height);                        // zones, trades, arrows
  return out;
}
function wrapLines(g, text, width) {
  const out = [];
  String(text || "").split("\n").forEach(par => {
    if (!par.trim()) { out.push(""); return; }
    let line = "";
    par.split(/(\s+)/).forEach(w => {
      const test = line + w;
      if (g.measureText(test).width > width && line.trim()) { out.push(line.trimEnd()); line = w.trimStart(); }
      else line = test;
      while (g.measureText(line).width > width && line.length > 1) {          // a very long word: break it
        let k = line.length; while (k > 1 && g.measureText(line.slice(0, k)).width > width) k--;
        out.push(line.slice(0, k)); line = line.slice(k);
      }
    });
    out.push(line.trimEnd());
  });
  return out;
}
async function reportPages() {
  const W = 1240, H = 1754, M = 70, pages = [];
  const ink = CF("--x-141a26"), mute = CF("--x-5b6375");
  const page = () => { const c = document.createElement("canvas"); c.width = W; c.height = H; const g = c.getContext("2d"); g.fillStyle = CF("--x-ffffff"); g.fillRect(0, 0, W, H); pages.push(c); return g; };
  let g = page(), y = M;
  const when = new Date().toLocaleString("en-IN", {timeZone: "Asia/Kolkata", day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit"});
  const tfName = ({"1m": "1 minute", "3m": "3 minutes", "5m": "5 minutes", "15m": "15 minutes", "30m": "30 minutes", "60m": "1 hour", "2h": "2 hours", "4h": "4 hours", "1d": "daily", "1wk": "weekly", "1mo": "monthly"})[MTF] || MTF;
  try {                                           // the header: the logo's mark and the name, top right
    const mark = new Image(); mark.src = "/mark-128.png"; await mark.decode();
    g.drawImage(mark, W - M - 64, y, 64, 64);
    g.fillStyle = ink; g.font = "700 24px Inter, Segoe UI, sans-serif"; g.textAlign = "right"; g.fillText("Panchasutra", W - M - 76, y + 40); g.textAlign = "left";
  } catch (e) {}
  g.fillStyle = ink; g.font = "700 46px Inter, Segoe UI, sans-serif"; g.fillText(MSYM, M, y + 40);
  g.font = "400 22px Inter, Segoe UI, sans-serif"; g.fillStyle = mute;
  g.fillText(`${tfName} chart · ${when} IST${MD && MD.ltp ? " · last " + money(MD.ltp) : ""}`, M, y + 78);
  y += 110;
  const pic = await chartPicture(), pw = W - 2 * M;
  // many panels make a tall picture: it is made narrower so your plan still fits under it
  const ph = Math.min(Math.round(pic.height * pw / pic.width), 1050), iw = Math.min(pw, Math.round(pic.width * ph / pic.height)), ix = M + (pw - iw) / 2;
  g.drawImage(pic, ix, y, iw, ph); g.strokeStyle = CF("--x-d9dee6"); g.strokeRect(ix, y, iw, ph);
  y += ph + 40;
  const p = planVals();
  g.fillStyle = ink; g.font = "700 26px Inter, Segoe UI, sans-serif"; g.fillText("My trade plan", M, y); y += 44;
  const cells = [[p.side === "short" ? "Sell" : "Buy", p.buy, CF("--x-2563eb")], ["Target", p.target, CF("--x-16a34a")], ["Stop loss", p.stop, CF("--x-dc2626")]];
  const cw = (pw - 40) / 3;
  cells.forEach(([lab, v, col], i) => {
    const x0 = M + i * (cw + 20);
    g.fillStyle = CF("--x-f4f6f9"); g.fillRect(x0, y, cw, 92);
    g.fillStyle = col; g.fillRect(x0, y, 6, 92);
    g.fillStyle = mute; g.font = "500 20px Inter, Segoe UI, sans-serif"; g.fillText(lab, x0 + 22, y + 32);
    g.fillStyle = ink; g.font = "700 32px JetBrains Mono, Consolas, monospace"; g.fillText(v ? money(v) : "–", x0 + 22, y + 74);
  });
  y += 120;
  if (p.buy && p.stop && p.target) {
    const risk = Math.abs(p.buy - p.stop), rew = Math.abs(p.target - p.buy);
    g.fillStyle = mute; g.font = "500 21px Inter, Segoe UI, sans-serif";
    g.fillText(`${p.side === "short" ? "Short" : "Long"} · risk ${money(risk)} (${(risk / p.buy * 100).toFixed(2)}%) · reward ${money(rew)} (${(rew / p.buy * 100).toFixed(2)}%) · 1 : ${(rew / risk).toFixed(2)}`, M, y);
    y += 46;
  }
  g.fillStyle = ink; g.font = "700 26px Inter, Segoe UI, sans-serif"; g.fillText("My commentary", M, y); y += 40;
  g.font = "400 23px Inter, Segoe UI, Nirmala UI, sans-serif"; g.fillStyle = ink;
  const lines = wrapLines(g, $("pnote").value.trim() || "(no commentary written)", pw);
  const lh = 34;
  lines.forEach(line => {
    if (y + lh > H - M - 40) { g = page(); y = M; g.font = "400 23px Inter, Segoe UI, Nirmala UI, sans-serif"; g.fillStyle = ink; }
    g.fillText(line, M, y + 24); y += lh;
  });
  // every page: where the prices came from and how fresh, and that this is not advice
  const src = (MD && MD.source && MD.source.label) || "Delayed · Yahoo · ~15 min";
  pages.forEach((c, i) => {
    const gg = c.getContext("2d"); gg.fillStyle = mute; gg.font = "400 18px Inter, Segoe UI, sans-serif";
    gg.fillText(`Prices: ${src} · made ${when} IST · my own notes, not investment advice`, M, H - 62);
    gg.fillText(`${MSYM} · page ${i + 1} of ${pages.length}`, M, H - 36);
  });
  return pages;
}
let TOAST = 0;
function toast(text) {
  $("toast").textContent = text; $("toast").style.display = "block";
  clearTimeout(TOAST); TOAST = setTimeout(() => { $("toast").style.display = "none"; }, 7000);
}
async function exportPdf() {
  if (!MD || !KC.ready) return;
  const say = (t, cls) => { $("ppdfmsg").textContent = t; $("ppdfmsg").className = cls; toast(t); };
  const btns = [$("ppdf"), $("ppdftop")]; btns.forEach(b => { b.disabled = true; }); say("Making the PDF…", "muted");
  try {
    const pages = (await reportPages()).map(c => c.toDataURL("image/jpeg", 0.9));
    const r = await jpost("/api/ps/pdf", {symbol: MSYM, pages, open: SQ.get("noopen") !== "1"});
    if (!r.ok) throw new Error(r.error || "not saved");
    say(`Saved to ${r.path}${r.opened ? " and opened" : ""}.`, "up");
  } catch (e) { say("The PDF was not made: " + (e.message || e), "down"); }
  btns.forEach(b => { b.disabled = false; });
}
$("ppdf").onclick = $("ppdftop").onclick = exportPdf;

// ---------------------------------------------------------------------------------------------- start
(async () => {
  try { const p = await jget("/api/ps/pine"); window.PINE_EXAMPLE = p.example || ""; window.SETUP_EXAMPLE = p.setup_example || ""; PINE.list = p.scripts || []; PINE.ready = true; } catch (e) {}
  await prefLoad();
  indButton(); toolbar();
  await pineList();
  const sym = (SQ.get("sym") || "").toUpperCase().replace(/[^A-Z0-9&_\-^.]/g, "");
  const tf = SQ.get("tf");
  if (SQ.get("trades") === "1") LAY.trades = true;
  const look = /^pine:(\d+)$/.exec(SQ.get("strat") || "");                 // from STOCKS IN RADAR: this indicator is on for this look, whatever was saved
  if (look) { if (PINE.list.some(s => s.id === +look[1])) PINE.on.add(+look[1]); bar(); }
  else if (SQ.get("strat") && SQ.get("strat") !== "new") { TSTRAT = SQ.get("strat"); LAY.trades = true; }       // one that is not in the list: the usual system
  const change = /^edit:/.test(TSTRAT); if (change) TSTRAT = TSTRAT.slice(5) || "candidate";       // from the dashboard's list: "Change this strategy"
  if (SQ.get("strat") === "new") setTimeout(() => pineOpen(null, true), 0);
  if (!sym) { $("mname").textContent = "No stock chosen"; return; }
  MSYM = sym;
  MTF = tf || (TSTRAT === AI_KEY ? "5m" : isIdx(sym) ? "5m" : "1d");
  loadChart();
  if (change) builtinEdit(false);
  clearInterval(MQ); MQ = setInterval(liveCandle, 3000);
})();
