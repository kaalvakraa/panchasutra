"""CPU of the routes the app polls, called in-process on the 520-stock seed (no live feed)."""
import os, shutil, sys, time, json
data = "/home/claude/work/cpu/run-routes"
shutil.rmtree(data, ignore_errors=True); shutil.copytree("/home/claude/work/cpu/seed520", data)
os.environ["PANCHASUTRA_DATA"] = data
sys.path.insert(0, os.path.dirname(__file__))
import common; common.offline(); common.no_holidays()
from ps import api as PS, data as D, store as S
from lab import prices as AN
u = json.loads((D.DIR / "universe.json").read_text()); D._UNIV_MEM.update(d=u, until=time.time() + 1e9)
S.init()
for path, q in (("/api/ps/status", {}), ("/api/ps/health", {}), ("/api/ps/live", {}), ("/api/ps/score", {"kind": "eod"}),
                ("/api/ps/score", {"kind": "combined"}), ("/api/ps/scan", {"kind": "eod"}), ("/api/ps/paper", {}),
                ("/api/ps/quotes", {"symbols": ",".join(f"SB{i:04d}" for i in range(200))})):
    ts = []
    for i in range(6):
        c = time.process_time(); out = PS.get(path, q); ts.append(time.process_time() - c)
    b = len(json.dumps(out, default=str))
    print(f"{path:18s} {str(q)[:24]:26s} first {ts[0]*1000:7.1f} ms CPU, then {sorted(ts[1:])[2]*1000:7.1f} ms; {b/1024:7.1f} KB JSON")
c = time.process_time()
for i in range(20): AN.public_status()
print(f"/api/rt/status {((time.process_time()-c)/20)*1000:.2f} ms")
