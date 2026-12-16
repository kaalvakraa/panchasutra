"""The two scans: intraday (the 15-minute and 1-hour filters, every 5 minutes on the forming candles) and EOD
(the daily filters, once after the close). Each scan evaluates every active filter on every stock in its
universe and stores the hits with the values that matched, plus per-stock counts for the score."""
import json
import threading
import time
from pathlib import Path

import pandas as pd

from sm import market as M

from . import data as D
from . import engine as E
from . import indicators as I
from . import store as S

BUILTIN = Path(__file__).resolve().parent / "filters" / "panchasutra_filters.json"
USER_FILTERS = D.DIR / "filters.json"          # optional: your own edited copy, used instead of the built-in one
SETTINGS = D.DIR / "settings.json"
DEFAULTS = {"apply_fixes": False, "disabled": [], "free_intraday_universe": "fno_stocks", "eod_time": "16:15", "record_ticks": False,
            "heal": True, "heal_hold": False}
RUNNING = {"intraday": False, "eod": False}
PROGRESS = {"intraday": {"done": 0, "total": 0}, "eod": {"done": 0, "total": 0}}
ERRORS = {"intraday": None, "eod": None}     # why the last run of each kind failed (None after a good run)
_RUN_LOCK = threading.Lock()


def settings():
    try:
        return {**DEFAULTS, **json.loads(SETTINGS.read_text())}
    except Exception:
        return dict(DEFAULTS)


def save_settings(changes):
    s = settings()
    for k in DEFAULTS:
        if k in changes:
            s[k] = changes[k]
    SETTINGS.write_text(json.dumps(s, indent=1))
    return s


def filters(all_=False):
    """The filter definitions, with the known-quirk fixes applied when that setting is on."""
    p = USER_FILTERS if USER_FILTERS.exists() else BUILTIN
    fl = json.loads(p.read_text())
    st = settings()
    out = []
    for f in fl:
        f = dict(f)
        f["enabled"] = f["id"] not in st["disabled"]
        f["fixed"] = bool(st["apply_fixes"] and f.get("fix"))
        if f["fixed"]:
            f = {**E.apply_fix(f), "enabled": f["enabled"], "fixed": True}
        if all_ or f["enabled"]:
            out.append(f)
    return out


def _base_tf(f):
    return {"15m": "m15", "1h": "h1"}.get(f["timeframe"], "d")


class NotOutYet(RuntimeError):
    """Today's closing prices haven't reached the app yet (NSE publishes them in the evening)."""


