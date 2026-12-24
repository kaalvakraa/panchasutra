# Panchasutra v0.3: lower CPU use, new logo, six themes, intraday controls, notifications, daily email

You are continuing work on Panchasutra (Flutter for Windows plus the Python engine `ps`) in github.com/kaalvakraa/panchasutra.

Setup:
- Start from branch `panchasutra-v0.2`, which already contains the work from the v0.2 prompt.
- Create a new branch `panchasutra-v0.3` from it and open a new pull request when done. Do not push to `main`.
- Read `docs/APP_DESCRIPTION.md` and `CHANGELOG.md` first.

This prompt has eight parts. Do them in order. Finish each part with all tests passing and its own commit (Part 1 is several commits, one per step):
1. CPU use (a client complaint, so it comes first)
2. Logo
3. Themes
4. Intraday scanning controls
5. Intraday notifications
6. Daily end-of-day email
7. Checks on two existing features
8. Docs, tests and report

## 0. Ground rules (same as v0.2, plus two new ones)

- **Paper only.** No real orders, ever. Keep the order-endpoint guard and its test.
- **Secrets.** No secrets in logs, URLs or source. Store every new credential with Windows DPAPI.
- **Tests.** Every existing test stays green. New tests touch no network (use fakes and fixtures).
- **No scope creep.** Scan logic, scores and the Chartink match must not change, except where this prompt says so.
- **New: no secrets in the repo.** Never commit a password, app password, API key, relay URL or relay token, including in tests, fixtures, docs and examples. Use `example.com` addresses in tests. One exception, decided by the owner: their own address `investinmodi@gmail.com` is committed as the daily email's recipient (in `tools/daily-email/Code.gs` and the docs).
- **New: colours come only from the theme.** No colour literal (`Color(0x…)`, hex in CSS) outside the theme files.

---

## 1. CPU use: stop starving the client's PC (do this first)

A client reports that Panchasutra uses so much processing power that their other applications become slow. Two reviews of the `panchasutra-v0.2` code were done for this. Both are in the repo:

- `docs/perf/cpu-architecture.md`: a system design. It covers processes, priorities, work classes, visibility, the Performance setting, the watchdog, the measurement harness and 16 numeric targets (T1–T16). Most of the engine figures were measured on the real code paths with 520 stocks.
- `docs/perf/cpu-code-review.md`: a code review with ranked hot spots, each with file and line, evidence, fix, expected effect and a test.

Read both in full before you start. This part gives the order of work and the rules. The two documents give the detail.

**Paths:** both documents mention scripts under `/home/claude/work/cpu/...`. That was the reviewers' sandbox. The scripts are copied into `docs/perf/bench/` (see `docs/perf/README.md`).

**Disagreements:** where the two documents disagree, follow the measured number. Write down your choice in the final report.

### 1.1 What the reviews found (the short version)

- **Work nobody is looking at.** The app starts the engine without `--scanner-only`, so Market Lab's analytics run all session even if Market Lab is never opened. Smart Money, the Sector Map, Strategy Lab and news together use about 0.12–0.15 of a core.
- **Recomputing on timers instead of sending changes.**
  - The push loop rebuilds every quote four times a second (up to 0.44 core per open screen without a broker).
  - `settings.json` is read once per tick (about 1,000 reads a second).
  - The self-healing sweep rebuilds the whole day every minute (1.6–4.8 s).
  - The live day file is rewritten whole every minute (10 MB by 15:29).
  - Intraday scans recompute candles that haven't changed: 6 of 7 intraday filters are 15-minute, so 2 of 3 scans see nothing new.
  - Each end-of-day retry scans everything before noticing coverage is too low.
- **No idea of visibility.** Minimising or hiding the app to the tray changes nothing. The WebView plugin renders off-screen and keeps rendering and capturing Market Lab and the stock window while hidden, unless `suspend()` is called. Smart Money animates at 30 fps.
- **Heavy jobs during market hours.** SHAP training runs at engine start (52 s of a core for one of its two models). The AI intraday model trains on the first chart open. In free mode, a Yahoo refresh rewrites 210 files every 5 minutes.
- **No priority, no thread caps, no backing off.** The engine runs at NORMAL priority, like the user's own foreground app. Android got priority and thread caps in commit db28f74; Windows got neither.

### 1.2 Order of work

Measure first, then do the biggest wins with the least risk. Keep each step its own commit, with before-and-after numbers from the harness.

**Step 0: build the harness first and record a baseline** (design §5).
- `python -m ps.perfbench`: the real engine fed by a simulated broker WebSocket for 520 stocks on a shifted clock.
- `packaging/cpu_ci.ps1` on `windows-latest`: CPU per process (engine, `Panchasutra.exe`, every `msedgewebview2` process, Defender) plus engine CPU per thread.
- A competing CPU-bound process and a latency probe, to show whether other apps stay responsive.
- Commit the baseline numbers to `docs/perf/baseline.md`.

