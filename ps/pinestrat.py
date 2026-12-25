"""Your own trade setups in Pine Script: strategy() scripts, tested trade by trade on the chart's candles.

The script runs candle by candle (ps/pine.py). An order it places on one candle is filled from the next: a market
order at the next open, a stop or limit order when the price reaches it. One position at a time, as with TradingView's
default pyramiding of 0; an entry the other way closes the position and turns it round. When a candle touches both the
stop and the target, the stop counts. Charges are taken off every trade.

Made for NSE: on an intraday chart nothing is entered after 15:00 and every trade is closed at 15:15; on a daily chart
short trades are left out, because shares cannot be sold short overnight. Paper only: a setup never places an order."""
import math

import numpy as np

from lab import trail as TRAIL

TICK = 0.05
TF_MINUTES = {"1m": 1, "3m": 3, "5m": 5, "10m": 10, "15m": 15, "30m": 30, "60m": 60, "1h": 60, "1H": 60, "2h": 120, "2H": 120, "4h": 240, "4H": 240}
SQUARE_OFF, LAST_ENTRY = 15 * 60 + 15, 15 * 60          # minutes after midnight
FIRST_STOP_ATR = 2.0          # the first stop when the script gives none and the smart stop is on
CONST = {"strategy.long": "long", "strategy.short": "short", "strategy.percent_of_equity": "percent", "strategy.cash": "cash",
         "strategy.fixed": "fixed", "strategy.commission.percent": "percent", "strategy.commission.cash_per_order": "cash",
         "strategy.commission.cash_per_contract": "cash", "strategy.oca.none": "none", "strategy.oca.cancel": "cancel",
         "strategy.oca.reduce": "reduce", "strategy.direction.all": "all", "strategy.direction.long": "long",
         "strategy.direction.short": "short"}
NAMES = {"strategy.position_size", "strategy.position_avg_price", "strategy.opentrades", "strategy.closedtrades", "strategy.wintrades",
         "strategy.losstrades", "strategy.netprofit", "strategy.openprofit", "strategy.equity", "strategy.initial_capital",
         "strategy.position_entry_name"}

EXAMPLE = """//@version=5
strategy("My breakout setup", overlay=true)
// Buy a new 20-day high in an uptrend on rising volume
len   = input.int(20, "Breakout length")
trend = ta.sma(close, 200)
hh    = ta.highest(high, len)[1]
atr   = ta.atr(14)
buy   = close > hh and close > trend and volume > 1.3 * ta.sma(volume, 50)
if buy and strategy.position_size == 0
    strategy.entry("Long", strategy.long)
    strategy.exit("Exit", "Long", stop=close - 2 * atr, limit=close + 6 * atr)
// Leave early when the trend breaks
if ta.crossunder(close, ta.ema(close, 20))
    strategy.close("Long")
plot(trend, "200-day average", color=color.gray)
"""


def wilder_atr(h, l, c, n=14):
    h, l, c = (np.asarray(x, float) for x in (h, l, c))
    out = np.full(len(c), np.nan)
    if len(c) <= n:
        return out
    pc = np.r_[c[0], c[:-1]]
    tr = np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc)))
    a = tr[1:n + 1].mean()
    out[n] = a
    for i in range(n + 1, len(c)):
        a = (a * (n - 1) + tr[i]) / n
        out[i] = a
    return out


