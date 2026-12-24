"""v0.3 part 1, step 2: one batch slot with a duty cycle and an interactive pause, scans that skip when no candle
closed (dirty-bar), and a live-day file that saves only what changed."""
import datetime as dt
import pickle
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from ps import cpu
from sm import market as M


@pytest.fixture(autouse=True)
def balanced(monkeypatch):
    monkeypatch.setattr(cpu, "POLICY", {"mode": "balanced"})
    monkeypatch.setattr(cpu, "_SLOTS", {"busy": 0, "periodic_waiting": 0})


def test_one_batch_job_at_a_time_and_a_scan_goes_before_training():
    order, started = [], threading.Event()

    def bg():
        with cpu.job("train.x", "background") as j:
            started.set()
            for _ in range(30):
                j.gate()
                time.sleep(0.01)
            order.append("bg-done")

    def scan():
        started.wait(2)
        time.sleep(0.05)
        with cpu.job("scan.x", "periodic"):
            order.append("scan")
    a, b = threading.Thread(target=bg), threading.Thread(target=scan)
    a.start(), b.start()
    a.join(10), b.join(10)
    assert order == ["scan", "bg-done"]                       # the scan took the slot at the trainer's next gate
    assert cpu.STATS["scan.x"]["runs"] >= 1 and cpu.STATS["train.x"]["cls"] == "background"


def test_a_job_inside_a_job_shares_its_slot():
    with cpu.job("outer", "periodic"):
        with cpu.job("inner", "background"):                  # would wait forever if it needed a slot of its own
            pass
    assert cpu._SLOTS["busy"] == 0


def test_the_duty_cycle_leaves_the_rest_of_the_time_free(monkeypatch):
    monkeypatch.setattr(cpu, "SLICE", 0.005)
    t0 = time.perf_counter()
    with cpu.job("busy", "background") as j:                 # balanced: background work computes 35% of the time
        for _ in range(40):                                  # 0.2 s of work in 5 ms pieces
            j.gate()
            end = time.perf_counter() + 0.005
            while time.perf_counter() < end:
                pass
    wall = time.perf_counter() - t0
    assert wall > 0.2 / 0.35 * 0.8


def test_full_mode_does_not_hold_batch_work_back(monkeypatch):
    monkeypatch.setattr(cpu, "POLICY", {"mode": "full"})
    monkeypatch.setattr(cpu, "SLICE", 0.005)
    t0 = time.perf_counter()
    with cpu.job("busy", "background") as j:
        end = time.perf_counter() + 0.1
        while time.perf_counter() < end:
            j.gate()
    assert time.perf_counter() - t0 < 0.15 and cpu.slots() == 2


def test_a_request_from_the_screen_pauses_batch_work(monkeypatch):
    monkeypatch.setattr(cpu, "POLICY", {"mode": "full"})
    monkeypatch.setattr(cpu, "SLICE", 0.0)
    monkeypatch.setattr(cpu, "INTERACTIVE_PAUSE", 0.3)
    with cpu.interactive():
        t0 = time.perf_counter()
        with cpu.job("busy", "periodic") as j:
            j.gate()
        assert 0.25 < time.perf_counter() - t0 < 1.0
    assert cpu.INTERACTIVE["n"] == 0


def test_gate_outside_a_job_does_nothing():
    t0 = time.perf_counter()
    for _ in range(1000):
        cpu.gate()
    assert time.perf_counter() - t0 < 0.5


def test_downloads_use_fewer_workers_in_lighter_modes(monkeypatch):
    from ps import data as D
    seen = []

    class Pool:
        def __init__(self, n):
            seen.append(n)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def map(self, fn, xs):
            return []
    monkeypatch.setattr(D, "ThreadPoolExecutor", Pool)
    for mode, want in (("light", 2), ("balanced", 4), ("full", 6)):
        monkeypatch.setattr(cpu, "POLICY", {"mode": mode})
        D.fetch_many(["A"], [("1d", "1mo")], workers=6, log=lambda m: None)
        assert seen[-1] == want


# ---------------------------------------------------------------- dirty-bar scans (design D7)

