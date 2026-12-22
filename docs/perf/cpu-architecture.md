> Copied from the CPU review of 22 Dec 2026 (branch `panchasutra-v0.2` at 181915a). Paths under `/home/claude/work/cpu/` were the reviewers' sandbox: the benchmark scripts are in `docs/perf/bench/`, and the prototype patch is `docs/perf/prototype-cpu-fixes.diff`. Raw results and seed data were not kept; `bench/seed.py` recreates the seed.

# Panchasutra on Windows: processor use, system-level design

Branch read: `origin/panchasutra-v0.2` at 181915a (worktree `/home/claude/work/cpu/arch-repo`). Android branch commit
db28f74 read for comparison. Nothing in the repository was changed.

What was run and what was not:

- **Run (Linux container, 2 vCPU, Python 3.13, numpy 2.5, pandas 3.0):** the engine's real code paths, with no
  network, on 520 made-up stocks seeded by `ps.soak.seed_history`. Scripts in `/home/claude/work/cpu/bench/`. This
  container is about 1.5 times slower than GitHub's runner (intraday scan without live bars: 5.6 s here, 3.68 s in
  `docs/reports/performance_520.md`). File operations on Windows with Defender cost more than here, so the
  file-touching numbers below are lower bounds.
- **Not run:** anything Windows-only (priorities, EcoQoS, job objects, WebView2, the Flutter runner, Defender). These
  are specified by API name, constant, struct and file, and are marked *not run*. The webview plugin's behaviour was
  read from its source (`jnschulze/flutter-webview-windows`, commit ed81bbe, the code behind `webview_windows` 0.4.0).

---

## 0. The answer in brief

The engine is one Python process (one GIL), so on its own it rarely uses more than one core. The machine runs dry
because of five structural causes that add up across the engine, the Flutter process and the WebView2 processes:

1. **Work nobody is looking at.** The app starts the engine without `--scanner-only`, so Market Lab's analytics run
   all session even if Market Lab is never opened. Smart Money costs 0.53 s of CPU every 12 s plus a 5.0 s burst
   every 60 s. Strategy Lab costs 1.65 s every 60 s. Add the Sector Map, the hourly universe build and news.
   Together that is about 0.12 to 0.15 of a core.
2. **Recomputing on timers instead of sending changes.** Measured costs:
   - The push loop rebuilds every subscribed quote four times a second: 110 ms a pass for 600 symbols without a
     broker, so up to 0.44 core per open screen.
   - `settings.json` is read and parsed once per tick on the ingest path, so about 1,000 file reads a second.
   - HEAL.sweep rebuilds the whole day every minute: 1.6 to 4.8 s.
   - The live day file is rewritten whole every minute: 10 MB at 15:29.
   - The intraday scan recomputes candles that have not changed. 6 of 7 intraday filters are 15-minute and 1 is
     hourly, so two scans out of three see no new candle. Each still costs 10.8 s at 15:25.
   - Each end-of-day retry scans everything and only then finds coverage below 95%.
3. **No end-to-end idea of visibility.**
   - Screens use `TickerMode`, which does not change when the window is minimised or sent to the tray.
   - The webview plugin renders every WebView into an off-screen, message-only window
     (`CreateWindowEx(..., HWND_MESSAGE, ...)`, `put_IsVisible(true)`) and captures each frame with
     Windows.Graphics.Capture. So Market Lab and the stock window keep rendering and being captured while the app
     is minimised or in the tray, unless `suspend()` is called.
   - Smart Money's canvas animation runs at 30 fps whenever its page is visible.
4. **Background jobs at full speed during market hours:**
   - SHAP training when the engine starts (52 s of one core for the end-of-day model here; the hourly model is
     a second run).
   - The AI intraday model trains as soon as the chart asks for it.
   - Smart Money's daily load (about 210 Yahoo calls).
   - In free mode, a Yahoo refresh every 5 minutes that merges and rewrites 210 pickles.
5. **No priorities, no caps, no awareness of how busy the PC is.**
   - The engine runs at NORMAL, like the user's foreground app.
   - No thread caps are set (Android got them in db28f74; Windows did not).
   - There is no Performance setting.
   - Nothing backs off on battery saver or when the user is busy.

The design has two phases.

- **Phase 1** (no change to the process structure):
  - The engine runs at BELOW_NORMAL, with thread caps.
  - One scheduler sorts work into four classes (real time, interactive, periodic, background) with duty-cycle
    budgets.
  - Scans only recompute candles that are new ("dirty-bar" scans). Candles are sealed by event time, not by the
    wall clock.
  - Market Lab's analytics run only while someone is looking at Market Lab.
  - The push channel sends changes only, and status arrives as events.
  - One visibility state is shared by the app, the WebViews and the engine.
  - A Performance setting (Light, Balanced, Full) and a self-protection watchdog.
- **Phase 2:** one below-normal, EcoQoS, job-capped worker process for training, scans and sweeps, so the real-time
  path never shares an interpreter or a priority with batch work.

---

## 1. Current state

### 1.1 Processes, threads, timers (as built today)

```
Panchasutra.exe  (Flutter runner, NORMAL priority)                          flutter_app/windows/runner/main.cpp
 ├─ platform thread (Win32 message loop, plugins: window_manager, tray_manager, webview_windows)
 ├─ Dart UI isolate        timers: status poll 3 s (state.dart:35) · progress 1 s while jobs (state.dart:37)
 │                         LiveQuotes SSE per visible scan/Top10 screen (trade.dart:79) · latency report 10 s
 │                         Paper poll 1 s (paper.dart:44) · Health 15 s · Settings 4 s · tray watch 30 s
 │                         TickingPrice flash 600 ms + AnimatedDefaultTextStyle 250 ms per changed price
 ├─ raster thread, IO thread; Isolate.run per answer > 64 KB (api.dart)
 ├─ child: panchasutra-engine.exe (PyInstaller, NORMAL)  started by Process.start(... --port 8810 --parent-pid)
 │         ── no --scanner-only, so boot(scanner_only=False) (app.py:823)
 └─ child: msedgewebview2.exe browser process (NORMAL)  ── initializeEnvironment(userDataPath=data\webview)
            ├─ GPU process, network/storage utility processes
            ├─ renderer: Market Lab page (tab 0, the default tab)  ─ off-screen HWND_MESSAGE host, IsVisible=true,
            │            suspended only while another tab is in front (market_lab.dart:113)
            └─ renderer: stock window page (dialog) ─ never suspended
               each WebView: Windows.Graphics.Capture FrameArrived → copy to Flutter texture
               (setFpsLimit drops frames after capture: texture_bridge.cc ShouldDropFrame)

panchasutra-engine.exe   one CPython interpreter, one GIL, ~20 long-lived threads
 main      ThreadingHTTPServer.serve_forever (one thread per connection, keep-alive 30 s)
 HTTP      SSE /api/ps/live/stream   every 0.25 s: tag_quotes(PAPER.quotes(≤600 syms))      app.py:600
           SSE /api/rt/stream        every 0.25 s: AN.snapshot(seq) → JSON (Market Lab pages)  app.py:566
 watch_parent                        every 2 s                                              engine.py:49
 ── real time ─────────────────────────────────────────────────────────────────────────────────────────────
 broker WS thread(s) + pinger        per message: parse → AN._store → hooks → HUB.on_tick → candles, coalescer,
                                     listener → ps/live queue                               lab/prices.py:470
 extra-stream-<broker>               the same, for second brokers                           ps/feed/runtime.py:384
 ps/live.run                         every 0.5 s: drain queue → HEAL.guard (reads settings.json per tick) → take
                                     every 3 s HEAL.watch · every 60 s HEAL.sweep · every 60 s _save (whole day)
 feed runtime RT.run                 every 1 s: connected(), candles.advance, settings read; every 5 s rebalance
 paper-trading                       every 1 s: step() (range-based stops), Yahoo for watched; backup 60 s
 ── periodic ──────────────────────────────────────────────────────────────────────────────────────────────
 scheduler PSS.run                   every 5 s: intraday scan thread at each 5-min mark (+3 s / +20 s)
                                     EOD 16:15, retried every 20 min to 22:00; daily symbol check; broker fill
 marketcheck                         every 30 s (downloads twice a day)
 ── Market Lab (always on, because no --scanner-only) ───────────────────────────────────────────────────────
 sx.live.run (Sector Map)            5 s loop: NSE allIndices 15 s, NSE watch 15 s, Yahoo spark 5 s, members 1 h
 sm.feed.run (Smart Money)           4 s loop: F&O list 60 s, cycle 12 s (210 sparks, bars, paths), structure 60 s
 sm.feed.vol_loop                    40 Yahoo calls every 90 s
 lab.live.run (Strategy Lab)         60 s: paper_tick (5 indices × 4 feature builds); 16:00 history extension
 lab.swing_live.run                  300 s check; swing scan after 16:00
 slow() / warm()                     hourly universe + history; news every 10 min
 ── background ────────────────────────────────────────────────────────────────────────────────────────────
 XAI.train_due                       at engine start if a model is missing or a week old (scheduler.py:139)
 AI intraday train                   first chart request (ai_intraday.py:375); weekly after EOD
 _models after EOD                   XAI.train_due + drift checks (retrain on drift)
 fetch_many ThreadPoolExecutor(6)    bootstrap (20–40 min), EOD refresh, free-mode 5-min refresh
```

### 1.2 Measured costs on the real code paths

