"""A local stand-in for Angel One's market-data WebSocket: binary SmartAPI quote packets (mode 2, 123 bytes) for N
stocks at realistic rates (liquid stocks several ticks a second, illiquid ones every few seconds), about 1,000 a
second for 520 stocks, like ps/feed/sim.py. Runs in its own process so its CPU is not counted.
    python tickserver.py PORT N"""
import asyncio
import random
import struct
import sys
import time

import websockets

port, n = int(sys.argv[1]), int(sys.argv[2])
rate_mult = float(sys.argv[3]) if len(sys.argv) > 3 else 1.0
OFFSET = float(sys.argv[4]) if len(sys.argv) > 4 else 0.0
rng = random.Random(7)
toks = [str(100000 + i) for i in range(n)]
price = [100 + rng.random() * 2000 for _ in range(n)]
cum = [0] * n
rate = [rng.choice((0.3, 0.8, 2.0, 4.0)) * rate_mult for _ in range(n)]


def packet(i):
    p = price[i] * (1 + rng.gauss(0, 0.0004))
    price[i] = max(1.0, round(p, 2))
    cum[i] += rng.randint(1, 500)
    b = bytearray(123)
    b[0] = 2
    tb = toks[i].encode()
    b[2:2 + len(tb)] = tb
    struct.pack_into("<qq", b, 35, int((time.time() + OFFSET) * 1000), int(price[i] * 100))
    struct.pack_into("<q", b, 67, cum[i])
    pp = int(price[i] * 100)
    struct.pack_into("<qqqq", b, 91, pp, pp + 500, pp - 500, pp - 100)
    return bytes(b)


async def handler(ws):
    try:
        await ws.recv()                       # the subscribe message
    except Exception:
        return
    step = 0.02
    nxt = time.time()
    acc = [0.0] * n
    while True:
        for i in range(n):
            acc[i] += rate[i] * step
            while acc[i] >= 1.0:
                acc[i] -= 1.0
                await ws.send(packet(i))
        nxt += step
        await asyncio.sleep(max(0.0, nxt - time.time()))


async def main():
    async with websockets.serve(handler, "127.0.0.1", port, max_queue=None, compression=None):
        await asyncio.Future()

asyncio.run(main())
