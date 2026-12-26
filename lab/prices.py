"""Live prices: free public data, or the user's OWN broker API (optional). See lab/brokers.py for the brokers.

  free      the default. Public data polled every few seconds (Yahoo Finance charts, NSE's public website).
  <broker>  the user's own API keys at one of the supported brokers. Changes are pushed to the page every 250 ms.

The keys are saved only on this computer, in data/settings.json (the data/ folder is never uploaded to GitHub: see
.gitignore). They are sent to one place only: that broker's own servers. They are never printed, logged, or sent
back to the page. Market data only: this module never places orders."""
import copy
import datetime as dt
import json
import os
import secrets
import random
import threading
import time
import urllib.parse

try:
    import websocket                       # websocket-client (in requirements.txt)
except ImportError:                        # an older install: run install.bat / install.sh again
    websocket = None

from lab import brokers as B
from lab import secure as SEC
from ps import files
from sm import market as M

SETTINGS = M.DATA / "settings.json"
OLD_SECRETS = M.DATA / "secrets.json"       # earlier versions kept the keys here; still read
INDEX_TOKENS = B.INDICES

HUB = {}            # symbol -> {"ltp", "open", "high", "low", "prev", "vol", "t", "seq"}
MIN = {}            # symbol -> {minute_start_epoch: last price in that minute}  (today's 1-minute closes from live ticks)
_MIN_DAY = {"d": None}
STATUS = {"state": "free", "since": None, "ticks": 0, "error": None, "subscribed": 0, "login": None,
          "stream_state": None, "stream_error": None, "streamed": 0, "stream_limit": 0, "polled": 0}
STREAM_FIRST = {"fn": None}      # fn() -> symbols streamed right after the indices (the app's paper trades)
STREAM_PRIORITY = {"fn": None}   # an app may set fn() -> symbols to stream first, after the indices and the user's own list
_SESSIONS = {}      # broker id -> (day, login): today's login of every broker, in memory (several can be logged in at once)
_PENDING = {}       # broker -> (state, time): a login page we opened and are waiting for
_LOCK = threading.Lock()
_SAVE = threading.RLock()
_WAKE = threading.Event()
_CUR = {"feed": None}
TICK_HOOKS = []     # fn(symbol, tick dict, src, broker id): every stored tick (Panchasutra's feed layer listens here)
MSG_HOOKS = []      # fn(broker id): any message on a broker connection (heartbeats too), for connection health
CLOSED_HOOKS = []   # fn(broker id): a broker's stream connection ended
POLL_SKIP = {"fn": None}     # fn() -> symbols another broker streams right now: the broker in use need not ask for them


# ----------------------------------------------------------------------------- settings (kept on this computer only)
_CACHE = {"key": None, "d": {}, "looked": 0.0}
LOOK_EVERY = 0.5      # seconds between two looks at the settings file for a change made outside the app


def _file_key():
    out = []
    for p in (SETTINGS, OLD_SECRETS):
        try:
            st = p.stat()
            out.append((str(p), st.st_mtime_ns, st.st_size, st.st_ino))
        except OSError:
            out.append((str(p), None))
    return tuple(out)


def _peek():
    """The saved settings, read (and decrypted) again only when the file has changed. Do not change what this returns.
    The screens ask "is a broker on?" for hundreds of stocks several times a second, so this must cost nothing."""
    now = time.monotonic()
    known = _CACHE["key"]                    # one look: another thread may be saving right now
    if known is not None and known[0][0] == str(SETTINGS) and now - _CACHE["looked"] < LOOK_EVERY:
        return _CACHE["d"]
    key = _file_key()
    if key != known:
        try:
            _CACHE.update(d=_load(), key=key)
        except OSError:                      # there, but it cannot be read right now: go on with what we had, and look again
            if known is None or known[0][0] != str(SETTINGS):
                return {}
    _CACHE["looked"] = now
    return _CACHE["d"]


def _load():
    """The settings in the file. Raises OSError when the file is there but cannot be read."""
    for p in (SETTINGS, OLD_SECRETS):
        x = files.load(p, None)
        if isinstance(x, dict):
            return _unseal(x)
    return {}


def _read():
    """A copy of the saved settings, to look at. Always looks at the file."""
    _CACHE["looked"] = 0.0
    return copy.deepcopy(_peek())


def _edit():
    """The saved settings, to change and hand to _write (under _SAVE). What cannot be read is never written over."""
    try:
        return _load()
    except OSError:
        raise ValueError("Your saved settings could not be read just now, so nothing was changed. Try again in a moment.") from None


def _secret_keys(bid):
    return [f["key"] for f in B.ALL[bid].fields if f.get("secret", True)]


