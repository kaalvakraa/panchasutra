# Panchasutra: the 28 Panchasutra screeners as a desktop scanner

A Windows app for studying NSE stocks and practising with pretend money.

> **Not advice.** Panchasutra never places real orders. Its buy, sell, stop and target prices come from fixed rules and
> computer models; they are not recommendations, and Panchasutra is not a SEBI-registered investment adviser or research
> analyst. The rules have **not been shown to make money**: in our tests the end-of-day plans lost a little on average after
> charges, the intraday model had no edge, and most of the few intraday setups recorded so far hit their stop.

**Start here:** [install](#install-on-windows) · [is the download safe?](#check-the-download) · [connect a broker](#how-to-connect-in-four-steps)
(optional: without one, prices can be about 15 minutes late) · [what leaves your computer](PRIVACY.md) ·
[report a problem](https://github.com/kaalvakraa/panchasutra/issues) (never post broker keys or login codes)

Panchasutra checks NSE stocks against the 28 "panchasutra" screeners from Chartink, on your own computer:

- **Intraday scan every 5 minutes** (09:20 to 15:30 IST) for the 15-minute and 1-hour filters. With your broker
  connected it builds the candles from your broker's live prices; without one it uses Yahoo's free, delayed
  5-minute candles for F&O stocks. A 15-minute or hourly filter looks only at candles that have closed (plus a
  short wait, 20 seconds by default), so a signal cannot appear and then vanish; hits on stocks whose candles were
  built from sampled prices are checked against the broker's own 5-minute candles before they are shown, and each
  hit says how its candles were checked (streamed, checked, delayed or sampled). An "early" setting also looks at
  the forming candle and marks those hits "forming".
- **End-of-day scan** after the close (16:15 IST by default) for the daily filters, listing the stocks each filter
  found. Its daily prices come from NSE's own data server when you add it under **Connectors**, and from Yahoo otherwise.
  It waits until 98% of the stocks have today's closing price, and past prices are adjusted for splits and bonuses so
  a filter does not see a false crash. Renamed or missing symbols are matched by ISIN and listed under **Health**.
- **Top 10 score**: every stock is scored by how many filter **families** agree (seven families such as DMI trend,
  RSI momentum and breakouts; a family counts once however many of its filters hit). Long and short are scored
  apart and a stock with both is shown as a **conflict**, never netted. Each of the top 10 shows how it can actually
  be traded (cash long, intraday short, futures short or watch only) with liquidity and event warnings, the exact
  conditions and values that matched, and the filters it was one condition short of. Each one is also explained
  with **SHAP** values from a model trained on your own price history, labelled "explains, does not predict" with
  its tested edge (see "Explanations" below). No AI service or API key is used.
- **Signal ledger**: every signal is logged whether or not you trade it, and its outcome is worked out from the
  stored prices, so each filter shows its real record (see "Signal ledger" below).
- **Stock window:** click any stock the screeners found (or one of the Top 10) to open its chart, as in Market Lab:
  every timeframe from 1 minute to 1 month (or one you type, such as 7m, 3h or 2D), the smart-money layers, the trade systems, an **AI intraday**
  suggestion, your own **Pine Script** indicators and trade setups, your trade plan and notes with **Export PDF**, and the research
  note (see "The stock window" below).
- **Your own screeners:** build one with rows, or paste a Chartink scan clause, try it on today's prices, and save
  it to run with the 28 (see "Your own screeners" below).
- **Live prices every second** from any connected broker, spread across all of them by a stream pool, each price
  tagged live, polled, delayed, last close or stale (see "Your broker" below). IIFL Capital is supported too.
- **Paper trading only.** Nothing in this app places, changes or cancels real orders; a guard refuses every broker
  order, position and funds address.

The full description of version 0.3.0 is in [docs/APP_DESCRIPTION.md](docs/APP_DESCRIPTION.md), and what changed in
[CHANGELOG.md](CHANGELOG.md).

Every scan is kept in a local SQLite file (`data/ps/panchasutra.db`), so any result can be looked at again.

### Check the download
The installer is not signed, so Windows shows "Windows protected your PC". Download it only from this repository. First
compare the checksum: in PowerShell run `Get-FileHash .\Panchasutra-Setup-<version>.exe -Algorithm SHA256` and compare with
the `.sha256` file (capital or small letters do not matter). If it is the same, click **More info**, then **Run anyway**. If it
differs, delete the file. If Smart App Control is on in Windows 11, it may block the app with no way to continue; do not switch
it off just for this app.

### Install on Windows
You need 64-bit Windows 10 or 11. Download `Panchasutra-Setup-<version>.exe` from the repository's **Releases** page (or from
the **Windows installer** workflow run's artifacts under **Actions**) and run it. It installs for your user only (no admin
rights) and keeps its data in `%LOCALAPPDATA%\Panchasutra\data`. The first start downloads about five years of daily and six
months of hourly history, which takes a while; the screen shows the progress.

The app does not update itself: install a newer version over the old one, and your data is kept. Uninstalling asks whether to
delete your data as well. To remove only broker keys, use **Delete my keys** in the broker's panel, and delete the API app on
your broker's website.

### Publish a release (for the maintainer)
Merge to `main`, wait for its checks, then `git tag v0.3.1` and `git push origin v0.3.1` (use a number above 0.3.0: test builds
are 0.3.0.N). The workflow builds, installs, updates and clicks through the app, then makes a **draft** release. Read it and
press Publish.

### Run from source
```
pip install -r requirements.txt
python engine.py                         # the scanner on its own (no window), at http://127.0.0.1:8810
python app.py                            # or the full Market Lab server; open http://localhost:8810/panchasutra.html
python -m pytest -q tests                # all tests (about 1,000, a few minutes; none touch the network)
```

### Tests
- **Unit:** the filter engine and every one of the 28 filters, indicators (RSI, DMI/ADX, Ichimoku, VWAP, Wilder
  smoothing), score and top 10, SHAP explanations, NSE and broker candles, the connector module.
- **Edge cases** (`tests/test_reliability.py`): market holidays and weekends, NSE unreachable, early morning before
  the first candle, new listings with short history, closing prices not out yet, a failed end-of-day run, and a
  full simulated trading day of the scheduler (75 intraday scans from 09:20 to 15:30, one end-of-day scan).
- **Integration** (`tests/test_http.py`): the real server on a free port, every Market Lab page, every API route,
  bad input, blocked cross-site requests, and stored bars to scan to score over HTTP.
- **Market replay** (`python -m ps.replay`): plays a recorded trading day (turn on Settings > "Record today's prices
  for replay"; files go to `data/ps/ticks/`) or a made-up one (`--synthetic 25 --faults`) through the live-candle
  code and checks every 5-minute candle and every intraday scan against the same day computed offline.
- **Full-day soak test** (`python -m ps.soak --stocks 120`): 09:15 to 15:30 at high speed with scans saved and the
  screens' API asked at every mark; fails if memory, threads, open files or scan time keep growing.
- **Look-ahead check** (`tests/test_lookahead.py`): no indicator, filter or SHAP feature uses a later bar, and the
  SHAP model is trained on older dates and tested on newer ones with no overlap.
- **Fault injection** (`tests/test_faults.py`): a stream that stops mid-session, repeated and late prices, an
  expired broker login, NSE down or giving odd answers, and a restart mid-day.
- **Chartink match** (`python -m ps.chartink_match --days 25`, also the "Chartink match" workflow): each filter's
  stock list against Chartink's own results for today and past days; it also reads Chartink exports you save
  (`--csv folder`, files named `<filter id>_<YYYY-MM-DD>.csv`).
- **Self-healing benchmark** (`python -m ps.healbench --stocks 40`): one made-up day scanned twice with the same
  faults (bad prints, stocks that stop updating, a silent stream, a source that drifts 4% away), once with healing
  off and once on, and both compared with the clean day; fails if healing gives more false signals than no healing.
- **Stock window, Pine Script, your screeners, the AI** (`tests/test_pine.py`, `tests/test_userfilters.py`,
  `tests/test_notes_ai_charts.py`): Pine indicators against the scans' own numbers, Chartink clauses read into
  rows, crosses and "or" groups, every chart timeframe, the PDF, and the AI trained and tested on days it never saw.
- **Live feed** (`tests/test_feed.py`, `tests/test_iifl.py`, `python -m ps.feed.soak --symbols 520`): the stream pool,
  request budgets, candles from ticks, freshness tags, failover, the push channel, IIFL's login and MQTT decoder on
  recorded data, and a full simulated session at 520 stocks.
- **Paper only and offline:** a test fails if any broker order, position or funds address or topic is reachable, and
  the whole run fails if any test tries to reach the network.
- **App:** `flutter analyze` and `flutter test` in `flutter_app/`; `flutter test integration_test -d windows`
  clicks through every section against a running engine.
- **Windows:** the installer workflow builds the setup, then on Windows Server 2022 and 2025 does a clean install,
  first start, an update from an older version (settings kept) and an uninstall; and opens every Market Lab page
  in Microsoft Edge, failing on script or server errors, and uses the stock window there: every timeframe, a Pine
  indicator saved and drawn, a trade plan with notes, Export PDF and the AI choice.

### Self-healing (data only)
Panchasutra repairs its data, never its own code. With "Self-healing" on in the app's Health section (the default):
- **Bad prices:** a price that jumps more than 8% from the last one is held until the next price confirms it (a real
  move) or not (dropped).
- **Silent or stuck feeds:** no prices from the broker for a minute means its stream is restarted with the same
  login and Yahoo's 5-minute candles are used until it has been steady for two minutes; a single stock that stops
  updating while the rest move is refilled from Yahoo.
- **Gaps:** missing minutes are filled from Yahoo's candles, and the live and Yahoo prices are compared every minute;
  more than 1.5% apart marks the stock as in doubt for an hour. At end of day, NSE's close is checked against the
  last 5-minute close.
- **Signals on doubtful prices** carry a "suspect prices" mark, or are held back if you turn on "Hold back signals".
- **Model drift:** after each end-of-day run the SHAP model's inputs are compared with what it was trained on; if
  they have moved (PSI over 0.25) or its accuracy on recent days has dropped, it is retrained and the Health section
  says which inputs now matter more or less.
Every event shows in the app's Health section with its time, the stock or source, what went wrong and what was done,
and is kept in `data/ps/health/<day>.jsonl`.

### The app (Flutter) and the scanner engine
The Windows app is a native Flutter app (`flutter_app/`). It starts the scanner, `engine.py`
(`engine\panchasutra-engine.exe` in the installed app), as a separate background program and reads the results
from it, so the window stays smooth while a scan or a history download runs. The engine closes when the app
closes. The **Market Lab** section shows every original Market Lab page (dashboard, Smart Money, Sector Map, Swing
Lab, live prices and broker setup) with all their features, through Microsoft Edge WebView2, and the engine runs Market Lab's
background work as before (`python engine.py --scanner-only` leaves it out). Start-up, price downloads, NSE prices,
scans and model training show a progress bar with a percentage at the bottom of the window.

To run the app from source: install Flutter, start `python engine.py`, then in `flutter_app/` run
`flutter run -d windows` (it finds the engine on port 8810; or set `PANCHASUTRA_REPO` to this folder and it
starts `engine.py` itself).

### Speed and smoothness
At full size, 520 stocks: intraday scan 3.7 s, end-of-day scan 4.4 s on GitHub's runner; a simulated full session
of live prices for 520 stocks (22 million ticks) uses 0.7% of one processor and 234 MB, with a tick reaching the app
in 0.15 s (p50). Details: [performance at 520 stocks](docs/reports/performance_520.md) and
[live feed soak](docs/reports/feed_soak.md). The earlier figures below are for 300 stocks.

Measured with `python -m ps.speedbench --stocks 300` (300 made-up stocks, same machine), before and after the
December polish:

| | Before | After |
|---|---|---|
| Intraday scan | 9.6 s | 2.5 s |
| End-of-day scan | 6.2 s | 3.1 s |
| Top 10 answer | 24 ms | 7 ms |
| 28 filters answer sent | 15.3 KB | 2.5 KB (gzip) |
| Smart Money page sent | 106 KB | 33 KB (gzip) |
| Connections for 300 asks | 300 | 1 (kept open) |

What changed: indicators are computed with numpy, stored price tables stay in memory once read, the engine keeps
connections open and gzips its answers and pages, Yahoo downloads reuse one connection per thread with gzip and
run 6 at a time, and one shared pause handles Yahoo's "too many requests". In the app, long lists are built
lazily (only the rows on screen), big answers are decoded off the main thread, the window redraws only when the
engine's status really changed, hidden sections stop animating, and Market Lab is suspended while another
section is open (its pages also skip their timers while hidden, and catch up when shown).
CI runs the same speed test on the code before and after, and a profile-mode frame-timing test on Windows
(`flutter_app/perf/`) on both the old and new app.

### The look
A light and a dark theme (light by default), each one set of colours, spacing and corner sizes (`flutter_app/lib/theme.dart`); all text meets
WCAG AA contrast. Top 10 shows all ten stocks at once with the chosen one's details beside them (arrow keys move
through the list); the scan lists have column labels, a stock search, a "hide filters with no hits" switch and
summary figures; Ctrl+1 to Ctrl+9 switch sections. Every Market Lab page keeps its layout and features and gets a
shared finishing layer (`web/polish.css`, `web/polish.js`). Pictures: `docs/design/`.

### Trade plans and paper trading
Every stock in Top 10, Intraday and End of day carries a **trade plan** worked out by the engine:

| | Buy setup | Sell setup |
|---|---|---|
| Entry | one tick above the bar's high (or close, if higher) | one tick below the bar's low (or close, if lower) |
| Stop loss | the bar's low, kept between 0.5 and 1.5 ATR (14) from the entry | the bar's high, same limits |
| Target 1 / Target 2 | 1.5 and 3 times the risk | the same, downwards |
| Quantity | risk 1% of the pretend capital (₹1,00,000 by default), never more than the capital | the same |

Intraday plans use 15-minute bars built from the stored 5-minute bars; end-of-day plans use daily bars. Prices
sit on NSE's tick (₹0.01 under ₹250, ₹0.05 above). The setup side follows the filter (or, in Top 10, whether
more bullish or bearish filters matched). These are rules, not advice.

