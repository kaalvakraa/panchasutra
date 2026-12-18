"""Paper trading: pretend trades at real prices. Nothing here ever sends an order to a broker.

A trade starts as an order: buy or sell a quantity at the market price (it fills at once) or at a price (it waits
until the price gets there). It can carry a stop and a target; when the price reaches either, the trade closes by
itself. Intraday trades close at 15:20 IST; delivery trades stay open until you close them.

Prices come from your broker's feed when one is connected (streamed or polled, see lab.prices), otherwise from
Yahoo's delayed quote, refreshed every 15 seconds for the stocks you hold or look at. A loop checks every second.
Everything is kept in data/ps/paper.json on this computer."""
import json
import os
import re
import threading
import time
import urllib.parse

from sm import market as M

from . import data as D

PATH = M.DATA / "ps" / "paper.json"
_LOCK = threading.RLock()
_STATE = {"doc": None}
_QUOTES = {}                  # symbol -> {"ltp", "prev", "t", "src": "delayed"} from Yahoo
_WATCH = {}                   # symbol -> time it was last looked at (kept fresh for 90 seconds)
_LOOP = {"thread": None, "last_yahoo": {}, "restream_at": 0.0, "reconnect_at": 0.0}
SQUARE_OFF = (15, 20)          # intraday trades close at 15:20 IST
YAHOO_EVERY = 15.0            # seconds between delayed quotes of one stock
SYMBOL = re.compile(r"^[A-Z0-9][A-Z0-9&_-]{0,24}$")
DEFAULTS = {"capital": 100000.0, "risk_pct": 1.0}


def _now():
    return time.time()


def _iso(t=None):
    return M.now_ist().strftime("%Y-%m-%d %H:%M:%S") if t is None else time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))


# ----------------------------------------------------------------------------- storage
def _blank():
    return {"settings": dict(DEFAULTS), "trades": [], "next_id": 1}


def _doc():
    with _LOCK:
        if _STATE["doc"] is None:
            try:
                d = json.loads(PATH.read_text())
                if not isinstance(d, dict) or not isinstance(d.get("trades"), list):
                    d = _blank()
            except (OSError, ValueError):
                d = _blank()
            d.setdefault("settings", dict(DEFAULTS))
            d.setdefault("next_id", 1 + max([t.get("id", 0) for t in d["trades"]] or [0]))
            _STATE["doc"] = d
        return _STATE["doc"]


def _save():
    with _LOCK:
        PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(_STATE["doc"], indent=1))
        os.replace(tmp, PATH)


def settings():
    return dict(_doc()["settings"])


def set_settings(body):
    with _LOCK:
        s = _doc()["settings"]
        if "capital" in body:
            c = _num(body["capital"], "capital")
            if not 1000 <= c <= 1e10:
                raise ValueError("Capital must be from Rs 1,000 to Rs 1,000 crore.")
            s["capital"] = c
        if "risk_pct" in body:
            r = _num(body["risk_pct"], "risk per trade")
            if not 0.05 <= r <= 10:
                raise ValueError("Risk per trade must be from 0.05% to 10%.")
            s["risk_pct"] = r
        _save()
        return dict(s)


def reset():
    with _LOCK:
        s = _doc()["settings"]
        _STATE["doc"] = _blank()
        _STATE["doc"]["settings"] = s
        _save()


# ----------------------------------------------------------------------------- prices
def _an():
    try:
        from lab import prices as AN
        return AN
    except Exception:
        return None


def broker_quote(sym):
    AN = _an()
    if AN is None or not AN.enabled():
        return None
    v = AN.HUB.get(sym)
    if not v or not v.get("ltp"):
        return None
    return {"ltp": float(v["ltp"]), "prev": v.get("prev"), "t": v.get("t") or _now(), "src": "live" if v.get("src") == "stream" else "polled"}


def _yahoo(sym):
    y = urllib.parse.quote(D.B.yahoo(sym))
    d = M.get_json(f"https://query1.finance.yahoo.com/v8/finance/chart/{y}?interval=1m&range=1d", 8)["chart"]["result"][0]
    meta = d.get("meta") or {}
    ltp = meta.get("regularMarketPrice")
    if not ltp:
        raise LookupError(f"no price for {sym}")
    return {"ltp": float(ltp), "prev": meta.get("chartPreviousClose") or meta.get("previousClose"), "t": _now(), "src": "delayed"}


