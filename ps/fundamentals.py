"""Company figures for screeners, from NSE's quote page and quarterly filings: market cap, PE, EPS, sales, profit and their
growth. Kept a week for each stock. Fetched only for the screeners that ask for them, one stock at a time.

NSE gives no dependable return on equity, book value, debt, dividend or promoter holding, so those are not offered."""
import datetime as dt
import json
import threading
import time

from . import data as D
from . import files

KEEP = 7 * 86400
PAUSE = 0.35
WORKERS = 3
STATE = {"running": False, "done": 0, "total": 0}
_MEM, _LOCK = {}, threading.Lock()


def _path(sym):
    return D.DIR / "fundamentals" / (sym.replace("&", "_and_") + ".json")


def cached(sym):
    """What is kept for a stock, or None. However old: an old figure is better than none until it is fetched again."""
    hit = _MEM.get(sym)
    if hit is None:
        try:
            hit = _MEM[sym] = json.loads(_path(sym).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    return hit


def fetch(sym):
    from lab import research as R
    from sx import universe as U
    q = U.quote(sym)
    try:
        quarters = R.quarters(sym)
    except Exception:
        quarters = (cached(sym) or {}).get("quarters") or []
    price = q.get("ltp")
    if not q.get("mcap") and not quarters:
        raise OSError(f"NSE gave no figures for {sym}")          # not kept: asked again next time
    d = {"fetched": time.time(), "shares": q["mcap"] / price if q.get("mcap") and price else None,
         "float_shares": q["ffmc"] / price if q.get("ffmc") and price else None, "pe": q.get("pe"), "sector_pe": q.get("sector_pe"),
         "delivery": q.get("delivery"), "price": price, "quarters": quarters}
    p = _path(sym)
    p.parent.mkdir(parents=True, exist_ok=True)
    files.write(p, json.dumps(d))
    _MEM[sym] = d
    return d


def stale(symbols):
    now = time.time()
    return [s for s in symbols if now - (cached(s) or {}).get("fetched", 0) > KEEP]


def prefetch(symbols, log=print, fetch_fn=None):
    """Bring the figures of these stocks up to date, one by one. One run at a time."""
    todo = stale(symbols)
    if not todo:
        return 0
    with _LOCK:
        if STATE["running"]:
            return 0
        STATE.update(running=True, done=0, total=len(todo))
    got = fails = 0
    guard = threading.Lock()

    def one(s):
        nonlocal got, fails
        if fails >= 8:                               # NSE or the internet is not answering: the rest is left for another time
            return
        try:
            (fetch_fn or fetch)(s)
            with guard:
                got, fails = got + 1, 0
        except Exception:
            with guard:
                fails += 1
        STATE["done"] += 1
        time.sleep(PAUSE)
    try:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(WORKERS) as ex:
            list(ex.map(one, todo))
    finally:
        STATE["running"] = False
    log(f"company figures: {got} of {len(todo)} stocks fetched")
    return got


def in_background(symbols, log=print):
    if stale(symbols) and not STATE["running"]:
        threading.Thread(target=prefetch, args=(list(symbols), log), daemon=True, name="ps:fundamentals").start()


def _run_of(q, end, n):
    """The n quarters ending just before index `end`, if each follows the one before by about three months (NSE may lack one)."""
    if end < n or end > len(q):
        return None
    part = q[end - n:end]
    try:
        days = [(dt.date.fromisoformat(b["date"]) - dt.date.fromisoformat(a["date"])).days for a, b in zip(part, part[1:])]
    except (KeyError, ValueError):
        return None
    return part if all(80 <= x <= 100 for x in days) else None


def _quarter(d, key, ago):
    """One quarter, `ago` quarters before the newest; None if a quarter between is missing from NSE's filings."""
    q = d.get("quarters") or []
    run = _run_of(q, len(q), ago + 1)
    return run[0][key] if run and ago < len(q) else None


def _year(d, key, ago):
    """The four quarters ending `ago` years before the newest."""
    q = d.get("quarters") or []
    run = _run_of(q, len(q) - 4 * ago, 4)
    part = [x[key] for x in run] if run else []
    return sum(part) if len(part) == 4 and None not in part else None


def value(sym, kind, per, ago, close):
    """One figure. per: "q" for a quarter, "y" (also the plain "latest") for the last four quarters. Money in rupees crore."""
    d = cached(sym)
    if d is None:
        return None
    px = close or d.get("price")
    money = {"f_sales": "income", "f_profit": "profit", "f_pbt": "pbt", "f_eps": "eps"}
    one = lambda key, back: _quarter(d, key, back) if per == "q" else _year(d, key, back)
    if kind in money:
        return one(money[kind], ago)
    if kind in ("f_sales_growth", "f_profit_growth"):
        key = "income" if kind == "f_sales_growth" else "profit"
        if per == "q":
            now, then = one(key, ago), one(key, ago + 4)
        else:                                   # NSE often has only seven quarters: the latest ones against the same ones a year before
            q = d.get("quarters") or []
            end = len(q) - 4 * ago
            ok = lambda i: _run_of(q, end - i, 5) is not None                          # the quarter and the one a year before, nothing missing between
            pairs = [(q[end - 1 - i][key], q[end - 5 - i][key]) for i in range(4) if end - 5 - i >= 0 and ok(i)]
            pairs = [(a, b) for a, b in pairs if a is not None and b is not None]
            now, then = (sum(a for a, _ in pairs), sum(b for _, b in pairs)) if len(pairs) >= 3 else (None, None)
        return (now / then - 1) * 100 if now is not None and then and then > 0 else None
    if kind == "f_margin":
        p, s = one("profit", ago), one("income", ago)
        return p / s * 100 if p is not None and s else None
    if ago:
        return None                              # no history is kept of market cap, PE or delivery
    if kind in ("f_mcap", "f_ffmcap"):
        n = d.get("shares" if kind == "f_mcap" else "float_shares")
        return n * px / 1e7 if n and px else None
    if kind == "f_pe":
        if d.get("pe") and d.get("price") and px:          # NSE's own PE, moved with the price since
            return d["pe"] * px / d["price"]
        eps = _year(d, "eps", 0)
        return px / eps if eps and eps > 0 and px else None
    return d.get({"f_sector_pe": "sector_pe", "f_delivery": "delivery"}.get(kind, ""))
