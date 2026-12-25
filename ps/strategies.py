"""The app's own trade strategies written out in Pine Script, so they can be changed: their numbers in the settings box,
their rules in the editor. Editing one saves your version beside it; the original (lab/swing.py, lab/strategies.py) stays
as it is, and is what the Lab's research and buy list are made from.

An unchanged copy gives the original's signals: tests/test_strategies_editable.py runs both on the same candles. Two things differ
by design: a trade that has run its longest time is sold at the next day's open (the original takes the last close), and
an index strategy holds one trade at a time (the original follows a long and a short side by side)."""
import textwrap

# --------------------------------------------------------------------------------------------- daily, for stocks
LONG_AVG = 'slowLen = input.int(200, "Long average, days", minval=2, maxval=400)\n'
TREND_IN = ('needTrend = input.bool(true, "Only in an uptrend")\n'
            'fastLen = input.int(20, "Uptrend: short average (EMA), days", minval=2, maxval=400)\n'
            'midLen  = input.int(50, "Uptrend: middle average, days", minval=2, maxval=400)\n'
            'slowLen = input.int(200, "Uptrend: long average, days", minval=2, maxval=400)\n')
TREND = ('fastAvg = ta.ema(close, fastLen)\n'
         'midAvg  = ta.sma(close, midLen)\n'
         'slowAvg = ta.sma(close, slowLen)\n'
         'trendUp = not needTrend or (close > slowAvg and midAvg > slowAvg and fastAvg > midAvg)\n')


def _stop(x, what="Stop: ATRs below the close"):
    return f'stopAtr = input.float({x}, "{what}", minval=0, maxval=20, step=0.1)\n'


def _under(x, what):
    return _stop(x, f"Stop: ATRs below {what}")


BREAK_IN = 'len = input.int({n}, "Breakout: highest price of how many days", minval=2, maxval=400)\n'

