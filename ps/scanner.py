"""The two scans: intraday (the 15-minute and 1-hour filters, every 5 minutes) and EOD (the daily filters, once
after the close). Each scan evaluates every active filter on every stock in its universe and stores the hits with
the values that matched, plus per-stock counts for the score.

Intraday filters look at closed candles only: a 15-minute or hourly candle counts once it has closed and a short
grace time has passed (seal_grace seconds), so a signal cannot appear on a forming candle and then vanish. The
"early" setting looks at the forming candle too, and every hit it finds is tagged "forming".

The EOD scan checks each stock: one without a daily candle for the scan day is left out (never scored on
yesterday's candle) and named. While fewer than eod_fresh_pct percent of the stocks have today's candle the scan
waits and tries again; a scan that runs with stocks missing is marked partial."""
import datetime as dt
import json
import threading
import time
from pathlib import Path

import pandas as pd

from sm import market as M

from . import data as D
from . import engine as E
from . import files
from . import indicators as I
from . import store as S

BUILTIN = Path(__file__).resolve().parent / "filters" / "panchasutra_filters.json"
USER_FILTERS = D.DIR / "filters.json"          # optional: your own edited copy, used instead of the built-in one
SETTINGS = D.DIR / "settings.json"
DEFAULTS = {"apply_fixes": False, "disabled": [], "removed": [], "free_intraday_universe": "fno_stocks", "eod_time": "16:15", "record_ticks": False,
            "heal": True, "heal_hold": False, "early_forming": False, "seal_grace": 20, "eod_fresh_pct": 95.0,
            "stream_all_brokers": True, "feed_apart_pct": 0.5, "market_sizing": True, "shap_expand_auc": 0.55,
            "tray_until_eod": True, "tray_notice_seen": False, "min_daily_bars": 200,
            "performance": "balanced", "perf_auto": True, "perf_battery_light": True,
            "scan_index_intraday": "", "scan_index_eod": "", "intraday_on": True, "intraday_auto_on": False, "intraday_off_day": None, "intraday_every": 5, "tf_override": {},
            "notify_on": True, "notify_filters": [], "notify_side": "both", "notify_min_families": 0, "notify_sound": True,
            "notify_skip_suspect": True, "notify_mute_day": None}
EVERY = (1, 3, 5, 10, 15, 30, 60)            # minutes between intraday scans (Settings > Scans)
OVERRIDE_TFS = {"1m": "m1", "3m": "m3", "5m": "m5", "10m": "m10", "15m": "m15", "30m": "m30", "1h": "h1"}
RUNNING = {"intraday": False, "eod": False}
PROGRESS = {"intraday": {"done": 0, "total": 0}, "eod": {"done": 0, "total": 0}}
ERRORS = {"intraday": None, "eod": None}     # why the last run of each kind failed (None after a good run)
_RUN_LOCK = threading.Lock()


MIN_DAILY_BARS = 200          # daily filters need this much history (EMA 89 warm-up; Ichimoku 52 bars plus a 26-bar shift)
STORE_DAILY_BARS = 250        # the app keeps at least this many daily bars per stock


def seal_grace(cfg=None):
    """Seconds after a 5-minute mark before the intraday scan reads the candle that closed on it: 3 s on a broker's
    ticks (candles finalise at their end plus 2 s), the setting (20 s) on Yahoo's candles."""
    cfg = cfg or settings()
    try:
        from . import live as LIVE
        if LIVE.active():
            return 3.0
    except Exception:
        pass
    return float(cfg.get("seal_grace", 20))


_SET = {"key": None, "d": None, "looked": 0.0, "ver": 0}
SETTINGS_LOOK_EVERY = 1.0      # seconds between two looks at the file for a change made outside the app


