"""A local stand-in for Angel One's market-data WebSocket, for the CPU harness (python -m ps.perfbench) only.

It sends SmartAPI quote packets (binary, mode 2, 123 bytes, the layout lab/brokers.Angel.parse reads) for N stocks
at realistic rates: liquid stocks several ticks a second, quiet ones every few seconds, about 1,000 a second for 520
stocks (the same mix as ps/feed/sim.py). Each packet's exchange time is the send time plus --offset, so it matches
the engine's shifted clock. Standard library only, and it runs in its own process so its CPU is not counted as the
engine's.

    python tools/sim_ws_server.py --port 18001 --stocks 520 [--rate 1.0] [--offset SECONDS]

Stock i has the NSE token 100000 + i (ps/perfbench.py writes the matching token list into the test data folder).
"""
import argparse
import asyncio
import base64
import hashlib
import random
import struct
import time

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class Market:
    def __init__(self, n, rate=1.0, offset=0.0, seed=7):
        rng = random.Random(seed)
        self.rng, self.offset = rng, offset
        self.tokens = [str(100000 + i).encode() for i in range(n)]
        self.price = [100 + rng.random() * 2000 for _ in range(n)]
        self.volume = [0] * n
        self.rate = [rng.choice((0.3, 0.8, 2.0, 4.0)) * rate for _ in range(n)]
        self.acc = [rng.random() for _ in range(n)]
        self.sent = 0

    def packet(self, i, now=None):
        p = max(1.0, round(self.price[i] * (1 + self.rng.gauss(0, 0.0004)), 2))
        self.price[i] = p
        self.volume[i] += self.rng.randint(1, 500)
        b = bytearray(123)
        b[0] = 2                                              # mode 2: quote
        b[2:2 + len(self.tokens[i])] = self.tokens[i]
        t = (now if now is not None else time.time()) + self.offset
        pp = int(p * 100)
        struct.pack_into("<qq", b, 35, int(t * 1000), pp)      # exchange time (ms), last price (paise)
        struct.pack_into("<q", b, 67, self.volume[i])          # volume traded today
        struct.pack_into("<qqqq", b, 91, pp, pp + 500, pp - 500, pp - 100)   # open, high, low, close
        self.sent += 1
        return bytes(b)

    def due(self, step, stamp=None):
        """The packets due in the next `step` seconds, stamped with `stamp` (real seconds; the offset is added)."""
        out = []
        for i in range(len(self.tokens)):
            self.acc[i] += self.rate[i] * step
            while self.acc[i] >= 1.0:
                self.acc[i] -= 1.0
                out.append(self.packet(i, stamp))
        return out


def frame(payload, opcode=2):
    """A server-to-client WebSocket frame (servers do not mask)."""
    n = len(payload)
    head = bytes([0x80 | opcode])
    if n < 126:
        head += bytes([n])
    elif n < 65536:
        head += bytes([126]) + struct.pack(">H", n)
    else:
        head += bytes([127]) + struct.pack(">Q", n)
    return head + payload


async def read_frame(reader):
    """One client frame: (opcode, payload). Clients always mask."""
    b1, b2 = await reader.readexactly(2)
    n = b2 & 0x7F
    if n == 126:
        n = struct.unpack(">H", await reader.readexactly(2))[0]
    elif n == 127:
        n = struct.unpack(">Q", await reader.readexactly(8))[0]
    mask = await reader.readexactly(4) if b2 & 0x80 else b"\0\0\0\0"
    data = await reader.readexactly(n)
    return b1 & 0x0F, bytes(c ^ mask[i % 4] for i, c in enumerate(data))


async def handshake(reader, writer):
    head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
    key = next((ln.split(":", 1)[1].strip() for ln in head.split("\r\n") if ln.lower().startswith("sec-websocket-key:")), None)
    if not key:
        writer.write(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
        await writer.drain()
        return False
    accept = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
    writer.write(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                  f"Sec-WebSocket-Accept: {accept}\r\n\r\n").encode())
    await writer.drain()
    return True


def serve(port, n, rate=1.0, offset=0.0, step=0.02, start=None):
    """One market for the whole run, moving on a fixed schedule from the moment the server starts, whether or not
    anyone is connected. Each packet carries its scheduled time, so two runs with the same start see the same prices
    at the same exchange times however fast the engine reads them (the CPU harness compares candles that way)."""
    market = Market(n, rate, offset)
    clients = set()

    async def client(reader, writer):
        try:
            if not await handshake(reader, writer):
                return
            await read_frame(reader)                            # the subscribe message
            clients.add(writer)
            while True:                                         # pings ("ping" text) and closes from the engine
                op, data = await read_frame(reader)
                if op == 8:
                    return
                if op == 1 and data == b"ping":
                    writer.write(frame(b"pong", 1))
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            pass
        finally:
            clients.discard(writer)
            writer.close()

    async def tick():
        t0 = float(start) if start else time.time() // 1        # the schedule's first step (real time)
        k, last_note = 0, time.monotonic()
        while True:
            stamp = t0 + k * step
            wait = stamp - time.time()
            if wait > 0:
                await asyncio.sleep(wait)
            packets = market.due(step, stamp)
            for w in list(clients):
                try:
                    w.write(b"".join(frame(p) for p in packets))
                    if w.transport.get_write_buffer_size() > 64 << 20:   # an engine that stopped reading
                        w.close()
                        clients.discard(w)
                except Exception:
                    clients.discard(w)
            k += 1
            if time.monotonic() - last_note >= 10:
                last_note = time.monotonic()
                print(f"sent {market.sent} packets", flush=True)

    async def main():
        srv = await asyncio.start_server(client, "127.0.0.1", port)
        print(f"simulated Angel One stream on ws://127.0.0.1:{port}/ ({n} stocks)", flush=True)
        asyncio.ensure_future(tick())
        async with srv:
            await srv.serve_forever()
    asyncio.run(main())


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--stocks", type=int, default=520)
    ap.add_argument("--rate", type=float, default=1.0, help="multiply every stock's tick rate")
    ap.add_argument("--offset", type=float, default=0.0, help="seconds added to each packet's exchange time")
    ap.add_argument("--start", type=float, default=0.0, help="real time of the schedule's first step (default: now)")
    a = ap.parse_args()
    serve(a.port, a.stocks, a.rate, a.offset, start=a.start or None)