# name: (what it does, its settings, its rule: `buy` and `stopAt`, {"target", "trail", "days"} when not the usual exit)
SWING = {
    "20-day breakout": ("Buys a close above the highest price of the last 20 days, in an uptrend.",
        BREAK_IN.format(n=20) + _stop(2) + TREND_IN,
        TREND + "buy    = close > ta.highest(high, len)[1] and trendUp\nstopAt = close - stopAtr * atr"),
    "55-day breakout (Turtle)": ("Buys a close above the highest price of the last 55 days, in an uptrend.",
        BREAK_IN.format(n=55) + _stop(2.5) + TREND_IN,
        TREND + "buy    = close > ta.highest(high, len)[1] and trendUp\nstopAt = close - stopAtr * atr"),
    "52-week high + volume": ("Buys a new 52-week high on heavy volume.",
        BREAK_IN.format(n=252) + 'volTimes = input.float(1.5, "Volume, times its average", minval=0, maxval=20, step=0.1)\n'
        'volLen = input.int(50, "Volume average, days", minval=2, maxval=400)\n' + _stop(2.5),
        "usual  = ta.sma(volume, volLen)[1]\nbuy    = close > ta.highest(high, len)[1] and volume > volTimes * usual\nstopAt = close - stopAtr * atr"),
    "Pullback to 20 EMA": ("Buys an up day that dipped to the 20-day EMA and closed above it, in an uptrend.",
        'len = input.int(20, "Pullback to the EMA of how many days", minval=2, maxval=400)\n' + _under(0.5, "the low of the last two days") + TREND_IN,
        TREND + "line   = ta.ema(close, len)\nbuy    = low <= line and close > line and close > open and trendUp\nstopAt = ta.lowest(low, 2) - stopAtr * atr"),
    "Pullback to 50 SMA": ("Buys an up day that dipped to within 1% of the 50-day average and closed above it, with the long trend up.",
        'len = input.int(50, "Pullback to the average of how many days", minval=2, maxval=400)\nnearPct = input.float(1, "How near the low must come, %", minval=0, maxval=20, step=0.1)\n'
        + LONG_AVG + _under(0.5, "the day's low"),
        "line    = ta.sma(close, len)\nslowAvg = ta.sma(close, slowLen)\nbuy     = low <= line * (1 + nearPct / 100) and close > line and close > open and close > slowAvg and line > slowAvg\nstopAt  = low - stopAtr * atr"),
    "RSI(2) dip": ("Buys a sharp dip (2-day RSI under 10) in a stock above its 200-day average.",
        'rsiLen = input.int(2, "RSI length, days", minval=1, maxval=100)\nrsiLow = input.float(10, "Buy when the RSI is under", minval=0, maxval=100)\n' + LONG_AVG + _stop(2.5),
        "strength = ta.rsi(close, rsiLen)\nslowAvg  = ta.sma(close, slowLen)\nbuy      = strength < rsiLow and close > slowAvg\nstopAt   = close - stopAtr * atr"),
    "3 down days in uptrend": ("Buys after three lower closes in a row, in an uptrend.",
        'downDays = input.int(3, "Lower closes in a row", minval=1, maxval=10)\n' + _stop(2.5) + TREND_IN,
        TREND + "var int lower = 0\nlower := close < close[1] ? lower + 1 : 0\nbuy    = lower >= downDays and trendUp\nstopAt = close - stopAtr * atr"),
    "Close under lower Bollinger": ("Buys a close under the lower Bollinger band in a stock above its 200-day average.",
        'len = input.int(20, "Bollinger length, days", minval=2, maxval=400)\nmult = input.float(2, "Bollinger width, deviations", minval=0.1, maxval=10, step=0.1)\n' + LONG_AVG + _stop(2.5),
        "lowerBand = ta.sma(close, len) - mult * ta.stdev(close, len, false)\nslowAvg   = ta.sma(close, slowLen)\nbuy       = close < lowerBand and close > slowAvg\nstopAt    = close - stopAtr * atr"),
    "Volatility squeeze break": ("Buys a close above the upper Bollinger band the day after the bands were near their narrowest of 120 days.",
        'len = input.int(20, "Bollinger length, days", minval=2, maxval=400)\nmult = input.float(2, "Bollinger width, deviations", minval=0.1, maxval=10, step=0.1)\n'
        'squeezeLen = input.int(120, "Narrowest of how many days", minval=2, maxval=400)\nroomPct = input.float(10, "Counts as narrow up to this % above the narrowest", minval=0, maxval=200)\n'
        + LONG_AVG + _under(0.5, "the middle band"),
        "middle  = ta.sma(close, len)\nwidth   = mult * ta.stdev(close, len, false)\nband    = 2 * width / middle\nnarrow  = band <= ta.lowest(band, squeezeLen) * (1 + roomPct / 100)\nslowAvg = ta.sma(close, slowLen)\n"
        "buy     = narrow[1] and close > middle + width and close > slowAvg\nstopAt  = middle - stopAtr * atr"),
    "NR7 breakout": ("Buys a close above the high of the narrowest day of seven, in an uptrend.",
        'len = input.int(7, "Narrowest day of how many", minval=2, maxval=60)\n' + _under(0.3, "the narrow day's low") + TREND_IN,
        TREND + "dayRange = high - low\nnarrow   = dayRange <= ta.lowest(dayRange, len)\nbuy      = narrow[1] and close > high[1] and trendUp\nstopAt   = low[1] - stopAtr * atr"),
    "Inside-day breakout": ("Buys a close above the high of the day before an inside day, in an uptrend.",
        _under(0.3, "the inside day's low") + TREND_IN,
        TREND + "inside = high < high[1] and low > low[1]\nbuy    = inside[1] and close > high[2] and trendUp\nstopAt = low[1] - stopAtr * atr"),
    "Bull flag": ("Buys a close above a tight 5-day flag that follows a rise of over 12% in 10 days.",
        'flagLen = input.int(5, "Flag, days", minval=2, maxval=60)\npoleLen = input.int(10, "Rise before it, days", minval=2, maxval=120)\n'
        'polePct = input.float(12, "Rise of at least, %", minval=0, maxval=200)\nflagAtr = input.float(2, "Flag no taller than, ATRs", minval=0.1, maxval=20, step=0.1)\n'
        'avgLen = input.int(50, "Only above the average of how many days", minval=2, maxval=400)\n' + _under(0.3, "the flag"),
        "pole     = (close[flagLen] / close[flagLen + poleLen] - 1) * 100\nflagHigh = ta.highest(high, flagLen)[1]\nflagLow  = ta.lowest(low, flagLen)[1]\n"
        "buy      = pole > polePct and flagHigh - flagLow < flagAtr * atr and close > flagHigh and close > ta.sma(close, avgLen)\nstopAt   = flagLow - stopAtr * atr"),
    "EMA20/SMA50 cross": ("Buys when the 20-day EMA crosses above the 50-day average, in a stock above its 200-day average.",
        'fastLen = input.int(20, "Short average (EMA), days", minval=2, maxval=400)\nmidLen = input.int(50, "Middle average, days", minval=2, maxval=400)\n' + LONG_AVG + _stop(2.5),
        "cross   = ta.crossover(ta.ema(close, fastLen), ta.sma(close, midLen))\nslowAvg = ta.sma(close, slowLen)\nbuy     = cross and close > slowAvg\nstopAt  = close - stopAtr * atr"),
    "Golden cross": ("Buys when the 50-day average crosses above the 200-day average.",
        'midLen = input.int(50, "Middle average, days", minval=2, maxval=400)\n' + LONG_AVG + _stop(3),
        "buy    = ta.crossover(ta.sma(close, midLen), ta.sma(close, slowLen))\nstopAt = close - stopAtr * atr"),
    "MACD cross > 0": ("Buys when the MACD crosses above its signal line while above zero, in an uptrend.",
        'macdFast = input.int(12, "MACD fast, days", minval=1, maxval=200)\nmacdSlow = input.int(26, "MACD slow, days", minval=2, maxval=400)\nmacdSig = input.int(9, "MACD signal, days", minval=1, maxval=100)\n' + _stop(2.5) + TREND_IN,
        TREND + "[macdLine, signalLine, hist] = ta.macd(close, macdFast, macdSlow, macdSig)\nbuy    = ta.crossover(macdLine, signalLine) and macdLine > 0 and trendUp\nstopAt = close - stopAtr * atr"),
    "Supertrend flip": ("Buys when the Supertrend turns up in a stock above its 200-day average; the stop is the Supertrend line.",
        'factor = input.float(3, "Supertrend factor", minval=0.1, maxval=20, step=0.1)\nstLen = input.int(10, "Supertrend ATR length, days", minval=1, maxval=200)\n' + LONG_AVG,
        "[line, dir] = ta.supertrend(factor, stLen)\nslowAvg = ta.sma(close, slowLen)\nbuy     = dir < 0 and dir[1] > 0 and close > slowAvg\nstopAt  = line"),
    "ADX trend dip-buy": ("In a strong trend (ADX over 25), buys a close back above the 10-day EMA.",
        'adxLen = input.int(14, "ADX length, days", minval=2, maxval=100)\nadxMin = input.float(25, "ADX of at least", minval=0, maxval=100)\n'
        'emaLen = input.int(10, "Back above the EMA of how many days", minval=2, maxval=200)\nlowLen = input.int(10, "Stop: the low of how many days", minval=1, maxval=100)\n' + _under(0.3, "that low") + TREND_IN,
        TREND + "[plusDI, minusDI, adx] = ta.dmi(adxLen, adxLen)\nline   = ta.ema(close, emaLen)\nback   = close > line and close[1] <= line[1]\nbuy    = adx > adxMin and plusDI > minusDI and back and trendUp\nstopAt = ta.lowest(low, lowLen) - stopAtr * atr"),
    "Bullish engulfing @EMA": ("Buys a bullish engulfing candle near the 20-day EMA, in an uptrend.",
        'len = input.int(20, "Near the EMA of how many days", minval=2, maxval=400)\nnearPct = input.float(1, "How near the low must come, %", minval=0, maxval=20, step=0.1)\n' + _under(0.3, "the low of the last two days") + TREND_IN,
        TREND + "engulf = close > open and close[1] < open[1] and close >= open[1] and open <= close[1]\nbuy    = engulf and low <= ta.ema(close, len) * (1 + nearPct / 100) and trendUp\nstopAt = ta.lowest(low, 2) - stopAtr * atr"),
    "Hammer @MA": ("Buys a hammer candle at the 20-day EMA or the 50-day average, in an uptrend.",
        'tail = input.float(2, "Lower wick, times the body", minval=0, maxval=20, step=0.1)\ntopPart = input.float(0.3, "Upper wick no more than this part of the candle", minval=0, maxval=1, step=0.05)\n'
        'nearPct = input.float(1, "How near the middle average, %", minval=0, maxval=20, step=0.1)\n' + _under(0.3, "the day's low") + TREND_IN,
        TREND + "body   = math.abs(close - open)\nhammer = math.min(open, close) - low >= tail * body and high - math.max(open, close) <= topPart * math.max(high - low, 0.000000001)\n"
        "buy    = hammer and (low <= midAvg * (1 + nearPct / 100) or low <= fastAvg) and trendUp\nstopAt = low - stopAtr * atr"),
    "Pocket pivot": ("Buys an up day whose volume beats every down day of the last ten, near the 50-day average and in an uptrend.",
        'volDays = input.int(10, "Volume above every down day of the last", minval=1, maxval=120)\nemaLen = input.int(10, "Only above the EMA of how many days", minval=2, maxval=200)\n'
        'nearPct = input.float(5, "How near the middle average, %", minval=0, maxval=50, step=0.5)\n' + _stop(2) + TREND_IN,
        TREND + "downVol = close < close[1] ? volume : 0\nbuy     = close > close[1] and volume > ta.highest(downVol, volDays)[1] and close > ta.ema(close, emaLen) and trendUp and low <= midAvg * (1 + nearPct / 100)\nstopAt  = close - stopAtr * atr"),
    "Earnings-style gap & go": ("Buys a gap up of over 3% that holds, on 2.5 times the usual volume.",
        'gapPct = input.float(3, "Gap up of over, %", minval=0, maxval=50, step=0.5)\nvolTimes = input.float(2.5, "Volume, times its average", minval=0, maxval=20, step=0.1)\nvolLen = input.int(50, "Volume average, days", minval=2, maxval=400)\n'
        'avgLen = input.int(50, "Only above the average of how many days", minval=2, maxval=400)\n' + _under(0.3, "the day's low"),
        "gap    = (open / close[1] - 1) * 100\nusual  = ta.sma(volume, volLen)[1]\nbuy    = gap > gapPct and volume > volTimes * usual and close > open and close > ta.sma(close, avgLen)\nstopAt = low - stopAtr * atr"),
    "VCP tightening break": ("The app's swing system. A stock in an uptrend goes quiet near its 52-week high, then closes above its 10-day high on volume.",
        'baseLen = input.int(10, "Quiet base, days", minval=2, maxval=120)\nbaseAtr = input.float(3.6, "Base no taller than, ATRs", minval=0.1, maxval=30, step=0.1)\n'
        'highLen = input.int(252, "Near the highest price of how many days", minval=5, maxval=400)\nnearPct = input.float(8, "Within how many % of that high", minval=0, maxval=100, step=0.5)\n'
        'volTimes = input.float(1.3, "Volume, times its average", minval=0, maxval=20, step=0.1)\nvolLen = input.int(50, "Volume average, days", minval=2, maxval=400)\n' + _under(0.3, "the base") + TREND_IN,
        TREND + "baseHigh = ta.highest(high, baseLen)[1]\nbaseLow  = ta.lowest(low, baseLen)[1]\nquiet    = baseHigh - baseLow < baseAtr * atr\nnear     = close >= (1 - nearPct / 100) * ta.highest(high, highLen)[1]\n"
        "usual    = ta.sma(volume, volLen)[1]\nbuy      = quiet and near and close > baseHigh and trendUp and volume > volTimes * usual\nstopAt   = baseLow - stopAtr * atr",
        {"target": 3, "trail": 0, "days": 40, "market": True}),
    "RS leader dip-buy": ("Buys a stock that beat Nifty by over 15% in three months, on a close back above its 10-day EMA.",
        'rsLen = input.int(63, "Compared with Nifty over, days", minval=2, maxval=400)\nrsMin = input.float(15, "Ahead of Nifty by more than, %", minval=-100, maxval=500)\n'
        'emaLen = input.int(10, "Back above the EMA of how many days", minval=2, maxval=200)\nlowLen = input.int(10, "Stop: the low of how many days", minval=1, maxval=100)\n' + _under(0.3, "that low") + TREND_IN,
        TREND + "lead   = ta.roc(close, rsLen) - nifty.roc(rsLen)\nline   = ta.ema(close, emaLen)\nback   = close > line and close[1] <= line[1]\nbuy    = back and lead > rsMin and trendUp\nstopAt = ta.lowest(low, lowLen) - stopAtr * atr"),
}

