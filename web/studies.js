// The stock chart's indicators: the list to add from, the ones on the chart, and the settings box of each (Inputs, Style,
// Visibility, Defaults), as traders know it from TradingView. Loaded before stockwin.js, which holds PREFS, KC's page and
// the Pine scripts; everything here is used once those are ready. The choices are kept by the engine (ps/chartprefs.py).
"use strict";
const SOURCE_NAMES = {open: "Open", high: "High", low: "Low", close: "Close", hl2: "HL2 (high + low) / 2", hlc3: "HLC3", ohlc4: "OHLC4", hlcc4: "HLCC4", volume: "Volume"};
const SPANS = [["minutes", "Minutes"], ["hours", "Hours"], ["days", "Days"], ["weeks", "Weeks"], ["months", "Months"]];
const spanOf = tf => tf === "1wk" || /^\d+wk$/.test(tf) ? "weeks" : /^\d+mo$/.test(tf) ? "months" : /^\d+d$/.test(tf) ? "days" : /^(60m|\d+h)$/.test(tf) ? "hours" : "minutes";
const PLOT_TYPES = [["line", "Line"], ["stepline", "Step line"], ["area", "Area"], ["columns", "Columns"], ["histogram", "Histogram"], ["circles", "Circles"], ["cross", "Cross"]];
const STUDIES = () => PREFS.studies || (PREFS.studies = []);
const saveStudies = () => { indButton(); indApply(); prefSave({studies: STUDIES()}); };

// what is on a chart: one built-in study as the chart wants it
function studyLook(s) {
  const cat = KIND.CAT[s.kind], st = s.style || {}, i = KIND.inputs(s.kind, s.inputs);
  const args = cat.inputs.map(q => q.type === "select" && /None|^SMA$|^EMA$|SMMA|Session|Average True/.test(i[q.k]) ? "" : q.k === "off" && !i.off ? "" : /^(mlen|mdev)$/.test(q.k) && i.mtype === "None" ? "" : i[q.k]).filter(v => v !== "").join(" ");
  return {title: cat.short, args, overlay: !!cat.over, big: !!cat.big, tools: true, hidden: !!s.hidden || !!(s.spans && !s.spans.includes(spanOf(MTF))), label: !!s.label, values: s.values !== false, precision: s.precision,
    compute: bars => KIND.run(s.kind, bars, s.inputs),
    plots: cat.plots.map(p => { const q = st[p.k] || {}; return {k: p.k, title: p.title, type: q.type || p.type, on: q.on ?? p.on ?? true, c: p.c.map((c, n) => (q.c && q.c[n]) || c), op: q.op ?? p.op, linewidth: q.w || p.w, line: q.line || p.line}; }),
    hlines: (cat.levels || []).map(l => { const q = st[l.k] || {}; return {k: l.k, price: q.v ?? l.v, color: (q.c && q.c[0]) || l.c, on: q.on ?? true, op: q.op ?? 70, w: q.w || 1, style: q.line || "dashed"}; }),
    fills: (cat.fills || []).map(f => { const q = st[f.k] || {}; return {a: f.a, b: f.b, c: (q.c && q.c[0]) || f.c, c2: f.c2 && ((q.c && q.c[1]) || f.c2), op: q.op ?? f.op, on: q.on ?? f.on ?? true}; })};
}
// a Pine script's lines with what you changed in its settings box
function pineLook(id, d) {
  const g = (PREFS.pine_set || {})[id] || {}, st = g.style || {};
  d.plots.forEach((p, n) => {
    const q = st[p.title || "p" + n] || {}; p.c = [(q.c && q.c[0]) || p.color]; if (q.c && q.c[0]) p.colors = null;
    if (q.on === false) p.on = false; if (q.op != null) p.op = q.op; if (q.w) p.linewidth = q.w; if (q.type) p.type = q.type; if (q.line) p.line = q.line;
  });
  return Object.assign(d, {tools: true, hidden: !!g.hidden || !!(g.spans && !g.spans.includes(spanOf(MTF))), label: !!g.label, values: g.values !== false, precision: g.precision});
}
function indApply() {
  if (!KC.ready) return;
  const keep = new Set();
  STUDIES().forEach(s => { if (!KIND.CAT[s.kind]) return; keep.add("ind_" + s.id); KC.study("ind_" + s.id, studyLook(s)); });
  KC.studies("ind_").forEach(id => { if (!keep.has(id)) KC.unstudy(id); });
}
function indAdd(kind) {
  let n = 1; while (STUDIES().some(s => s.id === "s" + n)) n++;
  if (STUDIES().length >= 40) return toast("Forty indicators is the most one chart can hold.");
  STUDIES().push({id: "s" + n, kind, inputs: {}, style: {}, ...JSON.parse(JSON.stringify((PREFS.defaults || {})[kind] || {}))});
  saveStudies(); indMenu();
}

