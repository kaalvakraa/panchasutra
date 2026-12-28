// Makes the PDF of many calls: one chart is loaded, drawn and sent before the next, so twenty need no more memory than one.
// A chart that does not come leaves a page that says so. The app shows this page in a small box and hears how it goes.
"use strict";
(async () => {
  const Q = new URLSearchParams(location.search), JOB = Q.get("job") || "", $ = id => document.getElementById(id);
  const HOST = window.chrome && window.chrome.webview ? window.chrome.webview : null, tell = m => { if (HOST) HOST.postMessage({type: "calls-pdf", ...m}); };
  const WAIT = 25000, SHOW = {"1d": 130, "15m": 110};                       // how long one chart may take, and how many candles a page shows
  let stopped = false, ended = false, asking = null;
  const step = (text, done, all) => { $("now").textContent = text; const p = Math.round(100 * done / all); $("bar").firstElementChild.style.width = p + "%"; $("bar").setAttribute("aria-valuenow", p); tell({state: "page", text, done, all}); };
  const end = (title, text, m, bad) => { ended = true; $("title").textContent = title; $("now").textContent = text; $("now").className = bad ? "bad" : ""; $("stop").style.display = "none"; tell({title, text, ...m}); };
  const cancel = async () => { if (ended || stopped) return; stopped = true; $("stop").disabled = true; if (asking) asking.abort(); await CALLPDF.post("cancel", {job: JOB}).catch(() => {}); end("Cancelled", "No PDF was made.", {state: "cancelled"}); };
  $("stop").onclick = cancel; window.__stopPdf = cancel;

  async function chart(c, tf) {
    asking = new AbortController(); const t = setTimeout(() => asking.abort(), WAIT);
    try {
      const d = await (await fetch(`/api/sm/chart?sym=${encodeURIComponent(c.symbol)}&tf=${tf}`, {signal: asking.signal})).json();
      if (d.error || !d.candles || !d.candles.length) throw new Error(d.error || "There are no candles for this stock.");
      return d;
    } catch (e) { throw e.name === "AbortError" ? new Error("The prices did not come in time.") : e; } finally { clearTimeout(t); asking = null; }
  }
  try {
    const job = await (await fetch("/api/ps/calls/pdf?job=" + encodeURIComponent(JOB))).json();
    if (job.error) throw new Error(job.error);
    const calls = job.calls, first = CALLPDF.summaryPlan(calls, job.left_out).length, failed = new Set(), light = CF("--x-ffffff");
    let n = first;
    await CALLPDF.ready();
    CALLPDF.fine(true);                                                      // for as long as this page lives: nothing here is for the screen
    const C = {up: CV("--up"), down: CV("--down"), upR: CV("--upR"), downR: CV("--downR"), ink: CV("--ink"), blue: CV("--blue"), muted: CV("--muted"), guide: CV("--muted"), chartBg: light, chartGrid: CV("--line"), chartLine: CV("--border")};
    let near = [];
    KC.open($("mc"), C); KC.levels(() => near);
    for (let i = 0; i < calls.length && !stopped; i++) {
      const c = calls[i], tf = c.kind === "intraday" ? "15m" : "1d", x = {tf, pic: null, made: job.made, now: c.price_now, number: () => ++n};
      step(`${c.symbol}: ${i + 1} of ${calls.length}`, i, calls.length + 1);
      try {
        const d = await chart(c, tf), k = d.candles, show = k.slice(-SHOW[tf]);
        near = CALLPDF.inRange(CALLPDF.marks(c), show);
        KC.load(c.symbol + "|" + i, tf, k); KC.view(k.length - SHOW[tf], k.length + 3); KC.chart.resize();
        await CALLPDF.frames(2); CALLPDF.recut();
        x.source = d.source && d.source.label; x.candle = CALLPDF.candleTime(k.at(-1).time, tf);
        if (!(x.now && x.now.ltp) && d.ltp) x.now = {ltp: d.ltp, label: x.source};
        x.pic = await CALLPDF.picture(c, light);
      } catch (e) { x.why = e.message || String(e); failed.add(c.symbol + "|" + c.kind); }
      c.now = x.now;
      if (!stopped) await CALLPDF.callPages(c, x, page => { if (stopped) throw new Error("stopped"); return CALLPDF.send(JOB, n, page); });
    }
    if (stopped) return;
    step("The first page: all calls in one table", calls.length, calls.length + 1);
    await CALLPDF.summary(calls, {made: job.made, totals: job.totals, left: job.left_out, failed}, (page, p) => CALLPDF.send(JOB, p + 1, page));
    if (stopped) return;
    const r = await CALLPDF.post("finish", {job: JOB, open: Q.get("noopen") !== "1"});
    $("bar").firstElementChild.style.width = "100%"; $("where").textContent = r.path;
    const miss = failed.size ? ` ${failed.size} chart${failed.size === 1 ? " was" : "s were"} not available: ${failed.size === 1 ? "its page says" : "their pages say"} so.` : "";
    end("The PDF is ready", `${calls.length} call${calls.length === 1 ? "" : "s"} on ${r.pages} pages${r.opened ? ", opened in your PDF reader" : ""}.${miss}`, {state: "done", path: r.path, pages: r.pages, failed: failed.size, opened: r.opened});
  } catch (e) {
    if (stopped) return;
    CALLPDF.post("cancel", {job: JOB}).catch(() => {});
    end("The PDF was not made", e.message || String(e), {state: "error"}, true);
  }
})();