Measured with `bench/engine_bursts.py`, `profile_push.py`, `sweep_growth.py`, `smart_cycle.py`, `lab_tick.py` and
`gil_lateness.py`, at 520 stocks and a full day of 1-minute bars. Every job ran at about 1.0 core while it ran,
because each is one thread holding the GIL.

| Work | How often | CPU each time | Average share of one core | Runs when nobody looks? |
|---|---|---|---|---|
| Tick ingest: `_store`, hooks, hub, then the ps/live drain (guard, take) | per tick, about 1,000 a second | 16.5 + 10.1 = 27 µs | about 3% (more on Windows: one `settings.json` read per tick) | yes (needed) |
| Push loop, 600 symbols, no broker | 4 times a second per screen | 110 ms (profile: `_last_close` and `D._load`, pandas indexing) | **44% per screen** | yes, while the tab is "shown", minimised included |
| Push loop, 600 symbols, broker on | 4 times a second per screen | 3.5 ms | 1.4% | same |
| HEAL.sweep, 15, 120 and 375 bars a stock | every 60 s | 1.6 s, 1.9 s, 4.8 s | 3% to 8%, as one burst | yes |
| `ps/live._save`, whole day | every 60 s | 67 ms, 10 MB written | small CPU; about 2 GB of writes a day (5 MB on average × 375 minutes) | yes |
| `/api/ps/status` | every 3 s | 3.6 ms | 0.1% | yes, at 3 s even in the tray |
| Intraday scan, full day (15:25) | every 5 min | **10.8 s** (5.6 s with stored bars only) | 3.6%, as one burst; **18% at a 1-minute interval** | yes |
| End-of-day scan | 16:15, then every 20 min until coverage is met | 13.9 s per try | evening bursts | yes |
| SHAP training (`XAI.train('eod')`) | at start if due, weekly, on drift | **51.9 s** for this kind; the hourly kind is a second run | burst | yes |
| Smart Money `cycle`: bars and paths | every 12 s | 0.53 s | 4.4% | **yes, without Market Lab open** |
| Smart Money structure (`smc.read` × 210) | every 60 s | 5.0 s | 8.4%, as one burst | **yes** |
| Strategy Lab `paper_tick` builds | every 60 s | 1.65 s | 2.8% | **yes** |

Calls to `SC.settings()`, which reads and parses `settings.json`, measured with `profile_push.py`:

- 1,000 per 1,000 ticks on the drain path (`HEAL.guard` → `on()` → `settings()`).
- 2 a second from `RT.run`.
- 1 every 5 s from the scheduler.

GIL effect, measured with `gil_lateness.py`. A 250 ms loop, like the push loop, ran while a scan ran in the same
process:

| Scan in the same process | Push lateness p95 | Push lateness max | Scan CPU |
|---|---|---|---|
| none | 0.1 ms | 0.4 ms | — |
| scan, no gate | 7.6 ms | 54.6 ms | 0.92 core for 10 s |
| scan, duty gate 0.6 | 5.6 ms | 9.7 ms | 0.46 core for 18.7 s |
| scan, duty gate 0.35 | 5.4 ms | 9.0 ms | 0.30 core for 30.6 s |

CPython's 5 ms switch interval already keeps one competing thread tolerable. What hurts is several bursts stacking up
and the share of the machine they take. A cooperative gate caps both.

Existing measurements understate the engine. `ps.feed.soak` drives `FeedHub` only, at about 7 µs a tick (160 s for
22.3 M ticks). It leaves out the real ingest path (27 µs), the push loop, the scans, the sweeps, Market Lab and the
app. `performance_520.md` times the intraday scan without a day of live bars (3.7 s against about 7 s on the same
runner late in the day, from the 1.9 times ratio measured here).

### 1.3 Where bursts stack up and hit several cores at once

The engine alone tops out near one core. The "all cores" moments come from several processes at once:

| Moment | What coincides |
|---|---|
| Every 15-minute mark (xx:00/15/30/45 + 3 s) | Intraday scan (about 11 s, 1 core). HEAL.sweep (up to 4.8 s, same GIL). Smart Money structure (5 s). Then `scansDone` makes every scan screen reload: a large JSON decode in a new isolate (another core) and a re-layout. With Market Lab visible, the page redraws and the capture copies frames. Defender scans the rewritten live file and the SQLite writes. |
| 09:15 open | Ticks ×3 (`sim.py` models this). `_broker_fill`: today's candles from the broker for every stock. Smart Money's daily load (about 210 Yahoo calls and pandas). SHAP training if due at start. The first scans. Flutter rows flashing. |
| 16:00 to 16:30 | Lab history extension (16:00), swing scan (16:00), EOD download with 6 threads, EOD scan, ledger, AI intraday training (weekly), SHAP training and drift checks. Each EOD retry until 22:00 repeats the download and the full scan. |
| First run | Bootstrap: 6 threads downloading for 20 to 40 minutes, then an EOD scan and SHAP training. |
| Any time Smart Money is the open page | Renderer at 30 fps (`smart.html:715` fxLoop) plus a redraw every 250 ms (`smart.html:794`), the GPU process, the capture copy, and Flutter compositing the texture. This continues while minimised (off-screen host). |

### 1.4 Android comparison (db28f74)

Android lowered the engine's start thread to `THREAD_PRIORITY_BACKGROUND`, which the Python threads inherit, and set
`OPENBLAS_NUM_THREADS`, `OMP_NUM_THREADS` and `MKL_NUM_THREADS` to 2 in `pboot/__init__.py`. The trigger was an
"app not responding" report while the model trained. **Windows has no equivalent.** `engine.py` sets no priority and
no thread caps, and the Flutter launcher (`api.dart:112`) starts the engine at the default priority. Note that numpy's
BLAS is reached only by `_wma` (`ps/indicators.py:309`). The training is element-wise numpy (`np.bincount` in
`xai._grow`). So on Windows the cap is a cheap guard; priority and scheduling are the real fix.

---

## 2. Target design

### 2.1 Principles (each tied to a cause above)

1. **Work runs because someone needs it now.** That means a visible screen, an open paper trade, a due scan, or the
   evening job the tray exists for. It never runs just because a loop woke up. (Cause 1.)
2. **Propagate changes; never re-derive on a timer.** Push only what changed. Settings are an in-memory snapshot
   with a version number. Scans and sweeps recompute only new data. (Cause 2.)
3. **One visibility state, end to end.** It covers the Flutter window, both WebViews, and the engine's push and
   lease state. (Cause 3.)
4. **Four classes of work with budgets and deferral rules; background never in market hours by default.** (Cause 4.)
5. **The OS knows we are background.** BELOW_NORMAL priority, EcoQoS when hidden or after hours, a job cap on batch
   work, and backing off when the PC is busy or on battery saver. (Cause 5.)
6. **Correctness by event time, so slowing down is safe.** Candles seal on a watermark. Paper stops are already
   range-based. The 15:20 close uses the 15:20 candle. (This makes 1 to 5 safe.)

### 2.2 Target structure

```
Phase 1 (same processes)                                   Phase 2 (adds one worker)
Panchasutra.exe  NORMAL; EcoQoS when hidden                  same
 ├ UI: 1 Hz price redraw, no timers when hidden              same
 ├ msedgewebview2: suspended unless its view is visible;     same
 │  page fps per mode; no server streams when hidden
 └ panchasutra-engine.exe  BELOW_NORMAL, BLAS=1             panchasutra-engine.exe  NORMAL* (RT + API only)
    one interpreter, classes enforced by ps/cpu.py:          ├ real time: feed, hub, candles, ps/live, paper, push
     RT ─ never gated                                        ├ interactive HTTP
     interactive ─ pauses the gates                          └ submits batch jobs ─► worker (spawn, 1 process)
     periodic ─ duty-cycled, one slot, staggered                 BELOW_NORMAL + PROCESS_MODE_BACKGROUND_BEGIN,
     background ─ duty-cycled, after hours / idle only           EcoQoS, BLAS=1, job hard cap = batch budget
    Market Lab loops: only while leased                          runs: training, scans (compute), HEAL.sweep
    watchdog (1 Hz): app CPU → step down                         compute, swing scan, Smart Money structure
* NORMAL only if the harness shows the RT engine under 5% of one core; otherwise it stays BELOW_NORMAL.
```

### 2.3 Decisions

