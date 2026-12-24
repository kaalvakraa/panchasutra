// Shared helper for every Market Lab page, loaded before the page's own code.
// The pages poll the engine every 1 to 30 seconds, hold live streams open and draw on canvases. While a page can't
// be seen, none of that should run. A browser tab says so with document.hidden. Inside the app it never changes
// (the app's WebView2 keeps rendering off screen), so the app calls window.__psHidden(true|false) when its section
// is hidden, the window is minimised, locked or in the tray, or a stock window covers it. Either way:
// - polls are skipped, and each skipped one runs once as soon as the page is seen again, so nothing shown is stale;
// - live streams (EventSource) are closed, and opened again on return;
// - drawing loops registered with __psFrames stop (pages also redraw only when something changed).
(function () {
  if (window.__psPolish) return;
  window.__psPolish = true;

  // Colours come only from theme variables (v0.3). CV("--name") reads one for a canvas or a chart; a --x-RRGGBB
  // variable (a page's fixed accent colour, declared in polish.css) falls back to its own value if it is not found.
  // Canvases ask for the same few colours thousands of times a second, so each is read once per theme.
  var seen = {};
  window.CV = function (n) {
    if (seen[n] !== undefined) return seen[n];
    var v = getComputedStyle(document.documentElement).getPropertyValue(n).trim();
    v = v || (n.indexOf("--x-") === 0 ? "#" + n.slice(4) : "");
    if (document.readyState !== "loading") seen[n] = v;
    return v;
  };
  // The colour itself, whatever the theme (the PDF is always a white page).
  window.CF = function (n) { return "#" + n.slice(4); };
  // The app's theme (lib/appearance.dart sends its tokens): every page's own variable names are set from them, on the
  // page and on each Market Lab part's host (their :host rules would otherwise win). null goes back to the page's own.
  var NAMES = {bg: ["--bg"], card: ["--card"], card2: ["--card2", "--chip"], onSolid: ["--on"], border: ["--border"], text: ["--ink"], text2: ["--ink2"], muted: ["--muted", "--mut"],
               line: ["--line", "--ln"], bull: ["--up", "--bull", "--up2"], bear: ["--down", "--bear", "--down2"], accent: ["--blue", "--acc", "--x-2563eb"],
               warn: ["--gold", "--warn"]};
  var rgb = function (h) { h = h.replace("#", ""); return [0, 2, 4].map(function (i) { return parseInt(h.substr(i, 2), 16); }); };
  var mix = function (h, bg, a) { var c = rgb(h), b = rgb(bg); return "rgb(" + c.map(function (x, i) { return Math.round(x * a + b[i] * (1 - a)); }).join(",") + ")"; };
  var vars = function (t) {
    var out = {};
    Object.keys(NAMES).forEach(function (k) { if (t[k]) NAMES[k].forEach(function (n) { out[n] = t[k]; }); });
    if (t.bull && t.card) { out["--upbg"] = mix(t.bull, t.card, .14); out["--upmid"] = mix(t.bull, t.card, .45); out["--upR"] = rgb(t.bull).join(","); }
    if (t.bear && t.card) { out["--downbg"] = mix(t.bear, t.card, .14); out["--downmid"] = mix(t.bear, t.card, .45); out["--downR"] = rgb(t.bear).join(","); }
    if (t.accent && t.card) { out["--bluebg"] = mix(t.accent, t.card, .14); out["--bluemid"] = mix(t.accent, t.card, .45); out["--blueR"] = rgb(t.accent).join(","); }
    if (t.warn && t.card) { out["--goldbg"] = mix(t.warn, t.card, .14); out["--goldmid"] = mix(t.warn, t.card, .45); }
    return out;
  };
  var applied = [];
  window.__psTheme = function (t, keep) {
    var root = document.documentElement;               // the parts' shadow roots inherit these from the page
    applied.forEach(function (n) { root.style.removeProperty(n); });
    applied = [];
    if (t) {
      var v = vars(t);
      Object.keys(v).forEach(function (n) { root.style.setProperty(n, v[n]); applied.push(n); });
      root.classList.toggle("dark", !!t.dark);
      root.setAttribute("data-ps-theme", t.name || "app");
    } else {
      root.removeAttribute("data-ps-theme");
    }
    seen = {};
    window.__psThemeNow = t || null;
    if (!keep) { try { t ? localStorage.setItem("ps-theme", JSON.stringify(t)) : localStorage.removeItem("ps-theme"); } catch (e) {} }
    try { window.dispatchEvent(new CustomEvent("ps-theme", {detail: t})); } catch (e) {}
  };
  try { var saved = JSON.parse(localStorage.getItem("ps-theme") || "null"); if (saved) window.__psTheme(saved, true); } catch (e) {}
  // The pages' own light/dark button (hidden inside the app, where Settings > Appearance decides for every page).
  window.__psToggleDark = function () {
    var dark = !document.documentElement.classList.contains("dark");
    document.documentElement.classList.toggle("dark", dark);
    try { localStorage.setItem("ml-theme", dark ? "dark" : "light"); } catch (e) {}
    window.__psTheme(null);
    return dark;
  };
  var hiddenByApp = false;
  var isHidden = function () { return hiddenByApp || document.hidden; };
  window.__psIsHidden = isHidden;

  var plain = window.setInterval.bind(window);
  var missed = new Set();
  window.setInterval = function (fn, ms) {
    if (typeof fn !== "function") return plain.apply(window, arguments);
    var rest = Array.prototype.slice.call(arguments, 2);
    var run = function () { fn.apply(window, rest); };
    return plain(function () {
      if (isHidden()) { missed.add(run); return; }
      run();
    }, ms);
  };

  // live streams: closed while hidden (the engine then holds no stream loop for this page), reopened on return
  var Plain = window.EventSource, streams = new Set();
  if (Plain) {
    var Wrapped = function (url, opts) {
      var es = new Plain(url, opts), self = this;
      self.url = url; self._es = es; self._on = [];
      ["onmessage", "onerror", "onopen"].forEach(function (k) {
        Object.defineProperty(self, k, {get: function () { return self["_" + k]; }, set: function (f) { self["_" + k] = f; self._es[k] = f; }});
      });
      self.addEventListener = function (t, f, o) { self._on.push([t, f, o]); self._es.addEventListener(t, f, o); };
      self.removeEventListener = function (t, f, o) { self._on = self._on.filter(function (x) { return x[0] !== t || x[1] !== f; }); self._es.removeEventListener(t, f, o); };
      self.close = function () { streams.delete(self); self._es.close(); };
      self._pause = function () { self._es.close(); };
      self._resume = function () {
        var es2 = new Plain(self.url, opts);
        ["onmessage", "onerror", "onopen"].forEach(function (k) { if (self["_" + k]) es2[k] = self["_" + k]; });
        self._on.forEach(function (x) { es2.addEventListener(x[0], x[1], x[2]); });
        self._es = es2;
      };
      Object.defineProperty(self, "readyState", {get: function () { return self._es.readyState; }});
      streams.add(self);
      if (isHidden()) self._pause();
    };
    Wrapped.CONNECTING = 0; Wrapped.OPEN = 1; Wrapped.CLOSED = 2;
    window.EventSource = Wrapped;
  }

  // drawing loops: a page registers start/stop functions; they are stopped while hidden
  var frames = [];
  window.__psFrames = function (start, stop) { frames.push([start, stop]); if (isHidden()) stop(); };

  var change = function (hidden) {
    streams.forEach(function (s) { try { hidden ? s._pause() : s._resume(); } catch (e) {} });
    frames.forEach(function (f) { try { (hidden ? f[1] : f[0])(); } catch (e) {} });
    if (hidden || !missed.size) return;
    var due = Array.from(missed);
    missed.clear();
    due.forEach(function (run) { try { run(); } catch (e) { setTimeout(function () { throw e; }); } });
  };
  var was = isHidden();
  var check = function () { var h = isHidden(); if (h !== was) { was = h; change(h); } };
  document.addEventListener("visibilitychange", check);
  window.__psHidden = function (on) { hiddenByApp = !!on; check(); };
})();
