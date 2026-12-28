"""Targets and trailing stops, the same rules everywhere: paper trades, the Top 10 calls, a stock's own plan and the PDF.

Targets: a list of {"price", "percent"}, nearest first, any number up to MAX_TARGETS. The percents say how much of the
position is sold at each; under 100 leaves a part that only the stop ends.

A trail: {"mode", "value", "by", "start", "start_r"}
    off      the stop stays
    smart    lab/trail.py: waits for 1.5R, then follows by ATRs (always starts by its own rule)
    percent  `value` percent behind the best price
    rupees   `value` rupees behind the best price
    atr      `value` x ATR(14) behind the best price
    step     for every `value` R gained the stop moves up by `by` R
    candle   one price step beyond the low (short: high) of the last `value` finished candles
`start`: "now", "r" (after +`start_r` R) or "t1" (once target 1 is filled). R is the distance from the entry to the first
stop. A trailing stop only ever tightens. Candles are 15 minutes for an intraday trade and a day for an end-of-day one."""
import math

from lab import trail as SMART

MAX_TARGETS = 10
MODES = ("off", "smart", "percent", "rupees", "atr", "step", "candle")
AFTER_T1 = ("leave", "entry", "step")          # the stop once a target fills: stays, to the entry plus costs, or to the target before
DEFAULTS = {"intraday": {"percent": 1.0, "atr": 2.0, "step": 1.0, "by": 0.5, "candle": 2, "start_r": 1.0},
            "eod": {"percent": 6.0, "atr": 3.0, "step": 1.0, "by": 0.5, "candle": 5, "start_r": 1.5}}
SPLITS = {1: [100], 2: [50, 50], 3: [40, 30, 30]}


def _num(v, what):
    if isinstance(v, bool):
        raise ValueError(f"{what} must be a number.")
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be a number.") from None
    if not math.isfinite(x) or x <= 0:
        raise ValueError(f"{what} must be more than 0.")
    return x


def plain(v):
    """A price in words: every rupee and paisa of it (":g" keeps six digits only, so 143500.55 became 143501)."""
    return f"{v:.4f}".rstrip("0").rstrip(".")


