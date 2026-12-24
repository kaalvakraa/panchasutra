"""The smart trailing stop: one rule for every trading system in the app (swing, intraday, AI, your own Pine Script
setups, and paper trades).

R is the trade's first risk: the distance from the entry to the first stop. The stop
    1. stays where the trade put it until the price has gone 1.5R in the trade's favour, so normal noise does not end
       a trade early;
    2. then moves to the entry plus the cost of the trade: from here the trade should not end in a loss;
    3. then follows the best price at a distance of ATRs (how far the stock usually moves in one candle), and the
       distance shrinks as the profit grows: 4 ATR from 1.5R, 3 ATR from 3R and 2.5 ATR from 6R;
    4. never moves back.
The ATR is the latest finished candle's, so the stop gives a stock more room when it gets wild and less when it
calms down. The stop for a candle is set from the candles before it, never from the candle itself.

How the distances were chosen: six versions were run on six daily systems (166 stocks). On trades up to June 2025 this
one earned more per trade than the fixed 3-ATR trail and than the 3R target. On trades after that, a weak market, no
version was clearly better than another, so read it as protection and discipline, not as extra profit."""
import math

STEPS = ((6.0, 2.5), (3.0, 3.0), (1.5, 4.0))       # (profit in R, distance in ATR)
NAME = "Smart trailing stop"


def distance(r):
    """How many ATRs behind the best price the stop follows at a best profit of r (in R), or None before the first step."""
    for at, k in STEPS:
        if r >= at - 1e-9:
            return k
    return None


def move(side, entry, risk, stop, best, atr, cost=0.0):
    """The stop after `best` (the best price so far). side: 1 long, -1 short; stop may be None (a trade placed
    without one gets its stop once it is 1.5R up). cost: the trade's costs as a share of the price."""
    if not risk or risk <= 0:
        return stop
    k = distance(side * (best - entry) / risk)
    if k is None:
        return stop
    even = entry * (1 + side * cost)
    if side * (best - even) <= 0:
        return stop
    new = even
    if atr and math.isfinite(atr) and atr > 0:
        new = max(even, best - k * atr) if side > 0 else min(even, best + k * atr)
    if stop is None:
        return new
    return max(stop, new) if side > 0 else min(stop, new)


def note(side, entry, risk, stop, best):
    """One line on where the trailing stop stands."""
    if not risk or risk <= 0:
        return ""
    r = side * (best - entry) / risk
    k = distance(r)
    if k is None:
        return f"waits for +{STEPS[-1][0]:g}R ({entry + side * STEPS[-1][0] * risk:,.2f}) before it moves"
    locked = side * (stop - entry) / risk if stop is not None else 0
    return f"follows {k:g} ATR behind the best price ({best:,.2f}); " + (f"{locked:+.1f}R locked in" if abs(locked) >= .05 else "the entry is protected")


def follow(o, h, l, c, atr, i, stop, side=1, last=None, cost=0.0, target=None):
    """A trade from bar i's open under the smart stop, to bar `last` at the latest.
    -> (exit bar, exit price, why: "stop", "trail", "target" or "time", the stop on each bar)."""
    n = len(c)
    last = n - 1 if last is None else min(last, n - 1)
    entry = o[i]
    risk = side * (entry - stop)
    first, best, path = stop, entry, []
    for j in range(i, last + 1):
        path.append(stop)
        why = "trail" if stop != first else "stop"
        if j > i and side * (o[j] - stop) <= 0:
            return j, o[j], why, path                 # opened past the stop
        if side * ((l[j] if side > 0 else h[j]) - stop) <= 0:
            return j, stop, why, path
        if target is not None and side * ((h[j] if side > 0 else l[j]) - target) >= 0:
            return j, target, "target", path
        best = max(best, h[j]) if side > 0 else min(best, l[j])
        stop = move(side, entry, risk, stop, best, atr[j], cost)
        if side * (c[j] - stop) < 0:                  # the candle closed past the raised stop: out at the next open
            stop = c[j]
    return last, c[last], "time", path
