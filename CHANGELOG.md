# Changelog

## 0.3.0 (December 2026)

### Targets, trailing stops, your own calls, and NSE cash 2000
- **Any number of targets** (up to 10) on every paper trade, intraday and delivery, each with its share of the position. The stop
  can stay, move to the entry plus costs, or step up as targets are hit. A trade sold in parts counts once in the win rate.
- **Trailing stops of seven kinds:** off, smart, percent, rupees, ATR, steps of R, or the last candles, with when it starts.
  Separate defaults for intraday and delivery. It never loosens by itself and needs the app open with fresh prices.
- A delivery trade whose stop or target was crossed while the app was closed is worked out from the daily candles, stop first.
- **Top 10: Enter my levels** for all ten stocks at once: buy or sell price, stop, targets, trail, quantity, with the risk of each
  and of all together. The same boxes are under every stock's chart. **My calls** keeps them after a stock leaves the list.
- **Export all calls to PDF:** a summary and one page a call, with charts drawn at print size.
- **NSE cash 2000**, inside End of day: filters, screeners, trade setups, strategies and indicators on the 2,000 most traded NSE
  shares, from NSE's own daily files. Thin trading, delivery-only series and likely circuits are shown. A data file laid
  beside the setup (`tools/nse2000_pack.py`) brings the first year, so nothing has to be downloaded. (The download button
  never started on a new installation; fixed.)
  Every run uses the newest prices there are: NSE's newest file is fetched first, and on a trading day today's prices come from
  your broker (FYERS: 40 requests, a bit over a minute), marked "today, not final" until the close.
- **IIFL login:** after logging in, IIFL sent the browser to a page of its own ("You don't have permission to access") instead of back to
  the app. The return address is now sent the way IIFL reads it. Prices are asked for in
  the form IIFL understands (it answered HTTP 400), and Nifty, Bank Nifty and the BE shares are found in its list of stocks.
- **Closing the window** always follows the setting as it is now (just after a start it could still go to the tray), and the app is gone
  within five seconds.
- **Show my public IP** works: the question it sent was malformed and always refused.
- **Pine Script version 6 scripts of nearly any kind can be saved and drawn:** `switch`, arrays, maps, matrices, types, methods and enums,
  functions with default values, `for ... in`, lines, labels, boxes, tables, fills, `request.security`, and many more `str.*`, time and
  `ta.*` functions. A script asked for on another timeframe never shows a price that was not known yet.
- **Scripts written for other time zones run on NSE stocks with no change:** by default every zone a script names (America/New_York,
  Europe/London, Asia/Tokyo, UTC...) is read as Indian market time: the clock of a candle, sessions, and dates built in that zone.
  An instant converted to a zone keeps its real clock. "Automatic" (only zones whose session never meets NSE hours) and
  "As written" are still in the script's settings under Time zones.
- **Checked hard:** 6,000 random and odd scans (nothing crashed), 54 indicators against textbook maths (all equal), and stock lists
  against Chartink's own on 505 stocks. Fixed: text the reader did not know (a stray %, brackets, foreign letters, invisible marks)
  was silently ignored and could change what a scan meant; it is now refused or, for harmless copy noise, removed. "1.5 day ago" is
  refused. Small numbers are not shown as 0.0. Parabolic SAR now follows the reading that agrees with Chartink on 91% of stocks
  (it was 87%). Company figures refuse a quarter missing from NSE's filings, and a price-moved market cap uses the newest close.
  A script that names a New York session now reads every clock of that zone as India's (hour(time, ...)), not only time().
  A pasted scan of any length up to 20,000 characters is kept whole (it was cut at 2,000).
- **"{cash}" in a pasted Chartink scan now means every NSE share (about 2,500), as on Chartink. The prices of the stocks outside
  the Nifty 500 and F&O are downloaded when a screener asks for them (some minutes the first time, a short top-up after).
- **Paste any Chartink scan:** Ichimoku, Parabolic SAR, Heikin Ashi, pivots and over 200 other indicator names, maths between them,
  nested "or" groups, count and count streak, any time frame (45 minute, 2 hour, quarterly, yearly). Simple conditions become rows; the
  rest are kept as written. The "28 filters" menu is now The Check Post.