def settings():
    """The scan settings. Read from disk only when the file has changed, and looked at no more than once a second:
    the live feed asks for them with every price (through heal.on()), hundreds of times a second."""
    now = time.monotonic()
    d = _SET["d"]
    if d is None or now - _SET["looked"] >= SETTINGS_LOOK_EVERY or _SET["key"] is None or _SET["key"][0] != str(SETTINGS):
        try:
            st = SETTINGS.stat()
            key = (str(SETTINGS), st.st_mtime_ns, st.st_size)
        except OSError:
            key = (str(SETTINGS), None)
        if d is None or key != _SET["key"]:
            try:
                new = {**DEFAULTS, **json.loads(SETTINGS.read_text())} if key[1] is not None else dict(DEFAULTS)
            except PermissionError:            # held by another program for a moment: what was known stays, ask again
                new, key = d or dict(DEFAULTS), None
            except Exception:
                new = dict(DEFAULTS)
            if new != d:
                _SET["ver"] += 1               # what changed it does not matter: scans redo their work (settings_version)
            d = new
            _SET.update(key=key, d=d)
        _SET["looked"] = now
    return dict(d)                 # a copy: callers may change what they get


def settings_version():
    """A number that goes up whenever the scan settings change (read in memory, no file access)."""
    settings()
    return _SET["ver"]


_SAVING = threading.Lock()


def _kept_settings():
    d = files.load(SETTINGS, {})
    return d if isinstance(d, dict) else {}


def save_settings(changes):
    with _SAVING:                      # two changes at once must both be kept
        s = {**DEFAULTS, **_kept_settings()}      # what the file says now (an error rather than the defaults over it)
        for k in DEFAULTS:
            if k in changes:
                s[k] = changes[k]
        files.write(SETTINGS, json.dumps(s, indent=1))
        if s != _SET["d"]:
            _SET["ver"] += 1
        _SET.update(d=dict(s), key=None, looked=0.0)      # read again at the next question
    return s


def removed_ids(st=None):
    """The built-in screeners you removed: in no list, scan, score or alert until you bring them back. Apart from the
    switch ("disabled"), which leaves a screener in the lists."""
    v = (st or settings()).get("removed")
    return {x for x in v if isinstance(x, int) and not isinstance(x, bool)} if isinstance(v, list) else set()


def removed_filters():
    """Only the screeners you removed, your own deleted ones too: to bring them back, and to name them in old scans."""
    return _definitions(True, True)


def filters(all_=False):
    """The filter definitions, with the known-quirk fixes applied when that setting is on. all_: also those switched off."""
    return _definitions(all_, False)


def _definitions(all_, removed):
    p = USER_FILTERS if USER_FILTERS.exists() else BUILTIN
    fl = json.loads(p.read_text())
    st = settings()
    out, gone = [], removed_ids(st)
    for f in fl:
        if (f["id"] in gone) != removed:
            continue
        f = dict(f)
        f["enabled"] = f["id"] not in st["disabled"]
        f["fixed"] = bool(st["apply_fixes"] and f.get("fix"))
        if f["fixed"]:
            f = {**E.apply_fix(f), "enabled": f["enabled"], "fixed": True}
        ov = (st.get("tf_override") or {}).get(str(f["id"]))
        if ov and f["scan"] == "intraday" and ov in OVERRIDE_TFS and ov != f["timeframe"]:
            f = override_tf(f, ov)
        if all_ or removed or f["enabled"]:
            out.append(f)
    from . import userfilters as UF          # the screeners you built yourself
    if removed:
        return out + [{**f, "enabled": False, "fixed": False} for f in UF.deleted()]
    for f in UF.load():
        f = dict(f)
        f["enabled"] = f["id"] not in st["disabled"]
        f["fixed"] = False
        if all_ or (f["enabled"] and not E.validate(f, FIELDS)):        # one saved by an earlier version that cannot run must not stop the scan
            out.append(f)
    return out


def _base_tf(f):
    return {"1m": "m1", "3m": "m3", "5m": "m5", "10m": "m10", "15m": "m15", "30m": "m30", "1h": "h1"}.get(f["timeframe"], "d")


def override_tf(f, tf):
    """A built-in intraday filter run on another timeframe ("Run on timeframe", 28 Filters): every condition on its own
    timeframe moves to `tf`; daily conditions stay. It is then marked custom: not comparable with Chartink."""
    import re as _re
    old, new = _base_tf(f) + ".", OVERRIDE_TFS[tf] + "."
    move = lambda x: _re.sub(r"^" + _re.escape(old), new, x) if isinstance(x, str) else x

    def cond(c):
        c = dict(c)
        for k in ("field", "ref", "sequence"):
            if k in c:
                c[k] = move(c[k])
        return c
    g = {**f, "timeframe": tf, "custom_tf": True, "all": [cond(c) for c in f["all"]]}
    if f.get("any"):
        g["any"] = [cond(c) for c in f["any"]]
    g["note"] = "custom timeframe · not comparable with Chartink"
    return g