**Step 1: safety first, then OS policy and quick wins.**
1. **Event-time watermarks (design D6), before anything lowers priority.** Today a slowed engine drops late ticks, because candles seal by the wall clock. With watermarks, a slower engine gives later results, never different ones. Also: a late 15:20 paper close uses the 15:20 candle.
2. **Priority:** run the engine at `BELOW_NORMAL_PRIORITY_CLASS` for the whole process, from start-up (new `ps/cpu.py`, via ctypes, called in `engine.py`).
   - Do this in every Performance mode. The owner has not asked for Full mode to run at NORMAL.
   - No per-thread priority differences inside one Python process: a lowered thread holding the GIL would stall the live feed.
3. **Thread caps:** force `OPENBLAS_NUM_THREADS`, `OMP_NUM_THREADS`, `MKL_NUM_THREADS`, `NUMEXPR_NUM_THREADS`, `NUMEXPR_MAX_THREADS` and `GOTO_NUM_THREADS` to 1.
   - Set them in a PyInstaller runtime hook, and again at the top of `engine.py`, before any `import numpy`.
   - Force them rather than `setdefault`, so a user-wide setting can't override them.
   - Override with `PANCHASUTRA_BLAS_THREADS`.
4. **Settings:** keep an in-memory snapshot with a version number. No file read per tick.
5. **Market Lab analytics run only while someone looks at Market Lab** (design D8, a "lease"): the Market Lab tab is visible, or its APIs were polled in the last 90 s. When the lease starts, run one cycle at once and show an "updating…" note.
6. **No training during market hours by default** (design D12):
   - SHAP training and drift retraining, the AI intraday model, deep backfills and the swing scan run after 15:35, or when the user has been idle for 3 minutes and system CPU is under 40%, or when the user presses "Train now".
   - The AI suggestion shows "model trains after market hours · Train now" until then.
7. **End-of-day retries:** check coverage first (cheap). Download only the missing stocks. Scan only once coverage passes.
8. **First screen:** new installs open on Top 10, not Market Lab (the heaviest screen). Market Lab stays one click away; existing users keep their last section.

**Step 2: one scheduler with four classes of work and budgets** (design D5, §2.4, §2.5).
- **Real time** (feed, candles, paper checks, push): never held back, budget ≤ 5% of one core.
- **Interactive** (what the user just asked for): runs at once and pauses batch work for up to 2 s.
- **Periodic** (scans, sweeps, saves): one slot, duty-cycled, spread across the minute so bursts don't stack on the same second.
- **Background** (training, backfills): outside market hours or when idle, duty-cycled.
- **Dirty-bar scans** (design D7): skip a filter when its newest closed candle hasn't changed and no data changed. This also makes Part 4's 1-minute scan interval cheap.
- **Incremental work:** the self-healing sweep checks only new minutes; the live day file saves only changed minutes.

**Step 3: push changes, not state** (design D10).
- The push channel sends only changed symbols that are on screen, at most once per second.
- Status becomes an event on the push channel, with a 30 s heartbeat. Polling stays as a fallback only.
- Part 5's notifications use the same events channel.

