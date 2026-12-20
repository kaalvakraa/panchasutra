"""Wires the feed layer into the running engine.

- Every tick that lab/prices.py stores (from the broker in use, or from a second broker's stream started here)
  also goes to the hub as a normalised Tick: candles, health, failover and the push channel work from there.
- The stream pool spreads the symbols over every broker that is logged in today and can stream: the broker in use
  carries its share through lab/prices.py's own stream; each other broker gets one connection of its own.
- Every REST call passes the paper-only guard and the broker's budget (lab/brokers.call calls `before_call`)."""
import random
import threading
import time

from . import budget as BG
from . import freshness as FR
from . import limits as LM
from .hub import HUB
from .pool import Conn, StreamPool, priorities, NAMES
from .schema import from_hub

POOL = StreamPool()
STATE = {"text": "", "poll_every": None, "brokers": [], "started": False, "extra": {}, "short_line": None,
         "push": {"mode": "none", "clients": 0, "fallbacks": 0}}
PRIO = {"paper": lambda: [], "window": lambda: [], "top10": lambda: [], "hits": lambda: [], "universe": lambda: []}
FOCUS = {"window": None, "visible": [], "t": 0.0}
_EXTRA = {}            # broker id -> {"feed", "thread", "symbols", "since"}
_LOCK = threading.Lock()
REBALANCE_EVERY = 5.0
RESTART_EVERY = 30.0
SHORT_LINE = "Connect a broker with a larger stream (for example Angel One or Upstox) to get every stock live."


def _an():
    from lab import prices as AN
    return AN


# ---------------------------------------------------------------- ticks from lab/prices.py
def on_store(sym, k, src, via):
    """lab/prices.py stored a tick: pass it on as a normalised Tick."""
    if not via:
        return
    t = from_hub(sym, k, via, f"{via}#1", kind="stream" if src == "stream" else "poll")
    if t is not None:
        HUB.on_tick(t)


def on_message(via):
    if via:
        HUB.heard(f"{via}#1", via)


# ---------------------------------------------------------------- REST calls: guard and budget
def before_call(who, url):
    from .guard import check_url
    check_url(url)
    bid = _broker_id(who)
    b = BG.for_broker(bid) if bid else None
    if b is None:
        return
    kind = CALL_KIND.get(threading.get_ident(), "poll")
    for _ in range(600):
        if b.take(kind):
            return
        time.sleep(min(1.0, max(0.05, b.wait(kind))))
    raise ValueError(f"{who}: the app is keeping inside the broker's request limit; trying again shortly.")


def on_429(who):
    bid = _broker_id(who)
    b = BG.for_broker(bid) if bid else None
    if b is not None:
        b.on_429()
        _health(f"{who}: HTTP 429 (too many requests). The app halved its request rate for 10 minutes.")


CALL_KIND = {}          # thread id -> budget kind of the calls it makes ("backfill", "close", "eod", "verify")


class kind:
    """with kind("backfill"): ... marks the REST calls made inside as backfill (they wait behind polling)."""

    def __init__(self, k):
        self.k = k

    def __enter__(self):
        CALL_KIND[threading.get_ident()] = self.k

    def __exit__(self, *a):
        CALL_KIND.pop(threading.get_ident(), None)


def _broker_id(who):
    from lab import brokers as B
    for b in B.ALL.values():
        if who in (b.name, b.id):
            return b.id
    return None


def _health(text):
    try:
        from .. import heal as HEAL
        HEAL.event("feed", text, "logged", level="info")
    except Exception:
        pass


# ---------------------------------------------------------------- the pool
def plan_of(bid):
    b = _broker(bid)
    plan = None
    if bid == "fyers":
        plan = "prime" if getattr(b, "prime", False) else "standard"
    return plan


def _broker(bid):
    from lab import brokers as B
    return B.ALL.get(bid)


def streams(bid):
    b = _broker(bid)
    return b is not None and (b.kind == "ws" or b.stream)


def connected():
    """(broker in use, [other brokers logged in today that can stream])."""
    AN = _an()
    if not AN.enabled():
        return None, []
    main = AN.mode()
    others = []
    if setting("stream_all_brokers", True):
        for bid in AN.B.ALL:
            if bid != main and streams(bid) and AN.saved(bid):
                try:
                    if AN._session(bid):
                        others.append(bid)
                except Exception:
                    pass
    return main, others


def setting(name, default):
    try:
        from .. import scanner as SC
        return SC.settings().get(name, default)
    except Exception:
        return default


