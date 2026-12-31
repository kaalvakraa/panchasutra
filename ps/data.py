"""Bars for the scans: market-lab's history on disk (Yahoo daily, hourly and 5-minute, in data/bars), today's
bars from your broker's live feed (ps/live.py) or, without a broker, today's 5-minute bars from Yahoo, merged
into one table per timeframe. Polite requests only: on HTTP 429 we wait, we do not work around it."""
import csv
import http.client
import io
import json
import threading
import time
import urllib.error
import urllib.parse
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

from lab import bars as B
from sm import market as M

DIR = M.DATA / "ps"
DIR.mkdir(parents=True, exist_ok=True)
UNIV = DIR / "universe.json"
STATE = {"bootstrap": "idle", "progress": "", "done": 0, "total": 0, "last_fetch": None, "errors": 0, "running": False}
_LOCK = threading.Lock()
_COUNT = threading.Lock()


# ----------------------------------------------------------------------------- universe
_UNIV_MEM = {"d": None, "until": 0.0}


def universe(refresh=False):
    """{"fno": [...], "cash": [...]} from NSE's own lists, refreshed weekly. cash = Nifty 500 plus F&O.
    Kept in memory for a few minutes; when NSE cannot be reached it is not asked again for an hour."""
    if not refresh and _UNIV_MEM["d"] is not None and time.time() < _UNIV_MEM["until"]:
        return _UNIV_MEM["d"]
    d = _universe(refresh)
    fresh = time.time() - (d.get("fetched") or 0) < 7 * 86400
    _UNIV_MEM.update(d=d, until=time.time() + (300 if fresh else 3600 if d.get("cash") else 45))      # none at all: soon again
    return d


def _universe(refresh=False):
    try:
        d = json.loads(UNIV.read_text())
        if not refresh and time.time() - d["fetched"] < 7 * 86400 and d.get("fno") and d.get("all"):
            return d                          # (a list kept by an older version has no "all": fetched again)
    except Exception:
        d = None
    old = d
    try:
        b = M.get("https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv").decode()
        n500 = {r["Symbol"] for r in csv.DictReader(io.StringIO(b))}
        q = urllib.parse.quote("SECURITIES IN F&O")
        rows = M.get_json(f"https://www.nseindia.com/api/NextApi/apiClient/marketWatchApi?functionName=getIndicesData&symbol={q}")["data"]["data"]
        fno = {r["symbol"] for r in rows if r.get("series") == "EQ"}
        if not fno:
            raise ValueError("empty F&O list")
        d = {"fno": sorted(fno), "cash": sorted(n500 | fno), "fetched": time.time()}
        try:                                  # every share of the cash market (series EQ), for screeners that ask for all of NSE
            eq = M.get("https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv").decode()
            d["all"] = sorted({r["SYMBOL"].strip() for r in csv.DictReader(io.StringIO(eq)) if (r.get(" SERIES") or "").strip() == "EQ"} | n500 | fno)
        except Exception:
            d["all"] = (old or {}).get("all") or d["cash"]
        UNIV.write_text(json.dumps(d))
        return d
    except Exception:
        if old:
            return {**old, "all": old.get("all") or old["cash"]}
        have = sorted(p.stem for p in (B.ROOT / "1d").glob("*.pkl") if p.stem not in B.INDICES)
        return {"fno": have, "cash": have, "all": have, "fetched": 0}


def members(u, name):
    return u["fno"] if name == "fno_stocks" else (u.get("all") or u["cash"]) if name == "nse_all" else u["cash"]


EXTRA_MAX_AGE = {"1d": 12 * 3600, "60m": 25 * 60, "5m": 8 * 60}
_EXTRA = {"running": False, "left": 0}
_EXTRA_LOCK = threading.Lock()
NEEDS = {"d": ("1d",), "w": ("1d",), "mo": ("1d",), "h1": ("60m",), "m5": ("5m",), "m15": ("5m",), "m30": ("5m",), "m1": ("5m",)}


