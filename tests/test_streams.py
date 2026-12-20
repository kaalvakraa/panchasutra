"""Live streams: the messages each broker sends, built by hand from the brokers' published formats, and the mix
of stream and polling in lab/prices.py. No network: nothing here talks to a broker."""
import struct

import pytest

from lab import brokers as LB
from lab import prices as AN


class FakeWS:
    def __init__(self):
        self.sent = []

    def send(self, data, opcode=0x1):
        self.sent.append((bytes(data) if not isinstance(data, str) else data, opcode))

    def close(self):
        self.sent.append(("closed", 0))


# ---------------------------------------------------------------------------------------- FYERS (HSM socket)
def _fy_snapshot(tid, topic, vals, mult=1, prec=2):
    b = bytes([83]) + struct.pack("<H", tid) + bytes([len(topic)]) + topic.encode() + bytes([len(vals)])
    b += b"".join(struct.pack(">i", v) for v in vals) + b"\0\0" + struct.pack(">H", mult) + bytes([prec])
    for x in ("NSE", "2885", "RELIANCE-EQ"):
        b += bytes([len(x)]) + x.encode()
    return b


def _fy_update(tid, vals):
    return bytes([85]) + struct.pack("<H", tid) + bytes([len(vals)]) + b"".join(struct.pack(">i", v) for v in vals)


def _fy_feed(records, msg_num=7):
    body = bytes([6]) + struct.pack(">I", msg_num) + struct.pack("!H", len(records)) + b"".join(records)
    return struct.pack("!H", len(body)) + body


def _fy_auth(ok=True, ack=2):
    body = bytes([1, 2]) + bytes([1]) + struct.pack("!H", 1) + (b"K" if ok else b"E") + bytes([2]) + struct.pack("!H", 4) + struct.pack(">I", ack)
    return struct.pack("!H", len(body)) + body


MISSING = -2147483648


def fy():
    b = LB.Fyers()
    b.prime = False
    return b


def test_fyers_limits_and_names(monkeypatch):
    monkeypatch.setattr(LB, "nse_list", lambda: {"RELIANCE": ["2885", "INE002A01018"], "TCS": ["11536", ""]})
    b = fy()
    assert b.stream_limit() == 95           # 95% of the free plan's 100: never at the cap
    b.prime = True
    assert b.stream_limit() == 4750
    n = b.stream_names(["RELIANCE", "TCS", "NOPE"])
    assert n["RELIANCE"] == "sf|nse_cm|2885" and n["TCS"] == "sf|nse_cm|11536" and "NOPE" not in n
    assert n["NIFTY"] == "if|nse_cm|Nifty 50" and n["SENSEX"] == "if|bse_cm|SENSEX"


def test_fyers_login_messages_match_the_sdk_layout():
    b = fy()
    k, s = {"api_key": "ABC-100"}, {"token": "jwt.part.sig"}
    m = b.stream_auth(k, s)
    tok = b"ABC-100:jwt.part.sig"
    assert struct.unpack("!H", m[:2])[0] == 18 + len(tok) + len(b.STREAM_SOURCE) - 2 == len(m) - 2
    assert m[2:4] == bytes([1, 4]) and m[4] == 1 and struct.unpack("!H", m[5:7])[0] == len(tok) and m[7:7 + len(tok)] == tok
    fm = b.stream_full_mode()
    assert fm == b"\0\0\x0c\x02\x01\x00\x08" + struct.pack(">Q", 1 << 11) + b"\x02\x00\x01F"
    sub = b.stream_sub_msg(["sf|nse_cm|2885"], k, s)
    assert sub[2:4] == bytes([4, 2]) and sub[-4:] == b"\x02\x00\x01\x0b"
    assert sub[7:9] == b"\x00\x01" and sub[9] == 14 and sub[10:24] == b"sf|nse_cm|2885"


def test_fyers_hello_reads_ack_count_and_refuses_a_bad_login():
    b, ws = fy(), FakeWS()
    b.stream_open(ws, {"api_key": "A-100"}, {"token": "t"}, {})
    assert len(ws.sent) == 2 and all(op == 0x2 for _, op in ws.sent)
    assert b.stream_hello(_fy_auth(True, 3), ws) is True and b._st["ack"] == 3
    with pytest.raises(LB.Refused):
        b.stream_hello(_fy_auth(False), ws)


