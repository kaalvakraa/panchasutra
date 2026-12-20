# Live feed soak: 520 stocks, one simulated session (v0.2.0)

`python -m ps.feed.soak --symbols 520 --minutes 375` drives the simulated feed (`ps/feed/sim.py`) through the whole
live path: normalised ticks into the hub, candles built by exchange time, freshness tags, the one-update-per-second
push to the app. 375 minutes is a full session, 09:15 to 15:30, played as fast as the machine allows.

| | GitHub runner (20 Dec 2026) | Development machine |
|---|---|---|
| Ticks | 22,329,615 (about 992 a second of session) | 22,329,615 |
| Processor time | 160.6 s (0.71% of the session's real time) | 155.5 s (0.69%) |
| Peak memory | 233.8 MB | 234.1 MB |
| Tick-to-push delay, p50 / p95 | 0.154 s / 0.713 s | 0.154 s / 0.713 s |
| Push messages | 67,500 | 67,500 |
| Candles built | 194,480 | 194,480 |
| Late ticks folded in / dropped | 366 / 0 | 366 / 0 |
| Out-of-order ticks handled | 158,054 | 158,054 |

The delay is the time from a tick's arrival to the second-by-second push that carries it, so most of it is the
coalescing wait (up to 1 s by design). The raw JSON is `feed_soak_520.json`; CI uploads the same file from every run
as the `feed-soak` artifact.

What it does not cover: real broker connections, their reconnects and limits, and drawing in the app.
