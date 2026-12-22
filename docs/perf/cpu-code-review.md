> Copied from the CPU review of 22 Dec 2026 (branch `panchasutra-v0.2` at 181915a). Paths under `/home/claude/work/cpu/` were the reviewers' sandbox: the benchmark scripts are in `docs/perf/bench/`, and the prototype patch is `docs/perf/prototype-cpu-fixes.diff`. Raw results and seed data were not kept; `bench/seed.py` recreates the seed.

# Panchasutra (Windows, branch `panchasutra-v0.2` @ 181915a): where the processor time goes, and how to cut it

Senior developer report, 22 Dec 2026. Nothing in the repository was changed. Experiments ran in two private worktrees:
`/home/claude/work/cpu/dev-repo` (untouched baseline) and `/home/claude/work/cpu/after-repo` (prototype fixes). The
prototype patch is `/home/claude/work/cpu/prototype.diff`. With it applied, all 520 engine tests pass (`pytest`, 44 s).

## 0. Summary

**What I measured** (Linux container, 2 cores, Python 3.13, numpy 2.5, pandas 3.0, headless Google Chrome): the real
engine (`app.serve`, started the way the Flutter app starts it) with a local stand-in for Angel One's WebSocket sending
SmartAPI binary packets for 520 stocks at about 945 ticks/s, a client process doing what the app's screens do, every
scan and model on its own, and the WebView pages in headless Chrome.
**What I only read:** the Flutter code and the Windows-only parts (WebView2 hosting, window and tray, process priority).

What I found, worst first:

1. **The web pages redraw every animation frame for as long as they are open** (stock window, Swing Lab inside the
   Market Lab dashboard, and the Smart Money and Sector Map chart pop-ups once one has been opened). Measured: an open,
   idle stock window takes **0.37 to 0.40 cores** in Chrome alone. With the prototype fix it takes **0.021 cores**,
   about 17 times less. In the app, each of those frames is also captured by the WebView plugin and drawn again by
   Flutter, which this figure does not include.
2. **Nothing pauses when the window is minimised, sent to the tray, or covered by the stock window.** Market Lab is the
   first section (tab 0) and is only suspended when you switch to another section. The stock window is never
   suspended. (From reading the code.)
3. **The engine runs at normal priority with no thread limits on Windows.** The Android build already runs the engine
   below the screens' priority and caps numpy at 2 threads (commit db28f74); the Windows build has neither.
4. **Market Lab's data engines run all day, even if Market Lab is never opened.** The app does not pass
   `--scanner-only`. Measured: Smart Money's refresh takes 0.7 to 0.8 s of CPU every 12 s, plus 5.3 s every minute
   late in the day. That is about 6% of a core at 11:00 and 15% at 15:15 on this machine, plus constant Yahoo and NSE
   polling.
5. **Periodic bursts on one core at normal priority.** Each measured on its own:
   - the self-healing sweep: 1.3 to 3.1 s of CPU every minute (0.05 to 0.09 s with the prototype, same results);
   - the intraday scan: 6 to 7 s every 5 minutes;
   - the end-of-day scan: 6 s;
   - the models: 56 s, 30 s and 7 s once a week, at the first start, and when drift is found;
   - the swing scan: 3.9 s at every engine start.
6. **Small costs paid on every tick or every quarter second, which Windows makes worse:**
   - `settings.json` is opened and parsed about 950 times a second (once per tick);
   - in free mode, the push loop calls `stat()` about 1,440 times a second to rebuild unchanged last-close prices.

   With the prototype fixes, the engine's own CPU drops 16 to 70% depending on the case (Section 5).

**The engine at steady state is not a multi-core hog.** With 520 stocks streaming, it averaged 0.07 to 0.10 cores on
this fast machine. Expect 2 to 3 times that on a typical laptop, plus Windows file-system and antivirus overheads.
The "starves other applications" symptom fits this mix:
- the WebView, plugin and Flutter rendering pipeline running at 60 frames a second, across several processes;
- work that continues when nobody is looking;
- single-core bursts, all at normal priority, competing equally with the user's foreground programs.

**A measurement trap, reported so nobody repeats it.** My first runs faked market hours with `libfaketime`
(LD_PRELOAD). They showed the engine stuck at 1.4 to 1.6 cores in GIL thrashing (30,000 futex calls a second; scans
taking over 3 minutes). That was an artefact: `libfaketime` intercepts `pthread_cond_timedwait`, which the GIL uses.
A two-thread pandas test went from 0.96 s to 23 s under `libfaketime` and showed nothing without it. Those runs are
quarantined in `results/invalid-libfaketime/`. All numbers below come from a clock shifted in Python only
(`bench/clock.py`).

## 1. Method

| Piece | What it does | File |
|---|---|---|
| Seed | 520 made-up stocks (5 years daily, 20 days of hourly and 5-minute bars), stock list, Angel One keys (fake), NSE token list, one EOD scan, the SHAP models | `bench/seed.py` |
| Tick server | separate process; Angel One SmartAPI mode-2 binary packets (123 bytes), 520 stocks, rates 0.3/0.8/2/4 ticks/s per stock as in `ps/feed/sim.py`, about 923 to 947 ticks/s | `bench/tickserver.py` |
| Engine run | the real `app.serve(port)` (not scanner-only, as `api.dart:112` starts it), offline sockets, Angel login and URL pointed at the tick server, clock shifted to 10:51 IST in Python; logs process CPU every second and per-thread CPU | `bench/engine_run.py`, `bench/run.sh` |
| App stand-in | separate process: the push channel `/api/ps/live/stream` for N symbols (like `LiveQuotes`), `/api/ps/status` every 3 s; optionally Market Lab (`/api/rt/stream`, `/api/tick` 1 s, `/api/sm/live` 4 s, `/api/lab/swing` 30 s) and the stock window (`/api/sm/quote` 1 s) | `bench/clients.py` |
| Call counter | counts calls and time of the suspect functions | `bench/instrument.py` |
| Profiles | py-spy (raw, per thread), cProfile, strace | `bench/pyspy_top.py` |
| Pages | headless `google-chrome --headless=new`, signed in with the one-time code; CPU of all Chrome processes for 30 s after 10 s, nobody touching the page; `/api/sm/chart` answered from stored bars | `bench/browser_cpu.py`, `bench/browser_run.sh`, `bench/p_chart.py` |
| Single parts | the sweep, both scans, the Smart Money cycle, the models, the GBT fit, the swing scan, the live-bar save, the routes | `bench/micro_*.py`, `bench/check_sweep.py` |