def _last_close(sym):
    try:
        df = D._load(sym, "5m")
        if df is None or not len(df):
            df = D._load(sym, "1d")
        if df is None or not len(df):
            return None
        d = D._load(sym, "1d")
        prev = float(d["close"].iloc[-2]) if d is not None and len(d) > 1 else None
        return {"ltp": float(df["close"].iloc[-1]), "prev": prev, "t": df.index[-1].timestamp(), "src": "last close"}
    except Exception:
        return None


def quote(sym, fetch=False):
    """The latest price of one stock and where it came from: 'live' (your broker's stream), 'polled' (your broker,
    asked every few seconds), 'delayed' (Yahoo) or 'last close' (stored bars). With `fetch`, ask Yahoo now when
    there is no broker price and the cached one is old."""
    q = broker_quote(sym)
    if q:
        return q
    q = _QUOTES.get(sym)
    if fetch and (q is None or _now() - q["t"] > YAHOO_EVERY):
        try:
            q = _QUOTES[sym] = _yahoo(sym)
            _LOOP["last_yahoo"][sym] = _now()
        except Exception:
            pass
    return q or _last_close(sym)


def watch(sym):
    _WATCH[sym] = _now()


def quotes(symbols):
    """Prices for many stocks at once, without asking any website (for the scan screens, every second)."""
    out = {}
    for s in symbols[:600]:
        q = broker_quote(s) or _QUOTES.get(s) or _last_close(s)
        if q:
            out[s] = _public_quote(q)
    return out


def _public_quote(q):
    prev = q.get("prev")
    chg = (100.0 * (q["ltp"] - prev) / prev) if prev else None
    return {"ltp": round(q["ltp"], 2), "src": q["src"], "t": q["t"], "chg_pct": round(chg, 2) if chg is not None else None}


def feed_info():
    AN = _an()
    if AN is None or not AN.enabled():
        return {"broker": None, "text": "No broker connected: prices are Yahoo's, about 15 minutes late, refreshed every 15 seconds."}
    st = AN.STATUS
    name = AN.mode()
    streamed, limit = st.get("streamed") or 0, st.get("stream_limit") or 0
    if st.get("state") != "live":
        return {"broker": name, "state": st.get("state"), "text": f"Your broker ({name}) is {st.get('state')}; until it is live, prices are Yahoo's (delayed)."}
    txt = f"Your broker ({name}) is live. {streamed} stocks stream tick by tick" + (f" (your plan allows {limit})" if limit else "") + \
          "; the rest are asked every few seconds. Your paper trades are streamed first."
    return {"broker": name, "state": "live", "streamed": streamed, "stream_limit": limit, "polled": st.get("polled") or 0, "text": txt}


def open_symbols():
    """Stocks with an open or waiting paper trade, newest first: the broker streams these first."""
    out = []
    for t in reversed(_doc()["trades"]):
        if t["status"] in ("open", "pending") and t["symbol"] not in out:
            out.append(t["symbol"])
    return out


def _make_live(sym):
    """A new paper trade's stock: make sure the broker carries it, and streams it if there is room."""
    AN = _an()
    if AN is None or not AN.enabled():
        return
    f = AN._CUR.get("feed")
    if f is None:
        return
    now = _now()
    if sym not in getattr(f, "names", {}):
        if now - _LOOP["reconnect_at"] > 60:          # the feed's stock list is fixed when it connects
            _LOOP["reconnect_at"] = now
            AN.reconnect()
    elif sym not in getattr(f, "live_stream", set()) and now - _LOOP["restream_at"] > 20:
        _LOOP["restream_at"] = now
        f.restream()


# ----------------------------------------------------------------------------- trades
def _num(v, what):
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"The {what} must be a number.") from None
    if x != x or x in (float("inf"), float("-inf")):
        raise ValueError(f"The {what} must be a number.")
    return x


def clean_symbol(s):
    s = str(s or "").strip().upper()
    if s.endswith(".NS"):
        s = s[:-3]
    if not SYMBOL.match(s):
        raise ValueError("Give a stock's NSE symbol, like RELIANCE or TATAMOTORS.")
    return s