class NotOutYet(RuntimeError):
    """Today's closing prices haven't reached the app yet (NSE publishes them in the evening)."""


class NoPrices(NotOutYet):
    """Nothing to scan: a first start without internet, say. Never saved as a scan that found nothing."""


def tag(kind, index=""):
    """How a scan is filed: an index's scans are kept apart from the scans of all stocks, which the rest of the app reads."""
    return f"{kind}@{index}" if index else kind


def extras_for(kind, u):
    """What is still to download for the stocks outside the app's own list that this kind of scan's screeners ask for."""
    fl = [f for f in filters() if f["scan"] == kind and f.get("universe") == "nse_all"]
    if not fl:
        return []
    return D.extras_wanted(u, D.members(u, "nse_all"), set().union(*(E.timeframes(f) for f in fl)))


def scan(kind, frames_fn=None, universe=None, today=None, source="", save=True, symbols=None, need_today=False, now=None, index="", members=None):
    """Run one scan. frames_fn(sym, tfs) -> {tf: indicator table}; defaults to the stored and live bars.
    need_today (end of day): refuse to save a scan while fewer than eod_fresh_pct percent of the stocks have a
    daily bar for today, so the scheduler tries again later instead of filing yesterday's prices as today's."""
    started = time.time()
    today = today or M.now_ist().date()
    now = now or M.now_ist()
    cfg = settings()
    early = bool(cfg.get("early_forming"))
    stale_before = _stale_limits(now, today, early) if kind == "intraday" else {}
    fl = [f for f in filters() if f["scan"] == kind]
    u = universe or D.universe()
    real = frames_fn is None          # the app's own run (tests pass their own frames)
    closed_by = None
    if frames_fn is None:
        from . import live as LIVE
        if kind == "intraday" and today == M.now_ist().date():
            from . import adjust as ADJ
            ADJ.morning()                   # a split or bonus from today: the stored candles on today's scale first
        if kind == "intraday" and not early:
            closed_by = _ist(now) - pd.Timedelta(seconds=seal_grace(cfg))

        last_day = None
        if kind == "eod" and not need_today and M.is_trading_day(today) and not D.day_over(now, today):
            last_day = today - dt.timedelta(days=1)          # today is not finished: this scan is about the last day that is

        def frames_fn(sym, tfs):
            return D.frames(sym, tfs, live_1m=LIVE.bars_1m(sym, final_only=True), today=today, closed_by=closed_by, last_day=last_day)
    by_sym = {}
    for f in fl:
        for s in (members if index else D.members(u, f["universe"])):     # a chosen index: every screener looks at its stocks
            by_sym.setdefault(s, []).append(f)
    if symbols is not None:
        by_sym = {s: v for s, v in by_sym.items() if s in symbols}
    if not fl and save:
        return _scan_nothing(kind, started, today, source, need_today, frames_fn, u, real, index)
    hits, stats, fresh, missing, short = [], [], 0, [], []
    min_bars = int(cfg.get("min_daily_bars", MIN_DAILY_BARS)) if real else 0
    session = today if (kind != "eod" or need_today) else None
    if real:
        wanting = sorted(s for s, v in by_sym.items() if any(E.company_figures(f) for f in v))
        if wanting:
            from . import fundamentals as FU
            FU.in_background(wanting, log=lambda m: print(m, flush=True))        # never holds a scan up: the stocks whose figures are in by then are read
    if real:
        D.extras_in_background(extras_for(kind, u), log=lambda m: print(m, flush=True))       # a scan never waits for downloads: the evening refresh brings them
    prog = PROGRESS.get(kind, {})
    prog.update(done=0, total=len(by_sym))
    from . import cpu
    for sym, fs in sorted(by_sym.items()):
        cpu.gate()                         # a batch job: keeps to its share of the processor (ps/cpu.py)
        prog["done"] = prog.get("done", 0) + 1
        tfs = set().union(*(E.timeframes(f) for f in fs))
        try:
            fr = frames_fn(sym, tfs)
        except Exception:
            continue
        if not fr:
            continue
        st = {"symbol": sym, "matched": 0, "bull": 0, "bear": 0, "cond_passed": 0, "cond_total": 0, "near": [], "close": None, "rvol": None}
        any_data = False
        d = fr.get("d")
        last_day = _day(d.index[-1]) if d is not None and len(d) else None
        if last_day == today:
            fresh += 1
        if kind == "eod":
            if session is None:
                session = _session_day(frames_fn, by_sym, today)
            if last_day != session or (real and session == today and _after_close(now, today) and not D.whole_day(sym, "1d", today)):
                missing.append(sym)         # no (finished) candle for the scan day: left out, not scored on an older one
                continue
        if min_bars and d is not None and len(d) < min_bars and any(_base_tf(f) == "d" for f in fs):
            short.append(sym)               # EMA 89 and Ichimoku (52 bars and a 26-bar shift) need a long warm-up
            fs = [f for f in fs if _base_tf(f) != "d"]
            if not fs:
                continue
        st["extra"] = _extra(sym, d)
        for f in fs:
            base = fr.get(_base_tf(f))
            if kind == "intraday" and base is not None and len(base) and _day(base.index[-1]) != today:
                continue        # no candle from today yet (early, or a holiday): yesterday's bars are not today's signal
            lim = stale_before.get(_base_tf(f))
            if lim is not None and base is not None and len(base) and base.index[-1] < lim:
                continue        # this stock's prices stopped (stream cut, no trades): its old candle is not a signal now
            r = E.evaluate(fr, f)
            if r["passed"] or not r["missing"]:
                any_data = True
            last = base.iloc[-1] if base is not None and len(base) else None
            if last is not None and st["close"] is None:
                st["close"] = _f(last.get("close"))
                st["rvol"] = _f(last.get("rvol"))
            if f.get("in_score", True):
                st["cond_passed"] += r["passed"]
                st["cond_total"] += r["total"]
            if r["match"]:
                rank = _f(last.get(f.get("rank_by", "rvol"))) if last is not None else None
                bt = base.index[-1] if base is not None and len(base) else None
                det = {"conditions": [{"text": c["text"], "values": c["values"]} for c in r["conditions"]],
                       "close": st["close"], "bar_time": str(bt) if bt is not None else None}
                if kind == "intraday" and bt is not None and f["timeframe"] in BAR_MIN:
                    end = D.bar_end(_ist(bt), BAR_MIN[f["timeframe"]])
                    det["bar_close"] = str(end)
                    det["forming"] = bool(_ist(now) < end)
                hits.append({"filter_id": f["id"], "symbol": sym, "bias": f["bias"], "rank_value": rank, "details": det})
                if f.get("in_score", True):
                    st["matched"] += 1
                    if f["bias"] in ("bull", "bear"):
                        st[f["bias"]] += 1
            elif f.get("in_score", True) and r["total"] >= 2 and r["total"] - r["passed"] == 1 and not r["missing"]:
                miss = next(c["text"] for c in r["conditions"] if not c["ok"])
                st["near"].append({"filter_id": f["id"], "missing": miss})
        if any_data:
            stats.append(st)
    checked = len(stats) + len(missing)
    # before 09:30 no 15-minute candle has closed: that is a scan with nothing to read yet, not a computer without prices
    if real and save and not stats and (kind == "eod" or not D.have_any(u)):
        raise NoPrices("There are no stock prices on this computer yet" + (", or none from today" if missing else "")
                       + ". Is the internet connected? The download is tried again by itself.")
    if kind == "eod" and need_today and checked and 100.0 * fresh / checked < float(cfg.get("eod_fresh_pct", 95.0)):
        raise NotOutYet(f"today's closing prices are in for {fresh} of {checked} stocks (waiting for {cfg.get('eod_fresh_pct', 98.0):g}%;"
                        f" missing {', '.join(sorted(missing)[:8])}{'…' if len(missing) > 8 else ''}); trying again later")
    dropped = []
    if kind == "intraday" and real and save and hits:
        from . import verify as VER         # hits on polled stocks: checked against the broker's own candles
        from .feed import runtime as RT
        with RT.kind("verify"):
            hits, dropped = VER.verify(hits, {f["id"]: f for f in fl}, today, closed_by=closed_by)
    from . import heal as HEAL
    hits, held = HEAL.guard_hits(hits, kind, now=pd.Timestamp(now).timestamp())
    filled = HEAL.take_filled()
    if filled and save:
        HEAL.event("candles_filled", f"the live feed missed {sum(filled.values())} five-minute candle{'s' if sum(filled.values()) > 1 else ''}"
                   f" for {len(filled)} stock{'s' if len(filled) > 1 else ''} ({', '.join(sorted(filled)[:5])}{'…' if len(filled) > 5 else ''})",
                   "filled them from Yahoo's candles for this scan", source="broker")
    day = (session or today) if kind == "eod" else today          # an end-of-day scan is about the day of its candles
    as_of = M.now_ist().isoformat(timespec="seconds") if kind == "intraday" else str(day)[:10]
    missing.sort()
    if not save:
        return {"hits": hits, "stats": stats, "held": held, "missing": missing, "session": str(session) if session else None}
    prev = S.first_seen_today(tag(kind, index), str(day)[:10])
    seen_now = M.now_ist().isoformat(timespec="seconds")
    for h in hits:
        key = (h["filter_id"], h["symbol"])
        h["is_new"] = key not in prev
        h["details"]["first_seen"] = prev.get(key) or seen_now
    sus = sum(1 for h in hits if h["details"].get("suspect"))
    partial = (f"no data today: {len(missing)} of {checked} stocks had no candle for {session}, left out "
               f"({', '.join(missing[:6])}{'…' if len(missing) > 6 else ''})") if missing else ""
    if kind == "eod" and checked:
        cover = f"coverage {checked - len(missing)}/{checked} stocks"
        final = M.now_ist().hour >= 22 and missing
        partial = ", ".join(x for x in (cover + (" (the 22:00 run uses the data that is there)" if final else ""), partial) if x)
    early_note = "early mode: includes forming candles" if kind == "intraday" and early else ""
    if short:
        partial = ", ".join(x for x in (partial, f"not enough history: {len(short)} stocks with fewer than {min_bars} daily bars "
                                                 f"({', '.join(short[:6])}{'…' if len(short) > 6 else ''})") if x)
    ver = f"{len(dropped)} dropped after checking the broker's candles" if dropped else ""
    note = ", ".join(x for x in (partial, early_note, ver, f"{sus} on suspect prices" if sus else "", f"{len(held)} held back" if held else "") if x)
    if dropped:
        HEAL.event("signals_unverified", f"{len(dropped)} intraday signal{'s' if len(dropped) > 1 else ''} did not hold on the broker's own candles"
                   f" ({', '.join(sorted({h['symbol'] for h in dropped})[:5])})", "dropped them from this scan", level="guard")
    if held:
        HEAL.event("signals_held", f"{len(held)} {kind} signal{'s' if len(held) > 1 else ''} rested on suspect prices"
                   f" ({', '.join(sorted({h['symbol'] for h in held})[:5])})", "held them back from this scan", level="guard")
    ps, plans = None, {}
    if real:                           # each hit's levels as they were now: an earlier scan is shown with its own
        try:
            from . import paper as PAPER
            from . import plan as PLAN
            ps = PAPER.settings()
            bias = {f["id"]: f["bias"] for f in fl}
            for h in hits:
                k = (h["symbol"], PLAN.side_for(bias.get(h["filter_id"])))
                if k not in plans:
                    plans[k] = PLAN.for_symbol(h["symbol"], kind, "bear" if k[1] == "sell" else "bull", ps)
                if plans[k]:
                    h["details"]["plan"] = plans[k]
        except Exception:
            plans = {}
    sid = S.save_scan(tag(kind, index), started, as_of, source, hits, stats, note=note, missing=missing)
    from . import events as EV
    EV.publish("scan_done", {"scan": kind, "id": sid, "hits": len(hits), "new": sum(1 for h in hits if h.get("is_new")), **({"index": index} if index else {})})
    if index:                          # the signal ledger keeps the record of the scans of all stocks only
        return {"id": sid, "hits": len(hits), "symbols": len(stats), "held": len(held), "missing": len(missing), "seconds": round(time.time() - started, 1)}
    try:                               # the signal ledger: every signal, traded or not, for the filters' real record
        from . import ledger as LED
        from . import paper as PAPER
        t = _ist(now)
        # an end-of-day scan run before the close reads candles that are still forming: not a signal of the day's close
        if not (kind == "eod" and t.date() == today and str(day)[:10] == str(today) and M.is_trading_day(today) and t.hour * 60 + t.minute < 15 * 60 + 30):
            from . import plan as PLAN
            LED.STATE["recorded"] += LED.record(kind, hits, fl, str(day)[:10], PAPER.settings(), plan_fn=None if not plans else
                                                lambda s, k, b, st: plans.get((s, PLAN.side_for(b))) or PLAN.for_symbol(s, k, b, st))
    except Exception as e:
        from . import ledger as LED
        LED.STATE["error"] = f"could not record signals: {e}"[:200]
    return {"id": sid, "hits": len(hits), "symbols": len(stats), "held": len(held), "missing": len(missing),
            "seconds": round(time.time() - started, 1)}