def test_fyers_snapshot_then_updates_give_prices_and_acks():
    b, ws = fy(), FakeWS()
    b.stream_open(ws, {"api_key": "A-100"}, {"token": "t"}, {})
    b.stream_hello(_fy_auth(True, 2), ws)
    sf = [123450, 5000, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 120000, 125000, 0, 0, 0, 0, 121000, 120500]
    ix = [2450000, 2440000, 0, 2460000, 2430000, 2441000]
    out = b.stream_parse(_fy_feed([_fy_snapshot(1, "sf|nse_cm|2885", sf), _fy_snapshot(2, "if|nse_cm|Nifty 50", ix)]), ws)
    assert out[0] == ("sf|nse_cm|2885", {"ltp": 1234.5, "open": 1210.0, "high": 1250.0, "low": 1200.0, "prev": 1205.0, "vol": 5000.0})
    assert out[1][0] == "if|nse_cm|Nifty 50" and out[1][1]["ltp"] == 24500.0 and out[1][1]["prev"] == 24400.0
    upd = [123600, 5100] + [MISSING] * 19
    out = b.stream_parse(_fy_feed([_fy_update(1, upd)], msg_num=8), ws)
    assert out == [("sf|nse_cm|2885", {"ltp": 1236.0, "open": 1210.0, "high": 1250.0, "low": 1200.0, "prev": 1205.0, "vol": 5100.0})]
    acks = [m for m, _ in ws.sent[2:]]
    assert acks == [struct.pack(">H", 9) + bytes([3, 1, 1]) + struct.pack(">H", 4) + struct.pack(">I", 8)]   # every 2nd feed message


def test_fyers_symbol_limit_message_stops_the_stream():
    b, ws = fy(), FakeWS()
    b.stream_open(ws, {"api_key": "A-100"}, {"token": "t"}, {})
    text = b"symbol limit"
    body = bytes([51, 2]) + bytes([1]) + struct.pack("!H", 4) + struct.pack("!i", 51001) + bytes([2]) + struct.pack("!H", len(text)) + text
    with pytest.raises(LB.Refused):
        b.stream_parse(struct.pack("!H", len(body)) + body, ws)


# ---------------------------------------------------------------------------------------- which stocks get the stream
def test_choose_stream_order(monkeypatch):
    monkeypatch.setattr(AN, "stream_list", lambda: ["ZEEL", "TCS"])
    monkeypatch.setitem(AN.STREAM_PRIORITY, "fn", lambda: ["INFY", "TCS"])
    syms = ["NIFTY", "BANKNIFTY", "AAA", "INFY", "TCS", "ZEEL", "BBB"]
    got = AN.choose_stream(syms, 5)
    assert got == ["NIFTY", "BANKNIFTY", "ZEEL", "TCS", "INFY"]
    assert AN.choose_stream(syms, 0) == []
    monkeypatch.setitem(AN.STREAM_PRIORITY, "fn", lambda: 1 / 0)          # a broken hook never stops the stream
    assert AN.choose_stream(syms, 3) == ["NIFTY", "BANKNIFTY", "ZEEL"]


def test_stream_list_is_cleaned_and_saved():
    got = AN.set_stream_list(["reliance", " tcs ", "TCS", "bad sym!", "M&M"])
    assert got == ["RELIANCE", "TCS", "M&M"] and AN.stream_list() == got
    AN.set_stream_list([])


# ---------------------------------------------------------------------------------------- stream next to polling
class PollOnly(LB.Broker):
    id, name, kind = "fake", "Fake", "rest"
    gap, every = 0.0, 0.0
    stream = True

    def __init__(self):
        self.asked = []

    def wire(self, symbols):
        return {s: s for s in symbols}

    def sweep(self, k, s, w, memo):
        self.asked.append(sorted(w))
        yield [(x, {"ltp": 10.0 + len(self.asked)}) for x in w]


