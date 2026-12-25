"""Today's 1-minute bars (open, high, low, close, volume) built from the live prices of your own broker API.

Every tick from every connected broker reaches ps/feed's hub as a normalised Tick. This takes each one (not a
sample every few seconds) by the exchange's own time, turns it into 1-minute bars (volume is the change in the
day's cumulative volume; pre-open ticks before 09:15 never form a bar) and keeps the day on disk, so a restart keeps
it: the minutes that changed are appended to <day>.log every 5 minutes (every minute in the Full performance mode),
and the whole day is written to <day>.pkl every 30 minutes and at the close (about 2 GB of writes a day became a
few hundred MB). Scans read only bars that have closed: their end plus a 2-second grace, measured on the feed's
own clock (the newest exchange time processed, see watermark()), so a computer too busy to keep up gives the same
bars, later."""
import collections
import pickle
import threading
import time

import pandas as pd

from lab import prices as AN
from sm import market as M

from .data import DIR
from .feed.volume import VolumeCounter

LIVE = DIR / "live"
LIVE.mkdir(parents=True, exist_ok=True)
BARS = {}          # symbol -> {minute_epoch: [o, h, l, c, v]}
_LAST_VOL = VolumeCounter()     # the day's volume per stock, counted once however many brokers stream it
_LAST_T = {}       # symbol -> time of the newest price seen
_FEED = {"t": 0.0}  # time of the newest price of any stock
GAP = 300.0        # no price of any stock for this long: the feed was out, or the app was closed, for more than a candle
_DAY = {"d": None}
_DIRTY = set()     # (symbol, minute) changed since the last save
SNAPSHOT_EVERY = 1800.0
_LOCK = threading.Lock()
_WM = {"t": 0.0}   # the newest exchange time taken when the queue was last emptied (the watermark)
WATERMARK_LIMIT = 60.0   # bars count as closed at the latest this long after their time, whatever the watermark
_SEEN, _SEEN_P = {}, {}   # the newest price time and price passed on per symbol (the snapshot repeats ticks)


def _file(day):
    return LIVE / f"{day.isoformat()}.pkl"


def _log_file(day):
    return LIVE / f"{day.isoformat()}.log"


def read_day(day):
    """A saved day: the last snapshot with the changed minutes appended after it applied on top."""
    d = {"bars": {}, "vol": None, "t": 0.0}
    p, lg = _file(day), _log_file(day)
    if p.exists():
        try:
            d.update(pickle.loads(p.read_bytes()))
        except Exception:
            pass
    if lg.exists():
        try:
            with open(lg, "rb") as f:
                while True:
                    try:
                        rec = pickle.load(f)
                    except EOFError:
                        break
                    for sym, rows in rec.get("bars", {}).items():
                        d["bars"].setdefault(sym, {}).update(rows)
                    d["vol"] = rec.get("vol", d["vol"])
                    d["t"] = max(float(d.get("t") or 0.0), float(rec.get("t") or 0.0))
        except Exception:
            pass                           # a record cut short by a crash: everything before it is kept
    return d


def _load_day(day):
    BARS.clear()
    _LAST_VOL.clear()
    _LAST_T.clear()
    _DIRTY.clear()
    _FEED["t"] = 0.0
    d = read_day(day)
    BARS.update(d.get("bars", {}))
    try:
        _LAST_VOL.load(d.get("vol"))
    except Exception:
        pass
    _FEED["t"] = float(d.get("t") or 0.0)
    _DAY["d"] = day


def _save():
    """The whole day, then an empty log."""
    with _LOCK:
        blob = pickle.dumps({"bars": BARS, "vol": _LAST_VOL.state(), "t": _FEED["t"]})
        _DIRTY.clear()
    tmp = _file(_DAY["d"]).with_suffix(".tmp")
    tmp.write_bytes(blob)
    tmp.replace(_file(_DAY["d"]))
    try:
        _log_file(_DAY["d"]).unlink()
    except OSError:
        pass


