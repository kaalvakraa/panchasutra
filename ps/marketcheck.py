"""The market's condition, and how it changes the suggested quantity.

Two things about the last finished day, from daily candles of Nifty 50 and India VIX:

trend   up:   Nifty above its 20-day average, and that above the 50-day one
        down: Nifty below its 20-day average, and that below the 50-day one
        mixed: anything else
VIX     high when it is in the top fifth of its own past year (250 trading days)

What follows from it (the "market_sizing" setting, on by default):

- buying while Nifty is in a downtrend: half the quantity
- selling short while VIX is high: half the quantity

Why these two and not others: four years of end-of-day signals were played out with its own plan (see
docs/reports/market_check.md). Shorts did clearly worse while VIX was high. Longs did slightly worse in a downtrend,
which is weak evidence, so that rule is caution more than proof. Longs did not do worse while VIX was high, so buying
is not cut then. Neither rule turns a losing filter into a winning one: this limits risk, it does not find trades.

The scans, their hits and the Top 10's order never change, and the signal ledger keeps every plan at its full size,
with the market's condition next to it, so the app's own record can prove or refute these rules.

Without fresh prices for Nifty the condition is "not known" and nothing is changed."""
import datetime as dt
import threading
import time

from lab import regime as RG
from sm import market as M

from . import data as D

SYMS = ("NIFTY", "INDIAVIX")
VIX_HIGH = 80.0            # percent of the past year's days with a lower VIX
FACTOR = 0.5               # the share of the usual quantity for a trade against the market
NEED = RG.YEAR + 10        # daily candles wanted of each
BEHIND = 1                 # finished sessions the prices may lag behind before the condition is "not known"
WORD = {"up": "Nifty rising", "down": "Nifty falling", "mixed": "Nifty mixed"}
_MEM = {"key": None, "st": None}
_LOCK = threading.Lock()
_RUN = {"done": None, "tried": 0.0}


def _closed(df, now, sym=None):
    """Finished daily candles only: today's counts once the market has shut."""
    if df is None or not len(df):
        return None
    if now.hour * 60 + now.minute < 15 * 60 + 30 or (sym and not D.whole_day(sym, "1d", now.date())):
        while len(df) and df.index[-1].date() >= now.date():
            df = df.iloc[:-1]
    return df if len(df) else None


def _last_session(now):
    """The newest day whose session is over."""
    d = now.date()
    if now.hour * 60 + now.minute < 15 * 60 + 30:
        d -= dt.timedelta(days=1)
    for _ in range(15):
        if M.is_trading_day(d):
            break
        d -= dt.timedelta(days=1)
    return d


def _behind(day, now):
    """How many finished sessions came after `day`."""
    n, d = 0, _last_session(now)
    while d > day and n < 10:
        n += M.is_trading_day(d)
        d -= dt.timedelta(days=1)
    return n


def _unknown(why):
    side = {"factor": 1.0, "why": None}
    return {"known": False, "text": f"Market condition not known: {why}", "trend": None, "vix_high": None, "as_of": None,
            "long": dict(side), "short": dict(side)}


def judge(trend, vix_high):
    """What the condition means for each side: {"factor", "why"}."""
    lng = {"factor": FACTOR, "why": "Nifty is in a downtrend"} if trend == "down" else {"factor": 1.0, "why": None}
    sht = {"factor": FACTOR, "why": "VIX is high"} if vix_high else {"factor": 1.0, "why": None}
    return lng, sht


def state(now=None):
    """The market's condition at the last close (kept until the stored prices or the day change)."""
    now = now or M.now_ist()
    n, v = _closed(D._load("NIFTY", "1d"), now, "NIFTY"), _closed(D._load("INDIAVIX", "1d"), now, "INDIAVIX")
    key = tuple((len(x), str(x.index[-1]), float(x["close"].iloc[-1])) if x is not None else None for x in (n, v)) + (_last_session(now),)
    with _LOCK:
        if _MEM["key"] != key:
            _MEM.update(key=key, st=_work_out(n, v, now))
        st = dict(_MEM["st"])
    st["sizing"] = _sizing()
    return st


