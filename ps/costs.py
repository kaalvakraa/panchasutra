"""What a paper trade would cost at a real broker: charges on each leg and slippage on market-style fills.

Charges come from ps/costs.json (a discount broker's published NSE equity schedule, dated; edit it for your own
broker). Slippage is a small price penalty on fills that would not get your exact price in the market: market
orders, stop exits, stop-entry fills, and manual or 15:20 square-off exits. Limit-style fills (an order waiting
below the price to buy, or above it to sell) and target exits fill at their price, with no slippage.

Slippage depends on how much the stock trades: 0.03% for liquid stocks, 0.10% for thin ones (20-day average
turnover under ₹20 crore), 0.25% for very thin ones (under ₹5 crore), 0.05% when the turnover is not known."""
import json
import time
from pathlib import Path

from . import tradable as TR

PATH = Path(__file__).with_name("costs.json")
FALLBACK = {
    "as_of": "2026-12-17",
    "intraday": {"brokerage_pct": 0.03, "brokerage_cap": 20.0, "stt_buy_pct": 0.0, "stt_sell_pct": 0.025, "stamp_buy_pct": 0.003, "dp_sell": 0.0},
    "delivery": {"brokerage_pct": 0.0, "brokerage_cap": 0.0, "stt_buy_pct": 0.1, "stt_sell_pct": 0.1, "stamp_buy_pct": 0.015, "dp_sell": 15.34},
    "exchange_pct": 0.00307, "sebi_per_crore": 10.0, "gst_pct": 18.0,
    "slippage_pct": {"liquid": 0.03, "thin": 0.10, "very_thin": 0.25, "unknown": 0.05},
}
_CACHE = {"rates": None}
_TURNOVER = {}                 # symbol -> (day, turnover or None)


def rates():
    if _CACHE["rates"] is None:
        try:
            r = json.loads(PATH.read_text(encoding="utf-8"))
            for k in ("intraday", "delivery", "exchange_pct", "sebi_per_crore", "gst_pct", "slippage_pct"):
                r[k]
            _CACHE["rates"] = r
        except (OSError, ValueError, KeyError, TypeError):
            _CACHE["rates"] = dict(FALLBACK)
    return _CACHE["rates"]


def charges(product, buy_value, sell_value, dp=True):
    """Charges for one round trip (a buy leg and a sell leg; either may be 0 for one leg alone), in rupees,
    with the parts named."""
    return _charges(product, ((buy_value, True, 1.0), (sell_value, False, 1.0)), dp)


def part(product, side, entry_value, share, exit_value, dp=True):
    """Charges for selling a part of a position (buying it back, for a short): this exit's own order, and its `share` (0 to
    1) of what the one entry order of `entry_value` cost. dp: False when the day's demat charge for the stock is paid
    already (it is taken once per stock and day, however many times you sell)."""
    buy = side == "buy"
    return _charges(product, ((entry_value, buy, share), (exit_value, not buy, 1.0)), dp)


def _charges(product, legs, dp):
    """legs: (the order's value, is it a buy, the share of its charges to count)."""
    r = rates()
    p = r["delivery" if product == "delivery" else "intraday"]

    def brokerage(v):
        if v <= 0:
            return 0.0
        b = v * p["brokerage_pct"] / 100
        return min(b, p["brokerage_cap"]) if p.get("brokerage_cap") else b

    turnover = sum(v * k for v, _, k in legs)
    buy_value, sell_value = (sum(v * k for v, buy, k in legs if buy is want) for want in (True, False))
    out = {
        "brokerage": sum(brokerage(v) * k for v, _, k in legs),
        "stt": buy_value * p["stt_buy_pct"] / 100 + sell_value * p["stt_sell_pct"] / 100,
        "exchange": turnover * r["exchange_pct"] / 100,
        "sebi": turnover * r["sebi_per_crore"] / 1e7,
        "stamp": buy_value * p["stamp_buy_pct"] / 100,
        "dp": p.get("dp_sell", 0.0) if sell_value > 0 and dp else 0.0,
    }
    out["gst"] = (out["brokerage"] + out["exchange"] + out["sebi"]) * r["gst_pct"] / 100
    out = {k: round(v, 2) for k, v in out.items()}
    out["total"] = round(sum(out.values()), 2)
    return out


def turnover(sym, today=None):
    """20-day average turnover in rupees from the stored daily bars, worked out once a day."""
    day = today or time.strftime("%Y-%m-%d")
    hit = _TURNOVER.get(sym)
    if hit and hit[0] == day:
        return hit[1]
    v = None
    try:
        from .scanner import _extra
        v = _extra(sym, None).get("turnover")
    except Exception:
        v = None
    _TURNOVER[sym] = (day, v)
    return v


def slippage_pct(sym, turnover_rupees=None):
    s = rates()["slippage_pct"]
    to = turnover_rupees if turnover_rupees is not None else turnover(sym)
    if to is None:
        return float(s["unknown"]), "turnover not known"
    if to < TR.VERY_THIN:
        return float(s["very_thin"]), "very thin trading"
    if to < TR.THIN:
        return float(s["thin"]), "thin trading"
    return float(s["liquid"]), "liquid"


def worse(px, pct, buying):
    """The price after slippage: higher when buying, lower when selling."""
    return px * (1 + pct / 100) if buying else px * (1 - pct / 100)
