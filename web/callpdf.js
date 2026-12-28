// The PDF of your calls, drawn by one piece of code for the stock window (one stock) and callspdf.html (all of them):
// a sharp picture of the chart with your levels, the levels as a table, and your note. Pages are A4 at 300 dots an inch
// and go to the engine one at a time (ps/calls.py puts them in the file). Needs polish.js and kchart.js.
"use strict";
const CALLPDF = (() => {
  const W = 1240, H = 1754, M = 70, PW = W - 2 * M, K = 2;                  // the page in drawing units; each one is K pixels wide and high
  const CHART = 710, GUTTER = 170, RATIO = PW * K / (CHART + GUTTER);        // the chart's width and the labels' beside it, in screen pixels
  const SANS = "Inter, Segoe UI, Nirmala UI, sans-serif", MONO = "JetBrains Mono, Consolas, Nirmala UI, monospace";
  const rs = (v, d = 2) => v == null || v === "" ? "–" : !isFinite(v) ? String(v) : "₹" + Number(v).toLocaleString("en-IN", {minimumFractionDigits: d, maximumFractionDigits: d});
  const px = v => !isFinite(v) ? String(v) : Number(v).toLocaleString("en-IN", {minimumFractionDigits: 2, maximumFractionDigits: 2});
  const ist = (t, o) => new Date(t).toLocaleString("en-IN", {timeZone: "Asia/Kolkata", ...o});
  const when = t => t == null ? "–" : ist(typeof t === "number" ? t * 1000 : t, {day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit"});
  const TF = {"1m": "1 minute", "3m": "3 minutes", "5m": "5 minutes", "15m": "15 minutes", "30m": "30 minutes", "60m": "1 hour", "2h": "2 hours", "4h": "4 hours", "1d": "daily", "1wk": "weekly", "1mo": "monthly"};
  const KIND = {eod: "End of day", intraday: "Intraday"};
  const ink = () => CF("--x-141a26"), mute = () => CF("--x-5b6375"), RED = () => CF("--x-dc2626"), GREEN = () => CF("--x-16a34a"), BLUE = () => CF("--x-2563eb");

  // ------------------------------------------------------------------------------------------------ the chart, sharp
  // The chart library draws at the screen's own pixels. While a picture is made it is told the screen has RATIO pixels to one,
  // so candles, letters and lines are drawn that fine, not a small picture blown up. Its watcher for the real screen waits.
  let busy = false;
  const Watch = window.ResizeObserver;
  window.ResizeObserver = class extends Watch { constructor(f) { super((e, o) => { if (!busy) f(e, o); }); } };
  function fine(on) {
    busy = on;
    if (on) Object.defineProperty(window, "devicePixelRatio", {configurable: true, get: () => RATIO});
    else if (fine.own) Object.defineProperty(window, "devicePixelRatio", fine.own); else delete window.devicePixelRatio;
  }
  // The library draws each part of the chart at the screen's next frame, and one whose size did not change (the price scale)
  // keeps its old fineness. For a picture every part is cut anew and drawn now: a page behind another window gets no frames.
  // These names are inside the library, whose file here is one fixed version (tests/test_kchart.py checks it).
  function recut() {
    const raf = window.requestAnimationFrame;
    for (const p of KC.chart._drawPanes) for (const w of [p._mainWidget, ...p._yAxisWidgets.values()]) for (const c of [w._mainCanvas, w._overlayCanvas]) {
      if (c._requestAnimationId !== -1) { cancelAnimationFrame(c._requestAnimationId); c._requestAnimationId = -1; }
      let draw = null;
      try { window.requestAnimationFrame = f => { draw = f; return 1; }; c._resize(devicePixelRatio); } finally { window.requestAnimationFrame = raf; }
      if (draw) draw(performance.now());
    }
  }
  fine.own = Object.getOwnPropertyDescriptor(window, "devicePixelRatio");
  const frames = async n => { while (n--) await new Promise(r => { const t = setTimeout(r, 50); requestAnimationFrame(() => { clearTimeout(t); r(); }); }); };      // or a moment, when there are none
  const sheet = (w, h) => { const c = document.createElement("canvas"); c.width = w; c.height = h; return c; };
  const free = c => { c.width = c.height = 0; };                             // gives the pixels back now, not when the browser gets to it

  function marks(c) {                                                        // a call's lines: [price, name, colour]
    const sell = c.side === "sell", out = [];
    const add = (v, t, col) => { if (v != null && v !== "" && isFinite(v) && +v > 0) out.push({v: +v, t, col}); };
    add(c.entry, sell ? "SELL" : "BUY", BLUE()); add(c.stop, "STOP", RED());
    (c.targets || []).forEach((t, i) => add(t.price, "T" + (i + 1), GREEN()));
    (c.targets || []).forEach((t, i) => { const m = out.find(x => x.t === "T" + (i + 1)); if (m && t.percent) m.t2 = `${+t.percent}%`; });
    return out;
  }
  // Which of the lines the price scale makes room for. One far away would press the candles flat: it is told at the edge instead.
  function inRange(lines, candles) {
    if (!candles.length) return [];
    let lo = Math.min(...candles.map(c => c.low)), hi = Math.max(...candles.map(c => c.high));
    const most = (hi - lo || hi * .01) * 4, out = [];
    [...lines].sort((a, b) => Math.max(lo - a.v, a.v - hi) - Math.max(lo - b.v, b.v - hi)).forEach(m => {
      const l = Math.min(lo, m.v), h = Math.max(hi, m.v);
      if (h - l <= most) { lo = l; hi = h; out.push(m.v); }
    });
    return out;
  }
  function apart(ys, gap, top, bottom, order = ys) {                         // labels in the order of their lines, none on another
    const at = ys.map((y, i) => [y, i]).sort((a, b) => order[a[1]] - order[b[1]]), out = [];
    let last = top - gap;
    at.forEach(a => { last = a[2] = Math.max(a[0], last + gap); });
    let next = bottom + gap;
    for (let i = at.length - 1; i >= 0; i--) { next = at[i][2] = Math.min(at[i][2], next - gap); }
    at.forEach(([, i, y]) => { out[i] = y; });
    return out;
  }
  // The chart as it is now, `RATIO` fine, with the call's lines across it and their labels beside it.
  async function picture(call, bg, over) {
    const img = new Image(); img.src = KC.picture(bg); await img.decode();
    const w = img.naturalWidth / RATIO, h = img.naturalHeight / RATIO, out = sheet(Math.round((w + GUTTER) * RATIO), img.naturalHeight), g = out.getContext("2d", {alpha: false});
    g.fillStyle = bg; g.fillRect(0, 0, out.width, out.height);
    g.drawImage(img, 0, 0); img.src = "";
    if (over) g.drawImage(over, 0, 0, over.width, over.height, 0, 0, Math.round(w * RATIO), Math.round(over.height * w * RATIO / over.width));      // zones, trades, arrows
    g.scale(RATIO, RATIO);
    const lines = marks(call), plot = KC.width(), top = KC.height(), seen = lines.map(m => KC.y(m.v)), put = seen.map(y => Math.max(9, Math.min(top - 9, y)));
    const lab = apart(put, 18, 10, Math.max(top, 10 + 18 * lines.length) - 10, seen);
    lines.forEach((m, i) => {
      const y = put[i], off = Math.abs(seen[i] - y) > 9.5, L = lab[i], x0 = w + 14;
      g.strokeStyle = g.fillStyle = m.col; g.lineWidth = 1.3;
      if (!off) { g.setLineDash(m.t[0] === "T" ? [5, 3] : []); g.beginPath(); g.moveTo(0, seen[i]); g.lineTo(plot, seen[i]); g.stroke(); g.setLineDash([]); }
      g.lineWidth = .8; g.globalAlpha = .3; g.beginPath(); g.moveTo(plot, off ? y : seen[i]); g.lineTo(w, off ? y : seen[i]); g.stroke();      // faint over the price scale, whose numbers stay readable
      g.globalAlpha = 1; g.beginPath(); g.moveTo(w, off ? y : seen[i]); g.lineTo(x0, L); g.stroke();
      const s = `${m.t} ${px(m.v)}${m.t2 ? " · " + m.t2 : ""}${off ? (seen[i] < y ? " ▲" : " ▼") : ""}`;
      g.font = `700 11.5px ${MONO}`; g.textBaseline = "middle"; g.textAlign = "left";
      g.fillRect(x0, L - 8, Math.min(GUTTER - 16, g.measureText(s).width + 10), 16);
      g.fillStyle = CF("--x-ffffff"); g.fillText(s, x0 + 5, L + .5, GUTTER - 26);
    });
    return out;
  }

  // ------------------------------------------------------------------------------------------------ words and pages
  function wrap(g, text, width) {
    const out = [], letters = typeof Intl !== "undefined" && Intl.Segmenter ? new Intl.Segmenter() : null;
    String(text || "").split("\n").forEach(par => {
      if (!par.trim()) { out.push(""); return; }
      let line = "";
      par.split(/(\s+)/).forEach(w => {
        const test = line + w;
        if (g.measureText(test).width > width && line.trim()) { out.push(line.trimEnd()); line = w.trimStart(); }
        else line = test;
        while (g.measureText(line).width > width && line.length > 1) {      // a very long word: broken between letters, never inside one (a Hindi letter can be several signs)
          const cut = letters ? [...letters.segment(line)].map(s => s.index).slice(1) : [...line].map((_, i) => i).slice(1);
          let k = cut.length - 1; while (k > 0 && g.measureText(line.slice(0, cut[k])).width > width) k--;
          if (k < 0) break;
          out.push(line.slice(0, cut[k])); line = line.slice(cut[k]);
        }
      });
      out.push(line.trimEnd());
    });
    return out;
  }
  function page() {
    const c = sheet(W * K, H * K), g = c.getContext("2d", {alpha: false});
    g.scale(K, K); g.fillStyle = CF("--x-ffffff"); g.fillRect(0, 0, W, H); g.textBaseline = "alphabetic";
    return g;
  }
  const say = (g, text, x, y, size, col, weight = 400, font = SANS, most) => { g.fillStyle = col; g.font = `${weight} ${size}px ${font}`; g.fillText(text, x, y, most); };
  let mark = null;
  async function ready() {                                                  // the logo and the letters, before anything is drawn with them
    if (mark) return;
    const faces = ["400 20px Inter", "500 20px Inter", "600 20px Inter", "700 20px Inter", "500 20px JetBrains Mono", "600 20px JetBrains Mono", "700 20px JetBrains Mono"];
    await Promise.all(faces.map(f => document.fonts.load(f, "A1₹−▲▼·").catch(() => {})));
    const m = new Image(); m.src = "/mark-128.png"; try { await m.decode(); mark = m; } catch (e) {}
  }
  function head(g, title, sub) {
    if (mark) g.drawImage(mark, W - M - 52, M - 8, 52, 52);
    g.textAlign = "right"; say(g, "Panchasutra", W - M - 62, M + 26, 21, ink(), 700); g.textAlign = "left";
    say(g, title, M, M + 34, 42, ink(), 700, SANS, 760);
    say(g, sub, M, M + 66, 19, mute(), 400, SANS, PW);
    return M + 84;
  }
  function foot(g, src, name, n, more) {
    g.strokeStyle = CF("--x-d9dee6"); g.lineWidth = 1; g.beginPath(); g.moveTo(M, H - 92); g.lineTo(W - M, H - 92); g.stroke();
    say(g, "My own plan, not investment advice. Levels are plans, not results.", M, H - 68, 17, ink(), 600);
    say(g, src, M, H - 45, 16, mute(), 400, SANS, PW - 170);
    g.textAlign = "right"; say(g, `${name ? name + " · " : ""}page ${n}${more || ""}`, W - M, H - 45, 16, mute()); g.textAlign = "left";
  }
  const FLOOR = H - 110;                                                     // nothing is written below this line but the foot
  const signed = v => v == null ? "–" : `${v > 0 ? "+" : ""}${Number(v).toFixed(2)}R`;

  function table(g, y, cols, rows, lh = 31) {                                 // cols: [title, x from the left, right-aligned]
    g.fillStyle = CF("--x-f1f4f8"); g.fillRect(M, y, PW, lh);
    cols.forEach(([t, x, r]) => { g.textAlign = r ? "right" : "left"; say(g, t, M + x, y + lh - 10, 16.5, mute(), 600); });
    y += lh;
    rows.forEach(cells => {
      cells.forEach((v, i) => {
        const [text, col] = Array.isArray(v) ? v : [v], r = cols[i][2];
        g.textAlign = r ? "right" : "left"; say(g, text, M + cols[i][1], y + lh - 9, 18.5, col || ink(), i ? 500 : 700, i ? MONO : SANS);
      });
      g.strokeStyle = CF("--x-e5e7eb"); g.lineWidth = 1; g.beginPath(); g.moveTo(M, y + lh); g.lineTo(W - M, y + lh); g.stroke();
      y += lh;
    });
    g.textAlign = "left";
    return y;
  }
  function levels(g, y, c) {
    const sell = c.side === "sell", net = c.costs_included ? "Net R after charges" : "Net R (charges not included)";
    const cols = [["Level", 12], ["Price", 330, 1], ["From entry", 480, 1], ["Share", 590, 1], ["Shares", 720, 1], ["R", 840, 1], [net, 1088, 1]];
    const far = v => c.entry && isFinite(v) && isFinite(c.entry) && v != null ? `${v >= c.entry ? "+" : "−"}${(Math.abs(v - c.entry) / c.entry * 100).toFixed(2)}%` : "–";
    const rows = [[[sell ? "Sell" : "Buy", BLUE()], rs(c.entry), "", "", c.qty_used ? String(c.qty_used) : "–", "", ""],
      [["Stop loss", RED()], rs(c.stop), far(c.stop), "", c.qty_used ? String(c.qty_used) : "–", c.complete ? "−1.00R" : "–", signed(c.r_stop_net)]];
    (c.targets || []).forEach((t, i) => rows.push([["Target " + (i + 1), GREEN()], rs(t.price), far(t.price), t.percent ? `${+t.percent}%` : "–", t.qty == null ? "–" : String(t.qty), signed(t.r), signed(t.r_net)]));
    return table(g, y, cols, rows, (c.targets || []).length > 7 ? 27 : 31);
  }
  function facts(c, x) {                                                     // [label, words] lines under the table
    const own = c.qty_from === "yours" ? "your own quantity" : "from your risk setting", out = [];
    if (!c.complete) out.push(["Not complete", c.problem || "Some boxes are empty."]);
    else {
      out.push(["Trailing stop", c.trail_words], ["Stop later", c.after_words]);
      out.push(["Risk", c.qty_used ? `${rs(c.risk_share)} a share (${c.risk_pct}%) · ${c.qty_used} shares, ${own} · ${rs(c.risk_rupees, 0)} at risk${c.costs_included ? `, ${rs(c.loss_rupees, 0)} with charges and slippage` : ""} · needs ${rs(c.capital_needed, 0)}`
        : `${rs(c.risk_share)} a share (${c.risk_pct}%) · ${c.qty_note || "no quantity"}`]);
      (c.warnings || []).forEach(w => out.push(["Note", w]));
    }
    const then = c.saved_price, now = x.now, at = p => p.tag === "last_close" ? ist(p.t * 1000, {day: "2-digit", month: "short", year: "numeric"}) : when(p.t);      // a day's close has no hour
    out.push(["Saved", `${when(c.created)}${c.updated && c.updated !== c.created ? ` · changed ${when(c.updated)}` : ""}`]);
    out.push(["Price", `${then && then.ltp ? `${rs(then.ltp)} when these levels were saved${then.t ? ` (${at(then)}, ${then.label || "source not known"})` : ""} · ` : ""}${now && now.ltp ? `${rs(now.ltp)} when this PDF was made (${now.label || "source not known"})` : "no price when this PDF was made"}`]);
    return out;
  }
  // The pages of one call, handed over one by one as {canvas}: `put(canvas)` sends it before the next is drawn.
  // x: {tf, pic (a canvas, or null with `why`), candle, source, now, made, number()}
  async function callPages(c, x, put) {
    const src = `${x.pic ? `Candles: ${x.source || "source not known"}${x.candle ? ` · last candle ${x.candle}` : ""}` : "No chart"} · made ${when(x.made)} IST`, name = c.symbol;
    let g = page(), y = head(g, c.symbol, `${KIND[c.kind] || ""} · ${c.side === "sell" ? "Sell short" : "Buy"} · ${TF[x.tf] || x.tf} chart · ${when(x.made)} IST`);
    const turn = async () => { foot(g, src, name, x.number()); await put(g.canvas); g = page(); y = head(g, c.symbol, `${KIND[c.kind] || ""} · my note, continued`); };
    const lines = facts(c, x);
    g.font = `400 18.5px ${SANS}`;
    const said = lines.map(([k, v]) => [k, wrap(g, v, PW - 170)]);
    const under = 40 + 31 * (2 + (c.targets || []).length) + 34 + said.reduce((n, [, l]) => n + l.length * 25 + 3, 0) + 130;      // what must still fit below the chart
    if (x.pic) {
      const most = Math.max(420, FLOOR - y - under), h = Math.min(Math.round(x.pic.height * PW / x.pic.width), most), w = Math.min(PW, x.pic.width * h / x.pic.height);
      g.imageSmoothingQuality = "high"; g.drawImage(x.pic, M + (PW - w) / 2, y, w, h);
      g.strokeStyle = CF("--x-d9dee6"); g.lineWidth = 1; g.strokeRect(M + (PW - w) / 2, y, w, h);
      free(x.pic); y += h + 18;
    } else {
      g.fillStyle = CF("--x-f4f6f9"); g.fillRect(M, y, PW, 120);
      say(g, "Chart not available", M + 24, y + 52, 24, ink(), 700); say(g, x.why || "", M + 24, y + 84, 18, mute(), 400, SANS, PW - 48);
      y += 138;
    }
    y = levels(g, y, c) + 14;
    for (const [k, l] of said) {
      if (y + 25 * l.length > FLOOR) await turn();
      say(g, k, M, y + 19, 17.5, mute(), 600);
      l.forEach(t => { say(g, t, M + 170, y + 19, 18.5, k === "Not complete" ? RED() : ink()); y += 25; });
      y += 3;
    }
    if (String(c.note || "").trim()) {
      y += 14;
      if (y + 90 > FLOOR) await turn();
      say(g, "My note", M, y + 22, 23, ink(), 700); y += 36;
      const font = `400 21px ${SANS}`; g.font = font;
      for (const t of wrap(g, c.note.trim(), PW)) {
        if (y + 31 > FLOOR) await turn();
        g.font = font; g.fillStyle = ink(); g.fillText(t, M, y + 22); y += 31;
      }
    }
    foot(g, src, name, x.number()); await put(g.canvas);
  }

  // ------------------------------------------------------------------------------------------------ the first page: every call in one table
  const SUM = [["Stock", 0], ["Side", 178], ["Entry", 330, 1], ["Stop", 440, 1], ["Targets", 460], ["Shares", 820, 1], ["At risk", 940, 1], ["Price now", 1092, 1]];
  function summaryRows(calls) {                                              // how many targets fit in a line, and so how high each row is
    return calls.map(c => { const l = []; (c.targets || []).forEach((t, i) => { if (i % 3 === 0) l.push([]); l.at(-1).push(px(t.price)); }); return {c, l: l.map(a => a.join("  ")), h: Math.max(44, 14 + 21 * l.length)}; });
  }
  function summaryPlan(calls, left) {                                        // the rows of each summary page
    const pages = [[]]; let y = M + 84 + 34, end = 150 + (left.length ? 50 : 0);
    summaryRows(calls).forEach(r => { if (y + r.h > FLOOR - end) { pages.push([]); y = M + 84 + 34; } pages.at(-1).push(r); y += r.h; });
    return pages;
  }
  async function summary(calls, x, put) {
    const plan = summaryPlan(calls, x.left || []);
    for (let p = 0; p < plan.length; p++) {
      const g = page(); let y = head(g, "My trade calls", `${calls.length} call${calls.length === 1 ? "" : "s"} · ${when(x.made)} IST`);
      g.fillStyle = CF("--x-f1f4f8"); g.fillRect(M, y, PW, 34);
      SUM.forEach(([t, at, r]) => { g.textAlign = r ? "right" : "left"; say(g, t, M + at + (r ? 0 : 8), y + 23, 16.5, mute(), 600); }); g.textAlign = "left"; y += 34;
      for (const {c, l, h} of plan[p]) {
        const right = (t, at, most) => { g.textAlign = "right"; say(g, t, M + at, y + 27, 17, ink(), 500, MONO, most); g.textAlign = "left"; };      // a price over a lakh is set closer, not over the next column
        say(g, c.symbol, M + 8, y + (h > 43 ? 22 : 27), 18.5, ink(), 700, SANS, 166); say(g, KIND[c.kind], M + 8, y + 39, 14, mute());
        say(g, c.side === "sell" ? "▼ Sell" : "▲ Buy", M + 186, y + 27, 16.5, c.side === "sell" ? RED() : GREEN(), 600);
        right(px(c.entry), 330, 80); right(px(c.stop), 440, 100);
        l.forEach((t, i) => say(g, t, M + 468, y + 27 + i * 21, 15.5, ink(), 500, MONO, 268));
        right(c.qty_used ? String(c.qty_used) : "–", 820, 80); right(c.risk_rupees ? rs(c.risk_rupees, 0) : "–", 940, 110);
        right(c.now && c.now.ltp ? px(c.now.ltp) : "–", 1092, 140);
        if (x.failed && x.failed.has(c.symbol + "|" + c.kind)) { g.textAlign = "right"; say(g, "no chart", M + 1092, y + 41, 13, mute()); g.textAlign = "left"; }
        y += h; g.strokeStyle = CF("--x-e5e7eb"); g.lineWidth = 1; g.beginPath(); g.moveTo(M, y); g.lineTo(W - M, y); g.stroke();
      }
      if (p === plan.length - 1) {
        const t = x.totals || {}; y += 34;
        say(g, t.calls ? `All together: ${rs(t.risk_rupees, 0)} at risk${t.risk_pct != null ? ` (${t.risk_pct}% of your capital)` : ""}, ${rs(t.capital_needed, 0)} needed${t.capital ? ` of ${rs(t.capital, 0)}` : ""}.` : "No quantity is set, so there is no total risk.", M, y, 19, ink(), 600); y += 28;
        (t.warnings || []).forEach(w => { say(g, w, M, y, 18, RED(), 500, SANS, PW); y += 26; });
        say(g, calls.some(c => c.costs_included) ? "At risk: from the entry to the first stop, before charges. The pages of each stock show R after charges and slippage." : "Charges are not included: they are switched off in Settings.", M, y, 17, mute(), 400, SANS, PW); y += 26;
        if ((x.left || []).length) wrap(g, `Left out, not complete: ${x.left.join(", ")}`, PW).slice(0, 2).forEach(s => { say(g, s, M, y, 17, mute()); y += 24; });
      }
      foot(g, "Prices with their source and delay are on each stock's own page.", "", p + 1);
      await put(g.canvas, p);
    }
  }

  // ------------------------------------------------------------------------------------------------ to the engine
  const post = async (path, body) => {
    const r = await fetch("/api/ps/calls/pdf/" + path, {method: "POST", headers: {"Content-Type": "application/json", "X-Requested-With": "marketlab"}, body: JSON.stringify(body)});
    const d = await r.json(); if (!d.ok) throw new Error(d.error || "the engine did not take it"); return d;
  };
  const blob = (c, type, q) => new Promise((ok, no) => c.toBlob(b => b ? ok(b) : no(new Error("the page could not be drawn")), type, q));
  const url = b => new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(r.result); r.onerror = () => no(new Error("the page could not be read")); r.readAsDataURL(b); });
  // PNG keeps every letter's edge; a page full of shading is smaller as a JPEG
  async function send(job, n, c) {
    let b = await blob(c, "image/png");
    const rgb = new Uint8Array(await b.slice(25, 26).arrayBuffer())[0] === 2;
    if (!rgb || b.size > 1000000) { const j = await blob(c, "image/jpeg", .92); if (!rgb || j.size < b.size) b = j; }
    free(c);
    return post("page", {job, n, image: await url(b)});
  }

  return {W, H, K, CHART, GUTTER, RATIO, fine, recut, frames, marks, inRange, apart, wrap, picture, ready, callPages, summary, summaryPlan, post, send, free, when,
    candleTime: (t, tf) => t == null ? "" : ist(t * 1000, /^1(d|wk|mo)$/.test(tf) ? {day: "2-digit", month: "short", year: "numeric"} : {day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit"})};
})();