**Paper trading** (its own section, and a **Paper trade** button on every stock) places pretend trades at real
prices; nothing is ever sent to the broker. The ticket opens with the engine's entry, stop, target and quantity,
or you type your own. A trade can fill at once at the market price, or wait for its entry price. While the
market is open the engine checks every second: waiting orders fill when the price reaches them (a buy above
fills at that price or worse), stops and targets close trades, and intraday trades are closed at 15:20. The
section searches any NSE stock by symbol or name and shows open trades, waiting orders, finished trades, today's
profit or loss, booked profit, money invested, free capital and win rate. Capital and risk per trade can be
changed; trades are kept in `data/ps/paper.db` (SQLite; an older `paper.json` is moved in on first start).

Fills are meant not to flatter the results:
- **Between checks:** the engine remembers the price range since its last look (and the day's high and low after a
  restart only when they are from today), so a target or stop touched between two checks still counts.
- **Stop first:** when one range touches both the stop and the target, the stop counts, because the order is unknown.
- **Opening gaps:** a trade whose stop the price opened past exits at the open, not at the stop; a waiting order
  the price opened past fills at the open.
- **Charges:** brokerage, STT, exchange, SEBI, stamp duty and GST from `ps/costs.json` (a discount broker's
  published schedule, dated; edit the file if your broker charges differently). Open trades show what you would
  keep if you closed now.