All results are in `/home/claude/work/cpu/results/`. "Cores" means CPU-seconds per wall second. This machine's cores are
fast (AVX-512 server). Headless Chrome uses software rendering (SwiftShader), so its "gpu-process" CPU overstates what a
real GPU would cost. Its "renderer" figure is the one that carries over to other machines.

## 2. Baseline numbers (original code)

### Engine, live, with the app stand-in

130 s runs, 945 ticks/s, sweep included.

| Scenario | Mean cores | Median | Peak 1-s | Notes |
|---|---|---|---|---|
| Broker stream, push 200 symbols, status every 3 s | 0.105 | 0.080 | 1.01 | spikes are the sweep (3 runs: 1.8 s, 1.2 s, ...) |
| Broker stream, two push connections × 520 symbols | 0.160 | 0.130 | 1.03 | pushes 150 KB/s of JSON to the app |
| Free mode (no broker), push 200 symbols | 0.135 | 0.100 | 0.99 | only 1 push message sent in 70 s; the loop still rebuilds 200 quotes 4×/s (101,012 `D._load` calls → `stat()`) |
| Broker, push 200 + Market Lab dashboard + stock window polling | 0.084 | 0.080 | — | `/api/rt/stream` pushes 70 KB/s |
| Intraday scan inside the running engine (first of the day) | 1.0 for 12 s | | | ticks kept flowing at about 940/s during the scan |

Top functions, py-spy, broker scenario, 120 s, 11.5 CPU-s:

| CPU share | What |
|---|---|
| 34% | WebSocket thread (`lab/prices.py` `Feed._run_ws` → parse → `_store` → hub) |
| 25% | `ps/live.py` `run`, of which `heal.sweep` is 16% (`gaps` 4%, `check_sources` 3%, `_resample` 7%) |
| 13% | the push loop `Handler.ps_stream` (`paper.quotes` 4%, `tag_quotes` 6%) |
| 7% | `feed.runtime.run` → `rebalance` → `score.top` (re-ranks both scans every 20 s) |

### Pages, idle, headless Chrome (cores)

| Page | Total | Renderer | GPU process (software) |
|---|---|---|---|
| Stock window `/stock.html?sym=…&tf=5m` | 0.37 to 0.40 | 0.15 to 0.18 | 0.18 to 0.21 |
| Stock window, daily | 0.37 | 0.17 | 0.20 |
| Swing Lab `/lab.html` | 0.29 | 0.10 | 0.19 |
| Market Lab dashboard `/` (offline, so Smart Money and Sector Map have no data) | 0.113 | 0.095 | 0.012 |

### Single parts, measured on their own (CPU-seconds)

| Part | Time | When it runs |
|---|---|---|
| Intraday scan, 520 stocks | 6.2 to 7.0 s | every 5 min, 09:20 to 15:30 |
| EOD scan | 6.0 to 6.4 s (9.1 s cold) | daily |
| Self-healing sweep, 520 stocks (105 / 345 minutes of bars) | 1.3 to 2.7 / 2.4 to 3.1 s | every 60 s in market hours |
| SHAP model, EOD | 56 s | weekly, first start, drift |
| SHAP model, intraday | 6.9 s | same |
| AI intraday model | 30 s | weekly after EOD, and on first use |
| Drift checks | 1.0 + 1.2 s | daily after EOD |
| Smart Money `cycle()`, 220 stocks | 0.67 to 0.81 s every 12 s; with structure (every 60 s) 0.8 s at 11:00, 5.3 s at 15:15 | all day in market hours, whether or not Market Lab is open |
| `/api/sm/live` at 15:15 | 563 KB every 4 s, 1.7 MB every 30 s; 100 ms to build | while the dashboard is shown |
| Swing scan | 3.9 s | every engine start, and after 16:00 |
| `ps/live._save` at 15:15 | 9.7 MB file, 79 ms | every minute |
| `/api/ps/score` | 60 ms (776 ms cold) | each call, not cached |
| `/api/ps/status` | 1 ms | every 3 s |

## 3. Findings, worst first

Each finding gives where it is, what happens and why it costs CPU, the evidence (**measured** or **read**), the fix,
the expected effect, the risk, and the test that would prove the fix.

### F1. The web pages redraw on every animation frame, forever

**Where**
- `web/stock.html:417-433`: `over()` ends with `requestAnimationFrame(over)`, started at `:384`.
- `web/stockwin.js:308-330`: wraps `over`; the AI label pulses with `Math.sin(now/500)`.
- `web/lab.html:225-253` and `:262`: `draw()` ends with `requestAnimationFrame(draw)`; this page is also mounted inside
  the Market Lab dashboard (`web/index.html:341`).
- `web/smart.html:919-934` (started at `:885`) and `web/sector.html:655-667` (started at `:624`): the chart pop-ups'
  overlays. Once a chart has been opened, they keep running after it is closed.