SWING_PAGE = """//@version=5
strategy("{name}", overlay=true)
// {about}
// This is your own copy: change the numbers here or in the settings box, and any rule below. The app's original stays as it is.

// ---- settings
{inputs}
targetR  = input.float({target}, "Target, times the risk (0 = none)", minval=0, maxval=50, step=0.5)
trailAtr = input.float({trail}, "Trailing stop, ATRs below the best close (0 = none)", minval=0, maxval=50, step=0.5)
maxDays  = input.int({days}, "Longest hold, trading days", minval=1, maxval=400)
marketUp = input.bool({market}, "Buy only while Nifty is above its 200-day average")

// ---- the rule: when to buy, and where the stop goes
atr = ta.atr(14)
{rule}

// ---- the trade: one at a time, bought at the next day's open
risk   = close - stopAt
closed = strategy.closedtrades
free   = strategy.position_size == 0 and closed == nz(closed[1])
market = not marketUp or nifty.close > nifty.sma(200)
enter  = buy and market and free and bar_index >= 220 and risk > 0 and risk <= 0.25 * close
var float stopNow = na
var float best    = na
var float oneR    = na
var int   held    = 0
if enter
    stopNow := stopAt
    strategy.entry("Long", strategy.long)
    strategy.exit("Exit", "Long", stop=stopNow, profit=targetR > 0 ? targetR * risk / syminfo.mintick : na)      // counted from the price it is bought at
held := strategy.position_size > 0 ? held + 1 : 0
if held == 1
    oneR := strategy.position_avg_price - stopNow
    best := strategy.position_avg_price
if held > 0
    best := math.max(best, close)
    if trailAtr > 0
        if best >= strategy.position_avg_price + oneR
            stopNow := math.max(stopNow, strategy.position_avg_price)
        stopNow := math.max(stopNow, best - trailAtr * atr)
    strategy.exit("Exit", "Long", stop=stopNow, limit=targetR > 0 ? strategy.position_avg_price + targetR * oneR : na)
    if held >= maxDays or oneR <= 0
        strategy.close("Long")
"""

# --------------------------------------------------------------------------------------------- 5-minute, for indices
CANDLES = {
    "range": """orBars = math.max(1, math.floor(orMin / timeframe.multiplier))
var float orHigh = na
var float orLow  = na
if newDay
    orHigh := high
    orLow  := low
else if k < orBars
    orHigh := math.max(orHigh, high)
    orLow  := math.min(orLow, low)
rangeHigh = k >= orBars ? orHigh : na
rangeLow  = k >= orBars ? orLow : na
""",
    "days": """var float dayOpen = na
var float dayHigh = na
var float dayLow  = na
var float lastClose = na
var float prevHigh  = na
var float prevLow   = na
var float prevClose = na
highBefore = newDay ? na : dayHigh
lowBefore  = newDay ? na : dayLow
if newDay
    prevHigh  := dayHigh
    prevLow   := dayLow
    prevClose := lastClose
    dayOpen := open
    dayHigh := high
    dayLow  := low
else
    dayHigh := math.max(dayHigh, high)
    dayLow  := math.min(dayLow, low)
lastClose := close
""",
    "swings": """var float swingHigh = na
var float swingLow  = na
if high[2] == ta.highest(high, 5)
    swingHigh := high[2]
if low[2] == ta.lowest(low, 5)
    swingLow := low[2]
""",
    "bos": """breakUp   = ta.crossover(close, swingHigh) and math.abs(close - open) > bodyPart * (high - low)
breakDown = ta.crossunder(close, swingLow) and math.abs(close - open) > bodyPart * (high - low)
""",
}
OR_IN = 'orMin = input.int({n}, "Opening range, minutes", minval=5, maxval=180)\n'
BODY_IN = 'bodyPart = input.float(0.6, "Break candle: body at least this part of it", minval=0, maxval=1, step=0.05)\n'