- **Matched to Chartink:** stock lists were compared on 506 stocks. "avg true range" and plain "stochrsi" now use Chartink's formulas;
  daily, weekly and monthly conditions mostly agree at 96 to 100%. Parabolic SAR (85%) and hourly conditions (85 to 100%, a
  different price source) differ more.
- **Company figures in screeners:** market cap, PE, EPS, sales, profit, profit before tax, their growth, net profit margin and
  delivery %, from NSE's quote page and quarterly filings. Fetched the first time a screener asks (a few minutes for 500 stocks),
  kept a week. NSE gives nothing dependable for ROE, book value, debt, dividend or promoter holding.
- **Scripts written for other countries' time zones work unchanged:** a session that never falls in NSE hours is read as Indian
  time (and says so). The script's settings can force either reading.
- **Any time frame on any chart:** type it in the box beside the time-frame buttons (7m, 45m, 3h, 2D, 3W, 6M), or just type a number
  on the chart. Minute candles start again at 09:15 each day. The last few typed ones stay as buttons.
- **Pick a Nifty index on Intraday and End of day:** 75 of NSE's indices. The screeners then look at that index's stocks, outside the
  usual list too, with their own scan history. All stocks works as before.
- **Pine Script, closer to TradingView:** every built-in of versions 5 and 6 is known (strategy trade lists, matrix algebra, candle plots,
  Heikin Ashi, smaller candles, time zones by name, every kind of input). What has no data here (company results, dividends) gives na and
  says so.
- **Sector Map over any period:** a list of Today, 1 week and 1 to 60 months. The view inside a sector and of one stock now follow
  it too (they always showed today). Prices from before a split are put on today's scale; a stock split into separate companies is
  left out of a period that crosses that day; a sector without old index prices is measured by its stocks, and says so.
- **The mouse wheel works on Market Lab and the charts again.** Every turn away from the page's top left corner was lost. The Windows
  setting "scroll one screen at a time" works too, there and in the app's own lists.
- **One chart everywhere:** Smart Money, the Sector Map and the Swing Lab open the full stock window, on KLineChart, with its
  drawing tools, your scripts and your levels. TradingView's chart library is gone from the app.
- **A search bar on Market Lab** finds any NSE share by name or symbol, and Nifty, Sensex and the other indices.
- **Any screener can be removed**, the built-in ones too, and brought back.
- **Stocks in radar** shows what each of your own trade setups and indicators picks, under its name.
- **Fixed:** the app crashed every time it closed ("Not Responding" for up to 20 seconds); Market Lab used up to three processor
  cores and most of the graphics card while nothing changed; after a broker login on a closed day every stock showed 0.00%;
  the Pine editor's Save button could be out of sight; pages with many requests at once waited a second or lost one of
  their files; Market Lab and open charts stood still after the engine was started again, and a dead feed still said "Live";
  prices of before 09:15 and after 15:30 made candles; a holiday counted as a trading day in the daily candles; older prices on
  the wrong side of a split are found with NSE's files and put right; many NSE cash 2000 runs could use up the broker requests
  the live prices need; a stop or target passed while the app was closed is now worked out for intraday paper trades too, from
  the 5-minute candles; a good script could be refused on a slow or busy computer; words typed while a script was being saved
  were lost; NSE cash 2000 did not show a run that started by itself; a first target too small for one whole share did
  not move the stop.

### The app's own strategies can be changed
- **Settings and Edit rules** on every built-in trade strategy: the 23 daily ones for stocks and the 39 five-minute ones for
  indices. Settings changes its numbers (lengths, stop, target, longest hold, long or short only); Edit rules opens it in Pine
  Script. Your version is kept beside the original and says what differs; "Back to the original" removes it. An unchanged copy
  gives the original's signals (checked on the same candles). The AI intraday model is trained, not written, so it has no rules
  to change; Swing Lab's research and radar stay with the original rules.
- **For scripts:** `nifty.close`, `nifty.change`, `nifty.sma/ema/roc(n)` and `daily.open/high/low/close`, `daily.sma/ema(n)`.
- **Fixed:** the index strategies were missing from the list on an installed app; "Opening drive" could never trade; strategies
  that need the daily trend had none in the first half hour or so of some mornings; the index trade list was empty while Yahoo
  was out of reach.