| # | Decision | Why (in this code) | Rejected alternative, and why |
|---|---|---|---|
| D1 | **The engine runs at BELOW_NORMAL_PRIORITY_CLASS for the whole process, from start-up** (`ps/cpu.py`, called in `engine.py` after the lock). | It is a background service. With all its threads equal there is no priority inversion through the GIL. It costs nothing when cores are free. Under contention, other apps win, which is the complaint. Processing delays become safe through D6. | **NORMAL plus duty cycles only:** relies on every path cooperating, and the OS still treats a scan like the user's app. **IDLE class:** starves under any load and is risky for the feed. **Per-thread priorities inside one interpreter:** a lowered batch thread holding the GIL gets preempted by other apps while the real-time threads wait for that GIL. Windows locks used by CPython do not inherit priority, so the stall lasts until the balance-set manager boosts the starved thread (seconds). |
| D2 | **No per-thread priority or EcoQoS differences inside the engine in Phase 1. Batch threads use a cooperative duty-cycle gate instead.** | Measured: the gate holds push lateness under 10 ms and caps CPU at the duty. A thread sleeping in the gate holds no GIL, so there is no inversion. | `THREAD_MODE_BACKGROUND_BEGIN` or thread EcoQoS on scan threads: same GIL inversion as D1. These belong in the Phase 2 worker, which has its own interpreter. |
| D3 | **EcoQoS (`ProcessPowerThrottling`, `EXECUTION_SPEED`) on the engine when the UI is hidden or the market is closed (Light: also when visible outside 09:10 to 15:35). Explicitly opt out (state 0) in market hours while visible in Balanced and Full. Always on for the Phase 2 worker.** | Windows may throttle a windowless process on its own; deciding explicitly makes the feed's behaviour predictable. EcoQoS lowers clock speed and prefers efficiency cores: fine for 3% of a core, harmful only if it lengthens GIL holds while the user watches prices. | Always on: longer bursts (2 to 3 times on Intel hybrid efficiency cores) while the user watches. Never: loses the battery and thermal benefit in the tray and in the evening, when most background work runs. |
| D4 | **Thread caps: `OPENBLAS_NUM_THREADS`, `OMP_NUM_THREADS`, `MKL_NUM_THREADS`, `NUMEXPR_NUM_THREADS`, `NUMEXPR_MAX_THREADS` and `GOTO_NUM_THREADS` forced to 1**, in a PyInstaller runtime hook and again at the top of `engine.py`. The override is `PANCHASUTRA_BLAS_THREADS`. Future rule: any library with `n_jobs` or `nthread` gets 1 in Light and Balanced, `min(2, max(1, physical//2))` in Full, and runs in the background class. | BLAS is reached only by `_wma`, so 1 thread costs nothing measurable. It removes N−1 OpenBLAS threads that can busy-wait, and matches Android's lesson. It must be in place before the first `import numpy`; the runtime hook runs before `engine.py`'s imports. LightGBM, XGBoost, scikit-learn and SHAP are **not used** (the GBDT and exact SHAP are in `ps/xai.py`), so there are no `n_jobs` settings today. | `setdefault`, as on Android: a user-wide `OMP_NUM_THREADS` would win. threadpoolctl at runtime only: fine for checking (optional, shown in Health), but env vars are the guaranteed path. |
| D5 | **One scheduler with four classes** (2.4). Periodic and background share one batch slot (two in Full). Periodic takes the slot first at the next gate. Interactive requests pause the gates for up to 2 s. Jobs are spread out in time (2.5). | Today about 15 independent loops each choose their own timing, so their bursts line up on the minute and the 5-minute marks. | An OS-level job object for all of it: hard caps freeze the real-time path too (D9). |
| D6 | **Event-time watermarks.** Candles close when the processed stream's watermark passes end + grace, with a wall-clock limit of 10 s. The intraday scan waits for the ps/live watermark (mark + grace, at most 30 s). A paper square-off done late uses the 15:20 one-minute candle. | Today a starved engine drops ticks as late. `candles.add` compares against processing time (`market_now`), and `bars_1m(final_only)` cuts by the wall clock. So any slowdown, whether ours, BELOW_NORMAL or EcoQoS, would corrupt candles. With watermarks, slower means later, never wrong. Paper stops are already range-based (`paper._range`), so a late check gives the right fill, just later. | Keep wall-clock sealing and run at high priority: brittle, and the opposite of what the client needs. |
| D7 | **Dirty-bar scans.** The newest closed base bar of each filter's timeframe depends only on time (anchored at 09:15). If it has not changed and no data-version bump happened (HEAL refill, broker fill, settings or filter change), skip that filter and re-apply only the cheap checks (stale limit, suspect hold) to the previous hits. | 6 of 7 intraday filters are 15-minute and #27 is hourly, so scans at :20, :25, :35, :40, :50 and :55 recompute identical candles. That removes about 2/3 of intraday scan CPU at the 5-minute cadence and 14/15 at a 1-minute cadence. There is no 1-minute timeframe in `engine.REF`. | Faster indicator code only: helps, but every pointless run still costs. (Incremental indicator tails are a later code-level win.) |
| D8 | **Market Lab analytics on demand (a lease).** Smart Money, the Sector Map, Strategy Lab paper ticks, the universe build and news run only while the lease is held: Market Lab tab visible (app heartbeat) or `/api/sm/live` and `/api/horizon` polled in the last 90 s. When the lease starts: an immediate cycle and an "updating…" note. | Measured 0.12 to 0.15 core of always-on work. The stock window does not need these loops: `sm.feed.quote` and `chart` fetch on demand (`_YQ`, 30 s cache). | `--scanner-only`: breaks Market Lab pages. A separate process for Market Lab: more memory, same CPU. |
| D9 | **Job object CPU cap only as a safety net.** Phase 1: the engine puts itself in its own job at start with no limit. The watchdog's last step sets `JOB_OBJECT_CPU_RATE_CONTROL_HARD_CAP` and removes it when stepping back up. Phase 2: a permanent hard cap on the worker's job only. | A hard cap stops a job's threads until the end of the scheduling interval, which is undocumented and observed at hundreds of ms. That would freeze ingest and the push channel. On the worker it only delays a scan. | A permanent cap on the engine: periodic real-time stalls. A cap on the Flutter process: UI freezes. |
| D10 | **Push changes, not state.** The coalescer marks changed symbols. The SSE loop waits on a condition and sends only changed ∩ subscribed, at most 1 Hz per symbol. The age label is computed in the app from `t` and `recv`. Status becomes an SSE `status` event on change, with a 30 s heartbeat; the app's 3 s poll is a fallback only. | Free mode costs 110 ms a pass today, because every quote is rebuilt from `D._load` four times a second. | Make `_last_close` faster: still O(subscribed) × 4 a second for no change. |
| D11 | **Visibility state machine** (2.6). It drives LiveQuotes and timers, WebView `suspend()`/`resume()`, page frame rates, `/api/ps/client`, push narrowing and EcoQoS on the UI process. | The plugin's WebView ignores the Flutter window's state, so only the app can stop it. `setFpsLimit` drops frames after capture (`texture_bridge.cc:ShouldDropFrame`), so the page itself must slow down. | Relying on `document.hidden` (never true in the off-screen host) or on `TickerMode` (unchanged when minimised). |
| D12 | **Background windows.** Training, deep backfill, swing scan and lab history extension run after 15:35, or when the user has been idle for 3 min (`GetLastInputInfo`) and the system's CPU use is under 40%, or when asked ("Train now"). Never 09:10 to 15:35 in Light or Balanced. EOD checks coverage first (cheap), and retries download only the missing stocks. | SHAP training at engine start (52 s for the end-of-day kind alone) and AI training on the first chart open land in market hours today. Each EOD retry costs a full scan. | Lower priority alone: still minutes of one core and heat in market hours. |
| D13 | **Phase 2: one batch worker process** (`ProcessPoolExecutor(max_workers=1, mp_context=spawn)`, in a job). | Real isolation: the real-time interpreter never shares a GIL or a priority with batch work, so the RT engine can run at NORMAL safely. Inputs are already on disk for training and the EOD scan. | One process per job: start-up cost. Threads: the GIL. |

### 2.4 Workload classes (who is in each, and how each is held back)

