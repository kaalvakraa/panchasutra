# Does the market's condition matter for the end-of-day signals?

Measured on 21 December 2026, before the market condition check (`ps/marketcheck.py`) was built.

**What was done.** The 15 end-of-day filters that have a direction and read daily candles only (#1, #2, #3, #7 to #10,
#13, #14, #17 to #21, #28) were run on every day of the stored daily history: 463 stocks, October 2022 to December 2026,
1,030 trading days, 121,562 signals. Each signal's own plan (entry, stop loss, target 1) was played out by the signal
ledger's rules: it starts only if the price reaches the entry within 5 days, the stop counts first when one candle
touches both, gaps exit at the open, and it closes after 5 days. Charges and slippage were taken as 0.25% of the
position for a buy (delivery) and 0.10% for a short (futures). R is the result in units of the plan's risk.

The conditions were fixed first: Nifty's trend (20-day and 50-day averages), Nifty below its 200-day average, and India
VIX in the top fifth of its past year. Differences are between days, so a day with many signals counts once.

| Condition | Side | Average in it | Otherwise | Difference by day | t | First half | Second half |
|---|---|---|---|---|---|---|---|
| Nifty in a downtrend | buys | -0.128R | -0.085R | -0.053R | -1.5 | -0.074R | -0.001R |
| Nifty in a downtrend | shorts | -0.049R | -0.112R | +0.007R | +0.2 | +0.001R | -0.026R |
| Nifty below its 200-day average | buys | -0.119R | -0.086R | -0.057R | -1.7 | -0.026R | +0.003R |
| VIX high | buys | -0.002R | -0.117R | +0.081R | +2.1 | -0.004R | +0.165R |
| VIX high | shorts | -0.193R | -0.069R | -0.124R | -3.3 | -0.022R | -0.219R |

The 210 most-traded stocks alone give the same picture (buys in a downtrend -0.039R, t -0.9; shorts with VIX high
-0.135R, t -3.2). For shorts the result is similar with VIX cut-offs from the 60th to the 90th percentile.

**What was built from it**

- Shorts get half the quantity while VIX is high: the clearest result, though most of it comes from the second half.
- Buys get half the quantity while Nifty is in a downtrend: weak evidence, kept as caution.
- Buys are **not** cut while VIX is high. The first idea was to cut them; the data says the opposite.
- The scans, the hits and the Top 10's order do not change. The ledger keeps full-size plans and notes the condition.

**What it does not do.** No condition made either side clearly profitable. Over the 95,109 plans
that started, the average was -0.09R after charges and -0.03R before them (buys 0.00R, shorts -0.05R), with 42% winners.
With one plan for every filter (stop within 0.5 to 1.5 ATR, target 1.5 times the risk, 5 days) only filter #21 did not
lose after charges, and it only broke even (0.00R).

**Limits.** The stock list is today's, so companies that dropped out are missing and results look a little too good.
Prices are Yahoo's. Charges are an estimate, not the ledger's exact table. The two GFS filters (weekly and monthly
candles) and all intraday filters were left out: there is too little stored 5-minute history.