def t(hh, mm, ss=5):
    return dt.datetime(2026, 12, 22, hh, mm, ss, tzinfo=M.IST)


def test_closed_candle_counts_per_timeframe():
    from ps import scheduler as PSS
    assert PSS.closed_keys(t(10, 20), {"m15", "h1"}) == {"m15": 4, "h1": 1}
    assert PSS.closed_keys(t(10, 25), {"m15"}) == {"m15": 4}
    assert PSS.closed_keys(t(10, 30), {"m15", "m5"}) == {"m15": 5, "m5": 15}
    assert PSS.closed_keys(t(15, 30), {"h1", "m15"}) == {"h1": 7, "m15": 25}      # the short 15:15 hour closes at 15:30


@pytest.fixture
def sched(monkeypatch):
    from ps import scheduler as PSS
    calls = {"full": 0, "carry": []}
    flt = [{"id": 1, "scan": "intraday", "timeframe": "15m"}, {"id": 27, "scan": "intraday", "timeframe": "1h"}]
    monkeypatch.setattr(PSS.SC, "filters", lambda: flt)
    monkeypatch.setattr(PSS.SC, "settings", lambda: {"early_forming": False})
    monkeypatch.setattr(PSS, "_data_ver", lambda: calls.get("ver", 0))
    scans = []

    def run_quiet(kind, log=None):
        calls["full"] += 1
        scans.append({"id": len(scans) + 1, "as_of": "2026-12-22T10:15:05"})
        return {"id": len(scans)}
    monkeypatch.setattr(PSS.SC, "run_quiet", run_quiet)
    monkeypatch.setattr(PSS.S, "latest_scan", lambda kind, day=None: scans[-1] if scans else None)
    monkeypatch.setattr(PSS.SC, "carry", lambda kind, prev, note, now: calls["carry"].append(note) or {"id": prev["id"]})
    monkeypatch.setattr(PSS, "LAST", {"day": None, "keys": None, "ver": None, "id": None})
    return PSS, calls


def test_a_mark_with_no_new_candle_carries_the_last_scan(sched):
    PSS, calls = sched
    PSS._intraday(t(10, 15), log=lambda m: None)
    PSS._intraday(t(10, 20), log=lambda m: None)
    PSS._intraday(t(10, 25), log=lambda m: None)
    assert calls["full"] == 1 and len(calls["carry"]) == 2
    assert calls["carry"][0] == "carried from 10:15 (no new 15m or 1h candle)"
    PSS._intraday(t(10, 30), log=lambda m: None)            # a 15-minute candle closed: scan
    assert calls["full"] == 2


def test_changed_data_or_settings_mean_a_full_scan(sched):
    PSS, calls = sched
    PSS._intraday(t(10, 15), log=lambda m: None)
    calls["ver"] = 1                                          # candles filled in, a setting or a screener changed
    PSS._intraday(t(10, 20), log=lambda m: None)
    assert calls["full"] == 2 and calls["carry"] == []


def test_a_carried_scan_files_the_same_hits_again(monkeypatch, tmp_path):
    from ps import heal as HEAL, scanner as SC, store as S
    monkeypatch.setattr(S, "DB", tmp_path / "ps.db")
    monkeypatch.setattr(S, "_READY", False, raising=False)
    S.init()
    hits = [{"filter_id": 1, "symbol": "TCS", "bias": "bull", "rank_value": 1.0, "is_new": 1, "details": {"close": 1}}]
    stats = [{"symbol": "TCS", "matched": 1, "bull": 1, "bear": 0, "cond_passed": 3, "cond_total": 3, "close": 1.0, "rvol": 1.2, "near": []}]
    sid = S.save_scan("intraday", time.time(), "2026-12-22T10:15:05", "test", hits, stats)
    monkeypatch.setattr(HEAL, "guard_hits", lambda h, kind, now=None: (h, []))
    r = SC.carry("intraday", S.latest_scan("intraday"), "carried from 10:15 (no new 15m candle)", t(10, 20))
    new = S.latest_scan("intraday")
    assert r["carried"] == sid and new["id"] != sid and new["note"].startswith("carried from 10:15")
    h = S.hits(new["id"])
    assert [(x["filter_id"], x["symbol"], x["is_new"]) for x in h] == [(1, "TCS", 0)] and S.stats(new["id"])[0]["matched"] == 1


