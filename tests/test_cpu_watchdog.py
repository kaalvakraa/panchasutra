"""v0.3 part 1, steps 4 and 5: the app tells the engine what it is (visible, minimised, in the tray), Market Lab's
lease and efficiency mode follow it, and the watchdog steps the performance mode down when the app runs hot."""
import datetime as dt

import pytest

from lab import demand as DEMAND
from ps import api as API, cpu
from sm import market as M


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(cpu, "WD", {"step": None, "since": 0.0, "until": None, "pinned_day": None, "samples": [], "why": "",
                                   "started": 0.0, "last": {}, "hold_down": False})
    monkeypatch.setattr(cpu, "POLICY", {"mode": None})
    monkeypatch.setattr(cpu, "USER", {"t": 0.0})
    monkeypatch.setattr(cpu, "INTERACTIVE", {"n": 0})
    monkeypatch.setattr(cpu, "eco_qos", lambda state: cpu.STATE.__setitem__("eco_qos", state) or True)
    monkeypatch.setattr(DEMAND, "STATE", {"until": 0.0, "since": 0.0, "touches": 0})


def test_the_app_holds_market_labs_lease_only_while_it_is_seen(monkeypatch):
    monkeypatch.setattr(cpu, "market_hours", lambda now=None: True)
    API.client({"ui": "visible", "lab": True})
    assert DEMAND.wanted()
    API.client({"ui": "minimized"})
    assert not DEMAND.wanted()
    API.client({"ui": "visible", "lab": True})
    API.client({"ui": "visible", "lab": False})                 # another section is in front
    assert not DEMAND.wanted()
    with pytest.raises(ValueError):
        API.client({"ui": "fullscreen"})


@pytest.mark.parametrize("ui,market,mode,want", [
    ("visible", True, "balanced", False), ("unfocused", True, "balanced", False), ("minimized", True, "balanced", True),
    ("tray", True, "light", True), ("visible", False, "balanced", True), ("visible", True, "light", False),
    ("tray", False, "full", False), ("locked", True, "full", False)])
def test_efficiency_mode_is_off_only_while_prices_are_watched(monkeypatch, ui, market, mode, want):
    monkeypatch.setattr(cpu, "market_hours", lambda now=None: market)
    assert cpu.eco_policy(ui, mode_=mode) is want


def test_battery_saver_runs_as_light(monkeypatch):
    monkeypatch.setattr(cpu.SC if hasattr(cpu, "SC") else __import__("ps.scanner", fromlist=["x"]), "settings",
                        lambda: {"performance": "full", "perf_battery_light": True})
    assert cpu.mode() == "full"
    API.client({"ui": "visible", "saver": True})
    assert cpu.mode() == "light"


def samples(app, n, system=None):
    return [{"app": app, "engine": app, "system": system} for _ in range(n)]


def test_balanced_steps_down_after_a_minute_of_heavy_use():
    L = 8                                                       # 8 logical processors: Balanced trips at 1.5 cores
    assert cpu.decide(samples(1.6, 59), "balanced", "balanced", L, now=1000)[0] == "balanced"
    lvl, why = cpu.decide(samples(1.6, 60), "balanced", "balanced", L, now=1000)
    assert lvl == "light" and "1.60 cores for 60 s" in why
    assert cpu.decide(samples(1.6, 59) + samples(1.0, 1), "balanced", "balanced", L, now=1000)[0] == "balanced"


def test_balanced_steps_down_when_someone_else_needs_the_pc():
    L = 4
    lvl, why = cpu.decide(samples(0.7, 30, system=3.8), "balanced", "balanced", L, now=1000)
    assert lvl == "light" and "busy" in why
    assert cpu.decide(samples(0.3, 30, system=3.8), "balanced", "balanced", L, now=1000)[0] == "balanced"


