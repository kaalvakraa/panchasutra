"""CPU of the model work on the 520-stock seed: AI intraday training, SHAP training (each kind), and the drift check."""
import cProfile, io, os, pstats, shutil, sys, time, json
data = "/home/claude/work/cpu/run-models"
shutil.rmtree(data, ignore_errors=True); shutil.copytree("/home/claude/work/cpu/seed520", data)
os.environ["PANCHASUTRA_DATA"] = data
sys.path.insert(0, os.path.dirname(__file__))
import common; common.offline(); common.no_holidays()
from ps import data as D, xai as X, ai_intraday as AI, heal as HEAL
u = json.loads((D.DIR / "universe.json").read_text()); D._UNIV_MEM.update(d=u, until=time.time() + 1e9)
def t(label, fn, prof=False):
    c, w = time.process_time(), time.perf_counter()
    pr = cProfile.Profile() if prof else None
    if pr: pr.enable()
    try:
        fn()
    except Exception as e:
        print("  error:", e)
    if pr: pr.disable()
    print(f"{label}: {time.perf_counter() - w:6.1f} s wall, {time.process_time() - c:6.1f} s CPU", flush=True)
    if pr:
        s = io.StringIO(); pstats.Stats(pr, stream=s).sort_stats("tottime").print_stats(10); print(s.getvalue()[:2500])
t("AI intraday train", lambda: AI.train(log=lambda *a: None), prof=True)
for k in X.KINDS:
    t(f"SHAP train {k}", lambda: X.train(k, log=lambda *a: None), prof=(k == "eod"))
    t(f"drift check {k}", lambda: HEAL.check_drift(k, log=lambda *a: None, retrain=False))
