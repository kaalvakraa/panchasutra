"""Data and scanning under trouble: damaged day files, a wrong clock, a broker that answers late or partly, a used-up allowance."""
import datetime as dt
import urllib.error

import pytest

from lab import brokers as B
from ps import nse2000 as N
from ps import nse_today as T
from sm import market as M
from tests.test_nse2000_start import done, fresh, rows  # noqa: F401
from tests.test_nse_today import DAYS, at, market, run  # noqa: F401

quiet = lambda *a: None


@pytest.mark.parametrize("cut", ["half", "tail", "head"])
def test_a_half_written_day_is_deleted_so_it_is_fetched_again(fresh, cut):  # noqa: F811
    day = dt.date(2026, 12, 24)
    N.put(day, rows(day))
    raw = N._path(day).read_bytes()
    N._path(day).write_bytes({"half": raw[:len(raw) // 2], "tail": raw[:-30], "head": b"PK\x03\x04rubbish"}[cut])
    assert N._read_day(day) is None and N.have() == [] and day in N.missing()


def test_a_run_on_nothing_but_damaged_files_says_so(market):  # noqa: F811
    for d in N.have():
        N._path(d).write_bytes(b"PK\x03\x04rubbish")
    assert N.run(["f:1"], log=quiet)
    done()
    assert "damaged" in N.STATE["error"] and "NoneType" not in N.STATE["error"]


def test_days_asked_for_with_a_wrong_clock_are_asked_for_again(fresh, monkeypatch):  # noqa: F811
    """The clock five days ahead: NSE has no files of days still to come. They must not count as holidays for good."""
    clock = {"now": dt.datetime(2026, 12, 23, 20, 0, tzinfo=M.IST)}
    out = {d for d in DAYS if d <= clock["now"].date()}
    monkeypatch.setattr(M, "now_ist", lambda: clock["now"])

    def get(day):
        if day not in out:
            raise urllib.error.HTTPError("", 404, "", {}, None)
        return day
    monkeypatch.setattr(N.BH, "table", lambda raw, day: rows(day))
    monkeypatch.setattr(N, "WANT", 5)
    N.fetch_days(N.missing(want=5), get=get, log=quiet)
    clock["now"] = dt.datetime(2026, 12, 31, 20, 0, tzinfo=M.IST)
    N.fetch_days(N.missing(want=5), get=get, log=quiet)
    clock["now"] = dt.datetime(2026, 12, 28, 20, 0, tzinfo=M.IST)                       # right again; NSE has the days by now
    assert N.missing(want=5)[:3] == [dt.date(2026, 12, 28), dt.date(2026, 12, 25), dt.date(2026, 12, 24)]
    out |= {dt.date(2026, 12, 28), dt.date(2026, 12, 24)}
    N.fetch_days(N.missing(want=5), get=get, log=quiet)
    assert N.have()[-2:] == [dt.date(2026, 12, 24), dt.date(2026, 12, 28)]
    clock["now"] = dt.datetime(2026, 12, 29, 20, 0, tzinfo=M.IST)
    assert N.missing(want=5)[0] == dt.date(2026, 12, 29)