class Book:
    """The simulated position and orders of one run."""

    def __init__(self, bars, tf="", smart=True, cost=0.0):
        self.b, self.tf, self.smart, self.cost = bars, tf, smart, cost
        self.intraday = tf not in ("1d", "1wk", "1mo", "")
        self.mins = TF_MINUTES.get(tf, 5)  # how long a candle lasts
        self.atr = wilder_atr(bars["high"], bars["low"], bars["close"])
        self.side = 0
        self.t = None                      # the open trade
        self.trades = []
        self.entries = {}                  # id -> waiting entry
        self.exits = {}                    # exit id -> levels
        self.closing = None
        self.sizes = []                    # position size at each candle's close, for strategy.position_size[n]
        self.capital = 100_000.0
        self.realised = 0.0
        self.entry_calls = self.skipped_shorts = 0
        self.forming = False               # the last candle has not closed: what the script asks for on it can still change

    # -- what the script can read
    def value(self, nm, i):
        px = self.b["close"][i]
        open_pl = self.side * (px - self.t["p_in"]) if self.t else 0.0
        wins = sum(1 for t in self.trades if t["R"] > 0)
        return {"strategy.position_size": float(self.side), "strategy.position_avg_price": self.t["p_in"] if self.t else None,
                "strategy.opentrades": 1 if self.t else 0, "strategy.closedtrades": len(self.trades), "strategy.wintrades": wins,
                "strategy.losstrades": len(self.trades) - wins, "strategy.netprofit": self.realised, "strategy.openprofit": open_pl,
                "strategy.equity": self.capital + self.realised + open_pl, "strategy.initial_capital": self.capital,
                "strategy.position_entry_name": self.t["id"] if self.t else ""}[nm]

    # -- orders
    def entry(self, i, oid, side, limit=None, stop=None):
        self.entry_calls += 1
        if side < 0 and not self.intraday:
            self.skipped_shorts += 1
            if self.side > 0:
                self.closing = "turned"
            return
        if self.side == side:
            return
        self.entries[oid] = {"side": side, "limit": limit, "stop": stop, "at": i}

    def exit(self, i, oid, source=None, stop=None, limit=None, loss=None, profit=None, trail_price=None, trail_points=None, trail_offset=None):
        self.exits[oid] = {"at": i, "from": source, "stop": stop, "limit": limit, "loss": loss, "profit": profit, "trail_price": trail_price,
                           "trail_points": trail_points, "trail_offset": trail_offset}

    def close(self, why="script"):
        if self.t or self.entries:
            self.closing = why

    def cancel(self, oid=None):
        if oid is None:
            self.entries.clear()
        else:
            self.entries.pop(oid, None)

    # -- one candle
    def minute(self, i):
        return int((self.b["time"][i] + 19800) % 86400 // 60)

    def day(self, i):
        return int((self.b["time"][i] + 19800) // 86400)

    def bar(self, i):
        """Fill what was waiting, on candle i, before the script sees it."""
        o, h, l = self.b["open"][i], self.b["high"][i], self.b["low"][i]
        mins = self.minute(i)
        if self.intraday and i and self.day(i) != self.day(i - 1):
            self.entries.clear()                                    # yesterday's intraday orders are gone
            if self.t:
                self._out(i - 1, self.b["close"][i - 1], "end of day")
        if self.closing:
            if self.t:
                self._out(i, o, self.closing)
            self.closing = None
        if self.t and self.intraday and mins >= SQUARE_OFF:         # the candle that ends at 15:15 is missing
            self._out(i, o, "15:15 square-off")
        if self.t:
            self._protect(i, o, h, l)
        for oid, e in list(self.entries.items()):
            if self.intraday and mins >= LAST_ENTRY:
                self.entries.clear()
                break
            px, s = self._reached(e, o, h, l), e["side"]
            if px is None:
                continue
            del self.entries[oid]
            if self.side == s:
                continue
            if self.t:
                self._out(i, px, "turned")
            self._in(i, px, s, oid)
            # bought at the open, the whole candle comes after it; after an entry inside the candle only the stop side is
            # certain, so the target waits for the next candle
            if px == o:
                self._protect(i, px, h, l, entered=True, whole=True)
            else:
                self._protect(i, px, h if s < 0 else px, l if s > 0 else px, entered=True)
        if self.t and self.intraday and mins + self.mins >= SQUARE_OFF:        # the candle that ends at 15:15
            self._out(i, self.b["close"][i], "15:15 square-off")

    @staticmethod
    def _reached(e, o, h, l):
        s, lim, stp = e["side"], e["limit"], e["stop"]
        if lim is None and stp is None:
            return o
        if stp is not None and s * (o - stp) >= 0:
            return o
        if lim is not None and s * (o - lim) <= 0:
            return o
        if stp is not None and (h >= stp if s > 0 else l <= stp):
            return stp
        if lim is not None and (l <= lim if s > 0 else h >= lim):
            return lim
        return None

    def _in(self, i, px, side, oid):
        self.side = side
        self.t = {"id": oid, "i": i, "p_in": px, "side": side, "best": px, "stop": None, "first": None, "risk": None, "target": None}

    def levels(self, i):
        """The script's own stop and target for the open trade."""
        t, s = self.t, self.side
        stops, targets = [], []
        for e in self.exits.values():
            if e["from"] not in (None, t["id"]):
                continue
            if e["stop"] is not None:
                stops.append(e["stop"])
            if e["loss"] is not None:
                stops.append(t["p_in"] - s * e["loss"] * TICK)
            if e["limit"] is not None:
                targets.append(e["limit"])
            if e["profit"] is not None:
                targets.append(t["p_in"] + s * e["profit"] * TICK)
            start = e["trail_price"] if e["trail_price"] is not None else (t["p_in"] + s * e["trail_points"] * TICK if e["trail_points"] is not None else None)
            if start is not None and s * (t["best"] - start) >= 0:
                stops.append(t["best"] - s * (e["trail_offset"] if e["trail_offset"] is not None else e["trail_points"] or 0) * TICK)
        stops = [x for x in stops if s * (t["p_in"] - x) > 0 or s * (t["best"] - x) > 0]
        return (max(stops) if s > 0 else min(stops)) if stops else None, (min(targets) if s > 0 else max(targets)) if targets else None

    def _protect(self, i, o, h, l, entered=False, whole=False):
        t, s = self.t, self.side
        own, target = self.levels(i)
        a = self.atr[i - 1] if i and math.isfinite(self.atr[i - 1]) else None
        if t["first"] is None:
            first = own
            if (first is None or s * (t["p_in"] - first) <= 0) and a:
                first = t["p_in"] - s * FIRST_STOP_ATR * a
                t["guessed"] = own is None
            if first is not None and s * (t["p_in"] - first) > 0:
                t["first"], t["risk"] = first, abs(t["p_in"] - first)
                if self.smart:
                    t["stop"] = first
        stop = own
        if self.smart and t["stop"] is not None:
            stop = t["stop"] if own is None else (max(own, t["stop"]) if s > 0 else min(own, t["stop"]))
        t["now"], t["target"] = stop, target
        if stop is not None:
            if not entered and s * (o - stop) <= 0:
                return self._out(i, o, self._why(stop, own))
            if s * ((l if s > 0 else h) - stop) <= 0:
                return self._out(i, stop, self._why(stop, own))
        if target is not None and (not entered or whole):
            if s * (o - target) >= 0:
                return self._out(i, o, "target")
            if s * ((h if s > 0 else l) - target) >= 0:
                return self._out(i, target, "target")
        t["best"] = max(t["best"], h) if s > 0 else min(t["best"], l)
        if self.smart and t["risk"]:
            t["stop"] = TRAIL.move(s, t["p_in"], t["risk"], t["stop"], t["best"], self.atr[i], self.cost)

    def _why(self, stop, own):
        t = self.t
        return "trail" if self.smart and t["stop"] == stop and stop != t["first"] and stop != own else "stop"

    def _row(self, i, px, why, status):
        t = self.t
        g = t["side"] * (px / t["p_in"] - 1) - self.cost
        risk = (t["risk"] or t["p_in"] * 0.02) / t["p_in"]
        return {"side": t["side"], "t_in": int(self.b["time"][t["i"]]), "p_in": round(t["p_in"], 2),
                "stop": round(t["first"], 2) if t["first"] is not None else None, "target": round(t["target"], 2) if t["target"] is not None else None,
                "t_out": int(self.b["time"][i]), "p_out": round(px, 2), "R": round(g / risk, 2), "pct": round(g * 100, 2),
                "days": i - t["i"] + 1, "reason": why, "status": status, "name": t["id"], "bar": t["i"]}

    def _out(self, i, px, why):
        r = self._row(i, px, why, "CLOSED")
        self.realised += self.capital * r["pct"] / 100
        self.trades.append(r)
        gone = self.t["id"]
        self.side, self.t = 0, None
        # exits set on the last candle for another entry (the trade is being turned round) are kept for it
        self.exits = {k: e for k, e in self.exits.items() if e["at"] >= i - 1 and e["from"] not in (None, gone)}

    def end_bar(self, i):
        self.sizes.append(float(self.side))

    # -- the result
    def result(self):
        n = len(self.b["close"])
        out = list(self.trades)
        state = {"state": "NONE"}
        last = n - 1
        if self.t:
            row = self._row(last, self.b["close"][last], "open", "OPEN")
            t = self.t
            if self.smart and t["stop"] is not None:
                row.update(trail=round(t["stop"], 2), trail_note=TRAIL.note(t["side"], t["p_in"], t["risk"], t["stop"], t["best"]))
            out.append(row)
            state = {"state": "OPEN", **{k: row.get(k) for k in ("side", "p_in", "stop", "target", "trail", "trail_note")}}
            if self.closing and not self.forming:
                state["leave"] = True
        for oid, e in self.entries.items():
            if self.forming and e["at"] == last:
                continue                       # wait for the close, as every other system here does
            if e["side"] == self.side or (self.intraday and self.minute(last) + self.mins >= LAST_ENTRY):
                continue                       # the next candle is too late for an entry: the order will never be filled
            a = self.atr[last] if math.isfinite(self.atr[last]) else None
            px = e["stop"] if e["stop"] is not None else e["limit"] if e["limit"] is not None else self.b["close"][last]
            probe = Book(self.b, self.tf, self.smart, self.cost)
            probe._in(last, px, e["side"], oid)
            probe.exits = dict(self.exits)
            own, target = probe.levels(last)
            stop = own if own is not None and e["side"] * (px - own) > 0 else px - e["side"] * FIRST_STOP_ATR * a if a else None
            row = {"side": e["side"], "t_in": int(self.b["time"][last]) + (86400 if not self.intraday else 0), "p_in": round(px, 2),
                   "stop": round(stop, 2) if stop is not None else None, "target": round(target, 2) if target is not None else None,
                   "status": "SIGNAL", "name": oid, "bar": last, "waits": e["stop"] is not None or e["limit"] is not None}
            out.append(row)
            state = {"state": "SIGNAL", **{k: row.get(k) for k in ("side", "p_in", "stop", "target", "waits")}}
            break
        return {"trades": out, "state": state, "summary": summary(self.trades), "recent": summary([t for t in self.trades if t["bar"] >= n * 0.7]),
                "days_held": [t["days"] for t in self.trades], "skipped_shorts": self.skipped_shorts}


def summary(trades):
    rs = [t["R"] for t in trades]
    return {"n": len(rs), "win": round(100 * sum(r > 0 for r in rs) / len(rs), 1) if rs else None,
            "avgR": round(sum(rs) / len(rs), 3) if rs else None, "totR": round(sum(rs), 1), "pct": round(sum(t["pct"] for t in trades), 1)}
