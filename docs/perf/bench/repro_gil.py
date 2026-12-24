"""Minimal reproduction: a pandas job in one thread and ~950 WebSocket messages a second received in another.
    python repro_gil.py WS_PORT MODE   (MODE: alone | wsapp | batched)"""
import socket
import struct
import sys
import threading
import time

import numpy as np
import pandas as pd
import psutil
import websocket

port, mode = int(sys.argv[1]), sys.argv[2]
got = {"n": 0}
lock = threading.Lock()
hub = {}


def on_tick(msg):
    tok = msg[2:27].split(b"\x00", 1)[0]
    t_ms, ltp = struct.unpack_from("<qq", msg, 35)
    with lock:
        hub[tok] = (ltp / 100, t_ms)
    got["n"] += 1


def wsapp():
    app = websocket.WebSocketApp(f"ws://127.0.0.1:{port}/", on_open=lambda ws: ws.send("sub"),
                                 on_message=lambda ws, m: on_tick(m))
    app.run_forever(ping_interval=0)


def batched():
    """Read everything that has arrived every 50 ms in one recv, and cut the frames out of the buffer in Python."""
    ws = websocket.create_connection(f"ws://127.0.0.1:{port}/")
    ws.send("sub")
    s = ws.sock
    s.setblocking(False)
    buf = bytearray()
    while True:
        time.sleep(0.05)
        while True:
            try:
                chunk = s.recv(1 << 20)
            except (BlockingIOError, InterruptedError):
                break
            if not chunk:
                return
            buf += chunk
        i = 0
        n = len(buf)
        while n - i >= 2:
            b1 = buf[i + 1] & 0x7F
            h = 2
            if b1 == 126:
                if n - i < 4: break
                b1 = struct.unpack_from(">H", buf, i + 2)[0]; h = 4
            elif b1 == 127:
                if n - i < 10: break
                b1 = struct.unpack_from(">Q", buf, i + 2)[0]; h = 10
            if n - i < h + b1:
                break
            op = buf[i] & 0x0F
            if op == 2:
                on_tick(bytes(buf[i + h:i + h + b1]))
            i += h + b1
        del buf[:i]


def job():
    rng = np.random.default_rng(0)
    idx = pd.date_range("2026-12-22 09:15", periods=120, freq="1min", tz="Asia/Kolkata")
    for k in range(400):
        df = pd.DataFrame(rng.random((120, 5)), index=idx, columns=["open", "high", "low", "close", "volume"])
        r = df.resample("5min").agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
        _ = r[r.index.date == idx[0].date()]
        _ = pd.date_range(idx[0], idx[-1], freq="1min").difference(df.index)


if mode != "alone":
    threading.Thread(target=wsapp if mode == "wsapp" else batched, daemon=True).start()
    time.sleep(2)
p = psutil.Process()
c0, w0, n0 = sum(p.cpu_times()[:2]), time.time(), got["n"]
job()
c1, w1 = sum(p.cpu_times()[:2]), time.time()
print(f"{mode:8s} job wall {w1 - w0:6.2f} s, process CPU {c1 - c0:6.2f} s ({(c1 - c0) / (w1 - w0):.2f} cores), "
      f"messages received {got['n'] - n0} ({(got['n'] - n0) / (w1 - w0):.0f}/s)")
