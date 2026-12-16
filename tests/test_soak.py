"""The full-day soak test itself (a small version; CI runs it with 120 stocks) and its leak verdict."""
from ps import soak as SK


def test_a_small_full_day_runs_clean():
    rep = SK.run(stocks=4, every=20.0, log=lambda *a: None)
    assert rep["scans"] == 75 and rep["ok"], rep["problems"]


def _s(n, mem=100.0, thr=4, h=10, scan=1.0, grow=0.0):
    return [{"slot": str(i), "scan_s": scan, "hits": 0, "mem_mb": mem + grow * i, "threads": thr, "handles": h} for i in range(n)]


def test_the_verdict_catches_a_leak_and_a_slowdown():
    assert SK.verdict(_s(75))["ok"]
    assert "memory grew" in SK.verdict(_s(75, grow=4.0))["problems"][0]
    hs = _s(75)
    for x in hs[-10:]:
        x["handles"] = 80
        x["scan_s"] = 9.0
    probs = " ".join(SK.verdict(hs)["problems"])
    assert "open files" in probs and "slowed" in probs
