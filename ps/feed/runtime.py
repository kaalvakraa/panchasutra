"""Wires the feed layer into the running engine.

- Every tick that lab/prices.py stores (from the broker in use, or from a second broker's stream started here)
  also goes to the hub as a normalised Tick: candles, health, failover and the push channel work from there.
- The stream pool spreads the symbols over every broker that is logged in today and can stream: the broker in use
  carries its share through lab/prices.py's own stream; each other broker gets one connection of its own.
- Every REST call passes the paper-only guard and the broker's budget (lab/brokers.call calls `before_call`).

"Live" here always means: the stock has ticked on a stream connection that is healthy now. A planned subscription, a
connection still being opened or one that went silent does not count."""
import math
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
_EXTRA = {}            # broker id -> {"feed", "thread", "symbols", "since", "err"}
_REST = {}             # broker id -> {"until", "wait", "why"}: a second broker whose stream failed rests before the next try
_LOGIN = {}            # broker id -> {"next", "error", "busy", "keys"}: logging a second broker in by itself
_LOCK = threading.Lock()
REBALANCE_EVERY = 5.0
RESTART_EVERY = 30.0
RELAXED_EVERY = 120.0   # a new list that only adds less important stocks, or a second copy of some, waits this long
REST_MAX = 1800.0
SHORT_LINE = "Connect a broker with a larger stream (for example Angel One or Upstox) to get every stock live."


def _an():
    from lab import prices as AN
    return AN


# ---------------------------------------------------------------- ticks from lab/prices.py
def on_store(sym, k, src, via):
    """lab/prices.py stored a tick: pass it on as a normalised Tick."""
    if not via:
        return
    kind = "stream" if src == "stream" else "poll"
    t = from_hub(sym, k, via, f"{via}#1" if kind == "stream" else f"{via}#poll", kind=kind)
    if t is not None:
        HUB.on_tick(t)


def _doubt(sym, why):
    """Two brokers keep sending different prices for this stock: its signals carry the "suspect" mark for half an hour."""
    from .. import heal as HEAL
    if not HEAL.on():
        return
    known = HEAL.suspect(sym)
    HEAL.mark_suspect(sym, f"two live sources disagree: {why}")
    if not known:
        HEAL.event("sources_apart", f"{sym}: {why}", "marked its signals as suspect", symbol=sym, source="broker")


def on_message(via):
    if via:
        HUB.heard(f"{via}#1", via)


def on_closed(via):
    """A broker's stream connection ended: nothing on it is live any more, and it is not "silent", it is gone."""
    if via and f"{via}#1" in HUB.conns:
        HUB.status(f"{via}#1", via, connected=False)


# ---------------------------------------------------------------- REST calls: guard and budget
def before_call(who, url):
    from .guard import check_url
    check_url(url)
    bid = _broker_id(who)
    b = BG.for_broker(bid) if bid else None
    if b is None:
        return
    from lab.brokers import Later
    kind, patience = CALL_KIND.get(threading.get_ident()) or ("poll", PATIENCE["poll"])
    waited = 0.0
    while True:
        if b.take(kind) or (kind == "poll" and _closing_time() and b.take("close")):
            BG.save()
            return
        w = b.wait(kind)
        if w == math.inf:
            raise Later(f"{who}: today's request allowance is used up, so the app asks no more today and keeps the last prices.", w)
        if waited + w > patience:                  # never leave a screen waiting for minutes
            raise Later(f"{who}: the app is keeping inside the broker's request limit; trying again shortly.", w)
        w = min(1.0, max(0.05, w))
        time.sleep(w)
        waited += w


def _closing_time():
    """Just before and during the 15:20 close, with intraday paper trades open: their prices may use the reserve."""
    s = int(time.time() + 19800) % 86400
    if not 15 * 3600 + 17 * 60 <= s <= 15 * 3600 + 22 * 60:
        return False
    try:
        return bool(PRIO["paper"]())
    except Exception:
        return False


def on_429(who):
    bid = _broker_id(who)
    b = BG.for_broker(bid) if bid else None
    if b is not None:
        b.on_429()
        _health(f"{who}: HTTP 429 (too many requests). The app halved its request rate for 10 minutes.")


