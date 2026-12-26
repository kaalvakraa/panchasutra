// The stock chart, on KLineChart (web/vendor, Apache-2.0). Everything the page does with the chart goes through KC:
// candles, the live candle, lines, studies (VWAP and your Pine indicators), built-in indicators and drawings.
"use strict";
const KC = (() => {
  const K = klinecharts, MAIN = "candle_pane", BASE_H = 460, PANE_H = 120;
  const PERIOD = {"1m": ["minute", 1], "3m": ["minute", 3], "5m": ["minute", 5], "15m": ["minute", 15], "30m": ["minute", 30],
                  "60m": ["hour", 1], "2h": ["hour", 2], "4h": ["hour", 4], "1d": ["day", 1], "1wk": ["week", 1], "1mo": ["month", 1]};
  const FONT = "JetBrains Mono, Consolas, monospace";
  const inr = (v, d = 2) => v == null || !isFinite(v) ? "–" : Number(v).toLocaleString("en-IN", {minimumFractionDigits: d, maximumFractionDigits: d});
  const short = v => { const a = Math.abs(+v); return !isFinite(a) ? "–" : a >= 1e7 ? (v / 1e7).toFixed(2) + " Cr" : a >= 1e5 ? (v / 1e5).toFixed(2) + " L" : a >= 1e3 ? (v / 1e3).toFixed(1) + "K" : String(Math.round(v * 100) / 100); };

  const IST = o => new Intl.DateTimeFormat("en-IN", {timeZone: "Asia/Kolkata", ...o});
  const F = {year: IST({year: "numeric"}), month: IST({month: "short", year: "2-digit"}), day: IST({day: "numeric", month: "short"}), time: IST({hour: "2-digit", minute: "2-digit", hour12: false}), full: IST({day: "numeric", month: "short", year: "numeric"})};
  const when = ({timestamp: t, template: f, type: w}) => {           // 21 Dec, 09:15: Indian time everywhere
    if (w !== "xAxis") return F.full.format(t) + (/^\d*(d|wk|mo)$/.test(shown.split("|")[1] || "") ? "" : " " + F.time.format(t));
    return (f === "YYYY" ? F.year : f === "YYYY-MM" ? F.month : f === "MM-DD" ? F.day : F.time).format(t);
  };

  let chart = null, box = null, bars = [], feed = null, C = {}, type = "candle_solid", levels = () => [], room = 6;
  const at = new Map(), PAINT = new Map();                       // time in seconds -> candle; -> a colour a script asked for

  // ------------------------------------------------------------------------------------------------ the look
  function styles() {
    const text = {color: C.muted, family: FONT, size: 12}, line = {color: C.chartLine};
    const paint = ({current: k}) => {
      const c = (k && PAINT.get(k.timestamp / 1000)) || (k && k.close < k.open ? C.down : C.up);
      return {color: c, borderColor: c, wickColor: c};
    };
    return {
      grid: {horizontal: {color: C.chartGrid, style: "solid"}, vertical: {color: C.chartGrid, style: "solid"}},
      candle: {
        type, bar: PAINT.size ? paint : {upColor: C.up, downColor: C.down, noChangeColor: C.up, upBorderColor: C.up, downBorderColor: C.down, noChangeBorderColor: C.up, upWickColor: C.up, downWickColor: C.down, noChangeWickColor: C.up},
        area: {lineColor: C.blue, lineSize: 2, value: "close", backgroundColor: [{offset: 0, color: "rgba(59,91,219,.02)"}, {offset: 1, color: "rgba(59,91,219,.18)"}], point: {show: false}},
        priceMark: {high: {show: false}, low: {show: false}, last: {upColor: C.up, downColor: C.down, noChangeColor: C.up, text: {family: FONT, size: 12}}},
        tooltip: {title: {show: false}, legend: {...text, template: legend}, offsetTop: 4},
      },
      indicator: {tooltip: {title: {...text, showParams: true}, legend: text}, lastValueMark: {show: false}},
      xAxis: {axisLine: line, tickLine: {show: false}, tickText: text},
      yAxis: {axisLine: line, tickLine: {show: false}, tickText: text},
      separator: {color: C.chartLine, activeBackgroundColor: "rgba(59,91,219,.12)"},
      crosshair: {horizontal: {line: {color: C.guide}, text: {family: FONT, size: 12, backgroundColor: C.ink, color: C.chartBg, borderColor: C.ink}},
                  vertical: {line: {color: C.guide}, text: {family: FONT, size: 12, backgroundColor: C.ink, color: C.chartBg, borderColor: C.ink}}},
      overlay: {point: {color: C.blue, borderColor: "rgba(59,91,219,.25)", activeColor: C.blue, activeBorderColor: "rgba(59,91,219,.35)"}, line: {color: C.blue, size: 1.5},
                rect: {color: "rgba(59,91,219,.12)", borderColor: C.blue}, text: {color: CV("--x-ffffff"), backgroundColor: C.blue, borderColor: C.blue, family: FONT, size: 12}},
    };
  }
  function legend({prev, current: k}) {
    if (!k) return [];
    const col = k.close < k.open ? C.down : C.up, one = (t, v, c) => ({title: {text: t + " ", color: C.muted}, value: {text: v, color: c || C.ink}});
    const chg = prev ? (k.close / prev.close - 1) * 100 : null;
    return [one("O", inr(k.open)), one("H", inr(k.high)), one("L", inr(k.low)), one("C", (k.close < k.open ? "▼ " : "▲ ") + inr(k.close), col),
      ...(chg == null ? [] : [one("", (chg > 0 ? "+" : "") + chg.toFixed(2) + "%", chg < 0 ? C.down : C.up)]), ...(k.volume ? [one("V", short(k.volume))] : [])];
  }

  // ------------------------------------------------------------------------------------------------ open, data, live candle
  function open(el, colours) {
    if (chart) return;
    C = colours; box = el;
    chart = K.init(el, {
      timezone: "Asia/Kolkata", hotkey: {enabled: false}, styles: styles(), layout: {barSpaceLimit: {min: 1, max: 60}, pane: {minHeight: 60}},
      thousandsSeparator: {format: v => { const m = /^(-?)(\d+)(\.\d+)?$/.exec(String(v)); return m ? m[1] + Number(m[2]).toLocaleString("en-IN") + (m[3] || "") : String(v); }},
      decimalFold: {format: v => String(v)}, formatter: {formatBigNumber: short, formatDate: when},
    });
    chart.setDataLoader({getBars: ({type: t, callback}) => callback(t === "init" ? bars : [], false),
                         subscribeBar: ({callback}) => { feed = callback; }, unsubscribeBar: () => { feed = null; }});
    chart.overrideYAxis({paneId: MAIN, createRange: ({defaultRange: r}) => {       // a live trade's stop and target stay in sight
      const lv = levels().filter(v => v != null && isFinite(v)); if (!lv.length) return r;
      const lo = Math.min(r.from, ...lv), hi = Math.max(r.to, ...lv);
      return {...r, from: lo, to: hi, range: hi - lo, realFrom: lo, realTo: hi, realRange: hi - lo, displayFrom: lo, displayTo: hi, displayRange: hi - lo};
    }});
    new ResizeObserver(() => chart.resize()).observe(el);
    chart.subscribeAction("onIndicatorTooltipFeatureClick", d => { const id = d && d.indicator && d.indicator.id; if (id) setTimeout(() => tool(id, d.feature.id), 0); });
    el.addEventListener("dblclick", e => { const id = hit(e); if (id) tool(id, "set"); });
  }
  const bar = c => ({timestamp: c.time * 1000, open: c.open, high: c.high, low: c.low, close: c.close, volume: c.volume || 0});
  let shown = "";
  function load(sym, tf, candles) {
    bars = candles.map(bar); at.clear(); candles.forEach(c => at.set(c.time, c)); PAINT.clear();
    const [t, span] = PERIOD[tf] || PERIOD["1d"], key = sym + "|" + tf;
    if (key === shown) { chart.resetData(); return; }
    shown = key;
    chart.setSymbol({ticker: sym, pricePrecision: 2, volumePrecision: 0});
    chart.setPeriod({type: t, span});
  }
  function update(c) { at.set(c.time, c); if (feed) feed(bar(c)); }
  function paint(colours) {                                        // candle colours a script asked for (barcolor)
    const had = PAINT.size; PAINT.clear(); colours.forEach((c, t) => PAINT.set(t, c));
    if (had || PAINT.size) chart.setStyles(styles());
  }
  function theme(colours) { C = colours; if (chart) chart.setStyles(styles()); }
  function setType(t) { type = t; if (chart) chart.setStyles(styles()); }

  // ------------------------------------------------------------------------------------------------ where things are on screen
  const px = p => chart.convertToPixel(p, {paneId: MAIN});
  const x = time => at.has(time) ? px({timestamp: time * 1000}).x : null;          // null: no such candle on this chart
  const xi = i => px({dataIndex: i}).x;
  const y = price => price == null ? null : px({value: price}).y;
  const size = () => chart.getSize(MAIN, "main") || {width: 0, height: 0};
  const width = () => size().width, height = () => size().height;
  const range = () => chart.getVisibleRange();
  function view(from, to) {                                        // show the candles from one index to another
    const w = width(); if (!w) return;
    chart.setBarSpace(Math.min(60, Math.max(1, w / Math.max(5, to - from))));
    chart.scrollToDataIndex(to);
  }
  function setRoom(n) {                                            // empty candles kept free on the right
    if (n === room) return; room = n;
    const r = range(); if (r.realTo >= bars.length - 1) chart.setOffsetRightDistance(n * chart.getBarSpace().bar);
  }

  // ------------------------------------------------------------------------------------------------ price lines (PDH, your plan)
  // names of lines close to each other stand side by side: each looks at the lines drawn before it (d.before, prices)
  const column = (d, mine) => {
    let left = 0;
    for (const [price, name] of d.before || []) { const o = y(price); if (o != null && Math.abs(o - mine) < 15) left += name.length * 8 + 14; }
    return left;
  };
  K.registerOverlay({
    name: "psLine", totalStep: 2, needDefaultPointFigure: false, needDefaultXAxisFigure: false, needDefaultYAxisFigure: false,
    createPointFigures: ({overlay: o, coordinates: [p], bounding: b}) => {
      const d = o.extendData, out = [{type: "line", ignoreEvent: true, attrs: {coordinates: [{x: 0, y: p.y}, {x: b.width, y: p.y}]}, styles: {style: d.dash ? "dashed" : "solid", dashedValue: [5, 4], size: d.width || 1, color: d.color}}];
      if (d.title) out.push({type: "text", ignoreEvent: true, attrs: {x: b.width - 4 - column(d, p.y), y: p.y - 2, text: d.title, align: "right", baseline: "bottom"},
        styles: {color: d.color, backgroundColor: "transparent", borderColor: "transparent", size: 12, weight: 600, family: FONT, paddingLeft: 2, paddingRight: 2, paddingTop: 0, paddingBottom: 0}});
      return out;
    },
    createYAxisFigures: ({overlay: o, coordinates: [p]}) => ({type: "text", ignoreEvent: true, attrs: {x: 0, y: p.y, text: inr(o.points[0].value), align: "left", baseline: "middle"},
      styles: {color: CV("--x-ffffff"), backgroundColor: o.extendData.color, borderColor: o.extendData.color, size: 12, family: FONT}}),
  });
  const line = (price, d) => chart.createOverlay({name: "psLine", groupId: "lines", lock: true, points: [{value: +price}], extendData: d});
  const unline = id => chart.removeOverlay({id});

  // ------------------------------------------------------------------------------------------------ studies: indicators, built in and your own
  // d: {title, args, overlay, plots: [{k, title, type, c: [colours], op, linewidth, line: solid | dashed | dotted, on, data, colors}],
  //     hlines: [{k, price, color, style, w, op, on}], fills: [{a, b, c, c2, op, on}], compute(candles) or times (seconds) with each
  //     plot's data, hidden, label: values on the price scale, values: values in the legend, precision, big: 1.2 L, tools: legend buttons}
  // A colour is "--name" (the theme's, light or dark) or your own.
  const STUDY = new Map();                                          // id -> what to draw. Kept here: the library copies what it is given, and a Map does not survive that
  let turn = 0, tool = () => {};
  const paintOf = c => String(c || "").startsWith("--") ? CV(c) : c;
  const DASH = {solid: [], dashed: [6, 4], dotted: [1.5, 3]};
  const plotColour = (d, p, n, i) => (p.colors && p.colors[i]) || paintOf(p.c[(d.pick && d.pick[n] && d.pick[n][i]) || 0] || p.c[0]);
  function drawStudy({ctx, chart: ch, indicator: ind, bounding: b, xAxis, yAxis}) {
    const d = STUDY.get(ind.id); if (!d || d.hidden) return true;
    const size = ind.result.length, vis = ch.getVisibleRange(), a = Math.max(0, vis.realFrom - 1), more = vis.realTo >= size - 1 ? Math.max(0, ...d.vals.map(v => v.length - size)) : 0;
    const z = Math.min(size, vis.realTo + 1) + more, X = i => xAxis.convertToPixel(i), Y = v => yAxis.convertToPixel(v), half = Math.max(.5, ch.getBarSpace().halfGapBar);
    ctx.save(); ctx.lineJoin = "round";
    const at = k => { const n = d.plots.findIndex(p => p.k === k); if (n >= 0) return i => d.vals[n][i]; const h = d.hlines.find(q => q.k === k); return () => h && h.price; };
    (d.fills || []).filter(f => f.on !== false).forEach(f => {
      const A = at(f.a), B = at(f.b); ctx.globalAlpha = f.op / 100;
      for (let i = a + 1; i < z; i++) {
        const p = A(i - 1), q = A(i), r = B(i), t = B(i - 1); if (p == null || q == null || r == null || t == null) continue;
        ctx.fillStyle = paintOf(f.c2 && q < r ? f.c2 : f.c); ctx.beginPath(); ctx.moveTo(X(i - 1), Y(p)); ctx.lineTo(X(i) + .4, Y(q)); ctx.lineTo(X(i) + .4, Y(r)); ctx.lineTo(X(i - 1), Y(t)); ctx.fill();
      }
    });
    d.hlines.filter(h => h.on !== false).forEach(h => {
      const yy = Y(h.price); ctx.globalAlpha = (h.op ?? 100) / 100; ctx.strokeStyle = paintOf(h.color); ctx.lineWidth = h.w || 1; ctx.setLineDash(DASH[h.style] || DASH.dashed);
      ctx.beginPath(); ctx.moveTo(0, yy); ctx.lineTo(b.width, yy); ctx.stroke();
    });
    d.plots.forEach((p, n) => {
      if (p.on === false) return;
      const V = i => d.vals[n][i], col = i => plotColour(d, p, n, i), w = Math.max(1, Math.min(4, p.linewidth || 1)), op = (p.op ?? 100) / 100;
      ctx.setLineDash(DASH[p.line] || (p.dash ? DASH.dashed : [])); ctx.lineWidth = w; ctx.globalAlpha = op;
      if (p.type === "histogram" || p.type === "columns") {
        const y0 = Math.max(0, Math.min(b.height, Y(0))), wide = p.type === "columns" ? half : Math.min(half, w);
        for (let i = a; i < z; i++) { const v = V(i); if (v == null) continue; const yy = Y(v); ctx.fillStyle = col(i); ctx.fillRect(X(i) - wide, Math.min(yy, y0), wide * 2, Math.max(1, Math.abs(yy - y0))); }
        return;
      }
      if (p.type === "circles" || p.type === "cross") {
        for (let i = a; i < z; i++) {
          const v = V(i); if (v == null) continue; const xx = X(i), yy = Y(v), r = Math.max(1.5, w + .5);
          if (p.type === "cross") { ctx.strokeStyle = col(i); ctx.setLineDash([]); ctx.beginPath(); ctx.moveTo(xx - r, yy); ctx.lineTo(xx + r, yy); ctx.moveTo(xx, yy - r); ctx.lineTo(xx, yy + r); ctx.stroke(); }
          else { ctx.fillStyle = col(i); ctx.beginPath(); ctx.arc(xx, yy, r, 0, 7); ctx.fill(); }
        }
        return;
      }
      if (p.type === "area") {
        ctx.globalAlpha = op * .15;
        for (let i = a + 1; i < z; i++) { const v = V(i), u = V(i - 1); if (v == null || u == null) continue; ctx.fillStyle = col(i); ctx.beginPath(); ctx.moveTo(X(i - 1), b.height); ctx.lineTo(X(i - 1), Y(u)); ctx.lineTo(X(i), Y(v)); ctx.lineTo(X(i), b.height); ctx.fill(); }
        ctx.globalAlpha = op;
      }
      // one stroke for each run of a colour, so dashes and see-through lines stay even; a gap stays a gap
      let now = null;
      for (let i = a + 1; i < z; i++) {
        const v = V(i), u = V(i - 1), c = v == null || u == null ? null : col(i);
        if (c !== now) { if (now) ctx.stroke(); now = c; if (c) { ctx.strokeStyle = c; ctx.beginPath(); ctx.moveTo(X(i - 1), Y(u)); } }
        if (!c) continue;
        if (p.type === "stepline") ctx.lineTo(X(i), Y(u));
        ctx.lineTo(X(i), Y(v));
      }
      if (now) ctx.stroke();
    });
    ctx.restore();
    return true;
  }
  const button = (id, code, title) => ({id, title, position: "middle", marginLeft: 6, marginTop: 5, marginRight: 0, marginBottom: 0, paddingLeft: 2, paddingTop: 1, paddingRight: 2, paddingBottom: 1, size: 13,
    color: C.muted, activeColor: C.ink, backgroundColor: "transparent", activeBackgroundColor: C.chartGrid, type: "icon_font", content: {code, family: "Segoe UI Symbol, Segoe UI, sans-serif"}});
  K.registerIndicator({
    name: "PS_STUDY", shortName: "", figures: [], precision: 2, shouldUpdate: () => ({calc: true, draw: true}),
    calc: (list, ind) => {
      const d = STUDY.get(ind.id); if (!d) return list.map(() => ({}));
      if (d.compute) { const r = d.compute(list); d.vals = d.plots.map(p => r[p.k] || []); d.pick = d.plots.map(p => r[p.k + "#"] || null); }
      else { d.vals = d.plots.map(p => list.map(k => { const i = d.where.get(k.timestamp); return i == null ? null : p.data[i]; })); }
      const fixed = {}; d.hlines.forEach((h, n) => { if (h.on !== false) fixed["h" + n] = h.price; });
      return list.map((_, i) => { const o = {...fixed}; if (!d.hidden) d.plots.forEach((p, n) => { const v = d.vals[n][i]; if (p.on !== false && v != null) o["p" + n] = v; }); return o; });
    },
    draw: drawStudy,
    createTooltipDataSource: ({indicator: ind, crosshair: c}) => {
      const d = STUDY.get(ind.id) || {title: "", plots: [], vals: []}, last = ind.result.length - 1, i = c.dataIndex == null ? last : Math.min(c.dataIndex, last), many = d.plots.filter(p => p.on !== false).length > 1;
      const legends = d.hidden || d.values === false ? [] : d.plots.map((p, n) => {
        const v = (d.vals[n] || [])[i], col = plotColour(d, p, n, i);
        return p.on === false || (d.compute && !(d.vals[n] || []).length) ? null : {title: {text: many && !/^Plot \d+$/.test(p.title || "") ? p.title + " " : "", color: col}, value: {text: v == null ? "–" : d.big || Math.abs(v) >= 1e6 ? short(v) : inr(v, d.precision ?? 2), color: col}};
      }).filter(Boolean);
      return {name: d.title + (d.hidden ? " (hidden)" : ""), calcParamsText: d.args ? " " + d.args : "", legends, features: d.tools ? [button("eye", d.hidden ? "○" : "◉"), button("set", "⚙"), button("off", "✕")] : []};
    },
  });
  const paneOf = id => { const i = chart.getIndicators({id})[0]; return i ? i.paneId : null; };
  function study(id, d) {
    d.hlines = d.hlines || []; d.vals = d.plots.map(() => []);
    d.plots.forEach(p => { p.c = p.c || [p.color]; });
    if (!d.compute) d.where = new Map(d.times.map((t, i) => [t * 1000, i]));
    if (d.plots.some(p => p.colors) && d.times) { const w = d.where, all = bars.map(k => w.get(k.timestamp)); d.plots.forEach(p => { if (p.colors) { const own = p.colors; p.colors = all.map(i => i == null ? null : own[i]); } }); }
    const shown = d.plots.map((p, n) => [p, n]).filter(([p]) => p.on !== false && !d.hidden), lines = d.hlines.map((h, n) => [h, n]).filter(([h]) => h.on !== false);
    const figures = [...shown.map(([p, n]) => ({key: "p" + n, type: "line", styles: ({data} = {}) => ({color: plotColour(d, p, n, Math.max(0, d.vals[n].length - 1))})})), ...lines.map(([, n]) => ({key: "h" + n}))];       // these keys set the scale
    const own = "pane_" + id, pane = paneOf(id), want = d.overlay ? MAIN : own;
    STUDY.set(id, d);
    const ind = {name: "PS_STUDY", id, shortName: d.title, figures, extendData: ++turn, precision: d.precision ?? 2, shouldFormatBigNumber: !!d.big,
      styles: {lastValueMark: {show: !!d.label && !d.hidden, text: {show: true, style: "fill", color: CV("--x-ffffff"), size: 11, family: FONT, weight: "normal", borderStyle: "solid", borderSize: 0, borderDashedValue: [2, 2], borderColor: "transparent", borderRadius: 2, paddingLeft: 4, paddingRight: 4, paddingTop: 2, paddingBottom: 2}}}};
    if (pane === want) { chart.overrideIndicator(ind); return; }
    if (pane) chart.removeIndicator({id});
    chart.createIndicator({...ind, paneId: want}, d.overlay);
    if (!d.overlay) chart.setPaneOptions({id: own, height: PANE_H, minHeight: 60});
    fit();
  }
  function unstudy(id) { STUDY.delete(id); if (paneOf(id)) { chart.removeIndicator({id}); fit(); } }
  const studies = prefix => chart.getIndicators({name: "PS_STUDY"}).map(i => i.id).filter(i => i.startsWith(prefix));
  function hit(e) {                                                 // the study whose line is under the mouse
    const r = box.getBoundingClientRect(), x0 = e.clientX - r.left, y0 = e.clientY - r.top; let best = null, near = 7;
    chart.getIndicators({name: "PS_STUDY"}).forEach(ind => {
      const d = STUDY.get(ind.id); if (!d || d.hidden || !d.tools) return;
      const i = chart.convertFromPixel([{x: x0}], {paneId: ind.paneId})[0].dataIndex; if (i == null) return;
      d.plots.forEach((p, n) => {
        const v = d.vals[n][i]; if (p.on === false || v == null) return;
        const y = chart.convertToPixel([{dataIndex: i, value: v}], {paneId: ind.paneId, absolute: true})[0].y, dist = Math.abs(y - y0);
        if (dist < near) { near = dist; best = ind.id; }
      });
    });
    return best;
  }
  function fit() {                                                 // room for every panel under the price
    const n = new Set(chart.getIndicators().map(i => i.paneId).filter(p => p !== MAIN)).size, h = BASE_H + n * PANE_H, host = box.parentElement;
    if (host.style.height !== h + "px") { host.style.height = h + "px"; chart.resize(); }
  }

  // ------------------------------------------------------------------------------------------------ drawings
  const boxOf = ([a, b]) => ({x: Math.min(a.x, b.x), y: Math.min(a.y, b.y), width: Math.abs(b.x - a.x), height: Math.abs(b.y - a.y)});
  K.registerOverlay({name: "psRect", totalStep: 3, needDefaultPointFigure: true, needDefaultXAxisFigure: true, needDefaultYAxisFigure: true,
    createPointFigures: ({coordinates: c}) => c.length < 2 ? [] : {type: "rect", attrs: boxOf(c), styles: {style: "stroke_fill"}}});
  K.registerOverlay({name: "psText", totalStep: 2, needDefaultPointFigure: true, needDefaultXAxisFigure: false, needDefaultYAxisFigure: false,
    createPointFigures: ({overlay: o, coordinates: [p]}) => ({type: "text", attrs: {x: p.x, y: p.y, text: o.extendData || "", align: "left", baseline: "bottom"}})});
  // risk and reward: click the entry, the stop, then the target. Long or short follows from where the stop is.
  K.registerOverlay({name: "psRisk", totalStep: 4, needDefaultPointFigure: true, needDefaultXAxisFigure: false, needDefaultYAxisFigure: true,
    createPointFigures: ({overlay: o, coordinates: c}) => {
      if (c.length < 2) return [];
      const [e, s, t] = c, x0 = Math.min(...c.map(p => p.x)), w = Math.max(60, Math.max(...c.map(p => p.x)) - x0), out = [];
      const zone = (a, b, rgb) => out.push({type: "rect", attrs: {x: x0, y: Math.min(a, b), width: w, height: Math.abs(b - a)}, styles: {style: "fill", color: `rgba(${rgb},.18)`}});
      zone(e.y, s.y, C.downR); if (t) zone(e.y, t.y, C.upR);
      out.push({type: "line", attrs: {coordinates: [{x: x0, y: e.y}, {x: x0 + w, y: e.y}]}, styles: {color: C.muted, size: 1}});
      const [E, S, T] = o.points.map(p => p.value), risk = Math.abs(E - S), tag = (yy, text, bg, up) => out.push({type: "text", ignoreEvent: true, attrs: {x: x0 + w / 2, y: yy + (up ? -3 : 3), text, align: "center", baseline: up ? "bottom" : "top"}, styles: {color: CV("--x-ffffff"), backgroundColor: bg, borderColor: bg, size: 12, family: FONT}});
      if (risk) {
        tag(s.y, `Stop ${inr(S)} · ${(risk / E * 100).toFixed(2)}%`, C.down, s.y < e.y);
        if (t) tag(t.y, `Target ${inr(T)} · ${(Math.abs(T - E) / E * 100).toFixed(2)}% · 1 : ${(Math.abs(T - E) / risk).toFixed(2)}`, C.up, t.y < e.y);
      }
      return out;
    }});
  const TOOLS = ["segment", "rayLine", "straightLine", "horizontalStraightLine", "verticalStraightLine", "parallelStraightLine", "psRect", "fibonacciLine", "psRisk", "brush", "psText"];
  let magnet = false, busy = null, picked = null, silent = false, changed = () => {};
  const done = o => o.currentStep === -1;
  const drawings = () => chart.getOverlays({groupId: "draw"}).filter(done).map(o => ({name: o.name, points: o.points.map(p => ({timestamp: p.timestamp, value: p.value})), ...(o.extendData ? {text: String(o.extendData)} : {})}));
  const say = () => { if (!silent) setTimeout(() => changed(drawings()), 0); };      // asked when it happens: a finished drawing is told even when the next one is dropped at once
  const events = {onDrawEnd: () => { busy = null; say(); }, onPressedMoveEnd: say, onRemoved: ({overlay: o}) => { if (picked === o.id) picked = null; if (busy === o.id) busy = null; say(); },
                  onSelected: ({overlay: o}) => { picked = o.id; }, onDeselected: ({overlay: o}) => { if (picked === o.id) picked = null; }};
  function draw(name, text) {                                      // start drawing with the mouse
    stop();
    if (!TOOLS.includes(name)) return;
    busy = chart.createOverlay({name, groupId: "draw", mode: magnet ? "weak_magnet" : "normal", ...(text ? {extendData: text} : {}), ...events});
  }
  function stop() { if (!busy) return false; const id = busy; busy = null; silent = true; chart.removeOverlay({id}); setTimeout(() => { silent = false; }, 0); return true; }
  function drawLoad(items) {                                       // this stock's saved drawings, in place of the last one's
    silent = true; busy = picked = null;
    chart.removeOverlay({groupId: "draw"});
    (items || []).filter(d => TOOLS.includes(d.name)).forEach(d => chart.createOverlay({name: d.name, groupId: "draw", points: d.points, ...(d.text ? {extendData: d.text} : {}), ...events}));
    setTimeout(() => { silent = false; }, 0);
  }
  function erase(all) { if (all) chart.removeOverlay({groupId: "draw"}); else if (picked) chart.removeOverlay({id: picked}); else return false; return true; }

  return {open, load, update, paint, theme, setType, x, xi, y, width, height, range, view, room: setRoom, line, unline, study, unstudy, studies, TOOLS, onTool: f => { tool = f; },
    draw, stop, drawLoad, drawings, erase, candle: t => at.get(t), levels: f => { levels = f; }, onDraw: f => { changed = f; }, magnet: v => { magnet = v; },
    drawing: () => !!busy, picked: () => picked, visible: v => chart.getOverlays({groupId: "draw"}).forEach(o => chart.overrideOverlay({id: o.id, visible: v})),
    picture: bg => chart.getConvertPictureUrl(true, "png", bg), get ready() { return !!chart; }, get chart() { return chart; }};
})();