def _save_changes():
    """Only the minutes that changed since the last save, appended to the day's log."""
    with _LOCK:
        if not _DIRTY:
            return 0
        rows = {}
        for sym, m in _DIRTY:
            bar = BARS.get(sym, {}).get(m)
            if bar is not None:
                rows.setdefault(sym, {})[m] = list(bar)
        n = len(_DIRTY)
        _DIRTY.clear()
        blob = pickle.dumps({"bars": rows, "vol": _LAST_VOL.state(), "t": _FEED["t"]})
    with open(_log_file(_DAY["d"]), "ab") as f:
        f.write(blob)
    return n


OPEN_S, CLOSE_S = 9 * 3600 + 15 * 60, 15 * 3600 + 30 * 60
GRACE = 2.0
_Q = collections.deque(maxlen=200000)      # ticks from the hub, waiting to be taken


def in_session(t):
    s = int(t + 19800) % 86400
    return OPEN_S <= s < CLOSE_S


def take(sym, ltp, cumvol, t, session_only=False, source=""):
    """One price sample -> today's 1-minute bar for `sym`.

    A price that arrives late (older than one already taken) only widens its own minute's high and low: it does
    not become the close, and its day volume is ignored (the newer prices already count it), so a late or repeated
    price never adds volume twice. A day volume that drops (the broker restarted its count) starts counting again, and
    so does every stock after the whole feed was out for a while: what traded meanwhile is not one minute's volume. A stock
    that two brokers stream (`source`) is counted once."""
    if not ltp or ltp != ltp:
        return
    if session_only and not in_session(t):
        return                                # pre-open (09:00-09:15) and after-close ticks never form a bar
    m = int(t) // 60 * 60
    with _LOCK:
        late = t < _LAST_T.get(sym, 0)
        bars = BARS.setdefault(sym, {})
        row = bars.get(m)
        if late:
            if row is not None:
                row[1] = max(row[1], ltp)
                row[2] = min(row[2], ltp)
                _DIRTY.add((sym, m))
            return
        _LAST_T[sym] = t
        if t - _FEED["t"] > GAP:
            _LAST_VOL.clear()
        _FEED["t"] = max(_FEED["t"], t)
        dv = _LAST_VOL.add(sym, source, cumvol)[0] if cumvol else 0.0
        _DIRTY.add((sym, m))
        if row is None:
            bars[m] = [ltp, ltp, ltp, ltp, dv]
        else:
            row[1] = max(row[1], ltp)
            row[2] = min(row[2], ltp)
            row[3] = ltp
            row[4] += dv


def bars_1m(sym, final_only=False, now=None):
    """Today's bars. With `final_only`, only bars whose minute plus the grace has passed (what the scans read)."""
    with _LOCK:
        d = dict(BARS.get(sym) or {})
    if final_only:
        t = now if now is not None else time.time()
        wm = _WM["t"]
        cut = (min(t, max(wm, t - WATERMARK_LIMIT)) if wm and now is None else t) - 60 - GRACE
        d = {k: v for k, v in d.items() if k <= cut}
    if not d:
        return None
    ks = sorted(d)
    df = pd.DataFrame([d[k] for k in ks], columns=["open", "high", "low", "close", "volume"],
                      index=pd.to_datetime(ks, unit="s", utc=True).tz_convert(M.IST))
    return df


def sealed_until(now=None):
    """The time up to which `bars_1m(final_only=True)` holds every price, or None before the first one. A feed that has
    been silent for more than a minute vouches for nothing after that."""
    t = now if now is not None else time.time()
    with _LOCK:
        feed, wm = _FEED["t"], _WM["t"]
    if not feed:
        return None
    return min((min(t, max(wm, t - WATERMARK_LIMIT)) if wm and now is None else t) - GRACE, feed + 60)


