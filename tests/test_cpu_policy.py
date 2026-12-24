"""v0.3 part 1, step 1: a slower engine gives the same results later (event-time watermarks), the engine runs below
normal priority with one maths thread, Market Lab's analytics run only while it is looked at, training waits for a
background window, and an end-of-day retry checks coverage before it scans."""
import datetime as dt
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from lab import demand as DEMAND
from ps import cpu
from ps.feed.candles import CandleBuilder
from ps.feed.hub import FeedHub
from ps.feed.schema import Tick
from sm import market as M

ROOT = Path(__file__).resolve().parent.parent
D0 = dt.datetime(2026, 12, 22, tzinfo=M.IST).timestamp()


def at(hh, mm, ss=0.0):
    return D0 + hh * 3600 + mm * 60 + ss


def tk(sym, p, ts, recv=None, cum=None, src="angel"):
    return Tick(sym, p, exchange_ts=ts, recv_ts=recv if recv is not None else ts + 0.1, cum_volume=cum, source=src, connection_id=f"{src}#1")


# ---------------------------------------------------------------- watermarks (design D6)

class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def test_a_tick_processed_late_still_lands_in_its_candle():
    """The engine was starved for 40 s: the ticks reach the hub late, but by the stream's own clock they are on time."""
    clk = Clock(at(10, 0, 50))
    hub = FeedHub(clock=clk)
    hub.on_tick(tk("A", 100, at(10, 0, 5), recv=at(10, 0, 45)))
    hub.on_tick(tk("B", 50, at(10, 0, 10), recv=at(10, 0, 46)))
    clk.t = at(10, 1, 40)                                    # the PC clock is well past 10:01:02...
    hub.on_tick(tk("A", 101, at(10, 0, 59), recv=at(10, 1, 39)))   # ...but this 10:00 tick is no snapshot: it counts
    assert hub.watermark() == pytest.approx(at(10, 0, 58.5))
    from ps.feed import runtime as RT
    RT_HUB, RT.HUB = RT.HUB, hub
    try:
        RT._close_candles({"day": None})                     # the watermark has not passed 10:01:02: still open
        assert hub.candles.finalised("A") == []
        hub.on_tick(tk("B", 51, at(10, 1, 5), recv=at(10, 1, 41)))
        hub.on_tick(tk("A", 102, at(10, 1, 6), recv=at(10, 1, 41)))
        RT._close_candles({"day": None})
        c = hub.candles.finalised("A")
        assert len(c) == 1 and (c[0].open, c[0].close) == (100, 101)
    finally:
        RT.HUB = RT_HUB


def test_a_snapshot_of_an_old_trade_forms_no_candle():
    clk = Clock(at(11, 0, 30))
    hub = FeedHub(clock=clk)
    hub.on_tick(tk("LIQ", 100, at(11, 0, 29)))
    hub.on_tick(tk("ILLIQ", 30, at(10, 55, 0), recv=at(11, 0, 30)))   # last traded five minutes ago
    hub.candles.advance(at(11, 2, 0))
    assert hub.candles.finalised("ILLIQ") == [] and hub.candles.stats["late_dropped"] == 1


def test_candles_close_a_minute_late_at_most_when_the_watermark_stalls():
    clk = Clock(at(12, 0, 30))
    hub = FeedHub(clock=clk)
    hub.on_tick(tk("A", 100, at(12, 0, 20)))
    from ps.feed import runtime as RT
    RT_HUB, RT.HUB = RT.HUB, hub
    try:
        clk.t = at(12, 1, 30)
        hub.heard("angel#1", "angel")                         # still connected, but no prices
        RT._close_candles({"day": None})
        assert hub.candles.finalised("A") == []
        clk.t = at(12, 2, 3)
        hub.heard("angel#1", "angel")
        RT._close_candles({"day": None})
        assert len(hub.candles.finalised("A")) == 1
    finally:
        RT.HUB = RT_HUB


def test_the_watermark_is_the_slowest_healthy_stream():
    clk = Clock(at(10, 0, 30))
    hub = FeedHub(clock=clk)
    assert hub.watermark() is None
    hub.on_tick(tk("A", 1, at(10, 0, 29), src="angel"))
    hub.on_tick(tk("B", 1, at(10, 0, 20), src="fyers"))
    assert hub.watermark() == pytest.approx(at(10, 0, 19.5))
    clk.t = at(10, 0, 50)                                    # fyers went quiet: no longer healthy, no longer counted
    hub.heard("angel#1", "angel")
    assert hub.watermark() == pytest.approx(at(10, 0, 28.5))