NO_FILTERS = {"eod": "every end-of-day screener is switched off or removed, so there was nothing to look for",
              "intraday": "every intraday screener is switched off or removed, so there was nothing to look for"}


def _scan_nothing(kind, started, today, source, need_today, frames_fn, u, real, index=""):
    """A scan without one screener to run: kept, empty and saying why. The evening's other work (your setups, the email)
    goes by the day's scan, and an empty list must not look like a computer without prices."""
    if real and not D.have_any(u):
        raise NoPrices("There are no stock prices on this computer yet. Is the internet connected? The download is tried again by itself.")
    day = today if need_today or kind != "eod" else _session_day(frames_fn, D.members(u, "nse_cash"), today)
    sid = S.save_scan(tag(kind, index), started, M.now_ist().isoformat(timespec="seconds") if kind == "intraday" else str(day)[:10], source, [], [], note=NO_FILTERS[kind])
    from . import events as EV
    EV.publish("scan_done", {"scan": kind, "id": sid, "hits": 0, "new": 0})
    return {"id": sid, "hits": 0, "symbols": 0, "held": 0, "missing": 0, "seconds": round(time.time() - started, 1)}


def carry(kind, prev, note, now=None):
    """A scan with nothing new to read (no filter's candle has closed since `prev`, and no data or setting changed):
    the previous scan's hits and stock figures are filed again under this mark, after the suspect-price hold is
    checked again. A full scan of the same candles would find exactly the same, at many times the cost."""
    from . import heal as HEAL
    started = time.time()
    now = now or M.now_ist()
    hits, stats = S.hits(prev["id"]), S.stats(prev["id"])
    hits, held = HEAL.guard_hits(hits, kind, now=pd.Timestamp(now).timestamp())
    for h in hits:
        h["is_new"] = 0
    note = ", ".join(x for x in (note, f"{len(held)} held back" if held else "") if x)
    sid = S.save_scan(kind, started, now.isoformat(timespec="seconds"), prev.get("source") or "", hits, stats, note=note,
                      missing=prev.get("missing") or [])
    from . import events as EV
    EV.publish("scan_done", {"scan": kind, "id": sid, "hits": len(hits), "new": 0, "carried": prev["id"]})
    return {"id": sid, "hits": len(hits), "symbols": len(stats), "held": len(held), "carried": prev["id"],
            "seconds": round(time.time() - started, 2)}