def _past(x, what):
    return f'stopAtr = input.float({x}, "Stop: ATRs beyond {what}", minval=0, maxval=20, step=0.1)\n'


def _low(n):
    return f'lowLen = input.int({n}, "Stop: the low (short: the high) of how many candles", minval=1, maxval=200)\n'


def _sides(long, short, below="ta.lowest(low, lowLen) - stopAtr * atr", above="ta.highest(high, lowLen) + stopAtr * atr"):
    return f"longSig   = {long}\nlongStop  = {below}\nshortSig  = {short}\nshortStop = {above}"


MIDDLE = {"below": "(rangeHigh + rangeLow) / 2", "above": "(rangeHigh + rangeLow) / 2"}
# A rule that keeps track of a zone is written once, for longs. Shorts are the same rule on the chart upside down, where
# a high is minus the low: that is what the second call does.
TWICE = """[longSig, longStop] = {f}
[shortSig, shortUpside] = {g}
shortStop = -shortUpside"""

INTRADAY = {
    "ORB 15m": ("Opening range breakout: a candle closes outside the first 15 minutes' range. The stop is the middle of the range.",
        OR_IN.format(n=15), ["range"], _sides("ta.crossover(close, rangeHigh)", "ta.crossunder(close, rangeLow)", **MIDDLE)),
    "ORB 30m": ("Opening range breakout: a candle closes outside the first 30 minutes' range. The stop is the middle of the range.",
        OR_IN.format(n=30), ["range"], _sides("ta.crossover(close, rangeHigh)", "ta.crossunder(close, rangeLow)", **MIDDLE)),
    "Gap & go": ("The day opens with a gap and a first candle in its direction; trades the break of that candle in the first half hour.",
        'gapPct = input.float(0.4, "Gap of over, %", minval=0, maxval=20, step=0.1)\nlastBar = input.int(6, "Only in the first how many candles after the first", minval=1, maxval=75)\n', ["days"],
        "gap = (dayOpen / prevClose - 1) * 100\nvar float fOpen = na\nvar float fHigh = na\nvar float fLow = na\nvar float fClose = na\nif newDay\n    fOpen  := open\n    fHigh  := high\n    fLow   := low\n    fClose := close\n"
        "firstHigh = k >= 1 ? fHigh : na\nfirstLow  = k >= 1 ? fLow : na\n" +
        _sides("ta.crossover(close, firstHigh) and gap > gapPct and fClose > fOpen and k <= lastBar", "ta.crossunder(close, firstLow) and gap < -gapPct and fClose < fOpen and k <= lastBar", "fLow", "fHigh")),
    "Opening drive": ("The day's first candle is a strong one-way candle: goes with it at its close.",
        'bodyMin = input.float(0.7, "First candle: body over this part of it", minval=0, maxval=1, step=0.05)\ngapBack = input.float(0.2, "Gap against it of less than, %", minval=0, maxval=20, step=0.1)\nbigAtr = input.float(1, "First candle taller than, ATRs", minval=0, maxval=20, step=0.1)\n', ["days"],
        "gap    = (dayOpen / prevClose - 1) * 100\nstrong = k == 0 and math.abs(close - open) > bodyMin * (high - low) and high - low > bigAtr * atr\n" +
        _sides("strong and close > open and gap > -gapBack", "strong and close < open and gap < gapBack", "low", "high"), {"early": True}),
    "PDH breakout": ("A candle closes above yesterday's high (short: below yesterday's low).",
        _low(3) + _past(0.2, "that low"), ["days"], _sides("ta.crossover(close, prevHigh) and k > 0", "ta.crossunder(close, prevLow) and k > 0")),
    "CPR breakout": ("A candle closes outside a narrow central pivot range (made from yesterday's high, low and close).",
        'narrowPct = input.float(0.4, "Pivot range narrower than, % of the price", minval=0, maxval=10, step=0.1)\n' + _low(3) + _past(0.1, "that low or the range"), ["days"],
        "pivot  = (prevHigh + prevLow + prevClose) / 3\ncentre = (prevHigh + prevLow) / 2\ncprTop = math.max(centre, 2 * pivot - centre)\ncprLow = math.min(centre, 2 * pivot - centre)\nnarrow = (cprTop - cprLow) / close < narrowPct / 100\n" +
        _sides("ta.crossover(close, cprTop) and narrow and k > 0", "ta.crossunder(close, cprLow) and narrow and k > 0", "math.min(cprLow, ta.lowest(low, lowLen)) - stopAtr * atr", "math.max(cprTop, ta.highest(high, lowLen)) + stopAtr * atr")),
    "Pivot R1 break": ("A candle closes above the day's first resistance pivot, R1 (short: below the first support, S1).",
        _low(3) + _past(0.2, "that low"), ["days"],
        "pivot = (prevHigh + prevLow + prevClose) / 3\nr1 = 2 * pivot - prevLow\ns1 = 2 * pivot - prevHigh\n" + _sides("ta.crossover(close, r1) and k > 0", "ta.crossunder(close, s1) and k > 0")),
    "Donchian 20": ("A candle closes above the highest price of the 20 candles before it (short: below the lowest).",
        'len = input.int(20, "Highest price of how many candles", minval=2, maxval=400)\n' + _low(6) + _past(0.1, "that low"), [],
        _sides("ta.crossover(close, ta.highest(high, len)[1])", "ta.crossunder(close, ta.lowest(low, len)[1])")),
    "Keltner break": ("A candle closes outside the Keltner channel. The stop is the channel's middle line.",
        'len = input.int(20, "Channel: EMA length", minval=2, maxval=400)\nmult = input.float(1.5, "Channel: width in ATRs", minval=0.1, maxval=20, step=0.1)\n', [],
        "middle = ta.ema(close, len)\n" + _sides("ta.crossover(close, middle + mult * atr)", "ta.crossunder(close, middle - mult * atr)", "middle", "middle")),
    "BB squeeze": ("The Bollinger bands were inside the Keltner channel (a squeeze) and a candle closes outside them.",
        'len = input.int(20, "Bands: length", minval=2, maxval=400)\nmult = input.float(2, "Bollinger width, deviations", minval=0.1, maxval=10, step=0.1)\nkcMult = input.float(1.5, "Keltner width, ATRs", minval=0.1, maxval=20, step=0.1)\n', [],
        "middle  = ta.sma(close, len)\ndev     = mult * ta.stdev(close, len, false)\ncentre  = ta.ema(close, len)\nsqueeze = middle + dev < centre + kcMult * atr and middle - dev > centre - kcMult * atr\n" +
        _sides("squeeze[1] and close > middle + dev", "squeeze[1] and close < middle - dev", "middle", "middle")),
    "NR7 + ORB": ("The opening range breakout, only on the day after the narrowest day of seven.",
        OR_IN.format(n=15) + 'narrowLen = input.int(7, "Yesterday the narrowest day of how many", minval=2, maxval=60)\n', ["range"],
        "quiet = daily.narrowest(narrowLen)\n" + _sides("ta.crossover(close, rangeHigh) and quiet", "ta.crossunder(close, rangeLow) and quiet", **MIDDLE)),
    "Bull flag": ("A fast move of over 2 ATRs, a tight flag of four candles that keeps most of it, then a close out of the flag.",
        'flagLen = input.int(4, "Flag, candles", minval=2, maxval=60)\npoleLen = input.int(6, "Move before it, candles", minval=2, maxval=100)\npoleAtr = input.float(2, "Move of over, ATRs", minval=0, maxval=30, step=0.1)\n'
        'flagAtr = input.float(0.8, "Flag no taller than, ATRs", minval=0.1, maxval=20, step=0.1)\nkeep = input.float(0.5, "Flag keeps at least this part of the move", minval=0, maxval=1, step=0.05)\n' + _past(0.1, "the flag"), [],
        "flagHigh = ta.highest(high, flagLen)[1]\nflagLow  = ta.lowest(low, flagLen)[1]\npoleEnd  = close[flagLen + 1]\npoleFrom = close[flagLen + 1 + poleLen]\npole     = poleEnd - poleFrom\ntight    = flagHigh - flagLow < flagAtr * atr\n" +
        _sides("pole > poleAtr * atr and tight and flagLow > poleFrom + keep * pole and close > flagHigh", "pole < -poleAtr * atr and tight and flagHigh < poleFrom + keep * pole and close < flagLow", "flagLow - stopAtr * atr", "flagHigh + stopAtr * atr")),
    "Inside bar break": ("After an inside candle, a close outside the candle before it.",
        _past(0.1, "the last two candles"), [],
        "inside = high < high[1] and low > low[1]\n" + _sides("inside[1] and close > high[2] and close > high[1]", "inside[1] and close < low[2] and close < low[1]", "ta.lowest(low, 2) - stopAtr * atr", "ta.highest(high, 2) + stopAtr * atr")),
    "Afternoon HOD": ("From 13:30, a candle closes above the day's high so far (short: below its low).",
        'fromTime = input.int(1330, "From what time (1330 is 13:30)", minval=915, maxval=1530)\n' + _low(6) + _past(0.1, "that low"), ["days"],
        "late = hour * 100 + minute >= fromTime\n" + _sides("ta.crossover(close, highBefore) and late", "ta.crossunder(close, lowBefore) and late")),
    "VWAP pullback": ("A candle dips to the VWAP and closes back in the trend's direction.",
        'nearPct = input.float(0.08, "How near the VWAP, %", minval=0, maxval=5, step=0.01)\nskip = input.int(3, "Not in the first how many candles", minval=0, maxval=75)\n' + _low(3) + _past(0.2, "that low"), [],
        _sides("low <= vwap * (1 + nearPct / 100) and close > vwap and close > open and k >= skip", "high >= vwap * (1 - nearPct / 100) and close < vwap and close < open and k >= skip")),
    "VWAP reclaim": ("A candle closes back across the VWAP.",
        'skip = input.int(3, "Not in the first how many candles", minval=0, maxval=75)\n' + _low(3) + _past(0.2, "that low"), [],
        _sides("ta.crossover(close, vwap) and k >= skip", "ta.crossunder(close, vwap) and k >= skip")),
    "EMA 9/21 cross": ("The fast EMA crosses the slow one.",
        'fast = input.int(9, "Fast EMA", minval=1, maxval=200)\nslow = input.int(21, "Slow EMA", minval=2, maxval=400)\n' + _low(6) + _past(0.1, "that low"), [],
        "fastLine = ta.ema(close, fast)\nslowLine = ta.ema(close, slow)\n" + _sides("ta.crossover(fastLine, slowLine)", "ta.crossunder(fastLine, slowLine)")),
    "EMA20 pullback": ("A candle dips to the 20 EMA and closes back in the trend's direction, with the 20 EMA beyond the 50 EMA.",
        'fast = input.int(20, "Pullback to the EMA of", minval=2, maxval=200)\nslow = input.int(50, "Trend: slow EMA", minval=2, maxval=400)\n' + _low(3) + _past(0.2, "that low"), [],
        "fastLine = ta.ema(close, fast)\nslowLine = ta.ema(close, slow)\n" + _sides("low <= fastLine and close > fastLine and close > open and fastLine > slowLine", "high >= fastLine and close < fastLine and close < open and fastLine < slowLine")),
    "Supertrend flip": ("The Supertrend changes direction. The stop is the Supertrend line.",
        'factor = input.float(3, "Supertrend factor", minval=0.1, maxval=20, step=0.1)\nstLen = input.int(10, "Supertrend ATR length", minval=1, maxval=200)\n', [],
        "[line, dir] = ta.supertrend(factor, stLen)\n" + _sides("dir < 0 and dir[1] > 0", "dir > 0 and dir[1] < 0", "line", "line")),
    "MACD cross": ("The MACD crosses its signal line, on the right side of the 50 EMA.",
        'macdFast = input.int(12, "MACD fast", minval=1, maxval=200)\nmacdSlow = input.int(26, "MACD slow", minval=2, maxval=400)\nmacdSig = input.int(9, "MACD signal", minval=1, maxval=100)\ntrendLen = input.int(50, "Trend EMA", minval=2, maxval=400)\n' + _low(6) + _past(0.1, "that low"), [],
        "[macdLine, signalLine, hist] = ta.macd(close, macdFast, macdSlow, macdSig)\ntrendLine = ta.ema(close, trendLen)\n" + _sides("ta.crossover(macdLine, signalLine) and close > trendLine", "ta.crossunder(macdLine, signalLine) and close < trendLine")),
    "RSI pullback": ("The RSI was under 40 a few candles ago and turns up through 50 (short: over 60, down through 50).",
        'rsiLen = input.int(14, "RSI length", minval=1, maxval=100)\ndip = input.float(10, "Dip: RSI points beyond 50", minval=0, maxval=50)\nback = input.int(6, "Dip within how many candles", minval=1, maxval=100)\n' + _low(6) + _past(0.1, "that low"), [],
        "strength = ta.rsi(close, rsiLen)\n" + _sides("ta.crossover(strength, 50) and ta.lowest(strength, back)[1] < 50 - dip", "ta.crossunder(strength, 50) and ta.highest(strength, back)[1] > 50 + dip")),
    "RSI2 dip": ("A washed-out 2-candle RSI against the trend (the 50 EMA), then a candle that turns.",
        'rsiLen = input.int(2, "RSI length", minval=1, maxval=100)\nedge = input.float(10, "RSI under this (short: over 100 minus this)", minval=0, maxval=50)\ntrendLen = input.int(50, "Trend EMA", minval=2, maxval=400)\n' + _past(1.5, "the close"), [],
        "strength  = ta.rsi(close, rsiLen)\ntrendLine = ta.ema(close, trendLen)\n" + _sides("strength[1] < edge and close > open and close > trendLine", "strength[1] > 100 - edge and close < open and close < trendLine", "close - stopAtr * atr", "close + stopAtr * atr")),
    "ADX trend": ("In a strong trend (ADX over 25), a close back across the 9 EMA in its direction.",
        'adxLen = input.int(14, "ADX length", minval=2, maxval=100)\nadxMin = input.float(25, "ADX of over", minval=0, maxval=100)\nemaLen = input.int(9, "Back across the EMA of", minval=1, maxval=200)\n' + _low(3) + _past(0.2, "that low"), [],
        "[plusDI, minusDI, adx] = ta.dmi(adxLen, adxLen)\nline = ta.ema(close, emaLen)\n" + _sides("adx > adxMin and plusDI > minusDI and ta.crossover(close, line)", "adx > adxMin and minusDI > plusDI and ta.crossunder(close, line)")),
    "Heikin-Ashi": ("The Heikin-Ashi candles change colour with no wick on the starting side.",
        _low(3) + _past(0.2, "that low"), [],
        "haClose = ohlc4\nvar float haOpen = na\nhaOpen := na(haOpen) ? open : (haOpen + haClose[1]) / 2\nrise = haClose > haOpen\nfall = haClose < haOpen\n"
        + _sides("rise and haOpen <= low + 0.000000001 and not rise[1]", "fall and haOpen >= high - 0.000000001 and not fall[1]")),
    "VWAP+EMA+RSI": ("Price beyond the VWAP, the fast EMA beyond the slow one, and the RSI turning through 50.",
        'fast = input.int(9, "Fast EMA", minval=1, maxval=200)\nslow = input.int(21, "Slow EMA", minval=2, maxval=400)\nrsiLen = input.int(14, "RSI length", minval=1, maxval=100)\n' + _low(6) + _past(0.1, "that low"), [],
        "fastLine = ta.ema(close, fast)\nslowLine = ta.ema(close, slow)\nstrength = ta.rsi(close, rsiLen)\n" + _sides("close > vwap and fastLine > slowLine and ta.crossover(strength, 50)", "close < vwap and fastLine < slowLine and ta.crossunder(strength, 50)")),
    "ORB+VWAP+RVOL": ("The opening range breakout beyond the VWAP on 1.5 times the usual volume. An index has no volume: that part is skipped there.",
        OR_IN.format(n=15) + 'volTimes = input.float(1.5, "Volume so far, times the usual by then", minval=0, maxval=20, step=0.1)\nvolDays = input.int(10, "Usual: average of how many days", minval=1, maxval=30)\n', ["range"],
        "var float soFar = 0\nsoFar := newDay ? volume : soFar + volume\nperDay = math.round(375 / timeframe.multiplier)\nfloat total = 0\nfor i = 1 to volDays\n    total := total + nz(soFar[i * perDay])\nbusy = total == 0 or soFar >= volTimes * total / volDays\n"
        + _sides("ta.crossover(close, rangeHigh) and close > vwap and busy", "ta.crossunder(close, rangeLow) and close < vwap and busy", **MIDDLE)),
    "RS pullback": ("A stock ahead of Nifty today, bought on a pullback to its 20 EMA (short: behind Nifty). For stocks: an index has no lead over itself.",
        'fast = input.int(20, "Pullback to the EMA of", minval=2, maxval=200)\nslow = input.int(50, "Trend: slow EMA", minval=2, maxval=400)\nlead = input.float(0.5, "Ahead of Nifty today by over, %", minval=0, maxval=20, step=0.1)\n' + _low(3) + _past(0.2, "that low"), ["days"],
        "fastLine = ta.ema(close, fast)\nslowLine = ta.ema(close, slow)\nahead    = (close / prevClose - 1) * 100 - nifty.change\n" +
        _sides("low <= fastLine and close > fastLine and close > open and fastLine > slowLine and ahead > lead", "high >= fastLine and close < fastLine and close < open and fastLine < slowLine and ahead < -lead")),
    "Engulfing @EMA": ("An engulfing candle at the 20 EMA or the VWAP.",
        'len = input.int(20, "Near the EMA of", minval=2, maxval=400)\nnearPct = input.float(0.2, "How near, %", minval=0, maxval=5, step=0.05)\n' + _past(0.1, "the last two candles"), [],
        "line = ta.ema(close, len)\nbig  = math.abs(close - open) > 0.5 * (high - low)\n" +
        _sides("close > open and close[1] < open[1] and close >= open[1] and open <= close[1] and big and low <= math.max(line, vwap) * (1 + nearPct / 100)",
               "close < open and close[1] > open[1] and close <= open[1] and open >= close[1] and big and high >= math.min(line, vwap) * (1 - nearPct / 100)", "ta.lowest(low, 2) - stopAtr * atr", "ta.highest(high, 2) + stopAtr * atr")),
    "Hammer @VWAP": ("A hammer candle at the VWAP that closes above it (short: a shooting star that closes below).",
        'tail = input.float(2, "Long wick, times the body", minval=0, maxval=20, step=0.1)\nnearPct = input.float(0.1, "How near the VWAP, %", minval=0, maxval=5, step=0.05)\n' + _past(0.1, "the candle"), [],
        "body  = math.abs(close - open)\nupper = high - math.max(open, close)\nlower = math.min(open, close) - low\nbig   = high - low > 0.5 * atr\n" +
        _sides("lower >= tail * body and upper <= 0.25 * (high - low) and big and low <= vwap * (1 + nearPct / 100) and close > vwap",
               "upper >= tail * body and lower <= 0.25 * (high - low) and big and high >= vwap * (1 - nearPct / 100) and close < vwap", "low - stopAtr * atr", "high + stopAtr * atr")),
    "3 soldiers": ("Three rising candles in a row, each closing higher, beyond the VWAP (short: three falling ones).",
        _low(3) + _past(0.1, "that low"), [],
        _sides("close > open and close[1] > open[1] and close[2] > open[2] and close > close[1] and close[1] > close[2] and close > vwap",
               "close < open and close[1] < open[1] and close[2] < open[2] and close < close[1] and close[1] < close[2] and close < vwap")),
    "Morning star": ("A big candle down, a small one, then a candle that takes back over half of the first (short: the evening star).",
        'bigAtr = input.float(0.6, "First candle: body over, ATRs", minval=0, maxval=10, step=0.1)\nsmall = input.float(0.4, "Middle candle: body under this part of the first", minval=0, maxval=1, step=0.05)\n' + _low(3) + _past(0.1, "that low"), [],
        "first  = math.abs(close[2] - open[2])\nmiddle = math.abs(close[1] - open[1])\nshape  = first > bigAtr * atr[2] and middle < small * first\n" +
        _sides("shape and close[2] < open[2] and close > open and close > (open[2] + close[2]) / 2", "shape and close[2] > open[2] and close < open and close < (open[2] + close[2]) / 2")),
    "Marubozu HOD": ("A tall candle with almost no wicks closes above the day's high so far (short: below its low).",
        'bodyMin = input.float(0.8, "Body at least this part of the candle", minval=0, maxval=1, step=0.05)\nbigAtr = input.float(1.2, "Taller than, ATRs", minval=0, maxval=20, step=0.1)\n', ["days"],
        "tall = math.abs(close - open) >= bodyMin * (high - low) and high - low > bigAtr * atr\n" + _sides("tall and close > open and close > highBefore", "tall and close < open and close < lowBefore", "low", "high")),
    "PDL sweep": ("The price dips under yesterday's low and closes back above it (short: over yesterday's high and back).",
        _past(0.1, "the candle"), ["days"], _sides("low < prevLow and close > prevLow and k > 0", "high > prevHigh and close < prevHigh and k > 0", "low - stopAtr * atr", "high + stopAtr * atr")),
    "OR-low sweep": ("The price dips under the opening range and closes back inside it (short: over it and back).",
        OR_IN.format(n=15) + 'skip = input.int(3, "Not in the first how many candles", minval=0, maxval=75)\n' + _past(0.1, "the candle"), ["range"],
        _sides("k >= skip and low < rangeLow and close > rangeLow", "k >= skip and high > rangeHigh and close < rangeHigh", "low - stopAtr * atr", "high + stopAtr * atr")),
    "BOS": ("Break of structure: a decisive close beyond the last swing high (short: the last swing low).",
        BODY_IN + _past(0.1, "the last swing"), ["swings", "bos"], _sides("breakUp", "breakDown", "swingLow - stopAtr * atr", "swingHigh + stopAtr * atr")),
    "Order block": ("After a break of structure, the price comes back to the last opposite candle before it and closes away from it again.",
        BODY_IN + 'maxAge = input.int(30, "Wait for the return, candles", minval=1, maxval=300)\n' + _past(0.1, "the block"), ["swings", "bos"],
        """// the last falling candle before a break up is the block; a dip into it that closes back above it is the entry
block(o, h, l, c, broke) =>
    var float top = na
    var float bottom = na
    var int age = 0
    bool sig = false
    float stop = na
    age := age + 1
    if not na(top) and (newDay or age > maxAge or c < bottom)
        top := na
    if broke
        for j = 1 to 11
            if j <= k and c[j] < o[j]
                top := h[j]
                bottom := l[j]
                age := 0
                break
    else if not na(top) and l <= top and c > top
        sig := true
        stop := bottom - stopAtr * atr
        top := na
    [sig, stop]
""" + TWICE.format(f="block(open, high, low, close, breakUp)", g="block(-open, -low, -high, -close, breakDown)")),
    "FVG retest": ("A strong candle leaves a gap between the candles around it; the first dip into that gap that closes back above it.",
        'strong = input.float(0.8, "Strong candle: body over, ATRs", minval=0, maxval=20, step=0.1)\nmaxAge = input.int(24, "Wait for the return, candles", minval=1, maxval=300)\n' + _past(0.1, "the gap"), [],
        """// a gap is left when this low is above the high of two candles ago
retest(o, h, l, c) =>
    var float gapLow = na
    var float gapTop = na
    var int age = 0
    bool sig = false
    float stop = na
    age := age + 1
    if not na(gapTop) and (newDay or age > maxAge or c < gapLow)
        gapTop := na
    if l > h[2] and c[1] - o[1] > strong * atr and k >= 2
        gapLow := h[2]
        gapTop := l
        age := 0
    else if not na(gapTop) and age > 1 and l <= gapTop and c > gapTop and c > o
        sig := true
        stop := gapLow - stopAtr * atr
        gapTop := na
    [sig, stop]
""" + TWICE.format(f="retest(open, high, low, close)", g="retest(-open, -low, -high, -close)")),
    "BOS 50% pullback": ("After a break of structure, the price gives back half of the move and turns.",
        BODY_IN + 'giveBack = input.float(0.5, "Pullback of at least this part of the move", minval=0, maxval=1, step=0.01)\nnoMore = input.float(0.62, "and no more than", minval=0, maxval=1, step=0.01)\nmaxAge = input.int(30, "Wait for the pullback, candles", minval=1, maxval=300)\n' + _past(0.1, "the move's start"), ["swings", "bos"],
        """// the move runs from the last swing low to the highest price since the break
pullback(o, h, l, c, broke, base) =>
    var float from = na
    var float top = na
    var int age = 0
    bool sig = false
    float stop = na
    age := age + 1
    if not na(from)
        top := math.max(top, h)
        if newDay or age > maxAge or l < from
            from := na
    if broke and not na(base)
        from := base
        top := h
        age := 0
    else if not na(from) and l <= top - giveBack * (top - from) and c > o and c > top - noMore * (top - from)
        sig := true
        stop := from - stopAtr * atr
        from := na
    [sig, stop]
""" + TWICE.format(f="pullback(open, high, low, close, breakUp, swingLow)", g="pullback(-open, -low, -high, -close, breakDown, -swingHigh)")),
    "Double bottom": ("Two swing lows at almost the same price, then a close above the swing high between them (short: a double top).",
        'same = input.float(0.3, "The two lows within, ATRs", minval=0, maxval=10, step=0.1)\ndeep = input.float(0.5, "The high between them at least, ATRs above", minval=0, maxval=20, step=0.1)\n' + _past(0.1, "the lows"), ["swings"],
        """// remembers the last two swing lows found on one day
bottoms(c, lastLow, lastHigh) =>
    var float a = na
    var float b = na
    var bool today = false
    bool sig = false
    float stop = na
    if newDay
        today := false
    if not na(lastLow) and (na(lastLow[1]) or lastLow != lastLow[1])
        a := today ? b : na
        b := lastLow
        today := true
    if not na(a) and not na(b) and not na(lastHigh)
        if math.abs(a - b) < same * atr and c > lastHigh and c[1] <= lastHigh and lastHigh > math.max(a, b) + deep * atr
            sig := true
            stop := math.min(a, b) - stopAtr * atr
            a := na
            b := na
            today := false
    [sig, stop]
""" + TWICE.format(f="bottoms(close, swingLow, swingHigh)", g="bottoms(-close, -swingHigh, -swingLow)")),
}

