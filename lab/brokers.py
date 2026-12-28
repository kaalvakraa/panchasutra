"""The brokers Market Lab can take live prices from: how to log in, how to ask for prices, how to read the answer.

Every broker is one small class. Market data only: nothing in this file can place, change or cancel an order.
Login addresses and price formats follow each broker's own public API documentation (linked in `docs`).

  kind "ws"    one live connection, the broker pushes every change
  kind "rest"  the broker is asked again and again, as fast as its limits allow

  daily False  Market Lab logs in by itself every day (with your TOTP secret or a long-lived token)
  daily True   the broker insists that you log in on its own website once a day; the page gives you the button"""
import base64
import csv
import gzip
import hashlib
import hmac
import io
import json
import os
import re
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from ps import files
from sm import market as M

DIR = M.DATA / "brokers"
PORT = int(os.environ.get("MARKETLAB_PORT", "8810"))
HOME_PORT = PORT          # the port in the address people save in their broker app: it stays the same when PORT is
                          # taken and the engine moves, because a broker refuses a login whose address has changed
INDICES = ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX")
NSE_INDEX_TOKENS = {"NIFTY": "26000", "BANKNIFTY": "26009", "FINNIFTY": "26037", "MIDCPNIFTY": "26074"}
qs = urllib.parse.quote


class Refused(ValueError):
    """The broker said no to the login or the token: ask the user, do not hammer the broker."""


class NoData(Refused):
    """The login works but the account has no market-data access."""


# ------------------------------------------------------------------------------------------------ small helpers
def _message(body):
    """The human sentence inside a broker's error answer, whatever it is called there."""
    try:
        d = json.loads(body)
    except Exception:
        return ""
    stack = [d]
    while stack:
        x = stack.pop(0)
        if isinstance(x, dict):
            for k in ("message", "errorMessage", "emsg", "errMsg", "Message", "error_message", "remarks", "description"):
                if isinstance(x.get(k), str) and x[k].strip():
                    return x[k].strip()[:160]
            stack += [v for v in x.values() if isinstance(v, (dict, list))]
        elif isinstance(x, list):
            stack += x[:3]
    return ""


class Later(ValueError):
    """The app itself holds a request back to stay inside the broker's limit. `wait`: seconds until it may go
    (infinity: not any more today)."""

    def __init__(self, msg, wait=60.0):
        super().__init__(msg)
        self.wait = wait


SLOW = re.compile(r"access rate|rate\s*limit|too many (?:requests|hits)|limit reached", re.I)      # "slow down", in a broker's own words
BEFORE_CALL = []      # fn(who, url) before every request: the feed layer's request budget
ON_429 = []           # fn(who) after a "too many requests" answer


def call(who, url, headers=None, body=None, form=None, text=None, timeout=20, method=None):
    """One HTTPS request, JSON back. Raises Refused / ValueError with a sentence the user can act on.
    Every address passes the paper-only guard first: no order, position or funds address is ever called."""
    from ps.feed.guard import check_url
    check_url(url)
    for fn in BEFORE_CALL:
        fn(who, url)
    h = {"Accept": "application/json", "User-Agent": "MarketLab/3", **(headers or {})}
    data = None
    if body is not None:
        data = json.dumps(body).encode(); h.setdefault("Content-Type", "application/json")
    elif form is not None:
        data = urllib.parse.urlencode(form).encode(); h.setdefault("Content-Type", "application/x-www-form-urlencoded")
    elif text is not None:
        data = text.encode(); h.setdefault("Content-Type", "text/plain")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h, method=method), timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        raw = e.read() or b""
        msg = _message(raw) or f"HTTP {e.code}"
        # Angel One says "Access denied because of exceeding access rate" with a 403: not a no to the login
        slow = e.code == 429 or bool(SLOW.search(raw[:2000].decode("utf-8", "replace")))
        if e.code in (400, 401, 403) and not slow:
            raise Refused(f"{who} refused: {msg}")
        if slow:
            for fn in ON_429:
                try:
                    fn(who)
                except Exception:
                    pass
            raise ValueError(f"{who} asked to slow down (too many requests). Trying again in a moment.")
        raise ValueError(f"{who} answered with an error: {msg}")
    except Exception as e:
        raise ValueError(f"Could not reach {who} ({type(e).__name__}). Check your internet connection.")
    try:
        return json.loads(raw)
    except Exception:
        raise ValueError(f"{who} sent an answer that could not be read. Try again in a minute.")