BAR_MIN = {"1m": 1, "3m": 3, "5m": 5, "10m": 10, "15m": 15, "30m": 30, "1h": 60}
STALE = {"m1": pd.Timedelta(minutes=3), "m3": pd.Timedelta(minutes=6), "m10": pd.Timedelta(minutes=20), "m5": pd.Timedelta(minutes=10), "m15": pd.Timedelta(minutes=30), "m30": pd.Timedelta(minutes=60),
         "h1": pd.Timedelta(minutes=90)}                                               # forming candles counted
STALE_CLOSED = {"m1": pd.Timedelta(minutes=4), "m3": pd.Timedelta(minutes=9), "m10": pd.Timedelta(minutes=30), "m5": pd.Timedelta(minutes=15), "m15": pd.Timedelta(minutes=45), "m30": pd.Timedelta(minutes=90),
                "h1": pd.Timedelta(minutes=135)}                                       # closed candles only: one bar older


def _stale_limits(now, today, early=False):
    """During market hours: the oldest a stock's latest candle may start and still count, per timeframe (a 15-minute
    filter needs a candle from the last 30 minutes). None outside market hours, when the day's last candle is fine."""
    try:
        now = pd.Timestamp(now)
        now = now.tz_convert(M.IST) if now.tzinfo else now.tz_localize(M.IST)
    except Exception:
        return {}
    if now.date() != today or not (9 * 60 + 15 <= now.hour * 60 + now.minute <= 15 * 60 + 30):
        return {}
    return {tf: now - gap for tf, gap in (STALE if early else STALE_CLOSED).items()}


