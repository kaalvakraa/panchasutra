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
