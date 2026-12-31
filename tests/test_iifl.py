"""IIFL Capital (IIFL Markets API): login checksum and URL, the stream login, the contract master, the 186-byte
market-feed packet, subscribe batching, the MQTT client (TLS verified), reconnects, the static-IP message and the
order-topic guard. Synthetic frames and fake sockets only; nothing reaches IIFL."""
import hashlib
import json
import base64
import ssl
import struct
import threading

import pytest

from lab import brokers as B
from ps.feed import guard as G
from ps.feed import iifl as IF
from ps.feed import mqtt as MQ


def test_checksum_is_sha256_of_client_id_auth_code_and_secret():
    assert IF.checksum("C1", "AUTH", "SECRET") == hashlib.sha256(b"C1AUTHSECRET").hexdigest()


def test_login_url_carries_app_key_redirect_and_state():
    u = IF.login_url("KEY1", "http://127.0.0.1:8810/broker/iifl/callback", "st4te")
    assert u.startswith("https://markets.iiflcapital.com/?v=1&appkey=KEY1&redirecturl=http://127.0.0.1:8810/broker/iifl/callback&state=")      # plain: IIFL does not decode it
    assert u.endswith("&state=st4te")
    assert "redirecturl=https://a.in/x?b=1%26c=2%23d&state" in IF.login_url("K", "https://a.in/x?b=1&c=2#d", "s")


def jwt(claims):
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
    return f"{enc({'alg': 'none'})}.{enc(claims)}.sig"


def test_stream_login_from_the_session_jwt():
    tok = jwt({"preferred_username": "AB1234", "exp": 1})
    assert IF.mqtt_login(tok) == ("AB1234", f"OPENID~~{tok}~")
    assert IF.jwt_claims("not-a-jwt") == {}


def test_exchange_posts_the_checksum_and_keeps_the_session(monkeypatch):
    seen = {}

    def fake_call(who, url, headers=None, body=None, **k):
        seen.update(url=url, body=body)
        return {"status": "Ok", "result": {"userSession": "JWT"}}
    monkeypatch.setattr(B, "call", fake_call)
    s = B.ALL["iifl"].exchange({"app_key": "K", "app_secret": "S"}, {"authCode": "A", "clientId": "C"})
    assert s == {"token": "JWT", "client": "C"}
    assert seen["url"] == "https://api.iiflcapital.com/v1/getusersession"
    assert seen["body"] == {"checkSum": hashlib.sha256(b"CAS").hexdigest()}
    with pytest.raises(B.Refused):
        B.ALL["iifl"].exchange({"app_key": "K", "app_secret": "S"}, {"clientId": "C"})


def test_contract_master_maps_nse_symbols_to_instrument_ids():
    csv = ("\ufeffExchange,InstrumentId,TradingSymbol,Series,Name\n"
           "NSEEQ,2885,RELIANCE-EQ,EQ,RELIANCE INDUSTRIES\nNSEEQ,11536,TCS,EQ,TCS LTD\nNSEEQ,99999,SOMEBOND,N1,BOND\n")
    m = IF.parse_contracts(csv)
    assert m == {"RELIANCE": "2885", "TCS": "11536"}
    idx = IF.parse_contracts("Exchange,InstrumentId,Symbol\nNSEEQ,26000,NIFTY 50\n", segment="indices")
    assert idx == {"NIFTY 50": "26000"}


def frame(div=100, tail=b""):
    depth = [(100 + i, 1000 - i, 3, 1) for i in range(5)] + [(200 + i, 1001 + i, 4, 2) for i in range(5)]
    return IF.encode(ltp=250050, ltq=7, vol=123456, high=251000, low=249000, open=249500, close=248000, atp=250010,
                     bbq=10, bbp=250040, baq=12, bap=250060, tbq=5000, taq=6000, div=div, ltt=1797400000, depth=depth, tail=tail)


def test_packet_decoder_186_and_188_bytes():
    f = frame()
    assert len(f) == 186
    v = IF.decode(f)
    assert (v["ltp"], v["last_qty"], v["cum_volume"], v["high"], v["low"], v["open"], v["prev_close"]) == \
        (2500.5, 7, 123456, 2510.0, 2490.0, 2495.0, 2480.0)
    assert (v["bid"], v["ask"], v["bid_qty"], v["ask_qty"], v["exchange_ts"]) == (2500.4, 2500.6, 10, 12, 1797400000)
    assert IF.decode(frame(tail=b"\x00\x00")) == v                   # frames arrive as 188 bytes: the last 2 are ignored


