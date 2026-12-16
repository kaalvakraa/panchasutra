"""Market replay: a recorded (here: made-up) trading day played through the live-candle code must give the same
5-minute candles and the same intraday scan results as the day computed offline, also with repeated, late and
out-of-order prices, a broker volume reset and a gap in the stream."""
import gzip

import pandas as pd

from lab import bars as B
from ps import live as LIVE
from ps import replay as R

from helpers import walk

DAY = "2026-12-16"
SYMS = ["RPA", "RPB", "RPC", "RPD"]


def _history():
    base = {}
    for i, s in enumerate(SYMS):
        d = walk(1300, start="2021-12-01", seed=10 + i)
        d = d[d.index < pd.Timestamp(DAY)]
        B.save(s, "1d", d)
        h = walk(700, freq="1h", seed=20 + i, intraday=True)
        B.save(s, "60m", h[h.index.date < pd.Timestamp(DAY).date()])
        m = walk(1500, seed=30 + i, intraday=True)
        B.save(s, "5m", m[m.index.date < pd.Timestamp(DAY).date()])
        base[s] = float(d["close"].iloc[-1])
    return base


def test_replayed_day_matches_the_offline_answer_with_faults():
    base = _history()
    ticks = R.synth_day(SYMS, DAY, seed=3, every=2.0, faults=True, base=base)
    rep = R.check(ticks, DAY, every_n_slots=5)
    assert rep["mismatches"] == []
    assert rep["slots"] == 15 and rep["candles"] > 0


def test_a_late_price_does_not_add_volume_twice_or_move_the_close():
    LIVE._load_day(pd.Timestamp(DAY).date())
    t0 = pd.Timestamp(f"{DAY} 10:00:05", tz="Asia/Kolkata").timestamp()
    LIVE.take("LT", 100.0, 1000, t0)
    LIVE.take("LT", 101.0, 1100, t0 + 10)
    LIVE.take("LT", 99.0, 1050, t0 + 5)            # arrives late
    LIVE.take("LT", 101.5, 1150, t0 + 20)
    b = LIVE.bars_1m("LT").iloc[-1]
    assert b["close"] == 101.5 and b["low"] == 99.0 and b["volume"] == 150


def test_recording_round_trip_and_a_file_cut_short(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "TICKS", tmp_path)
    rec = R.Recorder()
    day = pd.Timestamp(DAY).date()
    rec.add(day, "A", 1.0, 10.0, 5, force=True)
    rec.add(day, "A", 1.0, 10.0, 5, force=True)    # the same price sampled again is not written twice
    rec.add(day, "B", 2.0, 20.0, 7, force=True)
    rec.close()
    assert R.read(tmp_path / f"{DAY}.csv.gz") == [(1.0, "A", 10.0, 5.0), (2.0, "B", 20.0, 7.0)]
    assert R.recordings() == [DAY]
    raw = (tmp_path / f"{DAY}.csv.gz").read_bytes()
    (tmp_path / "cut.csv.gz").write_bytes(raw[:-6])
    assert len(R.read(tmp_path / "cut.csv.gz")) <= 2               # no crash on a half-written file
    with gzip.open(tmp_path / "bad.csv.gz", "wt") as f:
        f.write("1.0,A,10,5\nnot,a,line\n2.0,B\n")
    assert R.read(tmp_path / "bad.csv.gz") == [(1.0, "A", 10.0, 5.0)]


def test_recorder_is_off_unless_switched_on(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "TICKS", tmp_path)
    rec = R.Recorder()
    rec.add(pd.Timestamp(DAY).date(), "A", 1.0, 10.0, 5)
    rec.close()
    assert R.recordings() == []