CALL_KIND = {}          # thread id -> (budget kind of the calls it makes, the most seconds one call may wait for its turn)
PATIENCE = {"login": 30.0, "poll": 90.0, "chart": 6.0, "backfill": 180.0, "verify": 60.0, "close": 30.0, "eod": 180.0}


class kind:
    """with kind("backfill"): ... marks the REST calls made inside as backfill (they wait behind polling). `patience`:
    the most seconds one call may wait for its turn. With `default`, work already marked keeps its own mark."""

    def __init__(self, k, patience=None, default=False):
        self.k, self.default = (k, PATIENCE.get(k, 60.0) if patience is None else patience), default

    def __enter__(self):
        me = threading.get_ident()
        self.before = CALL_KIND.get(me)
        if not (self.default and self.before):
            CALL_KIND[me] = self.k

    def __exit__(self, *a):
        if self.before is None:
            CALL_KIND.pop(threading.get_ident(), None)
        else:
            CALL_KIND[threading.get_ident()] = self.before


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


def _login_extra(bid):
    """Log a second broker in by itself when its saved keys allow that (Angel One and others without a daily login page).
    One try at a time, in the background; a refusal is not tried again until the keys change or the next day."""
    AN = _an()
    b = AN.B.ALL[bid]
    if b.daily:
        return                                   # these log in on the broker's own page, opened by the user
    now, keys = time.time(), AN._keys(bid)
    mark = hash(tuple(sorted(keys.items())))
    st = _LOGIN.get(bid)
    if st is None or st["keys"] != mark:
        st = _LOGIN[bid] = {"next": 0.0, "error": None, "busy": False, "keys": mark}
    if st["busy"] or now < st["next"] or not AN._open_hours():
        return
    st["busy"] = True

    def go():
        try:
            AN._keep(bid, AN._login(b, keys))
            st.update(error=None, next=0.0)
        except AN.B.Refused as e:
            st.update(error=_plain(e, keys, bid), next=now + 12 * 3600)
            _health(f"{b.name}, as a second stream: {st['error']} The app does not try again today; check the keys in Settings.")
        except Exception as e:
            st.update(error=_plain(e, keys, bid), next=now + 600)
        finally:
            st["busy"] = False
    threading.Thread(target=go, daemon=True, name=f"extra-login-{bid}").start()


def _plain(e, keys, bid):
    msg = _an()._clean(e, bid)
    for v in keys.values():
        if len(v) >= 4:
            msg = msg.replace(v, "•••")
    return msg


def connected(login=False):
    """(broker in use, [other brokers logged in today that can stream]). `login`: start logging in the ones that can do
    it by themselves (the feed's own loop asks for that; a screen never does)."""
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
                    elif login:
                        _login_extra(bid)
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
    out, idx = [], len(_an().INDEX_TOKENS)            # every broker's list also carries the indices
    for bid in ([main] if main and streams(main) else []) + others:
        cap = LM.stream_cap(bid, plan_of(bid), fill=1.0)
        lim = LM.limit(bid, plan_of(bid))
        cap = min(cap, lim.get("per_connection") or cap)
        if cap > 0:
            out.append(Conn(f"{bid}#1", bid, cap, reserved=idx))
    return out


PRIO_TTL = {"paper": 0.0, "window": 0.0, "top10": 20.0, "hits": 20.0, "universe": 60.0}     # ranking the whole list is not free
_PRIO_MEM = {}


def _prio(k):
    fn, now = PRIO[k], time.time()
    got = _PRIO_MEM.get(k)
    if got and got[0] is fn and 0 <= now - got[1] < PRIO_TTL.get(k, 0.0):
        return got[2]
    v = list(fn() or [])
    _PRIO_MEM[k] = (fn, now, v)
    return v


def window_seen(sym):
    """The open stock window asks for its price every second: while it does, it stays the stock to stream first."""
    if sym and FOCUS["window"] == sym:
        FOCUS["t"] = time.time()