- **Fixed in your own setups:** a candle still forming no longer gives a "buy at the next open" that can vanish; a day saved
  half-way is no longer tested as if it had closed; a target reached on the candle the trade was bought at the open of now
  counts; `ta.stdev(…, false)`, `ta.vwap` with an anchor or bands work, and a script's own `timeframe` says it is not used.

### Your own trading systems, AI models, and repairs
- **Add custom trade:** write a trade setup in Pine Script (`strategy()`) from the trade list on any chart or from Swing Lab;
  it is drawn, tested on every stock and kept.
- **Indicators** with a TradingView-style settings box (inputs with open/high/low/close sources, style, visibility, defaults),
  for about 30 built-in studies and your own scripts.
- **Smart trailing stop** in every trading system and on paper trades.
- **AI models** section: the intraday model's list (it was only inside the chart window before) and a new 5-day model, each
  under its record on days it never saw.
- **My indicators and strategies:** every version is logged; optional backup to your own private GitHub repository. A release
  build the maker configures with a relay also backs the scripts up to the maker's own private repository (the app says so
  before anything is sent, and in Settings; only the scripts are sent, and the GitHub token lives only on the relay, never in the app —
  `tools/strategy-relay/`).
- **Prices repaired:** false splits no longer rescale history (BOSCHLTD showed -94%); the day change is measured from
  yesterday's close; loose part-candles that Yahoo adds during market hours, and rows after 15:30, no longer enter the
  5-minute and hourly history; stocks harmed earlier are downloaded again once.
- **Scrolling:** one glide per wheel turn on every screen, and the embedded pages scroll at the normal speed.
- **Screens:** Market Lab follows the app's light or dark; the sector map's labels fit their bubbles; scan times say when the
  scan ran; "Client is already closed" fixed (the app reconnects by itself).
- The reasons behind a model's pick are worked out about 150 times faster, with the same numbers.

### Checked for other people's computers
- **Installer:** carries Microsoft's C++ runtime (the app could not start on a new PC without it), asks at uninstall whether your
  data should go too, and needs 64-bit Windows 10 or 11.
- **Nothing in the pages comes from other websites any more** (the chart library and the fonts did).
- **A notice before first use,** a privacy page, "Report a problem" and "Look for a new version" in Settings > About.
- **AI intraday picks read the live candles.** With a broker connected they showed the prices of when the app was opened as
  signals. A reading older than ten minutes is no longer a signal.
- **Paper trading:** no false profit when a stock opens past an order's stop; splits and bonuses change the trade instead of closing
  it at a loss; the 15:20 close never uses an old price after the app was closed or the PC slept; a stop "at the cost of the trade"
  covers all of its costs; a full disk leaves no trade on screen that was not saved.
- **Unfinished days:** a daily candle stored before the close is never taken for the closing price, by the evening scan, the swing list,
  the market condition or the signals' record. A missed evening scan is made up for the next morning.