def _after_close(now, today):
    n = _ist(now)
    return n.date() == today and n.hour * 60 + n.minute >= 15 * 60 + 30


def _ist(t):
    t = pd.Timestamp(t)
    return t.tz_convert(M.IST) if t.tzinfo else t.tz_localize(M.IST)


def _session_day(frames_fn, by_sym, today, sample=40):
    """The day an EOD scan run without need_today scores: the latest daily candle day most stocks share (today
    once its closing prices are in, otherwise the last session)."""
    days = {}
    for sym in sorted(by_sym)[:sample]:
        try:
            d = frames_fn(sym, {"d"}).get("d")
        except Exception:
            continue
        if d is not None and len(d):
            k = _day(d.index[-1])
            days[k] = days.get(k, 0) + 1
    return max(days, key=lambda k: (days[k], k)) if days else today


def _extra(sym, d):
    """Numbers the score's trading tags need: 20-day average turnover (rupees) and today's gap."""
    out = {}
    try:
        src = d if d is not None and len(d) and "volume" in d else D._load(sym, "1d")
        if src is not None and len(src) and "volume" in src:
            t = (src["close"].astype(float) * src["volume"].astype(float)).iloc[-20:]
            if len(t):
                out["turnover"] = round(float(t.mean()), 0)
            if len(src) >= 2 and "open" in src:
                pc, o = float(src["close"].iloc[-2]), float(src["open"].iloc[-1])
                if pc > 0:
                    out["gap_pct"] = round(100 * (o / pc - 1), 2)
    except Exception:
        pass
    return out