INTRADAY_PAGE = """//@version=5
strategy("{name}", overlay=true)
// {about}
// This is your own copy: change the numbers here or in the settings box, and any rule below. The app's original stays as it is.
// Made for the 5-minute chart. Short trades are the long rule the other way round.

// ---- settings
{inputs}
targetR   = input.float({target}, "Target, times the risk (0 = none)", minval=0, maxval=50, step=0.5)
trailAtr  = input.float(0, "Trailing stop, ATRs from the best price (0 = none)", minval=0, maxval=50, step=0.5)
todayUp   = input.bool(true, "Only with today's trend (price beyond the VWAP, EMA 21 beyond EMA 50)")
dailyUp   = input.bool({daily}, "Only with the daily trend (yesterday's close, EMA 20 and EMA 50)")
minRisk   = input.float({risk}, "Skip when the stop is nearer than, % of the price (charges would eat the trade)", minval=0, maxval=10, step=0.05)
lastEntry = input.int(1430, "No new trade after (1430 is 14:30)", minval=915, maxval=1500)
longs     = input.bool(true, "Take long trades")
shorts    = input.bool(true, "Take short trades")

// ---- today so far
newDay = bar_index == 0 or dayofmonth != dayofmonth[1]
var int k = 0
k := newDay ? 0 : k + 1
atr = ta.atr(14)
var float priceSum  = 0
var float weightSum = 0
weight = volume > 0 ? volume : 1
priceSum  := (newDay ? 0 : priceSum) + hlc3 * weight
weightSum := (newDay ? 0 : weightSum) + weight
vwap = priceSum / weightSum
{blocks}
// ---- the rule: when to enter, and where the stop goes
{rule}

// ---- the trade: one long and one short a day at most, in at the next candle's open, out by 15:15
ema21  = ta.ema(close, 21)
ema50  = ta.ema(close, 50)
upOk   = (not todayUp or (close > vwap and ema21 > ema50)) and (not dailyUp or (daily.close > daily.ema(20) and daily.ema(20) > daily.ema(50)))
downOk = (not todayUp or (close < vwap and ema21 < ema50)) and (not dailyUp or (daily.close < daily.ema(20) and daily.ema(20) < daily.ema(50)))
var bool longDone  = false
var bool shortDone = false
if newDay
    longDone  := false
    shortDone := false
inTime  = {start} and hour * 100 + minute <= lastEntry and strategy.position_size == 0
goLong  = longs and longSig and upOk and inTime and not longDone and close - longStop > 0 and close - longStop >= close * minRisk / 100
goShort = shorts and shortSig and downOk and inTime and not shortDone and shortStop - close > 0 and shortStop - close >= close * minRisk / 100
var float stopNow = na
var float best    = na
var float oneR    = na
var int   held    = 0
if goLong
    longDone := true
    stopNow  := longStop
    strategy.entry("Long", strategy.long)
    strategy.exit("Exit long", "Long", stop=stopNow, profit=targetR > 0 ? targetR * (close - stopNow) / syminfo.mintick : na)      // counted from the price it is bought at
else if goShort
    shortDone := true
    stopNow   := shortStop
    strategy.entry("Short", strategy.short)
    strategy.exit("Exit short", "Short", stop=stopNow, profit=targetR > 0 ? targetR * (stopNow - close) / syminfo.mintick : na)
way   = strategy.position_size
held := way != 0 ? held + 1 : 0
if held == 1
    oneR := way * (strategy.position_avg_price - stopNow)
    best := strategy.position_avg_price
if held > 0
    best := way > 0 ? math.max(best, high) : math.min(best, low)
    if trailAtr > 0
        if way * (best - strategy.position_avg_price) >= oneR
            stopNow := way > 0 ? math.max(stopNow, strategy.position_avg_price) : math.min(stopNow, strategy.position_avg_price)
        stopNow := way > 0 ? math.max(stopNow, best - trailAtr * atr) : math.min(stopNow, best + trailAtr * atr)
    strategy.exit(way > 0 ? "Exit long" : "Exit short", way > 0 ? "Long" : "Short", stop=stopNow, limit=targetR > 0 ? strategy.position_avg_price + way * targetR * oneR : na)
    if oneR <= 0
        strategy.close(way > 0 ? "Long" : "Short")
"""


