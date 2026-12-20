"""A small MQTT 3.1.1 client (QoS 0 only) over TLS, written for the app: CONNECT, SUBSCRIBE in batches, PUBLISH
in, PINGREQ to keep the connection open, DISCONNECT. TLS certificates are always verified (IIFL's sample SDK
turns verification off; this does not). Every topic passes the paper-only guard before it is subscribed."""
import socket
import ssl
import struct
import threading
import time

from .guard import check_topic

CONNECT, CONNACK, PUBLISH, SUBSCRIBE, SUBACK, PINGREQ, PINGRESP, DISCONNECT = 1, 2, 3, 8, 9, 12, 13, 14
CONNACK_WORDS = {1: "unacceptable protocol version", 2: "identifier rejected", 3: "server unavailable",
                 4: "bad user name or password", 5: "not authorised"}


class MqttError(ConnectionError):
    pass


def _str(s):
    b = s.encode("utf-8")
    return struct.pack(">H", len(b)) + b


def _remaining(n):
    out = bytearray()
    while True:
        d, n = n % 128, n // 128
        out.append(d | (0x80 if n else 0))
        if not n:
            return bytes(out)


def packet(ptype, flags, body):
    return bytes([(ptype << 4) | flags]) + _remaining(len(body)) + body


def connect_packet(client_id, username=None, password=None, keepalive=20, clean=True):
    flags = (0x02 if clean else 0) | (0x80 if username is not None else 0) | (0x40 if password is not None else 0)
    body = _str("MQTT") + bytes([4, flags]) + struct.pack(">H", keepalive) + _str(client_id)
    if username is not None:
        body += _str(username)
    if password is not None:
        body += _str(password)
    return packet(CONNECT, 0, body)


def subscribe_packet(pid, topics):
    body = struct.pack(">H", pid)
    for t in topics:
        check_topic(t)
        body += _str(t) + b"\x00"
    return packet(SUBSCRIBE, 0x02, body)


def read_packet(recv):
    """recv(n) -> exactly n bytes. Returns (type, flags, body)."""
    h = recv(1)[0]
    mult, n = 1, 0
    for _ in range(4):
        b = recv(1)[0]
        n += (b & 0x7F) * mult
        if not b & 0x80:
            break
        mult *= 128
    return h >> 4, h & 0x0F, recv(n) if n else b""


def parse_publish(flags, body):
    tl = struct.unpack(">H", body[:2])[0]
    topic = body[2:2 + tl].decode("utf-8", "replace")
    off = 2 + tl + (2 if (flags >> 1) & 3 else 0)
    return topic, body[off:]


class Client:
    def __init__(self, host, port, client_id, username, password, keepalive=20, on_message=None, on_status=None,
                 batch=150, timeout=15, context=None):
        self.host, self.port, self.client_id = host, port, client_id
        self.username, self.password, self.keepalive = username, password, keepalive
        self.on_message, self.on_status = on_message, on_status or (lambda *_: None)
        self.batch, self.timeout = batch, timeout
        self.context = context or ssl.create_default_context()        # verifies the server's certificate and name
        self.sock, self.pid, self.off = None, 0, threading.Event()
        self.lock = threading.Lock()
        self.last_in = 0.0

    def _recv(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise MqttError("the connection was closed")
            buf += chunk
        return buf

    def _send(self, data):
        with self.lock:
            self.sock.sendall(data)

    def connect(self):
        raw = socket.create_connection((self.host, self.port), timeout=self.timeout)
        self.sock = self.context.wrap_socket(raw, server_hostname=self.host)
        self._send(connect_packet(self.client_id, self.username, self.password, self.keepalive))
        t, _f, body = read_packet(self._recv)
        if t != CONNACK or len(body) < 2:
            raise MqttError("the server did not answer the login")
        if body[1]:
            raise MqttError(f"the server refused the login: {CONNACK_WORDS.get(body[1], body[1])}")
        self.sock.settimeout(self.keepalive * 1.5)
        self.last_in = time.time()
        self.on_status("connected")

    def subscribe(self, topics):
        topics = list(topics)
        for i in range(0, len(topics), self.batch):
            self.pid = self.pid % 65535 + 1
            self._send(subscribe_packet(self.pid, topics[i:i + self.batch]))

    def _pinger(self):
        while not self.off.wait(self.keepalive * 0.75):
            try:
                self._send(packet(PINGREQ, 0, b""))
            except OSError:
                return

    def loop(self):
        threading.Thread(target=self._pinger, daemon=True).start()
        try:
            while not self.off.is_set():
                t, f, body = read_packet(self._recv)
                self.last_in = time.time()
                if t == PUBLISH and self.on_message:
                    topic, payload = parse_publish(f, body)
                    self.on_message(topic, payload)
                elif t == SUBACK and 0x80 in body[2:]:
                    self.on_status("some topics were refused")
        except (OSError, MqttError, IndexError) as e:
            if not self.off.is_set():
                raise MqttError(str(e) or type(e).__name__)
        finally:
            self.close()

    def close(self):
        self.off.set()
        try:
            if self.sock:
                try:
                    self.sock.sendall(packet(DISCONNECT, 0, b""))
                except OSError:
                    pass
                self.sock.close()
        except OSError:
            pass