// ---------------------------------------------------------------------------------------------- the button and the menu
function indButton() {
  const on = STUDIES().filter(s => KIND.CAT[s.kind]), names = on.map(s => KIND.CAT[s.kind].name).join(", ");
  const types = [["candle_solid", "Candles"], ["candle_stroke", "Hollow candles"], ["ohlc", "Bars"], ["area", "Line"]];
  $("mind").innerHTML = `<button data-indmenu="1" class="${on.length ? "on" : ""}" aria-haspopup="menu" aria-expanded="${IND_OPEN}" title="${on.length ? "On: " + esc(names) : "Moving averages, RSI, MACD and more"}">Indicators${on.length ? ` (${on.length})` : ""} ▾</button>`
    + ` <span class="tctl" style="margin-left:0"><select id="ctype" title="Kind of candles">${types.map(([k, l]) => `<option value="${k}" ${k === (PREFS.type || "candle_solid") ? "selected" : ""}>${l}</option>`).join("")}</select></span>`;
}
let IND_FIND = "";
function indMenu(open) {
  if (open !== undefined) IND_OPEN = open;
  const el = $("imenu"), b = document.querySelector("#mind button[data-indmenu]");
  if (b) b.setAttribute("aria-expanded", IND_OPEN);
  if (!IND_OPEN) { el.style.display = "none"; IND_FIND = ""; return; }
  const keep = el.scrollTop, had = document.activeElement && document.activeElement.id === "indfind", q = IND_FIND.trim().toLowerCase(), groups = {};
  Object.entries(KIND.CAT).forEach(([k, c]) => { if (!q || (c.name + " " + c.short + " " + c.group).toLowerCase().includes(q)) (groups[c.group] = groups[c.group] || []).push([k, c]); });
  el.innerHTML = `<div class="ph"><b>Indicators</b><span class="muted">shown on every chart</span></div>`
    + STUDIES().filter(s => KIND.CAT[s.kind]).map(s => `<div class="pi on" data-row="${s.id}"><span class="nm${s.hidden ? " off" : ""}">${esc(KIND.CAT[s.kind].short)} <span class="muted">${esc(studyLook(s).args)}</span></span>
      <button type="button" data-act="eye" title="${s.hidden ? "Show" : "Hide"}" aria-label="${s.hidden ? "Show" : "Hide"} ${esc(KIND.CAT[s.kind].name)}">${s.hidden ? "○" : "◉"}</button><button type="button" data-act="set" title="Settings" aria-label="Settings of ${esc(KIND.CAT[s.kind].name)}">⚙</button><button type="button" data-act="off" title="Remove" aria-label="Remove ${esc(KIND.CAT[s.kind].name)}">✕</button></div>`).join("")
    + (STUDIES().length ? '<div class="pf"><span class="muted" style="font-size:12px">Double-click a line for its settings</span><button type="button" data-indoff="1">Remove all</button></div>' : "")
    + `<input type="search" id="indfind" placeholder="Search, then click to add" aria-label="Search indicators" value="${esc(IND_FIND)}">`
    + (Object.entries(groups).map(([g, l]) => `<div class="gh">${esc(g)}</div>` + l.map(([k, c]) => `<button type="button" class="add" data-add="${k}"><span>${esc(c.name)}</span><span class="muted">＋</span></button>`).join("")).join("") || '<div class="muted" style="padding:8px 6px;font-size:12px">Nothing by that name. You can write your own in the Pine menu.</div>');
  place(el, b); el.scrollTop = keep;
  if (had) { const f = $("indfind"); f.focus(); f.setSelectionRange(f.value.length, f.value.length); }
}
$("mind").addEventListener("click", e => { if (e.target.closest("button[data-indmenu]")) { indMenu(!IND_OPEN); if (IND_OPEN) $("indfind").focus(); } });
$("mind").addEventListener("change", e => { if (e.target.id === "ctype") { prefSave({type: e.target.value}); KC.setType(e.target.value); } });
$("imenu").addEventListener("input", e => { if (e.target.id === "indfind") { IND_FIND = e.target.value; indMenu(); } });
$("imenu").addEventListener("click", e => {
  const b = e.target.closest("button"); if (!b) return;
  if (b.dataset.add) return indAdd(b.dataset.add);
  if (b.dataset.indoff) { PREFS.studies = []; saveStudies(); return indMenu(); }
  if (b.dataset.act) studyDo("ind_" + b.closest("[data-row]").dataset.row, b.dataset.act);
});
// hide, settings or remove: from the menu, from the buttons beside the name on the chart, or a double click on the line
function studyDo(id, act) {
  const own = id.startsWith("pine_"), key = id.slice(id.indexOf("_") + 1);
  if (act === "set") { indMenu(false); return setOpen(id); }
  if (own) {
    if (act === "off") { PINE.on.delete(+key); pineSaveOn(); bar(); return pineRefresh(); }
    const g = {...(PREFS.pine_set || {})}; g[key] = {...g[key], hidden: !(g[key] || {}).hidden}; prefSave({pine_set: g}); return pineDraw();
  }
  if (act === "off") PREFS.studies = STUDIES().filter(s => s.id !== key);
  else STUDIES().forEach(s => { if (s.id === key) s.hidden = !s.hidden; });
  saveStudies(); if (IND_OPEN) indMenu();
}
KC.onTool(studyDo);