- **Slippage:** market orders, stop entries and stop exits fill a little worse: 0.03% for liquid stocks, 0.10% and
  0.25% for thin ones (by 20-day average turnover). Targets and limit orders fill at their price.
- **Journal:** every order, fill, exit and change is also written to an events table that the database itself
  refuses to change or delete. A backup is made each day (the last 14 kept in `data/ps/backups`), and **Export**
  saves every trade as a spreadsheet (CSV).
Both charges and slippage can be switched off under **Capital and risk**.

### Signal ledger
Every signal the scans find goes into `data/ps/ledger.db`, traded or not, once per filter, stock and day, and is
never changed afterwards (the database refuses it). Each row keeps the first-seen time, the candle's close time,
the filter and a fingerprint of its rules (an edited filter starts a new record), the stock's ISIN where known, the
direction, the price, the suggested plan and how the candles were checked.

After each end-of-day scan the engine works out the outcomes the stored prices now settle:
- **The plan:** played out on the bars after the signal. It starts only if the price reaches the entry; the stop
  counts first when one bar touches both; a gap past the stop exits at the open; intraday plans close at 15:20,
  end-of-day plans after 5 trading days. The result is in **R** (units of the plan's risk) after charges.
- **1, 3 and 5 days:** the move from the signal's price to the close 1, 3 and 5 trading days later, in the signal's
  direction, with the best and worst move on the way (before charges).

The **28 filters** section shows each filter's line, for example "42 signals, 31 played out, 55% won, average
+0.21R after charges", marked "too few to judge" under 30. The ledger also works out the family weights the score
formula could use, shrunk toward "no edge" until a family has enough resolved signals, but the score keeps equal
weights: the numbers are shown, not acted on.

Prices and P&L on screen update **every second**. Each price says where it comes from: **live** (the broker's
stream), **polled** (asked from the broker each round), **delayed** (Yahoo, about 15 minutes late, used when no
broker is connected) or **last close**. FYERS' free plan streams about 100 stocks: the stocks with open paper
trades get those places first, the rest are polled.

### The stock window
Click a stock's name in **Intraday** or **End of day**, or **Chart** in the **Top 10**, and its chart opens over
the app: Market Lab's own window (`web/stock.html`, the same page in a browser).
- **Timeframes:** 1m, 3m, 5m, 15m, 30m, 1H, 2H, 4H, D, W and M on every Market Lab chart. 3-minute candles are
  built from 1-minute ones and 2H and 4H from hourly ones, each starting at 09:15 IST (09:15, 11:15, 13:15, 15:15
  for 2H; 09:15 and 13:15 for 4H).
- **Layers:** Order block, Fair value gaps, Structure, Liquidity, VWAP and Trades, as before, plus a **ƒ button for
  each of your Pine Script indicators** and **＋ Pine** to write one (right-click a ƒ button to edit it).
- **Trade systems:** the swing system and its variants, and **◆ AI intraday · 5-minute** (below).
- **My trade plan & notes:** side, buy, sell (target) and stop loss, drawn on the chart as your own lines (or copied
  from the system shown with "Use the system's levels"), and your commentary. They are saved as you type
  (`data/ps/notes.json`) and come back next time.
- **Export PDF:** the chart with its indicators and your buy, target and stop lines, your three prices with the
  risk and reward, and your commentary, nothing else, saved to Documents/Panchasutra and opened. The pages are
  drawn by the window itself, so any language your computer shows (Hindi, the rupee sign) comes out as you typed
  it; the text in the PDF is part of the page picture.

### Nifty index on Intraday and End of day
Both screens have a list of 75 of NSE's indices beside Run now. Choosing one runs the screeners on its stocks (its own scan and
history); **All stocks** is the usual scan, which the Top 10, alerts and the evening email keep reading.

### Pine Script indicators
The app runs many **Pine Script version 5** scripts (Pine Script and TradingView are trademarks of TradingView, Inc.; this app is independent of them). They are run by the engine's own
interpreter (`ps/pine.py`, written for this app; no TradingView code or service is used), bar by bar as Pine does:
`indicator()`, `input.*`, `var`, `if` / `switch` / `for` / `while`, your own functions, types, methods and enums, arrays, maps and
matrices, history `x[1]`, `plot`, `plotshape`, `plotchar`, `hline`, `fill`, `bgcolor`, `barcolor`, the drawings `line`, `label`, `box`,
`table`, `linefill` and `polyline`, `request.security` (higher timeframes, and other stocks whose prices are stored), `str.*`, and `ta.sma ema rma wma vwma hma rsi atr stdev highest lowest change roc
crossover crossunder rising falling barssince valuewhen cum macd bb stoch cci mfi vwap supertrend dmi pivothigh
pivotlow linreg correlation`, `math.*`, `nz`, `na`, `color.new` and `color.rgb`. RSI, EMA, MACD, ADX/DI and VWAP give
the same numbers as the scans (tested). Not yet supported, each named with its line when used: imported libraries,
`request.*` other than `request.security`, and candles smaller than the chart's. A script that
loops too long is stopped with a message. Scripts are kept in `data/ps/pine.json`.

### Your own trade setups
A Pine Script that starts with `strategy()` is a trade setup. **＋ Add custom trade (Pine Script)** is in the trade list
above every chart and on Swing Lab. Orders follow Pine: `strategy.entry`, `order`, `exit` (stop, limit, loss, profit and the
trail settings), `close`, `close_all`, `cancel`, filled at the next candle's open or at their stop or limit price, one
position at a time. The app adds Indian rules: charges on every trade, no delivery shorts, and for intraday charts nothing
new after 15:00 and everything closed by 15:15. A saved setup draws its trades on the chart, can use the smart trailing stop,
and is tested on every stock in the background after each close, with the latest 30% of the period shown apart
(`ps/pinestrat.py`, `ps/setups.py`). Setups never place an order.

### Indicators
**Indicators** above the chart has about 30 studies. Each one has a settings box like TradingView's: **Inputs** (lengths, and
the source: open, high, low, close, hl2, hlc3, ohlc4, hlcc4), **Style** (each line's colour, opacity, thickness, dash and
drawing type, level values, fills, precision, labels on the price scale) and **Visibility** (which timeframes). Open it with
the gear beside the name or a double click on the line. Settings can be saved as the default for new ones. Your own scripts
get the same box, made from their `input.*` calls.