def test_polling_skips_symbols_the_stream_carries(monkeypatch):
    b = PollOnly()
    monkeypatch.setitem(LB.ALL, "fake", b)
    monkeypatch.setattr(AN, "_keys", lambda bid, d=None: {})
    monkeypatch.setattr(AN, "websocket", None)          # no stream thread here: the stream's set is filled by hand
    f = AN.Feed("fake", ["AAA", "BBB", "CCC"])
    f.live_stream.update({"AAA"})
    AN._store("AAA", {"ltp": 1.0}, "stream")
    rounds = {"n": 0}

    def stop(t=None):
        rounds["n"] += 1
        if rounds["n"] >= 2:
            f.off.set()
        return f.off.is_set()
    monkeypatch.setattr(f.off, "wait", stop)
    f._run_rest({})
    assert b.asked[0] == ["BBB", "CCC"]
    assert AN.HUB["BBB"]["src"] == "poll" and AN.HUB["AAA"]["src"] == "stream"
    assert AN.sources()["BBB"] == "poll"
    AN._clear()


def test_stream_loop_end_to_end_with_a_fake_socket(monkeypatch):
    """The whole loop: connect, log in, subscribe, read prices, mark the stocks as streamed, and give them back
    to polling when the connection drops."""
    monkeypatch.setattr(LB, "nse_list", lambda: {"RELIANCE": ["2885", ""], "TCS": ["11536", ""]})
    b = LB.Fyers()
    b.prime = False
    monkeypatch.setitem(LB.ALL, "fyers", b)
    monkeypatch.setattr(AN, "_keys", lambda bid, d=None: {"api_key": "A-100", "api_secret": "x"})
    monkeypatch.setattr(AN, "_open_hours", lambda: True)
    monkeypatch.setattr(AN, "stream_list", lambda: [])
    seen = {}

    class App:
        def __init__(self, url, header=None, on_open=None, on_message=None, on_error=None):
            self.url, self.on_open, self.on_message, self.sent = url, on_open, on_message, []

        def send(self, data, opcode=0x1):
            self.sent.append(bytes(data))

        def close(self):
            pass

        def run_forever(self, **kw):
            self.on_open(self)
            self.on_message(self, _fy_auth(True, 0))
            sf = [100000] + [MISSING] * 20
            self.on_message(self, _fy_feed([_fy_snapshot(1, "sf|nse_cm|2885", sf)]))
            seen["streamed"] = set(f.live_stream)
            seen["sent"] = self.sent
            f.off.set()

    class WS:
        WebSocketApp = App
    monkeypatch.setattr(AN, "websocket", WS)
    f = AN.Feed("fyers", ["RELIANCE", "TCS"])
    f._stream_loop({"token": "t"})
    assert seen["streamed"] == {"RELIANCE"}
    assert AN.HUB["RELIANCE"]["ltp"] == 1000.0 and AN.HUB["RELIANCE"]["src"] == "stream"
    assert len(seen["sent"]) == 3 and seen["sent"][2][2:4] == bytes([4, 2])      # login, full mode, then the list
    assert f.live_stream == set()                                                   # dropped: polled again
    AN._clear()


# ---------------------------------------------------------------------------------------- Upstox (protocol buffers)
def _vi(n):
    out = b""
    while True:
        b, n = n & 0x7f, n >> 7
        out += bytes([b | (0x80 if n else 0)])
        if not n:
            return out


def _ld(f, payload):
    return _vi(f << 3 | 2) + _vi(len(payload)) + payload


def _d(f, x):
    return _vi(f << 3 | 1) + struct.pack("<d", x)


def _i(f, x):
    return _vi(f << 3) + _vi(x)


def _ltpc(ltp, cp):
    return _d(1, ltp) + _i(2, 1734320000000) + _i(3, 5) + _d(4, cp)


def _ohlc(interval, o, h, l, c, v):
    return _ld(1, interval.encode()) + _d(2, o) + _d(3, h) + _d(4, l) + _d(5, c) + _i(6, v) + _i(7, 1734320000000)


def test_pb_reader_handles_each_wire_type():
    f = LB.pb(_i(1, 300) + _d(2, 1.5) + _ld(3, b"hi") + _i(1, 7))
    assert f == {1: [300, 7], 2: [1.5], 3: [b"hi"]}


