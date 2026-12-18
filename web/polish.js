// Shared helper for every Market Lab page, loaded before the page's own code.
// The pages poll the engine every 1 to 30 seconds. While a page can't be seen (another app section is open, the
// window is minimised, or a browser tab is in the background) those polls are skipped, and each skipped one runs
// once as soon as the page is visible again, so nothing shown is stale and no work is done for a hidden page.
(function () {
  if (window.__psPolish) return;
  window.__psPolish = true;
  var plain = window.setInterval.bind(window);
  var missed = new Set();
  window.setInterval = function (fn, ms) {
    if (typeof fn !== "function") return plain.apply(window, arguments);
    var rest = Array.prototype.slice.call(arguments, 2);
    var run = function () { fn.apply(window, rest); };
    return plain(function () {
      if (document.hidden) { missed.add(run); return; }
      run();
    }, ms);
  };
  document.addEventListener("visibilitychange", function () {
    if (document.hidden || !missed.size) return;
    var due = Array.from(missed);
    missed.clear();
    due.forEach(function (run) { try { run(); } catch (e) { setTimeout(function () { throw e; }); } });
  });
})();