def test_full_needs_two_minutes_and_a_bigger_share():
    assert cpu.decide(samples(2.9, 200), "full", "full", 8, now=1000)[0] == "full"
    assert cpu.decide(samples(3.1, 120), "full", "full", 8, now=1000)[0] == "balanced"


def test_ten_minutes_at_each_level_then_back_up_when_quiet():
    cpu.WD["since"] = 1000
    assert cpu.decide(samples(2.0, 600), "light", "balanced", 8, now=1300)[0] == "light"      # held for 10 minutes
    assert cpu.decide(samples(0.2, 600), "light", "balanced", 8, now=1601)[0] == "balanced"   # quiet: back up
    assert cpu.decide(samples(0.2, 600), "balanced", "balanced", 8, now=1700)[0] == "balanced"  # never above your choice


def test_the_cap_is_the_last_step_and_never_while_hidden():
    assert cpu.decide(samples(1.0, 60), "light", "light", 8, now=1000, ui="visible")[0] == "light+cap"
    assert cpu.decide(samples(1.0, 60), "light", "light", 8, now=1000, ui="tray")[0] == "light"


def test_the_watchdog_waits_and_steps_aside_for_your_own_work(monkeypatch):
    import time
    from ps import scanner as SC
    monkeypatch.setattr(SC, "settings", lambda: {"performance": "balanced", "perf_auto": True})
    cpu.WD["samples"] = samples(2.0, 70)
    cpu.WD["started"] = time.time() - 10                        # the first five minutes: nothing
    assert cpu.step_once(log=lambda m: None, logical=8) is None
    cpu.WD["started"] = time.time() - 400
    cpu.user_action()                                           # you pressed Run now
    assert cpu.step_once(log=lambda m: None, logical=8) is None
    cpu.USER["t"] = 0.0
    assert cpu.step_once(log=lambda m: None, logical=8) == "light"
    assert cpu.WD["step"] == "light" and cpu.mode() == "light"
    st = cpu.undo()
    assert st["step"] is None and cpu.mode() == "balanced" and cpu.step_once(log=lambda m: None, logical=8) is None


def test_the_test_load_needs_a_test_run(monkeypatch):
    from ps import clock
    monkeypatch.setattr(clock, "TEST", False)
    with pytest.raises(PermissionError):
        cpu.burn(1, 1)
    with pytest.raises(ValueError):
        API.post("/api/ps/debug/burn", {"cores": 1, "s": 1})


def test_performance_settings_are_checked():
    with pytest.raises(ValueError):
        API.post("/api/ps/settings", {"performance": "turbo"})
    with pytest.raises(ValueError):
        API.post("/api/ps/settings", {"perf_auto": "yes"})


def test_the_status_says_the_mode_in_effect():
    line = API._perf_line()
    assert line["mode"] in ("light", "balanced", "full") and "step" in line
    st = cpu.status()
    assert {"mode", "step", "priority", "eco_qos", "blas_threads", "jobs", "now"} <= set(st)


def test_a_starved_feed_gets_normal_priority_until_it_catches_up(monkeypatch):
    calls = []
    monkeypatch.setattr(cpu, "priority", lambda cls: calls.append(cls) or True)
    monkeypatch.setattr(cpu, "LAG", {"behind": 0, "ok": 0, "raised": False})
    for _ in range(2):
        cpu.feed_guard(log=lambda m: None, lag=12.0)
    assert calls == []                                          # a blip is not enough
    cpu.feed_guard(log=lambda m: None, lag=12.0)
    assert calls == [cpu.NORMAL_PRIORITY_CLASS]
    for _ in range(59):
        cpu.feed_guard(log=lambda m: None, lag=0.3)
    assert calls == [cpu.NORMAL_PRIORITY_CLASS]
    cpu.feed_guard(log=lambda m: None, lag=0.3)                 # a minute caught up: below normal again
    assert calls == [cpu.NORMAL_PRIORITY_CLASS, cpu.BELOW_NORMAL_PRIORITY_CLASS]
