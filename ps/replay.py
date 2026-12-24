"""Market replay: record a trading day's prices exactly as the app receives them, and play a recorded day back.

Recording (Settings > "Record today's prices for replay", off by default): every price the live candles take from
your broker is written to data/ps/ticks/<day>.csv.gz as `time,symbol,price,day_volume`, in the order it arrived.
A busy day with a few hundred streamed stocks is roughly 50-100 MB.

Replay (`python -m ps.replay data/ps/ticks/2026-12-16.csv.gz --speed 20`) feeds the recorded prices into the same
live-candle code, at the given speed or as fast as possible, runs the intraday scan at every 5-minute mark and
checks every candle and every scan result against the same day computed offline straight from the recording. With
no recording, `--synthetic` makes up a day (a random walk per stock, one price a second, with optional faults:
repeated, late and out-of-order prices, a broker volume reset and a stream gap).
"""
import argparse
import csv
import gzip
import threading
import time
import zlib
from pathlib import Path

import numpy as np
import pandas as pd

from sm import market as M

from .data import DIR

TICKS = DIR / "ticks"


# ----------------------------------------------------------------------------- recording
class Recorder:
    def __init__(self):
        self._lock = threading.Lock()
        self._f = None
        self._day = None
        self._last = {}
        self._n = 0
        self._on = (False, 0.0)

    def enabled(self):
        on, until = self._on
        if time.time() < until:
            return on
        try:
            from . import scanner as SC
            on = bool(SC.settings().get("record_ticks"))
        except Exception:
            on = False
        self._on = (on, time.time() + 10)             # the setting is read at most every 10 seconds
        return on

    def add(self, day, sym, t, ltp, vol, force=False):
        if not (force or self.enabled()) or not ltp:
            return
        key = (t, ltp, vol)
        with self._lock:
            if self._last.get(sym) == key:
                return
            self._last[sym] = key
            if self._day != day:
                self._close()
                TICKS.mkdir(parents=True, exist_ok=True)
                self._f = gzip.open(_next_part(TICKS / f"{day.isoformat()}.csv.gz"), "at", newline="")
                self._day = day
            self._f.write(f"{t:.3f},{sym},{ltp},{vol or 0}\n")
            self._n += 1
            if self._n % 5000 == 0:
                self._f.flush()

    def _close(self):
        if self._f is not None:
            self._f.close()
        self._f, self._day = None, None

    def close(self):
        with self._lock:
            self._close()


def parts(path):
    """A day's recording, in order: <day>.csv.gz, then <day>.2.csv.gz ... one more each time the app was started again."""
    path = Path(path)
    day = path.name.removesuffix(".csv.gz")
    more = sorted((int(p.name.split(".")[1]), p) for p in path.parent.glob(f"{day}.*.csv.gz") if p.name.split(".")[1].isdigit()) if "." not in day else []
    return [path] + [p for _, p in more]


def _next_part(path):
    """A new file when the day already has one: adding to a file the app left unfinished makes the rest unreadable."""
    if not path.exists():
        return path
    last = parts(path)[-1]
    n = 1 if last == path else int(last.name.split(".")[1])
    return path.with_name(path.name.replace(".csv.gz", f".{n + 1}.csv.gz"))


RECORDER = Recorder()


def recordings():
    return sorted({p.name.split(".")[0] for p in TICKS.glob("*.csv.gz")}) if TICKS.exists() else []


def read(path):
    """[(t, sym, ltp, vol), ...] in the order they arrived. A file cut short (the app closed mid-write) is read up
    to the last whole line."""
    out = []
    for p in parts(path):
        try:
            with gzip.open(p, "rt", newline="") as f:
                for row in csv.reader(f):
                    if len(row) == 4:
                        try:
                            out.append((float(row[0]), row[1], float(row[2]), float(row[3])))
                        except ValueError:
                            pass
        except (EOFError, OSError, zlib.error):
            pass
    return out


def write(path, ticks):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", newline="") as f:
        for t, s, p, v in ticks:
            f.write(f"{t:.3f},{s},{p},{v}\n")