def focus(body):
    """What is on screen: the open stock window and the visible rows. Each is changed only when it is named."""
    from .. import paper as PAPER
    ok = lambda x: bool(PAPER.SYMBOL.match(x))
    if "window" in body:
        w = str(body.get("window") or "").upper()
        FOCUS.update(window=w if ok(w) else None, t=time.time())
    if "visible" in body:
        FOCUS["visible"] = [x for x in (str(v).upper() for v in (body.get("visible") or [])[:200]) if ok(x)]


def current_priorities():
    def get(k):
        try:
            return _prio(k)
        except Exception:
            return []
    try:
        own = _an().stream_list()                  # the user's own "stream these first" list
    except Exception:
        own = []
    win = [FOCUS["window"]] if FOCUS["window"] and time.time() - FOCUS["t"] < 120 else []
    return priorities(paper=get("paper"), window=win + own, top10=get("top10"), hits=get("hits"), visible=FOCUS["visible"],
                      universe=get("universe"))


def live_symbols(brokers=None):
    """{broker id: the symbols that stream from it at this moment}: they have ticked, and the connection is healthy."""
    AN, now, out = _an(), time.time(), {}
    feeds = {v["feed"].b.id: v["feed"] for v in list(_EXTRA.values())}
    f = AN._CUR.get("feed")
    if f is not None:
        feeds[f.b.id] = f
    for bid, f in feeds.items():
        c = HUB.conns.get(f"{bid}#1")
        if (brokers is not None and bid not in brokers) or c is None or not c.healthy(now):
            continue
        out[bid] = set(f.names) if f.b.kind == "ws" else set(f.live_stream)
    return out


def streamed_elsewhere():
    """What the broker in use need not ask for: another broker streams it right now (lab/prices.py asks this)."""
    main = _an().mode()
    out = set()
    for bid, syms in live_symbols().items():
        if bid != main:
            out |= syms
    return out


def rebalance(main, others):
    now, mo = time.time(), _market_open()
    POOL.set_connections(conns_for(main, others))
    for cid in HUB.silent(market_open=mo):
        POOL.mark(cid, False)                     # failover: its symbols move now
    for bid in others:
        if _REST.get(bid, {}).get("until", 0) > now:
            POOL.mark(f"{bid}#1", False)          # it failed a moment ago: another connection or polling carries its stocks
    POOL.set_priorities(current_priorities())
    p = POOL.rebalance()
    b = BG.for_broker(main) if main else None
    every = None
    by = live_symbols()
    live = set().union(*by.values()) & set(POOL.prio) if by else set()
    rest = len(POOL.prio) - len(live)
    if b is not None and rest and not (main and _broker(main).kind == "ws"):
        every = b.poll_interval(rest, (now + 19800) % 86400)
    names = sorted(x for x, s in by.items() if s)
    if not main:
        text = ""
    elif not mo:
        text = f"Market closed · last prices from {NAMES.get(main, main)}"
    elif not live and _broker(main).kind == "ws":
        text = f"Connecting to {NAMES.get(main, main)}'s stream"
    else:
        text = POOL.status_text(every, live=live, brokers=names)
    STATE.update(text=text, poll_every=every, brokers=names, live=len(live), doubled=len(_twice(by)),
                 short_line=SHORT_LINE if main and POOL.short_of_room() else None)
    return p


def _twice(by):
    seen, two = set(), set()
    for s in by.values():
        two |= seen & s
        seen |= s
    return two & set(POOL.prio)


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
    out = {"feed": f, "symbols": set(symbols), "since": time.time(), "err": None}

    def go():
        try:
            target(s)
        except Exception as e:                      # refused, or lost: _sync_extra decides when to try again
            out["err"] = e
            log(f"live stream ({b.name}): {AN._clean(e, bid)}")
        finally:
            on_closed(bid)
    out["thread"] = threading.Thread(target=go, daemon=True, name=f"extra-stream-{bid}")
    out["thread"].start()
    HUB.status(f"{bid}#1", bid, subscribed=len(symbols))
    return out


