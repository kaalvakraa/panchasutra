"""Prototype: the broker's WebSocket is read in batches. Every 50 ms one recv takes everything that has arrived and the
frames are cut out of that buffer in Python, so the receiving thread asks for the GIL ~20 times a second instead of
once or more per message. Same parse() and _store() as before."""
import struct
import time


def apply():
    import websocket
    from lab import prices as AN

    def _run_ws(self, s):
        b, back = self.b, {self.b.key(x, v): x for x, v in self.names.items()}
        url, headers = b.ws(self.keys, s)
        AN._guard_url(url)
        ws = websocket.create_connection(url, header=headers, enable_multithread=True)
        self.ws = ws
        if b.on_open(ws, self.keys, s, self.names):
            self._live()
        sock = ws.sock
        sock.setblocking(False)
        buf = bytearray()
        self.status.update(stream_state="all", streamed=len(self.names), stream_limit=len(self.names), polled=0, stream_error=None)
        try:
            while not self.off.is_set():
                time.sleep(0.05)
                closed = False
                while True:
                    try:
                        chunk = sock.recv(1 << 20)
                    except (BlockingIOError, InterruptedError):
                        break
                    if not chunk:
                        closed = True
                        break
                    buf += chunk
                i, n = 0, len(buf)
                msgs = []
                while n - i >= 2:
                    ln, h = buf[i + 1] & 0x7F, 2
                    if ln == 126:
                        if n - i < 4: break
                        ln, h = struct.unpack_from(">H", buf, i + 2)[0], 4
                    elif ln == 127:
                        if n - i < 10: break
                        ln, h = struct.unpack_from(">Q", buf, i + 2)[0], 10
                    if n - i < h + ln:
                        break
                    op = buf[i] & 0x0F
                    if op in (1, 2):
                        p = bytes(buf[i + h:i + h + ln])
                        msgs.append(p.decode("utf-8", "replace") if op == 1 else p)
                    elif op == 8:
                        closed = True
                    i += h + ln
                del buf[:i]
                if msgs:
                    AN._heard(self.b.id)
                for msg in msgs:
                    try:
                        ticks = b.parse(msg)
                    except Exception:
                        continue
                    for name, k in ticks:
                        sym = back.get(name)
                        if sym:
                            self.got += 1
                            AN._store(sym, k, "stream", self.b.id)
                if closed:
                    break
        finally:
            AN._ended(self.b.id)
        if not self.off.is_set():
            self.status["state"] = "reconnecting"
    AN.Feed._run_ws = _run_ws