def test_upstox_full_feed_for_a_stock_and_an_index():
    stock = _ld(1, _ltpc(2456.5, 2440.0)) + _ld(4, _ld(1, _ohlc("1d", 2445, 2460, 2430, 2456.5, 900)) + _ld(1, _ohlc("I1", 1, 2, 0.5, 1, 3))) + _i(6, 123456)
    index = _ld(1, _ltpc(24500.0, 24400.0)) + _ld(2, _ld(1, _ohlc("1d", 24410, 24520, 24390, 24500, 0)))
    feeds = _ld(2, _ld(1, b"NSE_EQ|INE002A01018") + _ld(2, _ld(2, _ld(1, stock)))) + \
        _ld(2, _ld(1, b"NSE_INDEX|Nifty 50") + _ld(2, _ld(2, _ld(2, index)))) + \
        _ld(2, _ld(1, b"NSE_EQ|INE467B01029") + _ld(2, _ld(1, _ltpc(3999.0, 4010.0))))
    msg = _i(1, 1) + feeds + _i(3, 1734320000000)
    got = dict(LB.Upstox().stream_parse(msg, FakeWS()))
    assert got["NSE_EQ|INE002A01018"] == {"ltp": 2456.5, "prev": 2440.0, "open": 2445.0, "high": 2460.0, "low": 2430.0, "vol": 123456.0}
    assert got["NSE_INDEX|Nifty 50"] == {"ltp": 24500.0, "prev": 24400.0, "open": 24410.0, "high": 24520.0, "low": 24390.0}
    assert got["NSE_EQ|INE467B01029"] == {"ltp": 3999.0, "prev": 4010.0}


def test_upstox_subscribe_and_address_check(monkeypatch):
    b, ws = LB.Upstox(), FakeWS()
    b.stream_subscribe(ws, {"A": "NSE_EQ|X", "B": "NSE_EQ|Y"})
    import json
    m = json.loads(ws.sent[0][0])
    assert ws.sent[0][1] == 0x2 and m["method"] == "sub" and m["data"] == {"mode": "full", "instrumentKeys": ["NSE_EQ|X", "NSE_EQ|Y"]}
    monkeypatch.setattr(LB, "call", lambda *a, **k: {"data": {"authorized_redirect_uri": "wss://wsfeeder-api.upstox.com/market-data-feeder/v3/upstox-developer-api/feeds?requestId=x&code=y"}})
    assert b.stream_ws({}, {"token": "t"})[0].startswith("wss://wsfeeder-api.upstox.com/")
    monkeypatch.setattr(LB, "call", lambda *a, **k: {"data": {"authorized_redirect_uri": "wss://evil.example/feed"}})
    with pytest.raises(LB.Refused):
        b.stream_ws({}, {"token": "t"})


# ---------------------------------------------------------------------------------------- Kotak Neo
def test_kotak_touch_line_packets(monkeypatch):
    monkeypatch.setattr(LB, "nse_list", lambda: {"TCS": ["11536", ""], "INFY": ["1594", ""]})
    b, ws = LB.Kotak(), FakeWS()
    names = b.stream_names(["TCS", "INFY", "NIFTY"])
    assert names == {"TCS": "nse_cm|11536", "INFY": "nse_cm|1594"}
    b.stream_open(ws, {}, {"ucc": "AB123", "sid": "s", "auth": "t"}, names)
    assert b.stream_hello('{"stat":"Ok","msg":"1117"}', ws) is True
    with pytest.raises(LB.Refused):
        b.stream_hello('{"msg":"1120"}', ws)

    def pkt(token, ltp):
        p = bytearray(40)
        struct.pack_into("<HH", p, 0, 40, 7208)
        p[4], p[5] = 1, 1
        struct.pack_into("<I", p, 9, token)
        struct.pack_into("<q", p, 13, 1734320000)
        struct.pack_into("<I", p, 21, ltp)
        return bytes(p)
    got = b.stream_parse(pkt(11536, 412345) + pkt(1594, 189050) + pkt(999, 100), ws)
    assert got == [("nse_cm|11536", {"ltp": 4123.45}), ("nse_cm|1594", {"ltp": 1890.5})]