def extras_wanted(u, syms, tfs):
    """[(stock, [(timeframe, range)])] still to download for stocks outside the app's own list: nothing stored, or
    stored too long ago to read today's candle from."""
    own, now, out = set(u["cash"]), time.time(), []
    kinds = sorted({k for t in tfs for k in NEEDS.get(t, ())})
    for s in sorted(set(syms) - own):
        jobs = []
        for k in kinds:
            try:
                age = now - B.path(s, k).stat().st_mtime
            except OSError:
                age = None
            if age is None:
                jobs.append((k, {"1d": "5y", "60m": "6mo", "5m": "1mo"}[k]))
            elif age > EXTRA_MAX_AGE[k] and (k != "1d" or M.is_trading_day(M.now_ist().date())):
                jobs.append((k, {"1d": "1mo", "60m": "5d", "5m": "5d"}[k]))
        if jobs:
            out.append((s, jobs))
    return out


def fetch_extras(todo, log=print):
    """Download for these stocks (one at a time per thread, politely). One run at a time."""
    with _EXTRA_LOCK:
        if _EXTRA["running"] or not todo:
            return 0
        _EXTRA.update(running=True, left=len(todo))
    got = 0
    try:
        by_job = {}
        for s, jobs in todo:
            by_job.setdefault(tuple(jobs), []).append(s)
        for jobs, syms in by_job.items():
            fetch_many(syms, list(jobs), label="Downloading prices of the other NSE stocks", log=log)
            got += len(syms)
            _EXTRA["left"] = max(0, _EXTRA["left"] - len(syms))
    finally:
        _EXTRA["running"] = False
    return got


def extras_in_background(todo, log=print):
    if todo and not _EXTRA["running"]:
        threading.Thread(target=fetch_extras, args=(todo, log), daemon=True, name="ps:extras").start()


# ----------------------------------------------------------------------------- downloads
def _download(sym, tf, rng):
    y = urllib.parse.quote(B.yahoo(sym))
    d = M.get_json(f"https://query1.finance.yahoo.com/v8/finance/chart/{y}?interval={tf}&range={rng}", 30)["chart"]["result"][0]
    if not d.get("timestamp"):
        return None
    o = d["indicators"]["quote"][0]
    df = pd.DataFrame({k: o[k] for k in ("open", "high", "low", "close", "volume")},
                      index=pd.to_datetime(d["timestamp"], unit="s", utc=True).tz_convert(M.IST)).dropna(subset=["open", "high", "low", "close"])
    df["volume"] = df["volume"].fillna(0)
    if tf != "1d":
        t = df.index.hour * 60 + df.index.minute
        df = df[(t >= 555) & (t < 930)]
    return df[~df.index.duplicated(keep="last")]


_GATE = {"until": 0.0}                       # after a 429 every download thread waits, not just the one that saw it


def _wait_gate():
    while True:
        left = _GATE["until"] - time.time()
        if left <= 0:
            return
        time.sleep(min(left, 1.0))


_YAHOO = {"silent": 0}                       # downloads in a row that got no answer at all
SILENT = 12


def _yahoo_answered(ok):
    """For Health: three downloads in a row without any answer, and Yahoo (or the internet) is out."""
    from . import heal as HEAL
    with _COUNT:
        _YAHOO["silent"] = 0 if ok else _YAHOO["silent"] + 1
        n = _YAHOO["silent"]
    if ok or n == 3:
        HEAL.source_state("yahoo", "ok" if ok else "down", None if ok else "Yahoo does not answer. Is the internet connected?")


def fetch(sym, tf, rng, log=print):
    for attempt in range(4):
        _wait_gate()
        answered = False
        try:
            df = _download(sym, tf, rng)
            answered = True
            if df is not None and len(df):
                from . import adjust as ADJ
                with _LOCK:
                    ADJ.save(sym, tf, df, "yahoo")       # stored bars put on Yahoo's scale if a split came in between
            _yahoo_answered(True)
            return True
        except Exception as e:
            if "429" in str(e):
                with _COUNT:
                    if _GATE["until"] < time.time():
                        log(f"panchasutra: 429 from Yahoo, pausing downloads for 60s ({sym} {tf})")
                    _GATE["until"] = max(_GATE["until"], time.time() + 60)
                continue
            with _COUNT:
                STATE["errors"] += 1
            if not answered and isinstance(e, (OSError, http.client.HTTPException)) and not isinstance(e, urllib.error.HTTPError):
                _yahoo_answered(False)               # a refusal ("no such stock") is an answer; silence is not
            return False
    return False


