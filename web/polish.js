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
  var hiddenByApp = false, covered = false;
  var isHidden = function () { return hiddenByApp || covered || document.hidden; };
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

  // The chart of a stock or an index, over any Market Lab page: the full stock window (stock.html, KLineChart), the only chart
  // the pages have. The page under it rests until it is closed. strat: whose trades to show on it, or "edit:NAME", "pine:3"...
  window.__psChart = function (sym, strat, tf) {
    var old = document.getElementById("fullchart");
    if (old) old.remove();
    var w = document.createElement("div"), q = new URLSearchParams({sym: sym}), index = /^(NIFTY|BANKNIFTY|FINNIFTY|MIDCPNIFTY|SENSEX)$|^\^/.test(sym);
    w.id = "fullchart";
    // on the page itself, not in a part of it: these styles do not depend on the part's own
    w.style.cssText = "position:fixed;inset:0;z-index:400;background:var(--card)";
    if (strat) q.set("strat", strat);
    q.set("tf", tf || (index ? "5m" : "1d"));
    w.innerHTML = '<iframe title="Chart" src="/stock.html?' + q.toString().replace(/"/g, "%22") + '"></iframe><button aria-label="Close the chart">\u2715</button>';
    var end = function () {
      w.remove(); removeEventListener("message", said); removeEventListener("keydown", esc);
      if (!document.getElementById("fullchart")) { document.documentElement.style.overflow = ""; covered = false; check(); }
      window.dispatchEvent(new Event("ps-chart-closed"));
    };
    var said = function (e) { if (e.origin === location.origin && e.data === "ps-close") end(); };
    var esc = function (e) {                                          // while the keyboard is with the page and not the chart
      if (e.key !== "Escape") return;
      var d = f.contentDocument;
      if (!d || !d.getElementById("mx")) return end();
      f.focus();                                                      // the chart answers to it: it asks before unsaved code is lost
      d.body.dispatchEvent(new d.defaultView.KeyboardEvent("keydown", {key: "Escape", bubbles: true, cancelable: true}));
    };
    addEventListener("message", said);
    addEventListener("keydown", esc);
    w.querySelector("button").onclick = end;
    var f = w.querySelector("iframe");            // the chart brings its own close button; this one is for when it cannot load
    f.onload = function () { var d = f.contentDocument; if (d && d.getElementById("mx")) { var b = w.querySelector("button"); if (b) b.remove(); } f.focus(); };
    document.body.appendChild(w);
    document.documentElement.style.overflow = "hidden";          // one scroll bar: the chart's
    covered = true; check();
  };
})();