// ---------------------------------------------------------------------------------------------- the settings box
let SET = null;                                                      // {id, tab, was: to go back to on Cancel, now, spec}
function hexOf(c) {                                                  // any colour as #rrggbb, for the colour box
  const g = hexOf.g || (hexOf.g = document.createElement("canvas").getContext("2d", {willReadFrequently: true}));
  g.clearRect(0, 0, 1, 1); g.fillStyle = String(c || "").startsWith("--") ? CV(c) : c || CV("--ink"); g.fillRect(0, 0, 1, 1);
  return "#" + [...g.getImageData(0, 0, 1, 1).data].slice(0, 3).map(v => v.toString(16).padStart(2, "0")).join("");
}
function setSpec(id) {                                               // what the box offers, for a built-in study or a Pine script
  const own = id.startsWith("pine_") || id.startsWith("setup_"), key = id.slice(id.indexOf("_") + 1);
  if (!own) {
    const s = STUDIES().find(x => x.id === key); if (!s) return null;
    const c = KIND.CAT[s.kind];
    return {name: c.name, now: s, inputs: c.inputs.map(q => ({...q, key: q.k})), kind: s.kind,
      parts: [...c.plots.map(p => ({k: p.k, title: p.title, c: p.c, parts: p.parts, w: p.w, line: p.line, type: p.type, on: p.on ?? true, op: p.op ?? 100})),
        ...(c.levels || []).map(l => ({k: l.k, title: l.title, c: [l.c], w: 1, line: "dashed", on: true, op: 70, v: l.v})),
        ...(c.fills || []).map(f => ({k: f.k, title: f.title, c: f.c2 ? [f.c, f.c2] : [f.c], parts: f.c2 ? ["Rising", "Falling"] : null, on: f.on ?? true, op: f.op, fill: true}))]};
  }
  const r = id.startsWith("setup_") ? {inputs: (TR && TR.inputs) || [], plots: []} : PINE.res[key] || {}, s = PINE.list.find(x => x.id === +key); if (!s) return null;
  PREFS.pine_set = PREFS.pine_set || {}; PREFS.pine_set[key] = {inputs: {}, style: {}, ...PREFS.pine_set[key]};
  return {name: s.name, now: PREFS.pine_set[key], own: key, only: id.startsWith("setup_"),
    inputs: (r.inputs || []).map(inputRow),
    parts: (r.plots || []).filter(p => !p.hidden).map((p, n) => ({k: p.title || "p" + n, title: p.title || "Plot " + (n + 1), c: [p.color], w: p.linewidth || 1, line: "solid", type: p.type, on: true, op: 100}))};
}
const inputRow = q => ({key: q.key, label: q.title, group: q.group, def: q.value, tip: q.tooltip, min: q.minval, max: q.maxval, step: q.step,
  options: q.options || (q.type === "timeframe" ? TF_CHOICES : null),
  type: q.options || q.type === "timeframe" ? "select" : q.type === "price" ? "float" : /^(int|float|bool|source|color|time|text_area)$/.test(q.type) ? q.type : "text"});
