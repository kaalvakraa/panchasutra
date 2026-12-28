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