def _seal(d):
    """A copy of the settings with every secret broker field, and today's logins, encrypted (Windows; see lab.secure)."""
    out = dict(d)
    for bid in B.ALL:
        a = out.get(bid)
        if isinstance(a, dict):
            a = dict(a)
            for k, v in (a.pop("_sealed", None) or {}).items():
                a[k] = a.get(k) or v
            for k in _secret_keys(bid):
                if a.get(k):
                    a[k] = SEC.seal(str(a[k]))
            out[bid] = a
    if isinstance(out.get("sessions"), dict) and out["sessions"] and SEC.PROTECT["on"]():
        out["sessions"] = SEC.seal(json.dumps(out["sessions"]))
    return out


def _unseal(d):
    out = dict(d)
    for bid in B.ALL:
        a = out.get(bid)
        if isinstance(a, dict):
            out[bid] = {k: SEC.open_(v) for k, v in a.items()}
            shut = {k: v for k, v in a.items() if SEC.is_sealed(v) and not out[bid][k]}
            if shut:                         # Windows would not open these: kept as they are, so the next save does not blank them
                out[bid]["_sealed"] = shut
    if SEC.is_sealed(out.get("sessions")):
        try:
            out["sessions"] = json.loads(SEC.open_(out["sessions"]) or "{}")
        except ValueError:
            out["sessions"] = {}
    return out


def protect_saved():
    """Encrypt keys saved by an earlier version in plain text (once, at start-up, on Windows)."""
    if not SEC.PROTECT["on"]():
        return False
    try:
        raw = json.loads(SETTINGS.read_text())
    except Exception:
        return False
    plain = any(isinstance(raw.get(bid), dict) and any(raw[bid].get(k) and not SEC.is_sealed(raw[bid][k]) for k in _secret_keys(bid))
                for bid in B.ALL) or (isinstance(raw.get("sessions"), dict) and bool(raw["sessions"]))
    if plain:
        with _SAVE:
            _write(_edit())
    return plain


def _keys(bid, d=None):
    a = (d if d is not None else _peek()).get(bid)
    a = a if isinstance(a, dict) else {}
    return {f["key"]: str(a.get(f["key"], "")).strip() for f in B.ALL[bid].fields}


def _login_keys(bid):
    """The keys, and the return address saved in the user's broker app when it is not ours."""
    a = _peek().get(bid)
    return {**_keys(bid), "redirect": str((a if isinstance(a, dict) else {}).get("redirect") or "")}


def clean_redirect(bid, url):
    """The return address exactly as typed, once it is one a login may be sent to. "" for our own."""
    url = str(url or "").strip()
    if not url or url == B.ALL[bid].redirect():
        return ""
    try:
        u = urllib.parse.urlparse(url)
        host, _port = u.hostname, u.port                # .port raises on a port that is not a number
    except ValueError:
        host = u = None
    here = host in ("127.0.0.1", "localhost")
    if not host or len(url) > 300 or any(c.isspace() for c in url) or u.username or not (u.scheme == "https" or u.scheme == "http" and here):
        raise ValueError("That redirect address does not look right. Copy the whole Redirect URL from your broker app; it starts with "
                         "https:// (or http://127.0.0.1).")
    return url


def saved(bid, d=None):
    return bid in B.ALL and all(_keys(bid, d).values())


def mode():
    d = _peek()
    m = d.get("mode")
    if m == "free" or m in B.ALL:
        return m
    return "angel" if saved("angel", d) else "free"


def enabled():
    m = mode()
    return m != "free" and saved(m)


def _write(d):
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)      # readable only by you (no effect on Windows)
    with os.fdopen(fd, "w") as f:
        f.write(json.dumps(_seal(d), indent=1))
    files.replace(tmp, SETTINGS)
    _CACHE.update(key=None)                  # read it again at the next question
    if OLD_SECRETS.exists():                 # one place for the keys from now on
        try:
            old = json.loads(OLD_SECRETS.read_text())
            if "angel" in old:
                old.pop("angel")
                if old:
                    OLD_SECRETS.write_text(json.dumps(old, indent=1))
                else:
                    OLD_SECRETS.unlink()
        except Exception:
            pass


def _clean(msg, bid=None):
    """An error sentence with every saved key blotted out, in case a broker repeats one back."""
    msg = str(msg)[:400]
    vals = [v for v in (_keys(bid).values() if bid in B.ALL else []) if len(v) >= 4]
    vals += [str(v) for _d, s in list(_SESSIONS.values()) for v in (s or {}).values() if len(str(v)) >= 4]
    for v in vals:
        msg = msg.replace(v, "•••")
    return msg[:200]


# ----------------------------------------------------------------------------- today's login
def _day(b):
    """Daily brokers drop every login early in the morning (6 to 7 a.m.); the others are renewed each calendar day."""
    n = M.now_ist()
    return str((n - dt.timedelta(hours=7)).date() if b.daily else n.date())


def _session(bid):
    """Today's login of one broker, or None. Each broker keeps its own, so one login never replaces another's."""
    b = B.ALL[bid]
    day = _day(b)
    got = _SESSIONS.get(bid)
    if got and got[0] == day:
        return got[1]
    x = (_peek().get("sessions") or {}).get(bid) or {}
    if b.daily and x.get("day") == day:
        _SESSIONS[bid] = (day, x["s"])
        return x["s"]
    return None


