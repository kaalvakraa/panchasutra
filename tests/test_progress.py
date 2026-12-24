"""The progress list the app shows as a bar with a percentage."""
from ps import api as A
from ps import data as D
from ps import nse as N
from ps import scanner as SC
from ps import xai as X


def test_jobs_report_done_total_and_percent():
    assert A.jobs() == []
    D.STATE.update(running=True, progress="Downloading price history (first run)", done=50, total=200)
    N.STATE.update(running=True, ok=9, failed=1, total=40)
    SC.RUNNING["eod"] = True
    SC.PROGRESS["eod"].update(done=300, total=600)
    X.STATE.update(training="eod", done=7, total=10)
    try:
        j = {x["id"]: x for x in A.jobs()}
        assert j["download"]["percent"] == 25 and j["download"]["label"].startswith("Downloading")
        assert j["nse"]["percent"] == 25
        assert j["scan-eod"]["percent"] == 50
        assert j["train"]["percent"] == 70
        assert "jobs" in A.get("/api/ps/progress", {})
    finally:
        D.STATE.update(running=False)
        N.STATE.update(running=False)
        SC.RUNNING["eod"] = False
        X.STATE.update(training=None, done=0, total=0)


def test_scan_counts_stocks_as_it_goes():
    import numpy as np
    import pandas as pd
    from ps import indicators as I
    idx = pd.date_range("2025-01-01", periods=300, freq="B", tz="Asia/Kolkata")
    c = 100 + np.cumsum(np.random.default_rng(3).normal(size=300))
    df = pd.DataFrame({"open": c, "high": c + 1, "low": c - 1, "close": c, "volume": 1e5}, index=idx)
    t = I.build(df, intraday=False)
    u = {"fno": ["AAA", "BBB"], "cash": ["AAA", "BBB", "CCC"]}
    SC.scan("eod", frames_fn=lambda s, tfs: {tf: t for tf in tfs}, universe=u, save=False)
    assert SC.PROGRESS["eod"] == {"done": 3, "total": 3}