def _day(ts):
    try:
        return (ts.tz_convert(M.IST) if ts.tzinfo else ts).date()
    except AttributeError:
        return ts.date()


def _f(x):
    try:
        x = float(x)
        return None if x != x else round(x, 2)
    except (TypeError, ValueError):
        return None


EOD_WAIT = {"day": None, "missing": [], "have": 0, "total": 0}   # the last end-of-day attempt that found too few closes


def run_quiet(kind, log=print, refresh=True, index=None):
    """run_now for a background thread: a failure is logged and shown on the status line, not raised."""
    try:
        return run_index(kind, index, log=log, refresh=refresh) if index else run_now(kind, log=log, refresh=refresh)
    except Exception as e:
        log(f"panchasutra: {kind} scan failed: {e}")
        return {"error": str(e)[:200]}


def _index_scan(kind, index, log, refresh, fresh=()):
    """The scan of one index's stocks, outside ones included: prices for those the app does not keep are fetched first."""
    from . import indices as IX
    from . import live as LIVE
    syms = IX.members(index)
    u = D.universe()
    live = kind == "intraday" and LIVE.active()
    if refresh:
        D.bootstrap({"fno": syms, "cash": syms}, log=log, label=f"Downloading price history for {index}")          # only what is missing
        have = set(fresh) | (set(u["cash"]) if live else set())          # just refreshed, or fed by the broker
        need = [s for s in syms if s not in have]
        if need and kind == "intraday":
            D.refresh_today_free(need, log=log)
        elif need:
            D.refresh_eod({"fno": need, "cash": need}, log=log)
    return scan(kind, source=LIVE.describe() if kind == "intraday" else "daily bars", index=index, members=syms)


def run_index(kind, index, log=print, refresh=True):
    """"Run now" with an index chosen. One scan of each kind at a time, as ever."""
    with _RUN_LOCK:
        if RUNNING[kind]:
            return {"busy": True}
        RUNNING[kind] = True
    try:
        res = _index_scan(kind, index, log, refresh)
        log(f"panchasutra: {kind} scan of {index} done: {res}")
        ERRORS[kind] = None
        return res
    except Exception as e:
        ERRORS[kind] = str(e)[:200]
        raise
    finally:
        RUNNING[kind] = False


