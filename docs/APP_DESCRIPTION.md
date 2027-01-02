# Panchasutra: complete application description

Version: 0.3.0 (Setup 0.3.0.&lt;build&gt;, December 2026)
Code: github.com/kaalvakraa/panchasutra, branch `main`

## 1. What it is

Panchasutra is a Windows desktop app for scanning Indian (NSE) stocks. It:

- runs the 28 "Panchasutra" screeners from Chartink on its own data, plus any screeners the user builds;
- ranks matching stocks into a Top 10, scoring long and short separately and counting each filter family once;
- gives entry, stop loss, two targets and a quantity for every stock;
- shows live prices that update every second whenever a broker API is connected, and says exactly which prices
  are live, polled, delayed or last close;
- opens a full chart and research window for any stock, with smart-money layers, trade systems, an AI intraday
  suggestion, a Pine Script editor, personal notes and PDF export;
- lets the user paper trade (practice with no real money), with charges and slippage;
- watches and repairs its own data feeds (self-healing).

It never places, changes or cancels a real order with any broker. A guard in the HTTP and socket layers refuses
every broker order, position and funds address and every order or trade-update topic, and a test fails if one is
reachable.

## 2. Use cases

- **Intraday traders:** 7 intraday screeners rerun every 5 minutes on closed candles, with suggested entry and exit,
  live prices every second and a one-click paper trade until 15:15 (later signals are shown as "info only").
- **Swing and positional traders:** 21 end-of-day screeners after the close, with swing trade plans and backtested
  systems (for example VCP) on the chart.
- **Shortlisting:** Top 10 with plain-language reasons, the families behind each score, and the 5-day model's view.
- **Research before a trade:** the stock window shows price structure, order blocks, fair value gaps, liquidity,
  VWAP and a system's past trades, plus a rules-based research note on the business.
- **Building strategies:** custom screeners (row by row or by pasting a Chartink screener) and custom indicators in
  Pine Script v5 or v6.
- **Journaling:** commentary on a trade and a PDF of the chart, levels and notes.
- **Practice:** paper trade any NSE stock with realistic fills, charges shown before the fill.
- **Research papers:** replay, fault injection, the simulated live feed and self-healing measurements double as a
  testbed.

## 3. How it is built

- **App:** Flutter for Windows, light theme (dark in Settings), left sidebar, system tray icon.
- **Engine:** Python package `ps`, runs in the background, serves the app on local port 8810 with a private access
  token, single-instance lock, stops when the app closes (or, on a trading day, after the evening scan if the app
  was closed to the tray). The app's pages sign in with a one-time 30-second code that sets a private cookie; no
  token ever appears in an address.
- **Live feed layer** (`ps/feed/`): one normalised tick for every broker, a stream pool, per-broker request
  budgets, candle building from ticks, freshness tags and a push channel (server-sent events) to the app.
- **Market Lab:** the open-source MIT stock dashboard, included and shown inside the app; its stock modal is reused
  as the stock window (`web/stock.html` and `web/stockwin.js`) inside a WebView2 window.
- **Storage (all on the PC):** SQLite for prices, scans, paper trades, the signal ledger and the chart cache; settings
  in `data/settings.json`; broker keys and secrets protected with Windows DPAPI; notes saved per stock; PDFs saved to
  `Documents\Panchasutra`; window and screen state in `ui_state.json`.
- **Installer:** PyInstaller and Inno Setup, built by GitHub Actions, SHA-256 published with each build and shown
  under Settings > About. Not code-signed. Ships `LICENSE.txt` and a generated `THIRD_PARTY_NOTICES.txt`.

## 4. Data sources and refresh rates

### 4.1 Freshness tags (everywhere: scan lists, Top 10, paper trading, status bar, stock window, PDF)

| Tag | Icon | Meaning |
|---|---|---|
| Live | ● | Subscribed on a broker stream whose connection is healthy (any message in the last 5 s). The last-trade age is shown separately. |
| Polled | ◷ | From a broker's REST quote, with its age ("polled · 42 s"). |
| Delayed | ◔ | From Yahoo Finance, about 15 minutes late. |
| Last close | ■ | Outside market hours, or no price for today yet. |
| Stale | ⚠ | Subscribed, but the connection is unhealthy, or no tick for 60 s while 80% of the streamed stocks ticked. |

