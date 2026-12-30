"""IIFL Capital's "IIFL Markets API" (also called ONT; developers.iiflcapital.com): login, contract master, the
market-feed packet and the stream topics.

What is known comes from IIFL's BridgePy SDK (GPL-3.0; read for the wire format only, none of its code is used)
and a third-party guide. IIFL's documentation pages need JavaScript and could not be read when this was written,
so every value here is marked untested until the owner runs a full live day. Not the older XTS/Blaze API."""
import base64
import csv
import hashlib
import io
import json
import re
import struct
import urllib.parse

BASE = "https://api.iiflcapital.com/v1"
LOGIN = "https://markets.iiflcapital.com/"
MQTT_HOST, MQTT_PORT = "bridge.iiflcapital.com", 8883
KEEPALIVE = 20
FEED_TOPIC = "prod/marketfeed/mw/v1/{segment}/{iid}"
INDEX_TOPIC = "prod/marketfeed/index/v1/{segment}/{iid}"
SUBSCRIBE_BATCH = 150
MAX_TOPICS = 6000
PACE_PER_S = 8                      # quotes and history are reported at about 10 a second each; the app keeps to 8
INTERVALS = {"1m": "1 minute", "5m": "5 minutes", "15m": "15 minutes", "60m": "60 minutes", "1d": "1 day"}
XTS_MESSAGE = "Ask IIFL to move your account to the IIFL Markets API (ONT)."
STATIC_IP_MESSAGE = (                # shown whole: a message to the user is cut at 200 characters
    "IIFL refused your internet address (IP): it is not registered on your IIFL app. In Settings, IIFL Capital, press "
    "Show my public IP and enter that number on IIFL's site as the static IP.")


def login_url(app_key, redirect, state):
    """The page to open in the system browser. IIFL sends the browser back to `redirect` with authCode and clientId."""
    # The address goes as it is: IIFL does not undo %3A%2F%2F, and sent the browser to markets.iiflcapital.com/http%3A%2F%2F127...
    # ("You don't have permission to access"). Only what would end the value early is written with a %.
    back = urllib.parse.quote(redirect, safe=":/?=@!$'()*+,;%~")
    return f"{LOGIN}?v=1&appkey={urllib.parse.quote(app_key, safe='')}&redirecturl={back}&state={urllib.parse.quote(state, safe='')}"


def checksum(client_id, auth_code, app_secret):
    return hashlib.sha256(f"{client_id}{auth_code}{app_secret}".encode()).hexdigest()


def jwt_claims(token):
    """The claims inside a JWT, without checking its signature (only used to read the stream user name)."""
    try:
        part = token.split(".")[1]
        part += "=" * (-len(part) % 4)
        return json.loads(base64.urlsafe_b64decode(part))
    except Exception:
        return {}


def mqtt_login(user_session):
    """(user name, password) for the market-feed stream."""
    return jwt_claims(user_session).get("preferred_username") or "", f"OPENID~~{user_session}~"


def explain(status, body):
    """A sentence for an IIFL refusal: a static-IP rejection, an account still on XTS, or IIFL's own words."""
    text = body if isinstance(body, str) else json.dumps(body or {})
    low = text.lower()
    if status in (401, 403) and (re.search(r"\bip\b", low) or "whitelist" in low or "white list" in low or "static" in low or "not allowed from" in low):
        return STATIC_IP_MESSAGE
    if "xts" in low or "blaze" in low:
        return XTS_MESSAGE
    return None


def parse_contracts(text, segment="nseeq"):
    """IIFL's contract master CSV -> {symbol: instrumentId}. Column names vary by file, so the common spellings are tried."""
    rows = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    out = {}
    for r in rows:
        k = {(a or "").strip().lower().replace(" ", "").replace("_", ""): (v or "").strip() for a, v in r.items()}
        iid = k.get("instrumentid") or k.get("exchangeinstrumentid") or k.get("token") or k.get("scripcode")
        sym = k.get("underlyinginstrumentsymbol") or k.get("tradingsymbol") or k.get("symbol") or k.get("name")      # "RELIANCE", "NIFTY 50"
        series = k.get("series") or k.get("instrumenttype") or "EQ"
        if not iid or not sym:
            continue
        if segment == "indices" and k.get("exchange", "NSEEQ").upper() != "NSEEQ":
            continue                                        # Sensex and the VIX are asked for elsewhere
        sym = sym.upper().removesuffix("-EQ").removesuffix("-BE")
        if segment == "nseeq" and series.upper() not in ("EQ", "BE", ""):
            continue
        out.setdefault(sym, iid)
    return out


# IIFL's names of the indices the app follows
INDEX_NAMES = {"NIFTY": "NIFTY 50", "BANKNIFTY": "NIFTY BANK", "FINNIFTY": "NIFTY FIN SERVICE", "MIDCPNIFTY": "NIFTY MIDCAP SELECT"}