def run_now(kind, log=print, refresh=True, session=None):
    """Refresh the data this scan needs, then scan. One scan of each kind at a time. session: an evening that was missed
    (its day), scanned later; without it an end-of-day scan is about today."""
    from . import live as LIVE
    with _RUN_LOCK:
        if RUNNING[kind]:
            return {"busy": True}
        RUNNING[kind] = True
    try:
        u = D.universe()
        if kind == "intraday":
            live = LIVE.active()
            if refresh and not live:
                st = settings()
                D.refresh_today_free(D.members(u, st["free_intraday_universe"]), log=log)
            source = LIVE.describe()
            syms = None
            if not live and settings()["free_intraday_universe"] == "fno_stocks":
                syms = set(u["fno"])
            res = scan("intraday", source=source, symbols=syms)
        else:
            now = M.now_ist()
            # before today's closing prices are out, "run now" is about the last finished day (nothing to wait for)
            need = refresh and session is None and M.is_trading_day(now.date()) and now.hour < 22 and D.day_over(now, now.date())
            if refresh:
                from .feed import runtime as RT
                again = EOD_WAIT["day"] == now.date() and EOD_WAIT["missing"]
                with RT.kind("eod"):             # the evening work has its own part of the broker's request allowance
                    # a retry downloads only the stocks still missing today's candle, not all of them again
                    D.refresh_eod({**u, "cash": EOD_WAIT["missing"]} if again else u, log=log)
                    if not again:
                        D.fetch_extras(extras_for("eod", u), log=log)          # the other NSE stocks that a screener of "all NSE stocks" reads
                from . import heal as HEAL
                HEAL.check_eod(sorted(set(u["cash"])), now.date())
            if need:                             # cheap first: is enough of today's closing data in yet?
                have, total, missing = D.eod_coverage(sorted(set(u["cash"])), now.date())
                pct = float(settings().get("eod_fresh_pct", 95.0))
                if total and 100.0 * have / total < pct:
                    EOD_WAIT.update(day=now.date(), missing=missing, have=have, total=total)
                    raise NotOutYet(f"waiting for closing prices ({have} of {total} stocks have today's candle, {pct:g}% needed);"
                                    f" trying again later for the other {len(missing)}")
                EOD_WAIT.update(day=None, missing=[], have=have, total=total)
            from . import nse
            src = f"NSE daily bars ({nse.STATE['source']})" if nse.STATE.get("source") and nse.STATE.get("ok") else "Yahoo daily bars"
            res = scan("eod", source=src, need_today=need)
        log(f"panchasutra: {kind} scan done: {res}")
        if kind == "eod":
            try:                       # the nightly job: outcomes the day's bars now settle
                from . import ledger as LED
                from . import cpu
                with cpu.job("ledger.resolve", "background"):
                    n = LED.resolve()
                LED.STATE.update(resolved=LED.STATE["resolved"] + n, last_resolve=M.now_ist().isoformat(timespec="seconds"), error=None)
                log(f"panchasutra: signal ledger: {n} outcomes added")
            except Exception as e:
                from . import ledger as LED
                LED.STATE["error"] = f"could not settle outcomes: {e}"[:200]
                log(f"panchasutra: signal ledger: {e}")
            try:                       # the AI intraday model learns again once a week, after the close
                from . import ai_intraday as AI
                from . import cpu
                if AI.due() and cpu.background_allowed():
                    AI.train_in_background(log=log)
            except Exception as e:
                log(f"panchasutra: AI intraday: {e}")
        chosen = settings().get(f"scan_index_{kind}")
        if chosen and session is None:                        # the chosen index is kept up to date beside the scan of all stocks
            try:
                done = () if not refresh else u["cash"] if kind == "eod" or live else D.members(u, settings()["free_intraday_universe"])
                _index_scan(kind, chosen, log, refresh=refresh, fresh=done)
            except Exception as e:
                log(f"panchasutra: {kind} scan of {chosen} failed: {e}")
        ERRORS[kind] = None
        return res
    except Exception as e:
        ERRORS[kind] = str(e)[:200]
        raise
    finally:
        RUNNING[kind] = False


FIELDS = I.FIELDS
