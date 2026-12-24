# CPU baseline (v0.2 code at 181915a plus the harness, before any v0.3 change)

Measured with `python -m ps.perfbench` (Part 1, step 0) on the developer's laptop, not on GitHub's runner:
AMD Ryzen 7 4800H, 8 cores / 16 logical, 15.4 GB, Windows 11, Python 3.12, on mains power. 520 made-up stocks,
the simulated Angel One stream at about 948 ticks a second, the clock moved to a Tuesday in market hours.
"Cores" = CPU-seconds per second of the engine process (1.0 = one logical processor fully busy). 120-second
windows after 20 seconds of warm-up. Each window contains the session's first (cold) intraday scan.

| Scenario | Engine mean | p95 (1 s) | Busiest 5 s | Push | Receipt-to-screen p95 | Intraday scan (took · finished after the mark) |
|---|---|---|---|---|---|---|
| steady (12:00, two screens' push, status 3 s) | 0.349 | 0.855 | 0.864 | 7.8 msgs/s, 119 KB/s | 0.45 s | 24.1 s · +28.3 s |
| scan (across 15:00) | 0.494 | 1.097 | 1.105 | 3.9 msgs/s | 0.48 s | 34.0 s · +38.2 s |
| free (no broker) | 0.478 | 0.999 | 1.064 | – | – | 10.6 s (F&O only) |
| hidden (no screens, status 30 s) | 0.485 | 1.008 | 1.040 | – | – | 44.6 s · +50.1 s |
| Market Lab polling (90 s window) | 0.345 | 0.826 | 0.871 | 3.9 msgs/s | 0.44 s | 23.5 s · +27.2 s |

Every logical processor busy with another program (16 processes hashing at normal priority), steady, 90 s:
the engine (normal priority) took 0.67 cores, the other program kept 102% of its speed measured alone (within
noise), prices reached the push channel with p95 0.49 s, and the scan took 68 s.

Latency probe (a 60 Hz-style loop of the user's own program): p99 0.91 ms with the engine running, 0.92 ms alone.

Raw JSON per run: the harness writes it to `--out`; these runs are summarised here (not committed).
