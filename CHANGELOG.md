# Changelog

## 0.2.0 (December 2026)

### Part 1: live, per-second broker data
- One feed layer for every broker (`ps/feed/`) with a normalised tick, connection health and callbacks.
- Broker limits in one file with sources and the date checked (`ps/feed/limits.py`); FYERS Standard streams 95 of its 100.
- Stream pool across all connected brokers: 95% fill, six priorities, top stocks doubled for failover, 30 s hysteresis.
- Request budgets per broker at 80% of each limit, day planner with reserves, 429 backoff, budget meters in Health.
- Candles built from ticks by exchange time, 2 s grace for late ticks, pre-open skipped, volume resets handled.
- Freshness tags live, polled, delayed, last close and stale, with icons, on every price.
- Push channel to the app (server-sent events), one update per stock per second, polling as a fallback.
- Failover after 5 s of silence, cross-broker price check at 0.5%, latency p50/p95 from tick to screen.
- Stock window chart on broker history and live ticks; the AI suggestion hides its levels on delayed prices.
- Paper-only guard in the HTTP and socket layers, with a test that fails if an order, position or funds address or topic is reachable.
- Simulated feed and a full-session soak at 520 stocks in CI.

### Part 2: IIFL Capital connector
- IIFL Markets API login with checksum exchange, keys in DPAPI, daily contract list, quotes and history.
- Own MQTT 3.1.1 client and the 186-byte market-by-order decoder for its live feed (no GPL code used).
- Static-IP note and "Show my public IP" in Settings; untested badge.

### Part 3: fixes
- F2 NSE connector marked experimental and never picked by itself.
- F3 automated test of the in-app stock window (every timeframe, Pine, PDF).
- F4 Chartink match in both directions per filter, shown in 28 Filters, with a cause per gap and a per-stock failing-condition check; a measuring fix (finished sessions only).
- F5 scan times at 520 stocks.
- F6 no intraday paper tickets after 15:15 (configurable); later signals are "info only".
- F7 wording: only Angel One's stream has run on a real account.
- F8 "What the 5-day model sees", AUC chip and note, collapsed below AUC 0.55.
- F9 filter families counted once per direction, NR filters as a "range squeeze" tag, documented tie-break.
- F10 end-of-day scan waits for 95% coverage; "no data today" list; 22:00 coverage banner.
- F11 250 daily bars stored, 200 needed; "not enough history".
- F12 AI intraday model: 70/30 split by day, fixed seed, version and data source shown.
- F13 paper fills need a live or recent price; market orders wait for one.
- F14 suggested quantity capped by the largest position and needs capital set.
- F15 one-time 30-second sign-in codes; no token in any address; host and origin checked.
- F16 Pine Script v6 accepted; every unsupported line listed.
- F17 system tray: keeps running for the evening scan on a trading day.
- F18 About section, build SHA-256 and generated third-party notices in the installer.
- F19 "waiting for the first 15-minute candle" before 09:30.
- Tests now fail if any of them reaches the network.

### Part 4: polish
- Indian number format, lakh and crore, two-decimal percentages, IST times and ages.
- Long and short in teal ▲ and orange ▼ for colour-blind users; glossary tooltips on abbreviations.
- Ctrl+K stock search with paper trade, ? shortcut sheet, Enter and P in the Top 10.
- Remembers window size and place, last section, Top 10 scan, folded groups, list order, Market Lab page.
- Scan lists: run time, newest candle, long/short filter, three orders, "next scan" when empty; charts open on the scan's timeframe.
- Paper ticket checks as you type and shows P&L after charges at target and stop before the fill; daily summary.
- Settings grouped into Capital & risk, Data & brokers, Scans, Appearance and About.
- Health log search, filter and CSV export; broker "Check connection" that spends no request.
- First-run setup in four steps; each filter's last hit time; Top 10 coverage line.
- Stock window crosshair readout, PDF footer with source, time and "not investment advice"; no text under 12 px.

### Part 5: docs
- App description updated to 0.2.0 (`docs/APP_DESCRIPTION.md`), performance and soak reports, this changelog.