def _half_adjusted(log):
    from . import adjust as ADJ
    try:
        ADJ.half_adjusted(log=log)
    except Exception as e:
        log(f"panchasutra: checking old candles against NSE's files: {type(e).__name__}: {e}")


def repair(log=print):
    """Candles an earlier version rescaled by mistake: downloaded again, once (ps/adjust.py)."""
    from . import adjust as ADJ
    _half_adjusted(log)
    if not ADJ.doubtful():
        return []
    return ADJ.repair(lambda s: all(fetch(s, tf, rng, log=log) for tf, rng in (("1d", "5y"), ("60m", "1y"), ("5m", "60d"))), log=log)


def fetch_many(syms, jobs, workers=6, label="", log=print, pause=0.1):
    """jobs: [(tf, range)]. Runs a few symbols at a time over reused connections, with a short pause per request;
    a 429 (too many requests) pauses every thread for a minute. When Yahoo stops answering the rest is left for the next time."""
    STATE.update(done=0, total=len(syms), progress=label, running=True)
    from . import cpu
    workers = max(1, min(workers, {"light": 2, "balanced": 4, "full": 6}[cpu.mode()]))   # downloads per performance mode

    give_up = _YAHOO["silent"] + SILENT          # no answer to so many in a row: the others would each wait 30 seconds for nothing

    def one(s):
        for tf, rng in jobs:
            if _YAHOO["silent"] >= give_up:
                return
            fetch(s, tf, rng, log)
            time.sleep(pause)
        with _COUNT:
            STATE["done"] += 1

    try:
        with ThreadPoolExecutor(workers) as ex:
            list(ex.map(one, syms))
    finally:
        STATE.update(last_fetch=time.time(), running=False)


def short_history(syms, need=250):
    """Stocks with fewer than `need` stored daily bars (EMA 89 and Ichimoku need a long warm-up)."""
    out = []
    for s in syms:
        d = _load(s, "1d")
        if d is None or len(d) < need:
            out.append(s)
    return out


def top_up_daily(syms, log=print, need=250):
    """At least `need` daily bars per stock: from the broker when it can give daily history, else Yahoo (2 years)."""
    short = short_history(syms, need)
    if not short:
        return 0
    from . import brokerdata as BD
    got = set(BD.daily_history(short, log=log))
    rest = [s for s in short if s not in got]
    if rest:
        fetch_many(rest, [("1d", "2y")], label="Topping up daily history (250 days per stock)", log=log)
    return len(short)


def have_any(u):
    """Is there price history for at least some of the stocks?"""
    have = {p.stem for p in (B.ROOT / "1d").glob("*.pkl")}
    return bool(have & set(u["cash"]))


def need_bootstrap(u):
    if not u["cash"]:
        return True                       # no stock list yet (no internet at the first start): nothing can work without it
    have = {p.stem for p in (B.ROOT / "1d").glob("*.pkl")}
    return len(set(u["cash"]) - have) > 0.3 * max(1, len(u["cash"]))


def bootstrap(u, log=print, label="Downloading price history (first run)"):
    """First run: daily (5 years), hourly (6 months) and 5-minute (1 month) history for every stock the filters use."""
    STATE["bootstrap"] = "running"
    try:
        # what is still missing: a second try does not start over. A stock counts once all three of its histories are in
        have = set.intersection(*({p.stem for p in (B.ROOT / tf).glob("*.pkl")} for tf in ("1d", "60m", "5m")))
        syms = sorted((set(u["cash"]) | {"NIFTY"}) - have)
        fetch_many(syms, [("1d", "5y"), ("60m", "6mo"), ("5m", "1mo")], label=label, log=log)
        STATE["bootstrap"] = "done"
    except Exception as e:
        STATE["bootstrap"] = f"failed: {e}"