**What happens.** Every frame (60 Hz, or 120/144 Hz on such screens), each loop calls `clearRect` and redraws its whole
canvas, even when nothing has changed. A changed canvas means Chromium composites and presents a new frame. In the app,
the `webview_windows` plugin then captures that frame from the WebView2 visual and passes it to Flutter as a texture,
and Flutter re-composites its window for each texture frame. One open stock window therefore keeps three processes
(renderer, GPU, Flutter's raster thread) drawing 60 frames a second while nothing moves.

**Evidence (measured).**

| Page, idle | Before | Prototype | Version |
|---|---|---|---|
| Stock window, 5m | 0.396 cores | 0.023 | redraw only when something changes |
| Stock window, 1d | 0.373 cores | 0.021 | same |
| `lab.html` | 0.29 cores | 0.003 | same |

A first attempt that kept the per-frame loop but skipped drawing when nothing changed still cost 0.13 to 0.17 cores.
The loop itself, which reads coordinates from KLineChart every frame, was expensive, so the loop has to go.
The cost of the plugin's capture and of Flutter's raster thread is not included; it can only be measured on Windows.

**Fix** (prototype in `prototype.diff`).

`web/stock.html`: redraw only when asked:

```js
const OV = {key: "", until: 0, raf: 0, watching: false};
function ovKey() {               // everything the overlay depends on
  if (!(MD && KC.ready && $("modal").style.display === "flex")) return "off";
  const r = KC.range(), last = MD.candles.at(-1) || {};
  return [W, H, KC.width(), KC.height(), r.realFrom, r.realTo, KC.xi(0), KC.y(last.close), last.close, MD.candles.length,
          JSON.stringify(LAY), TR && TR.sym, TR && TR.trades && TR.trades.length, TR && TR.state && TR.state.state,
          MARKS.length, SMK.length, [...PINE.on].join()].join("|");
}
function over() {                // ask for one frame; draw only if the key changed or an animation runs
  if (OV.raf) return;
  OV.raf = requestAnimationFrame(() => { OV.raf = 0; const k = ovKey(), now = performance.now();
    if (k !== OV.key || now <= OV.until) { OV.key = k; overDraw(); }
    if (performance.now() <= OV.until) over(); });
}
function overWatch() {           // what asks for a frame
  ["pointerdown","pointermove","wheel","pointerup"].forEach(t => $("mcw").addEventListener(t, over, {passive: true, capture: true}));
  new ResizeObserver(over).observe($("mcw"));
  ["load","update","view","setType","levels"].forEach(f => { const g = KC[f]; KC[f] = function () { const r = g.apply(this, arguments); over(); return r; }; });
  setInterval(() => { if (ovKey() !== OV.key) over(); }, 1000);     // safety net
}
// the old body of over() becomes overDraw(); tdraw's grow-in sets OV.until = TT0 + 560 and calls over()
```

`web/stockwin.js`: wrap `overDraw` instead of `over`. While an AI signal is shown, keep its pulse going with
`OV.until = now + 100; over();`, or make the label steady. If KLineChart 10's
`subscribeAction('onVisibleRangeChange' | 'onZoom' | 'onScroll', over)` behaves as documented, use it in place of the
pointer listeners.

`web/lab.html`: keep frames only during the 1.5 s draw-in (`if (SWC && performance.now() - SWC.t0 < 1600)
requestAnimationFrame(draw)`). After that, redraw only on mousemove, mouseleave and `ResizeObserver`. Call `redraw()`
when new data arrives.

`web/smart.html` `over()` and `web/sector.html` `mover()`: the same pattern. Ask for a frame from Lightweight Charts'
`subscribeVisibleLogicalRangeChange` and `subscribeCrosshairMove`, from `ResizeObserver` and from data updates. Never
schedule a frame while `#modal` is hidden.

**Expected effect.** About 0.35 cores of Chromium time saved per open stock window, about 0.29 for the Swing Lab part,
and the matching plugin-capture and Flutter raster work on Windows. Probably the largest single cut in what the user
sees.

**Risk.** An overlay that lags behind the chart if a change misses every trigger. The 1-second safety net keeps any lag
to one second.

**Test.**
1. Headless Chrome, as in `bench/browser_cpu.py`: with the stock window open and idle, total Chrome CPU below 0.05 cores
   over 30 s, and the overlay canvas drawn 0 times in 5 idle seconds (count calls to `overDraw` through an injected
   script).
2. During a scripted drag, at least one redraw per pointer event.
3. Visual check: order blocks, FVG, trades and markers stay aligned while dragging and zooming.

### F2. Nothing pauses when the window is minimised, sent to the tray, or covered by the stock window

**Where**
- `flutter_app/lib/screens/market_lab.dart:102-118` (suspend and resume only on a `TickerMode` change);
  `:91` and `:113` swallow every suspend error (`.catchError((Object _) {})`).
- `flutter_app/lib/stock_window.dart` (no suspend at all).
- `flutter_app/lib/tray.dart:113` (`windowManager.hide()`, nothing else).
- `flutter_app/lib/main.dart:178` (the section remembered last, Market Lab by default), `:266-286` (`IndexedStack` with
  `TickerMode`).
- `flutter_app/lib/trade.dart:50-59` (`LiveQuotes.active` follows only `TickerMode`).
- `flutter_app/lib/state.dart:35-37` (status every 3 s, always).
- `flutter_app/lib/screens/health.dart:33` (every 15 s) and `screens/settings.dart:77` (every 4 s): both keep running
  while their section is hidden, because the `IndexedStack` keeps every section alive.

**What happens.** `TickerMode` only says which section is in front. Minimising the window, closing it to the tray on a
trading day, or opening the stock window dialog over Market Lab changes nothing:
- Market Lab's WebView2 keeps running all its timers, its 4-per-second stream and the loops of F1.
- The stock window's WebView keeps its 1-second polling and its per-frame overlay.
- `LiveQuotes` keeps its push connection open and rebuilds rows.
- The 3 s status poll keeps going.

`web/polish.js` claims polls stop "when the window is minimised". That holds in a browser tab, but not here: in
WebView2's composition hosting, `document.hidden` only changes when the host sets the controller invisible, and nothing
in the app does. polish.js also only wraps `setInterval`, not `EventSource`, `requestAnimationFrame` or `setTimeout`
loops.

**Evidence: read.** Not measurable here (needs Windows and WebView2). The cost while hidden equals the cost while
visible from F1, F4 and F10 combined.

**Fix.**
1. Add one app-wide `ValueNotifier<bool> appShown` (in `ui_state.dart` or a new `visibility.dart`). Set it from:
   - `AppTray` (it is already a `WindowListener`): `onWindowMinimize` → false; `onWindowRestore` and `onWindowFocus` → true;
   - `onWindowClose`, after `windowManager.hide()` → false; `_open()` → true;
   - an `AppLifecycleListener(onHide:, onShow:)` as a backstop.
2. Add `ValueNotifier<int> stockWindowsOpen`, increased in `openStockWindow` before `showDialog` and decreased in
   `whenComplete`.
3. `MarketLabScreen`: `shown = TickerMode.enabled && appShown.value && stockWindowsOpen.value == 0`. Listen to both
   notifiers and call `suspend()` or `resume()`.
4. `StockWindow`: listen to `appShown` and suspend or resume its controller.
5. Log suspend failures instead of swallowing them. WebView2's `TrySuspend` fails unless the controller is invisible;
   check whether `webview_windows`' `suspend()` sets `IsVisible=false` first. If it does not, use the host-to-page
   fallback in step 7.
6. Gate on `TickerMode.enabled && appShown`:
   - `LiveQuotes.active`;
   - the Health and Settings timers, copying `PaperScreen.didChangeDependencies`;
   - `AppState`: poll every 30 s while hidden instead of 3 s (the tray's own check is already 30 s), and skip
     `_progress` while hidden.
7. Page fallback: from Flutter, `executeScript("window.__psHidden && __psHidden(true|false)")`. In `polish.js`, that
   call sets the same flag `setInterval` checks, closes and reopens the `EventSource` in `index.html`, and stops the
   frame loops.

**Expected effect.** When minimised or in the tray, the WebView processes go to about 0, the plugin capture and
Flutter frames stop, and only the engine's own scheduled work remains.

**Risk.**
- The tray's quit-after-EOD check relies on status polls; 30 s is enough.
- Resuming must reload stale data: the pages already run skipped polls on visibility (`polish.js`), and the push
  channel sends a snapshot when it reconnects.

**Test.**
1. Widget test: pump `Shell` with a fake `WebviewController` factory, send `onWindowMinimize`, and expect
   `suspend()` calls and `LiveQuotes.active == false`; restore, and expect `resume()`.
2. Windows CI (`packaging/screens_ci.ps1`): open Market Lab, minimise, sample
   `\Process(msedgewebview2*)\% Processor Time` for 30 s; expect about 0.

### F3. The engine runs at normal priority with no thread limits on Windows

**Where**
- `engine.py:82-125` (no priority, no thread environment variables);
- `flutter_app/lib/api.dart:112` (`Process.start` with no `environment:` and no priority).
- Compare commit db28f74 on `panchasutra-android`: `EngineHost.kt` sets
  `THREAD_PRIORITY_BACKGROUND`, and `pboot/__init__.py` sets `OPENBLAS_NUM_THREADS`, `OMP_NUM_THREADS` and
  `MKL_NUM_THREADS` to 2.

**What happens.** Scans (6 to 7 s), models (up to 56 s), the sweep, Smart Money, and the first-run download (6
threads) all compete equally with the user's foreground programs, because Windows gives the engine the same priority
class as everything else.

**Evidence.**
- Read for the priority.
- Measured for BLAS: the engine does no heavy BLAS work (only `ps/indicators.py:309` `_wma`, a small matrix-vector
  product), and the models are single-threaded numpy (CPU equals wall time in every run). Thread caps are cheap
  insurance, not a fix.

**Fix.** At the top of `engine.py`, before anything imports numpy:

```python
import os, sys
for k in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_MAX_THREADS"):
    os.environ.setdefault(k, "2")

def lower_priority():
    """Below the app's window and other programs: the engine takes processor time they leave spare."""
    if sys.platform == "win32":
        import ctypes
        k = ctypes.windll.kernel32
        k.GetCurrentProcess.restype = ctypes.c_void_p
        k.SetPriorityClass.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
        k.SetPriorityClass(k.GetCurrentProcess(), 0x00004000)        # BELOW_NORMAL_PRIORITY_CLASS
    else:
        try:
            os.nice(5)
        except OSError:
            pass
```

Call `lower_priority()` first in `main()`. Optional on Windows 11: EcoQoS through
`SetProcessInformation(ProcessPowerThrottling, EXECUTION_SPEED)`. It moves the engine to efficiency cores and lower
clock speeds, which also stretches scans; I would leave it off at first.

Do not lower individual threads inside the engine. A low-priority thread holding the GIL would stall the feed thread.
The whole process at below-normal keeps the threads level with each other.

**Expected effect.** When the PC is busy, the user's programs and the Flutter window get the CPU first. The engine
gets idle time, and it is idle about 90% of the time anyway.

**Risk.** On a fully loaded PC, scans finish later (there are 5 minutes of slack). The 15:20 paper close is
network-bound and unaffected.

**Test.**
- `packaging/install_test.ps1`: `(Get-Process panchasutra-engine).PriorityClass -eq 'BelowNormal'`.
- A Windows-only pytest calling `engine.lower_priority()` and checking
  `psutil.Process().nice() == psutil.BELOW_NORMAL_PRIORITY_CLASS`.
- Check the variables are in place before numpy loads (`numpy.show_runtime()` thread count).

### F4. Market Lab's data engines run all day, even if Market Lab is never opened

**Where**
- `app.py:823-887` (`boot`: `sx.live.run`, `sm.feed.run` with `vol_loop`, `lab.live.run`, `lab.swing_live.run`, the
  hourly `slow`, the 10-minute `warm`, all unless `--scanner-only`), and `api.dart:112`, which never passes
  `--scanner-only`.
- `sm/feed.py:207-268` (`cycle`) and `:400-437` (`run`: every 12 s in market hours, with structure every 60 s;
  indices every 4 s).
- `sx/live.py:136-174` (NSE every 15 s, Yahoo every 5 s).

**What happens.** For 220 F&O stocks, every 12 s, `cycle()`:
- rebuilds pandas Series from Yahoo spark data and live minute closes;
- resamples to 5 minutes;
- builds paths;
- every minute, runs `smc.read` per stock.

Separately, it polls Yahoo spark (11 requests of 20 symbols every 12 s) and NSE market watch. All of this goes on with
the dashboard closed.

**Evidence (measured, `bench/micro_smart.py`, Yahoo replaced by made-up data).**
- `cycle(True, False)`: 0.67 s at 11:00, 0.75 s at 15:15.
- `cycle(True, True)`: 0.80 s at 11:00, **5.34 s at 15:15**.
- That is about 6% of a core at 11:00 and about 15% at 15:15 on this machine, before network handling, `vol_loop`,
  Sector Map and news.
- When the dashboard is open, `/api/sm/live` is 563 KB every 4 s and 1.7 MB every 30 s (100 ms of engine CPU to build).
  The page parses all of it.

**Fix: run on demand.**
1. New `lab/demand.py`: `touch()` and `wanted()`, where `wanted()` means a Market Lab request in the last 120 s.
2. In `app.Handler.do_GET`, call `demand.touch()` for `/api/sm/live`, `/api/sm/replay*`, `/api/horizon`,
   `/api/sector`, `/api/stock`, `/api/tick`, `/api/rt/stream`, `/api/status` and `/api/lab/*`. Leave out
   `/api/sm/chart` and `/api/sm/quote`, which the stock window calls and which need no loop.
3. In `sm/feed.run`, `sx/live.run`, `vol_loop`, `warm` and `slow`, start each pass with
   `if not demand.wanted(): time.sleep(5); continue`. Do the day's set-up (F&O list, `load_daily`, which is 220 Yahoo
   requests) on first demand.
4. Make the cycle itself cheaper: run `smc.read` only for the 40 tile stocks and the indices; extend the cached 5-minute
   bars and paths instead of rebuilding them.
5. Make the payload smaller: send only changed rows in the 4-second refresh.

**Expected effect.**
- The whole Smart Money, Sector Map, news and classification load drops to 0 while Market Lab is not shown (with F2
  this includes minimised and tray).
- About 6 to 15% of a core on this machine, likely 15 to 30% on a laptop late in the day, plus the network traffic.

**Risk.**
- Opening Market Lab shows the last snapshot, or "loading the tape", for one cycle (5 to 15 s).
- The Sector Map's "Replay today" records a snapshot every 5 minutes only while the loop runs. To keep that, keep
  `record()` on a cheap 5-minute schedule.

**Test.** Unit test with time and `fetch` patched:
- with no Market Lab request for 120 s, `sm.feed.run` makes no `fetch` or `cycle` calls in 3 loop passes;
- after a `/api/sm/live` request, it runs within one pass;
- `sx.live.run` behaves the same.

### F5a. The self-healing sweep builds 520 DataFrames every minute

**Where**
- `ps/live.py:194-195` calls `HEAL.sweep(symbols(), bars_1m)` every 60 s.
- `ps/heal.py:319-355` (`sweep`), `:357-376` (`gaps`), `:393-415` (`check_sources`), `ps/live.py:107-119` (`bars_1m`).

**What happens.** For each of the 520 stocks, every minute:
- `bars_1m` builds a tz-aware DataFrame;
- `gaps` builds `pd.date_range` and walks it minute by minute in Python, hashing Timestamps;
- `check_sources` resamples to 5 minutes and filters the stored table with `stored.index.date == day`, which creates
  1,500 Python date objects per stock, every minute.

The work grows through the day.

**Evidence (measured).**
- On its own: 1.3 s (5 minutes of bars), 1.7 s (105 minutes) and 2.4 s (345 minutes) of CPU; 2.7 to 3.1 s when there
  are gaps.
- Inside the engine: 1.2 to 2.3 s every minute, the 1-core spikes in the baseline timeline.

**Fix (prototype).**
- `heal.sweep_raw(symbols, raw_fn)` works on today's minute starts and closes straight from `LIVE.BARS`:
  - `gaps_raw`: numpy diff of minute integers;
  - `_closes5`: dict of 5-minute slots;
  - `_stored_closes`: today's stored 5-minute closes, cut once per table object and cached.
- `ps/live.raw_bars()` returns `(minutes, closes)` without a table.
- `live.run` calls `sweep_raw`. The old `sweep`, `gaps` and `check_sources` stay for the existing tests.

**Expected effect (measured).** 2.7 s → 0.05 to 0.27 s, and 3.1 s → 0.06 to 0.09 s. On 520 stocks with random gaps and
about 20% of stocks 5% away from Yahoo, the gap list and the "apart" list are identical (49/58 gaps, 107/105 apart;
`bench/check_sweep.py`). In the engine, the sweep now takes 0.07 s (0.25 to 0.44 s for the first, cold one).

**Risk.** Two code paths for the same check. Remove the old one once the tests are moved over.

**Test.** Turn `bench/check_sweep.py` into `tests/test_heal.py::test_sweep_raw_matches_sweep` (random gaps, apart
stocks, the 15:29 end, the trailing-gap rule), plus a time budget of under 0.3 s for 520 × 345 minutes.

### F5b. The scans recompute everything every 5 minutes and read values through pandas indexing

**Where**
- `ps/scanner.py:104-205` (`scan`), `ps/data.py:340-372` (`frames`: indicator tables for m15, h1 and d, over 400 to 500
  bars, per stock, per scan), `ps/indicators.py:164` (`build`).
- `ps/engine.py:62-76` (`value`: `f[field].iloc[i]` per condition) and `:84-131` (`check`).

**What happens.** Each intraday scan rebuilds the daily and hourly indicator tables for all 520 stocks, even though
they only change once an hour or once a day. Each condition then reads one scalar through
`DataFrame.__getitem__` + `.iloc`, which is pandas' slow path.

**Evidence (measured, cProfile, `bench/micro_scans.py`).**
- Intraday: 6.2 to 7.0 s per scan. Under cProfile, 13.1 s: `frames` 10.0 s, `indicators.build` 5.1 s, building
  DataFrames 2.4 s, `_resample` 2.0 s, `engine.evaluate` 1.9 s.
- EOD: 6.0 to 6.4 s. Under cProfile, 15.2 s: `engine.value` 5.4 s across 64,520 calls, `DataFrame.__getitem__` 3.6 s.

**Fix (deeper).**
1. Cache indicator tables per `(symbol, tf, last closed bar time, source table version)`. For intraday scans, reuse
   `d` and `h1` unless a new bar closed. Only `m15` changes every 15 minutes, and only the forming bar every 5.
2. In `evaluate`, convert the last 3 rows of each frame once per `(symbol, tf)` into
   `{field: numpy array}` (`f.iloc[-3:].to_dict("list")`, or `to_numpy` per column), and have `value()` index that.
   This is about 100× cheaper per read than `.iloc` on a column.
3. Optional: run the scan in a short-lived child process at below-normal priority (see the architecture report).

**Expected effect.** Intraday scan from about 6.5 s to an estimated 1.5 to 2.5 s; EOD from 6 s to about 3 s.

**Risk.** Cache invalidation must follow `ADJ.save` (splits), the live bars and the "early forming" setting. Compare
results stock by stock against the old path.

**Test.** For both kinds, on the seed and on `tests/helpers.walk` data, the new and old scans return identical hits,
stats and near lists. Add a benchmark assertion in `tests/test_speed.py`: a warm intraday scan of 300 stocks under X s.

### F5c. The models pin one core for up to a minute, at normal priority

**Where**
- `ps/xai.py:95-130` (`_grow`: `g[idx]` and `h[idx]` are gathered again for every feature, in the `for j` loop at
  `:111-112`), `:148-167` (`fit`), `:268` (`train` on all rows, 398,320 for EOD).
- `ps/ai_intraday.py:144-187` (`trades_for_day`, calling `costs.charges` 368,700 times).
- `ps/scheduler.py:139` and `:177-188` (training at start-up and after EOD); `ps/scanner.py:380-383`.

**Evidence (measured, `bench/micro_models.py`).**

| Model | CPU | Where the time goes |
|---|---|---|
| SHAP EOD | 56 s | `_grow` 38 s |
| AI intraday | 30 s | `_grow` 13 s, `costs.charges` 6 s |
| SHAP intraday | 7 s | |

Prototype GBT changes (`bench/micro_gbt.py`, 400,000 × 20, 30 trees):
- gathering `g[idx]` and `h[idx]` once per node and storing the bins column by column: 10.3 → 7.8 s, identical trees;
- training on a 100,000-row sample: 2.3 s.

**Fix.**
1. Hoist `gi, hi = g[idx], h[idx]` above the feature loop and use `B[:, j][idx]` on a column-major `B`
   (`np.asfortranarray` in `_bins`). Zero risk, 25%.
2. Sample at most about 100,000 training rows; the reported AUC is about 0.50 to 0.54 either way. About 4×.
3. Histogram subtraction: compute only the smaller child's histogram and take the larger as parent minus child.
4. In `trades_for_day`, compute charges with a vectorised `costs.charges_array` (one call per day).
5. Train in a child process (`multiprocessing` with spawn; `engine.py` needs `multiprocessing.freeze_support()` for
   PyInstaller) at idle priority, so the engine's threads and the GIL are untouched.

**Expected effect.** About 95 s of CPU → under 20 s, done off the engine's GIL and at idle priority.

**Risk.** Sampling changes the model a little (reported AUC). Keep a fixed seed.

**Test.**
- `fit` gives identical trees before and after the hoist (as in `micro_gbt.py`).
- AUC on the test split within ±0.01 of the full-data model.
- Training runs in a process whose `nice()` is idle.

### F6. The settings file is opened and parsed for every tick

**Where.** `ps/scanner.py:56-60` (`settings()`: `json.loads(SETTINGS.read_text())` on every call), reached through
`ps/heal.py:59-66` (`settings()` and `on()`) from `heal.guard` (`:143`) for every tick in `ps/live.py:186`. Also from
`feed/runtime.setting()` twice a second, `data.intraday_5m` per stock, `heal.suspect` and others.

**Evidence.**
- Measured: 123,813 calls in 130 s (about 950 a second, one per tick), 0.8 s of CPU on Linux (6.4 µs per call, served
  from page cache).
- Estimated for Windows, not measured: opening, reading and closing a small file from Python costs about 30 to 150 µs
  (NTFS, plus Defender's filter on every open). That is about 3 to 14% of a core for this alone. The same function
  already caches a similar setting for 10 s in `ps/replay.py:40-49` (`Recorder.enabled`).

**Fix (prototype).** In `ps/scanner.py`, keep the parsed settings and look at the file's
`(path, mtime_ns, size)` at most once a second; invalidate in `save_settings`; return a copy. `heal.on()` gets it for
free.

**Expected effect (measured).** File reads from about 950/s to at most 1/s; the CPU of the calls on Linux from
0.80 s to 0.09 s per 124k calls.

**Risk.** An edit to `ps/settings.json` made outside the app takes effect within 1 s. All tests pass, including
`test_marketcheck`, which points `SC.SETTINGS` to another file; that is why the path is part of the key.

**Test.** Patch `pathlib.Path.read_text` to count calls, push 1,000 ticks through `live.take` and `heal.guard`, and
assert at most 2 reads. A `save_settings` change is seen at the next call.

### F7. The push channel rebuilds every quote four times a second, even when nothing changed

**Where.**
- `app.py:570-622` (`ps_stream`: `time.sleep(0.25)` then
  `RT.tag_quotes(PAPER.quotes(syms))` for all symbols, up to 600).
- `ps/paper.py:435-442` (`quotes`: `broker_quote` calls `AN.enabled()` per symbol; on a miss, `_last_close` calls
  `D._load` 3 times, each a `stat()` and pandas indexing).
- `ps/paper.py:400-411` (`_last_close`).

**Evidence (measured).**
- Free mode, idle channel of 200 symbols: 0.10 to 0.135 cores. 101,012 `D._load` calls in 70 s, which is about
  1,440 `stat()` a second. Only 1 message was actually sent.
- Broker mode with 2 × 520 symbols: `paper.quotes` 4.7 s and `tag_quotes` 1.5 s per 70 s.
- `stat()` on Windows opens a handle (`CreateFile` / `GetFileInformationByHandle`) and is several times slower than on
  Linux (estimate).

**Fix.**
- Quick (prototype): `quotes()` checks `AN.enabled()` once per call (`broker_quote(s, _checked=True)`) and keeps
  `_last_close` results for 60 s per symbol (`_CLOSE`).
- Next step:
  - only re-tag and compare the symbols whose `AN.HUB[s]["seq"]` or `_QUOTES[s]["t"]` changed since the last pass;
  - do a full pass every `LABEL_EVERY` (10 s) and whenever any stream connection's health flips.

  A first version of this broke
  `test_push_channel_sends_a_snapshot_then_only_changes_at_most_once_a_second`. That test injects prices through
  `PAPER.quotes`, so the change test must also cover that source (or the test must feed `AN.HUB`). Then consider a
  1-second pass interval: the app already gets at most 1 update per stock per second, and 4 batches a second mean 4
  rebuilds a second in Flutter (F9).

**Expected effect (measured, with F5a, F6 and F8).** Free mode 0.135 → 0.040 cores (median 0.100 → 0.010; `D._load`
101,012 → 1,978); broker, 200 symbols: 0.105 → 0.088; broker, 2 × 520: 0.160 → 0.098. The changed-only pass cut the
broker 200-symbol case to 0.064 before I backed it out over the test.

**Risk.** Last-close prices can be up to 60 s stale after the EOD refresh, which is harmless.

**Test.** Existing `tests/test_feed_app.py`, plus: free mode, 200 symbols, 5 s of the push loop gives at most 400
`D._load` calls.

### F8. The stream ranking re-runs the Top 10 scoring every 20 seconds

**Where.**
- `ps/feed/runtime.py:258-269` (`PRIO_TTL` 20 s for top10 and hits, 60 s for universe) and `:329-357` (`rebalance`
  every 5 s).
- `ps/scheduler.py:92-99` (`top10()` → `SCORE.top` × 2) and `:57-83` (`stream_priority()` → `SCORE.top` × 2, hits,
  stats).
- `ps/score.py:173-266` (`top`: reads every hit and stat from SQLite, decodes JSON, computes `liquidity()` per row
  through `D._load` at `:90-99`).

**Evidence (measured).**
- `score.top` was called 20 times in 130 s; 60 ms warm, 776 ms cold on this machine.
- It is recomputed although the result can only change when a scan is saved (every 5 minutes at most).

**Fix (prototype).** In `ps/scheduler.py`, `_ranked(what, fn)` keeps the lists keyed on
`(today, latest intraday scan id, latest EOD scan id)`; `top10` and `stream_priority` go through it.

**Expected effect (measured).** `score.top` calls in 130 s: 20 → 8, including the cold start; then about 2 per new
scan.

**Risk.** A change of filters or settings is reflected at the next scan. Add the filters file's mtime to the key if
that matters.

**Test.** With unchanged scans, 10 `rebalance()` calls make at most 2 `SCORE.top` calls; after `S.save_scan`, the next
`rebalance` recomputes.

### F9. Flutter rebuilds whole lists up to 4 times a second and animates every price change

**Where**
- `flutter_app/lib/trade.dart:79-95` (`notifyListeners()` for every push message);
- `screens/scan.dart:213` and `:315-323` (a `ListenableBuilder` around the whole `ListView` and the "past the entry"
  counter);
- `screens/score.dart:128` (a `ListenableBuilder` around the whole Top 10 body);
- `trade.dart:240-272` (`TickingPrice`: `AnimatedDefaultTextStyle` with 250 ms plus a 600 ms `Timer` and `setState` per
  change);
- `widgets.dart:178` (`SourcePill` uses `AppScope.of`, so every visible row rebuilds whenever the status changes, which
  is about every 3 s);
- `screens/paper.dart:199` (`ListView(children: …)`, not virtualised, rebuilt every second);
- `api.dart:203-229` (push JSON decoded on the UI isolate).

**What happens.** The engine sends batches 4 times a second, each with a different set of stocks. Each batch rebuilds
every visible row, and each changed price starts a 250 ms implicit animation and a 600 ms flash. With dozens of
visible stocks ticking, Flutter renders almost continuously at the display's refresh rate during market hours. The
status poll changes `status` on nearly every call (latency p50, sources), so every row with a `SourcePill` rebuilds
every 3 s.

**Evidence: read.** Not measured, since Flutter cannot run here. Push volume measured: 30 KB/s for 200 symbols and
150 KB/s with two 520-symbol channels.

**Fix.**
1. `LiveQuotes` keeps a `Map<String, ValueNotifier<Map?>>`; rows wrap only the price, tag and plan-status cells in
   `ValueListenableBuilder(quoteOf(sym))`. Drop the list-wide `ListenableBuilder`. The "past the entry" counter gets its
   own listener, updated at most once a second.
2. `TickingPrice`: no implicit animation. Set the flash colour, then clear it with one `setState` after 600 ms, or
   skip flashing in lists longer than about 30 rows.
3. Move `sources` out of `AppState.status` into its own `ValueNotifier`, and compare the status without `sources` and
   `live.p50`, so a quiet poll rebuilds nothing.
4. `PaperScreen`: `ListView.builder`.
5. Optional: decode push messages above about 16 KB in a long-lived isolate.

**Expected effect.** Frames on the list screens only when a price actually changes, and only the changed cells
rebuilt. Estimated large cuts in UI and raster CPU during market hours.

**Risk.** Low; purely presentational.

**Test.**
- Widget test with a fake engine pushing 4 batches a second for 200 symbols: count `build` calls of the row widget;
  only changed rows rebuild.
- `flutter_driver` `traceAction` on the scan screen for 10 s of pushes: frame count well below 600; compare
  before and after.

### F10. Market Lab's stream sends every symbol 4 times a second, and Smart Money re-renders 4 times a second

**Where.**
- `app.py:542-568` (`stream`: every 250 ms, `AN.snapshot(seq)` copies every changed symbol under `AN._LOCK` and sends
  them all).
- `web/index.html:186-197` (one `EventSource` for the whole page; every part gets every tick).
- `web/smart.html:794` (`fastRender` with DOM patches, `draw()` and `beads()` every 250 ms while ticks arrive),
  `:851` (`load` every 4 s, 563 KB; full 1.7 MB every 30 s), `web/sector.html:594` (`/api/tick` every 1 s).

**Evidence (measured).** `/api/rt/stream` carried 4.9 MB in 70 s (70 KB/s) for 520 ticking stocks. The page parses all
of it although it shows 40 tiles, the indices and maybe one chart.

**Fix.**
- `/api/rt/stream?symbols=…`: the dashboard sends the tile symbols, the indices and the open chart symbol, and updates
  the list when the top-40 line-up changes. The server filters `AN.snapshot` to those symbols.
- Send at 1 s instead of 250 ms, and set Smart Money's `fastRender` to 1 s (a product decision: the beads would move
  once a second).
- Send row deltas in the 4 s `load`.

**Expected effect.** About 10× fewer bytes, parsing and re-renders while the dashboard is shown. Small on the engine
(about 0.01 cores measured).

**Risk.** Smart Money's motion becomes less smooth.

**Test.** `/api/rt/stream?symbols=A,B` sends only A and B; bytes per minute below a set limit.

### F11. The same daily history is downloaded and processed by four subsystems

**Where.**
- `lab/live.py:202-207`: at 16:00, `bars.fetch_all` downloads 5m, 60m and 1d for every stock, merging and re-pickling
  each file.
- `ps/scanner.py:362` → `ps/data.py:179-195` `refresh_eod`: at 16:15, 60m and 5m (5 days) plus 1d for the same
  stocks and files.
- `sx/universe.py:107-132`: a year of daily bars for the Nifty 500 again, once a day, 0.2 s apart.
- `sm/feed.py:110-127` `load_daily`: 220 daily downloads at each day start.

**Evidence: read.** Network-bound; each merge is a `read_pickle` + `concat` + `to_pickle` per file, done twice for the
same files in the evening.

**Fix (deeper).** One daily refresh owner (`ps/data`). `lab/live` and `sx/universe` read the stored bars instead of
downloading their own. See the architecture report.

**Expected effect.** About half of the evening's download and merge work, plus about 700 fewer Yahoo requests a day.

**Risk.** Market Lab code expects its own formats; needs adapters.

**Test.** One evening's replay counts Yahoo requests per symbol and timeframe: exactly 1.

### F12. Smaller items

- `ps/live.py:197` (`_save` every 60 s) rewrites the whole day's 1-minute bars: 9.7 MB at 15:15 (79 ms of CPU,
  measured). On Windows, Defender rescans the rewritten file each time (estimate). Fix: append only the minutes closed
  since the last save, or save every 5 minutes plus at the close.