def conns_for(main, others):
    out = []
    for bid in ([main] if main and streams(main) else []) + others:
        cap = LM.stream_cap(bid, plan_of(bid), fill=1.0)
        lim = LM.limit(bid, plan_of(bid))
        cap = min(cap, lim.get("per_connection") or cap)
        if cap > 0:
            out.append(Conn(f"{bid}#1", bid, cap))
    return out


def current_priorities():
    def get(k):
        try:
            return list(PRIO[k]() or [])
        except Exception:
            return []
    win = [FOCUS["window"]] if FOCUS["window"] and time.time() - FOCUS["t"] < 120 else []
    return priorities(paper=get("paper"), window=win, top10=get("top10"), hits=get("hits"), visible=FOCUS["visible"],
                      universe=get("universe"))


def rebalance(main, others):
    POOL.set_connections(conns_for(main, others))
    for cid in HUB.silent(market_open=_market_open()):
        POOL.mark(cid, False)                     # failover: its symbols move now
    POOL.set_priorities(current_priorities())
    p = POOL.rebalance()
    b = BG.for_broker(main) if main else None
    every = None
    if b is not None and p.polled:
        ist = (time.time() + 19800) % 86400
        every = b.poll_interval(len(p.polled), ist)
    STATE.update(text=POOL.status_text(every), poll_every=every, brokers=p.brokers,
                 short_line=SHORT_LINE if POOL.short_of_room() else None)
    return p


def main_symbols():
    """What the broker in use should stream, best first (lab/prices.py asks this through STREAM_PRIORITY)."""
    main = _an().mode()
    cid = f"{main}#1"
    mine = POOL.plan.assign.get(cid) or set()
    return sorted(mine, key=lambda s: (POOL.prio.get(s, 9), s))


def _market_open():
    try:
        from . import calendar as CAL
        return CAL.is_open()
    except Exception:
        return False


def _start_extra(bid, symbols, log):
    AN = _an()
    s = AN._session(bid)
    if not s:
        return None
    f = AN.Feed(bid, symbols, log=log, status={})
    b = f.b
    target = f._run_ws if b.kind == "ws" else f._stream_loop
    th = threading.Thread(target=target, args=(s,), daemon=True, name=f"extra-stream-{bid}")
    th.start()
    HUB.status(f"{bid}#1", bid, subscribed=len(symbols))
    return {"feed": f, "thread": th, "symbols": set(symbols), "since": time.time()}


def _sync_extra(others, log):
    want = {bid: POOL.plan.assign.get(f"{bid}#1") or set() for bid in others}
    for bid in list(_EXTRA):
        if bid not in want or not want[bid]:
            _EXTRA.pop(bid)["feed"].close()
    for bid, syms in want.items():
        if not syms:
            continue
        cur = _EXTRA.get(bid)
        if cur and cur["symbols"] == syms and cur["thread"].is_alive():
            continue
        if cur and time.time() - cur["since"] < RESTART_EVERY + random.random() * 5:
            continue                                   # at most one reconnect per 30 s per broker (with jitter)
        if cur:
            cur["feed"].close()
            HUB.status(f"{bid}#1", bid, reconnect=True)
        got = _start_extra(bid, sorted(syms), log)
        if got:
            _EXTRA[bid] = got
    STATE["extra"] = {b: len(v["symbols"]) for b, v in _EXTRA.items()}


def install(log=print):
    """Hook the feed layer into lab/prices.py and lab/brokers.py (once)."""
    AN = _an()
    if STATE["started"]:
        return
    STATE["started"] = True
    AN.TICK_HOOKS.append(on_store)
    AN.MSG_HOOKS.append(on_message)
    AN.B.BEFORE_CALL.append(before_call)
    AN.B.ON_429.append(on_429)
    AN.STREAM_PRIORITY["fn"] = main_symbols
    for bid in AN.B.ALL:
        BG.get(bid, plan_of(bid), log=lambda m: _health(m))


