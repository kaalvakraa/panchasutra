"""How an idea can actually be traded, with warnings about liquidity and unusual days.

Tags:
- cash long: a bullish idea; any NSE cash stock can be bought (delivery or intraday).
- intraday short: a bearish intraday idea on a stock that can be shorted for the day. Which stocks a broker lets
  you short intraday is the broker's own list; the F&O list stands in for it here (brokers allow intraday shorts
  on F&O stocks and a few others), so check your broker for stocks outside it.
- futures short: a bearish positional (end-of-day) idea. Holding a short overnight in India is possible only
  through futures, so only F&O stocks qualify.
- watch only: bearish ideas on stocks with no short route, ideas with bullish and bearish signals at once, and
  setups with no direction (narrow ranges).

Warnings: thin trading (20-day average turnover under ₹20 crore, under ₹5 crore is very thin), a big opening gap
today, and a recent corporate action (split or bonus) found in the price history."""

THIN = 20e7          # ₹20 crore a day
VERY_THIN = 5e7      # ₹5 crore a day
BIG_GAP = 5.0        # percent


def crore(x):
    return f"₹{x / 1e7:,.1f} crore"


def tag(sym, side, kind, fno, extra=None, actions=None):
    """side: 'long', 'short', 'conflict' or 'setup'. kind: 'intraday' or 'eod'. fno: the set of F&O stocks.
    extra: {'turnover', 'gap_pct'} from the scan. actions: recent corporate actions for this stock."""
    extra = extra or {}
    in_fno = sym in fno
    if side == "long":
        t, ok, why = "cash long", True, "Bullish: can be bought in the cash market."
    elif side == "short" and kind == "intraday":
        if in_fno:
            t, ok, why = "intraday short", True, "Bearish intraday: F&O stocks can be shorted for the day (check your broker's list)."
        else:
            t, ok, why = "watch only", False, "Bearish, but not an F&O stock, so most brokers will not let you short it."
    elif side == "short":
        if in_fno:
            t, ok, why = "futures short", True, "Bearish positional: an overnight short needs the stock's futures."
        else:
            t, ok, why = "watch only", False, "Bearish positional, but the stock has no futures, so it cannot be held short."
    elif side == "conflict":
        t, ok, why = "watch only", False, "Bullish and bearish signals at once: wait for one side."
    else:
        t, ok, why = "watch only", False, "A setup with no direction yet."
    warn = []
    to = extra.get("turnover")
    if to is not None:
        if to < VERY_THIN:
            warn.append(f"Very thin trading: {crore(to)} a day on average")
        elif to < THIN:
            warn.append(f"Thin trading: {crore(to)} a day on average")
    g = extra.get("gap_pct")
    if g is not None and abs(g) >= BIG_GAP:
        warn.append(f"Opened {g:+.1f}% from yesterday's close")
    for a in actions or []:
        warn.append(f"Price history adjusted for a split or bonus on {a['ex_date']} (factor {a['factor']:g})")
    return {"tag": t, "tradable": ok, "why": why, "warnings": warn}


def side_of_bias(bias):
    return {"bull": "long", "bear": "short"}.get(bias, "setup")