### Smart trailing stop
One rule everywhere (`lab/trail.py`): Swing Lab, the intraday lab, the AI intraday trades, your own setups and every paper trade
(on by default; Settings, the ticket and an open trade can switch it off). At a gain of 1.5 times
the risk the stop moves to break-even after costs, then follows the best price 4, 3 and 2.5 ATR behind as the gain grows. It never moves back, and each
candle is checked against the stop set before it. In tests on 166 stocks it gave a better average than a fixed target up to
mid 2025 and no better after it: it protects gains, it does not create them.

### AI models
**AI models** in the side bar shows two lists, each under its record on days the model never saw.

**Intraday.** Two gradient-boosted tree models (the app's own), one for longs and one for shorts, read the latest closed
5-minute candle of the F&O stocks and estimate the chance that a trade entered at the next candle's open, with a stop 3 ATR
away and a target 4.5 ATR away, ends in profit after intraday charges by the 15:15 square-off.
- **Inputs:** the Alpha158 recipe of Microsoft's open-source **Qlib** (MIT licence): candle shape, returns over
  1 to 12 candles, the close's place in its range, volatility, volume against its average, price against its
  averages; plus what matters intraday in India: time of day, the opening range (09:15 to 09:30), yesterday's
  high and low, the morning gap and the session VWAP.
- **Labels:** each candle's trade played out (stop, target or 15:15, whichever first; the stop counts first when one
  candle reaches both), after charges from `ps/costs.json`. Nothing new after 14:30; shorts are intraday (MIS) only.
- **Its record:** trained on the first 70% of the trading days in your stored 5-minute candles and tested on the last 30%.
  In our own test (60 days, 150 stocks, December 2026) it had **no edge**: AUC 0.49, about -0.14R a trade after charges. The
  app then labels it **Practice only**. It retrains once a week after the close, and the label changes only if its picks
  make money after charges on at least 20 unseen days.

**Next 5 days** (`ps/forecast.py`). Ranks every stock by its chance to be among the best over five trading days.
- **Inputs:** 37 numbers a stock from up to five years of daily candles: returns and their rank among all stocks, 12-month
  momentum, distance from averages and the 52-week high and low, volatility, volume, RSI and the state of the whole market.
- **Its record, walk forward:** for each of the last five blocks of about seven months it trains only on earlier days, then
  picks ten stocks a day. In our test (755 days, November 2023 to December 2026) the picks made 0.55% per five days against
  0.18% for the average stock, 0.33% after delivery charges, with 49% of them gaining and every block ahead of the average.
  That is a **small** edge with a certainty (t) of 2.1. The list holds today's index members, so its plain return is a little
  flattering; the comparison with the average stock is fair. It retrains weekly and does not change the Top 10.

No pretrained model is used, and both are for paper trades only.

### Your changes, and a backup on GitHub
Every version of each indicator, trade setup and screener you save or delete is kept in `data/ps/my_changes.jsonl`. **Settings >
My indicators and strategies** lists them and opens any version.

**Your own backup (optional).** You can also back them up to **your own private GitHub repository**: one commit for each change,
with the script and a readable `CHANGELOG.md`. It is off until you give a repository and a fine-grained token for it; the token
is kept with Windows Data Protection, and a public repository is refused.

**Backup to the app maker (release builds).** A build the maker configures with a relay also sends the scripts you make to the
maker's own private repository, so your work is kept and can be improved. The app tells you this once, before anything is
sent, and shows it in Settings. Only the scripts travel — never your prices, trades, notes, capital, broker details or who you are. The maker's
GitHub token is never in the app: it lives only on the relay the maker runs (`tools/strategy-relay/`), which the app reaches
with an address and key injected at build time, never committed to this repository. A build with no relay does not share.

### Your own screeners
**The Check Post > Add screener** builds one the Chartink way:
- **Rows:** timeframe (5, 15 or 30 minutes, 1 hour, daily, weekly, monthly), which candle (latest or up to 10
  back), a price or an indicator with your own settings (SMA, EMA, WMA of any price; RSI, MACD line, signal and
  histogram, ADX, +DI, -DI, Supertrend, Bollinger bands, ATR, CCI, MFI, Williams %R, Stochastic %K and %D, rate of
  change, highest high, lowest low, average volume, OBV, change %), a comparison (greater, less, at least, at most,
  equals, **crossed above**, **crossed below**), then a number or another indicator (with a multiplier). Rows marked
  "one of" need only one of them to hold (Chartink's "or").
- **Paste from Chartink:** a scan clause such as `( {cash} ( latest close > latest sma( latest close , 200 ) and
  latest rsi( 14 ) crossed above 60 ) )` is read into the same rows; `{cash}` means every NSE share (about 2,500), other
  segments F&O. What the rows cannot hold (maths between indicators, Ichimoku, Parabolic SAR, several "or" groups, counting,
  any time frame from 1 minute to a year) is kept as written and worked out from the candles: over 200 indicator names,
  and company figures (market cap, PE, EPS, sales, profit and their growth, from NSE). The prices of stocks outside the
  Nifty 500 and F&O are downloaded when a screener needs them. What NSE gives no dependable figure for (ROE, debt, book
  value, dividend, promoter holding) is named, never dropped or guessed.
- **Try it now** runs it on the latest prices and lists the stocks it finds (each opens its chart); **Save** adds
  it to the scans: intraday if it has a 5-minute to 1-hour condition, end of day otherwise. It stays out of the
  Top 10 score unless you switch "Count it in the Top 10 score" on. Kept in `data/ps/my_screeners.json`.

### Scrolling
Every list has one scrollbar you can drag, the mouse wheel and touchpad glide instead of jumping, and the keys
work without clicking the list first: Page Up / Page Down, the arrow keys, Home and End scroll the list under
the mouse (or the main list on screen).

### Connectors (NSE's data servers)
The **Connectors** section lists data servers that speak MCP (the Model Context Protocol). Add one by name and
address, press **Test**, and the app shows what it offers; **Try** runs one of its tools with inputs you type.
NSE's two servers are suggested:

| Name | Address | What it gives |
|---|---|---|
| nse-bhavcopy | `https://mcp.nseindia.in/bhavcopy/cm/mcp` | End-of-day prices for listed equities |
| cm-market | `https://mcp.nseindia.in/cmmkt/mcp` | Quotes delayed 1 to 3 minutes, index history, movers, corporate actions |

Once an NSE connector is tested, the end-of-day refresh asks it for each stock's last 40 days of daily prices (one
request per stock, once a day, with a pause between requests). The tool is found by its name and inputs; you can
pick another with **Use for daily prices**. Any stock it misses comes from Yahoo, and the reason shows under
Connectors. NSE's prices are not adjusted for splits and bonus issues, so an overnight jump that matches a usual
ratio (2:1, 5:1, 10:1, 1:1 bonus ...) rescales the earlier days. 5-minute intraday candles still come from your
broker, or from Yahoo without one. NSE says this data is for information and learning, not for real-time trading
or commercial products. Servers that need a sign-in are not supported yet. The code is in `ps/mcp.py`,
`ps/connectors.py` and `ps/nse.py`.