| Class | Members (file) | Trigger | Holding back | When the UI is hidden |
|---|---|---|---|---|
| **RT** | Broker WS and extra-stream threads (`lab/prices.Feed._run_ws`, `runtime._start_extra`); `AN._store` → `HUB.on_tick` → candles and coalescer; `ps/live.run` drain; `RT.run` (sealing, failover, rebalance); paper `step()` and 15:20 close; SSE for visible rows plus open paper trades; events channel | Ticks, 0.5 s and 1 s loops | Never gated. Budget: at most 5% of one core at about 1,000 ticks a second. No file I/O per tick (settings snapshot). No pandas per tick. | Keeps running; push narrowed to paper symbols plus events. |
| **Interactive** | HTTP for the visible screen: `/api/ps/scan`, `score`, `paper`, the stock window's `chart`, `lab/trades` (AI suggestion), `pine/run`, `pdf`, `research`, Market Lab page calls while leased | A user request | Runs at once. While any interactive request is in flight, the gates pause batch work (at most 2 s). `pine/run` is rate-limited to once per closed candle per script. | n/a |
| **Periodic** | Intraday scan (dirty-bar); HEAL.sweep (incremental); HEAL.watch; live-day save (incremental); `marketcheck`; free-mode Yahoo refresh (at 15-minute marks, plus 5-minute if a 5- or 30-minute screener is on); Smart Money, Sector Map and Strategy Lab cycles while leased | Scheduler slots, spread out | One batch slot; duty gate (Light 0.35, Balanced 0.6, Full 1.0); superseded runs merged (keep the newest due slot) | Scans and sweeps keep running; Market Lab cycles stop (no lease). |
| **Background** | `XAI.train_due`, `HEAL.check_drift` retrains, `AI.train`, `BD.intraday_history`, `D.bootstrap` and `refresh_eod` (missing stocks only), `LED.resolve`, `lab.swing_live.scan`, lab history extension (`B.fetch_all`), Smart Money `load_daily`, `slow()`, `warm()`, Chartink match (developers only) | After 15:35, idle, or "Run now" / "Train now" | Duty gate (Light 0.15, Balanced 0.35, Full 1.0); yields to periodic at every gate; download workers 2, 4 or 6 | Allowed (that is the tray's purpose), with EcoQoS on. |

### 2.5 Timing within a 15-minute block (spreading the jobs)

| Second of the minute | Job |
|---|---|
| mark + watermark (≥ 3 s) | intraday scan: full at 15-minute marks, light pass at 5-minute marks |
| :15 | live-day save (dirty minutes only); Phase 2 snapshot after each 15-minute seal |
| :30 ± 3 s | HEAL.sweep: new minutes for all stocks, plus a cross-source check for 1/15 of stocks in turn |
| :45 | Smart Money structure (leased only; 120 s in Balanced, 300 s in Light) |
| every 3 s | HEAL.watch (RT-light) |
| every 5 s | stream-pool rebalance (RT) |

Nothing else may start in the first 20 s after a 15-minute mark. Background work waits for the periodic slot to be
free and starts no earlier than 10 s after a periodic job finishes.

### 2.6 Visibility state machine

States, from strongest to weakest:

1. **tray**: the window is hidden by `tray.dart`.
2. **locked**: `WTS_SESSION_LOCK`, or display off (`GUID_CONSOLE_DISPLAY_STATE` = 0).
3. **minimised**: `onWindowMinimize`, or `AppLifecycleState.hidden`.
4. **visible**, with **unfocused** as a sub-state.

| | Visible | Unfocused (visible, another app in front) | Minimised / locked | Tray |
|---|---|---|---|---|
| Flutter frames | on | on | off (framework) | off |
| LiveQuotes SSE | on for the shown tab, 1 Hz redraw | 1 Hz, no flash | **closed** | **closed** |
| Paper, Health, Settings timers | when that tab is shown | same | **off** | **off** |
| Status | SSE events (3 s poll fallback) | same | 30 s poll fallback | 30 s (the tray needs `today.eod_done`) |
| Market Lab WebView | resumed if its tab is shown; page fps per mode | 1 fps / no animation | **`suspend()`** | **`suspend()`** |
| Stock window WebView | resumed | live candle at 3 s | **`suspend()`** | `suspend()` (or closed on hide) |
| Engine: `/api/ps/client` | `{"ui":"visible","lab":tabShown}` | `{"ui":"unfocused"}` | `{"ui":"hidden"}` | `{"ui":"tray"}` |
| Engine push | visible rows + paper | same | paper + events | paper + events |
| Engine lease | per tab | kept | **dropped** | dropped |
| Engine EcoQoS (Balanced) | off in market hours | off | **on** | **on** |
| UI process EcoQoS (`setEfficiency`) | off | off | on | on |

Coming back (target: prices fresh on screen within 1.5 s, Market Lab within 5 s):

1. The UI sends `{"ui":"visible"}`.
2. LiveQuotes reopens; its first `snapshot` event carries every price.
3. Each WebView calls `resume()`. `polish.js` runs each missed `setInterval` once and reopens its `EventSource`.
4. The engine's lease starts, and Smart Money runs an immediate cycle.

On system sleep (`PBT_APMSUSPEND`) nothing runs. On resume, the scheduler merges missed slots: only the latest due
scan runs, and only one sweep.

---

## 3. Implementation steps, mapped to files

Order: measure first (step 0), then the steps with the biggest effect for the least risk.

### Step 0: the measurement harness first (so every later step is measured). See section 5.

- `ps/clock.py` (new): `OFFSET = float(os.environ.get("PANCHASUTRA_CLOCK_OFFSET", 0))`, honoured only when
  `PANCHASUTRA_TEST=1`; `wall() = time.time() + OFFSET`. Then:
  - `sm/market.py` and `sx/market.py` `now_ist()` use `clock.wall()`.
  - `ps/feed/hub.py` uses `HUB = FeedHub(clock=clock.wall)`.
  - Interval timing stays on `time.time()`.
- `lab/brokers.py`: when `PANCHASUTRA_TEST=1` and `PANCHASUTRA_SIM_WS` is a `ws://127.0.0.1:<port>` address,
  `Angel.ws()` returns it. Loopback only; `ps/feed/guard.check_url` must still pass.
- `tools/sim_ws_server.py` (new, harness only, uses `websockets`): streams `ps/feed/sim.FeedSim` ticks, or a recorded
  `data/ps/ticks/<day>.csv.gz`, as Angel One binary frames (the inverse of `Angel.parse`) at 1× speed.
- `ps/cpu.py` accounting (see step 2), plus `GET /api/ps/perf` in `ps/api.py`.
- `ps/perfbench.py`, `packaging/cpu_ci.ps1`, `packaging/cpu_sampler.py`, `packaging/cpu_competitor.py`,
  `packaging/latency_probe.py`, `flutter_app/perf/cpu_walk_test.dart`, and a `cpu` job in
  `.github/workflows/windows-installer.yml` (nightly and on demand).

### Step 1: OS policy and thread caps (half a day; *not run*)

**1a. `packaging/rthook_threads.py`** (new). Add it in `packaging/panchasutra.spec` as
`Analysis(..., runtime_hooks=[str(ROOT / "packaging" / "rthook_threads.py")])`:

```python
import os
_n = os.environ.get("PANCHASUTRA_BLAS_THREADS", "1")
for _k in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS",
           "NUMEXPR_MAX_THREADS", "GOTO_NUM_THREADS"):
    os.environ[_k] = _n          # forced, not setdefault: a user-wide OMP_NUM_THREADS must not win
```

**1b. `engine.py`.** Put the same loop as the very first statements, before `from desktop import ...`, for runs from
source. Under `if __name__ == "__main__":`, call `multiprocessing.freeze_support()` first (needed in Phase 2). In
`main()`, right after `single_instance()` succeeds, call `from ps import cpu; cpu.boot()`. This must not import
numpy, so keep `ps/__init__.py` and `ps/cpu.py` free of heavy imports.

**1c. `ps/cpu.py`** (new). The Windows calls, made with ctypes; no-ops elsewhere:

```python
import ctypes, os, sys, threading, time
from ctypes import wintypes as W
WIN = sys.platform == "win32"
BELOW_NORMAL_PRIORITY_CLASS, NORMAL_PRIORITY_CLASS = 0x00004000, 0x00000020
PROCESS_MODE_BACKGROUND_BEGIN = 0x00100000                  # worker only (Phase 2)
ProcessPowerThrottling, ThreadPowerThrottling = 4, 3          # PROCESS_/THREAD_INFORMATION_CLASS
EXECUTION_SPEED, IGNORE_TIMER_RESOLUTION = 0x1, 0x4
JobObjectCpuRateControlInformation, JobObjectExtendedLimitInformation = 15, 9
CPU_RATE_ENABLE, CPU_RATE_HARD_CAP = 0x1, 0x4
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000

class THROTTLE(ctypes.Structure):                             # PROCESS_/THREAD_POWER_THROTTLING_STATE
    _fields_ = [("Version", W.ULONG), ("ControlMask", W.ULONG), ("StateMask", W.ULONG)]
class CPU_RATE(ctypes.Structure):                             # JOBOBJECT_CPU_RATE_CONTROL_INFORMATION
    _fields_ = [("ControlFlags", W.DWORD), ("CpuRate", W.DWORD)]   # 1/100 % of the whole machine (1..10000)

if WIN:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    for name, res, args in (
        ("GetCurrentProcess", W.HANDLE, []), ("GetCurrentThread", W.HANDLE, []),
        ("SetPriorityClass", W.BOOL, [W.HANDLE, W.DWORD]),
        ("SetProcessInformation", W.BOOL, [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD]),
        ("SetThreadInformation", W.BOOL, [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD]),
        ("SetThreadDescription", ctypes.c_long, [W.HANDLE, W.LPCWSTR]),
        ("CreateJobObjectW", W.HANDLE, [ctypes.c_void_p, W.LPCWSTR]),
        ("AssignProcessToJobObject", W.BOOL, [W.HANDLE, W.HANDLE]),
        ("SetInformationJobObject", W.BOOL, [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD])):
        f = getattr(k32, name, None)
        if f: f.restype, f.argtypes = res, args

def priority(cls=BELOW_NORMAL_PRIORITY_CLASS):
    return WIN and bool(k32.SetPriorityClass(k32.GetCurrentProcess(), cls))

def eco_qos(state):          # True: EcoQoS on; False: explicitly HighQoS (opt out); None: let Windows decide
    if not WIN: return False
    mask = 0 if state is None else EXECUTION_SPEED | IGNORE_TIMER_RESOLUTION
    st = THROTTLE(1, mask, mask if state else 0)
    return bool(k32.SetProcessInformation(k32.GetCurrentProcess(), ProcessPowerThrottling,
                                          ctypes.byref(st), ctypes.sizeof(st)))

def name_thread(text):       # visible in Process Explorer / WPA; the Windows sampler maps CPU to classes by it
    if WIN and getattr(k32, "SetThreadDescription", None): k32.SetThreadDescription(k32.GetCurrentThread(), text)

class Job:                   # the engine's own job (Phase 1: no limit until the watchdog's last step)
    def __init__(self):
        self.h = k32.CreateJobObjectW(None, None) if WIN else None
        self.ok = bool(self.h) and bool(k32.AssignProcessToJobObject(self.h, k32.GetCurrentProcess()))
    def cap(self, percent_of_machine):          # None removes the cap
        if not self.ok: return False
        info = CPU_RATE(0, 0) if percent_of_machine is None else \
               CPU_RATE(CPU_RATE_ENABLE | CPU_RATE_HARD_CAP, max(1, min(10000, int(percent_of_machine * 100))))
        return bool(k32.SetInformationJobObject(self.h, JobObjectCpuRateControlInformation,
                                                ctypes.byref(info), ctypes.sizeof(info)))
```

Further notes for `ps/cpu.py`:

- **Also needed for the watchdog:**
  - `GetProcessTimes` for the parent PID and the WebView PIDs (opened with `OpenProcess(0x1000 /*QUERY_LIMITED*/)`).
  - `os.times()` for the engine itself.
  - `GetSystemTimes` (kernel time includes idle).
  - The process tree from `CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS=0x2)` with `Process32FirstW`/`NextW`
    (`PROCESSENTRY32W.th32ParentProcessID`, `szExeFile`).
  - User idle time: `user32.GetLastInputInfo` against `GetTickCount()`, masked to 32 bits.
  - Battery saver: `GetSystemPowerStatus` → `SYSTEM_POWER_STATUS.SystemStatusFlag == 1`.
  - Physical core count: `GetLogicalProcessorInformationEx(RelationProcessorCore=0)`, counting records by their
    `Size`. Fallback: `logical // 2` when `logical >= 4`.
- **Windows versions.** `ProcessPowerThrottling` works on Windows 10 1709 and later; EcoQoS takes effect on Windows
  11. `ThreadPowerThrottling` (worker only) should be tried, with failure ignored. `SetThreadDescription` needs
  Windows 10 1607 or later.
- **Nested jobs.** These work on Windows 8 and later. If assignment fails because the process is already in a job
  that forbids nesting, `Job.ok = False` and the watchdog skips the cap.

**1d. `cpu.boot()`** does five things:

1. `priority(BELOW_NORMAL)`.
2. `eco_qos(...)` per D3, from the settings snapshot and the market state; re-applied by the policy loop.
3. `JOB = Job()`.
4. Starts the watchdog thread.
5. Names the main thread.

Every long-lived thread names itself at start, for example `cpu.name_thread("ps:rt:ingest:angelone")`. Name the
threads at these places:

- `lab/prices.py` Feed: `on_open` and `_stream_loop`;
- `ps/live.run`;
- `ps/feed/runtime.run`;
- `ps/paper._run`;
- `ps/scheduler.run`;
- `app.Handler.ps_stream` and `stream` (`ps:rt:push`);
- each Market Lab loop (`ps:lab:*`);
- the job threads (`ps:job:<name>`).

**1e. Flutter launcher (`flutter_app/lib/api.dart:112`).** No change is needed for priority, because the engine sets
its own. Do **not** start the engine with `runInShell`, which would put the priority on a shell process.

### Step 2: the workload scheduler and budgets (2 to 3 days)

**2a. `ps/cpu.py` adds the following:**

```python
DUTY = {"light": {"periodic": .35, "background": .15}, "balanced": {"periodic": .60, "background": .35},
        "full": {"periodic": 1.0, "background": 1.0}}
SLOT = threading.BoundedSemaphore(1)      # 2 in Full; periodic waiting → background yields at its next gate
INTERACTIVE = {"n": 0}                    # app.Handler bumps it around /api/ requests (heavy routes at least)
STATS = {}                                # name -> {"cls","runs","cpu_s","wall_s","last_ms","max_ms"} for /api/ps/perf

class job:                                # with cpu.job("scan.intraday", "periodic") as j: ... j.gate() per item
    def __enter__(self): ...              # waits for SLOT (periodic first), names the thread, notes thread_time()
    def gate(self):                       # every item: after `slice` (20 ms) of wall time, sleep ran*(1-d)/d;
        ...                               # pause while INTERACTIVE["n"] (≤ 2 s); yield to a waiting periodic job;
                                          # raise Cancelled when the job was superseded or the engine is stopping
    def __exit__(self, *a): ...           # STATS update (time.thread_time delta = this thread's CPU)
```

Wall-clock slices (`perf_counter`) are used because `time.thread_time()` on Windows ticks only every 15.6 ms. CPU
accounting uses `thread_time()` deltas per job, which is accurate enough over seconds.

**2b. Wrap the batch work:**

| Where | Change |
|---|---|
| `ps/scanner.scan` | `j.gate()` per stock, in the `for sym, fs in sorted(by_sym.items())` loop |
| `ps/scanner.run_now` | `with cpu.job(f"scan.{kind}", "periodic")`; EOD retries use `background` |
| `ps/xai.fit`, `ps/xai._grow` | gate per tree and per node (`_grow` handles 100k rows in a few ms per node) |
| `ps/xai.training_rows` | gate per stock |
| `ps/ai_intraday.train` | gate per stock read and per tree; `with cpu.job("train.ai", "background")` |
| `ps/heal.sweep` | gate per symbol; `periodic` |
| `ps/data.fetch_many` | `workers = {light:2, balanced:4, full:6}`; each worker's `one()` gates; `background` unless it is the free-mode intraday refresh (`periodic`) |
| `ps/brokerdata.fill_today` / `intraday_history` | `periodic` / `background` |
| `ps/ledger.resolve` | `background` |
| `lab/swing_live.scan` | `background` |
| `lab/live.paper_tick` | `periodic`, leased |
| `lab/bars.fetch_all` | `background` |
| `sm/feed.cycle` | gate per stock; `periodic`, leased |
| `sm/feed.load_daily` | `background`, first lease of the day only |
| `sx/live` loop body | `periodic`, leased |
| `app.Handler.do_GET` / `do_POST` | `INTERACTIVE["n"] += 1` / `-= 1` around `PS.get` / `PS.post` and the `/api/lab`, `/api/research`, `/api/ps/pine/run` and `/api/ps/pdf` routes; SSE routes excluded |

**2c. `ps/scheduler.py`:**

- **Watermark trigger:** the intraday slot runs when
  `LIVE.watermark() >= slot_epoch + grace or now.second >= 30`, replacing `now.second >= _grace()` alone.
- **Dirty-bar scans** (D7): keep `LAST = {"m5": t, "m15": t, "m30": t, "h1": t, "data_ver": v}`. Compute the newest
  closed bar start per timeframe from `closed_by` (anchored at 09:15; the hourly bar from 09:15 and the 15:15–15:30
  short bar as in `D.bar_end`).
  - Pass `tfs_to_eval` to `SC.scan`, which skips filters whose `_base_tf` is unchanged.
  - Reuse the previous scan's hits for those filters (`S.hits(prev_id)`), re-checked against
    `_stale_limits(now)` and `HEAL.guard_hits`.
  - Save the scan with note "carried from 10:15 (no new 15-minute candle)".
  - `data_ver` is bumped by `HEAL.note_filled`, `_broker_fill` finishing, `save_settings`, `userfilters` save, and
    `early_forming` on (which forces full runs).
- **Merging missed runs:** if a slot was missed (sleep, or starvation of more than one interval), run only the
  newest due slot.
- **Spreading jobs out:** move `HEAL.sweep` and `_save` out of `ps/live.run`'s `time.time() - last > 60` drift into
  scheduler slots (2.5).
- **Background windows** (D12): `background_allowed()` is true when any of these holds:
  - the time is after 15:35 IST, or the day is not a trading day;
  - `idle_s >= 180` and the system's CPU over the last 30 s is under 40%;
  - the mode is Full;
  - the user explicitly asked.
- **Calls to defer to the next background window:** `_bg(XAI.train_due)` at start (`scheduler.py:139`); `_models`
  after EOD (it already runs after 16:15, so it keeps its time but uses the background class);
  `BD.intraday_history` (deep).
- **EOD coverage check first:** before `scan("eod", need_today=True)`, compute coverage from `D._load(sym, "1d")`
  last-index dates (cached, about 50 ms). If coverage is below `eod_fresh_pct`, skip the scan, log "waiting for
  closing prices (n of m)", and re-download only the missing symbols. Today every retry scans 520 stocks (13.9 s
  here) to then raise `NotOutYet`.