# ---------------------------------------------------------------- the live day saves only what changed (F12)

def test_the_live_day_appends_changed_minutes_and_reads_back_whole(tmp_path, monkeypatch):
    from ps import live as LIVE
    monkeypatch.setattr(LIVE, "LIVE", tmp_path)
    monkeypatch.setattr(LIVE, "BARS", {})
    monkeypatch.setattr(LIVE, "_DIRTY", set())
    monkeypatch.setattr(LIVE, "_LAST_T", {})
    day = dt.date(2026, 12, 22)
    monkeypatch.setattr(LIVE, "_DAY", {"d": day})
    base = int(t(10, 0, 0).timestamp())
    for i in range(3):
        LIVE.take("A", 100 + i, 1000 + i, base + i * 60 + 5, source="x")
    for k in range(60):                                      # a morning of other stocks
        for i in range(30):
            LIVE.take(f"S{k}", 10 + i, 100 * (i + 1), base - 3600 + i * 60 + 5, source="x")
    LIVE._save()
    assert not (tmp_path / "2026-12-22.log").exists()
    LIVE.take("A", 110, 2000, base + 3 * 60 + 5, source="x")
    LIVE.take("B", 50, 10, base + 3 * 60 + 9, source="x")
    assert LIVE._save_changes() == 2
    LIVE.take("A", 111, 2100, base + 3 * 60 + 30, source="x")
    assert LIVE._save_changes() == 1 and LIVE._save_changes() == 0
    log = (tmp_path / "2026-12-22.log").stat().st_size
    snap = (tmp_path / "2026-12-22.pkl").stat().st_size
    assert log < snap                                        # a few minutes, not the whole day again
    d = LIVE.read_day(day)
    assert d["bars"] == {k: {m: list(v) for m, v in rows.items()} for k, rows in LIVE.BARS.items()}
    with open(tmp_path / "2026-12-22.log", "ab") as f:      # a record cut short by a crash
        f.write(pickle.dumps({"bars": {"A": {1: [1, 1, 1, 1, 1]}}})[:10])
    assert LIVE.read_day(day)["bars"]["A"][base + 180][3] == 111


# ---------------------------------------------------------------- training (F5c)

def test_training_on_a_sample_is_repeatable_and_only_above_the_limit():
    from ps import xai as X
    rng = np.random.default_rng(3)
    Xa = rng.normal(size=(3000, 5))
    y = (Xa[:, 0] + rng.normal(0, 1, 3000) > 0).astype(float)
    a = X.fit(Xa, y, trees=5, max_rows=1000)
    b = X.fit(Xa, y, trees=5, max_rows=1000)
    full = X.fit(Xa, y, trees=5, max_rows=None)
    assert a == b and a != full
    assert X.fit(Xa[:800], y[:800], trees=5, max_rows=1000) == X.fit(Xa[:800], y[:800], trees=5, max_rows=None)


def test_scans_run_at_full_speed_in_every_mode(monkeypatch):
    monkeypatch.setattr(cpu, "POLICY", {"mode": "light"})          # Light: other batch work computes 35% of the time
    monkeypatch.setattr(cpu, "SLICE", 0.005)
    t0 = time.perf_counter()
    with cpu.job("scan.intraday", "periodic", full_speed=True) as j:
        for _ in range(40):
            j.gate()
            end = time.perf_counter() + 0.005
            while time.perf_counter() < end:
                pass
    assert time.perf_counter() - t0 < 0.2 * 1.5                     # no duty-cycle sleeps
    sched = (Path(__file__).resolve().parent.parent / "ps" / "scheduler.py").read_text(encoding="utf-8")
    for name in ("scan.intraday", "scan.intraday.carry", "scan.eod"):
        assert f'cpu.job("{name}", "periodic", full_speed=True)' in sched, name
