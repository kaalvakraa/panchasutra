# Performance at full size: 520 stocks (v0.2.0)

Measured with `python -m ps.speedbench --stocks 520` on made-up price history (the same code paths as real data:
stored bars read, indicators computed, every filter checked, results saved). Two machines: GitHub's Linux runner
(the "Tests" workflow, 20 December 2026, run 50634629119) and the development machine.

| | GitHub runner | Development machine |
|---|---|---|
| Intraday scan, first | 3.68 s | 4.38 s |
| Intraday scan, again | 3.49 s | 4.28 s |
| End-of-day scan, first | 4.39 s | 5.84 s |
| End-of-day scan, again | 4.31 s | 5.36 s |
| Loading 1,560 price tables, first / again | 0.45 s / 0.02 s | 0.44 s |
| Yahoo first-run download, 40 stocks | 3.9 s (0.10 s a stock; 11.3 s before the December speed-up) | not measured (Yahoo is not reachable from it) |

The intraday scan runs every 5 minutes, so at 520 stocks it uses about 1.2% of each interval. The v0.1 figures
(2.7 s intraday, 3.6 s end of day) were for 300 stocks on another machine. On the same runner, the code before v0.2
takes 6.4 s and 4.6 s for 300 stocks, so v0.2 at 520 stocks is faster there than v0.1 at 300.

Not measured: a real broker feed, and drawing on a real Windows PC with 520 stocks updating every second (the app's
part is covered by widget tests and the engine's by the feed soak, `feed_soak.md`).