def test_live_bars_count_as_closed_by_the_watermark(monkeypatch):
    from ps import live as LIVE
    monkeypatch.setattr(LIVE, "BARS", {"X": {int(at(10, 0)): [1, 2, 0.5, 1.5, 10], int(at(10, 1)): [1.5, 2, 1, 1.8, 5]}})
    monkeypatch.setattr(LIVE, "_WM", {"t": at(10, 1, 30)})               # the feed has reached 10:01:30...
    monkeypatch.setattr(LIVE.time, "time", lambda: at(10, 2, 40))       # ...though the clock says 10:02:40
    df = LIVE.bars_1m("X", final_only=True)
    assert len(df) == 1                                                  # 10:01 has not closed on the feed's clock
    monkeypatch.setattr(LIVE, "_WM", {"t": at(10, 2, 3)})
    assert len(LIVE.bars_1m("X", final_only=True)) == 2
    monkeypatch.setattr(LIVE, "_WM", {"t": at(9, 50)})                   # a stalled feed: a minute late at most
    assert len(LIVE.bars_1m("X", final_only=True)) == 1
    assert len(LIVE.bars_1m("X", final_only=True, now=at(10, 2, 3))) == 2   # an explicit time is taken as given


def test_the_intraday_scan_waits_for_the_marks_candle_to_seal(monkeypatch):
    from ps import live as LIVE, scheduler as PSS
    monkeypatch.setattr(LIVE, "active", lambda: True)
    now = dt.datetime(2026, 12, 22, 10, 15, 25, tzinfo=M.IST)
    monkeypatch.setattr(LIVE, "_WM", {"t": now.replace(second=0).timestamp() - 3})
    assert PSS._sealed(now) is False
    monkeypatch.setattr(LIVE, "_WM", {"t": now.replace(second=0).timestamp() + 2.5})
    assert PSS._sealed(now) is True
    monkeypatch.setattr(LIVE, "_WM", {"t": 0.0})
    assert PSS._sealed(now.replace(second=55)) is True                   # never later than second 55
    monkeypatch.setattr(LIVE, "active", lambda: False)
    assert PSS._sealed(now) is True                                      # no live feed: nothing to wait for


def test_a_late_square_off_uses_the_1520_price(monkeypatch):
    from ps import live as LIVE, paper as PAPER
    mark = int(dt.datetime(2026, 12, 22, 15, 20, tzinfo=M.IST).timestamp())
    monkeypatch.setattr(LIVE, "BARS", {"TCS": {mark - 60: [10, 11, 9, 10.5, 1], mark: [10.6, 12, 10, 11.9, 1]}})
    late = dt.datetime(2026, 12, 22, 15, 20, 40, tzinfo=M.IST)
    assert PAPER._square_off_live("TCS", late) == (10.6, "15:20 candle")
    monkeypatch.setattr(LIVE, "BARS", {"TCS": {mark - 60: [10, 11, 9, 10.5, 1]}})
    assert PAPER._square_off_live("TCS", late) == (10.5, "15:19 candle")
    monkeypatch.setattr(LIVE, "BARS", {})
    assert PAPER._square_off_live("TCS", late) is None


# ---------------------------------------------------------------- priority and thread caps (D1, D4)

def test_thread_caps_are_forced_over_a_user_setting(monkeypatch):
    monkeypatch.setenv("OMP_NUM_THREADS", "8")
    monkeypatch.delenv("PANCHASUTRA_BLAS_THREADS", raising=False)
    assert cpu.cap_threads() == 1
    assert all(os.environ[k] == "1" for k in cpu.BLAS_VARS)
    monkeypatch.setenv("PANCHASUTRA_BLAS_THREADS", "2")
    assert cpu.cap_threads() == 2 and os.environ["MKL_NUM_THREADS"] == "2"
    monkeypatch.setenv("PANCHASUTRA_BLAS_THREADS", "lots")
    assert cpu.cap_threads() == 1


def test_the_engine_caps_threads_before_anything_imports_numpy():
    src = (ROOT / "engine.py").read_text(encoding="utf-8")
    assert src.index("cpu.cap_threads()") < src.index("from desktop import")
    hook = (ROOT / "packaging" / "rthook_threads.py").read_text(encoding="utf-8")
    assert all(k in hook for k in cpu.BLAS_VARS) and "rthook_threads.py" in (ROOT / "packaging" / "panchasutra.spec").read_text(encoding="utf-8")
    code = ("import os; os.environ['OMP_NUM_THREADS']='16'; from ps import cpu; import sys; "
            "cpu.cap_threads(); assert 'numpy' not in sys.modules, 'ps.cpu loaded numpy'; print(os.environ['OPENBLAS_NUM_THREADS'])")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-400:]
    assert out.stdout.strip() == "1"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows priority classes")
def test_the_engine_runs_below_normal_priority():
    code = "from ps import cpu; st = cpu.boot(); print(cpu.priority_class(), st['priority'], st['job'])"
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-400:]
    cls, *rest = out.stdout.split()
    assert int(cls) == cpu.BELOW_NORMAL_PRIORITY_CLASS and "below" in rest