**2d. `ps/ai_intraday.trades_for` (line 368, the call at line 375).** When the model is missing during 09:10 to 15:35 in Light or Balanced,
do not call `train_in_background()`. Return `training: false, note: "The AI model trains after the close (15:35), or
now if you choose Train now."`, and let `stockwin.js` show a "Train now" button that posts `/api/ps/ai/train`
(already exists, `ps/api.py:489`). That runs in the background class with the "explicit" flag. In Full, train at once
in the background class.

**2e. Event-time sealing (D6):**

- `ps/feed/hub.py`: `self.watermark[conn] = max(exchange_ts) − 0.5 s` on each stream tick;
  `watermark() = min(over healthy connections)`, falling back to the clock when none is healthy.
- `ps/feed/runtime._close_candles`: `HUB.candles.advance(min(HUB.market_now(), HUB.watermark() + GRACE_CAP))`, with
  `advance` also closing anything older than `now − 10 s`.
- `ps/feed/candles.add`: compute `over` as "minute already finalised" (`m in self.done`), not against processing
  time. Keep the stale-first-price rule, using `tick.recv_ts`.
- `ps/live.py`: `watermark()` is the newest exchange `ts` drained when the queue last emptied. `bars_1m(final_only)`
  cuts at `min(now, watermark) − 60 − GRACE`.
- `ps/paper.step`: a square-off executed after 15:20:05 uses the 15:20 minute's close from `LIVE.bars_1m` (the same
  idea as `_close_late`).

### Step 3: change-driven push, status events, settings snapshot (1 to 2 days)

- **Settings snapshot.** `ps/scanner.settings()` returns a cached dict, re-read only when
  `SETTINGS.stat()` (mtime and size) changes, at most every 0.5 s (the same pattern as `lab/prices._peek`).
  `save_settings` updates the cache. `HEAL.on()` and `RT.setting()` read the cache. This removes about 1,000 file
  reads a second on the tick path. *(A hot spot the developer may also fix; listed because the RT budget depends on
  it.)*
- **Push.** `ps/feed/coalesce.py` keeps a `dirty` set and a `threading.Condition`. `app.Handler.ps_stream` waits on
  it (at most 1 s). It builds quotes only for `dirty ∩ subscribed` via `PAPER.quotes(changed)` and `RT.tag_quotes`.
  It sends a full snapshot on connect only. Labels: send `t` and `recv`; the app renders "3 s ago". Free mode:
  `paper._last_close` is cached per symbol by `(mtime, size)` of its files, so it is computed once a day per symbol.