- `lab/swing_live.py:230-241`: a full swing scan (3.9 s, measured) at every engine start. Fix: skip it if today's
  result file exists, or run it on first demand (F4).
- `screens/health.dart:33` and `screens/settings.dart:77`: timers run while hidden (covered in F2).
- Not an issue (checked): per-tick parsing and candle building cost about 0.06 cores at 945 ticks/s; ticks kept up at
  about 940/s during a 12 s scan; numpy/BLAS threads are unused in practice.

## 4. Quick wins (under an hour each) and deeper changes

**Quick wins**, in the order I would do them:

1. F3: below-normal priority and thread variables in `engine.py` (15 min).
2. F1: stock window overlay on demand (`stock.html`, `stockwin.js`) (prototype; 45 min with drag and AI-label checks).
3. F1: Swing Lab `draw()` loop (prototype; 15 min).
4. F2: suspend both WebViews on minimise and tray, and Market Lab while the stock window is open; gate the Health and
   Settings timers; slower status polling while hidden (about 1 h).
5. F6: settings cache (prototype; 20 min).
6. F5a: `sweep_raw` (prototype; 30 min plus moving the check into a test).
7. F7: `paper.quotes` once-per-call broker check and 60 s last-close cache (prototype; 20 min).
8. F8: ranking cache (prototype; 20 min).
9. F5c: hoist `g[idx]` and `h[idx]` in `xai._grow` (10 min, identical trees).
10. F1: `smart.html` `over()` and `sector.html` `mover()`, same pattern as the stock window (45 min).