def _aligned(text):
    """Settings with their = signs in one column, as in the rest of the page."""
    rows = [ln.split(" = ", 1) for ln in textwrap.dedent(text).strip().split("\n")]
    w = max(len(a.rstrip()) for a, _ in rows)
    return "\n".join(f"{a.rstrip():<{w}} = {b}" for a, b in rows)


def _min_risk():
    """The nearest stop the originals take: one where an index's charges are a fifth of the risk (lab/live.py)."""
    from lab.engine import cost_frac
    return round(cost_frac("NIFTY") / 0.2 * 100, 3)


def key(name):
    """A built-in's own name in a request: "swing:..." or "intraday:..." (Bull flag and Supertrend flip are in both)."""
    kind, _, title = str(name or "").partition(":")
    from lab.report import CANDIDATE
    from lab.swing_live import CAND
    title = {"swing": CAND["strat"], "intraday": CANDIDATE["strat"]}.get(kind) if title in ("", "candidate") else title
    return (kind, title) if title in {"swing": SWING, "intraday": INTRADAY}.get(kind, {}) else None


def code(name):
    """A built-in strategy as a script."""
    k = key(name)
    if k is None:
        raise ValueError("There is no built-in strategy by that name.")
    kind, title = k
    if kind == "swing":
        about, inputs, rule, *more = SWING[title]
        o = {"target": 0, "trail": 3, "days": 120, "market": False, **(more[0] if more else {})}
        return SWING_PAGE.format(name=title, about=about, inputs=_aligned(inputs), rule=rule, **{**o, "market": str(o["market"]).lower()})
    from lab.report import CANDIDATE
    about, inputs, blocks, rule, *more = INTRADAY[title]
    o = more[0] if more else {}
    main = title == CANDIDATE["strat"]                # the app's own index system: today's trend only, 3 times the risk
    blocks = "".join(CANDLES[b] for b in blocks)
    return INTRADAY_PAGE.format(name=title, about=about, inputs=_aligned(inputs) if inputs else "", rule=rule, blocks=blocks, risk=_min_risk(),
                                target=3 if main else 2, daily="false" if main else "true", start="k >= 0" if o.get("early") else "k >= 1")