def totp(secret):
    sec = re.sub(r"[\s-]", "", secret).upper()
    try:
        key = base64.b32decode(sec + "=" * (-len(sec) % 8))
    except Exception:
        raise Refused("The TOTP secret is not valid. It is the long text key shown next to the QR code, not the 6-digit code.")
    h = hmac.new(key, struct.pack(">Q", int(time.time()) // 30), hashlib.sha1).digest()
    o = h[-1] & 15
    return str((struct.unpack(">I", h[o:o + 4])[0] & 0x7fffffff) % 1000000).zfill(6)


def sha(*parts):
    return hashlib.sha256("".join(parts).encode()).hexdigest()


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def pb(buf):
    """A small protocol-buffers reader (enough for Upstox's feed): field number -> list of values.
    Varints come back as int, 64-bit fields as float (double), length-delimited fields as bytes."""
    out, i, n = {}, 0, len(buf)

    def varint():
        nonlocal i
        x = shift = 0
        while True:
            b = buf[i]
            i += 1
            x |= (b & 0x7f) << shift
            if b < 0x80:
                return x
            shift += 7
    while i < n:
        key = varint()
        f, wt = key >> 3, key & 7
        if wt == 0:
            v = varint()
        elif wt == 1:
            v = struct.unpack_from("<d", buf, i)[0]
            i += 8
        elif wt == 2:
            ln = varint()
            v = bytes(buf[i:i + ln])
            i += ln
        elif wt == 5:
            v = struct.unpack_from("<f", buf, i)[0]
            i += 4
        else:
            raise ValueError("unreadable protobuf")
        out.setdefault(f, []).append(v)
    return out


def ist_text(epoch, fmt="%Y-%m-%d %H:%M"):
    """Epoch seconds -> India time as text (most brokers' history wants dates in India time)."""
    return time.strftime(fmt, time.gmtime(int(epoch) + 19800))


def _ist_epoch(st):
    """A time.struct_time read as India time -> epoch seconds."""
    import calendar
    return calendar.timegm(st) - 19800


def iso_epoch(t):
    """'2025-01-12T15:15:00+05:30' (or +0530, +05, or no offset = India time) -> epoch seconds."""
    import datetime as _dt
    t = str(t).strip().replace(" ", "T")
    m = re.match(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?)(?:\.\d+)?(Z|[+-]\d{2}(?::?\d{2})?)?$", t)
    if not m:
        raise ValueError(f"unreadable time {t!r}")
    base, off = m.group(1), m.group(2)
    if len(base) == 16:
        base += ":00"
    d = _dt.datetime.strptime(base, "%Y-%m-%dT%H:%M:%S")
    if off in (None, ""):
        secs = 19800
    elif off == "Z":
        secs = 0
    else:
        sign = -1 if off[0] == "-" else 1
        digits = off[1:].replace(":", "")
        secs = sign * (int(digits[:2]) * 3600 + (int(digits[2:4]) * 60 if len(digits) >= 4 else 0))
    return int((d - _dt.datetime(1970, 1, 1)).total_seconds()) - secs


def candles(rows, tcol=0):
    """Broker candle rows [time, o, h, l, c, v, ...] (time as epoch or ISO text) -> [[epoch, o, h, l, c, v], ...] oldest first."""
    out = []
    for r in rows or []:
        try:
            t = r[tcol]
            e = int(t) if isinstance(t, (int, float)) or str(t).isdigit() else iso_epoch(t)
            out.append([e, num(r[1]), num(r[2]), num(r[3]), num(r[4]), num(r[5]) if len(r) > 5 else 0.0])
        except (ValueError, TypeError, IndexError):
            continue
    out.sort(key=lambda x: x[0])
    return out


def hist_fail(who, msg):
    """A history answer that is not candles -> ValueError (with "slow down" when it is about the request rate,
    which makes the history downloader wait a minute and try again)."""
    m = str(msg or "unknown error")
    if re.search(r"rate|exceed|too many|throttl|429", m, re.I):
        raise ValueError(f"{who} asked to slow down (too many requests). Trying again in a moment.")
    raise ValueError(f"{who} history: {m[:160]}")


_NSE = {"t": 0, "d": {}}


def nse_list():
    """NSE symbol -> [exchange token, ISIN]. All brokers use NSE's own token, so one small public list serves them all."""
    if _NSE["d"] and time.time() - _NSE["t"] < 12 * 3600:
        return _NSE["d"]
    DIR.mkdir(parents=True, exist_ok=True)
    f = DIR / "nse.json"
    old = files.load(f, None)                    # none yet, or one cut short when the app was closed: download it
    old = old if isinstance(old, dict) and old else None
    if old is None or time.time() - f.stat().st_mtime > 20 * 3600:
        d = {}
        ua = {"User-Agent": "MarketLab/3"}
        try:
            raw = urllib.request.urlopen(urllib.request.Request("https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz", headers=ua), timeout=60).read()
            for x in json.loads(gzip.decompress(raw)):
                if x.get("segment") == "NSE_EQ" and x.get("trading_symbol") and (x.get("instrument_type") == "EQ" or x["trading_symbol"] not in d):
                    d[x["trading_symbol"]] = [str(x["exchange_token"]), x.get("isin") or ""]
        except Exception:
            try:
                raw = urllib.request.urlopen(urllib.request.Request("https://api.kite.trade/instruments/NSE", headers=ua), timeout=60).read().decode()
                d = {r["tradingsymbol"]: [r["exchange_token"], ""] for r in csv.DictReader(io.StringIO(raw)) if r["segment"] == "NSE"}
            except Exception:
                pass
        if len(d) > 1000:
            files.write(f, json.dumps(d))
            old = d
        elif old is None:
            raise ValueError("Could not download the NSE stock list. Check your internet connection.")
    _NSE.update(t=time.time(), d=old)
    return _NSE["d"]


def chunks(seq, n):
    seq = list(seq)
    return [seq[i:i + n] for i in range(0, len(seq), n)]


def field(key, label, hint, secret=True):
    return {"key": key, "label": label, "hint": hint, "secret": secret}


# ------------------------------------------------------------------------------------------------ the base
class Broker:
    id = name = site = docs = color = ""
    cost = free = speed = ""
    kind = "ws"
    daily = False
    tested = False            # True once it has run with a real account
    proof = ""                # what has run on a real account, in words (shown under the broker's form)
    ready = ()                # what to keep at hand
    fields = ()
    steps = ()                # the tutorial: (title, text with <b>/<code>/<a>)
    gap = 0.25                # rest: seconds between two requests
    every = 1.0               # rest: at least this many seconds per round
    closed_every = 300        # rest: seconds between rounds while the market is closed
    history_tfs = ()          # candle sizes `history` can download ("1m", "5m", "60m", "1d"); empty: none
    ping = None               # ws: (seconds, message)

    sends_redirect = False    # True: the login names the return address, and the broker refuses one that is not saved in its app
    own_page = None           # the broker's own return page, when it offers one (it shows the code to copy)
    code_name = None          # the code's name in the return address, when people may paste the code alone

    def redirect(self, k=None):
        """The return address: the one the user says is saved in their broker app, else ours."""
        return (k or {}).get("redirect") or f"http://127.0.0.1:{HOME_PORT}/broker/{self.id}/callback"

    def login(self, k):
        """Keys -> session. Raises Refused with the broker's own words when they are wrong."""
        raise NotImplementedError

    def login_url(self, k, state):
        return None

    def exchange(self, k, q):
        """Daily brokers: the values that came back on the redirect address -> session."""
        raise NotImplementedError

    def wire(self, symbols):
        """Our symbol -> the broker's name for it. Default: NSE's own token."""
        d = nse_list()
        return {**{s: t for s, t in NSE_INDEX_TOKENS.items()}, **{s: d[s][0] for s in symbols if s in d}}

    def key(self, sym, v):
        """The name `parse` gives back for this symbol (some brokers number indices and stocks separately)."""
        return v

    # ws brokers
    def ws(self, k, s):
        raise NotImplementedError

    def on_open(self, ws, k, s, w):
        self.subscribe(ws, w)
        return True           # True: subscribed, live

    def subscribe(self, ws, w):
        raise NotImplementedError

    def parse(self, msg):
        """One message -> [(wire name, tick)]"""
        return []

    # rest brokers
    def sweep(self, k, s, w, memo):
        """One round over all symbols: yields a list of (symbol, tick) after each request."""
        raise NotImplementedError

    def history(self, k, s, name, tf, start, end):
        """Past candles of one symbol (the broker's name for it, from `wire`) between two epoch seconds:
        [[epoch, open, high, low, close, volume], ...]. Brokers without a history download leave this out."""
        raise NotImplementedError

    def history_budget(self):
        """(requests per minute, requests per day) that history downloads may use, leaving room for live prices."""
        return (0, 0)

    history_span = {}         # candle size -> the most days one history request may cover
    history_tested = False    # True once `history` has run with a real account

    def deep_history(self):
        """True when the budget is big enough to download past days (hourly and 5-minute), not only today's morning."""
        return self.history_budget()[1] >= 20000

    # rest brokers that can also stream (a live connection for some or all symbols, next to the polling)
    stream = False            # True: stream_* below are written
    stream_tested = False     # True once the stream has run with a real account
    stream_also_poll = False  # True: the stream carries only the price, so polling keeps going for the rest of each quote
    stream_ping = None        # (seconds, message) to keep the stream connection open

    def stream_limit(self):
        """How many symbols the stream may carry on this account."""
        return 0

    def stream_names(self, symbols):
        """Our symbol -> the stream's name for it (default: the same names as polling)."""
        return self.wire(symbols)

    def stream_ws(self, k, s):
        """(wss address, headers) of the stream."""
        raise NotImplementedError

    def stream_open(self, ws, k, s, names):
        """Called when the stream connection opens. True: subscribed. False: wait for `stream_hello`."""
        self.stream_subscribe(ws, names)
        return True

    def stream_hello(self, msg, ws):
        """True when `msg` is the stream's yes to the login (raises Refused on a no)."""
        return True

    def stream_subscribe(self, ws, names):
        raise NotImplementedError

    def stream_parse(self, msg, ws):
        """One stream message -> [(stream name, tick)]. May answer on `ws` (some streams want acknowledgements)."""
        return []

    def card(self):
        """What the page shows about this broker (no keys here, ever)."""
        return {"id": self.id, "name": self.name, "site": self.site, "docs": self.docs, "color": self.color, "cost": self.cost, "free": self.free,
                "speed": self.speed, "daily": self.daily, "tested": self.tested, "ready": list(self.ready), "fields": list(self.fields),
                "steps": [list(x) for x in self.steps], "redirect": self.redirect() if self.daily else None,
                "sends_redirect": self.sends_redirect, "own_page": self.own_page,
                "streams": self.kind == "ws" or self.stream, "stream_tested": self.tested and self.kind == "ws" or self.stream_tested,
                "history": list(self.history_tfs), "history_tested": self.history_tested, "proof": self.proof}


def a(url, text=None):
    return f'<a href="{url}" target="_blank" rel="noopener">{text or urllib.parse.urlparse(url).netloc}</a>'


TEST = ("Paste and test", "Paste the values in the boxes below and press <b>Test &amp; save</b>. Market Lab logs in once to check them; only if that works are they saved.")


def DAILY(b):
    return ("Paste, save, log in", f"Paste the two values below and press <b>Save &amp; log in</b>. {b}'s own login page opens; log in there. You come back to Market Lab and the prices start. "
            f"{b} asks for this login <b>once every day</b>: just press the blue <b>Log in</b> button at the top.")


def REDIRECT(b):
    return f'<code class="copy">http://127.0.0.1:{HOME_PORT}/broker/{b}/callback</code>'


# ------------------------------------------------------------------------------------------------ Angel One
def _smart_packet(b, off=0):
    """Angel One and mStock: the same little-endian packet, prices in paise."""
    if len(b) < off + 51:
        return None
    tok = b[off + 2:off + 27].split(b"\x00", 1)[0].decode("ascii", "ignore")
    t_ms, ltp = struct.unpack_from("<qq", b, off + 35)
    k = {"ltp": ltp / 100, "t": t_ms / 1000}
    if b[off] >= 2 and len(b) >= off + 123:
        o, h, l, c = struct.unpack_from("<qqqq", b, off + 91)
        k.update(vol=struct.unpack_from("<q", b, off + 67)[0], open=o / 100, high=h / 100, low=l / 100, prev=c / 100)
    return tok, k


class Angel(Broker):
    id, name, color = "angel", "Angel One", "#f97316"
    site, docs = "https://smartapi.angelone.in/", "https://smartapi.angelone.in/docs"
    cost, free, speed = "Free", True, "Every tick, live"
    tested = True
    proof = "The live stream ran on a real account in Market Lab, which this app is built on; not yet in Panchasutra."
    ready = ("Your Angel One client code", "Your 4-digit MPIN", "Your phone, for one OTP")
    fields = (field("api_key", "API key", "From My Apps on smartapi.angelone.in"), field("client_code", "Client code", "Your Angel One login ID", False),
              field("mpin", "MPIN", "The 4-digit PIN you log in with"), field("totp_secret", "TOTP secret", "The text key under the QR code, not the 6-digit code"))
    steps = (
        ("Open SmartAPI", f"Go to {a('https://smartapi.angelone.in/')} and log in with your Angel One client code. The first time it asks you to sign up once."),
        ("Create an app", "Open <b>My Apps</b> → <b>Create an App</b>. Choose <b>Market Feeds API</b>, type any name, put <code class=\"copy\">https://127.0.0.1</code> as the redirect URL and save."),
        ("Copy the API key", "The new app shows an <b>API key</b>. Copy it: it goes in the first box below."),
        ("Switch on TOTP", f"Open {a('https://smartapi.angelone.in/enable-totp', 'smartapi.angelone.in/enable-totp')}, enter client code, MPIN and the OTP. Copy the <b>text key shown under the QR code</b>: that is your TOTP secret."),
        TEST)
    ping = (25, "ping")

    def login(self, k):
        from ps import clock
        if clock.sim_ws():                       # the CPU harness's stand-in (test runs only): no login needed
            return {"jwt": "sim", "feed": "sim"}
        h = {"X-UserType": "USER", "X-SourceID": "WEB", "X-ClientLocalIP": "127.0.0.1", "X-ClientPublicIP": "127.0.0.1",
             "X-MACAddress": "00:00:00:00:00:00", "X-PrivateKey": k["api_key"]}
        r = call(self.name, "https://apiconnect.angelone.in/rest/auth/angelbroking/user/v1/loginByPassword", h,
                 body={"clientcode": k["client_code"], "password": k["mpin"], "totp": totp(k["totp_secret"])})
        d = r.get("data") or {}
        if not r.get("status") or not d.get("feedToken"):
            raise Refused(f"Angel One refused the login: {r.get('message') or 'unknown reason'} {r.get('errorcode') or ''}".strip())
        return {"jwt": d["jwtToken"], "feed": d["feedToken"]}

    def wire(self, symbols):
        d = nse_list()
        ix = {"NIFTY": "99926000", "BANKNIFTY": "99926009", "FINNIFTY": "99926037", "MIDCPNIFTY": "99926074", "SENSEX": "99919000"}
        return {**ix, **{s: d[s][0] for s in symbols if s in d}}

    def ws(self, k, s):
        from ps import clock
        if clock.sim_ws():
            return clock.sim_ws(), []
        return "wss://smartapisocket.angelone.in/smart-stream", [f"Authorization: Bearer {s['jwt']}", f"x-api-key: {k['api_key']}",
                                                                 f"x-client-code: {k['client_code']}", f"x-feed-token: {s['feed']}"]

    def subscribe(self, ws, w):
        bse = [t for s, t in w.items() if s == "SENSEX"]
        lst = [{"exchangeType": 1, "tokens": [t for s, t in w.items() if s != "SENSEX"]}] + ([{"exchangeType": 3, "tokens": bse}] if bse else [])
        ws.send(json.dumps({"correlationID": "marketlab01", "action": 1, "params": {"mode": 2, "tokenList": lst}}))

    def parse(self, msg):
        p = None if isinstance(msg, str) else _smart_packet(msg)
        return [p] if p else []

    # ---- history: SmartAPI getCandleData (https://smartapi.angelone.in/docs/Historical). Up to 30 days of
    # 1-minute, 100 of 5-minute, 400 of hourly and 2,000 of daily candles a request; 3 requests a second.
    history_tfs = ("1m", "5m", "60m", "1d")
    history_span = {"1m": 30, "5m": 100, "60m": 400, "1d": 2000}
    history_tested = False
    TF = {"1m": "ONE_MINUTE", "5m": "FIVE_MINUTE", "60m": "ONE_HOUR", "1d": "ONE_DAY"}

    def history(self, k, s, name, tf, start, end):
        h = {"X-UserType": "USER", "X-SourceID": "WEB", "X-ClientLocalIP": "127.0.0.1", "X-ClientPublicIP": "127.0.0.1",
             "X-MACAddress": "00:00:00:00:00:00", "X-PrivateKey": k["api_key"], "Authorization": "Bearer " + s["jwt"]}
        r = call(self.name, "https://apiconnect.angelone.in/rest/secure/angelbroking/historical/v1/getCandleData", h,
                 body={"exchange": "BSE" if str(name) == "99919000" else "NSE", "symboltoken": str(name), "interval": self.TF[tf],
                       "fromdate": ist_text(start), "todate": ist_text(end)})
        if not r.get("status"):
            hist_fail(self.name, r.get("message") or r.get("errorcode"))
        return candles(r.get("data") or [])

    def history_budget(self):
        return (80, 30000)          # Angel allows 180 a minute and 5,000 an hour; prices come over the stream


# ------------------------------------------------------------------------------------------------ Zerodha
class Zerodha(Broker):
    id, name, color = "zerodha", "Zerodha", "#e5484d"
    site, docs = "https://developers.kite.trade/", "https://kite.trade/docs/connect/v3/"
    cost, free, speed = "₹500 a month (Kite Connect plan; the free Personal plan has no market data)", False, "Every tick, live"
    daily = True
    ready = ("Your Zerodha client ID", "A Kite Connect subscription (₹500 a month)", "Your Kite password and app code, for the daily login")
    fields = (field("api_key", "API key", "From My Apps on developers.kite.trade"), field("api_secret", "API secret", "Press Show API secret on the same page"))
    steps = (
        ("Make a developer account", f"Go to {a('https://developers.kite.trade/signup', 'developers.kite.trade/signup')} and sign up. This is separate from your Zerodha trading login."),
        ("Choose the right plan", "Take the paid <b>Connect</b> plan (₹500 a month). The free <b>Personal</b> plan does not include live prices, so it will not work here. Zerodha gives the fee back as credits to people who trade actively."),
        ("Create an app", f"Press <b>Create new app</b>. Type any name and your Zerodha client ID. As <b>Redirect URL</b> paste exactly: {REDIRECT('zerodha')}"),
        ("Copy the two keys", "Open the app and copy the <b>API key</b> and the <b>API secret</b>."),
        DAILY("Zerodha"))

    def login_url(self, k, state):
        return "https://kite.zerodha.com/connect/login?v=3&api_key=" + qs(k["api_key"])

    def exchange(self, k, q):
        rt = q.get("request_token")
        if not rt:
            raise Refused("Zerodha did not send a login token back. Press Log in and try once more.")
        r = call(self.name, "https://api.kite.trade/session/token", {"X-Kite-Version": "3"},
                 form={"api_key": k["api_key"], "request_token": rt, "checksum": sha(k["api_key"], rt, k["api_secret"])})
        return {"token": r["data"]["access_token"]}

    def wire(self, symbols):
        d = nse_list()
        ix = {"NIFTY": 256265, "BANKNIFTY": 260105, "FINNIFTY": 257801, "MIDCPNIFTY": 288009, "SENSEX": 265}
        return {**ix, **{s: int(d[s][0]) * 256 + 1 for s in symbols if s in d}}

    def ws(self, k, s):
        return f"wss://ws.kite.trade?api_key={qs(k['api_key'])}&access_token={qs(s['token'])}", []

    def subscribe(self, ws, w):
        for part in chunks(w.values(), 500):
            ws.send(json.dumps({"a": "subscribe", "v": part}))
            ws.send(json.dumps({"a": "mode", "v": ["quote", part]}))

    def parse(self, msg):
        if isinstance(msg, str) or len(msg) < 4:
            return []                            # order messages are text; one byte is a heartbeat
        out, off = [], 2
        for _ in range(struct.unpack_from(">H", msg, 0)[0]):
            if off + 2 > len(msg):
                break
            n = struct.unpack_from(">H", msg, off)[0]
            p = msg[off + 2:off + 2 + n]
            off += 2 + n
            if len(p) < 8:
                continue
            v = struct.unpack(f">{len(p) // 4}i", p[:len(p) // 4 * 4])
            k = {"ltp": v[1] / 100}
            if len(p) in (28, 32):               # an index
                k.update(high=v[2] / 100, low=v[3] / 100, open=v[4] / 100, prev=v[5] / 100)
            elif len(p) >= 44:
                k.update(vol=v[4], open=v[7] / 100, high=v[8] / 100, low=v[9] / 100, prev=v[10] / 100)
            out.append((v[0], k))
        return out


    # ---- history: Kite Connect historical candles (https://kite.trade/docs/connect/v3/historical/), part of
    # the paid Kite Connect plan. Up to 60 days of minute, 100 of 5-minute, 400 of hourly, 2,000 of daily candles.
    history_tfs = ("1m", "5m", "60m", "1d")
    history_span = {"1m": 60, "5m": 100, "60m": 400, "1d": 2000}
    TF = {"1m": "minute", "5m": "5minute", "60m": "60minute", "1d": "day"}

    def history(self, k, s, name, tf, start, end):
        f = "%Y-%m-%d %H:%M:%S"
        r = call(self.name, f"https://api.kite.trade/instruments/historical/{name}/{self.TF[tf]}?from={qs(ist_text(start, f))}&to={qs(ist_text(end, f))}",
                 {"X-Kite-Version": "3", "Authorization": f"token {k['api_key']}:{s['token']}"})
        if r.get("status") != "success":
            hist_fail(self.name, r.get("message"))
        return candles((r.get("data") or {}).get("candles"))

    def history_budget(self):
        return (120, 30000)         # Kite allows 3 history requests a second


# ------------------------------------------------------------------------------------------------ Upstox
class Upstox(Broker):
    id, name, color = "upstox", "Upstox", "#7c3aed"
    site, docs = "https://account.upstox.com/developer/apps", "https://upstox.com/developer/api-documentation/analytics-token"
    cost, free, speed = "Free", True, "About every 2 seconds"
    kind = "rest"
    ready = ("Your Upstox login",)
    fields = (field("token", "Analytics Token", "From the Analytics tab of Developer Apps"),)
    steps = (
        ("Open Developer Apps", f"Go to {a('https://account.upstox.com/developer/apps', 'account.upstox.com/developer/apps')} and log in to Upstox."),
        ("Open the Analytics tab", "At the top of that page choose <b>Analytics</b>. You do not need to create an app."),
        ("Generate the token", "Press <b>Generate Token</b> and confirm. This token is <b>read-only</b>: it can see prices but can never place an order. It is free and works for <b>one year</b>."),
        ("Copy it", "Copy the whole token. It is long, so use the copy button."),
        TEST)
    IX = {"NIFTY": "NSE_INDEX|Nifty 50", "BANKNIFTY": "NSE_INDEX|Nifty Bank", "FINNIFTY": "NSE_INDEX|Nifty Fin Service",
          "MIDCPNIFTY": "NSE_INDEX|NIFTY MID SELECT", "SENSEX": "BSE_INDEX|SENSEX"}

    def _get(self, s, path, keys, extra=""):
        u = f"https://api.upstox.com/v3/market-quote/{path}?instrument_key={qs(','.join(keys))}{extra}"
        r = call(self.name, u, {"Authorization": "Bearer " + s["token"]})
        return {v.get("instrument_token"): v for v in (r.get("data") or {}).values() if isinstance(v, dict)}

    def login(self, k):
        if not self._get({"token": k["token"]}, "ltp", [self.IX["NIFTY"]]):
            raise Refused("Upstox accepted the token but sent no price. Generate a fresh Analytics Token and try again.")
        return {"token": k["token"]}

    def wire(self, symbols):
        d = nse_list()
        return {**self.IX, **{s: "NSE_EQ|" + d[s][1] for s in symbols if s in d and d[s][1]}}

    def sweep(self, k, s, w, memo):
        back = {v: x for x, v in w.items()}
        full = time.time() - memo.get("full", 0) > 1800       # previous close: every half hour is plenty
        parts = chunks(w.values(), 400)
        self.every = max(2.0, len(parts) * 1.0)               # limit: 2,000 requests in 30 minutes
        for part in parts:
            got = self._get(s, "quotes", part) if full else self._get(s, "ohlc", part, "&interval=1d")
            out = []
            for key, v in got.items():
                o = (v.get("ohlc") if full else v.get("live_ohlc")) or {}
                t = {"ltp": num(v.get("last_price")), "open": num(o.get("open")), "high": num(o.get("high")), "low": num(o.get("low")),
                     "vol": num(v.get("volume") or o.get("volume"))}
                if full:
                    t["prev"] = num(v.get("prev_close_price"))
                if key in back:
                    out.append((back[key], t))
            yield out
        if full:
            memo["full"] = time.time()

    # ---- the live stream: Market Data Feed V3 (https://upstox.com/developer/api-documentation/v3/get-market-data-feed).
    # Messages are protocol buffers (MarketDataFeedV3.proto); `pb` reads them without the protobuf library.
    # "full" mode carries up to 2,000 instruments a connection, enough for every stock this app follows.
    stream = True

    def stream_limit(self):
        return 2000

    def stream_ws(self, k, s):
        r = call(self.name, "https://api.upstox.com/v3/feed/market-data-feed/authorize", {"Authorization": "Bearer " + s["token"]})
        url = ((r.get("data") or {}).get("authorized_redirect_uri") or (r.get("data") or {}).get("authorizedRedirectUri") or "")
        host = urllib.parse.urlparse(url).hostname or ""
        if not url.startswith("wss://") or not (host == "upstox.com" or host.endswith(".upstox.com")):
            raise Refused("Upstox did not give a live stream address of its own. Prices keep coming by polling.")
        return url, []

    def stream_subscribe(self, ws, names):
        for part in chunks(list(names.values()), 500):
            msg = {"guid": hashlib.md5(",".join(part).encode()).hexdigest()[:20], "method": "sub",
                   "data": {"mode": "full", "instrumentKeys": part}}
            ws.send(json.dumps(msg).encode(), 0x2)

    @staticmethod
    def _ltpc(b):
        f = pb(b)
        return {"ltp": (f.get(1) or [0.0])[0], "prev": (f.get(4) or [0.0])[0]}

    def stream_parse(self, msg, ws):
        if isinstance(msg, str):
            return []
        out = []
        for entry in pb(msg).get(2, []):                   # FeedResponse.feeds: map<string, Feed>
            e = pb(entry)
            if not e.get(1) or not e.get(2):
                continue
            key = e[1][0].decode("utf-8", "replace")
            feed = pb(e[2][0])
            t = {}
            if feed.get(1):                                # Feed.ltpc
                t.update(self._ltpc(feed[1][0]))
            if feed.get(2):                                # Feed.fullFeed
                ff = pb(feed[2][0])
                inner, is_index = (ff[1][0], False) if ff.get(1) else ((ff[2][0], True) if ff.get(2) else (None, False))
                if inner is not None:
                    m = pb(inner)
                    if m.get(1):
                        t.update(self._ltpc(m[1][0]))
                    ohlc_at = 2 if is_index else 4         # IndexFullFeed.marketOHLC = 2, MarketFullFeed.marketOHLC = 4
                    if m.get(ohlc_at):
                        for c in pb(m[ohlc_at][0]).get(1, []):
                            o = pb(c)
                            if (o.get(1) or [b""])[0] == b"1d":
                                t.update(open=(o.get(2) or [0.0])[0], high=(o.get(3) or [0.0])[0], low=(o.get(4) or [0.0])[0])
                                if not is_index and o.get(6):
                                    t["vol"] = float(o[6][0])
                    if not is_index and m.get(6):          # MarketFullFeed.vtt: volume traded today
                        t["vol"] = float(m[6][0])
            t = {x: round(float(v), 4) for x, v in t.items() if v}
            if t:
                out.append((key, t))
        return out


    # ---- history: V3 historical candles (https://upstox.com/developer/api-documentation/v3/get-historical-candle-data).
    # Today's candles come from the intraday address. Up to a month a request for minute candles, a quarter for hourly.
    history_tfs = ("1m", "5m", "60m", "1d")
    history_span = {"1m": 28, "5m": 28, "60m": 88, "1d": 3600}
    TF = {"1m": ("minutes", 1), "5m": ("minutes", 5), "60m": ("hours", 1), "1d": ("days", 1)}

    def history(self, k, s, name, tf, start, end):
        unit, n = self.TF[tf]
        h = {"Authorization": "Bearer " + s["token"]}
        today = ist_text(time.time(), "%Y-%m-%d")
        rows = []
        if ist_text(end, "%Y-%m-%d") >= today and tf != "1d":
            r = call(self.name, f"https://api.upstox.com/v3/historical-candle/intraday/{qs(name, safe='')}/{unit}/{n}", h)
            if r.get("status") != "success":
                hist_fail(self.name, r.get("errors") or r.get("message"))
            rows += (r.get("data") or {}).get("candles") or []
        last = min(ist_text(end, "%Y-%m-%d"), ist_text(time.time() - 86400, "%Y-%m-%d")) if tf != "1d" else ist_text(end, "%Y-%m-%d")
        first = ist_text(start, "%Y-%m-%d")
        if first <= last:
            r = call(self.name, f"https://api.upstox.com/v3/historical-candle/{qs(name, safe='')}/{unit}/{n}/{last}/{first}", h)
            if r.get("status") != "success":
                hist_fail(self.name, r.get("errors") or r.get("message"))
            rows += (r.get("data") or {}).get("candles") or []
        return [c for c in candles(rows) if start <= c[0] <= end]

    def history_budget(self):
        return (50, 20000)          # Upstox allows 500 a minute and 2,000 in 30 minutes, shared with prices


# ------------------------------------------------------------------------------------------------ Dhan
class Dhan(Broker):
    id, name, color = "dhan", "Dhan", "#14b8a6"
    site, docs = "https://web.dhan.co/", "https://docs.dhanhq.co/api/v2/live-market-feed"
    cost, free, speed = "₹499 a month (Data APIs plan; the trading API alone has no prices)", False, "Every tick, live"
    ready = ("Your Dhan client ID", "Your Dhan PIN", "The Data APIs subscription (₹499 a month)")
    fields = (field("client_id", "Client ID", "The number in your Dhan profile", False), field("pin", "PIN", "The PIN you log in to Dhan with"),
              field("totp_secret", "TOTP secret", "The text code shown while setting up TOTP"))
    steps = (
        ("Open Dhan on the web", f"Log in at {a('https://web.dhan.co/')}. Click your <b>Profile</b> and open <b>Trading &amp; Data APIs</b>."),
        ("Subscribe to Data APIs", "On that page switch on the <b>Data APIs</b> plan (₹499 a month). Without it Dhan logs you in but sends no prices."),
        ("Set up TOTP", "Press <b>Setup TOTP</b> and confirm with the OTP. Dhan shows a QR code and a <b>text code</b>. Copy the text code: that is your TOTP secret."),
        ("Finish TOTP", "Add the same code to an authenticator app (Google Authenticator works) and type the first 6 digits back in Dhan to confirm."),
        TEST)

    def login(self, k):
        r = call(self.name, "https://auth.dhan.co/app/generateAccessToken?" + urllib.parse.urlencode(
            {"dhanClientId": k["client_id"], "pin": k["pin"], "totp": totp(k["totp_secret"])}), text="")
        if not r.get("accessToken"):
            raise Refused("Dhan refused the login: " + (_message(json.dumps(r)) or "check the client ID, PIN and TOTP secret"))
        return {"token": r["accessToken"]}

    def wire(self, symbols):
        d = nse_list()
        return {"NIFTY": 13, "BANKNIFTY": 25, "FINNIFTY": 27, "MIDCPNIFTY": 442, "SENSEX": 51, **{s: int(d[s][0]) for s in symbols if s in d}}

    def key(self, sym, v):
        return (0 if sym in INDICES else 1, v)       # an index and a stock may share a number: the segment tells them apart

    def ws(self, k, s):
        return f"wss://api-feed.dhan.co?version=2&token={qs(s['token'])}&clientId={qs(k['client_id'])}&authType=2", []

    def subscribe(self, ws, w):
        lst = [{"ExchangeSegment": "IDX_I" if s in INDICES else "NSE_EQ", "SecurityId": str(v)} for s, v in w.items()]
        for part in chunks(lst, 100):
            ws.send(json.dumps({"RequestCode": 17, "InstrumentCount": len(part), "InstrumentList": part}))

    def parse(self, msg):
        if isinstance(msg, str):
            return []
        out, off = [], 0
        while off + 8 <= len(msg):
            code, n, seg, sid = struct.unpack_from("<BhBi", msg, off)
            p = msg[off:off + n] if n >= 8 else msg[off:]
            off += n if n >= 8 else len(msg)
            if code == 50:
                why = struct.unpack_from("<h", p, 8)[0] if len(p) >= 10 else 0
                if why == 806:
                    raise NoData("Dhan says the Data APIs plan is not active on this account. Switch it on under Profile > Trading & Data APIs.")
                raise Refused(f"Dhan closed the connection (code {why}).")
            if code == 6 and len(p) >= 12:
                out.append(((seg, sid), {"prev": round(struct.unpack_from("<f", p, 8)[0], 2)}))
            elif code == 2 and len(p) >= 12:
                out.append(((seg, sid), {"ltp": round(struct.unpack_from("<f", p, 8)[0], 2)}))
            elif code == 4 and len(p) >= 50:
                ltp, vol = struct.unpack_from("<f", p, 8)[0], struct.unpack_from("<i", p, 22)[0]
                o, _, h, l = struct.unpack_from("<ffff", p, 34)
                out.append(((seg, sid), {"ltp": round(ltp, 2), "vol": vol, "open": round(o, 2), "high": round(h, 2), "low": round(l, 2)}))
        return out


    # ---- history: Dhan charts (https://dhanhq.co/docs/v2/historical-data/), part of Dhan's paid Data API plan.
    # Intraday candles up to 90 days a request, five years back; daily candles since listing.
    history_tfs = ("1m", "5m", "60m", "1d")
    history_span = {"1m": 88, "5m": 88, "60m": 88, "1d": 3600}
    TF = {"1m": "1", "5m": "5", "60m": "60"}
    IDX = {13, 25, 27, 442, 51}

    def history(self, k, s, name, tf, start, end):
        idx = int(name) in self.IDX
        body = {"securityId": str(name), "exchangeSegment": "IDX_I" if idx else "NSE_EQ", "instrument": "INDEX" if idx else "EQUITY",
                "expiryCode": 0, "oi": False}
        if tf == "1d":
            url = "https://api.dhan.co/v2/charts/historical"
            body.update(fromDate=ist_text(start, "%Y-%m-%d"), toDate=ist_text(end + 86400, "%Y-%m-%d"))
        else:
            url = "https://api.dhan.co/v2/charts/intraday"
            body.update(interval=self.TF[tf], fromDate=ist_text(start, "%Y-%m-%d %H:%M:%S"), toDate=ist_text(end, "%Y-%m-%d %H:%M:%S"))
        r = call(self.name, url, {"access-token": s["token"]}, body=body)
        if not isinstance(r, dict) or "timestamp" not in r:
            hist_fail(self.name, (r or {}).get("errorMessage") if isinstance(r, dict) else r)
        cols = [r.get(x) or [] for x in ("timestamp", "open", "high", "low", "close", "volume")]
        return [c for c in candles(list(zip(*cols))) if start - 86400 <= c[0] <= end]

    def history_budget(self):
        return (150, 50000)         # Dhan's Data APIs allow 5 a second and 1,00,000 a day


# ------------------------------------------------------------------------------------------------ Groww
class Groww(Broker):
    id, name, color = "groww", "Groww", "#10b981"
    site, docs = "https://groww.in/trade-api", "https://groww.in/trade-api/docs"
    cost, free, speed = "₹499 a month + tax", False, "About every 3 to 5 seconds"
    kind = "rest"
    ready = ("Your Groww login", "A Groww Trading API subscription (₹499 a month + tax)")
    fields = (field("api_key", "TOTP token", "From Generate TOTP token on Groww's API keys page"), field("totp_secret", "TOTP secret", "Shown with the token, next to the QR code"))
    steps = (
        ("Subscribe to the API", f"Open {a('https://groww.in/trade-api', 'groww.in/trade-api')}, log in and take the Trading API subscription (₹499 a month + tax)."),
        ("Open the API keys page", f"Go to {a('https://groww.in/trade-api/api-keys', 'groww.in/trade-api/api-keys')}. In the app you reach it through Profile → Settings → <b>Trading APIs</b>."),
        ("Generate a TOTP token", "Press the small arrow beside <b>Generate API key</b> and choose <b>Generate TOTP token</b>. Type any name and press Continue."),
        ("Copy both values", "Copy the <b>TOTP token</b> and the <b>Secret</b>. With this pair Market Lab can log in by itself every day."),
        TEST)

    def login(self, k):
        r = call(self.name, "https://api.groww.in/v1/token/api/access", {"Authorization": "Bearer " + k["api_key"], "X-API-VERSION": "1.0"},
                 body={"key_type": "totp", "totp": totp(k["totp_secret"])})
        t = r.get("token") or (r.get("payload") or {}).get("token")
        if not t:
            raise Refused("Groww refused the login: " + (_message(json.dumps(r)) or "check the TOTP token and secret"))
        return {"token": t}

    def wire(self, symbols):
        d = nse_list()
        ix = {"NIFTY": "NSE_NIFTY", "BANKNIFTY": "NSE_BANKNIFTY", "FINNIFTY": "NSE_FINNIFTY", "MIDCPNIFTY": "NSE_NIFTYMIDSELECT", "SENSEX": "BSE_SENSEX"}
        return {**ix, **{s: "NSE_" + s for s in symbols if s in d}}

    def _get(self, s, what, keys, bad):
        for _ in range(6):                        # one unknown symbol spoils a whole request: drop it and ask again
            keys = [x for x in keys if x not in bad]
            if not keys:
                return {}
            try:
                r = call(self.name, f"https://api.groww.in/v1/live-data/{what}?segment=CASH&exchange_symbols={qs(','.join(keys))}",
                         {"Authorization": "Bearer " + s["token"], "X-API-VERSION": "1.0"})
                return r.get("payload") or {}
            except Refused as e:
                m = re.search(r"[Ii]nvalid trading symbol:?\s*([\w&-]+)", str(e))
                hit = [x for x in keys if m and (x == m.group(1) or x.split("_", 1)[1] == m.group(1))]
                if not hit:
                    raise
                bad.update(hit)
                time.sleep(self.gap)
        return {}

    @staticmethod
    def _ohlc(v):
        if isinstance(v, dict):
            return {k: num(x) for k, x in v.items()}
        return {k: num(x) for k, x in re.findall(r"(open|high|low|close)\"?\s*:\s*\"?([\d.]+)", str(v))}

    def sweep(self, k, s, w, memo):
        back, bad = {v: x for x, v in w.items()}, memo.setdefault("bad", set())
        full = time.time() - memo.get("full", 0) > 120        # open / high / low / previous close: every 2 minutes
        for part in chunks(w.values(), 50):
            o = {key: self._ohlc(v) for key, v in self._get(s, "ohlc", part, bad).items()} if full else {}
            if full:
                time.sleep(self.gap)
            out = []
            for key, v in self._get(s, "ltp", part, bad).items():
                x = o.get(key) or {}
                if key in back:
                    out.append((back[key], {"ltp": num(v), "open": x.get("open"), "high": x.get("high"), "low": x.get("low"), "prev": x.get("close")}))
            yield out
        if full:
            memo["full"] = time.time()


    # ---- history: Groww historical candles (https://groww.in/trade-api/docs/python-sdk/historical-data).
    # Up to 30 days a request for 1 and 5-minute candles, 180 days for hourly and daily; data from 2020.
    history_tfs = ("1m", "5m", "60m", "1d")
    history_span = {"1m": 29, "5m": 29, "60m": 179, "1d": 179}
    TF = {"1m": "1minute", "5m": "5minute", "60m": "1hour", "1d": "1day"}

    def history(self, k, s, name, tf, start, end):
        f = "%Y-%m-%d %H:%M:%S"
        q = urllib.parse.urlencode({"exchange": name.split("_", 1)[0], "segment": "CASH", "groww_symbol": name.replace("_", "-", 1),
                                    "start_time": ist_text(start, f), "end_time": ist_text(end, f), "candle_interval": self.TF[tf]})
        r = call(self.name, "https://api.groww.in/v1/historical/candles?" + q, {"Authorization": "Bearer " + s["token"], "X-API-VERSION": "1.0"})
        if str(r.get("status", "")).upper() not in ("SUCCESS", ""):
            hist_fail(self.name, (r.get("error") or {}).get("message") if isinstance(r.get("error"), dict) else r.get("error"))
        return candles((r.get("payload") or {}).get("candles"))

    def history_budget(self):
        return (100, 20000)


# ------------------------------------------------------------------------------------------------ FYERS
class Fyers(Broker):
    id, name, color = "fyers", "FYERS", "#2563eb"
    tested = stream_tested = history_tested = True
    proof = "Login, the live stream and past candles have run on a real account in Panchasutra (free plan, December 2026)."
    site, docs = "https://myapi.fyers.in/dashboard", "https://fyers.in/api-docs/v3/"
    cost, free, speed = "Free (Prime is faster)", True, "About once a minute on the free plan, every second or two on Prime"
    kind, daily = "rest", True
    sends_redirect, code_name = True, "auth_code"
    own_page = "https://trade.fyers.in/api-login/redirect-uri/index.html"
    ready = ("Your FYERS client ID", "Your FYERS PIN and TOTP, for the daily login")
    fields = (field("api_key", "App ID", "Looks like XXXXXXXXXX-100", False), field("api_secret", "App secret", "Shown once, when the app is created"))
    steps = (
        ("Open the API dashboard", f"Go to {a('https://myapi.fyers.in/dashboard', 'myapi.fyers.in/dashboard')} and log in to FYERS."),
        ("Create a non-trading app", "Press <b>Create non-trading app</b>. That is the data-only kind: it cannot place orders and needs no static IP."),
        ("Fill in the form", f"Type any name. As <b>Redirect URL</b> paste exactly: {REDIRECT('fyers')} Accept the terms and press <b>Create</b>. "
                             "Using an app you already have? Copy the Redirect URL saved in it into the redirect address box below: FYERS says <b>redirectUrl mismatch</b> when the two differ."),
        ("Copy the two keys", "Copy the <b>App ID</b> (it ends in <code>-100</code> or similar) and the <b>App Secret</b>."),
        DAILY("FYERS"))

    def login_url(self, k, state):
        return "https://api-t1.fyers.in/api/v3/generate-authcode?" + urllib.parse.urlencode(
            {"client_id": k["api_key"], "redirect_uri": self.redirect(k), "response_type": "code", "state": state})

    def exchange(self, k, q):
        code = q.get("auth_code") or q.get("code")
        if not code or code == "200":
            raise Refused("FYERS did not send a login code back. Press Log in and try once more.")
        r = call(self.name, "https://api-t1.fyers.in/api/v3/validate-authcode",
                 body={"grant_type": "authorization_code", "appIdHash": sha(k["api_key"], ":", k["api_secret"]), "code": code})
        if not r.get("access_token"):
            raise Refused("FYERS refused the login: " + (r.get("message") or "unknown reason"))
        return {"token": r["access_token"]}

    def wire(self, symbols):
        d = nse_list()
        ix = {"NIFTY": "NSE:NIFTY50-INDEX", "BANKNIFTY": "NSE:NIFTYBANK-INDEX", "FINNIFTY": "NSE:FINNIFTY-INDEX",
              "MIDCPNIFTY": "NSE:MIDCPNIFTY-INDEX", "SENSEX": "BSE:SENSEX-INDEX"}
        return {**ix, **{s: f"NSE:{s}-EQ" for s in symbols if s in d}}

    prime = None              # set by the first round: True on FYERS Prime, False on the free plan
    history_tfs = ("1m", "5m", "60m", "1d")
    history_span = {"1m": 100, "5m": 100, "60m": 100, "1d": 366}
    RES = {"1m": "1", "5m": "5", "60m": "60", "1d": "1D"}

    def history(self, k, s, name, tf, start, end):
        """FYERS history API (https://fyers.in/api-docs/v3/api/market-data/historical-data/): up to 100 days a
        request for minute candles and 366 for daily; the free plan keeps 1 year of intraday and 5 of daily."""
        q = urllib.parse.urlencode({"symbol": name, "resolution": self.RES[tf], "date_format": 0,
                                    "range_from": int(start), "range_to": int(end), "cont_flag": 1})
        r = call(self.name, "https://api-t1.fyers.in/data/history?" + q, {"Authorization": f"{k['api_key']}:{s['token']}", "version": "3"})
        if r.get("code") == -429:
            raise ValueError("FYERS asked to slow down (too many requests). Trying again in a moment.")
        if r.get("s") == "no_data":
            return []
        if r.get("s") != "ok":
            raise ValueError("FYERS history: " + (r.get("message") or "unknown error"))
        return r.get("candles") or []

    def history_budget(self):
        # Prime: 500 data requests a minute and 5,00,000 a day. Free: 50 a minute and 5,000 a day, shared with
        # live prices (about 10 a minute, see sweep), so history gets 25 a minute and 400 a day.
        return (300, 100000) if self.prime else (25, 400)

    def sweep(self, k, s, w, memo):
        back = {v: x for x, v in w.items()}
        h = {"Authorization": f"{k['api_key']}:{s['token']}"}

        def read(r):
            out = []
            for x in r.get("d") or []:
                v = x.get("v") or {}
                if x.get("n") in back and v.get("lp"):
                    out.append((back[x["n"]], {"ltp": num(v["lp"]), "open": num(v.get("open_price")), "high": num(v.get("high_price")),
                                               "low": num(v.get("low_price")), "prev": num(v.get("prev_close_price")), "vol": num(v.get("volume"))}))
            return out
        if memo.get("prime") is not False:        # Prime accounts may ask for 1,000 symbols at once: try it one time
            try:
                r = call(self.name, "https://api-t1.fyers.in/data/quotes", h, body={"symbols": list(w.values())[:1000]})
                got = read(r)
            except ValueError:
                got = []
            if len(got) > 50 or (got and memo.get("prime")):       # known to be Prime: a short list (the rest is streamed) has a short answer
                memo["prime"], self.gap, self.every, self.prime = True, 0.2, 1.5, True
                yield got
                return
            if memo.get("prime"):
                raise ValueError("FYERS did not answer. Trying again in a moment.")
            # Free plan: 50 symbols a request, and FYERS allows 50 data requests a minute and 5,000 a day in all.
            # One round about every 66 seconds (10 requests a minute) keeps a full market day near 4,100 requests,
            # leaving room for the history downloads; while the market is closed, one round every 30 minutes.
            memo["prime"], self.gap, self.every, self.prime = False, 6.0, self.poll_every(len(w)), False
            self.closed_every = 1800
            time.sleep(6)
        if memo.get("prime") is False:
            self.every = self.poll_every(len(w))
        for part in chunks(w.values(), 50):
            r = call(self.name, "https://api-t1.fyers.in/data/quotes?symbols=" + qs(",".join(part)), h)
            if r.get("code") == -429 or (r.get("s") == "error" and SLOW.search(str(r.get("message") or ""))):
                raise ValueError("FYERS asked to slow down (too many requests). Trying again in a moment.")
            if r.get("s") == "error":
                raise Refused("FYERS refused: " + (r.get("message") or "unknown reason"))
            yield read(r)

    # ---- the live stream: FYERS "HSM" data socket. The message layout follows FYERS's own Python SDK
    # (fyers-apiv3 3.3.0, FyersWebsocket/data_ws.py, MIT licence, Copyright (c) 2019 FYERS; see docs/licenses/fyers-apiv3-LICENSE.txt). Free plan: 100 symbols;
    # Prime: 5,000. Symbols beyond the limit stay on the polling above.
    stream = True
    STREAM_URL = "wss://socket.fyers.in/hsm/v1-5/prod"
    STREAM_SOURCE = "PythonSDK-3.3.0"
    STREAM_INDEX = {"NIFTY": "if|nse_cm|Nifty 50", "BANKNIFTY": "if|nse_cm|Nifty Bank", "FINNIFTY": "if|nse_cm|Nifty Fin Service",
                    "MIDCPNIFTY": "if|nse_cm|NIFTY MID SELECT", "SENSEX": "if|bse_cm|SENSEX"}
    SF = ("ltp", "vol", "ltt", "eft", "bq", "aq", "bp", "ap", "ltq", "tbq", "tsq", "atp", "oi", "low", "high", "yh", "yl",
          "lc", "uc", "open", "prev")
    IF = ("ltp", "prev", "eft", "high", "low", "open")
    stream_ping = (10, bytes([0, 1, 11]))

    def stream_limit(self):
        from ps.feed.limits import stream_cap
        return stream_cap("fyers", "prime" if self.prime else "standard")     # 95% of the plan's cap: 95 or 4,750

    def poll_every(self, n):
        """Free plan: seconds between polling rounds of `n` symbols, stretched to keep the whole day inside the budget."""
        try:
            from ps.feed import budget as BG
            b = BG.for_broker("fyers")
            if b is not None:
                return float(b.poll_interval(n, (time.time() + 19800) % 86400))
        except Exception:
            pass
        return 66.0

    def stream_names(self, symbols):
        d = nse_list()
        return {**{x: v for x, v in self.STREAM_INDEX.items() if x in symbols or x in INDICES},
                **{x: f"sf|nse_cm|{d[x][0]}" for x in symbols if x in d}}

    def stream_ws(self, k, s):
        return self.STREAM_URL, []

    @staticmethod
    def _f(fid, value):
        return bytes([fid]) + struct.pack("!H", len(value)) + value

    def stream_auth(self, k, s):
        tok = f"{k['api_key']}:{s['token']}".encode()
        src = self.STREAM_SOURCE.encode()
        body = bytes([1, 4]) + self._f(1, tok) + self._f(2, b"P") + self._f(3, bytes([1])) + self._f(4, src)
        return struct.pack("!H", len(body)) + body          # = 18 + len(token) + len(source) - 2, as the SDK

    @staticmethod
    def stream_full_mode():
        return struct.pack(">H", 0) + bytes([12, 2]) + bytes([1]) + struct.pack(">H", 8) + struct.pack(">Q", 1 << 11) + \
            bytes([2]) + struct.pack(">H", 1) + bytes([70])

    def stream_sub_msg(self, topics, k=None, s=None):
        scrips = struct.pack(">H", len(topics)) + b"".join(bytes([len(t.encode())]) + t.encode() for t in topics)
        tok_len = len(f"{k['api_key']}:{s['token']}") if k and s else 0
        head = struct.pack(">H", 18 + len(scrips) + tok_len + len(self.STREAM_SOURCE)) + bytes([4, 2])
        return head + bytes([1]) + struct.pack(">H", len(scrips)) + scrips + bytes([2]) + struct.pack(">H", 1) + bytes([11])

    def stream_open(self, ws, k, s, names):
        self._st = {"ack": 0, "n": 0, "topics": {}, "vals": {}, "k": k, "s": s}
        ws.send(self.stream_auth(k, s), 0x2)
        ws.send(self.stream_full_mode(), 0x2)
        return False

    def stream_hello(self, msg, ws):
        msg = bytes(msg) if not isinstance(msg, str) else msg.encode()
        if len(msg) < 3:
            return False
        if msg[2] == 51:
            self._custom(msg)
        if msg[2] != 1:
            return False
        off = 5
        ln = struct.unpack("!H", msg[off:off + 2])[0]
        ok = msg[off + 2:off + 2 + ln].decode("utf-8", "replace") == "K"
        off += 2 + ln + 1
        try:
            ln = struct.unpack("!H", msg[off:off + 2])[0]
            self._st["ack"] = struct.unpack(">I", msg[off + 2:off + 6])[0]
        except (struct.error, AttributeError):
            pass
        if not ok:
            raise Refused("FYERS did not accept today's login for live prices. Log in to FYERS again.")
        return True

    def stream_subscribe(self, ws, names):
        st = getattr(self, "_st", {}) or {}
        for part in chunks(list(names.values()), 1500):
            ws.send(self.stream_sub_msg(part, st.get("k"), st.get("s")), 0x2)

    def _custom(self, msg):
        end, off, code, text = 2 + struct.unpack("!H", msg[0:2])[0], 4, 0, ""
        for _ in range(msg[3]):
            fid, ln = msg[off], struct.unpack("!H", msg[off + 1:off + 3])[0]
            v = msg[off + 3:off + 3 + ln]
            off += 3 + ln
            if fid == 1 and ln == 4:
                code = struct.unpack("!i", v)[0]
            elif fid == 2:
                text = v.decode("utf-8", "replace")
            if off >= end:
                break
        if code == 51001:
            raise Refused("FYERS says this account may stream fewer symbols than were asked for. " + text)
        if code:
            raise ValueError(f"FYERS live stream: {text or code}")

    def _tick(self, topic, v, mult, prec):
        div = (10 ** prec) * (mult or 1)
        names = self.IF if topic.startswith("if|") else self.SF
        get = {names[i]: x for i, x in enumerate(v) if i < len(names) and x is not None}
        k = {a: round(get[a] / div, 4) for a in ("ltp", "open", "high", "low", "prev") if get.get(a)}
        if "vol" in get:
            k["vol"] = float(get["vol"])
        return k

    def stream_parse(self, msg, ws):
        msg = bytes(msg) if not isinstance(msg, str) else msg.encode()
        if len(msg) < 3:
            return []
        kind = msg[2]
        if kind == 51:
            self._custom(msg)
            return []
        if kind == 4 and len(msg) > 7 and msg[7:8] != b"K":
            raise ValueError("FYERS did not accept the list of symbols for live prices.")
        if kind != 6 or len(msg) < 9:
            return []
        st = self._st
        if st["ack"] > 0:
            st["n"] += 1
            if st["n"] >= st["ack"]:
                st["n"] = 0
                try:
                    ws.send(struct.pack(">H", 9) + bytes([3, 1, 1]) + struct.pack(">H", 4) + msg[3:7], 0x2)
                except Exception:
                    pass
        count, off, out = struct.unpack("!H", msg[7:9])[0], 9, []
        for _ in range(count):
            t = msg[off]
            off += 1
            tid = struct.unpack("<H", msg[off:off + 2])[0]
            off += 2
            if t == 83:                     # snapshot: name, every field, multiplier, precision
                ln = msg[off]
                topic = msg[off + 1:off + 1 + ln].decode("utf-8", "replace")
                off += 1 + ln
                n = msg[off]
                off += 1
                vals = [None if x == -2147483648 else x for x in struct.unpack(f">{n}i", msg[off:off + 4 * n])]
                off += 4 * n + 2
                mult = struct.unpack(">H", msg[off:off + 2])[0]
                prec = msg[off + 2]
                off += 3
                for _ in range(3):
                    off += 1 + msg[off]
                st["topics"][tid] = [topic, vals, mult, prec]
            elif t == 85:                   # update: every field again, missing ones unchanged
                n = msg[off]
                off += 1
                new = struct.unpack(f">{n}i", msg[off:off + 4 * n])
                off += 4 * n
                if tid not in st["topics"]:
                    continue
                vals = st["topics"][tid][1]
                vals.extend([None] * (n - len(vals)))
                for i, x in enumerate(new):
                    if x != -2147483648:
                        vals[i] = x
            elif t == 76:                   # lite: the price only
                x = struct.unpack(">i", msg[off:off + 4])[0]
                off += 4
                if tid not in st["topics"] or x == -2147483648:
                    continue
                st["topics"][tid][1][0] = x
            else:
                break
            topic, vals, mult, prec = st["topics"][tid]
            out.append((topic, self._tick(topic, vals, mult, prec)))
        return out


# ------------------------------------------------------------------------------------------------ Kotak Neo
class Kotak(Broker):
    id, name, color = "kotak", "Kotak Neo", "#dc2626"
    site, docs = "https://neo.kotaksecurities.com/", "https://www.kotakneo.com/platform/kotak-neo-trade-api/"
    cost, free, speed = "Free", True, "About every 8 to 12 seconds"
    kind, gap = "rest", 0.3
    ready = ("Your registered mobile number", "Your client code (UCC)", "Your 6-digit MPIN")
    fields = (field("access_token", "API access token", "From Trade API > Create application"), field("mobile", "Mobile number", "10 digits, the one registered with Kotak", False),
              field("ucc", "Client code (UCC)", "In your Neo profile, for example AB123", False), field("mpin", "MPIN", "The 6-digit PIN of the Neo app"),
              field("totp_secret", "TOTP secret", "The text key behind the QR code"))
    steps = (
        ("Open Trade API", f"Log in at {a('https://neo.kotaksecurities.com/')} or open the Kotak Neo app. Go to <b>More</b> → <b>Trade API</b>."),
        ("Create an application", "Press <b>Create application</b>, type any name, and copy the <b>token</b> it shows (letters and numbers with dashes)."),
        ("Register TOTP", "On the same page press <b>TOTP Registration</b> and verify with mobile number, OTP and client code. When the QR code appears, also copy its <b>text key</b> (in most authenticator apps: “enter key manually”). Then confirm with the 6 digits."),
        ("Find your client code", "Open your <b>Profile</b> in Neo. The 5-character client code there is your UCC."),
        TEST)
    IX = {"NIFTY": "nse_cm|Nifty 50", "BANKNIFTY": "nse_cm|Nifty Bank", "FINNIFTY": "nse_cm|Nifty Fin Service", "SENSEX": "bse_cm|SENSEX"}

    def login(self, k):
        mob = re.sub(r"\D", "", k["mobile"])[-10:]
        h = {"Authorization": k["access_token"], "neo-fin-key": "neotradeapi"}
        r = call(self.name, "https://mis.kotaksecurities.com/login/1.0/tradeApiLogin", h, body={"mobileNumber": "+91" + mob, "ucc": k["ucc"].upper(), "totp": totp(k["totp_secret"])})
        d = r.get("data") or {}
        if d.get("status") != "success":
            raise Refused("Kotak Neo refused the login: " + (_message(json.dumps(r)) or "check the mobile number, client code and TOTP secret"))
        r = call(self.name, "https://mis.kotaksecurities.com/login/1.0/tradeApiValidate", {**h, "sid": d["sid"], "Auth": d["token"]}, body={"mpin": k["mpin"]})
        d = r.get("data") or {}
        if d.get("status") != "success":
            raise Refused("Kotak Neo refused the MPIN: " + (_message(json.dumps(r)) or "check it and try again"))
        base = d.get("baseUrl") or "https://cis.kotaksecurities.com"
        host = urllib.parse.urlparse(base).hostname or ""
        own = lambda h: any(h == d or h.endswith("." + d) for d in ("kotaksecurities.com", "kotakneo.com"))
        if not base.startswith("https://") or not own(host):
            raise Refused("Kotak Neo sent an address that is not its own. Nothing was sent there.")
        sess = {"base": base.rstrip("/")}
        feed = str(d.get("feedUrl") or d.get("feed_url") or d.get("wsUrl") or "")
        fh = urllib.parse.urlparse(feed.replace("https://", "wss://", 1)).hostname or ""
        if feed and own(fh):
            sess.update(feed=feed.replace("https://", "wss://", 1), sid=d.get("sid") or "", auth=d.get("token") or "", ucc=k["ucc"].upper())
        return sess

    def wire(self, symbols):
        d = nse_list()
        return {**self.IX, **{s: "nse_cm|" + d[s][0] for s in symbols if s in d}}

    # ---- the live stream (Kotak Neo's websocket guide): last price only ("subscribeScripsLite"), up to 3,000
    # stocks; the polling keeps going for the day's open, high, low and volume. Indices stay on polling.
    stream = True
    stream_also_poll = True

    def stream_limit(self):
        return 3000

    def stream_names(self, symbols):
        d = nse_list()
        return {x: "nse_cm|" + d[x][0] for x in symbols if x in d}

    def stream_ws(self, k, s):
        if not s.get("feed"):
            raise Refused("Kotak Neo did not give a live stream address with this login. Prices keep coming by polling.")
        return s["feed"], []

    def stream_open(self, ws, k, s, names):
        self._kt = {v.split("|")[1]: v for v in names.values()}
        ws.send(json.dumps({"user": s.get("ucc"), "auth": s.get("sid"), "token": s.get("auth"), "format": "native_batch",
                            "source": "NEOTRADEAPI", "sdk_version": 1.1, "sdk_date": time.strftime("%Y-%m-%d")}))
        return False

    def stream_hello(self, msg, ws):
        text = msg if isinstance(msg, str) else bytes(msg).decode("utf-8", "replace")
        if "1120" in text:
            raise Refused("Kotak Neo did not accept the login for live prices. Prices keep coming by polling.")
        return "1117" in text

    def stream_subscribe(self, ws, names):
        for part in chunks(list(names.values()), 200):
            ws.send(json.dumps({"event": "subscribeScripsLite", "inputtoken": ",".join(part)}))

    def stream_parse(self, msg, ws):
        if isinstance(msg, str):
            return []
        msg, off, out, kt = bytes(msg), 0, [], getattr(self, "_kt", {})
        while off + 6 <= len(msg):
            ln, code = struct.unpack_from("<HH", msg, off)
            if ln < 6 or off + ln > len(msg):
                break
            if code == 7208 and msg[off + 5] == 1 and ln >= 37:       # mini touch line
                tok = str(struct.unpack_from("<I", msg, off + 9)[0])
                ltp = struct.unpack_from("<I", msg, off + 21)[0] / 100.0
                if tok in kt and ltp:
                    out.append((kt[tok], {"ltp": round(ltp, 2)}))
            off += ln
        return out

    def sweep(self, k, s, w, memo):
        for part in chunks(w.items(), 25):
            back = {}
            for sym, key in part:
                back[key.lower()] = sym
            r = call(self.name, f"{s['base']}/script-details/1.0/quotes/neosymbol/{qs(','.join(v for _, v in part), safe='|,')}/all", {"Authorization": k["access_token"]})
            if not isinstance(r, list):
                raise ValueError("Kotak Neo sent no prices: " + (_message(json.dumps(r)) or "unknown reason"))
            out = []
            for v in r:
                ex = str(v.get("exchange", ""))
                disp = re.sub(r"-(EQ|IN)$", "", str(v.get("display_symbol", "")))
                sym = back.get(f"{ex}|{v.get('exchange_token')}".lower()) or back.get(f"{ex}|{disp}".lower())
                o = v.get("ohlc") or {}
                if sym and num(v.get("ltp")):
                    out.append((sym, {"ltp": num(v["ltp"]), "open": num(o.get("open")), "high": num(o.get("high")), "low": num(o.get("low")),
                                      "prev": num(o.get("close")), "vol": num(v.get("last_volume"))}))
            yield out


# ------------------------------------------------------------------------------------------------ 5paisa
class FivePaisa(Broker):
    id, name, color = "fivepaisa", "5paisa", "#ea580c"
    site, docs = "https://xstream.5paisa.com/", "https://xstream.5paisa.com/dev-docs/"
    cost, free, speed = "Free", True, "Live, pushed by the broker"
    ready = ("Your 5paisa client code", "Your 5paisa PIN", "An authenticator app")
    fields = (field("api_key", "User key", "From Xstream API > Get API keys"), field("user_id", "User ID", "On the same page", False), field("api_secret", "Encryption key", "On the same page"),
              field("client_code", "Client code", "The number in your 5paisa profile", False), field("pin", "PIN", "The PIN you log in to 5paisa with"),
              field("totp_secret", "TOTP secret", "The text key shown while switching on TOTP"))
    steps = (
        ("Open the API page", f"Log in at {a('https://login.5paisa.com/')}. Click your name (top right) → <b>Xstream API</b> → <b>Get API Keys</b>."),
        ("Copy the three keys", "Copy <b>User Key</b>, <b>User ID</b> and <b>Encryption Key</b>. The page shows a few more; you only need these three."),
        ("Switch on TOTP", "In your 5paisa profile open the security settings and switch on <b>TOTP</b>. When the QR code appears, copy its <b>text key</b>, then confirm with the 6 digits from your authenticator app."),
        ("Find your client code", "Click your name again: the number shown there is your client code."),
        TEST)

    def login(self, k):
        u = "https://Openapi.5paisa.com/VendorsAPI/Service1.svc/"
        r = call(self.name, u + "TOTPLogin", body={"head": {"Key": k["api_key"]}, "body": {"Email_ID": k["client_code"], "TOTP": totp(k["totp_secret"]), "PIN": k["pin"]}})
        b = r.get("body") or {}
        if not b.get("RequestToken"):
            raise Refused("5paisa refused the login: " + (b.get("Message") or "check the client code, PIN and TOTP secret"))
        r = call(self.name, u + "GetAccessToken", body={"head": {"Key": k["api_key"]}, "body": {"RequestToken": b["RequestToken"], "EncryKey": k["api_secret"], "UserId": k["user_id"]}})
        b = r.get("body") or {}
        if not b.get("AccessToken"):
            raise Refused("5paisa refused the keys: " + (b.get("Message") or "check User Key, User ID and Encryption Key"))
        return {"token": b["AccessToken"]}

    def wire(self, symbols):
        d = nse_list()
        return {"NIFTY": 999920000, "BANKNIFTY": 999920005, "SENSEX": 999901, **{s: int(d[s][0]) for s in symbols if s in d}}

    def ws(self, k, s):
        srv = ""
        try:
            p = s["token"].split(".")[1]
            srv = json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4))).get("RedirectServer", "")
        except Exception:
            pass
        host = {"A": "aopenfeed", "B": "bopenfeed"}.get(srv, "openfeed")
        return f"wss://{host}.5paisa.com/feeds/api/chat?Value1={qs(s['token'] + '|' + k['client_code'])}", []

    def on_open(self, ws, k, s, w):
        for part in chunks(w.items(), 100):
            ws.send(json.dumps({"Method": "MarketFeedV3", "Operation": "Subscribe", "ClientCode": k["client_code"],
                                "MarketFeedData": [{"Exch": "B" if x == "SENSEX" else "N", "ExchType": "C", "ScripCode": v} for x, v in part]}))
        return True

    def parse(self, msg):
        try:
            d = json.loads(msg)
        except Exception:
            return []
        return [(x["Token"], {"ltp": num(x.get("LastRate")), "open": num(x.get("OpenRate")), "high": num(x.get("High")), "low": num(x.get("Low")),
                              "prev": num(x.get("PClose")), "vol": num(x.get("TotalQty"))})
                for x in (d if isinstance(d, list) else [d]) if isinstance(x, dict) and x.get("Token") and x.get("LastRate")]


    # ---- history: 5paisa historical data (https://xstream.5paisa.com/dev-docs/market-data-system/historical-data).
    # Intraday candles up to six months a request.
    history_tfs = ("1m", "5m", "60m", "1d")
    history_span = {"1m": 30, "5m": 90, "60m": 180, "1d": 365}
    TF = {"1m": "1m", "5m": "5m", "60m": "60m", "1d": "1d"}

    def history(self, k, s, name, tf, start, end):
        ex = "B" if int(name) == 999901 else "N"
        url = (f"https://openapi.5paisa.com/V2/historical/{ex}/C/{int(name)}/{self.TF[tf]}"
               f"?from={ist_text(start, '%Y-%m-%d')}&end={ist_text(end, '%Y-%m-%d')}")
        r = call(self.name, url, {"Authorization": "bearer " + s["token"]})
        d = r.get("data") or {}
        if not isinstance(d, dict) or "candles" not in d:
            hist_fail(self.name, r.get("message") or r.get("status"))
        return [c for c in candles(d.get("candles")) if start <= c[0] <= end]

    def history_budget(self):
        return (60, 20000)


# ------------------------------------------------------------------------------------------------ mStock
class MStock(Broker):
    id, name, color = "mstock", "mStock (Mirae Asset)", "#f59e0b"
    site, docs = "https://www.mstock.com/trading-api", "https://tradingapi.mstock.com/"
    cost, free, speed = "Free", True, "Every tick, live"
    ready = ("Your mStock client code", "Your mStock password")
    fields = (field("api_key", "API key (Type B)", "From Products > Trading APIs"), field("client_code", "Client code", "Your mStock login ID", False),
              field("password", "Password", "Your mStock login password"), field("totp_secret", "TOTP secret", "From Generate TOTP on the same page"))
    steps = (
        ("Open Trading APIs", f"Go to {a('https://www.mstock.com/trading-api', 'mstock.com/trading-api')} and log in. Open the menu (top left) → <b>Products</b> → <b>Trading APIs</b>."),
        ("Generate an API key", "Press <b>Generate New API Key</b> and choose <b>Type B</b>. This matters: a Type A key does not work here. Copy the key."),
        ("Generate TOTP", "On the same page press <b>Generate TOTP</b> and copy the <b>text key</b> shown with the QR code."),
        TEST)

    def login(self, k):
        u, code = "https://api.mstock.trade/openapi/typeb/", totp(k["totp_secret"])
        r = call(self.name, u + "connect/login", {"X-Mirae-Version": "1"}, body={"clientcode": k["client_code"], "password": k["password"], "totp": code, "state": ""})
        d = r.get("data") or {}
        rt = d.get("refreshToken") or d.get("jwtToken")
        if not rt:
            raise Refused("mStock refused the login: " + (r.get("message") or "check the client code, password and TOTP secret"))
        r = call(self.name, u + "session/verifytotp", {"X-Mirae-Version": "1", "X-PrivateKey": k["api_key"]}, body={"refreshToken": rt, "totp": code})
        d = r.get("data") or {}
        if not d.get("jwtToken"):
            raise Refused("mStock refused the API key or TOTP: " + (r.get("message") or "use a Type B key"))
        return {"jwt": d["jwtToken"]}

    def wire(self, symbols):
        return {**super().wire(symbols), "SENSEX": "51"}

    def ws(self, k, s):
        return f"wss://ws.mstock.trade?API_KEY={qs(k['api_key'], safe='')}&ACCESS_TOKEN={qs(s['jwt'], safe='')}", []

    def on_open(self, ws, k, s, w):
        ws.send("LOGIN:" + s["jwt"])
        time.sleep(1)
        lst = [{"exchangeType": 1, "tokens": [t for x, t in w.items() if x != "SENSEX"]}, {"exchangeType": 3, "tokens": [w["SENSEX"]]}]
        ws.send(json.dumps({"correlationID": "marketlab01", "action": 1, "params": {"mode": 2, "tokenList": lst}}))
        return True

    def key(self, sym, v):
        return ("B" if sym == "SENSEX" else "N", v)

    def parse(self, msg):
        if isinstance(msg, str) or len(msg) < 55:
            return []
        n, size = struct.unpack_from("<HH", msg, 0)
        out = []
        for i in range(n):
            off = 4 + i * size
            if size < 51 or off + size > len(msg):
                break
            p = _smart_packet(msg[off:off + size])
            if p:
                out.append((("B" if msg[off + 1] == 3 else "N", p[0]), p[1]))
        return out


    # ---- history: Type B "instruments/historical" (https://tradingapi.mstock.com/docs/v1/typeB/Historical-Data/),
    # the same request as Angel One's SmartAPI. Spans kept short: mStock's page does not state its limits.
    history_tfs = ("1m", "5m", "60m", "1d")
    history_span = {"1m": 7, "5m": 30, "60m": 90, "1d": 365}
    TF = {"1m": "ONE_MINUTE", "5m": "FIVE_MINUTE", "60m": "ONE_HOUR", "1d": "ONE_DAY"}

    def history(self, k, s, name, tf, start, end):
        h = {"X-Mirae-Version": "1", "Authorization": "Bearer " + s["jwt"], "X-PrivateKey": k["api_key"]}
        r = call(self.name, "https://api.mstock.trade/openapi/typeb/instruments/historical", h, method="GET",
                 body={"exchange": "BSE" if str(name) == "51" else "NSE", "symboltoken": str(name), "interval": self.TF[tf],
                       "fromdate": ist_text(start), "todate": ist_text(end)})
        d = r.get("data")
        rows = d.get("candles") if isinstance(d, dict) else d
        if not r.get("status") or rows is None:
            hist_fail(self.name, r.get("message") or r.get("errorcode"))
        return candles(rows)

    def history_budget(self):
        return (60, 10000)

# ------------------------------------------------------------------------------------------------ Shoonya and Flattrade (the same engine)
class Noren(Broker):
    daily = True
    ping = (30, '{"t":"h"}')
    WS = ""

    def wire(self, symbols):
        return {**{s: "NSE|" + t for s, t in super().wire(symbols).items()}, "SENSEX": "BSE|1"}

    def ws(self, k, s):
        return self.WS, []

    def on_open(self, ws, k, s, w):
        ws.send(json.dumps({"t": "a", "uid": k["user_id"].upper(), "actid": k["user_id"].upper(), "source": "API", "accesstoken": s["token"]}))
        return False                              # wait for the "OK" before subscribing

    def subscribe(self, ws, w):
        for part in chunks(w.values(), 100):
            ws.send(json.dumps({"t": "t", "k": "#".join(part)}))

    def hello(self, msg):
        """True when this message is the login answer. Raises when the answer is no."""
        try:
            d = json.loads(msg)
        except Exception:
            return False
        if d.get("t") in ("tk", "tf", "h") or "s" not in d:
            return False
        if str(d["s"]).upper() != "OK":
            raise Refused(f"{self.name} refused today's login: " + (d.get("emsg") or "log in again"))
        return True

    def parse(self, msg):
        try:
            d = json.loads(msg)
        except Exception:
            return []
        if d.get("t") not in ("tk", "tf") or not d.get("tk"):
            return []
        return [(f"{d.get('e')}|{d['tk']}", {"ltp": num(d.get("lp")), "open": num(d.get("o")), "high": num(d.get("h")), "low": num(d.get("l")),
                                             "prev": num(d.get("c")), "vol": num(d.get("v"))})]

    # ---- history: Noren "TPSeries" (time-price series): 1, 5 and 60-minute candles. Daily candles come from
    # another Noren call that is not used here, so daily history stays on the free data.
    history_tfs = ("1m", "5m", "60m")
    history_span = {"1m": 30, "5m": 30, "60m": 30}
    TF = {"1m": "1", "5m": "5", "60m": "60"}
    TP = ""

    def _tp(self, k, s, payload):
        raise NotImplementedError

    def history(self, k, s, name, tf, start, end):
        exch, token = str(name).split("|", 1)
        r = self._tp(k, s, {"uid": k["user_id"].upper(), "exch": exch, "token": token, "st": str(int(start)), "et": str(int(end)),
                            "intrv": self.TF[tf]})
        if isinstance(r, dict):
            if r.get("stat") == "Not_Ok" and "no data" in str(r.get("emsg", "")).lower():
                return []
            hist_fail(self.name, r.get("emsg") or r.get("stat"))
        rows = []
        for x in r or []:
            try:
                t = time.strptime(x["time"], "%d-%m-%Y %H:%M:%S")
                e = _ist_epoch(t)
                rows.append([e, x.get("into"), x.get("inth"), x.get("intl"), x.get("intc"), x.get("intv") or 0])
            except (KeyError, ValueError, TypeError):
                continue
        return candles(rows)

    def history_budget(self):
        return (60, 10000)


class Shoonya(Noren):
    id, name, color = "shoonya", "Shoonya (Finvasia)", "#0ea5e9"
    site, docs = "https://trade.shoonya.com/", "https://www.shoonya.com/api-documentation"
    cost, free, speed = "Free", True, "Every tick, live"
    WS = "wss://api.shoonya.com/NorenWSAPI/"
    ready = ("Your Shoonya user ID", "Your Shoonya password and OTP, for the daily login")
    fields = (field("user_id", "User ID", "Your Shoonya login ID", False), field("api_key", "Client ID", "From API Key in your profile menu", False), field("api_secret", "Secret code", "On the same page"))
    steps = (
        ("Open Shoonya on the web", f"Log in at {a('https://trade.shoonya.com/')}."),
        ("Open API Key", "Click your profile (top right) and choose <b>API Key</b>."),
        ("Set the redirect URL", f"As redirect URL paste exactly: {REDIRECT('shoonya')} If the page insists on https, use <code>https://127.0.0.1</code> and follow the note under the form after you log in."),
        ("Copy the keys", "Copy the <b>Client ID</b> and the <b>Secret code</b>."),
        DAILY("Shoonya"))

    def login_url(self, k, state):
        return "https://api.shoonya.com/OAuthlogin/authorize/oauth?client_id=" + qs(k["api_key"])

    def exchange(self, k, q):
        code = q.get("code")
        if not code:
            raise Refused("Shoonya did not send a login code back. Press Log in and try once more.")
        r = call(self.name, "https://api.shoonya.com/NorenWClientAPI/GenAcsTok", text="jData=" + json.dumps({"code": code, "checksum": sha(k["api_key"], k["api_secret"], code)}))
        if not r.get("access_token"):
            raise Refused("Shoonya refused the login: " + (r.get("emsg") or "unknown reason"))
        return {"token": r["access_token"]}

    def _tp(self, k, s, payload):
        return call(self.name, "https://api.shoonya.com/NorenWClientAPI/TPSeries", {"Authorization": "Bearer " + s["token"]}, body=payload)


class Flattrade(Noren):
    id, name, color = "flattrade", "Flattrade", "#22c55e"
    site, docs = "https://wall.flattrade.in/", "https://pi.flattrade.in/docs"
    cost, free, speed = "Free", True, "Every tick, live"
    WS = "wss://piconnect.flattrade.in/PiConnectWSAPI/"
    ready = ("Your Flattrade client ID", "Your Flattrade password and TOTP, for the daily login", "Your internet IP address (Flattrade asks for it)")
    fields = (field("user_id", "Client ID", "Your Flattrade login ID, for example FT012345", False), field("api_key", "API key", "From Pi > API on Wall", False), field("api_secret", "API secret", "Press the eye icon next to the key"))
    steps = (
        ("Open Wall", f"Log in at {a('https://wall.flattrade.in/')}. In the top menu choose <b>Pi</b> → <b>API (v2)</b>."),
        ("Create a new API key", f"Press <b>Create new API key</b>. Flattrade asks for your IP address: search “what is my IP” and type the number you see. As <b>Redirect URL</b> paste exactly: {REDIRECT('flattrade')}"),
        ("Wait for approval", "The key first shows <b>Pending</b>. Come back when it says approved."),
        ("Copy the keys", "Press the eye icon and copy the <b>API key</b> and the <b>API secret</b>."),
        DAILY("Flattrade"))

    def login_url(self, k, state):
        return "https://auth.flattrade.in/?app_key=" + qs(k["api_key"])

    def exchange(self, k, q):
        code = q.get("code") or q.get("request_code")
        if not code:
            raise Refused("Flattrade did not send a login code back. Press Log in and try once more.")
        r = call(self.name, "https://authapi.flattrade.in/trade/apitoken", body={"api_key": k["api_key"], "request_code": code, "api_secret": sha(k["api_key"], code, k["api_secret"])})
        if not r.get("token"):
            raise Refused("Flattrade refused the login: " + (r.get("emsg") or "unknown reason"))
        return {"token": r["token"]}

    def _tp(self, k, s, payload):
        return call(self.name, "https://piconnect.flattrade.in/PiConnectTP/TPSeries", text="jData=" + json.dumps(payload) + "&jKey=" + s["token"])


# ------------------------------------------------------------------------------------------------ Paytm Money
class Paytm(Broker):
    id, name, color = "paytm", "Paytm Money", "#06b6d4"
    site, docs = "https://developer.paytmmoney.com/", "https://developer.paytmmoney.com/docs/"
    cost, free, speed = "See Paytm Money's current plan", None, "About every 3 to 5 seconds"
    kind, daily, gap, every = "rest", True, 0.5, 3.0
    ready = ("Your Paytm Money login, for the daily login",)
    fields = (field("api_key", "API key", "From My Apps on developer.paytmmoney.com"), field("api_secret", "API secret", "On the same page"))
    steps = (
        ("Open the developer site", f"Go to {a('https://developer.paytmmoney.com/')} and log in with your Paytm Money account."),
        ("Create an app", "Press <b>Create New App</b>. Choose <b>Trading API</b> and also <b>Live Broadcast API</b>."),
        ("Fill in the form", f"Type any name. As <b>Redirect URL</b> paste exactly: {REDIRECT('paytm')} Leave the postback URL empty."),
        ("Copy the two keys", "When the app says <b>Active</b>, open <b>My Apps</b> and copy the <b>API key</b> and <b>API secret</b>."),
        DAILY("Paytm Money"))

    def login_url(self, k, state):
        return "https://login.paytmmoney.com/merchant-login?" + urllib.parse.urlencode({"apiKey": k["api_key"], "state": state})

    def exchange(self, k, q):
        rt = q.get("requestToken") or q.get("request_token")
        if not rt:
            raise Refused("Paytm Money did not send a login token back. Press Log in and try once more.")
        r = call(self.name, "https://developer.paytmmoney.com/accounts/v2/gettoken", body={"api_key": k["api_key"], "api_secret_key": k["api_secret"], "request_token": rt})
        if not r.get("access_token"):
            raise Refused("Paytm Money refused the login: " + (_message(json.dumps(r)) or "unknown reason"))
        return {"token": r["access_token"]}

    def wire(self, symbols):
        d = nse_list()
        ix = {"NIFTY": "NSE:13:INDEX", "BANKNIFTY": "NSE:25:INDEX", "FINNIFTY": "NSE:27:INDEX", "MIDCPNIFTY": "NSE:442:INDEX", "SENSEX": "BSE:51:INDEX"}
        return {**ix, **{s: f"NSE:{d[s][0]}:EQUITY" for s in symbols if s in d}}

    def sweep(self, k, s, w, memo):
        ix = [(x, v) for x, v in w.items() if x in INDICES]        # asked apart: an index and a stock may share a number
        for part in [ix] + chunks([(x, v) for x, v in w.items() if x not in INDICES], 100):
            back = {v.split(":")[1]: x for x, v in part}
            r = call(self.name, "https://developer.paytmmoney.com/data/v1/price/live?mode=FULL&pref=" + qs(",".join(v for _, v in part)), {"x-jwt-token": s["token"]})
            out = []
            for v in r.get("data") or []:
                o, sym = v.get("ohlc") or {}, back.get(str(v.get("security_id", "")))
                if sym and num(v.get("last_price")):
                    out.append((sym, {"ltp": num(v["last_price"]), "open": num(o.get("open")), "high": num(o.get("high")), "low": num(o.get("low")),
                                      "prev": num(o.get("close")), "vol": num(v.get("volume_traded"))}))
            yield out


class IIFL(Broker):
    """IIFL Capital, IIFL Markets API (ONT). Login in the browser each day; quotes and history over REST; a live
    stream over MQTT (TLS verified). Untested on a real account: the details come from IIFL's SDK, not its docs."""
    id, name, color = "iifl", "IIFL Capital", "#f97316"
    site, docs = "https://developers.iiflcapital.com/", "https://developers.iiflcapital.com/"
    cost, free, speed = "Free with an IIFL Capital account", True, "Live stream (untested on a real account)"
    kind, daily = "rest", True
    sends_redirect = True
    tested = False
    ready = ("Your IIFL Capital login", "A static public IP (fixed internet address) registered on your IIFL app")
    fields = (field("app_key", "App Key", "My Apps, then the three dots, then View All Details", False),
              field("app_secret", "App Secret", "Shown with the App Key; can be regenerated there"))
    steps = (
        ("Open the developer portal", f"Go to {a('https://developers.iiflcapital.com/', 'developers.iiflcapital.com')} and log in with your IIFL Capital account."),
        ("Create an app", f"Create an app for yourself. As <b>Redirect URL</b> paste exactly: {REDIRECT('iifl')} "
                          "Using an app you already have? Copy the Redirect URL saved in it into the redirect address box below; the two must be the same."),
        ("Register your static IP", "IIFL accepts calls only from one fixed public internet address (a <b>static IP</b>) registered on the app. "
                                    "A home connection usually has an address that changes; ask your internet provider for a static one."),
        ("Copy the two keys", "Open <b>My Apps</b>, press the three dots, then <b>View All Details</b>, and copy the <b>App Key</b> and <b>App Secret</b>."),
        DAILY("IIFL Capital"))
    gap = 1 / 8                # at most 8 requests a second
    every = 2.0
    history_tfs = ("1m", "5m", "60m", "1d")
    history_span = {"1m": 30, "5m": 30, "60m": 180, "1d": 365}
    stream = True
    stream_mqtt = True
    stream_tested = False
    history_tested = False
    _contracts = {"day": None, "map": {}}

    def login_url(self, k, state):
        from ps.feed import iifl as IF
        return IF.login_url(k["app_key"], self.redirect(k), state)

    def _post(self, path, body, s=None):
        from ps.feed import iifl as IF
        h = {"Authorization": f"Bearer {s['token']}"} if s else {}
        try:
            return call(self.name, IF.BASE + path, h, body=body)
        except ValueError as e:
            why = IF.explain(403 if isinstance(e, Refused) else 0, str(e))
            if why:
                raise Refused(why)
            raise

    def exchange(self, k, q):
        from ps.feed import iifl as IF
        code = q.get("authCode") or q.get("authcode") or q.get("auth_code")
        cid = q.get("clientId") or q.get("clientid") or q.get("client_id")
        if not code or not cid:
            raise Refused("IIFL did not send a login code back. Press Log in and try once more.")
        r = self._post("/getusersession", {"checkSum": IF.checksum(cid, code, k["app_secret"])})
        tok = r.get("userSession") or (r.get("result") or {}).get("userSession") if isinstance(r, dict) else None
        if not tok:
            raise Refused("IIFL refused the login: " + (_message(json.dumps(r)) or "no session in its answer"))
        return {"token": tok, "client": cid}

    def _text(self, url, s=None):
        from ps.feed.guard import check_url
        check_url(url)
        for fn in BEFORE_CALL:
            fn(self.name, url)
        h = {"User-Agent": "Panchasutra", **({"Authorization": f"Bearer {s['token']}"} if s else {})}
        with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=30) as r:
            return r.read().decode("utf-8", "replace")

    def contracts(self, s=None):
        """NSE symbol -> IIFL instrumentId, from IIFL's contract master (refreshed once a day, kept on disk)."""
        from ps.feed import iifl as IF
        today = M.now_ist().date().isoformat()
        if self._contracts["day"] == today and self._contracts["map"]:
            return self._contracts["map"]
        f = DIR / "iifl_contracts.json"
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            if d.get("day") == today:
                self._contracts.update(day=today, map=d["map"])
                return d["map"]
        except Exception:
            pass
        m = IF.parse_contracts(self._text(IF.BASE + "/contractfiles/NSEEQ.csv", s))
        idx = IF.parse_contracts(self._text(IF.BASE + "/contractfiles/INDICES.csv", s), segment="indices")
        m.update({k: v for k, v in idx.items() if k in ("NIFTY 50", "NIFTY BANK")})
        if "NIFTY 50" in m:
            m["NIFTY"] = m["NIFTY 50"]
        if "NIFTY BANK" in m:
            m["BANKNIFTY"] = m["NIFTY BANK"]
        if m:
            DIR.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps({"day": today, "map": m}), encoding="utf-8")
            self._contracts.update(day=today, map=m)
        return m

    def wire(self, symbols):
        m = self.contracts()
        return {s: m[s] for s in list(INDICES) + list(symbols) if s in m}

    def sweep(self, k, s, w, memo):
        back = {v: x for x, v in w.items()}
        for part in chunks(w.values(), 50):
            r = self._post("/marketdata/marketquotes", {"instruments": [{"exchange": "NSEEQ", "instrumentId": str(i)} for i in part]}, s)
            out = []
            for x in (r.get("result") or r.get("data") or []) if isinstance(r, dict) else []:
                iid = str(x.get("instrumentId") or x.get("instrument_id") or "")
                if iid in back and num(x.get("ltp")):
                    out.append((back[iid], {"ltp": num(x.get("ltp")), "open": num(x.get("open")), "high": num(x.get("high")),
                                            "low": num(x.get("low")), "prev": num(x.get("close") or x.get("previousClose")),
                                            "vol": num(x.get("volume") or x.get("tradedVolume"))}))
            yield out

    def history(self, k, s, name, tf, start, end):
        from ps.feed import iifl as IF
        import datetime as _dt
        d0 = _dt.datetime.utcfromtimestamp(start + 19800).date()
        d1 = _dt.datetime.utcfromtimestamp(end + 19800).date()
        r = self._post("/marketdata/historicaldata", IF.history_body(name, tf, d0, d1), s)
        rows = (r.get("result") or r.get("data") or []) if isinstance(r, dict) else []
        if isinstance(rows, dict):
            rows = rows.get("candles") or []
        out = []
        for x in rows:
            if isinstance(x, (list, tuple)) and len(x) >= 6:
                out.append([iso_epoch(x[0]) if isinstance(x[0], str) else int(x[0]), num(x[1]), num(x[2]), num(x[3]), num(x[4]), num(x[5]) or 0])
            elif isinstance(x, dict):
                t = x.get("time") or x.get("timestamp") or x.get("date")
                out.append([iso_epoch(t) if isinstance(t, str) else int(t), num(x.get("open")), num(x.get("high")), num(x.get("low")),
                            num(x.get("close")), num(x.get("volume")) or 0])
        return [r for r in out if r[0] and start <= r[0] <= end]

    def history_budget(self):
        return (240, 50000)

    def stream_limit(self):
        from ps.feed.limits import stream_cap
        return stream_cap("iifl")

    def stream_run(self, k, s, names, on_tick, off, heard):
        """One MQTT connection: subscribe every name (in batches of 150) and hand each decoded packet to on_tick."""
        from ps.feed import iifl as IF
        from ps.feed import mqtt as MQ
        user, pw = IF.mqtt_login(s["token"])
        if not user:
            raise Refused("IIFL's login did not include a stream user name. Log in again.")

        def on_message(topic, payload):
            heard()
            try:
                v = IF.decode(payload)
            except ValueError:
                return
            on_tick(IF.iid_of(topic), {"ltp": v["ltp"], "open": v["open"], "high": v["high"], "low": v["low"], "prev": v["prev_close"],
                                        "vol": v["cum_volume"], "t": v["exchange_ts"] or None, "bid": v["bid"], "ask": v["ask"], "lq": v["last_qty"]})
        cl = MQ.Client(IF.MQTT_HOST, IF.MQTT_PORT, f"ps-{s.get('client', 'app')}"[:23], user, pw, IF.KEEPALIVE, on_message=on_message,
                       batch=IF.SUBSCRIBE_BATCH)
        try:
            cl.connect()
        except MQ.MqttError as e:
            raise Refused(f"IIFL refused the live stream: {e}") if "refused" in str(e) else ValueError(f"IIFL live stream: {e}")
        idx = set(NSE_INDEX_TOKENS) | set(INDICES)
        cl.subscribe([IF.topic(v, index=sym in idx) for sym, v in list(names.items())[:IF.MAX_TOPICS]])

        def watch():                             # ends with this connection too: each reconnect used to leave one behind
            while not cl.off.is_set():
                if off.wait(2):
                    cl.close()
        threading.Thread(target=watch, daemon=True).start()
        cl.loop()


ALL = {b.id: b for b in (Angel(), Zerodha(), Upstox(), Dhan(), Groww(), Fyers(), Kotak(), FivePaisa(), MStock(), Shoonya(), Flattrade(), Paytm(), IIFL())}