**Step 4: one visibility state for the whole app** (design D11, §2.6). The states are visible, unfocused, minimised or locked, and tray. Together they drive:
- Flutter timers and the live-quotes stream: closed when minimised or in the tray.
- WebView `suspend()` and `resume()` for Market Lab and the stock window.
- Page frame rates (Smart Money's animation slows or stops when unfocused).
- What the engine pushes (paper trades and events only while hidden).
- EcoQoS: on for the engine and the UI process while hidden or after market hours; explicitly off for the engine while visible in market hours (Balanced and Full).
- **Coming back:** prices fresh within 1.5 s, Market Lab within 5 s.
- The runner (`flutter_app/windows/runner`) adds notifications for session lock, display off and battery saver.

**Step 5: a Performance setting and a watchdog** (design §4).
- Settings → Performance: Light, **Balanced (default)**, Full. Battery saver forces Light.
- The watchdog checks once a second. If the app's total CPU stays above its threshold, it steps down one level, logs why in Health and offers Undo. It uses hysteresis and never goes above the user's choice.
- A Windows job object CPU cap is its last step only, removed as soon as it steps back up.

**Step 6 (only if needed): a separate low-priority worker process** for training, scan compute and sweeps (design D13, Phase 2). Do this only if target T13 fails after steps 1–5. Before it, make `lab/bars.save` write atomically (temp file, then replace).

### 1.3 Code-level fixes

**Start by applying the tested prototype patch:** `git apply docs/perf/prototype-cpu-fixes.diff`.
- It applies cleanly to `panchasutra-v0.2` (181915a), and all 520 engine tests pass with it. This was checked twice, independently.
- It covers F1 for the stock window and Swing Lab, plus F5a, F6, F7 (quick form) and F8.
- Review it, commit it on its own, then do the rest.

Each item below gives where, the measured cost and the fix. The labels F1–F12 are the code review's own finding numbers, not the v0.2 fixes. The code review has code sketches and a test for each.

- **F1, the biggest single cut: web pages redraw every animation frame, forever.**
  - **Where:** `web/stock.html` `over()`; `web/stockwin.js` (the AI label's pulse); `web/lab.html` `draw()` (also mounted inside the Market Lab dashboard); `web/smart.html` `over()` and `web/sector.html` `mover()`, which keep running after a chart pop-up closes.
  - **Cost:** an idle stock window took 0.37–0.40 core in Chrome alone, 0.021 with the fix. Swing Lab took 0.29, 0.003 with the fix. In the app, every frame is also captured by the WebView plugin and redrawn by Flutter, so the real saving is larger.
  - **Fix:** draw only when something changed (pointer, resize, new data, chart range), with a 1 s safety net. The patch does the stock window and Swing Lab; do `smart.html` and `sector.html` the same way.
- **F2: nothing pauses when the app is minimised, in the tray, or behind the stock window.** This belongs with Step 4. The exact spots:
  - `market_lab.dart:102-118` suspends only on a `TickerMode` change, and `:91` and `:113` swallow suspend errors (log them instead).
  - `stock_window.dart` never suspends. `tray.dart:113` only hides the window.
  - `LiveQuotes` in `trade.dart` follows `TickerMode` only. `state.dart` polls status every 3 s regardless.
  - The timers at `health.dart:33` and `settings.dart:77` run while their section is hidden.
  - Add `appShown` and `stockWindowsOpen` notifiers, and suspend Market Lab while a stock window covers it.
  - Because `document.hidden` never changes inside the app's WebView2, add a page-side fallback: `__psHidden(true|false)` in `polish.js`. It should stop the frame loops and close or reopen `EventSource`, not only `setInterval`.
- **F3:** priority and thread caps (Step 1).
- **F4:** Market Lab's data engines run all day (the lease, Step 1).
- **F5a:** the self-healing sweep builds 520 DataFrames every minute, 1.3–3.1 s of CPU. The patch makes it 0.05–0.09 s with identical results.
- **F5b:** scans recompute everything and read values through pandas indexing, 6–7 s each. Fix: incremental indicator tables and fast condition reads, plus the dirty-bar skip (Step 2).
- **F5c:** model training pins a core for up to a minute (56 s, 30 s and 7 s).
  - Hoist `g[idx]` and `h[idx]` in `xai._grow`: identical trees, 10.3 s down to 7.8 s.
  - Train on a row sample.
  - Train outside market hours (Step 1) and, if Step 6 happens, in the worker.
- **F6:** `settings.json` is parsed about 950 times a second. Fix: cache it (in the patch).
- **F7:** the push loop rebuilds every quote 4 times a second; in free mode that means about 1,440 `stat()` calls a second. The patch checks the broker once per call and caches last closes for 60 s. Then change the push to changes only (Step 3).
- **F8:** the stream ranking re-runs the Top 10 scoring every 20 s. Fix: cache it (in the patch).
- **F9:** Flutter rebuilds whole lists up to 4 times a second and animates every price change. Fix: per-row listeners, no implicit animation on price cells, a separate notifier for sources, and a virtualised Paper list.
- **F10:** Market Lab's stream sends every symbol 4 times a second (70 KB/s), and Smart Money re-renders 4 times a second. Fix: filter to what the page shows, at 1 Hz, as deltas.
- **F11:** four subsystems download and process the same daily history. Fix: one owner for daily data.
- **F12:**
  - The live day file is rewritten whole every minute (9.7 MB at 15:15). Append only the minutes that closed.
  - A full swing scan (3.9 s) runs at every engine start. Skip it if today's result exists, or run it on demand.

**Correct the docs while you're here:**
- `web/polish.js` claims polls stop when the window is minimised; inside the app they don't.
- `APP_DESCRIPTION.md`'s "0.7% of real time" feed figure measures one component on its own. The real engine used 7–10% of a core at steady state on a fast machine, before Windows overheads.

### 1.4 Acceptance targets

Balanced mode, 520 live stocks, about 1,000 ticks a second, measured by the harness on `windows-latest` and reported in `docs/perf/after.md`. Full list: design §6.

| # | Scenario | Target |
|---|---|---|
| T1 | Market hours, Intraday screen visible, Market Lab closed | whole app averages ≤ 0.35 core (engine ≤ 0.15, `Panchasutra.exe` ≤ 0.15, WebView2 ≤ 0.03) |
| T2 | Full scan at a 15-minute mark | engine ≤ 0.65 core during the scan; scan finished ≤ 30 s after the mark |
| T4 | Minimised or in the tray, market hours | whole app averages ≤ 0.08 core |
| T8 | Training | never 09:10–15:35 unless asked or idle |
| T10 | Another app's CPU-bound work | keeps ≥ 95% of its speed (≥ 90% during a scan burst) |
| T12 | Live data, no contention | tick to screen p95 ≤ 1 s; paper stop recognised ≤ 1.5 s (p99); event to toast ≤ 2 s (p95) |
| T13 | Live data while another app saturates every core for 10 min | candles and scan hits **identical** to the uncontended run; no broker disconnect caused by us; scan done ≤ 90 s after its mark. **If this fails, do Step 6.** |
| T14 | Watchdog | steps down within 65 s of an injected 1.5-core load; no false step-down in a normal replayed day |

Report every target as passed, failed or not measurable, with the number. Say which numbers came from GitHub's Windows runner rather than a real laptop.

---

## 2. Logo: replace the default Flutter logo everywhere

The owner's logo files are in `branding/` at the repo root. There are two artworks:
- **logo**: the full circular logo with the name and tagline.
- **mark**: the bull's head in a gold ring.

At 64 px and smaller the full logo becomes an unreadable blur, so **use the mark up to 64 px and the full logo from 128 px up.** The `.ico` files are already built that way.

Put each file in its place:

| File in `branding/` | Goes to | Used for |
|---|---|---|
| `windows/app_icon.ico` (16–64 mark, 128–256 full) | `flutter_app/windows/runner/resources/app_icon.ico` | exe, window title bar, taskbar, Alt-Tab, Start menu, desktop shortcut |
| `windows/tray_icon.ico` (16–64 mark) | `flutter_app/assets/tray_icon.ico` | system tray |
| `branding/logo_*.png`, `branding/mark_*.png` | `flutter_app/assets/branding/` (add to `pubspec.yaml`) | in-app images |
| `installer/wizard_image.bmp`, `wizard_image_200.bmp` | `packaging/` | Inno Setup `WizardImageFile=wizard_image.bmp,wizard_image_200.bmp` |
| `installer/wizard_small.bmp`, `wizard_small_200.bmp` | `packaging/` | Inno Setup `WizardSmallImageFile=wizard_small.bmp,wizard_small_200.bmp` |
| `web/favicon.ico`, `web/apple-touch-icon.png`, `web/icon-192.png`, `web/icon-512.png` | `web/` | browser tab icon for Market Lab, the stock window and "Open in browser" (add `<link rel="icon">` to every page in `web/`) |
| `android/...` | `panchasutra-android` branch only (see the end of this part) | Android launcher |

Also:
- **Installer:** in `packaging/panchasutra.iss`, set `SetupIconFile` to the new `app_icon.ico` and `UninstallDisplayIcon={app}\Panchasutra.exe`.
- **Sidebar:** replace the "P5" gradient box in `_Brand` (`flutter_app/lib/main.dart`) with the mark (`mark_128.png`) at 40×40 logical pixels, keeping the "Panchasutra" tooltip. This also removes the last colour literal outside `theme.dart`.
- **Other screens:** use `logo_256.png` on the About section, the first-run setup and the start-up progress screen.
- **PDF export:** put the mark and the word "Panchasutra" in the header (keep the existing footer).
- **Notifications and email:** use the mark (parts 5 and 6).
- **Linux:** if `flutter_app/linux` has a window icon setting, point it at `logo_256.png`.
- **Original file:** keep `branding/source/panchasutra_logo_original.jpg` in the repo as the source artwork. Don't ship it in the installer.

**Tests:**
- `app_icon.ico` is not the Flutter default (its old SHA-1 was `2c6031875648498a461842f54b999f632e6d4f0e`) and contains 16, 20, 24, 32, 40, 48, 64, 128 and 256 px images.
- The tray icon contains 16–64 px.
- The `.iss` file references the new icon and wizard images.
- No file in `web/` lacks a favicon link.
- The automated click-through takes a screenshot of the sidebar showing the mark.

**Android (do this last, as a separate commit on `panchasutra-android`):** copy `branding/android/mipmap-*/` and `branding/android/drawable/ic_launcher_background.xml` into `flutter_app/android/app/src/main/res/`. Point the adaptive icon at the new foreground PNGs, replacing the five-candles vector. `play_store_512.png` is for a store listing only.

---

## 3. Themes: four new ones, and a new theme each time the app opens

Today there are two themes, Light and Dark (`Shades.light` / `Shades.dark` in `flutter_app/lib/theme.dart`, picked in `appearance.dart`). Add four more as `Shades` with exactly these values. They have been checked: every text colour passes WCAG AA (4.5:1) on bg, card, card2, raised and the 14% tinted pills, as the comment in `theme.dart` promises.

| Token | Lavender (light) | Light Purple (light) | Emerald Gold (dark, matches the logo) | Midnight Purple (dark) |
|---|---|---|---|---|
| bg | #F4F2FB | #F8F1F9 | #06140D | #0E0A18 |
| card | #FFFFFF | #FFFFFF | #0B2016 | #161026 |
| card2 | #F1EEFA | #F6EEF8 | #0F2A1D | #1D1532 |
| raised | #E6E0F6 | #EEDDF1 | #153626 | #261C42 |
| border | #D6CEEE | #E0CBE6 | #2A5A41 | #3B2E63 |
| line | #E7E2F5 | #F0E3F3 | #123022 | #1E1734 |
| rail | #ECE8F8 | #F3E8F5 | #081A11 | #110C1E |
| text | #1C1530 | #24132A | #F3ECD6 | #EDE8F7 |
| text2 | #4A4166 | #553E5E | #D2C7A4 | #B9AFD1 |
| muted | #5A5176 | #634C6C | #ADA283 | #9C92B6 |
| accent | #5B3FC4 | #8A2BAE | #E2B547 | #B79CFF |
| bull | #0B6B61 | #0B6B61 | #5EEAD4 | #2DD4BF |
| bear | #9C4207 | #9C4207 | #FF9470 | #FB923C |
| live | #4338CA | #6D28D9 | #8CC8FF | #93C5FD |
| warn | #7A4F00 | #7A4F00 | #FFE08A | #FBBF24 |
| onSolid | #FFFFFF | #FFFFFF | #120D02 | #120A22 |
| box | #E4DCFF | #F3DDFB | #1C3A2A | #2E2160 |
| onBox | #2A1B66 | #4A1260 | #F3ECD6 | #E4DCFF |
| errorBox | #FFE3D3 | #FFE3D3 | #4A1C1C | #4A1C1C |
| onErrorBox | #5A2603 | #5A2603 | #FFDAD6 | #FFDAD6 |
| inverse | #B9A8FF | #E2B4F5 | #8A6A1E | #5B3FC4 |

Long and short keep their ▲/▼ icons in every theme, so they never rely on colour alone.

### 3.1 Choosing a theme

Settings → Appearance has two modes:
- **New theme each time the app opens.** On by default. Checkboxes choose which of the six themes are in the rotation (all six by default). Each launch uses the next ticked theme after the one used last time, never the same theme twice in a row. Remember the last-used theme in `UiState`.
- **Always use:** one chosen theme.

Rules:
- Switching theme applies instantly everywhere, with no restart.
- The current theme name appears in Settings, with a "Next theme" button to preview.
- The first time a rotated theme appears, show a one-line note: "A new theme each time you open Panchasutra. Change this in Settings → Appearance."

### 3.2 Keep every screen working in every theme ("don't mess up the screen")

- **Only `Palette` colours in Flutter.** Every screen and widget takes its colours from `Palette`. Add a test that fails if `Color(0x` appears in any Dart file other than `theme.dart`.
- **Web views follow the theme.** The stock window, Market Lab and the chart (`web/*.html`, `kchart.js`) follow the app theme. Map the tokens to the CSS variables they already use (`--bg`, `--card`, `--ink`, `--muted`, `--line`, `--up`, `--down`, `--blue`, `--gold`, and the matching `…bg`/`…mid`/`…R` variants). Send the theme to the WebView when it opens and whenever it changes.
  - Chart candles use bull and bear for up and down, and the grid uses `line`.
  - The chart window's own light/dark choice becomes "Follow app theme" by default, with Light and Dark still available.
  - Add a test that fails on hex colours in the web files outside the theme variable blocks.
- **Layout is the same in every theme.** Same fonts, sizes, spacing and icons.
- **Tests:**
  - A contrast test computes WCAG ratios for every theme (text, text2, muted, accent, bull, bear, live and warn on bg, card, card2, raised and each tinted pill; onSolid on accent, bull and bear; onBox on box; onErrorBox on errorBox) and fails below 4.5.
  - Extend the screenshot tests in `flutter_app/test/shots/` to cover every screen in all six themes: Top 10, Intraday, End of day, Paper trading, 28 Filters, Connectors, Health, Settings, About, the stock window and a notification preview.
  - A rotation test: six launches with all themes ticked use six different themes in order; with two ticked, they alternate.

---

## 4. Intraday scanning: turn it on or off, and choose how often it runs

Today `ps/scheduler.py` runs the intraday scan on a fixed 5-minute grid from 09:20 to 15:30.

### 4.1 On/off switch

- **Where:** a switch in four places that always agree: the Intraday screen header, a status-bar chip ("Intraday scanning: On/Off"), the tray menu, and Settings → Scans. It is remembered between runs.
- **Optional setting:** "Turn intraday scanning back on at the next market open" (off by default).
- **When off:**
  - No scheduled intraday scans and no intraday notifications.
  - Live prices, charts, paper trading, stop/target checks, the 15:20 paper close and the end-of-day scan all keep running.
  - "Run now" still runs a single scan on demand.
  - The Intraday screen keeps the last results, greyed out, with the line "Intraday scanning is off · last scan 11:05".
- **Engine:** add a setting and an API endpoint for the switch. The scheduler checks it before every slot. **Tests:** no scan or notification runs while off; "Run now" works while off.

### 4.2 Scan interval and timeframe

- **Scan interval:** Settings → Scans → "Scan every: 1, 3, 5, 10, 15, 30 or 60 minutes" (default 5). It is also shown in the Intraday header.
  - Scans run at each interval boundary from 09:15 plus the interval up to 15:30, a few seconds after the boundary once candles are sealed (as now).
  - Replace the hard-coded 5-minute logic in `_slot` / `_next_slot` with interval-aware logic. The status bar's "next scan" follows it.
- **Built-in filters keep their Chartink timeframes (15m, 1h) by default,** because changing them breaks the Chartink match.
  - Add a per-filter "Run on timeframe" override (1m, 3m, 5m, 10m, 15m, 30m, 1h) in the 28 Filters section.
  - An overridden filter is labelled "custom timeframe · not comparable with Chartink" and is left out of the Chartink match report.
- **Screener builder:** add 1m, 3m and 10m to the intraday timeframes (today m5, m15, m30, h1). `ps/feed/candles.py` already builds 1-minute base candles and rolls them up to 5m, 15m and 1h. Add 3m, 10m and 30m roll-ups.
- **Explain it in the UI.** When the scan interval is shorter than a filter's timeframe, a tooltip says that filter's results change only when its candle closes, for example every 15 minutes.
- **Cost:** a scan reads only the local candle store and makes no broker request. Add a test that counts broker calls per scan and expects zero. At a 1-minute interval with about 520 stocks, a scan must finish well inside the minute. Include a 1-minute-interval run in the soak test and report the scan time.

---

## 5. Intraday notifications (Windows pop-ups)

When a scheduled intraday scan finds **new** hits, show one Windows toast for that scan.

- **What counts as new:** the first time today that this stock appears for this filter, including the user's own screeners. A stock that stays in a filter scan after scan doesn't pop up again.
- **Toast content:**
  - Title: "Intraday 10:25 · 4 new".
  - Up to 4 lines like "▲ RELIANCE · Bullish breakout · buy above ₹2,950.00", then "+3 more".
  - Icon: `mark_256.png`, from a local file path (unpackaged apps can't use web images in toasts).
- **Clicking:** the toast brings the app forward on the Intraday screen with that scan selected. If the toast has one stock, it opens that stock's window. Buttons: "Open" and "Mute for today".
- **Settings → Notifications:**
  - On/off (on by default)
  - Which filters (all on by default, including the user's screeners)
  - Long, short or both
  - Optional minimum families (from the family score built in v0.2)
  - Sound on/off
  - Skip hits on suspect data (on by default)
  - Hits after the 15:15 paper cutoff are still shown, labelled "info only".
- **Today's alerts:** a list reached from a bell icon in the status bar, so toasts missed while away can still be seen. Stored in SQLite and cleared at the next trading day.
- **When toasts don't fire:**
  - No toast while intraday scanning is off.
  - Never more than one toast per scan.
  - If the app window is focused on the Intraday screen, show an in-app banner instead of a toast.
  - Toasts still fire while the window is hidden in the tray.
- **Windows setup:** unpackaged apps need a registered AppUserModelID, or Windows silently drops their toasts.
  - Use a maintained Flutter package with Windows toast support (for example `flutter_local_notifications`; check that it supports unpackaged apps).
  - Create the Start-menu shortcut in Inno Setup with `AppUserModelID: "Kaalvakra.Panchasutra"`, and set the same ID for the process at start-up.
  - Add the package and its licence to the third-party notices.
- **Tests:**
  - Engine tests for the decision logic: new vs repeat, filter/side choices, mute for today, suspect data, after cutoff, scanning off.
  - A fake notifier test for grouping and the "+N more" line.
  - A test that the `.iss` shortcut carries the AppUserModelID.

---

## 6. Daily end-of-day email: every trading day, even when no PC is on

**Goal:** on every NSE trading day, investinmodi@gmail.com receives the end-of-day summary, whether or not anyone has opened the app, and whether or not anyone has touched the repository. On market holidays and weekends nothing is sent. Special sessions (Muhurat trading, Saturday sessions in `special_sessions.json`) count as trading days. If something fails, an alert email arrives instead of silence.

**Three pieces, two of them already written.** The owner's zip put these files in the repo; read them first:
- `tools/daily-email/Code.gs`, `appsscript.json`, `README.md`: the **relay**, a Google Apps Script in the owner's Google account.
  - It emails at most one summary per trading day: the first one it receives wins.
  - It records progress notes from each sender.
  - Its own daily trigger at about 22:30 IST sends an alert if a trading day passed with no summary.
  - It was tested against a scenario harness. Keep its behaviour; if you change the protocol, update both sides and the README.
- `.github/workflows/daily-eod.yml`: the **cloud schedule**. It runs at 17:47, 18:47, 20:17 and 21:17 IST every day and can also be started by hand. Each run checks with the relay before installing anything.
- **You build the engine side, described below.**

### 6.1 Relay protocol (as implemented in `Code.gs`)

- **Request:** `POST` JSON to `PS_RELAY_URL` with `token`, `kind`, `date` (IST, `YYYY-MM-DD`) and `source` (`pc` or `cloud`).
- **Kinds:**
  - `check`: returns `trading_day`, `summary_sent`, `sent_by`, `sent_at`, `pc`, `cloud` (each sender's last note) and `pc_active` (the PC reported within 45 minutes).
  - `status`: stores `stage`, `note` and `coverage`.
  - `summary`: sends `subject`, `text`, `html`, `attachments` (`[{name, mime, base64}]`) and `inline` (`[{cid, mime, base64}]`) unless today's already went out. `force: true` resends. Set `partial: true` when coverage is below the threshold. The reply's `sent` says whether *this* call sent an email.
  - `test`: sends a test email.
- **Every request:** may carry `holidays` (list of `YYYY-MM-DD`) and `special` (map of date → session). Always include them, so the watchdog knows the calendar.
- **Redirect:** Apps Script answers a POST with a redirect to `script.googleusercontent.com`. The POST has already run by then; follow the redirect with a GET to read the JSON reply.
- **Retries:** 30 s timeout; retry network errors twice with backoff. Never retry `bad_token`. Never log the URL or the token.

### 6.2 Engine work

1. **One report builder** (for example `ps/report.py`), used by both the PC and the cloud.
   - Subject: "Panchasutra · End of day · Mon 21 Dec 2026 · 12 long · 7 short".
   - HTML: under 200 KB, inline CSS, no remote images, the mark as inline image `cid:mark`. Plus a plain-text version and a CSV of every hit.
   - Body, in order:
     1. Coverage (for example "515/520 stocks") and the market condition line (Nifty trend and VIX)
     2. Top 10 long and Top 10 short: symbol, score (filters · families), close, buy above / sell below, stop, T1, T2, quantity with its risk in ₹
     3. Hits per filter, new versus yesterday, including the user's own screeners
     4. Paper trading summary (PC version only)
     5. Data issues
     6. Footer: where the prices came from, "Sent by your PC" or "Sent by the cloud scan (no paper trading section)", and "Rule-based suggestions, not advice. Paper trading only."
2. **Relay client** (for example `ps/relay.py`), standard library only: `check`, `status`, `summary` and `test`, following the redirect as in 6.1.
3. **`engine.py --eod-once --source cloud|pc --last-attempt true|false`**, a headless run that opens no server and no window. In order:
   1. Exit at once if today is not a trading day.
   2. Send a `status` "starting".
   3. Refresh the universe and the daily data.
   4. Run the end-of-day scan through **the same code path the scheduler uses**, so cloud and PC results match.
   5. If coverage is below the end-of-day completeness threshold from v0.2 (95%) and this is not the last attempt: send a `status` "waiting for data (482/520)" and exit 0.
   6. Otherwise build the report and send a `summary` (marked `partial` if needed).
   - **If anything fails:** send a `status` "failed: <short reason>". On the last attempt, also send a `summary` titled "Panchasutra · End-of-day scan failed today · <date>" with the reason and the date of the last good scan. A trading day is never silent.
   - **Exit codes:** 0 done or waiting; 1 failed (failure email sent); 2 relay unreachable (the watchdog will alert).
4. **Data in the cloud** (GitHub's servers have no broker login):
   - **Prices:** NSE's full-market daily bhavcopy is one download for every stock. Check NSE's current archive URL format, for example the UDiFF `BhavCopy_NSE_CM_0_0_0_<YYYYMMDD>_F_0000.csv.zip`. Fetch anything missing from Yahoo. Apply the existing split and bonus adjustment (`ps/adjust.py`).
   - **History:** keep at least 250 daily bars per stock in the cached data folder (`.psdata`, restored and saved by the workflow).
   - **Universe and holidays:** fetch from NSE when it answers. Otherwise use the cache. Otherwise use committed fallbacks: `ps/data/nse_holidays.json` (this year and next, from NSE's official holiday circular) and `ps/data/universe_fallback.csv`.
   - **Blocking:** cloud IP addresses may be blocked or throttled by NSE or Yahoo. Log which source worked, and say it in the email footer.
   - **Holiday list reminder:** Health warns each December if next year's holiday list is missing from the fallback file.
5. **`tools/daily_precheck.py`**, standard library only (it runs before anything is installed). It prints `run=true|false` and `last=true|false` for `$GITHUB_OUTPUT`.
   - `last` is true for runs at or after 15:30 UTC (the 21:17 IST slot) and for manual runs.
   - Decide today's trading-day status in IST from the cached holidays and special sessions, else the committed fallback.
   - **Not a trading day:** send a `status` carrying the holiday list (this keeps the watchdog's calendar fresh), then `run=false`.
   - **Trading day:** send `check`.
     - If `summary_sent` and not `PS_FORCE`: `run=false`.
     - If `pc_active` and not `last`: send a `status` "waiting for the PC", then `run=false`.
     - Otherwise `run=true`. If the relay can't be reached, also `run=true`: scan, and let `--eod-once` report.
6. **PC side** (Settings → Email): Relay URL and token (DPAPI), and an on/off switch.
   - **Empty on a fresh install,** so a client's copy of the app never emails the owner and no build ever contains the token.
   - When set, the PC sends a `status` at the start of each end-of-day attempt and while it waits for data, then a `summary` after the scan. The relay handles duplicates.
   - Settings and Health show "Today's summary: sent by your PC at 16:31 / sent by the cloud at 18:47 / not yet".
   - Buttons: "Send a test email" and "Send today's summary again" (force).
   - Drop the SMTP sending from the earlier version of this prompt: the relay replaces it.
7. **Keep GitHub Actions minutes for the schedule.** The owner will make the repo private after the final build, and private repos get a limited monthly allowance; when it runs out, every job stops, including this one.
   - `windows-installer.yml`: run only on `workflow_dispatch`, `v*` tags and pushes to `main`, not on every pull-request push.
   - `tests.yml` and `chartink-match.yml`: add `concurrency: {group: <workflow>-${{ github.ref }}, cancel-in-progress: true}`.
   - Write the expected monthly minutes for the daily job (most days are a 1-minute check) into the docs.
8. **The schedule only starts from `main`.** Say so in the final report: v0.3 must be merged into `main` for the daily email to begin.

**Tests:**
- Report builder snapshots (PC and cloud versions; partial; failure email).
- The relay client against a local fake server that mimics the redirect.
- The precheck decision table: holiday, weekend, weekend special session, already sent, PC active, last attempt, force, relay unreachable.
- `--eod-once` end-to-end on fixture data with the fake relay: sends exactly once; the waiting-for-data path; the failure path on the last attempt.
- No URL or token in any log line.

**Owner steps** (copy into the docs and the final report): the 12 steps in `tools/daily-email/README.md`.

---

## 7. Checks on two features that already exist (don't rebuild them)

- **IIFL Capital connector:** built in v0.2. Files: `ps/feed/iifl.py`, `ps/feed/mqtt.py`, the `IIFL` class in `lab/brokers.py`, and `tests/test_iifl.py`, which passes.
  - Keep its "untested on a real account" badge until the owner has run a live day.
  - Make sure the IIFL card is covered by the automated click-through.
- **Add screener (28 Filters → Add screener):** built. Files: `screener_editor.dart`, `ps/userfilters.py` and the `/api/ps/screeners/*` endpoints. It builds rows or reads a pasted Chartink scan, has "Try it now", and saves; saved screeners run in the scans; there is a limit of 50 screeners with 25 conditions each.
  - Add the new timeframes (4.2).
  - Include user screeners in notifications (5) and the daily email (6).
  - Add an automated click-through test: Add screener → paste a Chartink clause → Try it now → Save → it appears in the next scan's results.

---

## 8. Docs, tests and report

- **Update `docs/APP_DESCRIPTION.md`:** the new logo, six themes and rotation, the intraday switch and interval, notifications and the email. Remove anything that is now built from "Not built yet". Add the new owner steps:
  - the one-time relay setup in `tools/daily-email/README.md` (Google Apps Script, two GitHub secrets)
  - merging v0.3 into `main`, because GitHub only runs scheduled jobs from the default branch
  - running the "Daily end-of-day email" workflow once by hand to confirm a summary arrives
  - checking that notifications appear on their own PC
- **CPU documents:** add `docs/perf/baseline.md` and `docs/perf/after.md` (the targets in 1.4, each passed, failed or not measurable). Correct the performance claims named in 1.3.
- **CHANGELOG and version:** add the changes to `CHANGELOG.md` and set the version to 0.3.0.
- **Tests:** all green. Regenerate the screenshot goldens (`SHOTS=1 flutter test test/shots/shots_test.dart --update-goldens`).
- **Final report** in the pull request:
  1. What changed, by part
  2. Decisions you made
  3. What could not be tested without the owner's PC or accounts (toasts on a real Windows desktop, the real relay and GitHub schedule, NSE and Yahoo answering GitHub's servers, IIFL live, CPU on a real client laptop)
  4. Anything left undone, and why

## Out of scope

Real orders; any chatbot or language model; push notifications to phones; Telegram; sending email to lists of other people; Mac build; sending email straight from the app over SMTP (the relay replaces it).
