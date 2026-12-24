"""What the app's screens ask for while open, from a separate process: the push channel (SSE) for N symbols, the
status every 3 s, and optionally Market Lab's dashboard (its SSE plus /api/tick 1 s, /api/sm/live 4 s, /api/lab/swing
30 s) and the stock window (/api/sm/quote every 1 s).
    python clients.py PORT TOKEN SECONDS --sse 200 [--lab] [--stockwin SYM]"""
import argparse
import http.client
import json
import threading
import time

ap = argparse.ArgumentParser()
ap.add_argument("port", type=int); ap.add_argument("token"); ap.add_argument("secs", type=float)
ap.add_argument("--sse", type=int, default=200)
ap.add_argument("--sse2", type=int, default=0, help="a second push connection (two screens)")
ap.add_argument("--lab", action="store_true")
ap.add_argument("--stockwin")
ap.add_argument("--status", type=float, default=3.0)
a = ap.parse_args()
H = {"X-Panchasutra-Token": a.token, "Accept-Encoding": "gzip"}
syms = [f"SB{i:04d}" for i in range(520)]
stats = {"sse_msgs": 0, "sse_bytes": 0, "rt_msgs": 0, "rt_bytes": 0, "gets": 0, "errors": 0}
end = time.time() + a.secs


def sse(path, key):
    c = http.client.HTTPConnection("127.0.0.1", a.port, timeout=30)
    c.request("GET", path, headers={**H, "Accept": "text/event-stream"})
    r = c.getresponse()
    while time.time() < end:
        line = r.fp.readline()
        if not line:
            break
        if line.startswith(b"data:"):
            stats[key + "_msgs"] += 1
            stats[key + "_bytes"] += len(line)


def poll(path, every):
    c = http.client.HTTPConnection("127.0.0.1", a.port, timeout=60)
    while time.time() < end:
        t = time.time()
        try:
            c.request("GET", path, headers=H)
            c.getresponse().read()
            stats["gets"] += 1
        except Exception:
            stats["errors"] += 1
            c = http.client.HTTPConnection("127.0.0.1", a.port, timeout=60)
        time.sleep(max(0.0, every - (time.time() - t)))


th = []
if a.sse:
    th.append(threading.Thread(target=sse, args=("/api/ps/live/stream?symbols=" + ",".join(syms[:a.sse]), "sse"), daemon=True))
if a.sse2:
    th.append(threading.Thread(target=sse, args=("/api/ps/live/stream?symbols=" + ",".join(syms[-a.sse2:]), "sse"), daemon=True))
if a.status:
    th.append(threading.Thread(target=poll, args=("/api/ps/status", a.status), daemon=True))
if a.lab:
    th.append(threading.Thread(target=sse, args=("/api/rt/stream", "rt"), daemon=True))
    th.append(threading.Thread(target=poll, args=("/api/tick?syms=" + ",".join(syms[:60]), 1.0), daemon=True))
    th.append(threading.Thread(target=poll, args=("/api/sm/live", 4.0), daemon=True))
    th.append(threading.Thread(target=poll, args=("/api/lab/swing", 30.0), daemon=True))
if a.stockwin:
    th.append(threading.Thread(target=poll, args=(f"/api/sm/quote?sym={a.stockwin}", 1.0), daemon=True))
for t in th:
    t.start()
while time.time() < end:
    time.sleep(1)
print(json.dumps(stats))