def refresh_eod(u, log=print):
    """Daily bars from NSE's connector when one is set up (Yahoo for any stock it misses), hourly and 5-minute
    bars from Yahoo."""
    from . import nse
    syms = sorted(set(u["cash"]))
    daily_from_yahoo = syms
    if nse.available():
        STATE.update(progress="Getting today's daily bars from NSE", done=0, total=len(syms))
        daily_from_yahoo = nse.refresh(syms, log=log)
    fetch_many(syms, [("60m", "5d"), ("5m", "5d")], label="Refreshing hourly and 5-minute bars", log=log)
    if daily_from_yahoo:
        fetch_many(daily_from_yahoo, [("1d", "1mo")], label="Refreshing daily bars from Yahoo", log=log)
    try:
        top_up_daily(syms, log=log)
    except Exception as e:
        log(f"panchasutra: daily history top-up: {e}")
    _half_adjusted(log)                          # a whole new history may bring Yahoo's half-done split back


def eod_coverage(syms, day):
    """How many of `syms` have a stored daily candle for `day`: (have, total, missing). Cheap (the stored bars are
    kept in memory), so each end-of-day attempt checks this before it scans."""
    have, missing, total = 0, [], 0
    for s in syms:
        df = _load(s, "1d")
        if df is None or not len(df):
            continue
        total += 1
        if df.index[-1].date() >= day and whole_day(s, "1d", day):
            have += 1
        else:
            missing.append(s)
    return have, total, missing


def refresh_today_free(syms, log=print):
    """Free mode: today's 5-minute bars from Yahoo (delayed). Used when no broker feed is connected."""
    fetch_many(syms, [("5m", "1d")], workers=6, label="Refreshing intraday bars (free, delayed)", log=log, pause=0.15)


# ----------------------------------------------------------------------------- frames
_BARS = OrderedDict()        # (symbol, timeframe) -> (file time, file size, table): stored bars kept in memory
_BARS_MAX = 4800             # tables (about 500 stocks with three timeframes, plus room)


def _load(sym, tf):
    """Stored bars, oldest first, in IST. Kept in memory and read again only when the file changes on disk, so the
    scan every 5 minutes does not unpickle every stock's history again."""
    p = B.path(sym, tf)
    try:
        st = p.stat()
    except OSError:
        _BARS.pop((sym, tf), None)
        return None
    key = (sym, tf)
    hit = _BARS.get(key)
    if hit is not None and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
        with _LOCK:
            if key in _BARS:
                _BARS.move_to_end(key)
        return hit[2]
    df = B.load(sym, tf)
    if df is None or not len(df):
        return None
    if df.index.tz is None:
        df.index = df.index.tz_localize(M.IST)
    else:
        df.index = df.index.tz_convert(M.IST)
    df = df.sort_index()
    with _LOCK:
        _BARS[key] = (st.st_mtime_ns, st.st_size, df)
        while len(_BARS) > _BARS_MAX:
            _BARS.popitem(last=False)
    return df


def _resample(df, rule, offset=None):
    """Bars of `rule` (like "15min") from shorter bars, labelled by their start, in the bars' own clock (IST). Done
    with numpy on sorted bars; tables with a missing price go through pandas' resample instead."""
    cols = ("open", "high", "low", "close", "volume")
    if not len(df) or df[["open", "high", "low", "close"]].isna().to_numpy().any() or not df.index.is_monotonic_increasing:
        agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
        out = df.resample(rule, label="left", closed="left", offset=offset).agg(agg)
        return out.dropna(subset=["close"])
    step = pd.Timedelta(rule).value
    off = pd.Timedelta(offset).value if offset else 0
    tz = df.index.tz
    wall = (df.index.tz_localize(None) if tz is not None else df.index).as_unit("ns").asi8
    bucket = (wall - off) // step * step + off
    starts = np.flatnonzero(np.r_[True, bucket[1:] != bucket[:-1]])
    ends = np.r_[starts[1:], len(bucket)] - 1
    o, h, l, c, v = (df[k].to_numpy(dtype=float) for k in cols)
    idx = pd.DatetimeIndex(bucket[starts].astype("datetime64[ns]")).as_unit(df.index.unit)
    if tz is not None:
        idx = idx.tz_localize(tz)
    return pd.DataFrame({"open": o[starts], "high": np.maximum.reduceat(h, starts), "low": np.minimum.reduceat(l, starts),
                         "close": c[ends], "volume": np.add.reduceat(np.nan_to_num(v), starts)}, index=idx)


def _period(d, freq):
    """Weekly or monthly bars from daily bars (the current week / month is the forming bar)."""
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    out = d.groupby(d.index.to_period(freq)).agg(agg)
    out.index = out.index.to_timestamp()
    return out