def missed(start, end, now=None):
    """The minutes from `start` to `end` (epoch seconds) in which no stock at all had a price, as part of a silence of GAP or
    longer: the app was closed or the feed was out. A quiet stock is not that: others trade meanwhile."""
    with _LOCK:
        bars = list(BARS.values())
        out, run = [], []
        for m in range(int(start - GAP), int(min(end + GAP, now if now is not None else time.time())), 60):
            if any(m in b for b in bars):
                run = []
                continue
            run.append(m)
            if len(run) * 60 == GAP:
                out += run
            elif len(run) * 60 > GAP:
                out.append(m)
    return [m for m in out if start <= m < end]


def raw_bars(sym, final_only=False, now=None):
    """(sorted minute starts, closes) of today's bars, without a table (the minute's self-healing sweep reads these)."""
    with _LOCK:
        d = BARS.get(sym)
        if not d:
            return [], []
        items = sorted(d.items())
    if final_only:
        cut = (now if now is not None else time.time()) - 60 - GRACE
        items = [kv for kv in items if kv[0] <= cut]
    return [k for k, _ in items], [v[3] for _, v in items]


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


def watermark():
    """The live bars' own clock: the newest exchange time processed when the queue was last emptied (0 before any)."""
    return _WM["t"]


def _on_tick(tick):
    """ps/feed hub listener: every tick, as it arrives."""
    _Q.append(tick)


def run(log=print, every=0.5):
    from . import heal as HEAL
    from . import replay as RP
    from .feed.hub import HUB
    HUB.listeners.append(_on_tick)
    from . import clock, cpu
    last_save = last_snap = time.time()
    last_sweep = 0
    last_watch = 0
    unsaved = False
    while True:
        try:
            now = M.now_ist()
            if _DAY["d"] != now.date():
                _load_day(now.date())
            if M.market_status(now) != "open" and unsaved:
                _save()                       # the whole day at the close
                last_snap = time.time()
                RP.RECORDER.close()
                unsaved = False
            n = len(_Q)
            newest = 0.0
            for _ in range(n):
                k = _Q.popleft()
                t = k.ts
                if abs((k.recv_ts or time.time()) - t - HUB.clock_off()) >= 120:
                    continue                  # an old trade's snapshot (measured when it reached us, not now)
                newest = max(newest, t)
                RP.RECORDER.add(now.date(), k.symbol, t, k.ltp, k.cum_volume)     # as received
                if t <= _SEEN.get(k.symbol, 0) and k.ltp == _SEEN_P.get(k.symbol):
                    continue                  # the same price again
                _SEEN[k.symbol], _SEEN_P[k.symbol] = t, k.ltp
                for tt, p, v in HEAL.guard(k.symbol, k.ltp, k.cum_volume, t):
                    take(k.symbol, p, v, tt, session_only=True, source=k.source)
                unsaved = True
            if newest and not _Q:
                _WM["t"] = max(_WM["t"], newest)
            if M.market_status(now) == "open" and AN.enabled():
                if time.time() - last_watch > 3:
                    last_watch = time.time()
                    HEAL.watch(snapshot=AN.snapshot(), market_open=True)
                # spread out across the minute so they never land on a scan's mark (design 2.5): the sweep at about
                # second 30, the save at about second 15
                sweep_every = 120 if cpu.mode() == "light" else 60
                if time.time() - last_sweep > sweep_every - 5 and 28 <= now.second <= 40:
                    last_sweep = time.time()
                    with cpu.job("heal.sweep", "periodic"):
                        HEAL.sweep_raw(symbols(), raw_bars)
                save_every = 60 if cpu.mode() == "full" or clock.TEST else 300     # the CPU harness compares saved candles
                if time.time() - last_save > save_every - 5 and 13 <= now.second <= 25:
                    last_save = time.time()
                    if time.time() - last_snap >= SNAPSHOT_EVERY:
                        _save()
                        last_snap = time.time()
                    else:
                        _save_changes()
                    unsaved = False
        except Exception as e:
            log(f"panchasutra live bars: {e}")
        time.sleep(every)
