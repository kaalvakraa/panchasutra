# CPU review (22 Dec 2026)

- `cpu-architecture.md`: system design. Covers processes, priorities, work classes, visibility, the Performance setting, the watchdog, the measurement harness and targets T1–T16.
- `cpu-code-review.md`: code review. Ranked hot spots F1–F12, each with file and line, measured cost, fix and test.
- `prototype-cpu-fixes.diff`: tested fixes for F1 (stock window and Swing Lab), F5a, F6, F7 (quick form) and F8. It applies cleanly to `panchasutra-v0.2` (181915a), and all 520 engine tests pass with it. Apply it with `git apply docs/perf/prototype-cpu-fixes.diff`.
- `bench/`: the reviewers' benchmark scripts:
  - `seed.py`: 520 made-up stocks
  - `tickserver.py`: a stand-in for Angel One's WebSocket, about 945 ticks a second
  - `engine_run.py`, `clients.py`, `run.sh`: run the real engine with an app stand-in
  - `browser_cpu.py`: page CPU in headless Chrome
  - `micro_*.py`: single parts measured on their own

  The scripts still contain the reviewers' sandbox paths (`/home/claude/work/cpu/...`). Point them at the repo before use, or use them as a starting point for `ps/perfbench` (prompt Part 1, Step 0).
- Do not fake the clock with `libfaketime`. It distorts Python's lock timing and produced false results. `bench/clock.py` shifts the clock inside Python instead.