def scan(kind, frames_fn=None, universe=None, today=None, source="", save=True, symbols=None, need_today=False, now=None):
    """Run one scan. frames_fn(sym, tfs) -> {tf: indicator table}; defaults to the stored and live bars.
    need_today (end of day): refuse to save a scan when most stocks have no daily bar for today yet, so the
    scheduler tries again later instead of filing yesterday's prices as today's results."""
    started = time.time()
    today = today or M.now_ist().date()
    now = now or M.now_ist()
    stale_before = _stale_limits(now, today) if kind == "intraday" else {}
    fl = [f for f in filters() if f["scan"] == kind]
    u = universe or D.universe()
    if frames_fn is None:
        from . import live as LIVE

        def frames_fn(sym, tfs):
            return D.frames(sym, tfs, live_1m=LIVE.bars_1m(sym), today=today)
    by_sym = {}
    for f in fl:
        for s in D.members(u, f["universe"]):
            by_sym.setdefault(s, []).append(f)
    if symbols is not None:
        by_sym = {s: v for s, v in by_sym.items() if s in symbols}
    hits, stats, fresh = [], [], 0
    prog = PROGRESS.get(kind, {})
    prog.update(done=0, total=len(by_sym))
    for sym, fs in sorted(by_sym.items()):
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
        if d is not None and len(d) and _day(d.index[-1]) == today:
            fresh += 1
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
                hits.append({"filter_id": f["id"], "symbol": sym, "bias": f["bias"], "rank_value": rank,
                             "details": {"conditions": [{"text": c["text"], "values": c["values"]} for c in r["conditions"]],
                                         "close": st["close"], "bar_time": str(base.index[-1]) if base is not None and len(base) else None}})
                if f.get("in_score", True):
                    st["matched"] += 1
                    if f["bias"] in ("bull", "bear"):
                        st[f["bias"]] += 1
            elif f.get("in_score", True) and r["total"] >= 2 and r["total"] - r["passed"] == 1 and not r["missing"]:
                miss = next(c["text"] for c in r["conditions"] if not c["ok"])
                st["near"].append({"filter_id": f["id"], "missing": miss})
        if any_data:
            stats.append(st)
    if need_today and kind == "eod" and stats and fresh < len(stats) / 2:
        raise NotOutYet(f"today's closing prices are in for only {fresh} of {len(stats)} stocks; trying again later")
    from . import heal as HEAL
    hits, held = HEAL.guard_hits(hits, kind, now=pd.Timestamp(now).timestamp())
    filled = HEAL.take_filled()
    if filled and save:
        HEAL.event("candles_filled", f"the live feed missed {sum(filled.values())} five-minute candle{'s' if sum(filled.values()) > 1 else ''}"
                   f" for {len(filled)} stock{'s' if len(filled) > 1 else ''} ({', '.join(sorted(filled)[:5])}{'…' if len(filled) > 5 else ''})",
                   "filled them from Yahoo's candles for this scan", source="broker")
    as_of = M.now_ist().isoformat(timespec="seconds") if kind == "intraday" else today.isoformat()
    if not save:
        return {"hits": hits, "stats": stats, "held": held}
    prev = S.last_hits_today(kind, today.isoformat())
    for h in hits:
        h["is_new"] = (h["filter_id"], h["symbol"]) not in prev
    sus = sum(1 for h in hits if h["details"].get("suspect"))
    note = ", ".join(x for x in (f"{sus} on suspect prices" if sus else "", f"{len(held)} held back" if held else "") if x)
    if held:
        HEAL.event("signals_held", f"{len(held)} {kind} signal{'s' if len(held) > 1 else ''} rested on suspect prices"
                   f" ({', '.join(sorted({h['symbol'] for h in held})[:5])})", "held them back from this scan", level="guard")
    sid = S.save_scan(kind, started, as_of, source, hits, stats, note=note)
    return {"id": sid, "hits": len(hits), "symbols": len(stats), "held": len(held), "seconds": round(time.time() - started, 1)}


STALE = {"m15": pd.Timedelta(minutes=30), "h1": pd.Timedelta(minutes=90)}


def _stale_limits(now, today):
    """During market hours: the oldest a stock's latest candle may start and still count, per timeframe (a 15-minute
    filter needs a candle from the last 30 minutes). None outside market hours, when the day's last candle is fine."""
    try:
        now = pd.Timestamp(now)
        now = now.tz_convert(M.IST) if now.tzinfo else now.tz_localize(M.IST)
    except Exception:
        return {}
    if now.date() != today or not (9 * 60 + 15 <= now.hour * 60 + now.minute <= 15 * 60 + 30):
        return {}
    return {tf: now - gap for tf, gap in STALE.items()}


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


def run_quiet(kind, log=print, refresh=True):
    """run_now for a background thread: a failure is logged and shown on the status line, not raised."""
    try:
        return run_now(kind, log=log, refresh=refresh)
    except Exception as e:
        log(f"panchasutra: {kind} scan failed: {e}")
        return {"error": str(e)[:200]}


def run_now(kind, log=print, refresh=True):
    """Refresh the data this scan needs, then scan. One scan of each kind at a time."""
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
            if refresh:
                D.refresh_eod(u, log=log)
                from . import heal as HEAL
                HEAL.check_eod(sorted(set(u["cash"])), M.now_ist().date())
            from . import nse
            src = f"NSE daily bars ({nse.STATE['source']})" if nse.STATE.get("source") and nse.STATE.get("ok") else "Yahoo daily bars"
            now = M.now_ist()
            res = scan("eod", source=src, need_today=refresh and M.is_trading_day(now.date()) and now.hour < 22)
        log(f"panchasutra: {kind} scan done: {res}")
        ERRORS[kind] = None
        return res
    except Exception as e:
        ERRORS[kind] = str(e)[:200]
        raise
    finally:
        RUNNING[kind] = False


FIELDS = I.FIELDS