# ---------------------------------------------------------------- Market Lab on demand (D8)

@pytest.fixture
def lease(monkeypatch):
    monkeypatch.setattr(DEMAND, "STATE", {"until": 0.0, "since": 0.0, "touches": 0})
    return DEMAND


def test_market_lab_pages_take_the_lease_and_the_stock_window_does_not(lease):
    for p in ("/api/sm/live", "/api/horizon", "/api/sector", "/api/tick", "/api/rt/stream", "/api/lab/swing", "/api/sm/replay/dates"):
        assert lease.takes_lease(p), p
    for p in ("/api/sm/quote", "/api/sm/chart", "/api/lab/trades", "/api/research", "/api/ps/status", "/api/ps/live/stream"):
        assert not lease.takes_lease(p), p


def test_the_lease_lasts_90_seconds_and_says_when_it_started(lease):
    assert not lease.wanted(1000)
    assert lease.touch(1000) is True and lease.wanted(1089) and not lease.wanted(1091)
    assert lease.touch(1050) is False and lease.wanted(1139)
    lease.release()
    assert not lease.wanted(1001)


def test_updating_until_the_first_refresh_after_the_lease_starts(lease):
    lease.touch()
    assert lease.updating(last_refresh=0.0)
    assert not lease.updating(last_refresh=time.time() + 1)


def test_a_waiting_loop_wakes_when_the_lease_starts(lease):
    woke = []
    t = threading.Thread(target=lambda: woke.append(lease.wait(5)))
    t.start()
    time.sleep(0.2)
    assert not woke
    lease.touch()
    t.join(2)
    assert woke == [True]


class Stop(BaseException):
    pass


def test_smart_money_does_nothing_until_market_lab_is_looked_at(lease, monkeypatch):
    from sm import feed as F
    calls = []

    def cycle(*a):
        calls.append(a)
        raise Stop()
    for name, fn in (("industries", lambda: {}), ("fno_list", lambda: {}), ("daily_bars", lambda y: None),
                     ("load_daily", lambda *a: {}), ("cycle", cycle), ("vol_loop", lambda log: None)):
        monkeypatch.setattr(F, name, fn)
    t = threading.Thread(target=lambda: _run_until_stop(F.run), daemon=True)
    t.start()
    time.sleep(0.4)
    assert calls == []
    lease.touch()
    t.join(5)
    assert calls and calls[0] == (True, True)


def _run_until_stop(fn):
    try:
        fn(log=lambda m: None)
    except Stop:
        pass


def test_the_swing_scan_reuses_the_last_evenings_result(tmp_path, monkeypatch):
    from lab import swing_live as SW
    monkeypatch.setattr(SW, "LIVE_FILE", tmp_path / "swing_live.json")
    now = dt.datetime(2026, 12, 22, 11, 0, tzinfo=M.IST)
    SW.LIVE_FILE.write_text('{"time": %d, "signals": []}' % dt.datetime(2026, 12, 21, 16, 20, tzinfo=M.IST).timestamp())
    assert SW._saved(now) is not None
    SW.LIVE_FILE.write_text('{"time": %d}' % dt.datetime(2026, 12, 21, 15, 0, tzinfo=M.IST).timestamp())
    assert SW._saved(now) is None
    assert SW._saved(now.replace(hour=17)) is None


# ---------------------------------------------------------------- background windows (D12)

@pytest.mark.parametrize("hh,mm,ok", [(9, 0, True), (9, 30, False), (15, 34, False), (15, 35, True), (20, 0, True)])
def test_training_waits_for_the_close_on_a_trading_day(monkeypatch, hh, mm, ok):
    monkeypatch.setattr(M, "is_trading_day", lambda d: True)
    monkeypatch.setattr(cpu, "idle_seconds", lambda: 5)
    assert cpu.background_allowed(now=dt.datetime(2026, 12, 22, hh, mm, tzinfo=M.IST), mode="balanced") is ok


def test_background_work_may_run_when_asked_idle_full_or_on_holidays(monkeypatch):
    noon = dt.datetime(2026, 12, 22, 12, 0, tzinfo=M.IST)
    monkeypatch.setattr(M, "is_trading_day", lambda d: True)
    monkeypatch.setattr(cpu, "idle_seconds", lambda: 400)
    monkeypatch.setattr(cpu, "system_busy", lambda: 0.2)
    assert cpu.background_allowed(now=noon, mode="balanced")
    monkeypatch.setattr(cpu, "system_busy", lambda: 0.7)                 # away, but the PC is busy with something else
    assert not cpu.background_allowed(now=noon, mode="balanced")
    assert cpu.background_allowed(now=noon, mode="full") and cpu.background_allowed(explicit=True)
    monkeypatch.setattr(M, "is_trading_day", lambda d: False)
    assert cpu.background_allowed(now=noon, mode="light")