The app receives at most one update per stock per second (the latest value). Tags always use an icon and a word,
never colour alone.

### 4.2 Brokers

Every broker's limits are in `ps/feed/limits.py`, each with its source address and the date it was checked.

| Broker | Stream | History | Run on a real account |
|---|---|---|---|
| Angel One | yes, up to 1,000 tokens per session | 1m, 5m, 1h, daily | stream, in Market Lab only |
| FYERS Standard (free) | 100 symbols, one connection; the app uses 95 | 1m, 5m, 1h, daily | yes |
| FYERS Prime | 5,000 symbols | 1m, 5m, 1h, daily | no |
| Upstox | 2 connections; 5,000 keys in LTPC mode | 1m, 5m, 1h, daily | no |
| Zerodha Kite | 3 connections × 3,000 (paid Kite Connect plan) | 1m, 5m, 1h, daily | no |
| Dhan | 5 × 5,000 (Data API plan); 10 connection attempts a minute; not tick-by-tick | 1m, 5m, 1h, daily | no |
| Kotak Neo | 200 per subscribe request; total not published, 200 used | none | no |
| IIFL Capital | yes (MQTT); see 4.3 | 1m, 5m, 1h, daily | no |
| 5paisa, mStock, Shoonya, Flattrade | yes; caps not published, 500 used | 1m, 5m, 1h (and daily where offered) | no |
| Groww | no (the feed's protocol is not published); polled only | 1m, 5m, 1h, daily | no |
| Paytm Money | no; polled only | none | no |

Only FYERS has run on a real account in Panchasutra (Angel One's stream did in Market Lab). Every capability that has not is shown
with an "untested" badge in the app.

**Stream pool.** Subscriptions are spread across all connected brokers, each connection filled to 95% of its cap
at most. Priority: (1) stocks with open paper trades or waiting orders, (2) the open stock window, (3) Top 10,
(4) today's intraday hits, (5) rows on screen, (6) the rest of the universe (about 520 stocks). With spare room,
priority 1 to 3 stream on two brokers at once for instant failover and a price cross-check. A stock moves at most
once every 30 seconds. When the brokers can stream everything, the status bar reads, for example,
"Live 520/520 · Angel One + FYERS". When they cannot, the top stocks stream and the rest are polled within the
request budget ("Live 90 · polled 430 (every 60 s)" on FYERS Standard, whose other 5 places go to the indices), and
Health says which broker would stream every stock. "Live" counts only stocks that stream on a healthy connection at that
moment. Each broker keeps its own login. A second broker with a daily login page has to be logged in on that page each
day (a banner says so); one without logs in by itself with its saved keys, and a refusal is not tried again that day. A
setting turns the second brokers off.

**Request budgets.** Each broker has token buckets for its per-second, per-minute and per-day limits, planned at
80% of each. FYERS Standard: at most 4 requests a second, 40 a minute and 4,500 a day, with reserves for the late-open
backfill, the 15:20 paper close and end-of-day work. The counts are kept across restarts. Polling stretches from 60 to 90 to 120 seconds to stay inside
the day's budget, backfill waits behind polling, and an HTTP 429 halves the rate for 10 minutes and is logged in
Health (two of them freeze everything but the 15:20 close). Health shows a live budget meter per broker.

**Failover.** A connection with no message for 5 seconds is unhealthy; its stocks move to another broker's stream
or to polling. A second broker that failed rests for 30 seconds, longer each time it fails again, and then takes its
stocks back. Prices from two brokers at the same moment that are more than 0.5% apart (a setting) mark the candle
suspect; when that happens three times in a minute, the stock's signals are marked suspect too.

### 4.3 IIFL Capital

IIFL's Markets API: the user registers an app (app key and app secret, the secret kept with DPAPI) and a static
public IP with IIFL (the app shows the PC's public IP to register). Daily login through IIFL's own page; the session
is exchanged with a SHA-256 checksum. Prices stream over MQTT (the app's own MQTT 3.1.1 client, TLS verified;
paho-mqtt is not used), decoded from IIFL's 186-byte binary market-by-order packets. History and quotes come from its
REST API, and the contract list is cached daily. Built from IIFL's documentation and checked with recorded and
made-up data only: untested on a real account.

### 4.4 Other sources

- **Yahoo Finance** (free backup and chart fallback): about 15 minutes late; 5-minute candles for about 60 days.
- **NSE:** official end-of-day prices through NSE's data servers when added under Connectors (experimental, untested).
- **Candles:** built from ticks by exchange time (5m, 15m, 1h, rolled up from 1-minute bars anchored at 09:15). A
  candle closes 2 seconds after its end to catch late ticks; pre-open ticks are left out; cumulative-volume resets
  are handled, and a stock that two brokers stream counts its volume once. Intraday signals use closed candles only. Missed morning candles are filled from the broker.
- **Intraday scan:** every 5 minutes, 09:20 to 15:30 IST. 15-minute filters say "waiting for the first 15-minute
  candle (09:30)" until then.
- **End-of-day scan:** 16:15 IST, once at least 95% of the universe (configurable) has today's daily candle. Stocks
  without it are listed as "no data today", never scanned on yesterday's candle. The final 22:00 run uses what is
  there and shows the coverage.
- **History:** at least 250 daily bars stored per stock (from the broker first, else Yahoo); daily filters need 200
  and mark a stock "not enough history" below that.
- **Stock window chart:** broker history (cached on the PC) plus live ticks when a broker is connected, so the last
  candle moves every second; Yahoo, labelled delayed, otherwise. Candles that had closed are the broker's own, so a gap
  in the stream leaves no hole. The AI suggestion reads finished candles only; its entry, stop and target are hidden on
  delayed prices.
- **Universe:** Nifty 500 plus F&O stocks (about 520), refreshed daily; NSE's holiday list, refreshed weekly.

## 5. The 28 built-in screeners

Intraday (every 5 minutes): #4 Intraday bullish breakout (15m), #5 Intraday bearish breakout (15m), #15 Bullish
intraday Ichimoku breakout (15m), #16 Bearish intraday Ichimoku breakdown (15m), #25 Intraday bullish GFS (15m),
#26 Intraday bearish GFS (15m), #27 DMI bearish crossover (1h).

End of day (daily candles): #1 Bullish DMI crossover, #2 RSI bearish range shift, #3 RSI bullish range shift, #6
NR4, #7 Bullish stocks tomorrow, #8 Strong stocks, #9 Kamzor stocks, #10 Bullish reversal on DMI, #11 NR7, #12
NR21, #13 Bullish positional Ichimoku, #14 Bearish positional cloud break, #17 EMA-RSI bearish combo, #18 EMA-RSI
bullish combo, #19 Bearish reversal AK style, #20 Bullish reversal AK style, #21 Bearish stock for tomorrow, #22
High value future stocks (shown, not scored), #23 Bullish GFS multi-timeframe RSI, #24 Bearish GFS, #28 Bearish DMI
crossover.

Indicators: RSI(14), +DI/-DI/ADX(14), EMA 20/50/89, MACD, Ichimoku (9/26/52), VWAP, volume against its average, NR
bars, first 15-minute high and low.

**Chartink match** (26 trading days, 12 November to 18 December 2026, on Yahoo daily prices): the app finds 92% of
Chartink's stocks (recall) and 89% of the app's stocks are on Chartink's list (precision). Target: 95% for each.
The figures per filter, and the cause of each gap, show in the 28 Filters section. In short:

- **#9:** Chartink lists nothing on any day, because it reads "1 day ago min(10, daily low)" as the smaller of 10 and
  yesterday's low (a close below ₹10). The app reads it as the 10-day low, as the author meant; this match can't be
  measured.
- **#12 (NR21):** the same rule and an F&O list of the same size (220 against 218); the app finds 96% of Chartink's
  stocks but lists about 40% more. The gap check rules out rounding (only 3 of 60 extra stocks are within 1% of the
  line), so some day's high or low inside the 21-day window differs by more than a little between the sources: a bad
  high or low in Yahoo's data, or a short session such as Muhurat trading that one source has and the other doesn't.
  Not proven.
- **#8:** the app finds 60% of Chartink's stocks, and 97% of what it lists is on Chartink. Not the "max(10, high)"
  wording (Chartink's reading barely changes it). Most missed stocks fail "close in the top quarter of the range" on
  the app's prices, which turns on the day's close, high and low. Not proven.
- **DMI crossovers (#1, #28):** missed stocks fail the "one bar earlier" side of the crossover, mostly by more than 1%,
  so the +DI/-DI values themselves differ: likely the Wilder smoothing starting from a different amount of history,
  plus the price differences. Not proven.
- **Threshold filters** (#2, #3, #7, #17, #18, #21 and others at 64% to 90%): each turns on an indicator crossing an
  exact line; the gap check confirms that most disagreements are within 1% of that line, where small differences
  between Yahoo's prices and NSE's official close and volume tip a stock either way.
- **Intraday and rare filters** are compared on one day or a handful of stocks: too few to judge.

The match run names, for each disagreeing stock, the app condition that failed and whether it missed by under 1%.
An earlier report of 94% and 90% counted a half-day list taken while the market was open; on the days both runs
share, the results are identical stock for stock.

## 6. Models

- **Score and Top 10:** the number of filter families that agree, counted once per direction, out of the families
  that apply; long and short scored separately, and a stock with both is a conflict. Families: DMI crossovers, RSI
  range shifts, EMA-RSI combos, Ichimoku, GFS, AK-style reversals, breakouts and the rest. The NR filters (#6, #11,
  #12) have no direction: they show as a "range squeeze" tag and add to neither side. Both counts show, for example
  "7 filters · 4 families". Ties: more families, then rank value, then liquidity (20-day traded value), then symbol.
- **5-day model** (`ps/forecast.py`): ranks every stock by its chance to be among the best over five trading days, from 37 daily
  numbers, checked walk forward on 755 unseen days: its ten picks a day made 0.37% more per five days than the average stock
  (0.33% after charges, t 2.1). Shown in the AI models section, and as the reasons (SHAP) in Top 10. It does not decide the
  Top 10.
- **AI intraday (5-minute) model:** inputs follow Microsoft Qlib's Alpha158 feature recipe (MIT licence); the model
  is the app's own gradient-boosted trees trained on NSE 5-minute candles, the earliest 70% of days for training and
  the latest 30% for testing. It had no edge in our test, so its list is labelled Practice only.
- **Smart trailing stop** (`lab/trail.py`): break-even at 1.5R, then 4, 3 and 2.5 ATR behind the best price; never moves back.
- **Your own trade setups** (`ps/pinestrat.py`): Pine Script `strategy()` scripts, drawn on the chart and tested on every stock.
- **Trade plans** (`ps/plan.py`): buy above or sell below, stop loss, T1, T2 and a quantity from the capital, risk per
  trade and largest position set in Settings (no quantity until capital is set).
- **Signal ledger:** every signal and its result after charges is recorded. Filter-family weights are computed from
  it but not used in the score.
- No chatbot or language model is built in.

## 7. Screens

**Everywhere:** Indian number format (₹1,23,456.50; lakh and crore for large sums), IST times with seconds where
data is live, freshness tags on every live number, long in teal with ▲ and short in orange with ▼ (told apart with
red-green colour blindness), price changes flash briefly, tooltips on every abbreviation (ADX, DMI, GFS, NR4/7/21,
PDH/PDL, BOS, FVG, R multiple, AUC and more), text 12 px or larger with WCAG AA contrast, errors with a Retry button.

**Keyboard:** Ctrl+K searches a stock from anywhere (Enter opens its chart, or paper trade it); Ctrl+1 to Ctrl+9 go
to a section; arrow keys move the selection; Enter opens the stock window; P opens a paper ticket; Esc closes the
stock window or a dialog; ? shows the shortcuts; Page Up/Down, Home and End scroll the list under the mouse.

**Remembered:** window size and position, the last section, the Top 10 scan, folded filter groups, the scan list
order, the last Market Lab page and whether the stock window fills the app.

**First run:** four steps: connect a broker (optional), set capital and risk, the stock list and history download,
and what the freshness tags mean. Again from Settings > Appearance.

**Sidebar:** the logo's mark (the bull's head in its gold ring), Market Lab, Top 10, Intraday, End of day, Paper trading, The Check Post, Connectors, Health, Settings.

- **Market Lab:** the full Market Lab dashboard; Back, Forward, Home, Reload and "Open in browser" (through the
  one-time sign-in code). Opens on the last page used. Suspended (no timers, streams or drawing) while another
  section is open, the window is minimised, locked or in the tray, or a stock window covers it; its analytics in the
  engine run only while it is looked at. New installs open on Top 10.
- **Market condition:** one line over the Top 10, Intraday and End of day lists: Nifty's trend, whether it is above its
  200-day average, and India VIX, at the last close. Buys get half the suggested quantity while Nifty is in a
  downtrend, shorts while VIX is in the top fifth of its past year, and the plan says so; a setting turns this off. It
  never changes the scans or the Top 10's order. Without fresh Nifty prices it says "not known" and changes nothing.
  The rules limit risk; they do not make a filter profitable (`docs/reports/market_check.md`).
- **Top 10:** coverage and time ("End of day · 16 Dec, 4:15 PM · 515/520 stocks"), a ranked list with price, tag,
  families and conflict flag; the selected stock's matched filters with values, the tie-break reason, the 5-day
  model panel, the trade plan, Paper trade and Chart. End of day / Today's intraday / Both picks the scan.
- **Intraday and End of day:** stocks checked, hits, filters with hits, new this scan, past the entry now; the scan's
  run time and newest candle; earlier scans; Run now; find a stock; hide filters with no hits; All / ▲ Long / ▼ Short;
  order by the filter's rank, A to Z or nearest the entry. Each stock: name (opens the chart on the filter's own
  timeframe), live price and tag, rank value, new, forming, checked/streamed, buy above or sell below, stop loss,
  T1, T2, quantity, Paper trade, "suspect prices" with its reason. The coverage note and "next scan" when nothing
  matched. After 15:15 intraday signals are "info only" with the reason.
- **Stock window:** eleven timeframes (1 minute to 1 month), smart-money layers (all off at first; what you switch on
  stays on for every stock), trade systems and the AI suggestion, a Pine menu with all your indicators (any number on at
  once, the same on every stock, each one below the price in its own panel), about 30 built-in indicators with a full settings box, whose values match the
  scans, drawing tools kept per stock (lines, channel, rectangle, Fibonacci, risk and reward, brush, text), the
  research note, a crosshair readout of open, high, low, close and volume, the source tag, notes saved automatically
  ("Saved"), Export PDF at the top and under your notes (each page names the price source and freshness, the time and "not investment advice"), and
  a button to fill the app or sit in a frame.
- **Paper trading:** search any NSE stock; ticket pre-filled with the plan or your own numbers, checked as you type
  (quantity above 0, stop loss on the right side, target beyond the entry), with the P&L after charges at the target
  and the stop before the fill (brokerage, STT, exchange, SEBI, stamp duty and GST); open trades, waiting orders,
  finished trades; today's, open and booked P&L after charges, every second; a summary of the day; export to CSV.
  Market orders and fills need a live or recent polled price ("waiting for a live price" otherwise); stops and
  targets checked every second. Nothing fills while the market is shut. Intraday trades close at 15:20, and one left
  open because the app was not running is closed later at that day's 15:20 price and marked so; a waiting intraday
  order lapses at 15:15. An open trade's stop can be moved past its entry to lock in a profit.
- **The Check Post:** every filter with conditions, timeframe, universe, family, Chartink match (recall and precision,
  with the reason on hover), last hit time and an on/off switch; Add screener (rows or a pasted Chartink clause),
  try on today's stocks, save.
- **Connectors:** NSE data servers (experimental, untested), tool lists, "Use for daily prices".
- **Health:** stream coverage, budget meters, latency p50 and p95 from tick to screen, data sources, doubtful
  stocks, data checks, and the self-healing log, which can be searched, filtered and exported to CSV.
- **Settings:** Capital & risk (capital, risk per trade, largest position, last intraday paper trade, charges,
  slippage), Data & brokers (each broker's capability badges, untested badges, login and its expiry, streaming
  count, Check connection, IIFL's static-IP note and "Show my public IP"; which stocks stream), Scans, the 5-day
  model, Appearance, About (version, build SHA-256 of each program, app licences and third-party notices).
- **Status bar:** for example "Live 520/520 · Angel One + FYERS · 0.4 s · next scan 10:25", plus progress bars;
  clicking it opens Health.
- **System tray:** on a trading day, closing the window keeps the app in the tray until the end-of-day scan is
  saved, its results recorded and any model training done (a setting turns this off); the tray menu has Open, Run end-of-day now and Quit.

## 8. Self-healing (data only, never rewrites code)

Detects stale prices, stream gaps, impossible jumps, volume resets and a broker disagreeing with a second source.
Repairs: fills missing 5-minute candles, drops bad prices, reconnects, switches between brokers, Yahoo and NSE and
back. Signals on suspect data are held or marked. Test day, 40 stocks with injected faults: false signals 5 to 1,
missed 11 to 2.

## 9. Performance

On made-up data (`docs/reports/performance_520.md`, `docs/reports/feed_soak.md`):

- **Scans, 520 stocks:** intraday 3.7 s (3.5 s after the first), end of day 4.4 s (4.3 s), on GitHub's Linux runner;
  4.4 s and 5.8 s on the development machine. Loading 1,560 price tables: 0.45 s.
- **Simulated live feed, 520 stocks, a full 375-minute session:** the feed hub alone handled 22.3 million ticks
  (about 990 a second) in 161 s of processor time, 234 MB peak memory, tick-to-push delay p50 0.15 s and p95 0.71 s,
  194,480 candles built. That figure is one component on its own: the whole engine (WebSocket, parsing, candles,
  sweeps, push, scans) used 7 to 10% of a core at steady state on a fast machine in the CPU review, before Windows
  overheads.
- **Processor use of the whole engine (v0.3, `python -m ps.perfbench`, 520 stocks, about 950 ticks a second, on a
  Ryzen 7 4800H laptop):** 0.35 cores before v0.3 and 0.21 to 0.24 after with a broker, 0.48 and 0.06 without one,
  the busiest 5 seconds 0.86 and 0.46 cores. Details and the targets: `docs/perf/after.md`.
- **Screen updates:** the push channel sends changes once a second (it rebuilt every quote four times a second).
- **Full-day soak, 120 stocks with scans:** memory about 350 to 375 MB, scans about 1.6 s.

## 10. Testing

- About 1,000 engine tests and 70 app tests, analyzer clean. Tests never reach the network; a test that tries fails the run.
- Market replay, Chartink match (both directions), full-day soak, simulated live feed soak, look-ahead check, fault
  injection, self-healing benchmark, paper-only guard, clean install (Windows Server 2022 and 2025: install, first
  start, update, uninstall), automated clicks through every screen and the in-app stock window.

## 11. Not yet tested, and known limits

**Not yet tested:**

- Brokers other than FYERS (free plan) on a real account, IIFL included; FYERS login expiry and reconnects
  over a full live day; the stream pool's failover and the request budgets against real limits.
- Smooth screens with 520 stocks ticking every second from a real broker (measured in the engine only).
- Paper fills, the 15:15 cutoff and the 15:20 close on a live day with a broker.
- The NSE connector (its tool names and format are guessed).
- Your own screeners against Chartink's results.
- Recording a real market day for replay.

**Known limits:**

- Chartink match below the 95% target for many filters (section 5).
- Pine Script: no imported libraries, no request.* besides request.security; unsupported lines are listed together.
- Chartink paste reader: no Parabolic SAR, no fundamentals, no sums between indicators.
- The 5-day model's edge is small: 0.37% per five days over the average stock on 755 unseen days (t 2.1).
- The intraday model had no edge on unseen days (AUC 0.49) and is labelled Practice only. Most of the few intraday setups
  recorded so far hit their stop.
- Over four years of stored daily prices, the end-of-day filters' suggested plans lost about 0.09R a trade on average
  after charges, about 0.03R before them (`docs/reports/market_check.md`). The intraday filters have too
  little history to say.
- Ledger-based filter weights are computed but not applied to the score.
- Special sessions (Muhurat trading, a Saturday session): only the freshness tags follow `data/special_sessions.json`,
  which is filled in by hand. Streams, scans and paper trading keep to the regular hours.
- No Groww or Paytm stream; no Kotak history. Stream caps for Kotak, 5paisa, mStock, Shoonya and Flattrade are not
  published and are set conservatively. Dhan and IIFL limits could not be read from their pages and are unverified.
- The installer is unsigned, so SmartScreen warns on every build. No public release on GitHub yet.

**Not built in v0.3:** the separate low-priority worker process (the brief's step 6; see `docs/perf/after.md`,
T13), incremental indicator tables in the scans (F5b), one owner for daily data across Market Lab (F11, partly done),
Market Lab's page-side filtering of its stream (F10, the engine side is done), screenshot goldens in all six themes.

**Not built (by decision):** real orders, a chatbot or language model, a Mac build, news and RAG memory, Telegram
alerts, model v2 with champion and challenger, Today and Ideas screens.

**Owner's steps:** a full live day on each broker; registering a static IP with IIFL; SEBI legal advice before
sharing signals with others; a code-signing certificate; checking Yahoo Finance's and Chartink's terms for use in a
distributed app; checking whether the "Panchasutra" screener author agrees to the use of the screeners and the name.

**Owner's steps for v0.3:**

1. The daily email's one-time relay setup in `tools/daily-email/README.md` (about 10 minutes: a Google Apps Script in
   your account, and two GitHub secrets, `PS_RELAY_URL` and `PS_RELAY_TOKEN`).
2. Merge v0.3 into main (you must merge v0.3 into main for the schedule): GitHub runs scheduled jobs only from the default branch, so the daily email starts then.
3. Run the "Daily end-of-day email" workflow once by hand (Actions, Run workflow, tick force) to confirm a summary
   arrives.
4. Check that notifications appear on your own PC (an intraday scan with new hits, the window minimised).
5. The Windows installer builds on v* tags, on main, on a push to a branch named `installer/<anything>`
   (`git push origin HEAD:installer/v0.3`), and by hand from the Actions tab once v0.3 is on main (GitHub shows Run
   workflow only for workflows on the default branch). Pull requests no longer build it. Each December, add next
   year's NSE holidays to `ps/data/nse_holidays.json` (Health reminds you).

**GitHub Actions minutes for the daily email:** most days the 17:47 run finds a trading day, scans in about 5 to 8
minutes (the first run, which downloads two years of daily bars, about 15) and sends; the later three runs see that
it went out and stop in under a minute. About 8 to 10 minutes a trading day, 2 to 3 a holiday or weekend: roughly
200 to 260 minutes a month, free for a public repository. The installer and the tests no longer run on
every pull-request push.

## 12. New in v0.3

- **Processor use:** the engine runs below normal priority with one maths thread; candles close by the exchange's
  time, so a busy PC gives the same candles later; Market Lab's analytics run only while it is looked at; training,
  deep backfills and the swing scan wait for 15:35 or an idle PC (or Train now); one batch slot with duty cycles;
  scans with no new candle carry the last result forward; the live day file saves only what changed; the push channel
  sends changes once a second and the status arrives as events; minimised, locked or in the tray, the app stops its
  timers, live prices and both web views; Settings > Performance (Light, Balanced, Full) with a watchdog that steps
  down when the app runs hot (with Undo); normal priority again while the live feed lags on a saturated PC.
- **Logo:** the owner's logo in the exe, window, taskbar, tray, installer, sidebar, start-up, About, PDF and every web
  page's tab; the Android launcher on its own branch.
- **Themes:** Light, Dark, Lavender, Light Purple, Emerald Gold and Midnight Purple, all WCAG AA; a new one each time
  the app opens (which ones are ticked), or always one; the web pages and charts follow the app's theme.
- **Intraday scanning:** a switch on the Intraday screen, in the status bar, the tray menu and Settings; scans every
  1, 3, 5, 10, 15, 30 or 60 minutes; 1, 3 and 10-minute timeframes; a built-in filter can run on another timeframe
  (then marked not comparable with Chartink).
- **Notifications:** one Windows toast per scheduled intraday scan with new hits (Open, Mute for today), a banner
  instead on the Intraday screen, today's alerts behind the bell, settings for filters, side, families, sound and
  suspect prices.
- **Daily email:** every NSE trading day, the end-of-day summary from your PC or, when it is off, from GitHub's
  servers, through your own Apps Script relay (one a day; an alert if none went out). `engine.py --eod-once`.

## 13. Cautions

Signals, plans, scores and the AI suggestion are rule- and model-based suggestions, not advice. Paper trading only.
Past backtest results do not predict future returns.