// Lists, colour boxes and questions, drawn by the page itself.
// A browser opens a <select>'s list, a colour picker and confirm() as separate windows. Inside the app the page is drawn
// off screen by WebView2 and has no window of its own to open them from, so they never appeared: every list looked dead.
// These are part of the page. The <select> and the colour box stay what they were (value, "input", "change").
(function () {
  if (window.__psPopups) return;
  window.__psPopups = true;
  var inApp = false;
  try { inApp = !!((window.chrome && window.chrome.webview) || (window.top.chrome && window.top.chrome.webview)); } catch (e) {}
  var box = null, owner = null, at = -1, typed = "", typedAt = 0;
  var tell = function (el, type) { el.dispatchEvent(new Event(type, {bubbles: true, composed: type === "input"})); };
  var LOOK = ["--card", "--ink", "--line", "--muted", "--blue", "--bluebg"];

  function shut(focus) {
    if (!box) return;
    var b = box, o = owner;
    box = owner = null; at = -1; typed = "";
    b.remove();
    o.removeAttribute("aria-expanded");
    if (focus && o.isConnected) o.focus({preventScroll: true});
  }
  // a panel under `el`: over everything (the browser's top layer), in the colours of the part of the page it is on
  function panel(el, cls) {
    shut();
    box = document.createElement("div"); owner = el;
    box.className = cls;
    var cs = getComputedStyle(el);
    LOOK.forEach(function (n) { var v = cs.getPropertyValue(n).trim(); if (v) box.style.setProperty(n, v); });
    // the page's own "clicked outside" handlers must not take a click in here for one
    ["pointerdown", "mousedown", "mouseup", "pointerup", "click", "dblclick"].forEach(function (t) { box.addEventListener(t, function (e) { e.stopPropagation(); }); });
    document.body.appendChild(box);
    if (box.showPopover) { box.setAttribute("popover", "manual"); box.showPopover(); }
    el.setAttribute("aria-expanded", "true");
  }
  function settle() {
    var r = owner.getBoundingClientRect(), gap = 3, edge = 6, below = innerHeight - r.bottom - gap - edge, above = r.top - gap - edge;
    box.style.minWidth = Math.min(r.width, innerWidth - 2 * edge) + "px";
    box.style.maxWidth = innerWidth - 2 * edge + "px";
    var want = Math.min(box.scrollHeight + 2, 340), up = want > below && above > below;
    box.style.maxHeight = Math.max(60, Math.min(340, up ? above : below)) + "px";
    var h = box.offsetHeight;
    box.style.left = Math.max(edge, Math.min(r.left, innerWidth - box.offsetWidth - edge)) + "px";
    box.style.top = Math.max(edge, up ? r.top - gap - h : r.bottom + gap) + "px";
  }

  // ---- lists
  var rows = function () { return box ? Array.prototype.slice.call(box.querySelectorAll(".psopt:not(.off)")) : []; };
  function mark(row, scroll) {
    if (!row) return;
    var old = box.querySelector(".psopt.at"); if (old) old.classList.remove("at");
    row.classList.add("at"); at = +row.dataset.i;
    if (scroll !== false) row.scrollIntoView({block: "nearest"});
  }
  function list(sel) {
    panel(sel, "pspop pslist");
    box.setAttribute("role", "listbox");
    var add = function (o, inGroup) {
      if (o.hidden) return;
      var d = document.createElement("div"), i = o.index;
      d.className = "psopt" + (o.disabled || (o.parentNode.tagName === "OPTGROUP" && o.parentNode.disabled) ? " off" : "") + (inGroup ? " in" : "") + (i === sel.selectedIndex ? " sel" : "");
      d.dataset.i = i; d.dataset.v = o.value; d.textContent = o.label || o.text || "\u00a0";
      d.setAttribute("role", "option"); d.setAttribute("aria-selected", i === sel.selectedIndex);
      box.appendChild(d);
    };
    Array.prototype.forEach.call(sel.children, function (c) {
      if (c.tagName !== "OPTGROUP") return add(c);
      var g = document.createElement("div"); g.className = "psgrp"; g.textContent = c.label; box.appendChild(g);
      Array.prototype.forEach.call(c.children, function (o) { add(o, true); });
    });
    box.addEventListener("mousedown", function (e) { e.preventDefault(); });              // the list keeps the keyboard
    box.addEventListener("mousemove", function (e) { var r = e.target.closest(".psopt:not(.off)"); if (r && +r.dataset.i !== at) mark(r, false); });
    box.addEventListener("click", function (e) { var r = e.target.closest(".psopt:not(.off)"); if (r) pick(r); });
    settle();
    mark(box.querySelector(".psopt.sel:not(.off)") || rows()[0]);
  }
  function pick(row) {
    var sel = owner, i = +row.dataset.i, v = row.dataset.v;
    if (!sel.isConnected && sel.id) sel = (root0 || document).getElementById(sel.id) || sel;      // drawn again meanwhile
    shut(true);
    if (!sel.options[i] || sel.options[i].value !== v) i = Array.prototype.findIndex.call(sel.options, function (o) { return o.value === v; });
    if (i < 0 || i === sel.selectedIndex) return;
    sel.selectedIndex = i;
    tell(sel, "input"); tell(sel, "change");
  }
  var root0 = null;
  function find(ch) {                                                    // typing jumps to a name, as in any list
    var now = Date.now(); typed = now - typedAt > 800 ? ch : typed + ch; typedAt = now;
    var all = rows(), from = all.findIndex(function (r) { return +r.dataset.i === at; }), q = typed.toLowerCase();
    if (/^(.)\1*$/.test(q)) { q = q[0]; from++; }
    for (var k = 0; k < all.length; k++) {
      var r = all[(Math.max(0, from) + k) % all.length];
      if (r.textContent.replace(/^[^\p{L}\p{N}]+/u, "").toLowerCase().indexOf(q) === 0) return mark(r);
    }
  }

  // ---- colours
  // the colours on offer (what a person may choose, not how the page looks)
  var SHADES = ("ffffff d1d4dc 9598a1 5d606b 2a2e39 000000 f23645 ff9800 ffeb3b 4caf50 089981 00bcd4 "
    + "2962ff 673ab7 9c27b0 e91e63 faa1a4 ffcc80 fff59d a5d6a7 70ccbd 80deea 90bff9 b39ddb "
    + "ce93d8 f48fb1 b22833 f57c00 fbc02d 388e3c 056656 0097a7 1848cc 512da8 7b1fa2 c2185b").split(" ").map(function (c) { return "#" + c; });
  function colours(inp) {
    panel(inp, "pspop pscol");
    box.setAttribute("role", "dialog"); box.setAttribute("aria-label", "Choose a colour");
    box.innerHTML = "<div class='g'>" + SHADES.map(function (c) { return "<button type='button' data-c='" + c + "' title='" + c + "' aria-label='" + c + "' style='background:" + c + "'></button>"; }).join("")
      + "</div><div class='m'><label>R<input type='range' min='0' max='255'></label><label>G<input type='range' min='0' max='255'></label><label>B<input type='range' min='0' max='255'></label></div>"
      + "<div class='h'><span></span><input type='text' maxlength='7' spellcheck='false' aria-label='Colour code'><button type='button' data-done='1'>Done</button></div>";
    var hex = box.querySelector(".h input"), dot = box.querySelector(".h span"), sl = box.querySelectorAll(".m input");
    var show = function (keepText) {
      var v = inp.value; dot.style.background = v; if (!keepText) hex.value = v;
      [1, 3, 5].forEach(function (p, i) { sl[i].value = parseInt(v.substr(p, 2), 16); });
      box.querySelectorAll("[data-c]").forEach(function (b) { b.classList.toggle("on", b.dataset.c === v); });
    };
    var set = function (v, keepText) { v = v.toLowerCase(); if (v !== inp.value) { inp.value = v; tell(inp, "input"); tell(inp, "change"); } show(keepText); };
    box.addEventListener("click", function (e) { var b = e.target.closest("button"); if (!b) return; if (b.dataset.c) set(b.dataset.c); if (b.dataset.done) shut(true); });
    box.addEventListener("input", function (e) {
      e.stopPropagation();
      if (e.target === hex) { var t = hex.value.trim(); t = t[0] === "#" ? t : "#" + t; if (/^#[0-9a-f]{6}$/i.test(t)) set(t, true); return; }
      set("#" + Array.prototype.map.call(sl, function (s) { return (+s.value).toString(16).padStart(2, "0"); }).join(""));
    });
    show(); settle();
  }

  // ---- what opens and closes them
  var first = function (e) { return (e.composedPath && e.composedPath()[0]) || e.target; };
  var inBox = function (e) { return box && e.composedPath().indexOf(box) >= 0; };
  var isList = function (el) { return el && el.tagName === "SELECT" && !el.multiple && el.size <= 1 && !el.disabled; };
  var isColour = function (el) { return el && el.tagName === "INPUT" && el.type === "color" && !el.disabled && (inApp || window.__psOwnColours); };
  addEventListener("mousedown", function (e) {
    if (inBox(e)) return;
    var el = first(e);
    if (el.tagName === "OPTION" || el.tagName === "OPTGROUP") el = el.closest("select");
    var again = box && owner === el;
    shut();
    if (!isList(el) || e.button !== 0) return;
    e.preventDefault();
    el.focus({preventScroll: true});
    root0 = el.getRootNode();
    if (!again) list(el);
  }, true);
  addEventListener("click", function (e) { var el = first(e); if (isColour(el)) { e.preventDefault(); colours(el); } }, true);
  addEventListener("keydown", function (e) {
    var el = first(e);
    if (!box) {
      if (isList(el) && (e.key === " " || e.key === "F4" || (e.altKey && (e.key === "ArrowDown" || e.key === "ArrowUp")))) {
        e.preventDefault(); e.stopImmediatePropagation(); root0 = el.getRootNode(); list(el);
      }
      return;
    }
    if (e.key === "Escape") { e.preventDefault(); e.stopImmediatePropagation(); return shut(true); }
    if (!box.classList.contains("pslist")) { if (e.key === "Enter" && inBox(e) && el.tagName === "INPUT") { e.preventDefault(); e.stopImmediatePropagation(); shut(true); } return; }
    if (e.key === "Tab") return shut();
    if (e.ctrlKey || e.metaKey) return;
    var all = rows(), n = all.findIndex(function (r) { return +r.dataset.i === at; });
    var to = {ArrowDown: n + 1, ArrowUp: n - 1, PageDown: n + 8, PageUp: n - 8, Home: 0, End: all.length - 1}[e.key];
    if (to !== undefined) mark(all[Math.max(0, Math.min(all.length - 1, to))]);
    else if (e.key === "Enter" || (e.key === " " && Date.now() - typedAt > 800)) { if (all[n]) pick(all[n]); }
    else if (e.key.length === 1) find(e.key);
    else return;
    e.preventDefault(); e.stopImmediatePropagation();
  }, true);
  addEventListener("scroll", function (e) { if (box && !(e.target instanceof Node && box.contains(e.target))) shut(); }, true);
  addEventListener("resize", function () { shut(); });

  // ---- questions: __psAsk("Delete it?") answers true or false; alert() is the same box with one button
  window.__psAsk = function (text, yes, only) {
    return new Promise(function (done) {
      shut();
      var d = document.createElement("div"), was = document.activeElement;
      d.className = "psask";
      d.innerHTML = "<div role='alertdialog' aria-modal='true'><p></p><div><button type='button' data-n='1'>Cancel</button><button type='button' class='y'></button></div></div>";
      d.querySelector("p").textContent = text;
      var y = d.querySelector(".y"), n = d.querySelector("[data-n]");
      y.textContent = yes || "OK"; if (only) n.remove();
      var end = function (v) { removeEventListener("keydown", keys, true); d.remove(); if (was && was.focus) was.focus({preventScroll: true}); done(v); };
      var keys = function (e) {
        e.stopImmediatePropagation();
        if (e.key === "Escape") { e.preventDefault(); end(false); }
        if (e.key === "Tab") { e.preventDefault(); (document.activeElement === y && !only ? n : y).focus(); }
      };
      addEventListener("keydown", keys, true);
      ["pointerdown", "mousedown", "click"].forEach(function (t) { d.addEventListener(t, function (e) { e.stopPropagation(); if (t !== "click") return; if (e.target === y) end(true); else if (e.target === n || e.target === d) end(false); }); });
      document.body.appendChild(d);
      if (d.showPopover) { d.setAttribute("popover", "manual"); d.showPopover(); }
      (only ? y : n).focus();
    });
  };
  window.alert = function (text) { window.__psAsk(String(text), "OK", true); };
})();
