"""Today's candles from the broker: a download cut short (a new login) goes on with the stocks still missing."""
import datetime as dt

import pytest

from ps import brokerdata as BD
from ps import scheduler as SCH
from sm import market as M

NOW = dt.datetime(2026, 12, 23, 11, 0, tzinfo=M.IST)


@pytest.fixture
def fill(tmp_path, monkeypatch):
    monkeypatch.setattr(BD, "USAGE", tmp_path / "usage.json")
    monkeypatch.setattr(BD, "STATE", {**BD.STATE, "running": False, "retry_at": None})
    monkeypatch.setattr(M, "now_ist", lambda: NOW)
    asked = []

    def run(down=()):
        def history(sym, tf, a, b):
            if sym in down:
                raise LookupError("no broker history")
            asked.append(sym)
            return [[a, 1, 1, 1, 1, 1]]
        return BD.fill_today(["A", "B", "C"], log=lambda m: None, history=history, budget=(100, 100), save=lambda *a: None, now=NOW)
    return run, asked


def test_a_cut_short_download_goes_on_with_the_rest(fill):
    run, asked = fill
    assert run(down=("B", "C")) == 1 and BD.STATE["retry_at"]
    assert run() == 2 and asked == ["A", "B", "C"]


def test_the_scheduler_starts_it_again_only_when_due(fill, monkeypatch):
    started = []
    monkeypatch.setattr(SCH, "_bg", lambda fn, *a, **k: started.append(fn))
    monkeypatch.setattr(SCH.LIVE, "active", lambda: True)
    monkeypatch.setattr(SCH, "scanning_on", lambda: False)
    monkeypatch.setattr(SCH, "_eod_due", lambda now: False)
    st = {"done": set(), "filled_day": NOW.date(), "eod_tried": 0.0, "u_day": NOW.date(), "u": {}, "symbols_day": NOW.date()}
    tick = lambda t: SCH.tick(st, NOW, log=lambda m: None, clock=lambda: t)
    tick(1000)
    assert started == []                       # finished: once a day is enough
    BD.STATE["retry_at"] = 1100
    tick(1099)
    assert started == []
    tick(1100)
    tick(1105)
    assert started == [SCH._broker_fill]       # once, not every five seconds