def _work_out(n, v, now):
    if n is None or len(n) < 60:
        return _unknown("Nifty's daily prices are not downloaded yet")
    day = n.index[-1].date()
    if _behind(day, now) > BEHIND:
        return _unknown(f"Nifty's prices are from {day:%d %b %Y}")
    if v is not None and _behind(v.index[-1].date(), now) > BEHIND:
        v = None                                         # the trend still counts without it
    r = RG.daily(n, v).iloc[-1]
    trend = "up" if r["n_up"] else "down" if r["n_dn"] else "mixed"
    vix = None if r["vix"] != r["vix"] else round(float(r["vix"]), 2)
    pct = None if r["vix_pct"] != r["vix_pct"] else round(float(r["vix_pct"]))
    high = None if pct is None else pct >= VIX_HIGH
    lng, sht = judge(trend, high)
    word = WORD[trend] + ("" if len(n) < 200 else ", below its 200-day average" if r["n_below200"] else ", above its 200-day average")
    text = word + (" · VIX not known" if vix is None else f" · VIX {vix:.1f}" + ("" if high is None else " (high)" if high else " (normal)"))
    return {"known": True, "text": text, "trend": trend, "nifty": round(float(n["close"].iloc[-1]), 2), "below_200": bool(r["n_below200"]),
            "vix": vix, "vix_pct": pct, "vix_high": high, "as_of": day.isoformat(),
            "as_of_text": f"{day.day} {day:%b}", "long": lng, "short": sht}


def _sizing():
    from . import scanner as SC
    return bool(SC.settings().get("market_sizing", True))


def sized(plan, st):
    """The plan as the screens show it: for a trade against the market, half the quantity (or only the note, with the
    setting off). The plan it was made from is left as it is."""
    if not plan or not st or not st.get("known"):
        return plan
    s = st["short" if plan.get("side") == "sell" else "long"]
    if not s["why"]:
        return plan
    p = dict(plan)
    if not st.get("sizing") or not p.get("qty"):
        p["market_note"] = f"Against the market: {s['why']}"
        return p
    q = max(1, int(p["qty"] * s["factor"]))
    p.update(qty_full=p["qty"], qty=q, risk_rupees=round(q * p["risk"], 2), capital_needed=round(q * p["entry"], 2),
             market_note=f"Half the usual {plan['qty']}: {s['why']}")
    if p.get("risk_of_capital_pct") is not None:
        p["risk_of_capital_pct"] = round(p["risk_of_capital_pct"] * s["factor"], 3)
    return p


def brief(st):
    """What the signal ledger keeps next to each signal, or None."""
    return {k: st[k] for k in ("trend", "vix_high", "as_of")} if st and st.get("known") else None


# ----------------------------------------------------------------------------- keeping the two price series fresh
def refresh(log=print, fetch=None, now=None):
    """Nifty's and VIX's daily candles from Yahoo: the past two years when there are too few, else the past month."""
    now = now or M.now_ist()
    ok = True
    for s in SYMS:
        d = D._load(s, "1d")
        short = d is None or len(d) < NEED or (now.date() - d.index[-1].date()).days > 25
        ok = bool((fetch or D.fetch)(s, "1d", "2y" if short else "1mo", log=log)) and ok
    return ok


def due(now=None, clock=time.time):
    """Once in the morning, and once after the close. A failed download is tried again after 20 minutes."""
    now = now or M.now_ist()
    slot = (now.date(), now.hour * 60 + now.minute >= 15 * 60 + 45)
    return slot if _RUN["done"] != slot and clock() - _RUN["tried"] >= 1200 else None


def run(log=print):
    while True:
        try:
            slot = due()
            if slot:
                _RUN["tried"] = time.time()
                if refresh(log=log):
                    _RUN["done"] = slot
        except Exception as e:
            log(f"panchasutra: market condition: {e}")
        time.sleep(30)