def test_packet_decoder_divisor_zero_means_100_and_depth_order():
    v = IF.decode(frame(div=0))
    assert v["divisor"] == 100 and v["ltp"] == 2500.5
    assert [d["price"] for d in v["bids"]] == [10.0, 9.99, 9.98, 9.97, 9.96]
    assert [d["price"] for d in v["asks"]] == [10.01, 10.02, 10.03, 10.04, 10.05]
    assert v["bids"][0]["qty"] == 100 and v["asks"][0]["orders"] == 4
    with pytest.raises(ValueError):
        IF.decode(b"\x00" * 100)


def test_topics_and_history_body():
    import datetime as dt
    assert IF.topic("2885") == "prod/marketfeed/mw/v1/nseeq/2885"
    assert IF.topic("26000", index=True) == "prod/marketfeed/index/v1/nseeq/26000"
    assert IF.iid_of("prod/marketfeed/mw/v1/nseeq/2885") == "2885"
    assert IF.history_body("2885", "5m", dt.date(2026, 12, 1), dt.date(2026, 12, 20)) == \
        {"exchange": "NSEEQ", "instrumentId": "2885", "interval": "5 minutes", "fromDate": "01-Dec-2026", "toDate": "20-Dec-2026"}


def test_static_ip_rejection_is_explained_plainly():
    msg = IF.explain(403, '{"message": "Request not allowed from this IP"}')
    assert msg == IF.STATIC_IP_MESSAGE and "static" in msg and len(msg) <= 200
    assert IF.explain(400, "Your account is on XTS") == IF.XTS_MESSAGE
    assert IF.explain(400, "bad symbol") is None


def test_broker_turns_an_ip_refusal_into_the_static_ip_message(monkeypatch):
    def refused(*a, **k):
        raise B.Refused("IIFL Capital refused: Request not allowed from this IP")
    monkeypatch.setattr(B, "call", refused)
    with pytest.raises(B.Refused) as e:
        B.ALL["iifl"]._post("/marketdata/marketquotes", {}, {"token": "x"})
    assert str(e.value) == IF.STATIC_IP_MESSAGE


# ---------------------------------------------------------------- MQTT
def test_connect_packet_layout():
    p = MQ.connect_packet("cid", "user", "pw", keepalive=20)
    assert p[0] == 0x10
    body = p[2:]
    assert body[:6] == b"\x00\x04MQTT" and body[6] == 4 and body[7] == 0xC2 and body[8:10] == b"\x00\x14"


def test_subscribe_refuses_order_and_trade_topics():
    with pytest.raises(G.Blocked):
        MQ.subscribe_packet(1, ["prod/marketfeed/mw/v1/nseeq/1", "prod/updates/order/AB1234"])
    with pytest.raises(G.Blocked):
        MQ.subscribe_packet(1, ["prod/updates/trade/AB1234"])


class FakeSock:
    def __init__(self, incoming):
        self.buf, self.sent, self.closed = bytearray(incoming), [], False

    def recv(self, n):
        out, self.buf = bytes(self.buf[:n]), self.buf[n:]
        return out

    def sendall(self, d):
        self.sent.append(bytes(d))

    def settimeout(self, t):
        pass

    def close(self):
        self.closed = True


def publish(topic, payload):
    return MQ.packet(MQ.PUBLISH, 0, MQ._str(topic) + payload)


def test_client_logs_in_subscribes_in_batches_and_decodes_publishes(monkeypatch):
    names = [IF.topic(str(i)) for i in range(400)]
    incoming = MQ.packet(MQ.CONNACK, 0, b"\x00\x00") + publish(names[0], frame()) + publish(names[1], frame(div=0))
    sock = FakeSock(incoming)

    class Ctx:
        def wrap_socket(self, raw, server_hostname=None):
            assert server_hostname == "bridge.iiflcapital.com"
            return sock
    monkeypatch.setattr(MQ.socket, "create_connection", lambda addr, timeout=None: object())
    got = []
    c = MQ.Client("bridge.iiflcapital.com", 8883, "ps-1", "u", "p", on_message=lambda t, pl: got.append((t, IF.decode(pl)["ltp"])),
                  batch=150, context=Ctx())
    c.connect()
    c.subscribe(names)
    subs = [s for s in sock.sent if s[0] == 0x82]
    assert len(subs) == 3                                   # 400 topics in batches of 150
    with pytest.raises(MQ.MqttError):                       # the fake socket runs dry: a dropped connection, for the caller to retry
        c.loop()
    assert got == [(names[0], 2500.5), (names[1], 2500.5)]
    assert sock.closed