# ----------------------------------------------------------------------------- a made-up day
def synth_day(symbols, day, seed=0, every=1.0, faults=False, start="09:15", end="15:30", base=None):
    """One price per stock every `every` seconds from 09:15 to 15:30 IST. With faults: repeated prices, late
    (out-of-order) prices, a broker volume reset for one stock at 12:00 and a 3-minute stream gap at 13:00."""
    rng = np.random.default_rng(seed)
    t0 = pd.Timestamp(f"{day} {start}", tz=M.IST).timestamp()
    t1 = pd.Timestamp(f"{day} {end}", tz=M.IST).timestamp()
    times = np.arange(t0, t1, every)
    ticks = []
    for i, s in enumerate(symbols):
        b = (base or {}).get(s, 100.0 + 10 * i)
        drift = rng.normal(0, 0.00002)
        px = b * np.exp(np.cumsum(rng.normal(drift, 0.0004, len(times))))
        vol = np.cumsum(rng.integers(0, 400, len(times))).astype(float)
        for t, p, v in zip(times, px, vol):
            ticks.append((float(t + rng.uniform(0, every * 0.9)), s, round(float(p), 2), float(v)))
    ticks.sort(key=lambda x: x[0])
    if faults:
        gap0 = pd.Timestamp(f"{day} 13:00", tz=M.IST).timestamp()
        ticks = [x for x in ticks if not gap0 <= x[0] < gap0 + 180]
        noon = pd.Timestamp(f"{day} 12:00", tz=M.IST).timestamp()
        reset = symbols[0]
        base_v = None
        out = []
        for x in ticks:
            if x[1] == reset and x[0] >= noon:
                if base_v is None:
                    base_v = x[3]
                x = (x[0], x[1], x[2], x[3] - base_v)
            out.append(x)
        ticks = out
        out = []
        for j, x in enumerate(ticks):
            out.append(x)
            r = rng.random()
            if r < 0.02:
                out.append(x)                                     # repeated
            elif r < 0.03 and j > 50:
                old = ticks[j - int(rng.integers(5, 50))]
                out.append(old)                                   # an older price arriving late
        ticks = out
    return ticks