def test_the_scheduler_defers_training_to_a_background_window(monkeypatch):
    from ps import scheduler as PSS
    started = []
    monkeypatch.setattr(PSS, "_bg", lambda fn, *a, **k: started.append(fn.__name__))
    monkeypatch.setattr(PSS.D, "universe", lambda: {"fno": [], "cash": []})
    monkeypatch.setattr(PSS.LIVE, "active", lambda: False)
    monkeypatch.setattr(M, "is_trading_day", lambda d: True)
    monkeypatch.setattr(PSS, "_eod_due", lambda now: False)
    noon = dt.datetime(2026, 12, 22, 12, 0, 7, tzinfo=M.IST)
    st = {"done": set(), "filled_day": noon.date(), "eod_tried": 0.0, "u_day": noon.date(), "u": {"fno": [], "cash": []},
          "train_due": True, "deep_due": True, "symbols_day": noon.date()}
    monkeypatch.setattr(cpu, "background_allowed", lambda **k: False)
    PSS.tick(st, noon, log=lambda m: None)
    assert "_train" not in started and st["train_due"]
    monkeypatch.setattr(cpu, "background_allowed", lambda **k: True)
    PSS.tick(st, noon, log=lambda m: None)
    assert "_train" in started and not st["train_due"] and st["deep_due"]      # the deep history needs a broker


def test_the_ai_model_does_not_train_in_market_hours_unasked(monkeypatch):
    from ps import ai_intraday as AI
    monkeypatch.setattr(AI, "load", lambda: None)
    monkeypatch.setattr(cpu, "background_allowed", lambda **k: False)
    monkeypatch.setattr(AI, "train_in_background", lambda **k: pytest.fail("trained in market hours"))
    r = AI.trades_for("TCS")
    assert r["train_now"] and not r["training"] and "Train now" in r["note"]


# ---------------------------------------------------------------- end-of-day retries check coverage first (D12)

def test_an_end_of_day_retry_checks_coverage_before_scanning(monkeypatch):
    from ps import scanner as SC
    u = {"fno": [], "cash": ["A", "B", "C", "D"]}
    scans, refreshed = [], []
    monkeypatch.setattr(SC.D, "universe", lambda: u)
    monkeypatch.setattr(SC.D, "refresh_eod", lambda uu, log=None: refreshed.append(sorted(uu["cash"])))
    monkeypatch.setattr(SC, "scan", lambda *a, **k: scans.append(k) or {"hits": 0})
    monkeypatch.setattr(M, "is_trading_day", lambda d: True)
    now = dt.datetime(2026, 12, 22, 16, 20, tzinfo=M.IST)
    monkeypatch.setattr(M, "now_ist", lambda: now)
    from ps import heal as HEAL
    monkeypatch.setattr(HEAL, "check_eod", lambda *a: None)
    from ps.feed import runtime as RT
    import contextlib
    monkeypatch.setattr(RT, "kind", lambda k: contextlib.nullcontext())
    cover = {"have": 2}
    monkeypatch.setattr(SC.D, "eod_coverage", lambda syms, day: (cover["have"], 4, ["C", "D"][:4 - cover["have"]]))
    monkeypatch.setattr(SC, "EOD_WAIT", {"day": None, "missing": [], "have": 0, "total": 0})
    with pytest.raises(SC.NotOutYet, match="2 of 4"):
        SC.run_now("eod", log=lambda m: None)
    assert scans == [] and refreshed == [["A", "B", "C", "D"]]
    cover["have"] = 4
    from ps import ai_intraday as AI, ledger as LED
    monkeypatch.setattr(AI, "due", lambda *a: False)                 # no training thread outliving the test
    monkeypatch.setattr(LED, "resolve", lambda *a, **k: 0)
    SC.run_now("eod", log=lambda m: None)
    assert refreshed[-1] == ["C", "D"] and len(scans) == 1 and scans[0]["need_today"] is True


def test_coverage_counts_stocks_with_todays_candle(monkeypatch):
    import pandas as pd
    from ps import data as D
    idx = lambda day: pd.DatetimeIndex([pd.Timestamp(day, tz=M.IST)])
    bars = {"A": pd.DataFrame({"close": [1.0]}, index=idx("2026-12-22")), "B": pd.DataFrame({"close": [1.0]}, index=idx("2026-12-21")), "C": None}
    monkeypatch.setattr(D, "_load", lambda s, tf: bars.get(s))
    assert D.eod_coverage(["A", "B", "C"], dt.date(2026, 12, 22)) == (1, 2, ["B"])