def test_client_reports_a_refused_login():
    sock = FakeSock(MQ.packet(MQ.CONNACK, 0, b"\x00\x05"))

    class Ctx:
        def wrap_socket(self, raw, server_hostname=None):
            return sock
    c = MQ.Client("h", 1, "c", "u", "p", context=Ctx())
    MQ.socket.create_connection, old = (lambda *a, **k: object()), MQ.socket.create_connection
    try:
        with pytest.raises(MQ.MqttError, match="not authorised"):
            c.connect()
    finally:
        MQ.socket.create_connection = old


def test_tls_certificates_are_verified_by_default():
    c = MQ.Client("bridge.iiflcapital.com", 8883, "c", "u", "p")
    assert c.context.verify_mode == ssl.CERT_REQUIRED and c.context.check_hostname


def test_stream_reconnects_after_a_dropped_connection(monkeypatch):
    """lab/prices.py's stream loop: a dropped MQTT connection is retried (with backoff), ticks flow again."""
    from lab import prices as AN
    b = B.ALL["iifl"]
    runs = []

    def stream_run(k, s, names, on_tick, off, heard):
        runs.append(1)
        on_tick("2885", {"ltp": 2500.5, "vol": 10})
        if len(runs) == 1:
            raise ValueError("connection lost")
        off.set()
    monkeypatch.setattr(b, "stream_run", stream_run)
    monkeypatch.setattr(b, "stream_names", lambda syms: {"RELIANCE": "2885"})
    monkeypatch.setattr(b, "stream_limit", lambda: 100)
    monkeypatch.setattr(AN, "_open_hours", lambda: True)
    monkeypatch.setattr(AN, "_keys", lambda bid: {})
    monkeypatch.setattr(B.ALL["iifl"], "wire", lambda syms: {"RELIANCE": "2885"})
    stored = []
    monkeypatch.setattr(AN, "_store", lambda sym, k, src=None, via=None: stored.append((sym, src, via)))
    f = AN.Feed("iifl", ["RELIANCE"], status={})
    waits = []
    monkeypatch.setattr(f.off, "wait", lambda t=None: waits.append(t) or f.off.is_set())
    f._stream_loop({"token": "x"})
    assert len(runs) == 2 and stored == [("RELIANCE", "stream", "iifl")] * 2
    assert waits and 1.4 <= waits[0] <= 2.6                  # backed off (2 s with jitter) before the second try


def test_iifl_card_shows_stream_history_and_untested():
    c = B.ALL["iifl"].card()
    assert c["streams"] and not c["stream_tested"] and not c["tested"] and c["daily"]
    assert c["redirect"].endswith("/broker/iifl/callback")
    assert [f["key"] for f in c["fields"]] == ["app_key", "app_secret"]
    assert c["fields"][1]["secret"] is True                  # the App Secret is kept with Windows DPAPI like other keys


def test_the_public_ip_question_is_a_whole_request(monkeypatch):
    """An address without a path was asked for as "GET ?format=json", which every server refuses."""
    import sm.market as MK
    asked = []

    class Conn:
        timeout = sock = None

        def __init__(self, host, **k):
            asked.append(host)

        def request(self, method, path, headers=None):
            asked.append(path)
            raise OSError("no network in tests")

        def close(self):
            pass
    monkeypatch.setattr(MK.http.client, "HTTPSConnection", Conn)
    monkeypatch.setattr(MK.urllib.request, "getproxies", lambda: {})
    monkeypatch.setattr(MK, "_POOL", type("P", (), {})())
    for url in (IF.PUBLIC_IP_SERVICE, "https://api.ipify.org?format=json"):
        asked.clear()
        with pytest.raises(Exception):
            MK.get(url, 1)
        assert asked[:2] == ["api.ipify.org", "/?format=json"]