# ----------------------------------------------------------------------------- the offline answer
def offline_1m(ticks):
    """{sym: 1-minute bars} computed straight from a list of prices, independently of the live code: sorted by time,
    repeats dropped, volume from the rise of the day volume (a drop starts a new count)."""
    if not ticks:
        return {}
    df = pd.DataFrame(ticks, columns=["t", "sym", "ltp", "vol"])
    df["seq"] = np.arange(len(df))
    out = {}
    for sym, g in df.groupby("sym", sort=False):
        g = g[g["ltp"] > 0]
        # a price older than one already seen arrived late: it can widen its minute's range but not set the close,
        # the open or the volume (that is what the app saw in that order)
        newest = g["t"].cummax().shift(fill_value=-np.inf)
        late = g["t"] < newest
        main = g[~late]
        v = main["vol"].to_numpy()
        dv = np.zeros(len(v))
        pos = np.flatnonzero(v > 0)                   # a price with no day volume leaves the count alone
        if len(pos) > 1:
            d = np.diff(v[pos])
            dv[pos[1:]] = np.where(d >= 0, d, 0.0)
        m = (main["t"] // 60 * 60).astype("int64").to_numpy()
        frame = pd.DataFrame({"m": m, "ltp": main["ltp"].to_numpy(), "dv": dv})
        agg = frame.groupby("m", sort=True).agg(open=("ltp", "first"), high=("ltp", "max"), low=("ltp", "min"),
                                                close=("ltp", "last"), volume=("dv", "sum"))
        lt = g[late]
        if len(lt):
            lm = (lt["t"] // 60 * 60).astype("int64")
            for mm, p in zip(lm, lt["ltp"]):
                if mm in agg.index:
                    agg.at[mm, "high"] = max(agg.at[mm, "high"], p)
                    agg.at[mm, "low"] = min(agg.at[mm, "low"], p)
        agg.index = pd.to_datetime(agg.index, unit="s", utc=True).tz_convert(M.IST)
        agg.index.name = None
        out[sym] = agg.astype(float)
    return out


# ----------------------------------------------------------------------------- replay
def _slots(day):
    out = []
    t = pd.Timestamp(f"{day} 09:20:15", tz=M.IST)
    while t <= pd.Timestamp(f"{day} 15:30:15", tz=M.IST):
        out.append(t.timestamp())
        t += pd.Timedelta(minutes=5)
    return out


def replay(ticks, day, on_slot=None, speed=None, slots=None, take=None):
    """Feed recorded prices into the live candles in the order they arrived. `on_slot(slot_time, upto)` is called
    at every 5-minute scan mark with the number of prices taken so far. `speed`: play at that many times real
    time (None = as fast as possible)."""
    from . import live as LIVE
    day = pd.Timestamp(day).date()
    with LIVE._LOCK:
        LIVE.BARS.clear()
        LIVE._LAST_VOL.clear()
        LIVE._LAST_T.clear()
        LIVE._DAY["d"] = day
    marks = list(slots if slots is not None else _slots(day))
    started, t_first = time.time(), ticks[0][0] if ticks else 0
    clock = t_first
    for i, (t, sym, ltp, vol) in enumerate(ticks):
        clock = max(clock, t)
        while marks and clock >= marks[0]:
            if on_slot:
                on_slot(marks[0], i)
            marks.pop(0)
        if speed:
            wait = (clock - t_first) / speed - (time.time() - started)
            if wait > 0:
                time.sleep(min(wait, 1.0))
        (take or LIVE.take)(sym, ltp, vol, t)
    for mk in marks:
        if mk <= clock + 300 and on_slot:
            on_slot(mk, len(ticks))


def check(ticks, day, symbols=None, every_n_slots=1, universe=None, log=print):
    """Replay `ticks` and, at each scan mark, compare the live 5-minute candles and the intraday scan with the same
    computed offline from the prices received so far. Returns a report dict; report["mismatches"] lists any
    difference (empty means the live code and the offline answer agree everywhere)."""
    from . import data as D
    from . import live as LIVE
    from . import scanner as SC
    day = pd.Timestamp(day).date()
    syms = sorted(symbols or {s for _, s, _, _ in ticks})
    u = universe or {"cash": syms, "fno": syms, "indices": []}
    rep = {"slots": 0, "candles": 0, "scans": 0, "hits": 0, "mismatches": [], "seconds": 0.0}
    t_start = time.time()
    count = {"n": 0}

    def on_slot(slot, upto):
        count["n"] += 1
        if (count["n"] - 1) % every_n_slots:
            return
        rep["slots"] += 1
        truth = offline_1m(ticks[:upto])
        for s in syms:
            lv, of = LIVE.bars_1m(s), truth.get(s)
            a, b = D.intraday_5m(s, lv), D.intraday_5m(s, of)
            if (a is None) != (b is None) or (a is not None and (len(a) != len(b) or not np.allclose(a.to_numpy(), b.to_numpy(), equal_nan=True))):
                rep["mismatches"].append({"slot": _hm(slot), "symbol": s, "what": "5-minute candles"})
            elif a is not None:
                rep["candles"] += len(a[a.index.date == day])
        live_r = SC.scan("intraday", frames_fn=lambda s, tfs: D.frames(s, tfs, live_1m=LIVE.bars_1m(s), today=day),
                         universe=u, today=day, save=False, now=pd.Timestamp(slot, unit="s", tz="UTC"))
        off_r = SC.scan("intraday", frames_fn=lambda s, tfs: D.frames(s, tfs, live_1m=truth.get(s), today=day),
                        universe=u, today=day, save=False, now=pd.Timestamp(slot, unit="s", tz="UTC"))
        rep["scans"] += 1
        key = lambda r: sorted((h["filter_id"], h["symbol"]) for h in r["hits"])
        rep["hits"] += len(live_r["hits"])
        if key(live_r) != key(off_r):
            rep["mismatches"].append({"slot": _hm(slot), "what": "scan hits", "live": key(live_r), "offline": key(off_r)})
        st = lambda r: sorted((x["symbol"], x["matched"], x["cond_passed"], x["cond_total"]) for x in r["stats"])
        if st(live_r) != st(off_r):
            rep["mismatches"].append({"slot": _hm(slot), "what": "scan conditions"})

    replay(ticks, day, on_slot=on_slot)
    rep["seconds"] = round(time.time() - t_start, 1)
    return rep


def _hm(t):
    return pd.Timestamp(t, unit="s", tz="UTC").tz_convert(M.IST).strftime("%H:%M")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m ps.replay", description=__doc__.split("\n\n")[0])
    ap.add_argument("file", nargs="?", help="a recording, e.g. data/ps/ticks/2026-12-16.csv.gz")
    ap.add_argument("--synthetic", type=int, metavar="STOCKS", help="make up a day for this many stocks instead")
    ap.add_argument("--faults", action="store_true", help="with --synthetic: add repeated, late prices, a reset, a gap")
    ap.add_argument("--day", default=None)
    ap.add_argument("--every", type=int, default=1, help="check every Nth scan mark (1 = all 75)")
    a = ap.parse_args(argv)
    if a.file:
        ticks = read(a.file)
        day = a.day or Path(a.file).name.split(".")[0]
    else:
        from . import soak
        day = a.day or "2026-12-16"
        syms = [f"S{i:03d}" for i in range(a.synthetic or 20)]
        ticks = synth_day(syms, day, faults=a.faults, base=soak.seed_history(syms, day))
    print(f"{len(ticks)} prices for {day}")
    rep = check(ticks, day, every_n_slots=a.every)
    print({k: v for k, v in rep.items() if k != "mismatches"})
    for m in rep["mismatches"][:20]:
        print("MISMATCH", m)
    return 1 if rep["mismatches"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