def _rest_extra(bid, why, refused=False):
    """A second broker's stream failed or went silent: leave it alone for a while, longer each time."""
    last = _REST.get(bid) or {"wait": RESTART_EVERY / 2}
    wait = REST_MAX if refused else min(REST_MAX, last["wait"] * 2)
    _REST[bid] = {"until": time.time() + wait * (1 + random.random() * 0.2), "wait": wait, "why": why}


def _close_extra(bid):
    cur = _EXTRA.pop(bid, None)
    if cur:
        cur["feed"].close()
        on_closed(bid)


def _sync_extra(others, log):
    from lab.brokers import Refused
    now, silent = time.time(), set(HUB.silent(market_open=_market_open()))
    want = {bid: POOL.plan.assign.get(f"{bid}#1") or set() for bid in others}
    for bid, cur in list(_EXTRA.items()):
        if bid not in want:
            _close_extra(bid)                          # logged out, forgotten, or now the broker in use
        elif not cur["thread"].is_alive():
            _close_extra(bid)
            _rest_extra(bid, str(cur["err"] or "the connection ended"), refused=isinstance(cur["err"], Refused))
        elif f"{bid}#1" in silent:
            _close_extra(bid)
            _rest_extra(bid, "it sent nothing while the others did")
        elif now - cur["since"] > 120 and bid in _REST:
            _REST.pop(bid)                             # steady again for two minutes: the next failure starts short
    for bid, syms in want.items():
        if not syms or _REST.get(bid, {}).get("until", 0) > now:
            continue
        cur = _EXTRA.get(bid)
        new = syms - cur["symbols"] if cur else syms   # stocks no longer wanted may stay: they cost no reconnect
        if cur:
            if not new:
                continue
            elsewhere = set().union(*(s for c, s in POOL.plan.assign.items() if c != f"{bid}#1"), set())
            urgent = new - elsewhere                   # carried by nothing else; a second copy of a stock can wait
            if now - cur["since"] < (RESTART_EVERY if urgent else RELAXED_EVERY) + random.random() * 5:
                continue
            _close_extra(bid)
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
    AN.CLOSED_HOOKS.append(on_closed)
    HUB.on_suspect = _doubt
    AN.POLL_SKIP["fn"] = streamed_elsewhere
    AN.B.BEFORE_CALL.append(before_call)
    AN.B.ON_429.append(on_429)
    AN.STREAM_PRIORITY["fn"] = main_symbols
    for bid in AN.B.ALL:
        BG.get(bid, plan_of(bid), log=lambda m: _health(m))


def _close_candles(st):
    """Once a second: close the 1-minute candles the feed's watermark has passed (event time: a busy computer closes
    them later, with the same prices in them), and at the latest a minute after their time, whatever the watermark
    (a stream that keeps its connection but stops sending); once a day: start with none."""
    from .hub import WATERMARK_LIMIT
    now = HUB.market_now()
    day = int(now + 19800) // 86400
    if st["day"] != day:
        if st["day"] is not None:
            HUB.candles.reset_day()
        st["day"] = day
    wm = HUB.watermark()
    HUB.candles.advance(now if wm is None else min(now, max(wm, now - WATERMARK_LIMIT)))


def _sync_main(main, st):
    """The broker in use: reconnect its stream when it went silent, or when it should carry stocks it does not yet."""
    AN, now = _an(), time.time()
    f = AN._CUR.get("feed")
    if not main or f is None:
        st["mine"] = set()
        return
    if f"{main}#1" in HUB.silent(market_open=_market_open()):
        if now - st["kicked"] > 60:
            st["kicked"] = st["restream"] = now
            _health(f"{NAMES.get(main, main)}'s stream went silent while another broker's kept ticking: reconnecting it.")
            if f.b.kind == "ws":
                AN.reconnect()
            else:
                f.restream()
        return
    if f.b.kind == "ws":
        return                                         # it carries every stock on its one connection
    mine = set(main_symbols())
    new = mine - st["mine"]
    if not new:
        return
    if st["mine"]:
        urgent = any(POOL.prio.get(s, 9) <= 3 for s in new)        # a paper trade, the open chart, the Top 10
        if now - st["restream"] < (RESTART_EVERY if urgent else RELAXED_EVERY):
            return
        f.restream()
    st["mine"], st["restream"] = mine, now


