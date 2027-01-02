"""NSE cash 2000: the about 2000 most traded shares of NSE's cash market, checked on finished daily candles.

The prices come from one file a day, NSE's own bhavcopy (ps/bhavcopy.py), never from a request per stock. Nothing is
downloaded until you ask for it once; then about 260 trading days are fetched, one file a second, and it can be stopped
and gone on with at any time. After that one file is added each evening. The files are kept in a folder of their own
(nse2000/days, one small file a day, as NSE published the prices): the Nifty 500 candles are never touched, and none of
these stocks enters the live or intraday scans.

NSE does not adjust its files, so splits and bonus issues are put right each time the days are read (_adjust), by the
rules of ps/adjust.py. A renamed share goes on under its new symbol (same ISIN).

What is left out, and counted: no candle on the last day; traded on fewer than 18 of the last 20 days; half of the last
20 days under Rs 5 lakh; a price under Rs 10; the SME board; exchange traded funds. NSE's surveillance lists (ASM, GSM,
ESM) are not read, and every answer says so."""
import datetime as dt
import io
import json
import threading
import time
import urllib.error

import numpy as np
import pandas as pd

from sm import market as M

from . import bhavcopy as BH
from . import data as D
from . import files

DIR = D.DIR / "nse2000"
DAYS = DIR / "days"
META = DIR / "meta.json"
RESULT = DIR / "result.json"
WANT = 260                                  # trading days the first download brings
KEEP = 320                                  # days kept on this computer
SIZE = 2000
OUT_AT = 18 * 60 + 15                       # minutes: NSE's file of the day is usually there; asked again every 20 minutes
RETRY = 20 * 60
PACE = 1.0                                  # seconds between two files (twice that while the market is open)
CRORE = 1e7
MIN_TRADED, WINDOW, MIN_VALUE, MIN_PRICE = 18, 20, 0.05 * CRORE, 10.0       # Rs 5 lakh: at 1 crore only about 1,450 shares were left (NSE's files of Sept and Dec 2026)
THIN, NORMAL = 5 * CRORE, 20 * CRORE        # under 5 crore a day very thin, under 20 thin
STATE = {"job": None, "done": 0, "total": 0, "error": None, "text": "", "cancel": False}
_LOCK = threading.Lock()
_PANEL = {"key": None, "p": None, "used": 0.0}
_READ = threading.Lock()
SURVEILLANCE = "NSE's surveillance lists (ASM, GSM, ESM) are not checked here: look a stock up on NSE's website before you trade it."


# ----------------------------------------------------------------------------- the files of the days
def _path(day):
    return DAYS / f"{day:%Y%m%d}.npz"


def have():
    """The days on this computer, oldest first."""
    out = []
    for p in DAYS.glob("????????.npz") if DAYS.exists() else ():
        try:
            out.append(dt.datetime.strptime(p.stem, "%Y%m%d").date())
        except ValueError:
            continue
    return sorted(out)


def meta():
    try:
        d = files.load(META, {})
    except OSError:
        d = {}
    d = d if isinstance(d, dict) else {}
    return {"on": d.get("on") is True, "no_file": [x for x in d.get("no_file") or [] if isinstance(x, str)],
            "picks": [x for x in d.get("picks") or [] if isinstance(x, str)] if isinstance(d.get("picks"), list) else None}


def _set_meta(**k):
    with _LOCK:
        META.parent.mkdir(parents=True, exist_ok=True)          # not there on a new installation
        files.write(META, json.dumps({**meta(), **k}))


def put(day, rows):
    """Keep one day's rows (BH.table), as NSE published them."""
    DAYS.mkdir(parents=True, exist_ok=True)
    text = lambda k: np.array([r[k] for r in rows])
    num = lambda k: np.array([r[k] for r in rows], dtype=float)
    buf = io.BytesIO()
    np.savez_compressed(buf, **{k: text(k) for k in ("sym", "series", "isin", "name")},
                        **{k: num(k) for k in ("open", "high", "low", "close", "volume", "value", "prev")})
    tmp = _path(day).with_suffix(".tmp")
    tmp.write_bytes(buf.getvalue())
    files.replace(tmp, _path(day))


def _read_day(day):
    """A day's arrays, or None for a damaged file (deleted: the next download brings it again)."""
    p = _path(day)
    try:
        with np.load(io.BytesIO(p.read_bytes()), allow_pickle=False) as z:       # numpy keeps a broken file open, and Windows then will not delete it
            d = {k: z[k] for k in ("sym", "series", "isin", "name", "open", "high", "low", "close", "volume", "value", "prev")}
        if len({len(v) for v in d.values()}) != 1:
            raise ValueError("uneven")
        return d
    except PermissionError:
        raise
    except Exception:
        try:
            p.unlink()
        except OSError:
            pass
        return None


def last_out(now=None):
    """The newest trading day whose file should be there by now."""
    now = now or M.now_ist()
    d = now.date()
    if not M.is_trading_day(d) or now.hour * 60 + now.minute < OUT_AT:
        d -= dt.timedelta(days=1)
        while not M.is_trading_day(d):
            d -= dt.timedelta(days=1)
    return d


def missing(now=None, want=WANT):
    """The days still to fetch, newest first, until `want` days are there. NSE's holidays of earlier years are not known
    beforehand: such a day has no file and is remembered as one without."""
    there, none = set(have()), set(meta()["no_file"])
    newest = max(there, default=None)
    if newest:                                                 # no file, and none after it either: the clock may have been wrong, not a holiday
        none = {x for x in none if x < newest.isoformat()}
    out, d, n = [], last_out(now), 0
    first = d - dt.timedelta(days=int(want * 1.6) + 20)
    while n < want and d > first:
        if d in there:
            n += 1
        elif M.is_trading_day(d) and d.isoformat() not in none:
            out.append(d)
            n += 1
        d -= dt.timedelta(days=1)
    return out


# ----------------------------------------------------------------------------- downloading
class NotKept(Exception):
    """The file came, and could not be written."""


