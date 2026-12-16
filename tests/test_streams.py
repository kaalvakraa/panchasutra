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
    assert b.stream_limit() == 100
    b.prime = True
    assert b.stream_limit() == 5000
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