def _keep(bid, s):
    """Remember today's login. Only the daily brokers' is written down, so a restart does not ask again."""
    b = B.ALL[bid]
    _SESSIONS[bid] = (_day(b), s)
    if mode() == bid:
        STATUS["login"] = int(time.time())
    if b.daily:
        with _SAVE:
            d = _edit()
            d.setdefault("sessions", {})[bid] = {"day": _day(b), "s": s}
            _write(d)


def _drop(bid):
    _SESSIONS.pop(bid, None)
    with _SAVE:
        d = _edit()
        if (d.get("sessions") or {}).pop(bid, None):
            _write(d)


# ----------------------------------------------------------------------------- what the page may see and do
def public_status():
    """The mode and the feed state. Never a key, not even part of one."""
    d, m = _read(), mode()
    b = B.ALL.get(m)
    return {"mode": m, "name": b.name if b else None, "speed": b.speed if b else None, "daily": bool(b and b.daily), "has_keys": saved(m, d) if b else False,
            "saved": [i for i in B.ALL if saved(i, d)],
            "redirects": {i: d[i]["redirect"] for i, x in B.ALL.items() if x.sends_redirect and isinstance(d.get(i), dict) and d[i].get("redirect")},
            "state": STATUS["state"], "error": STATUS["error"], "subscribed": STATUS["subscribed"],
            "ticks": STATUS["ticks"], "since": STATUS["since"], "library": websocket is not None,
            "stream": {"state": STATUS["stream_state"], "error": STATUS["stream_error"], "streamed": STATUS["streamed"],
                       "limit": STATUS["stream_limit"], "polled": STATUS["polled"], "can": bool(b and (b.kind == "ws" or b.stream)),
                       "list": stream_list()}}


def cards():
    return [b.card() for b in B.ALL.values()]


def _broker(bid):
    if bid not in B.ALL:
        raise ValueError("Choose a broker first.")
    return B.ALL[bid]


def set_mode(m):
    if m != "free":
        b = _broker(m)
        if not saved(m):
            raise ValueError(f"Save your {b.name} keys first.")
    with _SAVE:
        d = _edit()
        d["mode"] = m
        _write(d)
    restart()


def save_keys(body):
    """Check the keys with a real login first; save them only if the broker accepts them.
    Daily brokers can only be checked on their own login page: there the keys are saved and the page address is returned."""
    bid = body.get("broker") or "angel"
    b = _broker(bid)
    keys = {f["key"]: str(body.get(f["key"], "")).strip() for f in b.fields}
    missing = [f["label"] for f in b.fields if not keys[f["key"]]]
    if missing:
        raise ValueError("Fill in every box: " + ", ".join(missing))
    back = clean_redirect(bid, body.get("redirect")) if b.sends_redirect and body.get("redirect") is not None else None
    if b.kind == "ws" and websocket is None:
        raise ValueError("A library is missing. Close the dashboard, run install.bat (Windows) or install.sh (Mac) again, then start it.")
    s = None
    if not b.daily:
        try:
            s = _login(b, keys)
        except ValueError as e:
            msg = str(e)
            for v in keys.values():
                msg = msg.replace(v, "•••") if len(v) >= 4 else msg
            raise ValueError(msg)
    with _SAVE:
        d = _edit()
        old = d.get(bid) if isinstance(d.get(bid), dict) else {}
        back = old.get("redirect") if back is None else back       # not asked about: keep the one saved before
        d[bid] = {**keys, "redirect": back} if back else keys
        (d.get("sessions") or {}).pop(bid, None)
        d["mode"] = bid
        _write(d)
    _SESSIONS.pop(bid, None)               # the old keys' login does not count for the new ones
    restart(bid, s)
    return None if s is not None else login_url(bid)


def login_url(bid, redirect=None):
    """Start a daily login. `redirect`: the return address saved in the broker app, when the user has just set it."""
    b = _broker(bid)
    if not b.daily or not saved(bid):
        raise ValueError(f"Save your {b.name} keys first.")
    if b.sends_redirect and redirect is not None:
        back = clean_redirect(bid, redirect)
        with _SAVE:
            d = _edit()
            if (d[bid].get("redirect") or "") != back:
                d[bid].pop("redirect", None)
                if back:
                    d[bid]["redirect"] = back
                _write(d)
    state = secrets.token_urlsafe(12)
    _PENDING[bid] = (state, time.time())
    return b.login_url(_login_keys(bid), state)


def pasted_answer(bid, text):
    """What the user pasted after logging in, the whole address or only the code -> the values in it."""
    b, text = _broker(bid), str(text or "").strip()
    q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(text).query or text).items()}
    if not q and b.code_name and len(text) > 20 and not any(c.isspace() or c in "/?&=" for c in text):
        q = {b.code_name: text}
    return q