- **Status.** Add an `event: status` push carrying the changed keys of `PS.status()` (compared with the last sent
  value, every 2 s at most) on the same SSE connection, or on `/api/ps/events`. `flutter_app/lib/state.dart`
  subscribes and keeps the 3 s poll only as a fallback (30 s when hidden). The events channel also carries the
  future toast events (`scan_done`, `new_hits`, `paper_fill`, `paper_exit`, `eod_done`).
- **Market Lab pages.** `web/polish.js` also wraps `EventSource`: it closes on `visibilitychange` to hidden and
  reopens on visible, so a suspended page holds no `/api/rt/stream` loop in the engine.

### Step 4: Market Lab on demand (1 day)

- `app.py`: `LAB = {"until": 0.0, "kick": threading.Event()}`; `lab_on()`; `lab_touch()` renews for 90 s and sets
  `kick` when it was off.
  - Touch from `do_GET` for `/api/sm/live`, `/api/horizon`, `/api/sector`, `/api/stock`, `/api/tick`,
    `/api/lab/swing`, `/api/lab/summary` and `/api/lab/journal`.
  - Touch from `POST /api/ps/client` with `{"lab": true}` (an app heartbeat every 30 s while the Market Lab tab is
    visible).
  - **Do not** touch from `/api/sm/quote`, `/api/sm/chart`, `/api/lab/trades` or `/api/research`, which the stock
    window uses.
- **`sm/feed.run`:** `if not lab_on(): LAB["kick"].wait(60); continue`. On kick: `cycle(True, True)` at once. The
  day's `industries()`, `fno_list()` and `load_daily()` run on the first lease of the day. `vol_loop` follows the
  lease.
- **`sx/live.run`:** idle without a lease. The ps market condition uses `ps/marketcheck`, not `sx` state.
- **`lab/live.run`:** `paper_tick` only while leased, plus once every 15 min (the journal is re-derived from
  history, so this is lossless). History extension stays in the background class at 16:00.
- **`lab/swing_live.run`:** the evening scan in the background class.
- **`slow()` and `warm()`:** only when leased, and once a day.
- **Product note for the owner:** a new install opens on tab 0 (Market Lab), the heaviest screen. Consider Top 10 as
  the first tab.

### Step 5: visibility in the app (2 days; *not run*)

**5a. Runner (C++).** `flutter_app/windows/runner/flutter_window.h` and `.cpp`, plus `CMakeLists.txt`. Add
`target_link_libraries(${BINARY_NAME} PRIVATE "wtsapi32.lib")`. Includes: `<wtsapi32.h>`,
`<flutter/method_channel.h>`, `<flutter/standard_method_codec.h>`. Needs Windows SDK 10.0.16299 or later for
`PROCESS_POWER_THROTTLING_STATE`.

```cpp
// OnCreate(), after RegisterPlugins(...):
system_ = std::make_unique<flutter::MethodChannel<flutter::EncodableValue>>(
    flutter_controller_->engine()->messenger(), "panchasutra/system", &flutter::StandardMethodCodec::GetInstance());
system_->SetMethodCallHandler([](const auto& call, auto result) {
  if (call.method_name() == "setEfficiency") {                 // UI process: EcoQoS while hidden/tray
    const bool on = std::get<bool>(*call.arguments());
    PROCESS_POWER_THROTTLING_STATE s{PROCESS_POWER_THROTTLING_CURRENT_VERSION,
        PROCESS_POWER_THROTTLING_EXECUTION_SPEED, on ? PROCESS_POWER_THROTTLING_EXECUTION_SPEED : 0ul};
    ::SetProcessInformation(::GetCurrentProcess(), ProcessPowerThrottling, &s, sizeof(s));
    result->Success();
  } else { result->NotImplemented(); }
});
::WTSRegisterSessionNotification(GetHandle(), NOTIFY_FOR_THIS_SESSION);
display_note_ = ::RegisterPowerSettingNotification(GetHandle(), &GUID_CONSOLE_DISPLAY_STATE, DEVICE_NOTIFY_WINDOW_HANDLE);
saver_note_   = ::RegisterPowerSettingNotification(GetHandle(), &GUID_POWER_SAVING_STATUS, DEVICE_NOTIFY_WINDOW_HANDLE);

// MessageHandler(), in the switch after the Flutter controller had its turn:
case WM_WTSSESSION_CHANGE:                                       // 0x02B1
  if (wparam == WTS_SESSION_LOCK || wparam == WTS_SESSION_UNLOCK) Notify("session", wparam == WTS_SESSION_LOCK ? "locked" : "unlocked");
  break;
case WM_POWERBROADCAST:
  if (wparam == PBT_POWERSETTINGCHANGE) {
    auto* p = reinterpret_cast<const POWERBROADCAST_SETTING*>(lparam);
    const DWORD v = *reinterpret_cast<const DWORD*>(p->Data);
    if (IsEqualGUID(p->PowerSetting, GUID_CONSOLE_DISPLAY_STATE)) Notify("display", v == 0 ? "off" : v == 2 ? "dimmed" : "on");
    else if (IsEqualGUID(p->PowerSetting, GUID_POWER_SAVING_STATUS)) Notify("saver", v ? "on" : "off");
  } else if (wparam == PBT_APMSUSPEND) Notify("power", "suspend");
  else if (wparam == PBT_APMRESUMEAUTOMATIC) Notify("power", "resume");
  break;
// Notify(k, v): system_->InvokeMethod("event", std::make_unique<flutter::EncodableValue>(flutter::EncodableMap{{"kind", k}, {"value", v}}));
// OnDestroy(): WTSUnRegisterSessionNotification(GetHandle()); UnregisterPowerSettingNotification(display_note_ / saver_note_);
```

The UI process stays at NORMAL. The foreground boost does the rest, and frames stop when it is hidden.

**5b. Dart.** `flutter_app/lib/presence.dart` (new): `enum Presence { visible, unfocused, minimized, locked, tray }`,
held in a `ValueNotifier`. Its inputs:

- the `windowManager` listener (`onWindowMinimize`, `onWindowRestore`, `onWindowFocus`, `onWindowBlur`);
- `AppTray._hidden` (`tray.dart`);
- the runner channel events;
- `AppLifecycleListener(onHide/onShow)` as a backstop. Windows lifecycle reporting differs between Flutter versions,
  so the window events take precedence.

On each change:

1. `engine.post('/api/ps/client', {...})`.
2. `MethodChannel('panchasutra/system').invokeMethod('setEfficiency', p != visible && p != unfocused)`.
3. `notifyListeners`, so the screens and WebViews react.

**5c. Screens:**

- `trade.dart` `LiveQuotes.active = TickerMode && presence ∈ {visible, unfocused}`. Notify listeners at most once
  per second, combining SSE messages. Flash only in Full and Balanced, only when visible, and only when 50 or fewer
  rows changed in that second.
- `screens/paper.dart`, `health.dart` and `settings.dart`: timers run only when the tab is shown and the presence is
  visible.
- `state.dart`: status by SSE events; poll fallback every 3 s when visible, 30 s otherwise. Progress poll only when
  visible.
- `screens/market_lab.dart`: `_shown = TickerMode && presence ∈ {visible, unfocused}`, then `suspend()` or
  `resume()` (the existing code path). After load, run
  `executeScript("localStorage.setItem('ps-perf','<mode>')")` and `setFpsLimit(light: 10, balanced: 20, full: 0)`.
- `stock_window.dart`: the same suspend and resume on presence, plus `setFpsLimit`.
- `web/smart.html` `fxLoop` reads `ps-perf`: Light means no comets, Balanced means 10 fps, Full means 30 fps. The
  250 ms `fastRender` interval becomes 1 s in Light and Balanced.
- `web/stockwin.js`: `liveCandle` every 3 s in Light. `pineRefresh` runs once per closed candle at most (already
  keyed on `candles.length`).

### Step 6: the Performance setting and the watchdog (1 to 2 days). See section 4.

- `ps/scanner.DEFAULTS` gains `"performance": "balanced"`, `"perf_auto": True` and `"perf_battery_light": True`.
- `ps/cpu.Policy` holds the mode in effect: the user's choice, then the watchdog step, then battery saver. All
  budgets (DUTY, slots, download workers, sweep cadence, Smart Money cadence, frame-rate hints) read it.