def place(body):
    """A new paper order. body: symbol, side (buy or sell), qty, price (empty for market), stop, target,
    product (intraday or delivery), source (suggested or manual), origin (where it came from, shown in the list)."""
    sym = clean_symbol(body.get("symbol"))
    side = str(body.get("side") or "").lower()
    if side not in ("buy", "sell"):
        raise ValueError("Side must be buy or sell.")
    qty = _num(body.get("qty"), "quantity")
    if qty != int(qty) or not 1 <= qty <= 10_000_000:
        raise ValueError("Quantity must be a whole number of shares, at least 1.")
    qty = int(qty)
    product = str(body.get("product") or "intraday").lower()
    if product not in ("intraday", "delivery"):
        raise ValueError("Product must be intraday or delivery.")
    if product == "delivery" and side == "sell":
        raise ValueError("Short selling is intraday only, as on NSE. Choose intraday for a sell.")
    price = body.get("price")
    price = None if price in (None, "", 0, "0") else _num(price, "price")
    stop = body.get("stop")
    stop = None if stop in (None, "", 0, "0") else _num(stop, "stop")
    target = body.get("target")
    target = None if target in (None, "", 0, "0") else _num(target, "target")
    for v, what in ((price, "price"), (stop, "stop"), (target, "target")):
        if v is not None and v <= 0:
            raise ValueError(f"The {what} must be above zero.")
    q = quote(sym, fetch=True)
    if not q:
        raise ValueError(f"No price found for {sym}. Check the symbol (NSE symbols, like RELIANCE).")
    ref = price or q["ltp"]
    if stop is not None and ((side == "buy" and stop >= ref) or (side == "sell" and stop <= ref)):
        raise ValueError("The stop must be below the entry for a buy, and above it for a sell.")
    if target is not None and ((side == "buy" and target <= ref) or (side == "sell" and target >= ref)):
        raise ValueError("The target must be above the entry for a buy, and below it for a sell.")
    if product == "intraday" and M.market_status() == "open":
        h, m = SQUARE_OFF
        now = M.now_ist()
        if now.hour * 60 + now.minute >= h * 60 + m:
            raise ValueError("Intraday paper trades close at 15:20; place a delivery trade, or wait for tomorrow.")
    source = "suggested" if body.get("source") == "suggested" else "manual"
    origin = str(body.get("origin") or "")[:80]
    with _LOCK:
        d = _doc()
        t = {"id": d["next_id"], "symbol": sym, "side": side, "qty": qty, "product": product, "price": price, "stop": stop,
             "target": target, "source": source, "origin": origin, "created": _iso(), "status": "pending",
             "dir": None if price is None else ("up" if price > q["ltp"] else "down")}
        d["next_id"] += 1
        d["trades"].append(t)
        if price is None:
            _fill(t, q["ltp"], q)
        _save()
    watch(sym)
    _make_live(sym)
    _ensure_loop()
    return trade_view(t)


def _fill(t, px, q):
    t.update(status="open", fill_price=round(px, 2), fill_time=_iso(), fill_src=q.get("src"))
    if q.get("src") == "last close":
        t["note"] = "Filled at the last stored price (no current price)."
    elif not M.is_open():
        t["note"] = "Filled at the last price; the market was closed."


def _close(t, px, why, src=None):
    sgn = 1 if t["side"] == "buy" else -1
    t.update(status="closed", exit_price=round(px, 2), exit_time=_iso(), exit_reason=why, exit_src=src,
             pnl=round(sgn * (px - t["fill_price"]) * t["qty"], 2))


def cancel(body):
    tid = _id(body)
    with _LOCK:
        t = _find(tid)
        if t["status"] != "pending":
            raise ValueError("Only a waiting order can be cancelled; close an open trade instead.")
        t.update(status="cancelled", exit_time=_iso())
        _save()
        return trade_view(t)


def close(body):
    tid = _id(body)
    with _LOCK:
        t = _find(tid)
        if t["status"] != "open":
            raise ValueError("That trade is not open.")
        q = quote(t["symbol"], fetch=True)
        if not q:
            raise ValueError(f"No price for {t['symbol']} right now; try again in a moment.")
        _close(t, q["ltp"], "closed by you", q["src"])
        _save()
        return trade_view(t)


