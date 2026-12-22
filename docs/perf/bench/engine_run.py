"""Run the real engine (app.serve, as the Flutter app starts it: not --scanner-only) offline, with the Angel One
stream pointed at tickserver.py, and log its CPU use every second and per thread at the end.
    python engine_run.py DATA PORT WS_PORT SECONDS OUT.json [--free] [--scanner-only] [--patch MODULE]"""
import argparse
import importlib
import json
import os
import sys
import threading
import time

ap = argparse.ArgumentParser()
ap.add_argument("data"); ap.add_argument("port", type=int); ap.add_argument("ws_port", type=int)
ap.add_argument("secs", type=float); ap.add_argument("out")
ap.add_argument("--free", action="store_true")
ap.add_argument("--scanner-only", action="store_true")
ap.add_argument("--patch", action="append", default=[], help="a module in bench/ with apply() to run before boot")
ap.add_argument("--offset", type=float, default=0.0, help="seconds to add to the clock (market hours at any time)")
a = ap.parse_args()
os.environ["PANCHASUTRA_DATA"] = a.data
sys.path.insert(0, os.path.dirname(__file__))
import common
common.offline()
common.no_holidays()
import psutil
import clock
clock.shift(a.offset)

import app
from lab import brokers as B
from lab import prices as AN

ang = B.ALL["angel"]
ang.login = lambda k: {"jwt": "j", "feed": "f"}
ang.ws = lambda k, s: (f"ws://127.0.0.1:{a.ws_port}/", [])
if a.free:
    (AN.SETTINGS).write_text(json.dumps({"mode": "free"}))
for p in a.patch:
    importlib.import_module(p).apply()

proc = psutil.Process()
t0 = time.time()
srv = app.serve(a.port, scanner_only=a.scanner_only)
threading.Thread(target=srv.serve_forever, daemon=True, name="http-server").start()
print(f"engine up in {time.time()-t0:.1f}s pid {os.getpid()}", flush=True)
open(a.out + ".ready", "w").write(app.TOKEN)

samples, tsamples = [], []
ct = proc.cpu_times(); u_prev, s_prev = ct.user, ct.system; w_prev = time.time()
end = time.time() + a.secs
k = 0
while time.time() < end:
    time.sleep(1.0)
    ct = proc.cpu_times(); w = time.time()
    samples.append([round(w - t0, 2), round((ct.user - u_prev + ct.system - s_prev) / (w - w_prev), 3), AN.STATUS.get("ticks"),
                    round((ct.system - s_prev) / (w - w_prev), 3)])
    u_prev, s_prev, w_prev = ct.user, ct.system, w
    k += 1
    if k % 10 == 0:
        names = {t.native_id: str(t.native_id) + ":" + t.name + ":" + (getattr(getattr(t, "_target", None), "__module__", "") or "") + "." + (getattr(getattr(t, "_target", None), "__qualname__", "") or "") for t in threading.enumerate()}
        tsamples.append([round(w - t0, 1), {names.get(th.id, str(th.id)): round(th.user_time + th.system_time, 2) for th in proc.threads()}])
names = {t.native_id: t.name for t in threading.enumerate()}
per = sorted(((names.get(th.id, str(th.id)), round(th.user_time + th.system_time, 2)) for th in proc.threads()), key=lambda x: -x[1])
from ps.feed.hub import HUB
rep = {}
for p in a.patch:
    m = importlib.import_module(p)
    if hasattr(m, "report"):
        rep[p] = m.report()
out = {"patch_report": rep, "tsamples": tsamples, "samples": samples, "threads": per, "ticks": AN.STATUS.get("ticks"), "status": AN.STATUS.get("state"),
       "candles": dict(HUB.candles.stats), "push": app.PS and None}
json.dump(out, open(a.out, "w"), indent=0)
print("done", flush=True)
os._exit(0)
