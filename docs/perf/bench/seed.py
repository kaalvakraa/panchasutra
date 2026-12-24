"""Make a data folder with 520 made-up stocks: stored bars, the stock list, an Angel One login (fake keys) and the
NSE token list, then one EOD scan and the SHAP models, so the engine starts in its steady state.
    python seed.py /path/to/data [n]"""
import json
import os
import sys
import time

data = sys.argv[1]
n = int(sys.argv[2]) if len(sys.argv) > 2 else 520
os.environ["PANCHASUTRA_DATA"] = data
os.makedirs(data, exist_ok=True)
import common
common.offline()
common.no_holidays()
import pandas as pd
from ps import soak, data as D, store as S, scanner as SC, xai as X
from sm import market as M

syms = [f"SB{i:04d}" for i in range(n)]
t = time.time()
soak.seed_history(syms, "2026-12-22")
print(f"history {time.time()-t:.1f}s", flush=True)
u = {"fno": syms[:220], "cash": syms, "fetched": time.time()}
(D.DIR / "universe.json").write_text(json.dumps(u))
D._UNIV_MEM.update(d=u, until=time.time() + 10**9)
bd = M.DATA / "brokers"
bd.mkdir(parents=True, exist_ok=True)
(bd / "nse.json").write_text(json.dumps({s: [str(100000 + i), ""] for i, s in enumerate(syms)}))
(M.DATA / "settings.json").write_text(json.dumps({"mode": "angel", "angel": {"api_key": "k", "client_code": "c", "mpin": "1234", "totp_secret": "JBSWY3DPEHPK3PXP"}}))
S.init()
t = time.time()
r = SC.scan("eod", save=True, now=pd.Timestamp("2026-12-21 16:20", tz=M.IST), today=pd.Timestamp("2026-12-21").date())
print(f"eod scan {time.time()-t:.1f}s hits={r.get('hits')}", flush=True)
t0, c0 = time.time(), time.process_time()
X.train_due(log=print, force=True)
print(f"xai train wall {time.time()-t0:.1f}s cpu {time.process_time()-c0:.1f}s", flush=True)