def modify(body):
    """Change a trade's stop or target (or a waiting order's price)."""
    tid = _id(body)
    with _LOCK:
        t = _find(tid)
        if t["status"] not in ("open", "pending"):
            raise ValueError("That trade is finished.")
        ref = t.get("fill_price") or t.get("price")
        for k in ("stop", "target", "price"):
            if k not in body:
                continue
            if k == "price" and t["status"] != "pending":
                raise ValueError("The entry price of an open trade cannot change.")
            v = body[k]
            v = None if v in (None, "", 0, "0") else _num(v, k)
            if k == "price" and v is None:
                raise ValueError("A waiting order needs a price.")
            t[k] = v
        ref = t.get("fill_price") or t.get("price") or ref
        if ref and t.get("stop") is not None and ((t["side"] == "buy" and t["stop"] >= ref) or (t["side"] == "sell" and t["stop"] <= ref)):
            raise ValueError("The stop must be below the entry for a buy, and above it for a sell.")
        _save()
        return trade_view(t)


def _id(body):
    try:
        return int(body.get("id"))
    except (TypeError, ValueError):
        raise ValueError("Give the trade's number.") from None


def _find(tid):
    for t in _doc()["trades"]:
        if t["id"] == tid:
            return t
    raise ValueError(f"No paper trade number {tid}.")


# ----------------------------------------------------------------------------- the loop
def step(now_ist=None):
    """One check of every waiting and open trade against the latest prices. Returns True when something changed."""
    now_ist = now_ist or M.now_ist()
    changed = False
    is_open = M.market_status(now_ist) == "open"
    late = now_ist.hour * 60 + now_ist.minute >= SQUARE_OFF[0] * 60 + SQUARE_OFF[1]
    with _LOCK:
        for t in _doc()["trades"]:
            if t["status"] not in ("pending", "open"):
                continue
            if t["product"] == "intraday" and is_open and late:
                if t["status"] == "pending":
                    t.update(status="cancelled", exit_time=_iso(), note="Not filled by 15:20.")
                else:
                    q = quote(t["symbol"]) or {"ltp": t["fill_price"], "src": "entry"}
                    _close(t, q["ltp"], "intraday square-off at 15:20", q.get("src"))
                changed = True
                continue
            if not is_open:
                continue
            q = broker_quote(t["symbol"]) or _QUOTES.get(t["symbol"])
            if not q:
                continue
            px = q["ltp"]
            if t["status"] == "pending":
                p = t["price"]
                hit = (px >= p) if t.get("dir") == "up" else (px <= p)
                if hit:
                    # a buy waiting above the price fills at the price or worse; one waiting below at the price or better
                    if t["side"] == "buy":
                        fill = max(p, px) if t.get("dir") == "up" else min(p, px)
                    else:
                        fill = min(p, px) if t.get("dir") == "down" else max(p, px)
                    _fill(t, fill, q)
                    changed = True
                continue
            buy = t["side"] == "buy"
            if t.get("stop") is not None and ((buy and px <= t["stop"]) or (not buy and px >= t["stop"])):
                _close(t, px, "stop hit", q["src"])
                changed = True
            elif t.get("target") is not None and ((buy and px >= t["target"]) or (not buy and px <= t["target"])):
                _close(t, px, "target hit", q["src"])
                changed = True
        if changed:
            _save()
    return changed


def _refresh_delayed():
    """Yahoo quotes for stocks without a broker price: the ones with paper trades and the ones you are looking at."""
    now = _now()
    for s, seen in list(_WATCH.items()):
        if now - seen > 90:
            _WATCH.pop(s, None)
    want = set(open_symbols()) | set(_WATCH)
    for s in want:
        if broker_quote(s):
            continue
        if now - _LOOP["last_yahoo"].get(s, 0) < YAHOO_EVERY:
            continue
        _LOOP["last_yahoo"][s] = now
        try:
            _QUOTES[s] = _yahoo(s)
        except Exception:
            pass


def _run():
    while True:
        try:
            _refresh_delayed()
            step()
        except Exception:
            pass
        time.sleep(1.0)


def _ensure_loop():
    with _LOCK:
        th = _LOOP["thread"]
        if th is None or not th.is_alive():
            th = _LOOP["thread"] = threading.Thread(target=_run, name="paper-trading", daemon=True)
            th.start()