**Deeper changes:**

- F4: Market Lab loops on demand, and a cheaper `cycle()` (0.5 to 1 day).
- F5b: incremental indicator tables and fast condition reads in scans (1 to 3 days).
- F5c: row sampling, histogram subtraction, vectorised charges, training in a child process at idle priority (1 day).
- F7, second step: the changed-only push pass with the test adapted, and possibly a 1 s pass (half a day).
- F9: per-row listeners, no implicit animation, a separate notifier for sources, virtualised Paper list (1 day).
- F10: filtered, 1 Hz dashboard stream and deltas (half to 1 day).
- F11: one owner for daily data (1 to 2 days; architecture).

## 5. Numbers: before and after the prototype

Engine, same harness, same seed, 945 ticks/s. The "after" runs use `after-repo` with F5a, F6, F7 (quick form) and F8.

| Scenario | Before | After | Change |
|---|---|---|---|
| Broker, push 200, status 3 s (130 s, incl. sweeps), mean cores | 0.105 | 0.088 | −16% |
| Broker, peak 1-s spike (sweep) | 1.01 | 0.49 (the first, cold sweep; later ones about 0.1) | |
| Broker, push 2 × 520, mean cores | 0.160 | 0.098 | −39% |
| Free mode, push 200, mean / median cores | 0.135 / 0.100 | 0.040 / 0.010 | −70% / −90% |
| `settings.json` reads per tick | 1 (about 950/s) | about 0 (≤ 1/s) | |
| `heal` sweep CPU per minute, 520 stocks (on its own) | 2.7 to 3.1 s | 0.05 to 0.09 s (0.27 cold) | about −97% |
| `score.top` calls in 130 s | 20 | 8 (incl. cold start) | |
| `D._load` calls, free mode, 70 s | 101,012 | 1,978 | −98% |
| Stock window page, idle (Chrome total) | 0.37 to 0.40 | 0.021 to 0.023 | about −94% |
| Swing Lab page, idle | 0.29 | 0.003 | −99% |
| Market Lab dashboard (offline data) | 0.113 | 0.095 | |
| `xai.fit`, 400k × 20, 30 trees | 10.3 s | 7.8 s (hoist); 2.3 s (100k sample) | |
| Engine tests | 520 pass | 520 pass | |