def intraday_1m(sym, live_1m=None):
    """1-minute bars: the stored ones (your broker's history) plus today's from the live feed."""
    h = _load(sym, "1m")
    if live_1m is None or not len(live_1m):
        return h
    if h is None or not len(h):
        return live_1m
    return pd.concat([h[h.index < live_1m.index[0]], live_1m])


def intraday_5m(sym, live_1m=None):
    """5-minute bars: stored history plus today's bars from the live feed when we have them."""
    h = _load(sym, "5m")
    if live_1m is not None and len(live_1m):
        lv = _resample(live_1m, "5min")
        if h is None:
            return lv
        # The first live 5-minute candle usually started part-way (when the app opened): where stored candles
        # (from the broker's history download) cover that slot, keep the stored one and switch to live after it.
        first_full = live_1m.index[0].ceil("5min")
        stored = h[h.index < first_full]
        if len(stored) and stored.index[-1] >= lv.index[0]:
            stored = _join_slot(stored, h, lv)
            lv = lv[lv.index >= first_full]
        else:
            stored = h[h.index < lv.index[0]]
        from . import heal as HEAL
        if HEAL.on():
            # self-healing: candles the live feed missed (a gap in the stream) and, when the feed stopped for this
            # stock, the newer candles, from the stored ones (Yahoo)
            lv, n = HEAL.fill_5m(lv, h, first_full)
            later = h[(h.index > lv.index[-1]) & (h.index.date == lv.index[-1].date())] if len(lv) else h.iloc[:0]
            if len(later):
                lv = pd.concat([lv, later])
            if n or len(later):
                HEAL.note_filled(sym, n + len(later))
        h = pd.concat([stored, lv])
    return h


def _join_slot(stored, h, lv):
    """The five minutes in which the app opened: the stored candle was downloaded in the middle of it and the live one
    starts there, so neither saw all of it. Together they did."""
    t = lv.index[0]
    if t not in stored.index:
        return stored
    stored = stored.copy()
    stored.loc[t, "high"] = max(stored.loc[t, "high"], lv.loc[t, "high"])
    stored.loc[t, "low"] = min(stored.loc[t, "low"], lv.loc[t, "low"])
    stored.loc[t, "volume"] = max(stored.loc[t, "volume"], lv.loc[t, "volume"])
    if h.index[-1] == t:                               # nothing newer stored: that candle was still forming
        stored.loc[t, "close"] = lv.loc[t, "close"]
    return stored


def now_5m(sym):
    """5-minute candles up to now: the stored ones and, with a broker, today's finished live ones. What anything shown as
    a reading of this moment must use: with a broker the stored file ends where the app was opened."""
    from . import live as LIVE
    return intraday_5m(sym, LIVE.bars_1m(sym, final_only=True))


CLOSE_KNOWN = 15 * 60 + 45            # minutes: a day's closing price is out (Yahoo's comes 15 minutes late)


def day_over(now, day):
    """Is that day's closing price out at `now` (IST)?"""
    return now.date() > day or (now.date() == day and now.hour * 60 + now.minute >= CLOSE_KNOWN)


def whole_day(sym, tf="1d", day=None):
    """False when the stored file's last day was still being traded, or its closing price not yet out, when the file was
    written: its last candle is then not that day's."""
    try:
        at = pd.Timestamp(B.path(sym, tf).stat().st_mtime_ns, unit="ns", tz="UTC").tz_convert(M.IST)
    except OSError:
        return True
    if day is None:
        df = _load(sym, tf)
        if df is None or not len(df):
            return True
        day = df.index[-1].date()
    return at.date() > day or (at.date() == day and at.hour * 60 + at.minute >= CLOSE_KNOWN) or at.date() < day