const TF_CHOICES = [["", "Chart"], ["1", "1 minute"], ["3", "3 minutes"], ["5", "5 minutes"], ["15", "15 minutes"], ["30", "30 minutes"], ["60", "1 hour"], ["120", "2 hours"], ["240", "4 hours"], ["D", "1 day"], ["W", "1 week"], ["M", "1 month"], ["3M", "3 months"], ["12M", "12 months"]];
const IST_MS = 19800000;                                             // a time input is shown and typed in Indian time
const timeText = ms => isFinite(+ms) ? new Date(+ms + IST_MS).toISOString().slice(0, 16) : "";
function setDraft(b) {                                               // one of the app's own strategies: OK keeps your version, Cancel nothing
  SET = {id: "draft", tab: "in", was: "{}", spec: {name: b.name, now: {inputs: {}, style: {}}, only: true, draft: b, inputs: b.inputs.map(inputRow), parts: []}};
  setDraw(); $("setbox").style.display = "flex";
  const f = $("setbox").querySelector(".sb input,.sb select"); if (f) f.focus();
}
function setOpen(id) {
  const spec = setSpec(id); if (!spec) return;
  spec.now.inputs = spec.now.inputs || {}; spec.now.style = spec.now.style || {};
  SET = {id, spec, tab: spec.inputs.length ? "in" : "st", was: JSON.stringify(spec.now)};
  setDraw(); $("setbox").style.display = "flex";
  const f = $("setbox").querySelector(".sb input,.sb select"); if (f) f.focus();
}
function setLive() {                                                 // every change shows at once
  if (!SET || SET.spec.draft) return;
  if (SET.spec.only) return prefSave({pine_set: PREFS.pine_set}).then(() => tload());      // the engine runs a setup with its saved inputs (Cancel puts them back)
  if (SET.spec.own) return SET.tab === "in" ? pineRefresh() : pineDraw();
  indApply();
}
function setClose(ok) {
  if (!SET) return;
  const {spec, was, id} = SET;
  if (!ok) { Object.keys(spec.now).forEach(k => delete spec.now[k]); Object.assign(spec.now, JSON.parse(was)); }
  clearTimeout(SETT);
  if (spec.draft) {
    SET = null; $("setbox").style.display = "none"; $("setbox").innerHTML = "";
    if (!ok) return;
    const diff = Object.fromEntries(spec.inputs.filter(q => spec.now.inputs[q.key] !== undefined && spec.now.inputs[q.key] !== q.def).map(q => [q.key, spec.now.inputs[q.key]]));
    return Object.keys(diff).length ? builtinSave(spec.draft, diff) : toast("Nothing was changed.");
  }
  const kept = ok || spec.only ? prefSave(spec.own ? {pine_set: PREFS.pine_set} : {studies: STUDIES()}) : null;
  SET = null; $("setbox").style.display = "none"; $("setbox").innerHTML = "";
  if (spec.only) kept.then(() => tload()); else if (spec.own) pineRefresh(); else { indApply(); indButton(); }
}
function setDraw() {
  const {spec, tab, id} = SET, s = spec.now, el = $("setbox"), at = el.querySelector(".sb") ? el.querySelector(".sb").scrollTop : 0;
  const opt = (l, v) => l.map(o => { const [k, t] = Array.isArray(o) ? o : [o, o]; return `<option value="${esc(k)}" ${String(k) === String(v) ? "selected" : ""}>${esc(t)}</option>`; }).join("");
  const input = q => {
    const v = s.inputs[q.key] ?? q.def, a = `data-in="${esc(q.key)}" aria-label="${esc(q.label)}" ${q.tip ? `title="${esc(q.tip)}"` : ""}`;
    if (q.type === "bool") return `<input type="checkbox" ${a} ${v ? "checked" : ""}>`;
    if (q.type === "source") return `<select ${a}>${opt(Object.entries(SOURCE_NAMES), v)}</select>`;
    if (q.type === "select") return `<select ${a}>${opt(q.options.some(o => String(Array.isArray(o) ? o[0] : o) === String(v)) ? q.options : [...q.options, v], v)}</select>`;
    if (q.type === "time") return `<input type="datetime-local" ${a} value="${timeText(v)}">`;
    if (q.type === "text_area") return `<textarea rows="3" ${a}>${esc(v)}</textarea>`;
    if (q.type === "color") return `<input type="color" ${a} value="${hexOf(v)}">`;
    if (q.type === "text") return `<input type="text" ${a} value="${esc(v)}">`;
    return `<input type="number" ${a} value="${v}" ${q.min != null ? `min="${q.min}"` : ""} ${q.max != null ? `max="${q.max}"` : ""} step="${q.type === "int" ? 1 : q.step || "any"}">`;
  };
  const part = p => {
    const q = s.style[p.k] || {}, n = `data-part="${esc(p.k)}"`, name = esc(p.title);
    return `<div class="sr"><label class="ck"><input type="checkbox" ${n} data-f="on" ${q.on ?? p.on ? "checked" : ""}><span>${name}</span></label><span class="sc">`
      + p.c.map((c, i) => `<input type="color" ${n} data-f="c" data-i="${i}" value="${hexOf((q.c && q.c[i]) || c)}" title="${esc(p.parts ? p.parts[i] : "Colour")}" aria-label="${name}: ${esc(p.parts ? p.parts[i] : "colour")}">`).join("")
      + `<label class="op" title="Opacity"><input type="range" min="0" max="100" ${n} data-f="op" value="${q.op ?? p.op}" aria-label="${name}: opacity"></label>`
      + (p.fill ? "" : `<select ${n} data-f="w" title="Thickness" aria-label="${name}: thickness">${opt([[1, "1 px"], [2, "2 px"], [3, "3 px"], [4, "4 px"]], q.w || p.w)}</select><select ${n} data-f="line" title="Line style" aria-label="${name}: line style">${opt([["solid", "Solid"], ["dashed", "Dashed"], ["dotted", "Dotted"]], q.line || p.line)}</select>`)
      + (p.type ? `<select ${n} data-f="type" title="Drawn as" aria-label="${name}: drawn as">${opt(PLOT_TYPES, q.type || p.type)}</select>` : "")
      + (p.v != null ? `<input type="number" step="any" ${n} data-f="v" value="${q.v ?? p.v}" title="Level" aria-label="${name}: level">` : "") + "</span></div>";
  };
  let group = null;                                                   // inputs of a group stand under its name
  const heading = q => { const g = q.group || ""; if (g === group) return ""; group = g; return g ? `<div class="gh">${esc(g)}</div>` : ""; };
  const body = tab === "in" ? spec.inputs.map(q => heading(q) + `<div class="sr"><span>${esc(q.label)}</span>${input(q)}</div>`).join("") || '<div class="muted">This script has no inputs. Add input.int(...) or input.source(...) to it and they show here.</div>'
    : tab === "st" ? (spec.parts.map(part).join("") || '<div class="muted">Nothing to style: this script draws no lines.</div>') + `<div class="gh">Values</div>
      <div class="sr"><span>Precision</span><select data-out="precision">${opt([["", "Default"], [0, "1"], [1, "1.0"], [2, "1.00"], [3, "1.000"], [4, "1.0000"]], s.precision ?? "")}</select></div>
      <div class="sr"><label class="ck"><input type="checkbox" data-out="label" ${s.label ? "checked" : ""}><span>Labels on price scale</span></label></div>
      <div class="sr"><label class="ck"><input type="checkbox" data-out="values" ${s.values !== false ? "checked" : ""}><span>Values beside the name</span></label></div>`
    : '<div class="muted" style="margin-bottom:6px">Show this indicator on charts of:</div>' + SPANS.map(([k, l]) => `<div class="sr"><label class="ck"><input type="checkbox" data-span="${k}" ${!s.spans || s.spans.includes(k) ? "checked" : ""}><span>${l}</span></label></div>`).join("");
  el.innerHTML = `<div class="sh"><b>${esc(spec.name)}</b><button type="button" data-do="cancel" aria-label="Close">✕</button></div>
    <div class="st" role="tablist">${[["in", "Inputs"], ["st", "Style"], ["vi", "Visibility"]].filter(([k]) => !spec.only || k === "in").map(([k, l]) => `<button type="button" role="tab" aria-selected="${tab === k}" class="${tab === k ? "on" : ""}" data-tab="${k}">${l}</button>`).join("")}</div>
    <div class="sb">${spec.draft ? '<div class="muted" style="font-size:12px;margin-bottom:6px">Your changes are kept as your own version. The app\'s original stays in the list.</div>' : ""}${body}</div>
    <div class="sf"><button type="button" data-do="reset">Reset settings</button>${spec.kind ? '<button type="button" data-do="default" title="New ones of this kind start like this">Save as default</button>' : ""}<span style="flex:1"></span><button type="button" data-do="cancel">Cancel</button><button type="button" data-do="ok" class="on">${spec.draft ? "Save my version" : "OK"}</button></div>`;
  el.querySelector(".sb").scrollTop = at;
}
$("setbox").addEventListener("click", e => {
  const b = e.target.closest("button"); if (!b || !SET) return;
  if (b.dataset.tab) { SET.tab = b.dataset.tab; return setDraw(); }
  const act = b.dataset.do, s = SET.spec.now;
  if (act === "ok") setClose(true);
  if (act === "cancel") setClose(false);
  if (act === "reset") { ["precision", "label", "values", "spans", "hidden"].forEach(k => delete s[k]); s.inputs = {}; s.style = {}; if (SET.spec.kind && (PREFS.defaults || {})[SET.spec.kind]) { const d = {...PREFS.defaults}; delete d[SET.spec.kind]; prefSave({defaults: d}); } setDraw(); if (SET.spec.own && !SET.spec.only) pineRefresh(); else setLive(); }
  if (act === "default") { const {id, kind, hidden, ...rest} = s; prefSave({defaults: {...(PREFS.defaults || {}), [kind]: JSON.parse(JSON.stringify(rest))}}); toast(`New ${SET.spec.name} indicators start with these settings.`); }
});
function setFix(t) {                                                // a number outside what the indicator takes: put right, and said
  if (!SET || t.type !== "number" || t.dataset.in == null || t.value === "") return;
  const q = SET.spec.inputs.find(x => x.key === t.dataset.in); if (!q) return;
  let v = +t.value;
  if (q.type === "int") v = Math.round(v);
  if (q.min != null) v = Math.max(+q.min, v);
  if (q.max != null) v = Math.min(+q.max, v);
  if (v === +t.value) return;
  const span = q.min != null && q.max != null ? `from ${q.min} to ${q.max}` : q.min != null ? `${q.min} or more` : q.max != null ? `${q.max} or less` : "a whole number";
  t.value = v; SET.spec.now.inputs[q.key] = v; toast(`${q.label} must be ${span}: set to ${v}.`);
  clearTimeout(SETT); SETT = setTimeout(setLive, 30);
}
$("setbox").addEventListener("change", e => setFix(e.target));
let SETT = 0;
$("setbox").addEventListener("input", e => {
  if (!SET) return;
  const t = e.target, d = t.dataset, s = SET.spec.now, value = t.type === "checkbox" ? t.checked : t.type === "number" || t.type === "range" ? (t.value === "" ? null : +t.value)
    : t.type === "datetime-local" ? (t.value ? Date.parse(t.value + "+05:30") : null) : t.value;
  if (value === null) return;
  if (d.in != null) s.inputs[d.in] = value;
  else if (d.part != null) {
    const p = SET.spec.parts.find(x => x.k === d.part), q = s.style[d.part] = {...s.style[d.part]};
    if (d.f === "c") { q.c = [...(q.c || p.c.map(() => null))]; q.c[+d.i] = value; } else q[d.f] = d.f === "w" ? +value : value;
  } else if (d.out === "precision") { if (value === "") delete s.precision; else s.precision = +value; }
  else if (d.out) s[d.out] = value;
  else if (d.span) { const all = SPANS.map(x => x[0]), set = new Set(s.spans || all); if (value) set.add(d.span); else set.delete(d.span); s.spans = all.filter(k => set.has(k)); if (s.spans.length === all.length) delete s.spans; }
  clearTimeout(SETT); SETT = setTimeout(setLive, SET.spec.own ? 300 : 30);
});
$("setbox").addEventListener("keydown", e => { if (e.key === "Enter" && e.target.tagName !== "BUTTON") { e.preventDefault(); setFix(e.target); setClose(true); } });
