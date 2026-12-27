"""NSE cash 2000 on a new installation: nothing is there yet, not even its folder; and the days that come with the setup."""
import datetime as dt
import time
import zipfile

import pytest

from ps import nse2000 as N
from sm import market as M
from tools import nse2000_pack as PACK


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    d = tmp_path / "ps" / "nse2000"                        # not made: as after an installation
    for name, f in (("DIR", d), ("DAYS", d / "days"), ("META", d / "meta.json"), ("RESULT", d / "result.json")):
        monkeypatch.setattr(N, name, f)
    monkeypatch.setattr(M, "now_ist", lambda: dt.datetime(2026, 12, 27, 21, 0, tzinfo=M.IST))
    monkeypatch.setattr(N, "PACE", 0)
    monkeypatch.setattr(N, "_PACK_SEEN", set())
    N._PANEL.update(key=None, p=None)
    N.STATE.update(job=None, done=0, total=0, error=None, text="", cancel=False)
    yield d
    done()


def done():
    end = time.time() + 20
    while N.STATE["job"] and time.time() < end:
        time.sleep(0.02)
    assert N.STATE["job"] is None


def rows(day, n=600):
    return [{"sym": f"S{i}", "series": "EQ", "isin": f"INE{i:09d}", "name": f"S{i} LTD", "open": 100.0, "high": 102.0, "low": 99.0, "close": 101.0, "volume": 1e6, "value": 1e8, "prev": 100.0} for i in range(n)]


def test_the_button_starts_on_a_new_installation(monkeypatch):
    monkeypatch.setattr(N, "WANT", 5)
    monkeypatch.setattr(N, "_get", lambda day: day)
    monkeypatch.setattr(N.BH, "table", lambda raw, day: rows(day))
    monkeypatch.setattr(N, "missing", lambda now=None, want=5: [dt.date(2026, 12, d) for d in (24, 23, 22, 21, 18)])
    assert N.download(log=lambda *a: None) is True
    done()
    assert len(N.have()) == 5 and N.meta()["on"] and N.STATE["error"] is None


def test_a_start_that_fails_does_not_look_like_a_download_for_good(monkeypatch):
    monkeypatch.setattr(N, "_set_meta", lambda **k: (_ for _ in ()).throw(PermissionError("disk")))
    with pytest.raises(PermissionError):
        N.download()
    assert N.STATE["job"] is None


@pytest.fixture
def packed(tmp_path, fresh):
    src = tmp_path / "other"
    (src / "ps" / "nse2000").mkdir(parents=True)
    keep = N.DAYS, N.META
    N.DAYS, N.META = src / "ps" / "nse2000" / "days", src / "ps" / "nse2000" / "meta.json"
    for d in (22, 23, 24):
        N.put(dt.date(2026, 12, d), rows(d))
    N._set_meta(no_file=["2026-11-09"])
    N.DAYS, N.META = keep
    return PACK.pack(src, tmp_path)[0]


def test_the_packed_days_are_there_at_the_first_look(packed, monkeypatch):
    ran = []
    monkeypatch.setenv("PANCHASUTRA_NSE_PACK", str(packed))
    monkeypatch.setattr(N, "run", lambda picks, **k: ran.append(picks))
    N.view()
    done()
    v = N.view()
    assert len(N.have()) == 3 and v["days"] == 3 and N.meta() == {"on": True, "no_file": ["2026-11-09"], "picks": None}
    assert ran and "f:1" in ran[0]                         # the usual things run on them by themselves
    assert N.starter() is False                            # once per start


def test_a_pack_with_other_things_in_it(packed, monkeypatch):
    with zipfile.ZipFile(packed, "a") as z:
        z.writestr("20261221.npz", b"not a day")
        z.writestr("../../evil.npz", b"x")
        z.writestr("20261399.npz.exe", b"x")
    assert N.unpack(packed) == 3
    assert sorted(p.name for p in N.DAYS.iterdir()) == ["20261222.npz", "20261223.npz", "20261224.npz"]


def test_no_pack_and_a_damaged_one(tmp_path, monkeypatch):
    assert N.starter() is False
    bad = tmp_path / "bad.pack"
    bad.write_bytes(b"PK broken")
    monkeypatch.setenv("PANCHASUTRA_NSE_PACK", str(bad))
    assert N.starter(log=lambda *a: None) is True
    done()
    assert "could not be read" in N.STATE["error"] and N.have() == []