def run(log=print):
    install(log)
    AN = _an()
    last = 0.0
    last_main = set()
    last_restream = 0.0
    while True:
        try:
            main, others = connected()
            for bid in ([main] if main else []) + others:
                p = plan_of(bid)
                if BG.for_broker(bid) is None or BG.for_broker(bid).plan != p:
                    BG.BUDGETS.pop((bid, None), None)
                    BG.get(bid, p, log=lambda m: _health(m))
            if time.time() - last >= REBALANCE_EVERY or HUB.silent(market_open=_market_open()):
                last = time.time()
                rebalance(main, others)
                mine = set(main_symbols())
                if mine != last_main and time.time() - last_restream > RESTART_EVERY:
                    f = AN._CUR.get("feed")
                    if f and last_main:
                        f.restream()
                    last_main, last_restream = mine, time.time()
                _sync_extra(others if _market_open() or not others else others, log)
        except Exception as e:
            log(f"feed runtime: {e}")
        time.sleep(1.0)


# ---------------------------------------------------------------- tags for the app
def tag_quote(sym, q, market_open=None, frac=None):
    """A quote from ps/paper.py (src live/polled/delayed/last close) -> the same quote with its freshness tag."""
    if q is None:
        return None
    mo = _market_open() if market_open is None else market_open
    src = q.get("src")
    healthy = True
    if src == "live":
        t = HUB.latest.get(sym)
        if t is not None:
            c = HUB.conns.get(t.connection_id or t.source)
            healthy = bool(c and c.healthy(time.time()))
    f = FR.tag(src, q.get("t"), q.get("recv"), market_open=mo, conn_healthy=healthy,
               ticked_frac=HUB.ticked_frac(POOL.plan.streamed) if frac is None else frac)
    return {**q, "tag": f["tag"], "label": f["label"], "icon": f["icon"]}


def login_state(bid, now=None):
    """Is the broker logged in today, and when does that login end (brokers end daily logins overnight; the app
    counts to 06:00 IST the next morning and asks for a new login before 09:00)."""
    AN = _an()
    now = now or time.time()
    try:
        ok = bool(AN.saved(bid) and AN._session(bid))
    except Exception:
        ok = False
    if not ok:
        ist = (now + 19800) % 86400
        return {"logged_in": False, "ask": 7 * 3600 <= ist < 9 * 3600, "text": "Not logged in today"}
    day0 = (now + 19800) // 86400 * 86400 - 19800
    end = day0 + 86400 + 6 * 3600
    left = int(end - now)
    return {"logged_in": True, "expires": end, "left_s": left,
            "text": f"Logged in; the login ends about 06:00 tomorrow (in {left // 3600} h {left % 3600 // 60} min)"}


def check(bid, now=None):
    """A plain answer for the Check connection button: the broker's login and the health of its stream
    connections as the feed sees them now. It asks the broker nothing new (no request is spent)."""
    now = now or time.time()
    lg = login_state(bid, now)
    conns = [c for c in HUB.health()["connections"] if c.get("broker") == bid]
    if not lg["logged_in"]:
        return {"ok": False, "text": "Not logged in today: log in to get live prices.", "connections": conns}
    if not conns:
        return {"ok": False, "text": "Logged in, but no stream is open yet. Prices are polled until it starts.", "connections": conns}
    good = [c for c in conns if c.get("healthy")]
    if good:
        age = min(c["last_msg_age"] for c in good if c.get("last_msg_age") is not None) if any(c.get("last_msg_age") is not None for c in good) else None
        n = sum(c.get("subscribed") or 0 for c in good)
        return {"ok": True, "text": f"Connected: {len(good)} stream{'s' if len(good) > 1 else ''} healthy, {n} stocks, "
                                   f"last message {age} s ago." if age is not None else f"Connected: {n} stocks.", "connections": conns}
    worst = max((c.get("last_msg_age") or 0) for c in conns)
    return {"ok": False, "text": f"The stream is open but silent for {worst:.0f} s; it reconnects by itself.", "connections": conns}


def public():
    main, others = connected()
    bm = [b.meter() for b in BG.BUDGETS.values() if b.broker in ([main] if main else []) + others]
    return {"text": STATE["text"] or ("No broker connected: prices are Yahoo's, about 15 minutes late" if not main else ""),
            "brokers": [NAMES.get(b, b) for b in STATE["brokers"]], "streamed": len(POOL.plan.streamed), "polled": len(POOL.plan.polled),
            "doubled": len(POOL.plan.doubled), "universe": len(POOL.prio), "poll_every": STATE["poll_every"],
            "short_line": STATE["short_line"], "budgets": bm, "health": HUB.health(), "push": dict(STATE["push"]),
            "logins": {b: login_state(b) for b in _an().B.ALL if _safe_saved(b)}, "streaming": dict(STATE["extra"])}


def _safe_saved(bid):
    try:
        return bool(_an().saved(bid))
    except Exception:
        return False