def finish_login(bid, q):
    """The broker's login page came back with its one-time code (or the user pasted that address)."""
    b = _broker(bid)
    state, t = _PENDING.get(bid, (None, 0))
    if not state or time.time() - t > 900:
        raise ValueError(f"This login was not started from Market Lab, or it took too long. Press Log in to {b.name} again.")
    if q.get("state") and bid in ("fyers", "paytm", "iifl") and not secrets.compare_digest(q["state"], state):
        raise ValueError(f"This login does not belong to the one Market Lab started. Press Log in to {b.name} again.")
    try:
        from ps.feed import runtime as RT
        with RT.kind("login", patience=30):
            s = b.exchange(_keys(bid), q)
    except (KeyError, TypeError):
        raise ValueError(f"{b.name} sent an answer Market Lab does not understand. Press Log in and try again.")
    except ValueError as e:
        raise ValueError(_clean(e, bid))
    _PENDING.pop(bid, None)
    with _SAVE:
        d = _edit()
        d["mode"] = bid
        _write(d)
    restart(bid, s)
    return b.name


def forget_keys(bid=None):
    """Delete one broker's keys from this computer (all of them when no broker is named)."""
    with _SAVE:
        d = _edit()
        for i in ([bid] if bid in B.ALL else list(B.ALL)):
            d.pop(i, None)
            _SESSIONS.pop(i, None)
            (d.get("sessions") or {}).pop(i, None)
            if d.get("mode") == i:
                d["mode"] = "free"
        if d.get("mode") not in B.ALL:
            d["mode"] = "free"
        _write(d)
    restart()