Not prototyped, so only "before" numbers exist: the intraday and EOD scans (6 to 7 s), Smart Money (0.7 s every 12 s;
5.3 s every minute at 15:15), the model training (56 + 30 + 7 s) and the Flutter changes.

## 6. What the docs claim, and what the code does

| Claim | Where | What the code does |
|---|---|---|
| Market Lab is "paused while another section is open" | `APP_DESCRIPTION.md` §7, `market_lab.dart:101-118` | **Partly true.** It suspends WebView2 on a section switch, but swallows errors (`TrySuspend` fails on a visible controller; check `webview_windows`). It does **not** pause when the window is minimised, in the tray, or behind the stock window. |
| "While a page can't be seen (… the window is minimised …) those polls are skipped" | `web/polish.js:1-4` | **Not true in the app.** `document.hidden` does not change inside the app's WebView2 on minimise, because nothing sets the controller invisible. Only `setInterval` is wrapped, not `EventSource`, `requestAnimationFrame` or `setTimeout` loops. |
| "Simulated live feed, 520 stocks … 161 s of processor time (0.7% of real time)" | `APP_DESCRIPTION.md` §9 | **It measures something else.** `ps/feed/soak.py` times only `FeedHub.on_tick` and the coalescer in isolation. It leaves out the WebSocket and parse path, `_store`, `ps/live`'s second candle builder, `heal.guard`, the sweep, the push loop, the ranking and the Market Lab threads. The real engine used 7 to 10% of a core at steady state here, 10 to 14 times that figure, before Windows overheads. |
| "Keeping the scans in their own program means the app window never waits for them" | `engine.py` docstring | True for the window. But the engine shares the CPU at normal priority with everything else (F3). |
| "The app receives at most one update per stock per second" | §4.1 | True per stock, but sent as 4 batches a second, each triggering a full list rebuild (F9). |

## 7. Files

- Report: `/home/claude/work/cpu/senior-dev-report.md`
- Prototype patch (engine F5a, F6, F7, F8; web F1 for the stock window and Swing Lab): `/home/claude/work/cpu/prototype.diff`, applied in
  `/home/claude/work/cpu/after-repo`
- Benchmarks and harness: `/home/claude/work/cpu/bench/` (`run.sh NAME SECONDS START_UTC "ENGINE FLAGS" "CLIENT FLAGS" [1=py-spy]`;
  set `PS_REPO=/home/claude/work/cpu/after-repo` for the after runs; `browser_run.sh`; `micro_*.py`)
- Raw results: `/home/claude/work/cpu/results/` (`real1`, `free200`, `b600x2`, `labwin`, `scan_real`, `B_prof` before;
  `A_*` after; `br1`–`br7` pages; `invalid-libfaketime/` must not be used)
- Seed data: `/home/claude/work/cpu/seed520` (made with `bench/seed.py`)