def quotes_body(iids):
    """The question for prices: a plain list. Wrapped in {"instruments": ...} IIFL answers HTTP 400."""
    return [{"exchange": "NSEEQ", "instrumentId": str(i)} for i in iids]


def rows(answer):
    """The rows of an answer: a list, or one inside "candles", at the top or in each part of the result."""
    r = answer
    if isinstance(r, dict):
        r = r.get("result") if r.get("result") is not None else r.get("data") if r.get("data") is not None else r.get("candles")
    if isinstance(r, dict):
        r = r.get("candles") or r.get("quotes") or r.get("data") or [r]
    out = []
    for x in r if isinstance(r, list) else []:
        inner = x.get("candles") if isinstance(x, dict) else None
        out.extend(inner if isinstance(inner, list) else [x])
    return out


def candle(x, epoch):
    """[seconds, open, high, low, close, volume] from a list, a "time|open|..." text or a named row; None when it is none of them."""
    if isinstance(x, str):
        x = x.split("|")
    if isinstance(x, dict):
        x = [next((x[k] for k in ("time", "timestamp", "date", "datetime", "dateTime") if x.get(k)), None)] + [x.get(k) for k in ("open", "high", "low", "close", "volume")]
    if not isinstance(x, (list, tuple)) or len(x) < 6 or x[0] is None:
        return None
    try:
        t = str(x[0]).strip()
        t = int(float(t)) if re.fullmatch(r"\d{9,}(?:\.\d+)?", t) else epoch(t + "T00:00" if re.fullmatch(r"\d{4}-\d\d-\d\d", t) else t)
        return [t // 1000 if t > 10 ** 11 else t, *(float(v) for v in x[1:5]), float(x[5] or 0)]
    except (TypeError, ValueError):
        return None


def topic(iid, segment="nseeq", index=False):
    return (INDEX_TOPIC if index else FEED_TOPIC).format(segment=segment, iid=iid)


def iid_of(topic_name):
    return topic_name.rsplit("/", 1)[-1]


# MWBOCombined: little-endian, packed to 2 bytes, 186 bytes (frames arrive as 188; the last 2 are ignored)
_HEAD = struct.Struct("<iIIiiiiiHIiIiIIii")
_DEPTH = struct.Struct("<Iihh")
SIZE = _HEAD.size + 10 * _DEPTH.size
assert SIZE == 186, SIZE


def decode(frame):
    """One market-feed frame -> a dict with prices already divided by the price divisor (100 when it is 0)."""
    if len(frame) < SIZE:
        raise ValueError(f"short market-feed frame ({len(frame)} bytes, needs {SIZE})")
    f = frame[:SIZE]
    (ltp, ltq, vol, high, low, opn, close, atp, _res, bbq, bbp, baq, bap, tbq, taq, div, ltt) = _HEAD.unpack_from(f, 0)
    d = div if div else 100
    depth = []
    for i in range(10):
        q, p, o, t = _DEPTH.unpack_from(f, _HEAD.size + i * _DEPTH.size)
        depth.append({"qty": q, "price": p / d, "orders": o, "type": t})
    return {"ltp": ltp / d, "last_qty": ltq, "cum_volume": vol, "high": high / d, "low": low / d, "open": opn / d,
            "prev_close": close / d, "avg_price": atp / d, "bid_qty": bbq, "bid": bbp / d, "ask_qty": baq, "ask": bap / d,
            "total_bid_qty": tbq, "total_ask_qty": taq, "divisor": d, "exchange_ts": ltt,
            "bids": depth[:5], "asks": depth[5:]}


def encode(**v):
    """A synthetic frame for tests (the inverse of decode, with raw integer prices)."""
    depth = v.get("depth") or [(0, 0, 0, 0)] * 10
    head = _HEAD.pack(v.get("ltp", 0), v.get("ltq", 0), v.get("vol", 0), v.get("high", 0), v.get("low", 0), v.get("open", 0),
                      v.get("close", 0), v.get("atp", 0), 0, v.get("bbq", 0), v.get("bbp", 0), v.get("baq", 0), v.get("bap", 0),
                      v.get("tbq", 0), v.get("taq", 0), v.get("div", 100), v.get("ltt", 0))
    return head + b"".join(_DEPTH.pack(*x) for x in depth) + v.get("tail", b"")


def history_body(iid, tf, start_ist_date, end_ist_date, exchange="NSEEQ"):
    return {"exchange": exchange, "instrumentId": str(iid), "interval": INTERVALS[tf],
            "fromDate": start_ist_date.strftime("%d-%b-%Y"), "toDate": end_ist_date.strftime("%d-%b-%Y")}


PUBLIC_IP_SERVICE = "https://api.ipify.org/?format=json"


def public_ip(get_json):
    """The computer's public internet address, asked from api.ipify.org (the app says so before asking)."""
    return get_json(PUBLIC_IP_SERVICE, 8).get("ip")