# ----------------------------------------------------------------------------- ticks in
def _store(sym, k, src=None, via=None, asked=False):
    """Take one tick (`src`: "stream" or "poll", where it came from). `t` is the exchange's time when the broker sends it; otherwise a price counts as new only
    when something changed, so a closed market never writes fake candles. `asked`: the values came from a request, even
    though the stock is also streamed, so they say nothing about the health of the stream connection."""
    k = {a: v for a, v in k.items() if v or a == "ltp"}
    if "ltp" in k and not k["ltp"]:
        k.pop("ltp")
    if not k:
        return
    now = time.time()
    with _LOCK:
        cur = HUB.get(sym)
        timed = "t" in k
        # two brokers stream this stock and this one is behind: its older trade must not replace the newer price
        behind = (timed and cur is not None and via and cur.get("via") not in (None, via) and k["t"] < (cur.get("t") or 0)
                  and now - (cur.get("rt") or 0) < 10)
    if behind:
        return _hand_on(sym, k, src, via)
    with _LOCK:
        cur = HUB.get(sym)
        moved = timed or (cur is not None and any(cur.get(a) != k[a] for a in ("ltp", "vol") if a in k and cur.get(a)))
        if cur is not None and not timed and all(cur.get(a) == v for a, v in k.items()):
            return                           # nothing new: do not wake the page
        cur = dict(cur or {})
        if cur.get("rt") and _ist_day(cur["rt"]) != _ist_day(now):      # the app stayed open overnight
            cur.pop("prev", None)
        day = any(a in k for a in _DAY_FIGURES)
        if _of_an_earlier_day(cur.get("day_t"), now, day):              # yesterday's open, high, low and volume
            for a in _DAY_FIGURES:
                cur.pop(a, None)
        cur.update(k)
        if day:
            cur["day_t"] = now
        if not timed and moved:
            cur["t"] = now
        cur["seq"] = STATUS["ticks"]
        cur.setdefault("ltp", None)          # a previous close can arrive before the first price
        if src:
            cur["src"] = src
        if via:
            cur["via"] = via
        cur["rt"] = now                      # when it reached this computer
        HUB[sym] = cur
        if moved and k.get("ltp") and abs(now - cur.get("t", 0)) < 300:
            ist = M.now_ist()
            if _MIN_DAY["d"] != ist.date():
                MIN.clear(); _MIN_DAY["d"] = ist.date()
            if 555 <= ist.hour * 60 + ist.minute <= 930 and ist.weekday() < 5:
                MIN.setdefault(sym, {})[int(cur["t"]) // 60 * 60] = k["ltp"]
        STATUS["ticks"] += 1
    _hand_on(sym, k, "poll" if asked else src, via)


_DAY_FIGURES = ("open", "high", "low", "vol")
PRE_OPEN = 9 * 3600 + 7 * 60           # the pre-open session has found the day's opening price (about 09:08); before it brokers
OPEN = 9 * 3600 + 15 * 60              # still send yesterday's figures


def _of_an_earlier_day(told, now, new):
    """Do the day's figures received at `told` belong to an earlier day? Those of before the pre-open session do, and they go
    when new ones come (`new`) or the market opens, whichever is first."""
    if not told:
        return False
    if _ist_day(told) != _ist_day(now):
        return True
    a, b = int(told + 19800) % 86400, int(now + 19800) % 86400
    return a < PRE_OPEN <= b and (new or b >= OPEN)


def _ist_day(t):
    return int(t + 19800) // 86400


def _until_open():
    """Seconds until this day's prices are asked for again (08:55), or infinity when that is not today."""
    n = M.now_ist()
    left = (8 * 60 + 55) * 60 - (n.hour * 3600 + n.minute * 60 + n.second)
    return left + 1 if left >= 0 and n.weekday() < 5 else float("inf")


def _login(b, keys):
    """The broker's login: allowed even after it asked twice for fewer requests today (without it there is no stream)."""
    from ps.feed import runtime as RT
    with RT.kind("login", patience=30):
        return b.login(keys)


def _hand_on(sym, k, src, via):
    for fn in TICK_HOOKS:
        try:
            fn(sym, k, src, via)
        except Exception:
            pass


def _guard_url(url):
    """Paper only: never open a broker's order or trade-update socket."""
    from ps.feed.guard import check_url
    check_url(url)


def _heard(via):
    for fn in MSG_HOOKS:
        try:
            fn(via)
        except Exception:
            pass


def _ended(via):
    """A stream connection is gone: its stocks are not live any more."""
    for fn in CLOSED_HOOKS:
        try:
            fn(via)
        except Exception:
            pass


def _open_hours():
    n = M.now_ist()
    return n.weekday() < 5 and 8 * 60 + 55 <= n.hour * 60 + n.minute <= 15 * 60 + 45


class Feed:
    def __init__(self, bid, symbols, log=print, status=None):
        self.b, self.keys, self.log = B.ALL[bid], _keys(bid), log
        self.status = STATUS if status is None else status      # a second broker's stream keeps its own status
        self.names = self.b.wire(symbols)
        self.ws, self.off, self.fail, self.got = None, threading.Event(), None, 0
        self.sws, self.live_stream, self.stream_thread = None, set(), None

    def close(self):
        self.off.set()
        for w in (self.ws, self.sws):
            try:
                if w:
                    w.close()
            except Exception:
                pass

    def restream(self):
        """The streamed list changed: drop the stream connection; it reconnects with the new list."""
        try:
            if self.sws:
                self.sws.close()
        except Exception:
            pass

    def _live(self):
        self.status.update(state="live", since=int(time.time()), error=None, subscribed=len(self.names))
        self.log(f"live prices: {self.b.name}, {len(self.names)} symbols")

    def run(self, s):
        (self._run_ws if self.b.kind == "ws" else self._run_rest)(s)

    # one live connection, the broker pushes
    def _run_ws(self, s):
        b, back = self.b, {self.b.key(x, v): x for x, v in self.names.items()}
        url, headers = b.ws(self.keys, s)
        _guard_url(url)
        hello = getattr(b, "hello", None)
        state = {"in": False}

        def pinger(ws):
            while not self.off.wait(b.ping[0]):
                try:
                    ws.send(b.ping[1])
                except Exception:
                    return

        def on_open(ws):
            if b.on_open(ws, self.keys, s, self.names):
                state["in"] = True
                self._live()
            if b.ping:
                threading.Thread(target=pinger, args=(ws,), daemon=True).start()

        def on_message(ws, msg):
            if self.off.is_set():
                return
            _heard(self.b.id)
            try:
                if not state["in"] and hello:
                    if hello(msg):
                        state["in"] = True
                        b.subscribe(ws, self.names)
                        self._live()
                    return
                ticks = b.parse(msg)
            except B.Refused as e:
                self.fail = e
                ws.close()
                return
            except Exception:
                return                       # one unreadable message never stops the feed
            for name, k in ticks:
                sym = back.get(name)
                if sym:
                    self.got += 1
                    _store(sym, k, "stream", self.b.id)

        def on_error(ws, e):
            code = getattr(e, "status_code", None)
            if code in (400, 401, 403) and not self.fail:
                self.fail = B.Refused(f"{b.name} did not accept the connection (HTTP {code}). Either today's login has ended, or this account has no live-data plan.")
            elif not self.fail:
                self.fail = ValueError(f"Connection to {b.name} lost: {str(e)[:120]}")

        self.status.update(stream_state="all", streamed=len(self.names), stream_limit=len(self.names), polled=0, stream_error=None)
        self.ws = websocket.WebSocketApp(url, header=headers, on_open=on_open, on_message=on_message, on_error=on_error)
        self.ws.run_forever(ping_interval=0)
        _ended(self.b.id)
        if self.off.is_set():
            return
        if isinstance(self.fail, B.Refused) or not self.got:
            raise self.fail or B.Refused(f"{b.name} closed the connection without sending a price.")
        self.status["state"] = "reconnecting"

    # asked again and again, inside the broker's limits
    def _run_rest(self, s):
        b, memo, misses = self.b, {}, 0
        self.status.update(stream_state="none" if not b.stream else "waiting", streamed=0, stream_limit=0, polled=len(self.names), stream_error=None)
        while not self.off.is_set():
            t0 = time.time()
            live = set(self.live_stream) if not b.stream_also_poll else set()
            try:
                live |= set(POLL_SKIP["fn"]() or ()) if POLL_SKIP["fn"] else set()     # another broker streams these
            except Exception:
                pass
            w = {x: v for x, v in self.names.items() if x not in live}
            self.status["polled"] = len(w)
            try:
                for batch in (b.sweep(self.keys, s, w, memo) if w else ()):
                    if self.off.is_set():
                        return
                    for sym, k in batch:
                        self.got += 1
                        _store(sym, k, "stream" if sym in self.live_stream else "poll", self.b.id, asked=True)
                    if batch and self.status.get("state") != "live":
                        self._live()
                    if self.off.wait(b.gap):
                        return
                misses = 0
                if not w and self.status.get("state") != "live":
                    self._live()                 # nothing left to ask for: other brokers stream every stock
                self._start_stream(s)
            except B.Refused:
                raise
            except B.Later as e:             # the app's own request allowance, not the broker: the stream carries on alone
                self._start_stream(s)
                if self.live_stream and self.status.get("state") != "live":
                    self._live()
                self.off.wait(min(60.0, max(5.0, e.wait)))
                continue
            except ValueError as e:          # a hiccup: wait a little longer each time, keep the last prices
                misses += 1
                if misses >= 5 or not self.got:
                    raise
                self.off.wait(min(60, 5 * misses))
            rest = b.every - (time.time() - t0)
            self.off.wait(max(0.0, rest) if _open_hours() else min(b.closed_every, _until_open()))   # market closed: look in now and then


    def _start_stream(self, s):
        b = self.b
        if b.stream and (websocket is not None or getattr(b, "stream_mqtt", False)) and self.stream_thread is None:
            self.stream_thread = threading.Thread(target=self._stream_loop, args=(s,), daemon=True)
            self.stream_thread.start()

    # a live stream next to the polling, for as many symbols as the broker allows on this account
    def _stream_loop(self, s):
        b, wait = self.b, 2
        while not self.off.is_set():
            if not _open_hours():
                self.live_stream.clear()
                self.status.update(stream_state="market closed", streamed=0)
                self.off.wait(60)
                continue
            limit = b.stream_limit()
            pick = choose_stream(list(self.names), limit)
            names = {x: v for x, v in b.stream_names(pick).items() if x in pick}
            self.status.update(stream_limit=limit)
            if not names:
                self.status.update(stream_state="none", streamed=0)
                self.off.wait(300)
                continue
            back = {v: x for x, v in names.items()}
            state, gone, err = {"in": False, "got": 0}, threading.Event(), {"e": None}

            def pinger(ws):
                while not gone.wait(b.stream_ping[0]) and not self.off.is_set():
                    try:
                        ws.send(b.stream_ping[1], 0x2 if isinstance(b.stream_ping[1], (bytes, bytearray)) else 0x1)
                    except Exception:
                        return

            def on_open(ws):
                try:
                    if b.stream_open(ws, self.keys, s, names):
                        state["in"] = True
                except Exception as e:
                    err["e"] = e
                    ws.close()
                    return
                if b.stream_ping:
                    threading.Thread(target=pinger, args=(ws,), daemon=True).start()

            def on_message(ws, msg):
                if self.off.is_set():
                    return
                _heard(self.b.id)
                try:
                    if not state["in"]:
                        if b.stream_hello(msg, ws):
                            state["in"] = True
                            b.stream_subscribe(ws, names)
                            self.status.update(stream_state="subscribing", stream_error=None)
                        return
                    ticks = b.stream_parse(msg, ws)
                except B.Refused as e:
                    err["e"] = e
                    ws.close()
                    return
                except ValueError as e:      # the broker said something is wrong (a refused list): reconnect
                    err["e"] = e
                    ws.close()
                    return
                except Exception:
                    return                   # one unreadable message never stops the stream
                for name, k in ticks:
                    sym = back.get(name)
                    if sym and k:
                        state["got"] += 1
                        self.live_stream.add(sym)
                        _store(sym, k, "stream", self.b.id)
                if state["got"]:
                    self.status.update(stream_state="live", streamed=len(self.live_stream), stream_error=None)

            def on_error(ws, e):
                if not err["e"]:
                    code = getattr(e, "status_code", None)
                    err["e"] = B.Refused(f"{b.name} refused the live stream (HTTP {code}).") if code in (401, 403) else \
                        ValueError(f"{b.name} live stream lost: {str(e)[:120]}")

            def on_tick(name, k):                # streams that are not WebSockets (IIFL's MQTT) hand ticks here
                sym = back.get(name)
                if sym and k:
                    state["got"] += 1
                    self.live_stream.add(sym)
                    _store(sym, k, "stream", self.b.id)
                    if state["got"] == 1 or state["got"] % 200 == 0:
                        self.status.update(stream_state="live", streamed=len(self.live_stream), stream_error=None)

            try:
                if getattr(b, "stream_mqtt", False):
                    b.stream_run(self.keys, s, names, on_tick, self.off, lambda: _heard(self.b.id))
                else:
                    url, headers = b.stream_ws(self.keys, s)
                    _guard_url(url)
                    self.sws = websocket.WebSocketApp(url, header=headers or [], on_open=on_open, on_message=on_message, on_error=on_error)
                    self.sws.run_forever(ping_interval=0)
            except B.Refused as e:
                err["e"] = e
            except Exception as e:
                err["e"] = err["e"] or ValueError(f"{b.name} live stream: {str(e)[:120]}")
            gone.set()
            self.live_stream.clear()             # those symbols go back to the polling at once
            _ended(b.id)
            if self.off.is_set():
                return
            e = err["e"]
            if isinstance(e, B.Refused):         # do not keep knocking: polling carries on for every symbol
                self.status.update(stream_state="off", streamed=0, stream_error=_clean(e, b.id))
                self.log(f"live stream: {_clean(e, b.id)}")
                self.off.wait(1800)
                continue
            self.status.update(stream_state="reconnecting", streamed=0, stream_error=_clean(e, b.id) if e else None)
            wait = 2 if state["got"] else min(wait * 2, 300)
            self.off.wait(wait * (0.75 + random.random() * 0.5))     # back off, with jitter, so many apps do not retry in step


# ----------------------------------------------------------------------------- which symbols get the stream
def stream_list():
    """The user's own list of symbols to stream first (kept on this computer, in settings.json)."""
    v = _read().get("stream_list")
    return [str(x).upper() for x in v if str(x).strip()] if isinstance(v, list) else []


def set_stream_list(symbols):
    clean = []
    for x in symbols or []:
        x = str(x).strip().upper()
        if x and x not in clean and len(x) <= 25 and all(c.isalnum() or c in "&-_" for c in x):
            clean.append(x)
    with _SAVE:
        d = _edit()
        d["stream_list"] = clean[:5000]
        _write(d)
    f = _CUR.get("feed")
    if f:
        f.restream()
    return clean


def choose_stream(symbols, limit):
    """The symbols the stream carries, in order: indices, stocks with open paper trades (STREAM_FIRST), the user's own list, what the app ranks first
    (STREAM_PRIORITY), then the rest. Only symbols the feed knows, and at most `limit`."""
    have, out = set(symbols), []
    first, paper = [], []
    try:
        paper = list(STREAM_FIRST["fn"]() or []) if STREAM_FIRST["fn"] else []
    except Exception:
        paper = []
    try:
        first = list(STREAM_PRIORITY["fn"]() or []) if STREAM_PRIORITY["fn"] else []
    except Exception:
        first = []
    for x in list(INDEX_TOKENS) + paper + stream_list() + first + list(symbols):
        if x in have and x not in out:
            out.append(x)
        if len(out) >= limit:
            break
    return out[:max(0, limit)]


def sources():
    """symbol -> "stream" or "poll": where each symbol's latest price came from."""
    with _LOCK:
        return {s: v.get("src") for s, v in HUB.items() if v.get("src")}


# ----------------------------------------------------------------------------- the loop
def _clear():
    with _LOCK:
        HUB.clear()
        MIN.clear()
    STATUS.update(since=None, subscribed=0, error=None, stream_state=None, stream_error=None, streamed=0, polled=0)


def restart(bid=None, s=None):
    """Apply a new choice at once: drop the current connection; the loop picks up the new mode and keys.
    With `s`, the login that was just made is used, so the broker is not asked twice. The other brokers' logins stay."""
    _SESSIONS.pop(mode(), None)            # log in again (a daily broker's login is read back from the settings file)
    if s is not None:
        _keep(bid, s)
    f = _CUR.get("feed")
    if f:
        f.close()
    _clear()
    STATUS["state"] = "connecting" if enabled() else "free"
    _WAKE.set()


def reconnect():
    """Drop the current connection and connect again at once, keeping today's login (used when the stream has gone
    silent)."""
    f = _CUR.get("feed")
    if f:
        f.close()
    STATUS["state"] = "reconnecting"
    _WAKE.set()


def run(symbols_fn, log=print):
    """Keep the chosen broker's feed up: log in each day, reconnect with growing pauses.
    In the free mode it just waits, so switching on the page takes effect without a restart."""
    wait = 2
    while True:
        _WAKE.clear()
        bid = mode()
        if bid == "free" or not saved(bid):
            if HUB:
                _clear()
            STATUS["state"] = "free"
            _WAKE.wait(5)
            wait = 2
            continue
        b = B.ALL[bid]
        if b.kind == "ws" and websocket is None:
            STATUS["state"] = "library missing"
            _WAKE.wait(5)
            continue
        try:
            s = _session(bid)
            if s is None:
                if b.daily:
                    if STATUS["state"] != "login":
                        why = STATUS["error"]
                        _clear()
                        STATUS.update(state="login", error=why)
                    _WAKE.wait(20)
                    wait = 2
                    continue
                STATUS["state"] = "connecting"
                s = _login(b, _keys(bid))
                if mode() != bid:
                    continue
                _keep(bid, s)
            if STATUS["state"] != "reconnecting":
                STATUS["state"] = "connecting"
            f = _CUR["feed"] = Feed(bid, symbols_fn(), log)
            if mode() != bid:                # switched while we were preparing
                continue
            f.run(s)
            wait = 2
        except B.Refused as e:               # do not hammer a broker that says no
            if mode() == bid and not _WAKE.is_set():
                msg = _clean(e, bid)
                STATUS.update(state="error", error=msg)
                log(f"live prices: {msg}")
                _drop(bid)
                wait = max(wait, 60)
        except Exception as e:
            if mode() == bid and not _WAKE.is_set():
                msg = _clean(e, bid)
                STATUS.update(state="error", error=msg)
                log(f"live prices: {msg}")
        finally:
            f, _CUR["feed"] = _CUR["feed"], None
            if f is not None:
                f.close()                    # its stream thread too: a second connection beside the next one is refused
        if _WAKE.wait(wait):
            wait = 2
            continue
        wait = min(wait * 2, 1800)


# ----------------------------------------------------------------------------- prices out
def minute_closes(sym):
    """Today's 1-minute closes for `sym` built from live ticks: {minute_epoch: close}, or {}."""
    with _LOCK:
        return dict(MIN.get(sym) or {})


def snapshot(since=-1):
    """Ticks changed after sequence number `since` (all of them when since < 0), each with the previous close its day's
    change is measured from (day_base)."""
    with _LOCK:
        out = {s: dict(v) for s, v in HUB.items() if v.get("ltp") and (since < 0 or v.get("seq", 0) > since)}
    last = _shown_session()
    if last:
        for s, v in out.items():
            v["prev"] = _base(s, v["ltp"], v.get("prev"), last)
    return out


_BASES = {}            # (symbol, day) -> (when read, that day's close, the close before it)


def _shown_session(now=None):
    """The session on screen while none is on: the last one that has begun. None from 09:00 to 15:30 on a trading day."""
    n = now or M.now_ist()
    m, hol = n.hour * 60 + n.minute, M.holidays()
    d = n.date()
    if M.is_trading_day(d, hol) and m >= 540:
        return None if m < 930 else d
    for _ in range(15):
        d -= dt.timedelta(days=1)
        if M.is_trading_day(d, hol):
            return d
    return None


def _base(sym, ltp, prev, last):
    if not ltp or not prev:
        return prev
    hit = _BASES.get((sym, last))
    if hit is None or time.time() - hit[0] > (900 if hit[1] and hit[2] else 60):
        from lab import bars
        this = before = None
        try:
            c = bars.load(sym, "1d")["close"].dropna().iloc[-8:]
            days = [t.date() for t in c.index]
            this = next((float(x) for t, x in zip(days, c) if t == last), None)
            old = [(t, float(x)) for t, x in zip(days, c) if t < last]
            d, hol = last - dt.timedelta(days=1), M.holidays()
            while not M.is_trading_day(d, hol) and (last - d).days < 12:
                d -= dt.timedelta(days=1)
            if old and old[-1][0] == d:                    # the session before, not one from last week: that would show several days' move
                before = old[-1][1]
        except Exception:
            pass
        if len(_BASES) > 5000:
            _BASES.clear()
        hit = _BASES[(sym, last)] = (time.time(), this, before)
    _, this, before = hit
    end = this or ltp                          # that session's close; without its candle, the last price
    if abs(prev / end - 1) > (0.004 if this else 0.0005):
        return prev                            # the broker still sends the close before the session shown
    if before and abs(ltp / before - 1) <= 0.30:
        return before if abs(prev - end) < abs(prev - before) else prev
    return None                                # rolled on, and the close before is not known: no change is better than 0%


def day_base(sym, ltp, prev, now=None):
    """The close the day's change is measured from. Once a session is over (FYERS: after midnight, so all weekend) a
    broker's "previous close" becomes that session's own close, and every stock would show 0.00%. While no session is on,
    the change shown is the last session's, from the stored close before it."""
    last = _shown_session(now)
    return _base(sym, ltp, prev, last) if last else prev


# ----------------------------------------------------------------------------- history from the broker
def history_broker():
    """The broker in use when it is logged in today and can download history, else None."""
    m = mode()
    b = B.ALL.get(m)
    if not b or not saved(m) or not b.history_tfs or STATUS.get("state") != "live" or not _session(m):
        return None
    return b


def history(sym, tf, start, end):
    """Past candles of one of our symbols from the broker in use: a list of [epoch, o, h, l, c, v].
    Raises LookupError when no logged-in broker can give history."""
    b = history_broker()
    if b is None or tf not in b.history_tfs:
        raise LookupError("no broker history")
    name = b.wire([sym]).get(sym)
    if not name:
        raise LookupError(f"{b.name} has no name for {sym}")
    return b.history(_keys(b.id), _session(b.id), name, tf, start, end)