def split(n):
    """The usual share of the position for each of n targets, in percent (they add up to 100)."""
    if n in SPLITS:
        return list(SPLITS[n])
    if n < 1:
        return []
    base = [100 // n] * n
    base[0] += 100 - sum(base)
    return base


def targets(raw, sgn, entry, stop=None, first=1, used=0.0, ref="the entry"):
    """The targets as saved: checked, in order, with a percent each. sgn 1 long, -1 short. Raises ValueError naming the box.
    For a trade with targets already hit: `first` is the number of the first one here, `used` the percent already sold, and
    `entry` the price they are measured from now, called `ref`."""
    rows = [t for t in (raw or []) if t not in (None, "") and not (isinstance(t, dict) and t.get("price") in (None, ""))]
    if len(rows) + first - 1 > MAX_TARGETS:
        raise ValueError(f"At most {MAX_TARGETS} targets.")
    out, last = [], entry
    for i, t in enumerate(rows, first):
        d = t if isinstance(t, dict) else {"price": t}
        px = round(_num(d.get("price"), f"Target {i}"), 2)
        if last is not None and sgn * (px - last) <= 0:
            than = ref if i == first else f"target {i - 1}"
            raise ValueError(f"Target {i} must be {'above' if sgn > 0 else 'below'} {than} ({plain(last)}).")
        pct = d.get("percent")
        out.append({"price": px, "percent": None if pct in (None, "") else round(_num(pct, f"Target {i}'s share"), 2)})
        last = px
    if out and any(t["percent"] is None for t in out):
        if any(t["percent"] is not None for t in out):
            raise ValueError("Give every target a share in percent, or none of them.")
        for t, p in zip(out, split(len(out))):
            t["percent"] = round(p * (100 - used) / 100, 2) if used else float(p)
        out[0]["percent"] = round(out[0]["percent"] + 100 - used - sum(t["percent"] for t in out), 2)
    total = used + sum(t["percent"] for t in out)
    if total > 100.01:
        raise ValueError(f"The targets' shares add up to {total:g}%: at most 100%.")
    if out and total < 99.99 and stop is None:
        raise ValueError("Shares under 100% leave a part without a target: give a stop loss for it.")
    return out


def stop_ok(sgn, entry, stop):
    """A new trade's stop: on the losing side of the entry."""
    if stop is not None and entry is not None and sgn * (entry - stop) <= 0:
        raise ValueError(f"The stop loss must be {'below' if sgn > 0 else 'above'} the entry ({plain(entry)}).")


def quantities(qty, tg):
    """Whole shares for each target. With fewer shares than targets the nearest get one each; what is left over after the
    percents (a total under 100) stays with the stop."""
    if not tg or qty <= 0:
        return [0] * len(tg)
    if qty < len(tg):
        return [1 if i < qty else 0 for i in range(len(tg))]
    want = [qty * t["percent"] / 100 for t in tg]
    out = [int(w + 1e-9) for w in want]
    total = min(qty, int(sum(want) + 1e-6)) if sum(t["percent"] for t in tg) < 99.99 else qty
    for i in sorted(range(len(tg)), key=lambda i: (-(want[i] - out[i]), i))[:max(0, total - sum(out))]:
        out[i] += 1
    return out


def trail(raw, stop=None, kind="eod"):
    """A trail as saved, checked. True and False (older trades) are smart and off. kind: "intraday" or "eod"."""
    if raw is None or raw is False:
        return {"mode": "off"}
    if raw is True:
        return {"mode": "smart"}
    d = {"mode": raw} if isinstance(raw, str) else raw
    if not isinstance(d, dict) or d.get("mode") not in MODES:
        raise ValueError("The trailing stop must be one of: " + ", ".join(MODES) + ".")
    mode, df = d["mode"], DEFAULTS["intraday" if kind == "intraday" else "eod"]
    if mode in ("off", "smart"):
        return {"mode": mode}
    if stop is None:
        raise ValueError("Give a stop loss first: this trailing stop is measured from it.")
    v = d.get("value")
    if v in (None, ""):
        if mode == "rupees":
            raise ValueError("Give the trailing distance in rupees.")
        v = df[mode]
    v = _num(v, "The trailing distance")
    out = {"mode": mode, "value": round(v, 4)}
    if mode == "percent" and v > 20:
        raise ValueError("A trailing stop of more than 20% protects nothing: give 20 or less.")
    if mode == "atr" and v > 20:
        raise ValueError("Give at most 20 ATR.")
    if mode == "candle":
        if v != int(v) or v > 50:
            raise ValueError("Give a whole number of candles, 1 to 50.")
        out["value"] = int(v)
    if mode == "step":
        by = _num(d.get("by") if d.get("by") not in (None, "") else df["by"], "The step's move")
        if by > v:
            raise ValueError("The stop cannot move by more than the gain it follows.")
        out["by"] = round(by, 4)
    start = d.get("start") or "r"
    if start not in ("now", "r", "t1"):
        raise ValueError('The trail starts "now", after a gain ("r") or after target 1 ("t1").')
    out["start"] = start
    if start == "r":
        out["start_r"] = round(_num(d.get("start_r") if d.get("start_r") not in (None, "") else df["start_r"], "The gain it starts after"), 4)
    return out


def warnings(cfg, entry, stop, atr=None, cost=0.0):
    """What to know about a trail that is allowed but close."""
    m, out = cfg.get("mode"), []
    gap = {"percent": lambda: entry * cfg["value"] / 100, "rupees": lambda: cfg["value"],
           "atr": lambda: cfg["value"] * atr if atr else None}.get(m, lambda: None)()
    if gap and atr and gap < 0.5 * atr:
        out.append("This trails closer than half of a usual candle's move: expect it to end the trade early.")
    if gap and cost and gap < entry * cost:
        out.append("This trails closer than the trade's own charges.")
    return out


def tick(price):
    from .plan import tick as t
    return t(price)


def tighter(sgn, a, b):
    """The stop nearer to the price of the two; None counts as no stop."""
    if a is None or b is None:
        return b if a is None else a
    return max(a, b) if sgn > 0 else min(a, b)


def away(price, sgn):
    """A stop rounded to NSE's price steps, away from the price (long down, short up)."""
    st = tick(price)
    n = price / st
    return round((math.floor(n + 1e-9) if sgn > 0 else math.ceil(n - 1e-9)) * st, 2)


def even(entry, sgn, cost):
    """The entry plus what the trade costs, rounded so that a stop there really covers it (long up, short down)."""
    return away(entry * (1 + sgn * cost), -sgn)


def started(cfg, sgn, entry, risk, best, t1_done=False):
    s = cfg.get("start", "now")
    if s == "t1":
        return bool(t1_done)
    if s == "r":
        return bool(risk) and sgn * (best - entry) / risk >= cfg["start_r"] - 1e-9
    return True


def move(cfg, sgn, entry, risk, stop, best, atr=None, cost=0.0, t1_done=False, extreme=None):
    """The stop after `best`, the best price seen since the entry. Never looser than `stop`. `extreme`: the lowest low (short:
    highest high) of the last `value` finished candles, for the candle mode. The caller uses the answer from its next
    check on, never for the prices that produced it."""
    m = cfg.get("mode", "off")
    if m == "off" or not risk or risk <= 0:
        return stop
    if m == "smart":
        new = SMART.move(sgn, entry, risk, stop, best, atr, cost)
        if new is None or new == stop:
            return stop
        ev = even(entry, sgn, cost)
        return tighter(sgn, stop, tighter(sgn, away(new, sgn), ev)) if sgn * (best - ev) > 0 else stop
    if not started(cfg, sgn, entry, risk, best, t1_done):
        return stop
    v = cfg["value"]
    if m == "percent":
        new = best * (1 - sgn * v / 100)
    elif m == "rupees":
        new = best - sgn * v
    elif m == "atr":
        if not atr or not math.isfinite(atr) or atr <= 0:
            return stop
        new = best - sgn * v * atr
    elif m == "step":
        n = math.floor(sgn * (best - entry) / risk / v + 1e-9)
        if n < 1:
            return stop
        new = entry - sgn * risk + sgn * n * cfg["by"] * risk
    else:
        if extreme is None or not math.isfinite(extreme):
            return stop
        new = extreme - sgn * tick(extreme)
    return tighter(sgn, stop, away(new, sgn)) if new > 0 else stop


def after_target(choice, sgn, entry, risk, stop, tg, filled, cost=0.0):
    """The stop once `filled` targets (a count, nearest first) are done. "entry": to the entry plus costs, only when target 1
    is at least 1R away; "step": to the target before the last filled one (after target 1: the entry plus costs)."""
    if choice == "leave" or filled < 1 or not tg:
        return stop
    if choice == "step" and filled >= 2:
        return tighter(sgn, stop, away(tg[filled - 2]["price"], sgn))
    if not risk or sgn * (tg[0]["price"] - entry) < risk - 1e-9:
        return stop
    return tighter(sgn, stop, even(entry, sgn, cost))


def words(cfg, kind="eod"):
    """The trail in plain words, for a row, a tooltip and the PDF."""
    m = cfg.get("mode", "off")
    if m == "off":
        return "Stop stays where it is"
    if m == "smart":
        return "Smart trailing stop: from +1.5R, 4 to 2.5 ATR behind the best price"
    c = "15-minute" if kind == "intraday" else "daily"
    v = cfg["value"]
    what = {"percent": f"{v:g}% behind the best price", "rupees": f"₹{plain(v)} behind the best price", "atr": f"{v:g} ATR behind the best price",
            "step": f"up {cfg.get('by', 0):g}R for every {v:g}R gained",
            "candle": f"beyond the last {v:g} finished {c} candle{'' if v == 1 else 's'}"}[m]
    s = {"now": "from the start", "t1": "once target 1 is hit"}.get(cfg.get("start"), f"after +{cfg.get('start_r', 0):g}R")
    return f"Trails {what}, {s}"