def run(log=print):
    from sm import market as M
    install(log)
    BG.use_store(M.DATA / "ps" / "broker_budget.json")
    last, gone = 0.0, set()
    st = {"day": None, "mine": set(), "restream": 0.0, "kicked": 0.0}
    while True:
        try:
            main, others = connected(login=True)
            for bid in ([main] if main else []) + others:
                p = plan_of(bid)
                if BG.for_broker(bid) is None or BG.for_broker(bid).plan != p:
                    BG.get(bid, p, log=lambda m: _health(m))
            _close_candles(st)
            HUB.suspect_pct = float(setting("feed_apart_pct", 0.5))
            silent = set(HUB.silent(market_open=_market_open()))
            if time.time() - last >= REBALANCE_EVERY or silent - gone:
                last = time.time()
                rebalance(main, others)
                _sync_main(main, st)
                _sync_extra(others, log)
            gone = silent
            BG.save()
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
        healthy = stream_healthy(q.get("via"))
    f = FR.tag(src, q.get("t"), q.get("recv"), market_open=mo, conn_healthy=healthy,
               ticked_frac=HUB.ticked_frac(POOL.plan.streamed) if frac is None else frac)
    return {**q, "tag": f["tag"], "label": f["label"], "icon": f["icon"]}


def stream_healthy(via, within=None):
    """Is this broker's stream connection healthy (a message in the last 5 seconds)? True when nothing is known of it."""
    c = HUB.conns.get(f"{via}#1") if via else None
    if c is None:
        return True
    now = HUB.clock()
    return c.healthy(now) if within is None else bool(c.connected and now - c.last_msg <= within)


def tag_quotes(quotes, market_open=None):
    """tag_quote for many stocks: what they share (the market's state, how much of the list ticked) is worked out once."""
    mo = _market_open() if market_open is None else market_open
    frac = HUB.ticked_frac(POOL.plan.streamed)
    return {s: tag_quote(s, q, market_open=mo, frac=frac) for s, q in quotes.items()}


def second_brokers():
    """The other brokers with saved keys that could stream as well but do not now, each with the reason in words:
    [{"id", "name", "login": it needs today's login on its own page, "text"}]."""
    AN, out, now = _an(), [], time.time()
    if not AN.enabled() or not setting("stream_all_brokers", True):
        return out
    main = AN.mode()
    for bid, b in AN.B.ALL.items():
        if bid == main or not streams(bid) or not _safe_saved(bid):
            continue
        if not AN._session(bid):
            if b.daily:
                out.append({"id": bid, "name": b.name, "login": True, "text": f"{b.name} needs today's login to stream next to {AN.B.ALL[main].name}."})
            elif _LOGIN.get(bid, {}).get("error"):
                out.append({"id": bid, "name": b.name, "login": False, "text": f"{b.name} did not log in: {_LOGIN[bid]['error']}"})
        elif _REST.get(bid, {}).get("until", 0) > now:
            mins = max(1, round((_REST[bid]["until"] - now) / 60))
            out.append({"id": bid, "name": b.name, "login": False,
                        "text": f"{b.name}'s stream failed ({_plain(_REST[bid]['why'], {}, bid)}); trying again in about {mins} min."})
    return out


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
            "brokers": [NAMES.get(b, b) for b in STATE["brokers"]], "streamed": STATE.get("live", 0), "polled": max(0, len(POOL.prio) - STATE.get("live", 0)) if main else 0,
            "doubled": STATE.get("doubled", 0), "second": second_brokers(), "universe": len(POOL.prio), "poll_every": STATE["poll_every"],
            "short_line": STATE["short_line"], "budgets": bm, "health": HUB.health(), "push": dict(STATE["push"]),
            "logins": {b: login_state(b) for b in _an().B.ALL if _safe_saved(b)}, "streaming": dict(STATE["extra"])}


def _safe_saved(bid):
    try:
        return bool(_an().saved(bid))
    except Exception:
        return False
