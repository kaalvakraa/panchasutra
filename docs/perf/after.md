# CPU after Part 1 (v0.3): targets T1–T16

Same harness, machine and method as `baseline.md` (AMD Ryzen 7 4800H laptop, 520 stocks, about 948 ticks a second,
120 to 150-second windows, Balanced mode). **None of these numbers come from GitHub's Windows runner**: the CPU job
(`packaging/cpu_ci.ps1`, Actions > Windows installer > Run workflow with "cpu" ticked) has not been run yet. The app
window (`Panchasutra.exe`) and WebView2 were not measured here: the harness drives the engine only.

## Per step (engine mean cores · busiest 5 s · first intraday scan took / finished after the mark)

| Scenario | Baseline | Step 1 | Step 2 | Steps 3–5 | + feed guard |
|---|---|---|---|---|---|
| steady | 0.349 · 0.86 · 24 s / +28 s | 0.243 · 0.75 · 23 s / +27 s | 0.266 · 0.57 · 43 s / +47 s | 0.244 · 0.46 · 50 s / +56 s | 0.208 · 0.47 · 48 s / +53 s |
| scan (15:00) | 0.494 · 1.11 · 34 s / +38 s | 0.218 · 0.93 · 18 s / +27 s | 0.241 · 0.59 · 35 s / +39 s | 0.318 · 0.58 · 51 s / +56 s | – |
| free (no broker) | 0.478 · 1.06 | 0.038 · 0.53 | 0.043 · 0.54 | 0.057 · 0.54 | – |
| hidden | 0.485 · 1.04 | 0.200 · 0.65 | 0.223 · 0.49 | 0.269 · 0.49 | – |
| 1-minute interval | – | – | – | – | 0.139 · 0.40; carried scans 0.0 s each |

Push (steps 3–5): 2 messages a second instead of 7.8 for the same prices (120 KB/s), receipt-to-screen p95 0.87 s
(0.45 s before: the channel now merges a second of changes on purpose).

What moved the numbers: step 1's Market Lab lease and the review's patch (free mode 0.48 → 0.04); step 2's duty cycle
flattens the peaks (busiest 5 s 0.86 → 0.46) at the cost of a longer first scan; step 3 sends changes only.

## After the owner's call: scans at full speed, prices pushed twice a second (commit 6677724)

| Run (same laptop, same day) | Engine mean | Receipt-to-screen p50 / p95 | Noon scan took · finished after the mark |
|---|---|---|---|
| v0.2 baseline, rerun today | 0.617 | – / 0.74 s | 30.3 s · +36.0 s |
| v0.3, four runs | 0.33–0.42 | 0.20 / 0.48–0.49 s | 36–51 s · +41 to +57 s (median about +42 s) |
| v0.3 at normal priority (diagnostic) | 0.414 | – / 0.49 s | 35.0 s · +39.8 s |
| 15:00 scan, v0.3 | 0.310 | 0.20 / 0.48 s | 29.0 s · +34.2 s (v0.2: +38.2 s) |

- Prices: back to v0.2's delay or better (p95 about 0.48 s); each stock still updates at most once a second.
- Scans: no duty cycle any more (training, downloads and the sweep keep theirs). The 15:00 scan now finishes before
  v0.2's; the noon scan is still about 5 to 10 s slower than v0.2's under the same conditions. Not the priority (a
  run at normal priority took the same) and not the pause for the screen (0.2 s of 36 s). A py-spy sample during the
  scan shows other engine threads holding Python's lock for only about 3 s of it; the rest of the gap is time the scan
  spends neither computing nor waiting for the lock (stored bars read from disk on the session's first scan, which is
  the one measured). Run-to-run spread on this laptop is about 15 s. The fix that would make every scan faster is F5b
  (incremental indicator tables), not built.

## Targets

| # | Target | Result | Number |
|---|---|---|---|
| T1 | Market hours, Intraday visible: app ≤ 0.35 core (engine ≤ 0.15, window ≤ 0.15, WebView2 ≤ 0.03) | **Engine: failed**; window and WebView2: not measurable here | engine 0.21–0.24 (0.35 before); the 120 s windows include the day's first, cold scan |
| T2 | Full scan at a 15-minute mark: engine ≤ 0.65 core during it, done ≤ 30 s after the mark | **Failed** (on time, narrowly) | with scans at full speed: done 34 s after the 15:00 mark (38 s in v0.2), busiest 5 s 0.87 cores; F5b (faster scans) is the fix, not built |
| T3 | Light pass at a 5-minute mark ≤ 0.5 s | **Passed** | carried scans take under 0.1 s |
| T4 | Minimised or tray: app ≤ 0.08 core | **Engine: failed**; window and WebView2 suspended but not measured | engine 0.27 with its first scan in the window; the scans and the feed keep running when hidden, by design |
| T5 | Locked or display off: as T4 | Not measurable (no lock on the harness) | the runner reports lock and display off; the app treats them as T4 |
| T6 | Smart Money visible: app ≤ 0.8 core | Not measurable here (offline, no WebView) | – |
| T7 | Stock window, 1-minute chart: app ≤ 0.5 core | Not measurable here | the review measured the overlay fix at 0.021 cores in Chrome |
| T8 | No training 09:10–15:35 unless asked or idle | **Passed** (tests) | `tests/test_cpu_policy.py` |
| T9 | Free mode, 300 symbols: engine ≤ 0.10 core | **Passed** | 0.057 (0.478 before) |
| T10 | Another app keeps ≥ 95% of its speed (≥ 90% in a scan) | **Mixed** | 96% with steps 1–5; 81% once the feed guard raises the engine to normal priority on a fully saturated PC |
| T11 | Latency probe p99 ≤ baseline + 4 ms | **Passed** | 0.7–0.9 ms against 0.6–1.1 ms alone |
| T12 | Tick-to-screen p95 ≤ 1 s; paper stop ≤ 1.5 s; event-to-toast ≤ 2 s | **Passed** for prices; others not measured | p95 0.48 s (pushed twice a second) |
| T13 | Every core saturated: identical candles, no disconnect, scan ≤ 90 s after the mark | **Failed** | below normal priority alone: prices fell 72 s behind and no scan ran. With the feed guard (normal priority while the feed lags): prices p95 1.0 s, still no scan inside the 150 s window, candles not comparable in that run. Step 6 (a separate worker process) is the brief's answer and is not built |
| T14 | Watchdog steps down within 65 s of a 1.5-core load; no false step-down | **Passed** (tests), not run end to end | `tests/test_cpu_watchdog.py`; `POST /api/ps/debug/burn` in test builds for the CI job |
| T15 | Start-up at 09:20: no training in the first 15 minutes | **Passed** (tests) | training waits for a background window |
| T16 | Live-day writes ≤ 0.5 GB a day | **Passed** (by design) | changes appended every 5 minutes, the whole day every 30 minutes and at the close (about 12 snapshots of up to 10 MB) |

## Choices where the two reviews disagreed (the brief: follow the measured number)

- **Thread caps:** the code review suggested 2 maths threads; the design forced 1. Measured: numpy's BLAS is reached
  only by one small function, so 1 costs nothing. 1 it is.
- **Smart Money's 30 fps animation** (design): the code has it as dead code that never starts. Nothing to fix; only
  the 250 ms bead redraw was slowed to 1 s (Full keeps 250 ms).
- **Priority under saturation:** the design ruled out normal priority for the real-time path inside one process. The
  harness showed below normal alone starves the feed on a fully busy PC (T13), so the engine goes back to normal
  priority only while the feed lags, and below normal again after a minute caught up.