- `flutter_app/lib/screens/settings.dart`: a new "Performance" group (three choices, "Step down automatically when
  the app uses too much processor", "Light on battery saver"). A status bar chip shows the automatic step:
  "Light (automatic, until 14:05) · Undo".
- `ps/heal.event("performance", ...)` lines appear in Health. Add a "Processor use" panel from `/api/ps/perf`.

### Step 7 (Phase 2): the batch worker process (3 to 5 days)

- **`ps/worker.py` (new):**
  `POOL = ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn"), initializer=_init, initargs=(mode, logical))`.
  It is started lazily, kept alive in market hours, and stopped after 10 min idle at other times.
  - `_init` calls `SetPriorityClass(GetCurrentProcess(), PROCESS_MODE_BACKGROUND_BEGIN)` (CPU, I/O and memory
    priority all low), then `eco_qos(True)`, then `name_thread("ps:worker")`.
  - It creates a job with `KILL_ON_JOB_CLOSE` (`JobObjectExtendedLimitInformation`) and
    `CPU_RATE_HARD_CAP = 100 * budget_cores / logical`, where budget_cores is 0.5 in Light, 1.0 in Balanced and
    `max(1, physical − 1)` in Full.
  - It watches the parent PID.
  - BLAS stays 1, because the runtime hook runs in the spawned exe too.
- **Moved in this order:**
  1. `XAI.train` and `AI.train`: disk in, model file out; the engine reloads by mtime, as `ai_intraday.load()`
     already does.
  2. EOD `scan(save=False)`: the engine keeps `refresh_eod` (budget and guard), `save_scan` and the ledger.
  3. Intraday scan compute. The engine sends `{sym: bars_1m}` for the scan, about 8 MB pickled at 15:25, or the
     live-day file written right after the 15-minute seal. `VER.verify` (broker REST), `HEAL.guard_hits` and saving
     stay in the engine.
  4. `HEAL.sweep` compute (holes and apart lists); refills stay in the engine.
  5. `lab.swing_live.scan` and Smart Money structure while leased.
- **`lab/bars.save` and `ps/adjust.save`** must write a temporary file and `os.replace` it. Today
  `df.to_pickle(p)` writes in place, so a second process could read a half-written file.
- **Then** measure the RT engine's CPU. If it is at most 5% of one core in steady state, set the engine to NORMAL.
  Otherwise keep BELOW_NORMAL.

---

## 4. The Performance setting and the watchdog

### 4.1 Modes (default: Balanced; battery saver forces Light)

| | **Light** | **Balanced** (default) | **Full** |
|---|---|---|---|
| Engine priority (Phase 1) | BELOW_NORMAL | BELOW_NORMAL | BELOW_NORMAL |
| Engine EcoQoS | on except while visible 09:10–15:35 | on when hidden or market closed; explicitly off while visible in market hours | explicitly off |
| Periodic / background duty | 0.35 / 0.15 | 0.60 / 0.35 | 1.0 / 1.0 |
| Batch slots | 1 | 1 | 2 |
| Background in market hours | never (queued) | only if asked, or idle ≥ 3 min with system CPU under 40% | allowed |
| Download workers (`fetch_many`) | 2 | 4 | 6 |
| Intraday scan | dirty-bar; interval ≥ 5 min; "early forming" ≥ 5 min | dirty-bar; any interval (warns if early forming at under 5 min) | dirty-bar; any |
| HEAL.sweep | 120 s, incremental | 60 s, incremental | 60 s, incremental |
| Live-day save | 5 min plus at close and stop | 5 min plus at close and stop | 60 s |
| App price redraw | every 2 s, no flash | 1 s, flash at ≤ 50 rows | 1 s, flash |
| Push to the app | 1 Hz (paper trades 1 Hz) | 1 Hz | 1 Hz |
| Smart Money, when visible | no comets; redraw 1 s; structure 300 s | comets 10 fps; redraw 1 s; structure 120 s | 30 fps; 250 ms; 60 s |
| WebView `setFpsLimit` | 10 | 20 | 0 (none) |
| Stock window live candle | 3 s | 1 s | 1 s |
| Market Lab hidden | idle | idle | idle |
| BLAS threads (engine / worker) | 1 / 1 | 1 / 1 | 1 / 1 (future `n_jobs`: `min(2, physical//2)`) |
| Worker job cap (Phase 2) | 0.5 core | 1.0 core | `physical − 1` cores |

### 4.2 The watchdog (`ps/cpu.Watchdog`, one RT-light thread, wakes once a second)

**Sampling:**

- **Engine CPU:** `os.times()` user + system deltas.
- **Flutter CPU:** `GetProcessTimes` on `--parent-pid`.
- **WebView CPU:** every `msedgewebview2.exe` descended from the parent PID. The process tree is re-read every 5 s
  with Toolhelp32. Handles are kept open and closed when a process is gone.
- **System CPU:** `GetSystemTimes`.
- **Derived figures:**
  - `app = engine + ui + webview`, as a percentage of the machine (all logical processors = 100%);
  - `others = system − app`;
  - the engine's RT health: drain lag, push-loop lateness, watermark lag.

**Rule.** Step down one level (Full → Balanced → Light → Light plus cap) when, over a sliding window:

| Mode in effect | Trigger |
|---|---|
| Full | `app ≥ min(60% of the machine, 3 cores)` for 120 s |
| Balanced | `app ≥ min(35%, 1.5 cores)` for 60 s, **or** `system ≥ 90%` for 30 s while `app ≥ min(15%, 0.6 core)` (someone else needs the machine) |
| Light | `app ≥ min(20%, 0.8 core)` for 60 s → the last step (below) |

The last step does three things:

1. Suspends both WebViews, with a "Paused to save processor · Resume" overlay.
2. Sets the app's redraw to every 2 s.
3. **Only if the engine itself is above 0.5 core** in that window, caps the engine's job at 0.5 core
   (`JOB.cap(50 / logical)`, i.e. `CpuRate = round(5000 / logical)`). Because of the GIL, a cap at one core or more
   would almost never take effect.

**Exceptions:**

- the first 5 min after start;
- first-run bootstrap (shown as its own progress);
- while a user-initiated job runs (Run now, Train now, PDF export, Pine run);
- while the UI is hidden, where the cap step is not used.

**Back up** one level after 10 min with `app` below half the step's threshold. Never above the user's choice; at least
10 min at each level.

**Logged in Health** as `event("performance", "<what>", "<done>")`, for example: "The app used 47% of the processor
for 60 s (engine 21%, window 9%, Market Lab view 17%); others needed 52%" / "switched to Light until 14:05". The
status bar chip has an Undo, which pins the user's mode for the day.

**Job cap risk:** it stalls the whole engine, real-time path included, for part of each scheduling interval once the
cap is hit. That is why it is only the last step, applied only when the engine itself is the cause, and removed on
the first step back up. Correctness is kept by the watermarks (D6); only freshness suffers. In Phase 2 it moves to
the worker job and the engine never gets a cap.

---

## 5. The measurement harness

### 5.1 Engine side (Linux and Windows CI): `python -m ps.perfbench`

- **What it runs:** the real engine (`engine.py`, or `panchasutra-engine.exe` on Windows) with:
  - `PANCHASUTRA_TEST=1`;
  - `PANCHASUTRA_CLOCK_OFFSET` set so the session clock reads the chosen window;
  - `PANCHASUTRA_SIM_WS` pointing at `tools/sim_ws_server.py`;
  - history seeded by `ps.soak.seed_history` for 520 stocks, and a broker set to Angel One with dummy keys accepted
    by the sim.
- **Windows, at 1× speed:** 09:15–09:45 (opening burst, broker fill, first scans), 12:00–12:30 (steady) and
  15:00–15:30 (biggest scans and sweeps, the 15:20 square-off with 5 open paper trades). The EOD run uses a separate
  16:15 window.
- **Clients:** two SSE clients on `/api/ps/live/stream` (300 and 600 symbols), a status poller at 3 s, and a
  Market Lab poller (`/api/sm/live` every 4 s) toggled on and off for 5 minutes. One run uses free mode (no broker)
  for the push-cost case.
- **Recorded every second:**
  - engine CPU (`os.times`);
  - per-thread CPU by name (`/proc/<pid>/task/*/stat` on Linux; `NtQuerySystemInformation` or psutil threads plus
    `GetThreadDescription` on Windows);
  - per-job CPU from `GET /api/ps/perf`;
  - RT metrics: tick→push delay (sim send time to SSE receive), push-loop lateness, ps/live drain lag, watermark
    lag, `candles.stats.late_dropped`, paper exit latency (tick crossing the stop to the `paper_exit` event);
  - memory.
- **Output:** JSON plus a Markdown summary: average, p95 and max for 1 s and 5 s windows, per process, thread class
  and job.

### 5.2 Windows end to end: `packaging/cpu_ci.ps1` (windows-latest; better a self-hosted laptop-class runner)

1. Install the built setup; start the sim server; start `Panchasutra.exe` with the env above.
2. **`packaging/cpu_sampler.py`** (psutil, CI only), every 1 s, records CPU (percentage of the machine and cores)
   for:
   - `Panchasutra.exe`;
   - `panchasutra-engine.exe` (and the worker);
   - each `msedgewebview2.exe` in the tree, classified by `--type=` in its command line (no `--type` = browser,
     `renderer`, `gpu-process`, `utility`);
   - `MsMpEng.exe` (Defender, to see the cost of our file writes);
   - the system total;
   - also the engine's per-thread CPU by `GetThreadDescription`.
3. **Screen script** (`flutter drive --profile`, `flutter_app/perf/cpu_walk_test.dart`):

   | Duration | Screen or state |
   |---|---|
   | 10 min | Intraday |
   | 5 min | Top 10 |
   | 5 min | Market Lab, Smart Money |
   | 3 min | stock window, 1-minute chart, Pine on |
   | 5 min | minimised |
   | 5 min | tray |
   | 2 min | restored |

   Locking cannot be automated on a hosted runner. A test-only method on the `panchasutra/system` channel injects
   `session: locked` and `unlocked`.
4. **`packaging/cpu_competitor.py`:** one process per logical processor at NORMAL, each hashing a 1 MB buffer
   (SHA-256) in a loop and reporting operations per second. It runs alone for 60 s as the baseline, then in every
   scenario.
5. **`packaging/latency_probe.py`:** NORMAL priority; every 16 ms it does 2 ms of work and records how late it
   woke, using the high-resolution waitable timer (Python 3.11+ `time.sleep`). Report p50, p99 and max against the
   baseline.
6. **Saturation run:** the competitor uses every logical processor for 10 min during 15:00–15:10. Check the RT
   metrics and compare candles and scan hits with the uncontended run (they must be identical).
7. **Watchdog run:** `POST /api/ps/debug/burn {"cores":1.5,"s":120}` (test builds only). Expect a step-down within
   65 s, a Health event, and a step back up after the load stops plus 10 min (shortened by a test setting).
8. **Artefacts:** `cpu.json`, `cpu.md` (step summary), the sampler CSV.

### 5.3 Reference machines

- **R1, "ordinary client laptop":** 4 cores / 8 logical (an i5-1135G7 or Ryzen 5 5500U class), 8 GB, Windows 11
  23H2 or later, on mains power, Balanced power plan, Defender on.
- **R2:** 2 cores / 4 logical, 8 GB.

Targets are given in **cores** (1.0 = one logical processor fully busy) so they hold on both machines. For 4 logical
processors, 1 core = 25% in Task Manager.

---

## 6. Acceptance targets (Balanced, 520 live symbols, about 1,000 ticks a second, Phase 1 complete)

| # | Scenario | Target |
|---|---|---|
| T1 | Market hours, Intraday screen visible, no Market Lab | **App total average ≤ 0.35 core**, p95 of 1 s samples ≤ 1.0 core. Engine average ≤ 0.15, `Panchasutra.exe` ≤ 0.15, WebView2 total ≤ 0.03 |
| T2 | Full scan at a 15-minute mark (15:00–15:30) | Engine ≤ 0.65 core averaged over the scan, scan finished ≤ 30 s after the mark. App total ≤ 1.0 core in any 5 s window |
| T3 | Light pass at a 5-minute mark | Engine CPU for the scan job ≤ 0.5 s |
| T4 | Minimised, or in the tray, in market hours | **App total average ≤ 0.08 core**. `Panchasutra.exe` ≤ 0.01, WebView2 ≤ 0.005, engine ≤ 0.07 |
| T5 | Screen locked or display off | as T4 |
| T6 | Market Lab Smart Money visible | App total average ≤ 0.8 core (WebView2 ≤ 0.5) |
| T7 | Stock window open, 1-minute chart, live | App total average ≤ 0.5 core |
| T8 | Training (SHAP, both kinds; AI intraday) | Not between 09:10 and 15:35 unless asked or idle. Phase 1: engine ≤ 0.4 core averaged while training. Phase 2: worker ≤ 1.0 core (capped), EcoQoS |
| T9 | Free mode (no broker), Intraday screen with 300 symbols | Engine average ≤ 0.10 core (push alone is about 0.22 today) |
| T10 | Competitor throughput kept (against running alone) | ≥ 95% in T1, ≥ 90% during T2, ≥ 98% in T4, ≥ 85% in T6 |
| T11 | Latency probe (60 Hz-style foreground work) | p99 lateness ≤ baseline + 4 ms in T1, ≤ baseline + 8 ms in T2 |
| T12 | RT, no contention | Tick→push p50 ≤ 0.6 s and p95 ≤ 1.0 s (1 s merging by design). Push-loop lateness p99 ≤ 50 ms. Drain lag p99 ≤ 0.6 s. Candles dropped by processing = 0. Paper stop or target recognised ≤ 1.5 s after the tick (p99). Event → toast ≤ 2 s (p95) |
| T13 | RT under a saturating competitor (all logical processors at NORMAL, 10 min) | No broker disconnect caused by us. Tick→push p95 ≤ 3 s. **Candles and scan hits identical to the T12 run.** Paper stop recognised ≤ 5 s (p99) at the right price. Intraday scan done ≤ 90 s after the mark. **If any of these fails, Phase 2 is required.** |
| T14 | Watchdog | Injected 1.5-core load: step-down within 65 s, Health event logged. No step-down during a full replayed session of T1, T2 and T6 (no false alarm) |
| T15 | Start-up with existing data at 09:20 | No training or deep backfill in the first 15 min unless due and allowed. App total ≤ 1.5 cores averaged over the first 60 s, then T1 |
| T16 | Disk writes from the live-day save | ≤ 0.5 GB a day (about 2 GB today) |

Today's estimate, for comparison. These are engine-only figures from this container; Windows file I/O, the Flutter
process and WebView2 come on top:

- **Broker connected, Market Lab never opened:** about 0.3 core on average, with stacked one-core bursts at the
  minute and 15-minute marks.
- **Free mode with a scan screen open:** add 0.2 to 0.45 core per open screen for the push loop.
- **Minimised or tray:** unchanged. In addition, Market Lab or the stock window keep rendering if they were open.

---

## 7. Risks and how the design avoids them

| Risk | How it could happen | Protection |
|---|---|---|
| **A tick is missed or a candle is wrong** | A BELOW_NORMAL or EcoQoS engine is starved, so ticks are processed late and wall-clock sealing drops them (`candles.add` `over`, `bars_1m` cut) | D6 watermarks: slower means later, never different. T13 checks that candles are identical under saturation. The kernel's TCP buffer holds unread frames. A broker disconnect from a starved ping thread recovers through the existing reconnect and the broker or Yahoo backfill of missed minutes (`HEAL.refill`, `_broker_fill`). If T13 shows disconnects, Phase 2 moves the RT path to a NORMAL process. |
| **A stop-loss check is late** | The paper loop is starved or paused | Fills are range-based (`paper._range` uses the day's high and low since the last check), so a late check gives the same exit price. A late 15:20 square-off uses the 15:20 candle (step 2e). The paper loop is RT, never gated, and its symbols are always pushed, hidden or not. Paper only, so no money is at risk. |
| **Notifications are slow** | Status was a 3 s poll; hidden modes slow polling | Events are pushed (step 3) on an SSE channel that stays open in every state. Toasts are raised by the Flutter process, which stays alive in the tray. Targets: ≤ 2 s at p95 (T12), ≤ 10 s under saturation. |
| **The scan finishes late** | Duty cycle, BELOW_NORMAL, EcoQoS | Dirty-bar scans mean one full scan per 15 min; at Balanced 0.6 duty that is under 30 s at 520 stocks. Superseded runs merge, so a late run is never queued twice. The screen shows "scan running". |
| **Prices on screen look stale when the PC is busy** | The engine yields to other apps | The freshness tags stay honest. Add "Prices delayed: the computer is busy" when watermark lag exceeds 2 s. |
| **The watchdog fights the user, or flaps** | Thresholds | Hysteresis, at least 10 min at each level, never above the user's choice, exceptions for user-initiated work, Undo, and every step logged in Health. |
| **The job cap freezes the feed** | A hard cap stops the whole job until the next interval | Last step only, applied only when the engine itself is above 0.5 core, lifted on the first step back up. Watermarks keep candles right while it lasts. Never on the engine in Phase 2 (worker only). |
| **A WebView comes back blank or stale** | `TrySuspend` and `Resume` | The plugin pairs `put_IsVisible(false)` with `TrySuspend`, and `Resume` with `put_IsVisible(true)` (`webview.cc:770–802`). `polish.js` replays missed intervals and reopens `EventSource`. The sign-in cookie persists. The Reload button remains. |
| **Market Lab shows old data on first look** | The lease was off | An immediate cycle when the lease starts, and an "updating…" note with the time of the data. |
| **EcoQoS makes the feed slow on hybrid CPUs** | Efficiency cores | In Balanced, EcoQoS is explicitly off while the UI is visible in market hours (D3). In Phase 2, only the worker is always EcoQoS. |
| **Thread caps slow something down** | BLAS = 1 | Only `_wma` uses BLAS, on 500-row vectors. Training is element-wise. Check in the harness that SHAP training time is unchanged within 5%. |
| **Phase 2 cross-process data races** | `lab/bars.save` writes in place | Atomic temp-file-and-replace writes first (step 7). The worker returns results; the engine owns SQLite writes. |
| **Phase 2 memory and start-up** | A second numpy and pandas process (about 100–150 MB, 1–5 s to spawn with Defender) | Started lazily, kept warm in market hours, stopped after 10 min idle at other times. |
| **The GIL still couples the RT path to interactive work** | A Pine run or PDF export in the same interpreter | These are interactive and short. Gates pause batch work during them. Phase 2 can move Pine runs to the worker if the harness shows push-loop lateness p99 over 50 ms during them. |

---

## 8. What was not run, and open questions

- **Not run:** all Windows calls (`SetPriorityClass`, `SetProcessInformation`/`ProcessPowerThrottling`,
  `SetThreadDescription`, job objects, Toolhelp32, `GetLastInputInfo`, `GetSystemPowerStatus`); the runner changes;
  WebView2 suspend and frame rate; the Flutter lifecycle on Windows; the harness itself. The CPU costs of Flutter and
  WebView2 are not measured. They are expected to matter for T1 and T6, and the harness is designed to measure them
  first.
- **To confirm in the harness:**
  - WebView2 CPU while minimised with Market Lab as the open tab. The plugin's off-screen host suggests full cost
    continues.
  - Whether Windows Graphics Capture keeps producing frames for a visual in a `HWND_MESSAGE` host while the app is
    minimised.
  - Defender (`MsMpEng`) CPU caused by the per-tick `settings.json` reads and the 10 MB a minute rewrite.
- **Owner decisions:**
  - Market Lab as the first tab for new installs.
  - Whether Full may run the engine at NORMAL.
  - The 1-minute scan interval: with dirty-bar scans it costs little unless "early forming" is on.

Bench scripts and raw numbers: `/home/claude/work/cpu/bench/` (`bursts_520.json` and the scripts named in 1.2).