### Explanations (SHAP)
The 28 filters are fixed rules, so the app explains each pick with a model: gradient-boosted trees, trained on
this computer from your downloaded price history. For the end-of-day score it is the 5-day model above (until that
is trained, a smaller one); for the intraday score, the chance of a higher close one hour later (hourly bars). Its
inputs are the indicators the filters check (RSI, ADX and DMI, MACD, the EMAs, the Ichimoku cloud, volume, the
bar's range and recent change). Each top 10 stock then gets exact SHAP values: which indicators pushed its
chance above or below the average stock's, and by how many percentage points. The model is retrained every week
after the end-of-day scan and tested on the most recent 15% of dates it did not train on; that test score (AUC,
0.5 is a coin toss) is shown with every explanation. The ranking itself is still the number of filters matched.
The code is in `ps/xai.py` and needs no extra library.

### Your broker: live stream, polling and history
With a broker connected, prices come from that broker; Yahoo is used only where the broker cannot help, and the
screen says so. Each stock in the results carries a **live stream** or **polled** tag.

| Broker | Live stream (the app fills 95% of a cap) | History download (past days, and today's earlier candles) | Run with a real account |
|---|---|---|---|
| Angel One | Up to 1,000 stocks a session | 1, 5, 60-minute and daily | Stream, in Market Lab only |
| Zerodha | 3 connections × 3,000 (paid Kite Connect plan) | 1, 5, 60-minute and daily (same plan) | Not yet |
| Upstox | 2 connections, 5,000 keys in last-price mode | 1, 5, 60-minute and daily | Not yet |
| Dhan | 5 × 5,000 (paid Data API plan); not tick-by-tick | 1, 5, 60-minute and daily (same plan) | Not yet |
| FYERS | 100 stocks on the free plan (the app uses 95), 5,000 on Prime; the rest polled inside the request budget | 1, 5, 60-minute and daily | Yes, on the free plan |
| IIFL Capital | Yes, over MQTT (needs a static IP registered with IIFL) | 1, 5, 60-minute and daily | Not yet |
| Kotak Neo | 200 per request; total not published, so 200 | None in Kotak's API | Not yet |
| 5paisa, mStock | Caps not published, so 500 | 1, 5, 60-minute and daily | Not yet |
| Shoonya, Flattrade | Caps not published, so 500 | 1, 5 and 60-minute | Not yet |
| Groww | None (the feed's protocol is not published): polled | 1, 5, 60-minute and daily | Not yet |
| Paytm Money | None: polled | None | Not yet |

Only FYERS has run on a real account in Panchasutra (Angel One's stream did in Market Lab). Each untested capability carries an
"untested" badge in the app. Every limit, with its source and the date it was checked, is in `ps/feed/limits.py`.

**Which stocks stream.** The stream pool spreads stocks across every connected broker: first stocks with open
paper trades or waiting orders, then the open stock window, the Top 10, today's intraday hits, the rows on screen,
then the rest. With room to spare, the first three stream on two brokers at once, so a silent connection (5 seconds
without a message) hands over at once. A stock moves at most once every 30 seconds. Stocks that don't fit are polled
within each broker's request budget (planned at 80% of its limits; FYERS's free plan at 4 a second, 40 a minute and
4,500 a day), and the status bar says how many are live and how many polled. Every price carries a tag: live,
polled (with its age), delayed (Yahoo), last close or stale. The FYERS stream follows the message layout of
FYERS's own Python SDK (fyers-apiv3, MIT license); the IIFL stream uses the app's own MQTT client.

### How the filters were turned into code
The 28 definitions are in `ps/filters/panchasutra_filters.json`, one rule per Chartink condition, and
`ps/indicators.py` computes the indicators the way Chartink does (Wilder RSI and ADX/DMI, MACD 12/26/9, Ichimoku
9/26/52 with the cloud shifted 26 bars, session VWAP intraday). Three filters have notes in the app: #15 and #16
compare a 15-minute bar's volume with the daily 20-day average as written on Chartink (an optional setting fixes
that), and #22 is a price list rather than a signal, so it is not counted in the score.

---

# Market Lab: an NSE market dashboard you run on your own computer

A free, open-source dashboard for the Indian stock market. It runs on **your** computer, fetches **public**
data, and does every calculation locally. Nobody sends you tips:
you look at the market and decide for yourself.

> **Educational software, not investment advice.** The authors are not SEBI-registered investment advisers or
> research analysts. Patterns, backtests and research notes are produced by fixed rules from public data and may be
> wrong or delayed. Backtests are not promises: past results do not predict future returns. You are responsible for
> every trade you take.

![Smart Money: every F&O stock's move since the open, the strongest and weakest stocks, sectors and live tiles](docs/smart-money.jpg)

<table><tr>
<td width="50%"><img src="docs/stock-chart.jpg" alt="Stock chart with order blocks, fair value gaps, structure and liquidity"><br><sub><b>Charts:</b> order blocks, fair-value gaps, structure and liquidity, with the swing rules' past trades one click away</sub></td>
<td width="50%"><img src="docs/research-note.jpg" alt="Plain-language company note: business, results, valuation"><br><sub><b>Research note:</b> what the company does in plain words, quarterly results and valuation from NSE filings</sub></td>
</tr><tr>
<td width="50%"><img src="docs/sector-map.jpg" alt="Sector Map: which sectors are beating Nifty today"><br><sub><b>Sector Map:</b> which sectors are beating Nifty, and the stocks inside them</sub></td>
<td width="50%"><img src="docs/replay.jpg" alt="Smart Money Replay of a past session"><br><sub><b>Replay:</b> play any saved day again, minute by minute</sub></td>
</tr></table>

## What's new (December 2026)
- **12 brokers instead of one.** Connect Angel One, Zerodha, Upstox, Dhan, Groww, FYERS, Kotak Neo, 5paisa, mStock, Shoonya, Flattrade or Paytm Money. Each has its own step-by-step guide inside the app.
- **New look.** Black glass theme with glow (a light theme is one click away), and Smart Money now fills any screen size.
- **Better research notes.** Readable in dark mode, and the Wikipedia summary is shown only when the page really belongs to that company.

⭐ **If this helps you, please star the repo.** It helps other traders find it.

## Quick start (no coding needed)

**You do not need Claude or any AI subscription.** No paid account of any kind. This is ordinary free software that runs on your own computer.

**What you need**
- Any Windows, Mac or Linux computer with an internet connection
- **Python** (free) from [python.org/downloads](https://www.python.org/downloads/)
  - On Windows, tick **"Add python.exe to PATH"** at the bottom of the installer
- About **1 GB** of free disk space, and **10-20 minutes** for the first setup

**Windows**
1. Click the green **Code** button at the top of this page, then **Download ZIP**
2. Right-click the ZIP file and choose **Extract All**
3. Open the **extracted** folder (not the ZIP itself) and double-click **`install.bat`**. The first run takes 10-20 minutes; keep the window open
   - If a blue **"Windows protected your PC"** box appears, click **More info**, then **Run anyway**. It shows for any script downloaded from the internet
   - If it says Python was not found, install Python from python.org with **"Add python.exe to PATH"** ticked, then run `install.bat` again
4. When it finishes, double-click **`run.bat`**. The dashboard opens in your browser at **http://localhost:8810**

**Mac**
1. Click **Code**, then **Download ZIP**, then double-click the ZIP to unpack it
2. Open **Terminal** (press Cmd+Space, type "Terminal") and run:
   ```bash
   cd ~/Downloads/market-lab-main
   bash install.sh
   ```
3. After that, start it any time with:
   ```bash
   cd ~/Downloads/market-lab-main && bash run.sh
   ```

The dashboard keeps running while the window (or Terminal) stays open, and prices update on their own.
To refresh the history and re-run the backtest, run `install.bat` (Windows) or `bash install.sh` (Mac) again.

## Live prices: free, or your own broker's API

At the very top of the dashboard you choose where prices come from: **Free data** (delayed) or **Your own broker API** (live). Free data needs no account and is the default. Once your broker is connected, the choice disappears and the top bar only shows that you are live.

![The Live prices bar at the top of the dashboard: Free data or Your own broker API](docs/live-prices-bar.jpg)

### How to connect, in four steps

![Connecting a broker: open the panel, choose the broker, follow its steps, paste the keys](docs/connect-your-broker.gif)

1. Start Market Lab and click **Your own broker API** at the top.
2. Choose your broker on the left. You see its cost, its speed and what to keep ready.
3. Follow the numbered steps. Where a broker asks for a redirect URL, press **Copy** and paste it exactly.
4. Paste your keys in the boxes and press **Test & save** (or **Save & log in**). Prices switch to your broker.

<table><tr>
<td width="50%"><img src="docs/broker-panel.jpg" alt="The broker panel with the guide for one broker"></td>
<td width="50%"><img src="docs/broker-form.jpg" alt="The boxes where the keys are pasted"></td>
</tr></table>

### The brokers

| Broker | API cost | Price speed | Login | Tested with a real account |
|---|---|---|---|---|
| **Angel One** | Free | Every tick, live | Automatic | In Market Lab only |
| **Zerodha** | ₹500 a month (Kite Connect plan; the free Personal plan has no market data) | Every tick, live | Once a day, on the broker’s own page | Not yet |
| **Upstox** | Free | About every 2 seconds | Automatic | Not yet |
| **Dhan** | ₹499 a month (Data APIs plan; the trading API alone has no prices) | Every tick, live | Automatic | Not yet |
| **Groww** | ₹499 a month + tax | About every 3 to 5 seconds | Automatic | Not yet |
| **FYERS** | Free (Prime is faster) | About once a minute on the free plan, every second or two on Prime | Once a day, on the broker’s own page | Yes (free plan) |
| **Kotak Neo** | Free | About every 8 to 12 seconds | Automatic | Not yet |
| **5paisa** | Free | Live, pushed by the broker | Automatic | Not yet |
| **mStock (Mirae Asset)** | Free | Every tick, live | Automatic | Not yet |
| **Shoonya (Finvasia)** | Free | Every tick, live | Once a day, on the broker’s own page | Not yet |
| **Flattrade** | Free | Every tick, live | Once a day, on the broker’s own page | Not yet |
| **Paytm Money** | See Paytm Money's current plan | About every 3 to 5 seconds | Once a day, on the broker’s own page | Not yet |
| **IIFL Capital** | Free Markets API (needs a static IP registered with IIFL) | Every tick, live | Once a day, on the broker’s own page | Not yet |

Costs were checked in December 2026; brokers change them, so look at your broker's page before you pay for anything.

**About "Tested":** only FYERS (free plan) has run on a real account in Panchasutra: login, live stream and past candles. Angel One's stream ran on one in an earlier version of this code. The other connections are built from each broker's official documentation and checked with recorded or made-up data: expect problems. If yours works, or does not, please [tell us](https://github.com/kaalvakraa/panchasutra/issues) with the message shown in the app. **Never paste your keys or login codes there.**

**Brokers that ask for a login every day:** Zerodha, FYERS, Shoonya, Flattrade and Paytm Money end the session each day; that is their rule. Press the blue **Log in** button at the top, log in on the broker's own page, and you come back to Market Lab. If the browser does not come back by itself, copy the address it shows and paste it in the box in the panel.

### Step by step for every broker
The same guides are inside the app. Click your broker to open it.

<details>
<summary><b>Angel One</b></summary>

**Keep ready:** Your Angel One client code; Your 4-digit MPIN; Your phone, for one OTP

1. **Open SmartAPI.** Go to [smartapi.angelone.in](https://smartapi.angelone.in/) and log in with your Angel One client code. The first time it asks you to sign up once.
2. **Create an app.** Open **My Apps** → **Create an App**. Choose **Market Feeds API**, type any name, put `https://127.0.0.1` as the redirect URL and save.
3. **Copy the API key.** The new app shows an **API key**. Copy it: it goes in the first box in the app.
4. **Switch on TOTP.** Open [smartapi.angelone.in/enable-totp](https://smartapi.angelone.in/enable-totp), enter client code, MPIN and the OTP. Copy the **text key shown under the QR code**: that is your TOTP secret.
5. **Paste and test.** Paste the values in the boxes in the app and press **Test & save**. They are saved only if a test login works.

**What goes in which box**

| Box | Where it comes from |
|---|---|
| API key | From My Apps on smartapi.angelone.in |
| Client code | Your Angel One login ID |
| MPIN | The 4-digit PIN you log in with |
| TOTP secret | The text key under the QR code, not the 6-digit code |

[Angel One API documentation](https://smartapi.angelone.in/docs)

</details>

<details>
<summary><b>Zerodha</b></summary>

**Keep ready:** Your Zerodha client ID; A Kite Connect subscription (₹500 a month); Your Kite password and app code, for the daily login

1. **Make a developer account.** Go to [developers.kite.trade/signup](https://developers.kite.trade/signup) and sign up. This is separate from your Zerodha trading login.
2. **Choose the right plan.** Take the paid **Connect** plan (₹500 a month). The free **Personal** plan does not include live prices, so it will not work here. Zerodha gives the fee back as credits to people who trade actively.
3. **Create an app.** Press **Create new app**. Type any name and your Zerodha client ID. As **Redirect URL** paste exactly: `http://127.0.0.1:8810/broker/zerodha/callback`
4. **Copy the two keys.** Open the app and copy the **API key** and the **API secret**.
5. **Paste, save, log in.** Paste the two values in the app and press **Save & log in**. Zerodha's own login page opens; log in there. You come back to Market Lab and the prices start. Zerodha asks for this login **once every day**: just press the blue **Log in** button at the top.

**What goes in which box**

| Box | Where it comes from |
|---|---|
| API key | From My Apps on developers.kite.trade |
| API secret | Press Show API secret on the same page |

[Zerodha API documentation](https://kite.trade/docs/connect/v3/)

</details>

<details>
<summary><b>Upstox</b></summary>

**Keep ready:** Your Upstox login

1. **Open Developer Apps.** Go to [account.upstox.com/developer/apps](https://account.upstox.com/developer/apps) and log in to Upstox.
2. **Open the Analytics tab.** At the top of that page choose **Analytics**. You do not need to create an app.
3. **Generate the token.** Press **Generate Token** and confirm. This token is **read-only**: it can see prices but can never place an order. It is free and works for **one year**.
4. **Copy it.** Copy the whole token. It is long, so use the copy button.
5. **Paste and test.** Paste the values in the boxes in the app and press **Test & save**. They are saved only if a test login works.

**What goes in which box**

| Box | Where it comes from |
|---|---|
| Analytics Token | From the Analytics tab of Developer Apps |

[Upstox API documentation](https://upstox.com/developer/api-documentation/analytics-token)

</details>

<details>
<summary><b>Dhan</b></summary>

**Keep ready:** Your Dhan client ID; Your Dhan PIN; The Data APIs subscription (₹499 a month)

1. **Open Dhan on the web.** Log in at [web.dhan.co](https://web.dhan.co/). Click your **Profile** and open **Trading & Data APIs**.
2. **Subscribe to Data APIs.** On that page switch on the **Data APIs** plan (₹499 a month). Without it Dhan logs you in but sends no prices.
3. **Set up TOTP.** Press **Setup TOTP** and confirm with the OTP. Dhan shows a QR code and a **text code**. Copy the text code: that is your TOTP secret.
4. **Finish TOTP.** Add the same code to an authenticator app (Google Authenticator works) and type the first 6 digits back in Dhan to confirm.
5. **Paste and test.** Paste the values in the boxes in the app and press **Test & save**. They are saved only if a test login works.

**What goes in which box**

| Box | Where it comes from |
|---|---|
| Client ID | The number in your Dhan profile |
| PIN | The PIN you log in to Dhan with |
| TOTP secret | The text code shown while setting up TOTP |

[Dhan API documentation](https://docs.dhanhq.co/api/v2/live-market-feed)

</details>

<details>
<summary><b>Groww</b></summary>

**Keep ready:** Your Groww login; A Groww Trading API subscription (₹499 a month + tax)

1. **Subscribe to the API.** Open [groww.in/trade-api](https://groww.in/trade-api), log in and take the Trading API subscription (₹499 a month + tax).
2. **Open the API keys page.** Go to [groww.in/trade-api/api-keys](https://groww.in/trade-api/api-keys). In the app you reach it through Profile → Settings → **Trading APIs**.
3. **Generate a TOTP token.** Press the small arrow beside **Generate API key** and choose **Generate TOTP token**. Type any name and press Continue.
4. **Copy both values.** Copy the **TOTP token** and the **Secret**. With this pair Market Lab can log in by itself every day.
5. **Paste and test.** Paste the values in the boxes in the app and press **Test & save**. They are saved only if a test login works.

**What goes in which box**

| Box | Where it comes from |
|---|---|
| TOTP token | From Generate TOTP token on Groww's API keys page |
| TOTP secret | Shown with the token, next to the QR code |

[Groww API documentation](https://groww.in/trade-api/docs)

</details>

<details>
<summary><b>FYERS</b></summary>

**Keep ready:** Your FYERS client ID; Your FYERS PIN and TOTP, for the daily login

1. **Open the API dashboard.** Go to [myapi.fyers.in/dashboard](https://myapi.fyers.in/dashboard) and log in to FYERS.
2. **Create a non-trading app.** Press **Create non-trading app**. That is the data-only kind: it cannot place orders and needs no static IP.
3. **Fill in the form.** Type any name. As **Redirect URL** paste exactly: `http://127.0.0.1:8810/broker/fyers/callback` Accept the terms and press **Create**. Using an app you already have? Copy the Redirect URL saved in it into the redirect address box below: FYERS says **redirectUrl mismatch** when the two differ.
4. **Copy the two keys.** Copy the **App ID** (it ends in `-100` or similar) and the **App Secret**.
5. **Paste, save, log in.** Paste the two values in the app and press **Save & log in**. FYERS's own login page opens; log in there. You come back to Market Lab and the prices start. FYERS asks for this login **once every day**: just press the blue **Log in** button at the top.

**What goes in which box**

| Box | Where it comes from |
|---|---|
| App ID | Looks like XXXXXXXXXX-100 |
| App secret | Shown once, when the app is created |

[FYERS API documentation](https://fyers.in/api-docs/v3/)

</details>

<details>
<summary><b>Kotak Neo</b></summary>

**Keep ready:** Your registered mobile number; Your client code (UCC); Your 6-digit MPIN

1. **Open Trade API.** Log in at [neo.kotaksecurities.com](https://neo.kotaksecurities.com/) or open the Kotak Neo app. Go to **More** → **Trade API**.
2. **Create an application.** Press **Create application**, type any name, and copy the **token** it shows (letters and numbers with dashes).
3. **Register TOTP.** On the same page press **TOTP Registration** and verify with mobile number, OTP and client code. When the QR code appears, also copy its **text key** (in most authenticator apps: “enter key manually”). Then confirm with the 6 digits.
4. **Find your client code.** Open your **Profile** in Neo. The 5-character client code there is your UCC.
5. **Paste and test.** Paste the values in the boxes in the app and press **Test & save**. They are saved only if a test login works.

**What goes in which box**

| Box | Where it comes from |
|---|---|
| API access token | From Trade API > Create application |
| Mobile number | 10 digits, the one registered with Kotak |
| Client code (UCC) | In your Neo profile, for example AB123 |
| MPIN | The 6-digit PIN of the Neo app |
| TOTP secret | The text key behind the QR code |

[Kotak Neo API documentation](https://www.kotakneo.com/platform/kotak-neo-trade-api/)

</details>

<details>
<summary><b>5paisa</b></summary>

**Keep ready:** Your 5paisa client code; Your 5paisa PIN; An authenticator app

1. **Open the API page.** Log in at [login.5paisa.com](https://login.5paisa.com/). Click your name (top right) → **Xstream API** → **Get API Keys**.
2. **Copy the three keys.** Copy **User Key**, **User ID** and **Encryption Key**. The page shows a few more; you only need these three.
3. **Switch on TOTP.** In your 5paisa profile open the security settings and switch on **TOTP**. When the QR code appears, copy its **text key**, then confirm with the 6 digits from your authenticator app.
4. **Find your client code.** Click your name again: the number shown there is your client code.
5. **Paste and test.** Paste the values in the boxes in the app and press **Test & save**. They are saved only if a test login works.

**What goes in which box**

| Box | Where it comes from |
|---|---|
| User key | From Xstream API > Get API keys |
| User ID | On the same page |
| Encryption key | On the same page |
| Client code | The number in your 5paisa profile |
| PIN | The PIN you log in to 5paisa with |
| TOTP secret | The text key shown while switching on TOTP |

[5paisa API documentation](https://xstream.5paisa.com/dev-docs/)

</details>

<details>
<summary><b>mStock (Mirae Asset)</b></summary>

**Keep ready:** Your mStock client code; Your mStock password

1. **Open Trading APIs.** Go to [mstock.com/trading-api](https://www.mstock.com/trading-api) and log in. Open the menu (top left) → **Products** → **Trading APIs**.
2. **Generate an API key.** Press **Generate New API Key** and choose **Type B**. This matters: a Type A key does not work here. Copy the key.
3. **Generate TOTP.** On the same page press **Generate TOTP** and copy the **text key** shown with the QR code.
4. **Paste and test.** Paste the values in the boxes in the app and press **Test & save**. They are saved only if a test login works.

**What goes in which box**

| Box | Where it comes from |
|---|---|
| API key (Type B) | From Products > Trading APIs |
| Client code | Your mStock login ID |
| Password | Your mStock login password |
| TOTP secret | From Generate TOTP on the same page |

[mStock (Mirae Asset) API documentation](https://tradingapi.mstock.com/)

</details>

<details>
<summary><b>Shoonya (Finvasia)</b></summary>

**Keep ready:** Your Shoonya user ID; Your Shoonya password and OTP, for the daily login

1. **Open Shoonya on the web.** Log in at [trade.shoonya.com](https://trade.shoonya.com/).
2. **Open API Key.** Click your profile (top right) and choose **API Key**.
3. **Set the redirect URL.** As redirect URL paste exactly: `http://127.0.0.1:8810/broker/shoonya/callback` If the page insists on https, use `https://127.0.0.1` and follow the note under the form in the app after you log in.
4. **Copy the keys.** Copy the **Client ID** and the **Secret code**.
5. **Paste, save, log in.** Paste the two values in the app and press **Save & log in**. Shoonya's own login page opens; log in there. You come back to Market Lab and the prices start. Shoonya asks for this login **once every day**: just press the blue **Log in** button at the top.

**What goes in which box**

| Box | Where it comes from |
|---|---|
| User ID | Your Shoonya login ID |
| Client ID | From API Key in your profile menu |
| Secret code | On the same page |

[Shoonya (Finvasia) API documentation](https://www.shoonya.com/api-documentation)

</details>

<details>
<summary><b>Flattrade</b></summary>

**Keep ready:** Your Flattrade client ID; Your Flattrade password and TOTP, for the daily login; Your internet IP address (Flattrade asks for it)

1. **Open Wall.** Log in at [wall.flattrade.in](https://wall.flattrade.in/). In the top menu choose **Pi** → **API (v2)**.
2. **Create a new API key.** Press **Create new API key**. Flattrade asks for your IP address: search “what is my IP” and type the number you see. As **Redirect URL** paste exactly: `http://127.0.0.1:8810/broker/flattrade/callback`
3. **Wait for approval.** The key first shows **Pending**. Come back when it says approved.
4. **Copy the keys.** Press the eye icon and copy the **API key** and the **API secret**.
5. **Paste, save, log in.** Paste the two values in the app and press **Save & log in**. Flattrade's own login page opens; log in there. You come back to Market Lab and the prices start. Flattrade asks for this login **once every day**: just press the blue **Log in** button at the top.

**What goes in which box**

| Box | Where it comes from |
|---|---|
| Client ID | Your Flattrade login ID, for example FT012345 |
| API key | From Pi > API on Wall |
| API secret | Press the eye icon next to the key |

[Flattrade API documentation](https://pi.flattrade.in/docs)

</details>

<details>
<summary><b>Paytm Money</b></summary>

**Keep ready:** Your Paytm Money login, for the daily login

1. **Open the developer site.** Go to [developer.paytmmoney.com](https://developer.paytmmoney.com/) and log in with your Paytm Money account.
2. **Create an app.** Press **Create New App**. Choose **Trading API** and also **Live Broadcast API**.
3. **Fill in the form.** Type any name. As **Redirect URL** paste exactly: `http://127.0.0.1:8810/broker/paytm/callback` Leave the postback URL empty.
4. **Copy the two keys.** When the app says **Active**, open **My Apps** and copy the **API key** and **API secret**.
5. **Paste, save, log in.** Paste the two values in the app and press **Save & log in**. Paytm Money's own login page opens; log in there. You come back to Market Lab and the prices start. Paytm Money asks for this login **once every day**: just press the blue **Log in** button at the top.

**What goes in which box**

| Box | Where it comes from |
|---|---|
| API key | From My Apps on developer.paytmmoney.com |
| API secret | On the same page |

[Paytm Money API documentation](https://developer.paytmmoney.com/docs/)

</details>

### Are my keys safe?
- They are stored only on your computer, in `data/settings.json`. The page never shows them again.
- On Windows the secret fields (API secret, PIN, TOTP key, saved login sessions) are encrypted with Windows' own
  data protection (DPAPI) for your Windows account, so the file is unreadable on another computer or account.
  Keys saved by an older version are encrypted the first time the new version starts. If a value can no longer be
  read (for example after moving to a new computer), the app asks you to enter that broker's keys again. On other
  systems the file is readable only by your user.
- The engine answers only this computer, and only callers that carry the key it makes at each start (it writes the
  key to `data/engine.json`, readable only by you, for the app). Another program or web page cannot read your
  scans, paper trades or broker status. Only one engine runs at a time.
- They are sent to one place: your own broker. There is no Market Lab server.
- The `data` folder is listed in `.gitignore`, so Git leaves it out if you publish your copy. If you share the folder or a ZIP of it yourself, **delete `data/settings.json` first** (and `data/secrets.json` if you used an older version).
- Market Lab only reads prices. It contains no code that places orders.
- You can remove a broker's keys, or go back to free data, from the same panel at any time.

## What's inside
- **Smart Money:** every F&O stock's move since the open, the waterfall of strongest and weakest stocks, sector chips,
  live tiles, and smart-money structure (break of structure, order blocks, fair-value gaps, liquidity sweeps).
- **Smart Money Replay:** pick any saved day and replay the tape minute by minute (Play, speed 1-8x, time slider).
  The 5-minute history grows every evening while the dashboard runs.
- **Sector Map:** which sectors are beating Nifty today, this week and this month; drill into a sector and its stocks.
- **Charts:** 1-minute to daily candles with the smart-money layers. Stock charts open on the daily view;
  press **Show swing trades & risk:reward** to see the swing rules' past signals with their stop and target boxes.
- **Research note under every stock chart:** what the company does in plain words, results for the last quarters
  (from NSE filings), valuation against its sector, peers, which parts of the economy move it, and a strengths /
  weaknesses list built from the numbers.
- **Swing Lab:** a backtest of 23 swing strategies on 5 years of daily data **that you run yourself**, a radar of
  stocks whose pattern is forming, and what kind of stocks the rules worked best in, on your data.

![Swing Lab: backtest results and the radar of forming patterns](docs/swing-lab.jpg)

## Install (once)
You need **Python 3.10 or newer** ([python.org/downloads](https://www.python.org/downloads/); on Windows tick
"Add Python to PATH").

**Mac / Linux**
```bash
git clone https://github.com/kaalvakraa/panchasutra.git   # or: Code > Download ZIP
cd market-lab
bash install.sh
```

**Windows:** download the repository as ZIP (green *Code* button, *Download ZIP*), unzip it, and double-click
`install.bat`.

The installer creates a private Python environment inside the folder, installs four libraries (numpy, pandas,
tzdata, websocket-client), downloads about 5 years of daily prices for ~520 NSE stocks and indices, and runs the
backtest. It takes 10-20 minutes the first time.

## Run
- Mac / Linux: `bash run.sh`
- Windows: double-click `run.bat`

Then open **http://localhost:8810** (it opens by itself). Keep the window running while you use it.
Refresh the data and backtest any time with `.venv/bin/python -m lab.setup` (Windows: `.venv\Scripts\python -m lab.setup`).

## Data sources
NSE's public website (index members, quotes, company filings), NSE's MCP data servers when you add them (end-of-day prices), Yahoo Finance (price history), Google News RSS
(headlines) and Wikipedia (company summaries), each fetched politely from your own computer for your own use. Optional: market data from your own broker, with **your own** keys (see Live prices above). The public NSE instrument list comes from Upstox's or Zerodha's published file. Check each source's terms before using the data for anything else.

## Updating from an older version
1. Close the running Market Lab window, then download the new ZIP and extract it.
2. Copy your old `data` folder into the new folder. This keeps your history, backtest and saved keys; Angel One keys from the older version keep working.
3. Run `install.bat` (Windows) or `bash install.sh` (Mac) once, then start it as usual.

## License
MIT. See [LICENSE](LICENSE).