- **The day a split or bonus takes effect,** stored candles are put on the new scale before anything reads them, charts included.
- **Damaged files** are set aside (paper trades come back from the day's copy) instead of stopping the app; a settings file another program
  holds open is never written over with the defaults.
- **A first start without internet** says so and downloads everything as soon as the connection is there; a scan of no stocks is never saved.
  A chart without a connection shows the stored prices and tries again by itself.
- **An end-of-day scan is filed under the day of its candles:** a weekend or morning scan no longer says "26 Dec close", counts the same
  signals again, or keeps that day's own scan from running. An earlier scan shows the levels it had.
- **Orders placed before the open fill at the opening price,** "Today" counts only what today added, and nothing is closed while the market is shut.
- **Forms:** a mistyped stop is said, not dropped; a refused value keeps the box and what you typed; changing the target leaves a trailed stop
  alone; a pasted Chartink clause is read before it is tried or saved; Enter in a search never opens an earlier result; Sell brings the
  sell levels; the ticket shows the plan's own warnings.
- **A plan is never made from a candle the app only partly saw** (opened, or closed and opened again, in the middle of it, before the
  broker's candles are in). A stock that just did not trade for some minutes keeps its candle.
- **The Pine editor asks** before it throws away code that is not saved. Small windows keep room for the lists.
- **Brokers:** a lost connection is retried in half a minute, not an hour; scans no longer wait minutes for the morning download; a login
  works after "too many requests"; Upstox's half-hour and Angel One's hourly limits are kept; FYERS prices start before the open; the opening
  price found before 09:15 is kept; 5paisa
  uses its own limits; a wrong PC clock no longer stops live candles, and you are told about it.
- **Small things:** Health says when Yahoo does not answer; a paper trade follows its stock to a new symbol; an impossible indicator
  length is put right and said.

### Trade plans: the right candle, valid prices and the reward after costs
- **The plan uses the last whole 15-minute candle.** With a broker connected it read only the candles saved when the app
  opened, and it took a candle for finished by the clock alone: after 3:30 PM the levels came from 3:15 to 3:20. It now uses
  the live candles the scan uses, waits until a candle's prices are all in, and shows which candle it is from.
- **Reward to risk after costs** is shown next to 1.5 : 1 and 3 : 1, with a warning when the costs are larger than the edge.
- **A setup that is over says so:** the price is already past the stop, or has already reached target 1. It read "0.06% to go".
- **Prices on the NSE's price steps** (10 paise above ₹1,000, 50 paise above ₹5,000, and so on).
- Signals recorded before this keep the levels they were recorded with.

### Lists that would not open, and Yahoo on a connected broker
- **Every list, colour box and question inside the app opens:** trading system, exit, candle type, an indicator's source and
  line style, the trade plan's side, Market Lab's replay lists, "Delete all drawings?". A browser opens these as windows of
  their own, which a page inside the app cannot do, so clicking did nothing. The pages draw them themselves now.
- **Charts use your broker's candles from the first moment:** the morning's download of 500 stocks used up the broker's
  requests per minute, and a chart opened meanwhile fell back to Yahoo and stayed there. An opened chart now goes first; if it
  still has to start on Yahoo, the label says why and it changes over by itself.
- Daily charts keep the years the broker has when it refuses older ones.

### Full check of the engine, the app and the pages
- **Processor:** Market Lab kept one core fully busy while it was open; it now rests between checks.
- **Nothing you made is lost:** broker keys, scripts, screeners and notes are no longer written over when their file cannot be
  read for a moment; a damaged file is kept as `.damaged`. A note typed just before changing stock stays with its stock, quick
  drawings are kept, and saved notes and drawings are read before anything can replace them. "Save scan settings" no longer
  puts the defaults back.
- **Interrupted downloads:** closing the app in the middle of one can no longer spoil a stock's candles or stop the engine starting.
- **Numbers that change:** paper trailing stops passed by the price between two checks exit at the market price; the signal ledger
  uses the real entry on a gap and waits for finished candles (rows already written stay as they are); suggested plans use
  finished candles; setups leave at 15:15 on every timeframe; a broker's daily candles are no longer counted next to Yahoo's; weeks
  and months start on the right day; an AI intraday trade still running shows as open and is not in the record.
- **Scans:** an end-of-day scan run before the close no longer replaces the evening one, and one screener that cannot run no longer
  stops the others.
- **Charts and lists** show only the answer to the last thing you asked for, never another stock's or timeframe's candles.
- **Buttons:** Swing Lab opened on its own, connector errors, a filter's own timeframe, the AI models list, short tickets, and numbers
  with commas. The Sector Map's search keeps its results open.
- **Top 10** shows at once: the 5-day model's reasons are worked out once in the background and fill in a few seconds later. The
  first list after a start used to wait for them, up to a minute on a busy PC.
- **Alerts** turn "info only" at your own last paper trade time, not always at 15:15.
- **Pine Script:** `time_close` is the end of the candle, `offset` moves plots, shapes and colours, and two `bgcolor()` or
  `barcolor()` calls no longer wipe each other out.
- **Relay:** limits on what it takes in an hour and a day.
- **Alerts:** unticking the last filter in Settings > Notifications means no alerts; before, it ticked them all again.
- **Pine Script:** `var` inside functions, loops that count down, `timeframe.period`, and scripts that could freeze the app.
- **Sharing with the app maker:** nothing is sent before the notice has been read; long queues get through, and one refused script
  no longer holds up the rest.
- **Brokers:** one stock your broker refuses no longer stops the morning candles of all the others; a stock asked for too fast is
  tried again instead of counting as done; "too many requests" from Angel One or FYERS no longer ends today's login; a damaged stock
  list is downloaded again.
- **Index systems:** VWAP pullback, engulfing, hammer and CPR shorts are found by the same rule as longs (their results change);
  signals come from finished candles only.
- **Smart Money** tiles show structure an hour after the open, not from 11:45.
- **Updating or uninstalling** while the app sits in the tray closes it first.
- Company reports work without profit figures and compare the same quarter a year apart; a price recording survives a restart; one
  damaged candle file no longer stops the swing research; background work could be held back until a restart.
- `run.bat`, `run.sh` and `desktop.py` open the page signed in. The engine's log starts again at 5 MB.

### Part 1: processor use (the client's complaint)
- A CPU harness: `python -m ps.perfbench` runs the real engine on a simulated Angel One stream for 520 stocks on a
  shifted clock; `packaging/cpu_ci.ps1` measures the installed app on GitHub's Windows runner (by hand).
- The review's tested patch (redraw on change, a cheap self-healing sweep, settings in memory, cheaper push and
  ranking).
- Candles and live bars close by the exchange's time, so a busy PC gives the same candles later.
- The engine runs below normal priority with one maths thread; normal again only while the live feed lags.
- Market Lab's analytics run only while it is looked at; training and deep backfills wait for 15:35 or an idle PC
  (Train now on the AI panel); end-of-day retries check coverage first and download only what is missing.
- One batch slot with duty cycles and an interactive pause; scans with no new candle carry the last one forward; the
  live day file saves only what changed; the trainer is faster and samples 100,000 rows at most.
- The push channel sends changes once a second; the status arrives on an events channel.
- One visibility state (visible, unfocused, minimised, locked, tray) stops timers, live prices and both web views;
  efficiency mode follows it. Settings > Performance (Light, Balanced, Full) and a watchdog with Undo.
- New installs open on Top 10. Numbers: `docs/perf/baseline.md`, `docs/perf/after.md`.

### Broker logins
- FYERS and IIFL: a box for the redirect address saved in your broker app, sent exactly as it is there. Before, the
  app always sent its own address, and FYERS answered "redirectUrl mismatch" for an app made with another one.
- The login can be finished by pasting the code alone, as FYERS's own page shows it. The address in the instructions
  and in the login stay the same when the engine has to use another port.

### Part 2: logo
- The owner's logo in the exe, window, taskbar, tray, installer, sidebar, start-up, first run, About, PDF and every
  web page's tab; the Android launcher on its own branch.

### Part 3: themes
- Lavender, Light Purple, Emerald Gold and Midnight Purple next to Light and Dark, all WCAG AA (Dark's muted grey
  lifted slightly); a new theme each launch or always one; the web pages and charts follow the app.
- No colour literal outside `theme.dart`, and none outside the web pages' theme blocks (tests).

### Part 4: intraday controls
- Intraday scanning on or off in four places; back on at the next open; scans every 1 to 60 minutes; 1, 3 and
  10-minute timeframes; a per-filter timeframe, marked not comparable with Chartink.

### Part 5: notifications
- One Windows toast per scheduled intraday scan with new hits (Open, Mute for today); a banner on the Intraday
  screen; today's alerts behind the bell; settings for filters, side, families, sound and suspect prices.

### Part 6: daily email
- The end-of-day summary every trading day from the PC or GitHub's servers through the owner's Apps Script relay;
  `engine.py --eod-once`; NSE bhavcopy in the cloud; committed holiday and stock-list fallbacks; the installer
  builds by hand, on tags and on main.

### Parts 7 and 8
- The click-through covers the IIFL card and pastes, tries and saves a screener, then finds it in the next scan.
- Version 0.3.0; the app description corrected (the 0.7% feed figure was one component; Market Lab's pause).

## 0.2.0 (December 2026)

### Part 1: live, per-second broker data
- One feed layer for every broker (`ps/feed/`) with a normalised tick, connection health and callbacks.
- Broker limits in one file with sources and the date checked (`ps/feed/limits.py`); FYERS Standard fills 95 of its 100 (5 indices and 90 stocks).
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

### Review of 0.2.0: faults found and fixed
Two brokers at once
- Every broker keeps its own login. Before, one broker's login wiped another's, so two brokers never streamed together.
- A second broker without a daily login page (Angel One, for example) logs in by itself with its saved keys; a refusal is not retried that day.
- A stock on two brokers counts its volume once. Before, it came out about 2.5 times too high, also in the scans.
- Failover recovers: a second broker that went silent rests (30 s, then longer) and is used again. Before, it was given up for the day.
- The broker in use no longer asks for prices another broker streams, and opening a chart no longer reconnects the second one.
- Two brokers that keep disagreeing mark the stock's signals suspect; the limit (0.5%) is a setting. Only prices from the same moment are compared.
- Health and a banner say which second broker needs today's login or is resting, and why.

Live data
- Updating 520 stocks on screen took 2.8 s a pass on Windows and now takes 6 ms: the settings file was read and decrypted for every stock.
- "Live" in the status bar counts stocks that stream now, not stocks planned to; outside market hours it says so. The indices' places are counted.
- A polled answer no longer makes a dead stream look healthy; a price from an earlier day is "last close"; ages keep counting on quiet stocks.
- 1-minute candles are closed on time (by the exchange's clock) and cleared each day; the chart has no hole after a gap in the stream.
- The request allowance: kept across restarts, right for FYERS Prime, backfill really waits behind prices, the 15:20 close has its reserve, and a spent allowance answers at once instead of holding a screen for up to 10 minutes.
- The AI intraday suggestion reads finished candles only.

Paper trading
- A refused change to a stop or target leaves the trade alone (it used to take effect and could close the trade at a made-up profit); targets are checked too; a stop may move past the entry to lock in a profit.
- No fills while the market is shut, on yesterday's price, or from a stream that has ended.
- An intraday trade left open because the app was closed at 15:20 is closed at that day's 15:20 price; a waiting intraday order lapses at the cutoff (15:15).

Safety and the rest
- The paper-only guard also refuses run-together names (PlaceOrderRequest, PositionBook, getRMS, fundlimit), order-update sockets and encoded paths.
- The tray waits until the evening's results are recorded and models trained; the window no longer opens on an unplugged screen.
- The chart's crosshair readout follows the live candle, is readable in the dark theme, and the window asks for each price once.
- The live-feed soak runs on Windows.

### Market condition
- One line over the Top 10, Intraday and End of day: Nifty's trend and India VIX at the last close, from daily candles the app now keeps fresh.
- Half the suggested quantity for a buy while Nifty is in a downtrend, and for a short while VIX is high; a setting turns it off. The scans and the Top 10's order do not change.
- The rules come from four years of the end-of-day filters' own signals (`docs/reports/market_check.md`). The signal ledger notes the condition with every new signal.
- Tests no longer ask NSE for its holiday list: they passed at the weekend and failed on weekdays.

### Look and charts
- Light is the default for the whole app, the charts and Market Lab; Settings, Appearance switches to dark at once. A chart remembers the look picked inside it.
- Charts open clean: Order block, Fair value gaps, Structure, Liquidity and VWAP are off until you switch them on, and what you switch on stays on for every stock. The strip of today's events follows the same choice.
- "ƒ Pine" is a menu with every indicator you saved, a tick for each, and "Add new". Any number can be on at once, the same ones on every stock, also after a restart; the limit of 30 saved indicators is gone.
- Indicators drawn under the price (an RSI, a MACD) each get their own panel and scale instead of sharing one, in the PDF too.
- "Export PDF" is at the top of the chart window as well as under your notes.

### The stock chart on KLineChart
- The stock window's chart is now KLineChart 10.1.1 (Apache-2.0), bundled with the app, so it opens without loading a chart library from the internet. Market Lab's own pages keep Lightweight Charts.
- Drawing tools: trend line, ray, extended, horizontal and vertical lines, parallel channel, rectangle, Fibonacci levels, risk and reward (entry, stop, target with percentages and the ratio), brush and text; magnet, hide, delete. Kept per stock.
- 15 built-in indicators with their own settings, next to the Pine menu: moving averages, Bollinger, Supertrend, SAR, volume, RSI, MACD, Stochastic, ADX, ATR, CCI, Williams %R, rate of change, OBV. On for every stock once switched on.
- Their values are the scans' own: MACD's histogram is not doubled (the library's is), and ATR, Supertrend and Stochastic use the scans' formulas.
- Candles, hollow candles, bars or a line; Indian number grouping and dates on the axes.

### Part 5: docs
- App description updated to 0.2.0 (`docs/APP_DESCRIPTION.md`), performance and soak reports, this changelog.
