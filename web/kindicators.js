// The chart's indicators that KLineChart does not have, or works out differently. Every formula here is the one the
// scans use (ps/indicators.py), so a value on the chart is the value a filter saw. Plain arithmetic, no page needed:
// tests/test_kchart.py runs this file with Node and compares it with Python.
"use strict";
const KIND = (() => {
  const wilder = (xs, n) => {                                   // Wilder's smoothing, started at the first value
    const out = []; let v = null;
    xs.forEach(x => { v = v == null ? x : v + (x - v) / n; out.push(v); });
    return out;
  };
  const trueRange = b => b.map((k, i) => i ? Math.max(k.high - k.low, Math.abs(k.high - b[i - 1].close), Math.abs(k.low - b[i - 1].close)) : k.high - k.low);
  const ema = (xs, n) => { const a = 2 / (n + 1), out = []; let v = null; xs.forEach(x => { v = v == null ? x : v + (x - v) * a; out.push(v); }); return out; };

  const macd = (b, [f, s, g]) => {
    const c = b.map(k => k.close), a = ema(c, f), z = ema(c, s), line = a.map((x, i) => x - z[i]), sig = ema(line, g);
    return b.map((_, i) => i < s - 1 ? {} : {macd: line[i], signal: sig[i], hist: line[i] - sig[i]});
  };
  const atr = (b, [n]) => wilder(trueRange(b), n).map((v, i) => i < n - 1 ? {} : {atr: v});
  const supertrend = (b, [n, m]) => {                            // the same start and the same turns as ps/indicators._supertrend
    const a = wilder(trueRange(b), n); let pu = null, pd = null, prev = null;
    return b.map((k, i) => {
      if (i < n - 1) return {};
      const mid = (k.high + k.low) / 2, pc = i ? b[i - 1].close : NaN; let u = mid + m * a[i], d = mid - m * a[i];
      if (pd != null && !(d > pd || pc < pd)) d = pd;
      if (pu != null && !(u < pu || pc > pu)) u = pu;
      const up = prev == null ? false : prev === pu ? k.close > u : !(k.close < d);
      pu = u; pd = d; prev = up ? d : u;
      return up ? {up: d} : {down: u};
    });
  };
  const sma = (xs, n) => xs.map((_, i) => i < n - 1 ? null : xs.slice(i - n + 1, i + 1).reduce((s, v) => s == null || v == null ? null : s + v, 0)).map(v => v == null ? null : v / n);
  const stoch = (b, [n, k, d]) => {
    const raw = b.map((x, i) => {
      if (i < n - 1) return null;
      const w = b.slice(i - n + 1, i + 1), hi = Math.max(...w.map(q => q.high)), lo = Math.min(...w.map(q => q.low));
      return hi === lo ? 50 : 100 * (x.close - lo) / (hi - lo);
    });
    const K = sma(raw, k), D = sma(K, d);
    return b.map((_, i) => ({...(K[i] == null ? {} : {k: K[i]}), ...(D[i] == null ? {} : {d: D[i]})}));
  };
  return {macd, atr, supertrend, stoch};
})();
if (typeof module !== "undefined") module.exports = KIND;