def start():
    """Start checking trades (once the engine is up, so trades fill and close while the app is open)."""
    _doc()
    _ensure_loop()


# ----------------------------------------------------------------------------- what the app shows
def trade_view(t, q=None):
    v = dict(t)
    if t["status"] in ("open", "pending"):
        q = q or quote(t["symbol"])
        if q:
            v["ltp"] = round(q["ltp"], 2)
            v["src"] = q["src"]
            v["price_time"] = q["t"]
            if t["status"] == "open":
                sgn = 1 if t["side"] == "buy" else -1
                v["pnl"] = round(sgn * (q["ltp"] - t["fill_price"]) * t["qty"], 2)
                v["pnl_pct"] = round(100 * sgn * (q["ltp"] - t["fill_price"]) / t["fill_price"], 2) if t["fill_price"] else None
            else:
                v["away_pct"] = round(100 * (t["price"] - q["ltp"]) / q["ltp"], 2) if q["ltp"] else None
    elif t["status"] == "closed" and t.get("fill_price"):
        sgn = 1 if t["side"] == "buy" else -1
        v["pnl_pct"] = round(100 * sgn * (t["exit_price"] - t["fill_price"]) / t["fill_price"], 2)
    return v


def view():
    """Everything the Paper trading screen shows, asked for every second."""
    _ensure_loop()
    d = _doc()
    today = M.now_ist().strftime("%Y-%m-%d")
    open_, pending, done = [], [], []
    for t in reversed(d["trades"]):
        if t["status"] == "open":
            open_.append(trade_view(t))
        elif t["status"] == "pending":
            pending.append(trade_view(t))
        else:
            done.append(trade_view(t))
    unreal = sum(t.get("pnl") or 0 for t in open_)
    real = sum(t.get("pnl") or 0 for t in done if t["status"] == "closed")
    real_today = sum(t.get("pnl") or 0 for t in done if t["status"] == "closed" and str(t.get("exit_time", "")).startswith(today))
    used = sum(t["fill_price"] * t["qty"] for t in open_)
    wins = [t for t in done if t["status"] == "closed" and (t.get("pnl") or 0) > 0]
    closed_n = sum(1 for t in done if t["status"] == "closed")
    s = d["settings"]
    return {"open": open_, "pending": pending, "history": done[:200],
            "totals": {"unrealized": round(unreal, 2), "realized": round(real, 2), "realized_today": round(real_today, 2),
                       "day": round(unreal + real_today, 2), "invested": round(used, 2), "capital": s["capital"],
                       "free": round(s["capital"] + real - used, 2), "closed": closed_n,
                       "win_rate": round(100 * len(wins) / closed_n) if closed_n else None},
            "settings": dict(s), "feed": feed_info(), "market": M.market_status(), "time": _now()}


def search(q, limit=20):
    """Stocks whose symbol or name contains `q`, symbol matches first. Any well-formed symbol can be traded even
    when it is not in the lists, if a price is found for it."""
    q = str(q or "").strip().upper()
    if not q:
        return {"results": []}
    try:
        from sx import universe as U
        names = {k: (v or {}).get("name", "") for k, v in (U.U.get("list") or {}).items()}
    except Exception:
        names = {}
    syms = set(names)
    try:
        u = D.universe()
        syms |= set(u["cash"]) | set(u["fno"])
    except Exception:
        pass
    try:
        syms |= {p.stem for p in (D.B.ROOT / "1d").glob("*.pkl") if p.stem not in D.B.INDICES}
    except Exception:
        pass
    starts = sorted(s for s in syms if s.startswith(q))
    inside = sorted(s for s in syms if q in s and not s.startswith(q))
    by_name = sorted(s for s in syms if s not in starts and s not in inside and q in (names.get(s) or "").upper())
    picked = (starts + inside + by_name)[:limit]
    out = []
    for s in picked:
        qq = broker_quote(s) or _QUOTES.get(s) or _last_close(s)
        out.append({"symbol": s, "name": names.get(s, ""), **({"quote": _public_quote(qq)} if qq else {})})
    if q not in syms and SYMBOL.match(q):
        out.append({"symbol": q, "name": "Not in the stock lists; a price is looked up when you pick it", "unlisted": True})
    return {"results": out}