def _get(day):
    return M.get(BH.URL.format(d=day), 30)


def _wait(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not STATE["cancel"]:
        time.sleep(min(0.1, max(0.0, end - time.monotonic())))


def _claim(job):
    with _LOCK:
        if STATE["job"]:
            return False
        STATE.update(job=job, done=0, total=0, error=None, text="", cancel=False)
        return True


def fetch_days(days, get=None, pace=None, log=print, now=None):
    """Fetch and keep the files of `days`, one after another. Stops when asked to, after four failures in a row, or when
    NSE has none of the first ten. Returns how many came."""
    from . import cpu
    get, got, failed, absent, gone = get or _get, 0, 0, 0, []
    today = (now or M.now_ist()).date()
    STATE.update(done=0, total=len(days))
    for k, day in enumerate(days):
        if STATE["cancel"]:
            break
        STATE.update(done=k, text=f"{day:%d %b %Y}")
        why = None
        try:
            got_rows = BH.table(get(day), day)
            try:
                put(day, got_rows)
            except OSError as e:
                raise NotKept(e.strerror or str(e)) from None
            got, failed, absent = got + 1, 0, 0
        except NotKept as e:
            why, failed = f"The file of {day:%d %b %Y} came, but could not be saved on this computer ({e}). Is the disk full?", failed + 1
        except urllib.error.HTTPError as e:
            if e.code == 404:
                absent += 1
                if (today - day).days > 3:
                    gone.append(day.isoformat())                   # a holiday of an earlier year, most likely
                elif len(days) == 1:
                    why = f"NSE's file of {day:%d %b %Y} is not out yet"
                if absent >= 10:
                    why = "NSE has no files at the usual address: it may have moved them"
            else:
                why, failed = f"NSE refused the file of {day:%d %b %Y} (error {e.code})", failed + 1
        except BH.BadFile as e:
            why, failed = f"The file of {day:%d %b %Y} could not be used: {e}", failed + 1
        except Exception as e:
            why, failed = f"NSE could not be reached ({type(e).__name__}). Is the internet connected?", failed + 1
        if why:
            STATE["error"] = why
            log(f"panchasutra: NSE cash 2000: {why}")
            if failed >= 4 or absent >= 10:
                break
        elif failed == 0 and got:
            STATE["error"] = None
        if k + 1 < len(days):
            _wait(pace if pace is not None else PACE * (2 if cpu.market_hours() else 1) * (5 if failed else 1))
    if gone and absent < 10 and (got or _still_there(get)):
        _set_meta(no_file=sorted({*meta()["no_file"], *gone}))
    for old in have()[:-KEEP]:
        try:
            _path(old).unlink()
        except OSError:
            pass
    STATE["done"] = STATE["total"] if not STATE["cancel"] and not STATE["error"] else STATE["done"]
    log(f"panchasutra: NSE cash 2000: {got} of {len(days)} daily files fetched")
    return got


def _still_there(get):
    """NSE still answers for a day whose file is here: a day it has nothing for had no trading, and the address is right."""
    there = have()
    try:
        return bool(there and BH.table(get(there[-1]), there[-1]))
    except Exception:
        return False


def _background(fn, *a):
    threading.Thread(target=fn, args=a, name="ps:nse2000", daemon=True).start()


def download(log=print):
    """The button: from now on this list is kept up to date. Goes on where an earlier download stopped."""
    todo = missing()
    if not _claim("download"):
        return False
    try:
        _set_meta(on=True)
        _background(_download, todo, log)
    except Exception:
        STATE["job"] = None                      # it did not start: never "downloading" for good
        raise
    return True


def _download(todo, log=print, then=False):
    try:
        got = fetch_days(todo, log=log)
    except Exception as e:
        STATE["error"], got = f"The download stopped: {str(e)[:200]}", 0
    finally:
        STATE["job"] = None
    if then and str(STATE["error"] or "").endswith("is not out yet"):
        STATE["error"] = None                    # asked by itself in the evening: it is asked again in 20 minutes, and nothing is wrong
    if then and got and result() is not None:
        run(_usual(), log=log, remember=False)


def _usual():
    """What you last chose to run, or what is ticked at the start."""
    names = {x["key"]: x for x in catalog()}
    return [k for k in meta()["picks"] or () if k in names and not names[k]["na"]] or [k for k, x in names.items() if x["on"] and x["kind"] != "strategy"]


# ----------------------------------------------------------------------------- the days that came with the setup
PACK = "nse2000-data.pack"                 # a zip of day files (tools/nse2000_pack.py); the setup copies it from beside itself into the app's folder
_PACK_SEEN = set()


def _pack():
    """The data file that came with this installation, or None."""
    import os
    import sys
    from pathlib import Path
    said = os.environ.get("PANCHASUTRA_NSE_PACK")
    p = Path(said) if said else Path(sys.executable).resolve().parent.parent / PACK if getattr(sys, "frozen", False) else None
    try:
        return p if p is not None and p.is_file() else None
    except OSError:
        return None


def starter(log=print):
    """A first start without a download: the packed days are unpacked and the usual things run on them. Looked at once per start."""
    p = _pack()
    if p is None or p in _PACK_SEEN or len(have()) >= WANT or STATE["job"]:
        return False
    if not _claim("unpack"):
        return False
    _PACK_SEEN.add(p)
    _background(_starter, p, log)
    return True


def _starter(p, log=print):
    got = 0
    try:
        got = unpack(p)
        log(f"panchasutra: NSE cash 2000: {got} days taken from the packed data")
    except Exception as e:
        STATE["error"] = f"The packed stock data could not be read: {str(e)[:160]}"
        log(f"panchasutra: NSE cash 2000: {STATE['error']}")
    finally:
        STATE["job"] = None
    if got and result() is None:
        picks = _usual()
        if picks:
            run(picks, log=log, remember=False)


def unpack(path):
    """The day files of a pack that are not here yet. Each is read before it is kept. Returns how many came."""
    import re
    import zipfile
    got, there = 0, {f"{d:%Y%m%d}" for d in have()}
    with zipfile.ZipFile(path) as z:
        days = [i for i in z.infolist() if re.fullmatch(r"\d{8}\.npz", i.filename) and i.filename[:8] not in there and 0 < i.file_size < 3_000_000]
        STATE.update(done=0, total=len(days))
        DAYS.mkdir(parents=True, exist_ok=True)
        for k, i in enumerate(sorted(days, key=lambda i: i.filename, reverse=True)):
            if STATE["cancel"]:
                break
            day = dt.datetime.strptime(i.filename[:8], "%Y%m%d").date()
            tmp = _path(day).with_suffix(".tmp")
            tmp.write_bytes(z.read(i))
            files.replace(tmp, _path(day))
            got += _read_day(day) is not None                     # a damaged one is deleted again
            STATE["done"] = k + 1
        try:
            off = json.loads(z.read("no_file.json"))              # weekdays NSE has no file for: never asked again
            off = [x for x in off if isinstance(x, str)]
        except (KeyError, ValueError, TypeError):
            off = []
    if got:
        _set_meta(on=True, no_file=sorted({*meta()["no_file"], *off}))
    return got


_TRIED = {"at": 0.0}


def look(now=None, log=print, clock=time.time):
    """Each evening, and after days the app was closed (ps/scheduler.py): the new files, then what you last ran on them.
    Never while the market is open."""
    now = now or M.now_ist()
    m = now.hour * 60 + now.minute
    if STATE["job"] or not meta()["on"] or not have() or 0 <= clock() - _TRIED["at"] < RETRY or (M.is_trading_day(now.date()) and 9 * 60 <= m < 15 * 60 + 45):
        return False
    newest = have()[-1]
    todo = [d for d in missing(now) if d > newest]
    if not todo or not _claim("download"):
        return False
    _TRIED["at"] = clock()
    _background(_download, todo, log, True)
    return True


def cancel():
    STATE["cancel"] = True


# ----------------------------------------------------------------------------- all the days as one table
class Panel:
    """days (D) x stocks (S): the prices with splits put right, and each stock's symbol, series, name and ISIN of today."""

    def __init__(self, days, stocks, cols, splits):
        self.days, self.stocks, self.splits = days, stocks, splits
        self.at = {s["sym"]: j for j, s in enumerate(stocks)}
        for k, v in cols.items():
            setattr(self, k, v)
        ix = pd.DatetimeIndex([pd.Timestamp(d) for d in days])
        self.plain, self.index = ix, ix.tz_localize(M.IST) + pd.Timedelta(hours=9, minutes=15)

    def frame(self, sym, plain=False):
        """One stock's candles (the days it traded), or None."""
        j = self.at.get(sym)
        if j is None:
            return None
        ok = ~np.isnan(self.close[:, j])
        if not ok.any():
            return None
        return pd.DataFrame({k: getattr(self, k)[ok, j] for k in ("open", "high", "low", "close", "volume")}, index=(self.plain if plain else self.index)[ok])


def _build(days):
    """Read the days' files into a Panel. A stock is followed by its symbol; one whose symbol is new but whose ISIN is
    known, while the old symbol has gone, is the same share under a new name."""
    from . import cpu
    ids, by_sym, by_isin, got = [], {}, {}, []
    for day in days:
        cpu.gate()                                             # inside the run: gives way like the rest of it
        if STATE["job"] == "scan" and STATE["cancel"]:
            raise InterruptedError
        d = _read_day(day)
        if d is None:
            continue
        syms, isins = d["sym"].tolist(), d["isin"].tolist()
        here = set(syms)
        at = [by_sym.get(s, -1) for s in syms]
        if len(here) < len(syms):                              # one row a stock: the ordinary series, then the most traded
            rank, best = {"EQ": 0, "BE": 1, "BZ": 2}, {}
            for i in sorted(range(len(syms)), key=lambda i: (rank.get(str(d["series"][i]), 3), -d["value"][i])):
                best.setdefault(syms[i], i)
            at = [a if best[s] == i else -2 for i, (s, a) in enumerate(zip(syms, at))]
        for i, j in enumerate(at):
            if j == -1:
                j = by_isin.get(isins[i], -1) if isins[i] else -1
                if j >= 0 and ids[j]["sym"] not in here:       # the same share under a new name
                    by_sym.pop(ids[j]["sym"], None)
                    ids[j].update(was=ids[j]["sym"], sym=syms[i])
                else:
                    j = len(ids)
                    ids.append({"sym": syms[i]})
                by_sym[syms[i]] = at[i] = j
            if j >= 0 and isins[i] and by_isin.get(isins[i]) != j:
                by_isin[isins[i]] = j
        got.append((day, {k: d[k] for k in ("open", "high", "low", "close", "volume", "value", "prev")}, np.array(at)))
        if len(days) - len(got) < WINDOW:                      # what a stock is called and how it settles: as last seen
            for i, j in enumerate(at):
                if j >= 0:
                    ids[j].update(isin=isins[i], series=str(d["series"][i]), name=str(d["name"][i]))
    for s in ids:
        s.setdefault("isin", ""), s.setdefault("series", ""), s.setdefault("name", "")
    cols = {k: np.full((len(got), len(ids)), np.nan) for k in ("open", "high", "low", "close", "volume", "value", "prev")}
    for t, (_day, d, at) in enumerate(got):
        ok = at >= 0
        for k in cols:
            cols[k][t, at[ok]] = d[k][ok]
    days = [x[0] for x in got]
    return Panel(days, ids, cols, _adjust(days, ids, cols))


def _follows(a, b, none):
    """No day with trading is missing between two days: only then is the previous close in b's file the close in a's."""
    d = a + dt.timedelta(days=1)
    while d < b:
        if M.is_trading_day(d) and d.isoformat() not in none:
            return False
        d += dt.timedelta(days=1)
    return True


def _adjust(days, ids, cols):
    """Put every stock's days before a split or bonus on today's scale. Three ways to know one, as in ps/adjust.py and
    ps/nse.py: NSE's own previous close in the file is already on the new scale and differs from the last close by a
    usual ratio; the open jumps by 30% or more and by a usual ratio; or the split is on record from the Nifty 500 data.
    Returns {stock number: [(day, factor), ...]}."""
    from . import adjust as ADJ
    c, o, prev = cols["close"], cols["open"], cols["prev"]
    if len(days) < 2:
        return {}
    none = set(meta()["no_file"])
    last = pd.DataFrame(c).ffill().to_numpy()[:-1]               # each stock's latest close before the day
    with np.errstate(divide="ignore", invalid="ignore"):
        by_prev, by_open = prev[1:] / last, o[1:] / last
        next_day = np.array([_follows(a, b, none) for a, b in zip(days, days[1:])])[:, None]
        hit = ((np.abs(by_prev - 1) > 1 - 1 / 1.2) & (prev[1:] > 0) & next_day) | (by_open >= 1.3) | (by_open <= 1 / 1.3)
    on_record = {}
    for r in ADJ._read():
        try:
            if r.get("rule", 1) >= ADJ.RULE:
                on_record.setdefault(r["symbol"], []).append((dt.date.fromisoformat(r["ex_date"]), float(r["factor"])))
        except (KeyError, TypeError, ValueError):
            continue
    found = {}

    def usual(x):
        r = min(ADJ.RATIOS, key=lambda q: abs((1 / x if x < 1 else x) / q - 1))
        return (1 / r if x < 1 else float(r)) if abs((1 / x if x < 1 else x) / r - 1) <= 0.035 else None
    for t, j in zip(*np.nonzero(hit)):
        p, x = by_prev[t, j], by_open[t, j]
        f = None
        if next_day[t, 0] and np.isfinite(p) and p > 0 and abs(p - 1) > 1 - 1 / 1.2 and np.isfinite(x) and 0.6 < x / p < 1.6:
            f = usual(p)                                       # the price of the day fits NSE's own new base
        if f is None and np.isfinite(x) and (x >= 1.3 or x <= 1 / 1.3):
            f = usual(x)
        if f is not None:
            found.setdefault(int(j), {})[int(t) + 1] = f
    at = {s["sym"]: j for j, s in enumerate(ids)}
    for sym, rows in on_record.items():
        j = at.get(sym)
        for ex, f in rows if j is not None else ():
            t = next((i for i, d in enumerate(days) if d >= ex), 0)
            if t < 1 or not np.isfinite(by_open[t - 1, j]) or any(abs(t - q) <= 5 for q in found.get(j, {})) or 1 / 1.1 < f < 1.1:
                continue
            x = by_open[t - 1, j]
            if abs(x / f - 1) < abs(x - 1):                    # the file's prices do jump there, nearer to the split than to no change
                found.setdefault(j, {})[t] = f
    out = {}
    for j, splits in found.items():
        for t, f in sorted(splits.items()):
            for k in ("open", "high", "low", "close"):
                cols[k][:t, j] *= f
            cols["volume"][:t, j] /= f
        out[j] = [(days[t], f) for t, f in sorted(splits.items())]
    return out


def panel():
    """The table of all days, kept in memory while it is in use. None before the first download."""
    with _READ:
        days = have()
        if not days:
            return None
        key = (days[0], days[-1], len(days), _path(days[-1]).stat().st_mtime_ns)
        if _PANEL["key"] != key:
            _PANEL.update(key=None, p=None)                    # the old one goes first: two would not both fit a small computer
            _PANEL["p"] = _build(days)
            _PANEL["key"] = key
        _PANEL["used"] = time.time()
        return _PANEL["p"] if _PANEL["p"].days else None


def let_go(after=600):
    """Give the memory back when nobody has asked for ten minutes."""
    with _READ:
        if _PANEL["p"] is not None and time.time() - _PANEL["used"] > after and not STATE["job"]:
            _PANEL.update(key=None, p=None)
            _TODAY.update(p=None, time=None)


def frame(sym):
    """A stock's daily candles from the files, for a chart nobody else has candles for. None when it is not in them."""
    if not DAYS.exists():
        return None
    p = panel()
    return p.frame(sym) if p else None


# ----------------------------------------------------------------------------- which stocks
WHY_OUT = (("unpriced", "without a price of today from your broker, so not checked"), ("sme", "on the SME board"), ("fund", "exchange traded funds"), ("no_candle", "no candle on the last day"),
           ("rarely", f"traded on fewer than {MIN_TRADED} of the last {WINDOW} days"), ("cheap", f"price under ₹{MIN_PRICE:g}"),
           ("small", "half of the last 20 days under ₹5 lakh traded"), ("beyond", f"below the {SIZE} most traded"))


def choose(p, size=SIZE):
    """The stocks to check, most traded first: ([stock number], {reason: how many were left out})."""
    n = min(WINDOW, len(p.days))
    vol, val = p.volume[-n:], p.value[-n:]
    traded = np.nansum(vol > 0, axis=0)
    median = np.median(np.nan_to_num(val), axis=0)               # a day without trading counts as nothing traded
    p.median = median
    out, ok = {k: 0 for k, _ in WHY_OUT if k != "unpriced"}, []                  # that one only with prices of today (_with_today)
    recent = ~np.isnan(p.close[-n:]).all(axis=0)
    for j in np.flatnonzero(recent):
        s = p.stocks[j]
        why = ("sme" if s["series"] in BH.SME else "fund" if s["isin"].startswith("INF") else "no_candle" if np.isnan(p.close[-1, j])
               else "rarely" if traded[j] < MIN_TRADED * n / WINDOW else "cheap" if p.close[-1, j] < MIN_PRICE else "small" if median[j] < MIN_VALUE else None)
        if why:
            out[why] += 1
        else:
            ok.append(int(j))
    ok.sort(key=lambda j: (-median[j], p.stocks[j]["sym"]))
    out["beyond"] = max(0, len(ok) - size)
    return ok[:size], out


def at_circuit(high, low, close, before):
    """Likely shut at a price limit: one price all day, or a close at the day's high (low) about 5, 10 or 20% up (down)."""
    if high == low:
        return True
    if not before or not np.isfinite(before):
        return False
    chg = (close / before - 1) * 100
    near = any(abs(abs(chg) - b) <= 0.25 for b in (5, 10, 20))
    return near and (abs(close - high) < 0.005 if chg > 0 else abs(close - low) < 0.005)


def facts(p, j):
    """What a list says about a stock: its last candle, how much is traded, and what to be careful about."""
    from . import plan as PLAN
    s = p.stocks[j]
    ok = np.flatnonzero(~np.isnan(p.close[:, j]))
    o, h, lo, c = (getattr(p, k)[ok, j] for k in ("open", "high", "low", "close"))
    before = float(c[-2]) if len(c) > 1 else None
    row = {"sym": s["sym"], "name": s["name"], "series": s["series"], "close": round(float(c[-1]), 2), "chg": round((float(c[-1]) / before - 1) * 100, 2) if before else None,
           "high": round(float(h[-1]), 2), "low": round(float(lo[-1]), 2), "atr": round(PLAN._atr(h[-120:], lo[-120:], c[-120:]) or 0, 4),
           "value": round(float(p.value[-1, j])), "median": round(float(p.median[j])), "candles": len(ok),
           "band": 0 if p.median[j] < THIN else 1 if p.median[j] < NORMAL else 2}
    if s["series"] in ("BE", "BZ"):
        row["delivery_only"] = True
    if at_circuit(float(h[-1]), float(lo[-1]), float(c[-1]), before):
        row["circuit"] = True
    late = [(d, f) for d, f in p.splits.get(j, []) if (p.days[-1] - d).days <= 30]
    if late:
        row["split"] = {"day": late[-1][0].isoformat(), "factor": round(late[-1][1], 4)}
    if s.get("was"):
        row["was"] = s["was"]
    return row


# ----------------------------------------------------------------------------- what can be run on them
_WARM = {"ema89_high": 200, "ema89_low": 200, "span_a": 78, "span_b": 78, "cloud_top": 78, "cloud_bottom": 78, "conversion": 9, "base": 26, "macd": 60, "macds": 70,
         "ema20": 60, "ema50": 150, "min_range_prev3": 4, "min_range_prev6": 7, "min_range_prev20": 21, "vol_sma5": 5, "vol_sma20": 20, "max_high10": 10,
         "min_low10": 10, "rvol": 21}
_LONG = {"ema": 3, "wma": 1, "rsi": 6, "atr": 6, "adx": 6, "pdi": 6, "mdi": 6, "supertrend": 6, "macd": 3, "macds": 3, "macdh": 3}


def need_candles(f):
    """How many daily candles a screener needs before its numbers mean something."""
    from . import engine as E
    from . import indicators as I
    most = 2
    for r in E.refs(f):
        tf, field, off = E.parse(r)
        q = I.parse_param(field)
        n = _WARM.get(field) or (min(200, 7 * int(field[-2:])) if field[:3] in ("rsi", "adx", "pdi", "mdi") and field[-2:].isdigit() else 2)
        if q:
            longest = int(max([v for v in q[2] if isinstance(v, int)] or [1]))
            n = max(longest, min(200, longest * _LONG.get(q[0], 1)))
        n -= off
        most = max(most, min(n * 5, max(200, off * -5 + 5)) if tf == "w" else n)
    return most


def catalog():
    """Everything that can be run here, with a reason beside what cannot: {"key", "name", "kind", "bias", "na", "on"}."""
    from . import engine as E
    from . import pinestore as STORE
    from . import radar as R
    from . import scanner as SC
    from . import score as SCORE
    from . import setups as SU
    from lab import swing as SWING
    out = []
    for f in SC.filters(all_=True):
        tfs, own, na = E.timeframes(f), bool(f.get("custom")), None
        if E.validate(f, SC.FIELDS):
            na = "It has a mistake in it: open it in The Check Post section."
        elif tfs - {"d", "w", "mo"}:
            na = "It reads candles within the day, and NSE's daily file has one candle a day."
        elif "mo" in tfs:
            na = "It reads monthly candles over some years, and this list keeps about one year."
        elif need_candles(f) > WANT:
            na = f"It needs {need_candles(f)} daily candles, and this list keeps about {WANT}."
        out.append({"key": f"{'s' if own else 'f'}:{f['id']}", "id": f["id"], "name": f["title"], "kind": "screener" if own else "filter", "bias": f["bias"], "na": na,
                    "on": f["enabled"] and na is None and f.get("in_score", True), "note": "Weekly values from about one year of candles" if "w" in tfs and not na else None,
                    "family": SCORE.family(f) if not own else None, "scored": own or f.get("in_score", True)})
    rr = R.rules()
    for s in sorted(STORE.load(), key=lambda x: (x["kind"] != "strategy", x["id"])):
        if s["kind"] == "strategy":
            na = "It trades within the day, and NSE's daily file has one candle a day." if SU.base_kind(s) == "intraday" else None
            out.append({"key": f"t:{s['id']}", "id": s["id"], "name": s["name"], "kind": "setup", "bias": "bull", "na": na, "on": na is None})
        else:
            about = R.describe(s)
            na = f"It does not run: {about['error']}" if about["error"] else None if about["alerts"] or about["shapes"] or rr.get(str(s["id"])) else \
                "This script has no signal: choose a rule for it under STOCKS IN RADAR in the Swing Lab."
            out.append({"key": f"i:{s['id']}", "id": s["id"], "name": s["name"], "kind": "indicator", "bias": "neutral", "na": na, "on": na is None})
    out += [{"key": f"w:{n}", "id": n, "name": n, "kind": "strategy", "bias": "bull", "na": None, "on": False} for n in SWING.STRATS]
    return out


class _Work:
    """One thing to run: ask(stock) adds what it found to `row`."""

    def __init__(self, item):
        self.item, self.row = item, {**{k: item.get(k) for k in ("name", "kind", "bias", "family", "scored")}, "syms": [], "short": 0, "failed": 0, "why": None, "error": None}

    def fail(self, sym, e):
        self.row["failed"] += 1
        self.row["why"] = self.row["why"] or f"{sym}: {str(e)[:200]}"
        if self.row["failed"] > 5 and not self.row.get("ran"):
            self.row["error"] = self.row["why"]


class _Stock:
    """What the things to run ask for about one stock, each worked out once."""

    def __init__(self, p, j):
        self.p, self.j, self.sym = p, j, p.stocks[j]["sym"]
        self._d = self._rows = self._sw = None
        self._tables = {}

    @property
    def daily(self):
        if self._d is None:
            self._d = self.p.frame(self.sym)
        return self._d

    def tables(self, tfs):
        from . import indicators as I
        for tf in tfs:
            if tf not in self._tables:
                d = self.daily.set_axis(self.daily.index.tz_localize(None).normalize())
                self._tables[tf] = I.build(d if tf == "d" else D._period(d, "W-FRI"), False)
                self._tables[tf].attrs["sym"] = self.sym
        return self._tables

    def rows(self):
        from . import setups as SU
        if self._rows is None:
            self._rows = SU._rows(self.daily)
        return self._rows

    def swing(self, nifty):
        from lab import swing as SWING
        if self._sw is None:
            d = self.daily[self.daily["volume"] > 0]
            self._sw = SWING.features(d, nifty) if len(d) and d.index[-1] == self.daily.index[-1] else False
        return self._sw


def _filter(w, f):
    from . import engine as E
    tfs, need = E.timeframes(f), need_candles(f)

    def ask(s):
        if len(s.daily) < need:
            w.row["short"] += 1
            return
        r = E.evaluate(s.tables(tfs), f)
        if r["match"]:
            w.row["syms"].append(s.sym)
    return ask


def _setup(w, script, prices):
    from . import pine as P
    from . import setups as SU
    given = SU.inputs(script["id"])
    w.row["open"] = []

    def ask(s):
        if len(s.daily) < SU.MIN_BARS:
            w.row["short"] += 1
            return
        r = P.run(script["code"], s.rows(), "1d", s.sym, not script.get("base"), SU.cost("1d"), given, prices.stock(s.sym))
        if not r["ok"]:
            return w.fail(s.sym, r["error"])
        t = r["strategy"]["trades"][-1:] if r["strategy"]["trades"] else []
        if t and t[0]["status"] == "SIGNAL":
            w.row["syms"].append(s.sym)
        elif t and t[0]["status"] == "OPEN":
            w.row["open"].append([s.sym, t[0]["t_in"]])
    return ask


def _indicator(w, script, prices, rule):
    from . import pine as P
    from . import radar as R
    from . import setups as SU
    given = SU.inputs(script["id"])
    w.row["said"] = {}

    def ask(s):
        if len(s.daily) < SU.MIN_BARS:
            w.row["short"] += 1
            return
        r = P.run(script["code"], s.rows(), "1d", s.sym, inputs=given, data=prices.stock(s.sym), latest=True)
        if not r["ok"]:
            return w.fail(s.sym, r["error"])
        on = R.picked(r["latest"], rule, [x["close"] for x in s.rows()[-2:]])
        if on:
            w.row["syms"].append(s.sym)
            w.row["said"][s.sym] = [[x["title"], x["for"]] for x in on]
    return ask


def _strategy(w, name, nifty):
    from lab import swing as SWING
    fn = SWING.STRATS[name][0]

    def ask(s):
        if len(s.daily) < 253:                                  # the 200-day average and the 52-week high
            w.row["short"] += 1
            return
        f = s.swing(nifty)
        if not f:
            return
        sig, stop = fn(f)
        c, st = f["c"][-1], stop[-1]
        if bool(np.asarray(sig, bool)[-1]) and np.isfinite(st) and 0 < c - st <= 0.25 * c:       # the swing test's own limits
            w.row["syms"].append(s.sym)
    return ask


def _newest(log=print):
    """Before a run: NSE's files that came out since the last one here. Returns what to say when they could not be had."""
    todo = [d for d in missing() if d > have()[-1]]
    if not todo:
        return None
    STATE["text"] = "getting NSE's newest daily file" + ("s" if len(todo) > 1 else "")
    fetch_days(todo, log=log)
    said, STATE["error"] = STATE["error"], None
    left = [d for d in missing() if d > have()[-1]]
    return said if left and said else None


def _with_today(p, log=print):
    """(the table with today's candles, which stocks, what is left out, about today's prices) or (p, None, None, why not)."""
    from . import nse_today as T
    now = M.now_ist()                                          # of when the prices are asked for: the answers may take over the close, or midnight
    if not T.wanted(p.days[-1], now):
        return p, None, None, None
    ids, out = choose(p)

    def tell(done, total):
        STATE["text"] = f"today's prices from your broker, {done} of {total} stocks"
    try:
        rows, name, at = T.fetch([p.stocks[j] for j in ids], tell, lambda: STATE["cancel"])
    except T.NoPrices as e:
        return p, None, None, {"why": str(e)}
    except InterruptedError:
        raise
    except Exception as e:
        log(f"panchasutra: NSE cash 2000: today's prices: {type(e).__name__}: {e}")
        return p, None, None, {"why": "Today's prices could not be read."}
    q = T.add(p, now.date(), rows)
    there = [j for j in ids if not np.isnan(q.close[-1, j])]
    unpriced = sum(p.stocks[j]["sym"] not in rows for j in ids)
    if not there:
        return p, None, None, {"why": "No stock has traded today yet."}
    return q, there, {**out, "unpriced": unpriced, "no_candle": out["no_candle"] + len(ids) - len(there) - unpriced}, {"from": name, "at": int(at), "final": T.final(now), "stocks": len(there)}


_TODAY = {"p": None, "time": None}          # the table of the last run with today's prices, for "why it matched"


def scan(picks, p=None, gate=None, size=SIZE, only=None, left=None):
    """Run the picked things on the chosen stocks of the panel (`only`: these, with `left` out). Returns the result as it is kept."""
    from . import pinedata as PD
    from . import pinestore as STORE
    from . import radar as R
    from . import scanner as SC
    from lab import swing as SWING
    t0 = time.time()
    p = p or panel()
    if p is None:
        raise ValueError("There are no daily files on this computer yet.")
    chosen, left_out = choose(p, size) if only is None else (only, left)
    items = {x["key"]: x for x in catalog()}
    picks = [k for k in dict.fromkeys(picks) if k in items and not items[k]["na"]]
    if not picks:
        raise ValueError("Choose at least one thing to run.")
    fl, scripts, rr = {f["id"]: f for f in SC.filters(all_=True)}, {s["id"]: s for s in STORE.load()}, R.rules()
    from . import nse_today as T
    index = T.nifty(p.days[-1])
    nifty = SWING.nifty_table(index) if any(k[0] == "w" for k in picks) else None
    prices = PD.Data("", "1d", daily=lambda s: index if s == "NIFTY" else p.frame(s))
    work = []
    for k in picks:
        w = _Work(items[k])
        i = items[k]["id"]
        w.ask = (_filter(w, fl[i]) if k[0] in "fs" else _setup(w, scripts[i], prices) if k[0] == "t" else _strategy(w, i, nifty) if k[0] == "w"
                 else _indicator(w, scripts[i], prices, rr.get(str(i))))
        work.append(w)
    STATE.update(done=0, total=len(chosen))
    for n, j in enumerate(chosen):
        if gate:
            gate()
        if STATE["cancel"]:
            raise InterruptedError
        STATE["done"] = n
        s = _Stock(p, j)
        for w in work:
            if w.row["error"]:
                continue
            before = w.row["failed"]
            try:
                w.ask(s)
            except Exception as e:                              # one stock's odd candles, or one script, must not end the run
                w.fail(s.sym, e)
            if w.row["failed"] == before:
                w.row["ran"] = w.row.get("ran", 0) + 1
    found = {x for w in work for x in w.row["syms"]} | {x[0] for w in work for x in w.row.get("open", [])}
    return {"day": p.days[-1].isoformat(), "time": int(time.time()), "seconds": round(time.time() - t0, 1), "stocks": len(chosen), "days": len(p.days),
            "left_out": left_out, "picks": picks, "items": {w.item["key"]: w.row for w in work},
            "facts": {s: facts(p, p.at[s]) for s in sorted(found)}}


def run(picks, log=print, remember=True):
    """Run in the background (below everything else: ps/cpu.py). False when something is running already."""
    if not isinstance(picks, list) or not all(isinstance(x, str) for x in picks):
        raise ValueError("picks must be a list of what to run")
    items = {x["key"]: x for x in catalog()}
    if not any(k in items and not items[k]["na"] for k in picks):
        raise ValueError("Choose at least one thing to run.")
    if not have():
        raise ValueError("Download the daily files first.")
    if not _claim("scan"):
        return False
    try:
        if remember:
            _set_meta(picks=picks)
        _background(_run, picks, log)
    except Exception:
        STATE["job"] = None
        raise
    return True


def _run(picks, log=print):
    from . import cpu
    try:
        note = _newest(log)
        if STATE["cancel"]:
            raise InterruptedError
        STATE.update(done=0, total=0, text="reading the daily files")
        p = panel()
        if p is None:
            raise ValueError("the daily files on this computer were damaged and are gone. Download them again.")
        p, only, left, today = _with_today(p, log)
        STATE["text"] = "waiting for other work to finish"
        with cpu.job("nse2000.scan", "background", full_speed=not cpu.market_hours(), duty=0.6) as j:      # it still steps aside for the screen and the scans
            STATE["text"] = ""
            r = scan(picks, p, j.gate, only=only, left=left)
        r["today"], r["note"] = today, note
        _TODAY.update(p=p if only else None, time=r["time"])
        with _LOCK:
            files.write(RESULT, json.dumps(r, ensure_ascii=False))
        log(f"panchasutra: NSE cash 2000: {len(r['picks'])} things run on {r['stocks']} stocks in {r['seconds']} s")
    except InterruptedError:
        STATE.update(text="stopped", done=0, total=0)
    except Exception as e:
        STATE["error"] = f"The run stopped: {str(e)[:200]}"
        log(f"panchasutra: NSE cash 2000: {STATE['error']}")
    finally:
        STATE["job"] = None


# ----------------------------------------------------------------------------- what the page shows
def result():
    try:
        d = json.loads(RESULT.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) and isinstance(d.get("items"), dict) and isinstance(d.get("facts"), dict) else None
    except (OSError, ValueError):
        return None


def _priced(r):
    """A result made with the broker's prices of its last day, not with NSE's file of it."""
    return bool((r.get("today") or {}).get("from"))


def view():
    starter()                                  # the days that came with the setup, on the first look
    days, m, r = have(), meta(), result()
    items = catalog()
    names = {x["key"] for x in items}
    todo = missing()
    out = {"on": m["on"], "state": {k: STATE[k] for k in ("job", "done", "total", "error", "text")}, "days": len(days), "want": WANT,
           "first_day": days[0].isoformat() if days else None, "last_day": days[-1].isoformat() if days else None, "to_fetch": len(todo),
           "newer": sum(1 for d in todo if days and d > days[-1]), "minutes": max(1, round(len(todo) * (PACE + 0.5) / 60)), "catalog": items,
           "picks": [x for x in m["picks"] if x in names] if m["picks"] is not None else [x["key"] for x in items if x["on"] and x["kind"] != "strategy"],
           "surveillance": SURVEILLANCE, "result": None}
    if r:
        out["result"] = {**{k: r.get(k) for k in ("day", "time", "seconds", "stocks", "days", "today", "note")},
                         "old": bool(days) and (str(r.get("day")) < days[-1].isoformat() or (r.get("day") == days[-1].isoformat() and _priced(r))),
                         "left_out": [{"why": w, "n": r["left_out"].get(k, 0)} for k, w in WHY_OUT if (r.get("left_out") or {}).get(k)],
                         # a screener removed or a script deleted since is not listed any more
                         "items": [{"key": k, **{q: v.get(q) for q in ("name", "kind", "bias", "short", "failed", "why", "error")}, "count": len(v["syms"]),
                                    "open": len(v.get("open") or [])} for k, v in r["items"].items() if k in names]}
    return out


def _families(r, names):
    """{symbol: {"long": {family: name}, "short", "none"}} from the items of a result."""
    from . import score as SCORE
    out = {}
    for k, v in r["items"].items():
        if k not in names:
            continue
        kind, bias = v["kind"], v["bias"]
        if kind == "filter":
            fam = v.get("family") or k
            if not v.get("scored", True) or fam in SCORE.SETUP or bias not in ("bull", "bear"):
                side, label = "setup", SCORE.family_label(fam)
            else:
                side, label = "long" if bias == "bull" else "short", SCORE.family_label(fam)
        elif kind == "strategy":
            fam, side, label = "swing", "long", "the app's swing strategies"          # they describe the same few ideas: one family
        else:
            fam, side, label = k, {"bull": "long", "bear": "short"}.get(bias, "none"), v["name"]
        for s in v["syms"]:
            out.setdefault(s, {"long": {}, "short": {}, "none": {}, "setup": {}})[side][fam] = label
    return out


def rows(item="all", min_crore=5.0, side="all", q="", limit=300):
    """A list of the last result: everything together ("all"), ranked by how many families agree and then by how much is
    traded, never by the change on the day; or one item's own stocks, most traded first."""
    from . import paper as PAPER
    from . import plan as PLAN
    from . import tradable as TR
    r = result()
    if not r:
        return {"rows": [], "total": 0, "hidden": 0}
    names = {x["key"]: x for x in catalog()}
    fams, opened = _families(r, names), {}
    if item == "all":
        syms = list(fams)
    else:
        if item not in r["items"] or item not in names:
            raise ValueError("That is not in the last run.")
        syms, opened = list(r["items"][item]["syms"]), dict(r["items"][item].get("open") or [])
    said = (r["items"].get(item) or {}).get("said") or {}
    out, hidden, q = [], 0, q.strip().upper()
    for s in list(syms) + [x for x in opened if x not in syms]:
        f = r["facts"].get(s)
        if not f:
            continue
        g = fams.get(s) or {"long": {}, "short": {}, "none": {}, "setup": {}}
        way = "long" if len(g["long"]) > len(g["short"]) else "short" if len(g["short"]) > len(g["long"]) else "conflict" if g["long"] else "none"
        if (side != "all" and way != side) or (q and q not in s and q not in (f.get("name") or "").upper()):
            continue
        if f["median"] < min_crore * CRORE:
            hidden += 1
            continue
        out.append({**f, "side": way, "agree": max(len(g["long"]), len(g["short"])) + len(g["none"]), "long": sorted(g["long"].values()), "short": sorted(g["short"].values()),
                    "also": sorted(g["none"].values()) + sorted(g["setup"].values()), "since": opened.get(s), "said": said.get(s)})
    out.sort(key=lambda x: ((-x["agree"] if item == "all" else x["since"] is not None), -x["band"], -x["median"], x["sym"]))
    total, out = len(out), out[:limit]
    fno, st = set(D.universe().get("fno") or []), PAPER.settings()
    for x in out:
        x["trade"] = TR.tag(x["sym"], x["side"] if x["side"] in ("long", "short", "conflict") else "setup", "eod", fno, {"turnover": x["median"]})
        x["plan"], x["no_plan"] = None, None
        if _priced(r) and not r["today"].get("final"):
            x["no_plan"] = "Today's candle is not finished: the plan comes with a run after 15:30."
        elif x.get("circuit"):
            x["no_plan"] = "Likely at its price limit (circuit): it may not be possible to buy or sell, so no plan is shown."
        elif x["side"] in ("long", "short", "none") and (x["side"] != "short" or x["sym"] in fno):
            x["plan"] = _plan(x, st, PLAN)
    return {"rows": out, "total": total, "hidden": hidden, "day": r["day"]}


def _plan(x, st, PLAN):
    p = PLAN.make("sell" if x["side"] == "short" else "buy", x["high"], x["low"], x["close"], x["atr"], float(st.get("capital", 100000)), float(st.get("risk_pct", 1.0)),
                  float(st.get("max_position_pct", 100.0)))
    if p and not st.get("capital_set", True):
        p.update(qty=None, qty_note="Set your capital in Settings", risk_rupees=None, capital_needed=None)
    if p:
        p.update(timeframe="1d", basis=PLAN.basis(p, "d"))
    return p


def why(sym, item):
    """The conditions of one screener on one stock with their numbers, worked out when asked."""
    from . import engine as E
    from . import scanner as SC
    if item[:2] not in ("f:", "s:") or not item[2:].isdigit():
        raise ValueError("Only a screener has conditions to show.")
    f = next((x for x in SC.filters(all_=True) if x["id"] == int(item[2:])), None)
    r = result()
    if r and _priced(r):                                     # the numbers this list was made from, not the finished day's
        p = _TODAY["p"] if _TODAY["time"] == r["time"] else None
        if p is None:
            raise ValueError("This list was made with that moment's prices, which are not kept. Press Run now to see the numbers.")
    else:
        p = panel()
    if f is None or p is None or sym not in p.at:
        raise ValueError("There is nothing to show for this stock.")
    if E.timeframes(f) - {"d", "w"}:
        raise ValueError("This screener cannot be worked out from daily files.")
    r = E.evaluate(_Stock(p, p.at[sym]).tables(E.timeframes(f)), f)
    return {"sym": sym, "title": f["title"], "conditions": [{"text": c["text"], "ok": c["ok"]} for c in r["conditions"]]}
