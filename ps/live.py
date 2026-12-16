"""Today's 1-minute bars (open, high, low, close, volume) built from the live prices of your own broker API.

market-lab's lab/prices.py keeps the latest tick of every symbol in memory (HUB: last price and the day's
cumulative volume). This samples it every few seconds during market hours, turns it into 1-minute bars (volume
is the change in the day's cumulative volume) and saves the day to disk every minute, so a restart keeps it."""
import pickle
import threading
import time

import pandas as pd

from lab import prices as AN
from sm import market as M

from .data import DIR

LIVE = DIR / "live"
LIVE.mkdir(parents=True, exist_ok=True)
BARS = {}          # symbol -> {minute_epoch: [o, h, l, c, v]}
_LAST_VOL = {}     # symbol -> last cumulative volume seen
_LAST_T = {}       # symbol -> time of the newest price seen
_DAY = {"d": None}
_LOCK = threading.Lock()
_SEEN, _SEEN_P = {}, {}   # the newest price time and price passed on per symbol (the snapshot repeats ticks)


def _file(day):
    return LIVE / f"{day.isoformat()}.pkl"


def _load_day(day):
    BARS.clear()
    _LAST_VOL.clear()
    _LAST_T.clear()
    p = _file(day)
    if p.exists():
        try:
            d = pickle.loads(p.read_bytes())
            BARS.update(d.get("bars", {}))
            _LAST_VOL.update(d.get("vol", {}))
        except Exception:
            pass
    _DAY["d"] = day


def _save():
    with _LOCK:
        blob = pickle.dumps({"bars": BARS, "vol": _LAST_VOL})
    tmp = _file(_DAY["d"]).with_suffix(".tmp")
    tmp.write_bytes(blob)
    tmp.replace(_file(_DAY["d"]))


def take(sym, ltp, cumvol, t):
    """One price sample -> today's 1-minute bar for `sym`.

    A price that arrives late (older than one already taken) only widens its own minute's high and low: it does
    not become the close, and its day volume is ignored (the newer prices already count it), so a late or repeated
    price never adds volume twice. A day volume that drops (the broker restarted its count) starts counting again."""
    if not ltp or ltp != ltp:
        return
    m = int(t) // 60 * 60
    with _LOCK:
        late = t < _LAST_T.get(sym, 0)
        bars = BARS.setdefault(sym, {})
        row = bars.get(m)
        if late:
            if row is not None:
                row[1] = max(row[1], ltp)
                row[2] = min(row[2], ltp)
            return
        _LAST_T[sym] = t
        dv = 0.0
        if cumvol:
            last = _LAST_VOL.get(sym)
            if last is not None and cumvol >= last:
                dv = cumvol - last
            _LAST_VOL[sym] = cumvol
        if row is None:
            bars[m] = [ltp, ltp, ltp, ltp, dv]
        else:
            row[1] = max(row[1], ltp)
            row[2] = min(row[2], ltp)
            row[3] = ltp
            row[4] += dv


def bars_1m(sym):
    with _LOCK:
        d = dict(BARS.get(sym) or {})
    if not d:
        return None
    ks = sorted(d)
    df = pd.DataFrame([d[k] for k in ks], columns=["open", "high", "low", "close", "volume"],
                      index=pd.to_datetime(ks, unit="s", utc=True).tz_convert(M.IST))
    return df


def active():
    """True when your broker feed is connected and sending prices (and, with self-healing on, has not gone silent)."""
    from . import heal as HEAL
    return AN.enabled() and AN.STATUS.get("state") == "live" and HEAL.broker_ok()


def describe():
    """Where today's prices come from, in words for the screen."""
    if not active():
        return "Yahoo (free, delayed about 15 minutes)"
    b = AN.B.ALL.get(AN.mode())
    name = b.name if b else "your broker"
    st = AN.STATUS
    if b is not None and b.kind == "ws":
        return f"{name} (live stream, every stock)"
    plan = ""
    if b is not None and b.id == "fyers" and getattr(b, "prime", None) is not None:
        plan = " Prime" if b.prime else " free plan"
    polled = "every second or two" if plan == " Prime" else "about once a minute" if plan == " free plan" else "every few seconds"
    if st.get("stream_state") == "live" and st.get("streamed"):
        rest = st.get("polled") or 0
        tail = f", the other {rest} {polled}" if rest and not (b and b.stream_also_poll) else ""
        return f"{name}{plan} (live stream for {st['streamed']} stocks{tail})"
    return f"{name}{plan} (live, prices {polled})"


def symbols():
    with _LOCK:
        return list(BARS)


def run(log=print, every=3.0):
    from . import heal as HEAL
    from . import replay as RP
    last_save = 0
    last_sweep = 0
    unsaved = False
    while True:
        try:
            now = M.now_ist()
            if _DAY["d"] != now.date():
                _load_day(now.date())
            if M.market_status(now) != "open" and unsaved:
                _save()                       # the last minute before the close
                RP.RECORDER.close()
                unsaved = False
            if M.market_status(now) == "open" and AN.enabled():
                unsaved = True
                snap = AN.snapshot()
                for sym, k in snap.items():
                    t = k.get("t") or time.time()
                    if abs(time.time() - t) < 120:
                        RP.RECORDER.add(now.date(), sym, t, k.get("ltp"), k.get("vol"))     # as received
                        if t <= _SEEN.get(sym, 0) and k.get("ltp") == _SEEN_P.get(sym):
                            continue                  # the same price as last time we looked
                        _SEEN[sym], _SEEN_P[sym] = t, k.get("ltp")
                        for tt, p, v in HEAL.guard(sym, k.get("ltp"), k.get("vol"), t):
                            take(sym, p, v, tt)
                HEAL.watch(snapshot=snap, market_open=True)
                if time.time() - last_sweep > 60:
                    last_sweep = time.time()
                    HEAL.sweep(symbols(), bars_1m)
                if time.time() - last_save > 60:
                    _save()
                    last_save = time.time()
                    unsaved = False
        except Exception as e:
            log(f"panchasutra live bars: {e}")
        time.sleep(every)