def daily_with_today(sym, m5, today):
    d = _load(sym, "1d")
    if d is not None:
        d = d.copy()
        d.index = pd.DatetimeIndex(d.index.date)
        d = d[~d.index.duplicated(keep="last")]
    if m5 is not None and len(m5):
        t = m5[m5.index.date == today]
        if len(t):
            bar = pd.DataFrame({"open": [t["open"].iloc[0]], "high": [t["high"].max()], "low": [t["low"].min()],
                                "close": [t["close"].iloc[-1]], "volume": [t["volume"].sum()]}, index=pd.DatetimeIndex([pd.Timestamp(today)]))
            if d is None:
                return bar
            if len(d) and d.index[-1].date() == today:
                # keep Yahoo's daily volume (complete) but take the latest price from the intraday bars
                row = d.iloc[-1].copy()
                row["close"] = bar["close"].iloc[0]
                row["high"] = max(row["high"], bar["high"].iloc[0])
                row["low"] = min(row["low"], bar["low"].iloc[0])
                d.iloc[-1] = row
            else:
                d = pd.concat([d, bar])
    return d


def bar_end(start, minutes):
    """When an intraday bar that starts at `start` closes: `minutes` later, but never after 15:30 (the day's last
    hourly bar, 15:15 to 15:30, is only 15 minutes long)."""
    end = start + pd.Timedelta(minutes=minutes)
    close = start.normalize() + pd.Timedelta(hours=15, minutes=30)
    return min(end, close)


def sealed(df, minutes, cutoff):
    """Only the bars that had closed by `cutoff` (a time in IST). The forming bar is dropped, so a filter does not
    fire on a candle that can still change and then vanish."""
    if df is None or not len(df) or cutoff is None:
        return df
    keep = len(df)
    while keep and bar_end(df.index[keep - 1], minutes) > cutoff:
        keep -= 1
    return df.iloc[:keep]


def frames(sym, tfs, live_1m=None, today=None, build=None, closed_by=None, last_day=None):
    """{tf: indicator table} for the timeframes asked for. `build(df, intraday)` makes the indicator table.
    closed_by: a time in IST; 15-minute and hourly bars that had not closed by then are left out.
    last_day: the last day a daily (weekly, monthly) bar may hold: a scan about finished days while today still trades."""
    from . import indicators as I
    build = build or I.build
    today = today or M.now_ist().date()
    out = {}
    if tfs & {"m1", "m3", "m10"}:                 # v0.3: 1, 3 and 10 minutes, from 1-minute bars (stored and live)
        one = intraday_1m(sym, live_1m)
        if one is not None and len(one):
            if "m1" in tfs:
                out["m1"] = build(sealed(one, 1, closed_by).iloc[-500:], True)
            if "m3" in tfs:                       # 09:15 is a whole number of 3 minutes: no offset
                out["m3"] = build(sealed(_resample(one, "3min"), 3, closed_by).iloc[-500:], True)
            if "m10" in tfs:
                out["m10"] = build(sealed(_resample(one, "10min", offset="5min"), 10, closed_by).iloc[-500:], True)
    m5 = intraday_5m(sym, live_1m) if (tfs & {"m5", "m15", "m30", "h1", "d", "w", "mo"}) else None
    if "m5" in tfs and m5 is not None:
        out["m5"] = build(sealed(m5, 5, closed_by).iloc[-500:], True)
    if "m30" in tfs and m5 is not None:
        out["m30"] = build(sealed(_resample(m5, "30min", offset="15min"), 30, closed_by).iloc[-500:], True)
    if "m15" in tfs and m5 is not None:
        out["m15"] = build(sealed(_resample(m5, "15min"), 15, closed_by).iloc[-500:], True)
    if "h1" in tfs:
        h = _load(sym, "60m")
        if m5 is not None and len(m5):
            t = m5[m5.index.date == today]
            if len(t):
                hh = _resample(t, "60min", offset="15min")
                h = hh if h is None else pd.concat([h[h.index.date < today], hh])
        if h is not None:
            out["h1"] = build(sealed(h, 60, closed_by).iloc[-400:], True)
    if tfs & {"d", "w", "mo"}:
        d = daily_with_today(sym, m5, today)
        if d is not None and len(d) and last_day is not None:
            d = d[[t.date() <= last_day for t in d.index]]
        if d is not None and len(d):
            if "d" in tfs:
                out["d"] = build(d.iloc[-500:], False)
            if "w" in tfs:
                out["w"] = build(_period(d, "W-FRI"), False)
            if "mo" in tfs:
                out["mo"] = build(_period(d, "M"), False)
    for t in out.values():
        t.attrs["sym"] = sym                        # a screener on company figures asks which stock this is
    return out
