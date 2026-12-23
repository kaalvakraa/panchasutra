// The chart's indicators: every one with its inputs, its lines and its formula. The formulas are the ones the scans use
// (ps/indicators.py), so a value on the chart is the value a filter saw. Plain arithmetic, no page needed:
// tests/test_kchart.py runs this file with Node and compares it with Python.
//
// CAT[kind] = {name, short, group, over: on the price?, inputs: [{k, label, type, def, min, max, step, options}],
//   plots: [{k, title, type, c: [colour names], parts: [what each colour is for], w, line, op, on}],
//   levels: [{k, title, v, c}], fills: [{k, title, a, b, c, op}], calc(bars, inputs) -> {plot: values, "plot#": colour numbers}}
// Colours are the names of the page's theme colours (polish.css), so they follow light and dark until you pick your own.
"use strict";
const KIND = (() => {
  const nul = n => new Array(n).fill(null);
  const SRC = {open: k => k.open, high: k => k.high, low: k => k.low, close: k => k.close, volume: k => k.volume || 0, hl2: k => (k.high + k.low) / 2,
    hlc3: k => (k.high + k.low + k.close) / 3, ohlc4: k => (k.open + k.high + k.low + k.close) / 4, hlcc4: k => (k.high + k.low + 2 * k.close) / 4};
  const src = (b, s) => b.map(SRC[s] || SRC.close);
  const map = (n, f) => { const o = nul(n); for (let i = 0; i < n; i++) { const v = f(i); o[i] = v == null || !isFinite(v) ? null : v; } return o; };

  // ------------------------------------------------------------------------------------------------ averages (null until enough values)
  const first = xs => { let i = 0; while (i < xs.length && xs[i] == null) i++; return i; };
  const sma = (xs, n) => {
    const out = nul(xs.length); let s = 0, c = 0;
    for (let i = 0; i < xs.length; i++) {
      if (xs[i] == null) { s = 0; c = 0; continue; }
      s += xs[i]; c++;
      if (c > n) { s -= xs[i - n]; c = n; }
      if (c === n) out[i] = s / n;
    }
    return out;
  };
  const ema = (xs, n) => {                                        // from the first value, shown once n values are in
    const a = 2 / (n + 1), out = nul(xs.length), s = first(xs); let v = null;
    for (let i = s; i < xs.length; i++) { if (xs[i] != null) v = v == null ? xs[i] : v + (xs[i] - v) * a; if (i - s >= n - 1) out[i] = v; }
    return out;
  };
  const wilder = (xs, n) => {                                     // from the average of the first n values
    const out = nul(xs.length), s = first(xs); let v = 0;
    for (let i = s; i < xs.length; i++) {
      if (i - s < n) { v += (xs[i] ?? 0) / n; if (i - s === n - 1) out[i] = v; }
      else { if (xs[i] != null) v += (xs[i] - v) / n; out[i] = v; }
    }
    return out;
  };
  const wma = (xs, n) => map(xs.length, i => { let t = 0; for (let j = 0; j < n; j++) { const v = xs[i - j]; if (v == null) return null; t += v * (n - j); } return t / (n * (n + 1) / 2); });
  const vwma = (b, xs, n) => { const v = src(b, "volume"), a = sma(xs.map((x, i) => x == null ? null : x * v[i]), n), d = sma(v, n); return map(b.length, i => a[i] == null || !d[i] ? null : a[i] / d[i]); };
  const hma = (xs, n) => { const a = wma(xs, Math.max(1, Math.floor(n / 2))), z = wma(xs, n); return wma(map(xs.length, i => a[i] == null || z[i] == null ? null : 2 * a[i] - z[i]), Math.max(1, Math.round(Math.sqrt(n)))); };
  const MA_TYPES = ["SMA", "EMA", "SMMA (RMA)", "WMA", "VWMA", "HMA"];
  const ma = (type, b, xs, n) => type === "EMA" ? ema(xs, n) : type === "SMMA (RMA)" ? wilder(xs, n) : type === "WMA" ? wma(xs, n) : type === "VWMA" ? vwma(b, xs, n) : type === "HMA" ? hma(xs, n) : sma(xs, n);
  const dev = (xs, n, m) => map(xs.length, i => { if (m[i] == null) return null; let s = 0; for (let j = i - n + 1; j <= i; j++) s += (xs[j] - m[i]) ** 2; return Math.sqrt(s / n); });
  const roll = (xs, n, better) => {                               // highest or lowest of n values, in one pass
    const out = nul(xs.length), q = [], s = first(xs);
    for (let i = s; i < xs.length; i++) { while (q.length && !better(xs[q[q.length - 1]], xs[i])) q.pop(); q.push(i); if (q[0] <= i - n) q.shift(); if (i - s >= n - 1) out[i] = xs[q[0]]; }
    return out;
  };
  const highest = (xs, n) => roll(xs, n, (a, b) => a > b), lowest = (xs, n) => roll(xs, n, (a, b) => a < b);
  const tr = b => b.map((k, i) => i ? Math.max(k.high - k.low, Math.abs(k.high - b[i - 1].close), Math.abs(k.low - b[i - 1].close)) : k.high - k.low);
  const atr = (b, n) => wilder(tr(b), n);
  const rsi = (xs, n) => {
    const up = wilder(xs.map((v, i) => i && v != null && xs[i - 1] != null ? Math.max(v - xs[i - 1], 0) : null), n), dn = wilder(xs.map((v, i) => i && v != null && xs[i - 1] != null ? Math.max(xs[i - 1] - v, 0) : null), n);
    return map(xs.length, i => up[i] == null ? null : dn[i] === 0 ? (up[i] > 0 ? 100 : 50) : 100 - 100 / (1 + up[i] / dn[i]));
  };
  const stoch = (b, x, n) => { const hh = highest(b.map(k => k.high), n), ll = lowest(b.map(k => k.low), n); return map(b.length, i => hh[i] == null ? null : hh[i] === ll[i] ? null : 100 * (x[i] - ll[i]) / (hh[i] - ll[i])); };
  const supertrend = (b, n, m) => {                               // the same start and the same turns as ps/indicators._supertrend
    const a = atr(b, n), up = nul(b.length), down = nul(b.length); let pu = null, pd = null, prev = null;
    b.forEach((k, i) => {
      if (a[i] == null) return;
      const mid = (k.high + k.low) / 2, pc = i ? b[i - 1].close : NaN; let u = mid + m * a[i], d = mid - m * a[i];
      if (pd != null && !(d > pd || pc < pd)) d = pd;
      if (pu != null && !(u < pu || pc > pu)) u = pu;
      const on = prev == null ? false : prev === pu ? k.close > u : !(k.close < d);
      pu = u; pd = d; prev = on ? d : u;
      (on ? up : down)[i] = prev;
    });
    return {up, down};
  };
  const sar = (b, start, step, max) => {                          // Wilder's parabolic stop and reverse
    const out = nul(b.length); if (b.length < 2) return out;
    let up = b[1].close >= b[0].close, af = start, ep = up ? Math.max(b[0].high, b[1].high) : Math.min(b[0].low, b[1].low), s = up ? Math.min(b[0].low, b[1].low) : Math.max(b[0].high, b[1].high);
    out[1] = s;
    for (let i = 2; i < b.length; i++) {
      s += af * (ep - s);
      s = up ? Math.min(s, b[i - 1].low, b[i - 2].low) : Math.max(s, b[i - 1].high, b[i - 2].high);
      if (up ? b[i].low < s : b[i].high > s) { up = !up; s = ep; ep = up ? b[i].high : b[i].low; af = start; }
      else if (up ? b[i].high > ep : b[i].low < ep) { ep = up ? b[i].high : b[i].low; af = Math.min(max, af + step); }
      out[i] = s;
    }
    return out;
  };
  const dmi = (b, n, m) => {
    const p = b.map((k, i) => { if (!i) return null; const u = k.high - b[i - 1].high, d = b[i - 1].low - k.low; return u > d && u > 0 ? u : 0; });
    const q = b.map((k, i) => { if (!i) return null; const u = k.high - b[i - 1].high, d = b[i - 1].low - k.low; return d > u && d > 0 ? d : 0; });
    const t = wilder(tr(b).map((v, i) => i ? v : null), n), P = wilder(p, n), Q = wilder(q, n);
    const plus = map(b.length, i => P[i] == null || !t[i] ? null : 100 * P[i] / t[i]), minus = map(b.length, i => Q[i] == null || !t[i] ? null : 100 * Q[i] / t[i]);
    return {plus, minus, adx: wilder(map(b.length, i => plus[i] == null || !(plus[i] + minus[i]) ? null : 100 * Math.abs(plus[i] - minus[i]) / (plus[i] + minus[i])), m)};
  };
  const macd = (b, xs, f, s, g, osc = "EMA", sig = "EMA") => {
    const a = ma(osc, b, xs, f), z = ma(osc, b, xs, s), line = map(xs.length, i => a[i] == null || z[i] == null ? null : a[i] - z[i]), signal = ma(sig, b, line, g);
    const hist = map(xs.length, i => signal[i] == null ? null : line[i] - signal[i]);
    return {macd: line, signal, hist, "hist#": hist.map((v, i) => v == null ? 0 : v >= 0 ? (i && hist[i - 1] != null && hist[i - 1] > v ? 1 : 0) : (i && hist[i - 1] != null && hist[i - 1] < v ? 3 : 2))};
  };
  const DAY = 86400000, IST = 19800000;
  const anchors = {Session: t => Math.floor((t + IST) / DAY), Week: t => Math.floor((Math.floor((t + IST) / DAY) + 3) / 7), Month: t => { const d = new Date(t + IST); return d.getUTCFullYear() * 12 + d.getUTCMonth(); }, Year: t => new Date(t + IST).getUTCFullYear()};
  const vwap = (b, anchor, xs, m) => {
    const line = nul(b.length), up = nul(b.length), low = nul(b.length), key = anchors[anchor] || anchors.Session; let was = null, pv = 0, vv = 0, p2 = 0;
    b.forEach((k, i) => {
      const a = key(k.timestamp), v = k.volume || 0; if (a !== was) { was = a; pv = vv = p2 = 0; }
      pv += xs[i] * v; vv += v; p2 += xs[i] * xs[i] * v;
      if (!vv) return;
      line[i] = pv / vv; const sd = Math.sqrt(Math.max(0, p2 / vv - line[i] ** 2)); up[i] = line[i] + m * sd; low[i] = line[i] - m * sd;
    });
    return {vwap: line, upper: up, lower: low};
  };
  const shift = (xs, n) => { const k = Math.trunc(n) || 0; if (!k) return xs; const o = nul(xs.length + Math.max(0, k)); xs.forEach((v, i) => { if (i + k >= 0) o[i + k] = v; }); return o; };
  const sum = (xs, n) => sma(xs, n).map(v => v == null ? null : v * n);

  // ------------------------------------------------------------------------------------------------ the list
  const BLUE = "--x-2563eb", GOLD = "--x-d97706", GREEN = "--up", RED = "--down", VIOLET = "--x-7c5ce6", TEAL = "--x-0891b2", GREY = "--muted", UP2 = "--upmid", DOWN2 = "--downmid";
  const len = (def, label = "Length", k = "len") => ({k, label, type: "int", def, min: 1, max: 1000});
  const flt = (k, label, def, step = 0.1, min = 0.001, max = 1000) => ({k, label, type: "float", def, min, max, step});
  const source = (def = "close") => ({k: "src", label: "Source", type: "source", def});
  const offset = {k: "off", label: "Offset", type: "int", def: 0, min: -500, max: 500};
  const pick = (k, label, options, def) => ({k, label, type: "select", options, def});
  const line = (k, title, c, more) => ({k, title, type: "line", c: [c], w: 1, line: "solid", op: 100, ...more});
  const level = (k, title, v, c = GREY) => ({k, title, v, c});
  const smooth = [pick("mtype", "Smoothing type", ["None", ...MA_TYPES, "SMA + Bollinger Bands"], "None"), len(14, "Smoothing length", "mlen"), flt("mdev", "BB StdDev", 2)];
  const smoothed = (b, xs, i) => {
    if (i.mtype === "None") return {};
    const bb = i.mtype === "SMA + Bollinger Bands", m = ma(bb ? "SMA" : i.mtype, b, xs, i.mlen); if (!bb) return {ma: m};
    const s = map(xs.length, j => { if (m[j] == null) return null; let t = 0; for (let q = j - i.mlen + 1; q <= j; q++) t += (xs[q] - m[j]) ** 2; return Math.sqrt(t / i.mlen); });
    return {ma: m, bup: map(xs.length, j => m[j] == null ? null : m[j] + i.mdev * s[j]), blo: map(xs.length, j => m[j] == null ? null : m[j] - i.mdev * s[j])};
  };
  const smoothPlots = [line("ma", "Smoothing line", GOLD), line("bup", "Upper Bollinger band", GREEN), line("blo", "Lower Bollinger band", GREEN)];
  const average = (name, short, colour, f, def = 20, more = []) => ({name, short, group: "Moving averages", over: true, inputs: [len(def), source(), offset, ...more], plots: [line("ma", "Average", colour, {w: 2})],
    calc: (b, i) => ({ma: shift(f(src(b, i.src), i.len, b, i), i.off)})});
  const band = (name, short, inputs, f, colour = BLUE) => ({name, short, group: "Bands and channels", over: true, inputs, plots: [line("mid", "Basis", GOLD), line("up", "Upper", colour), line("lo", "Lower", colour)],
    fills: [{k: "bg", title: "Background", a: "up", b: "lo", c: colour, op: 6}], calc: (b, i) => { const r = f(b, i), o = i.off || 0; return {mid: shift(r.mid, o), up: shift(r.up, o), lo: shift(r.lo, o)}; }});
  const around = (m, d) => ({mid: m, up: map(m.length, i => m[i] == null || d[i] == null ? null : m[i] + d[i]), lo: map(m.length, i => m[i] == null || d[i] == null ? null : m[i] - d[i])});

  const CAT = {
    SMA: average("Simple moving average", "SMA", BLUE, sma),
    EMA: average("Exponential moving average", "EMA", GOLD, ema, 21),
    WMA: average("Weighted moving average", "WMA", TEAL, wma),
    HMA: average("Hull moving average", "HMA", VIOLET, hma, 9),
    SMMA: average("Smoothed moving average (RMA)", "SMMA", GREEN, wilder, 7),
    VWMA: average("Volume weighted moving average", "VWMA", TEAL, (x, n, b) => vwma(b, x, n)),
    DEMA: average("Double EMA", "DEMA", GREEN, (x, n) => { const a = ema(x, n), z = ema(a, n); return map(x.length, i => z[i] == null ? null : 2 * a[i] - z[i]); }, 9),
    TEMA: average("Triple EMA", "TEMA", RED, (x, n) => { const a = ema(x, n), z = ema(a, n), y = ema(z, n); return map(x.length, i => y[i] == null ? null : 3 * (a[i] - z[i]) + y[i]); }, 9),
    VWAP: {name: "VWAP", short: "VWAP", group: "Volume", over: true, inputs: [pick("anchor", "Anchor period", ["Session", "Week", "Month", "Year"], "Session"), source("hlc3"), flt("mult", "Bands multiplier", 1), offset],
      plots: [line("vwap", "VWAP", BLUE, {w: 2}), line("upper", "Upper band", GREEN, {on: false}), line("lower", "Lower band", GREEN, {on: false})], fills: [{k: "bg", title: "Bands fill", a: "upper", b: "lower", c: GREEN, op: 6, on: false}],
      calc: (b, i) => { const r = vwap(b, i.anchor, src(b, i.src), i.mult); return {vwap: shift(r.vwap, i.off), upper: shift(r.upper, i.off), lower: shift(r.lower, i.off)}; }},
    BOLL: band("Bollinger Bands", "BB", [len(20), pick("mtype", "Basis MA type", MA_TYPES, "SMA"), source(), flt("mult", "StdDev", 2), offset], (b, i) => { const x = src(b, i.src), m = ma(i.mtype, b, x, i.len), a = sma(x, i.len), d = dev(x, i.len, a); return around(m, d.map(v => v == null ? null : v * i.mult)); }),
    KC: band("Keltner Channels", "KC", [len(20), flt("mult", "Multiplier", 2), source(), pick("mtype", "Average type", MA_TYPES, "EMA"), pick("style", "Bands style", ["Average True Range", "True Range", "Range"], "Average True Range"), len(10, "ATR length", "alen"), offset],
      (b, i) => around(ma(i.mtype, b, src(b, i.src), i.len), (i.style === "True Range" ? tr(b) : i.style === "Range" ? wilder(b.map(k => k.high - k.low), i.len) : atr(b, i.alen)).map(v => v == null ? null : v * i.mult))),
    DC: band("Donchian Channels", "DC", [len(20), offset], (b, i) => { const up = highest(b.map(k => k.high), i.len), lo = lowest(b.map(k => k.low), i.len); return {up, lo, mid: map(b.length, j => up[j] == null ? null : (up[j] + lo[j]) / 2)}; }),
    ENV: band("Envelope", "Env", [len(20), flt("pct", "Percent", 10), source(), pick("mtype", "Average type", MA_TYPES, "SMA"), offset], (b, i) => { const m = ma(i.mtype, b, src(b, i.src), i.len); return around(m, m.map(v => v == null ? null : v * i.pct / 100)); }),
    ST: {name: "Supertrend", short: "Supertrend", group: "Trend", over: true, inputs: [len(10, "ATR length"), flt("mult", "Factor", 3)], plots: [line("up", "Up trend", GREEN, {w: 2}), line("down", "Down trend", RED, {w: 2})], calc: (b, i) => supertrend(b, i.len, i.mult)},
    SAR: {name: "Parabolic SAR", short: "SAR", group: "Trend", over: true, inputs: [flt("start", "Start", 0.02, 0.01), flt("step", "Increment", 0.02, 0.01), flt("max", "Max value", 0.2, 0.01)], plots: [line("sar", "Parabolic SAR", BLUE, {type: "cross"})], calc: (b, i) => ({sar: sar(b, i.start, i.step, i.max)})},
    ICHI: {name: "Ichimoku Cloud", short: "Ichimoku", group: "Trend", over: true, inputs: [len(9, "Conversion line length", "conv"), len(26, "Base line length", "base"), len(52, "Leading span B length", "span"), len(26, "Displacement", "disp")],
      plots: [line("conv", "Conversion line", BLUE), line("base", "Base line", RED), line("lag", "Lagging span", GREY), line("a", "Leading span A", GREEN), line("b", "Leading span B", RED)],
      fills: [{k: "cloud", title: "Cloud", a: "a", b: "b", c: GREEN, c2: RED, op: 10}],
      calc: (b, i) => { const hi = b.map(k => k.high), lo = b.map(k => k.low), mid = n => { const a = highest(hi, n), z = lowest(lo, n); return map(b.length, j => a[j] == null ? null : (a[j] + z[j]) / 2); }, c = mid(i.conv), s = mid(i.base), d = i.disp - 1;
        return {conv: c, base: s, lag: shift(b.map(k => k.close), -d), a: shift(map(b.length, j => c[j] == null || s[j] == null ? null : (c[j] + s[j]) / 2), d), b: shift(mid(i.span), d)}; }},
    DMI: {name: "ADX and DI", short: "DMI", group: "Trend", inputs: [len(14, "DI length"), len(14, "ADX smoothing", "smooth")], plots: [line("adx", "ADX", VIOLET, {w: 2}), line("plus", "+DI", GREEN), line("minus", "-DI", RED)], levels: [level("trend", "Trend level", 25)], calc: (b, i) => dmi(b, i.len, i.smooth)},
    VOL: {name: "Volume", short: "Vol", group: "Volume", inputs: [len(20, "MA length"), pick("mtype", "MA type", MA_TYPES, "SMA")], big: true,
      plots: [line("vol", "Volume", UP2, {type: "columns", c: [UP2, DOWN2], parts: ["Growing", "Falling"]}), line("ma", "Volume MA", BLUE)],
      calc: (b, i) => { const v = src(b, "volume"); return {vol: v, "vol#": b.map(k => k.close < k.open ? 1 : 0), ma: ma(i.mtype, b, v, i.len)}; }},
    OBV: {name: "On-balance volume", short: "OBV", group: "Volume", big: true, inputs: [pick("mtype", "Smoothing type", ["None", ...MA_TYPES], "None"), len(14, "Smoothing length", "mlen")], plots: [line("obv", "OBV", BLUE), line("ma", "Smoothing line", GOLD)],
      calc: (b, i) => { let s = 0; const o = b.map((k, j) => { if (j) s += Math.sign(k.close - b[j - 1].close) * (k.volume || 0); return s; }); return {obv: o, ma: i.mtype === "None" ? [] : ma(i.mtype, b, o, i.mlen)}; }},
    MFI: {name: "Money flow index", short: "MFI", group: "Volume", inputs: [len(14)], plots: [line("mfi", "MF", VIOLET)], levels: [level("hi", "Overbought", 80), level("lo", "Oversold", 20)],
      calc: (b, i) => { const t = src(b, "hlc3"), p = sum(b.map((k, j) => j ? (t[j] > t[j - 1] ? t[j] * (k.volume || 0) : 0) : null), i.len), q = sum(b.map((k, j) => j ? (t[j] < t[j - 1] ? t[j] * (k.volume || 0) : 0) : null), i.len); return {mfi: map(b.length, j => p[j] == null ? null : q[j] <= 1e-9 ? 100 : 100 - 100 / (1 + p[j] / q[j]))}; }},
    CMF: {name: "Chaikin money flow", short: "CMF", group: "Volume", inputs: [len(20)], plots: [line("cmf", "MF", GREEN)], levels: [level("zero", "Zero", 0)],
      calc: (b, i) => { const a = sum(b.map(k => k.high === k.low ? 0 : (2 * k.close - k.low - k.high) / (k.high - k.low) * (k.volume || 0)), i.len), v = sum(src(b, "volume"), i.len); return {cmf: map(b.length, j => v[j] ? a[j] / v[j] : null)}; }},
    RSI: {name: "Relative strength index", short: "RSI", group: "Momentum", inputs: [len(14, "RSI length"), source(), ...smooth], plots: [line("rsi", "RSI", VIOLET), ...smoothPlots],
      levels: [level("hi", "Upper band", 70), level("mid", "Middle band", 50), level("lo", "Lower band", 30)], fills: [{k: "bg", title: "Background between the bands", a: "hi", b: "lo", c: VIOLET, op: 7}],
      calc: (b, i) => { const r = rsi(src(b, i.src), i.len); return {rsi: r, ...smoothed(b, r, i)}; }},
    MACD: {name: "MACD", short: "MACD", group: "Momentum", inputs: [len(12, "Fast length", "fast"), len(26, "Slow length", "slow"), source(), len(9, "Signal smoothing", "sig"), pick("osc", "Oscillator MA type", MA_TYPES, "EMA"), pick("sma", "Signal line MA type", MA_TYPES, "EMA")],
      plots: [line("hist", "Histogram", GREEN, {type: "columns", c: [GREEN, UP2, RED, DOWN2], parts: ["Above zero, growing", "Above zero, falling", "Below zero, falling", "Below zero, rising"]}), line("macd", "MACD", BLUE), line("signal", "Signal", GOLD)], levels: [level("zero", "Zero line", 0)],
      calc: (b, i) => macd(b, src(b, i.src), i.fast, i.slow, i.sig, i.osc, i.sma)},
    STOCH: {name: "Stochastic", short: "Stoch", group: "Momentum", inputs: [len(14, "%K length"), len(3, "%K smoothing", "k"), len(3, "%D smoothing", "d")], plots: [line("k", "%K", BLUE), line("d", "%D", GOLD)],
      levels: [level("hi", "Upper band", 80), level("lo", "Lower band", 20)], fills: [{k: "bg", title: "Background between the bands", a: "hi", b: "lo", c: BLUE, op: 6}],
      calc: (b, i) => { const k = sma(stoch(b, src(b, "close"), i.len), i.k); return {k, d: sma(k, i.d)}; }},
    SRSI: {name: "Stochastic RSI", short: "Stoch RSI", group: "Momentum", inputs: [len(3, "K", "k"), len(3, "D", "d"), len(14, "RSI length"), len(14, "Stochastic length", "slen"), source()], plots: [line("k", "K", BLUE), line("d", "D", GOLD)],
      levels: [level("hi", "Upper band", 80), level("lo", "Lower band", 20)], fills: [{k: "bg", title: "Background between the bands", a: "hi", b: "lo", c: BLUE, op: 6}],
      calc: (b, i) => { const r = rsi(src(b, i.src), i.len), hh = highest(r, i.slen), ll = lowest(r, i.slen), k = sma(map(r.length, j => hh[j] == null ? null : hh[j] === ll[j] ? 0 : 100 * (r[j] - ll[j]) / (hh[j] - ll[j])), i.k); return {k, d: sma(k, i.d)}; }},
    CCI: {name: "Commodity channel index", short: "CCI", group: "Momentum", inputs: [len(20), source("hlc3"), ...smooth], plots: [line("cci", "CCI", BLUE), ...smoothPlots], levels: [level("hi", "Upper band", 100), level("mid", "Middle band", 0), level("lo", "Lower band", -100)],
      calc: (b, i) => { const x = src(b, i.src), m = sma(x, i.len), r = map(x.length, j => { if (m[j] == null) return null; let s = 0; for (let q = j - i.len + 1; q <= j; q++) s += Math.abs(x[q] - m[j]); return s ? (x[j] - m[j]) / (0.015 * s / i.len) : null; }); return {cci: r, ...smoothed(b, r, i)}; }},
    WR: {name: "Williams %R", short: "%R", group: "Momentum", inputs: [len(14), source()], plots: [line("wr", "%R", VIOLET)], levels: [level("hi", "Upper band", -20), level("lo", "Lower band", -80)], calc: (b, i) => ({wr: stoch(b, src(b, i.src), i.len).map(v => v == null ? null : v - 100)})},
    ROC: {name: "Rate of change", short: "ROC", group: "Momentum", inputs: [len(9), source()], plots: [line("roc", "ROC", BLUE)], levels: [level("zero", "Zero line", 0)], calc: (b, i) => { const x = src(b, i.src); return {roc: map(x.length, j => j < i.len || !x[j - i.len] ? null : 100 * (x[j] / x[j - i.len] - 1))}; }},
    MOM: {name: "Momentum", short: "Mom", group: "Momentum", inputs: [len(10), source()], plots: [line("mom", "Mom", BLUE)], levels: [level("zero", "Zero line", 0)], calc: (b, i) => { const x = src(b, i.src); return {mom: map(x.length, j => j < i.len ? null : x[j] - x[j - i.len])}; }},
    AO: {name: "Awesome oscillator", short: "AO", group: "Momentum", inputs: [len(5, "Fast length", "fast"), len(34, "Slow length", "slow")], plots: [line("ao", "AO", GREEN, {type: "columns", c: [GREEN, RED], parts: ["Rising", "Falling"]})],
      calc: (b, i) => { const x = src(b, "hl2"), a = sma(x, i.fast), z = sma(x, i.slow), o = map(x.length, j => a[j] == null || z[j] == null ? null : a[j] - z[j]); return {ao: o, "ao#": o.map((v, j) => j && v != null && o[j - 1] != null && v < o[j - 1] ? 1 : 0)}; }},
    TRIX: {name: "TRIX", short: "TRIX", group: "Momentum", inputs: [len(18)], plots: [line("trix", "TRIX", RED)], levels: [level("zero", "Zero line", 0)], calc: (b, i) => { const t = ema(ema(ema(b.map(k => Math.log(k.close)), i.len), i.len), i.len); return {trix: map(t.length, j => j && t[j - 1] != null ? 10000 * (t[j] - t[j - 1]) : null)}; }},
    ATR: {name: "Average true range", short: "ATR", group: "Volatility", inputs: [len(14), pick("mtype", "Smoothing", ["SMMA (RMA)", "SMA", "EMA", "WMA"], "SMMA (RMA)")], plots: [line("atr", "ATR", RED)], calc: (b, i) => ({atr: ma(i.mtype, b, tr(b), i.len)})},
    BBW: {name: "Bollinger BandWidth", short: "BBW", group: "Volatility", inputs: [len(20), source(), flt("mult", "StdDev", 2)], plots: [line("bbw", "BandWidth", BLUE)], calc: (b, i) => { const x = src(b, i.src), m = sma(x, i.len), d = dev(x, i.len, m); return {bbw: map(x.length, j => m[j] == null ? null : 200 * i.mult * d[j] / m[j])}; }},
    BBP: {name: "Bollinger Bands %b", short: "%b", group: "Volatility", inputs: [len(20), source(), flt("mult", "StdDev", 2)], plots: [line("bbp", "%b", TEAL)], levels: [level("hi", "Overbought", 1), level("mid", "Middle band", 0.5), level("lo", "Oversold", 0)],
      calc: (b, i) => { const x = src(b, i.src), m = sma(x, i.len), d = dev(x, i.len, m); return {bbp: map(x.length, j => m[j] == null || !d[j] ? null : (x[j] - m[j] + i.mult * d[j]) / (2 * i.mult * d[j]))}; }},
  };
  // the inputs of one indicator: its usual ones, with what was changed, kept inside what the formula can take
  function inputs(kind, given) {
    const out = {};
    CAT[kind].inputs.forEach(q => {
      let v = given ? given[q.k] : undefined;
      if (q.type === "int" || q.type === "float") { v = typeof v === "number" && isFinite(v) ? Math.min(q.max, Math.max(q.min, v)) : q.def; if (q.type === "int") v = Math.round(v); }
      else if (q.type === "source") v = SRC[v] ? v : q.def;
      else v = q.options.includes(v) ? v : q.def;
      out[q.k] = v;
    });
    return out;
  }
  return {CAT, SOURCES: Object.keys(SRC), inputs, run: (kind, b, given) => CAT[kind].calc(b, inputs(kind, given))};
})();
if (typeof module !== "undefined") module.exports = KIND;
