"""The signal ledger: every signal the scans find, traded or not, and how it turned out.

Nothing in the app said which of the 28 filters actually earns money. This module keeps the evidence.

signal   one row per filter, stock and day (an intraday hit seen at 10:05 and again at 10:10 is one signal),
         written when the scan first finds it and never changed afterwards (database triggers refuse it):
         first-seen time, bar time and bar-close time, filter id and a hash of its definition, ISIN where known,
         family, direction, the price at the signal, the suggested plan (entry, stop, target, quantity) and
         data quality (how the candles were checked, forming candle, prices in doubt) and the market's condition.
outcome  one row per signal and horizon, added once the bars for it exist, also never changed:
         plan  the suggested plan played out on the stored bars: it starts only if the price reaches the entry;
               the stop counts first when one bar touches both; an opening gap past the stop exits at the open;
               intraday plans close at 15:20, end-of-day plans after 5 trading days. R is the result in units of
               the plan's risk, after charges (ps/costs.json) for the plan's quantity.
         1d, 3d, 5d  the move from the signal's price to the close 1, 3 and 5 trading days later, in the signal's
               direction (before charges), with the best and worst move on the way.
A nightly job (after the end-of-day scan) adds the outcomes that have become known.

scorecard() turns this into win rate, average R and expectancy per filter and per family. It also shows the family
weight the plan formula would give, w = (n * e + K * E0) / (n + K), but the score keeps equal weights until each
family has enough resolved signals and you choose to use them; the numbers are shown, not acted on."""
import hashlib
import json
import sqlite3
import threading

import pandas as pd

from sm import market as M

DB = M.DATA / "ps" / "ledger.db"
HORIZONS = (1, 3, 5)
PLAN_DAYS = 5               # an end-of-day plan still open after this many trading days closes at that day's close
SQUARE_OFF = "15:20"        # intraday plans close here, as paper trades do
GIVE_UP_DAYS = 45          # a signal whose bars never arrive (suspended, renamed) stops being tried after this
K = 30                      # resolved signals a family needs before its own record outweighs the neutral prior
E0 = 0.0                    # the neutral prior: no edge
_LOCK = threading.RLock()
_STATE = {"conn": None, "db": None}
STATE = {"error": None, "recorded": 0, "resolved": 0, "last_resolve": None}

SCHEMA = """
CREATE TABLE IF NOT EXISTS signal (
  id INTEGER PRIMARY KEY, kind TEXT, day TEXT, filter_id INTEGER, filter_version TEXT, symbol TEXT, isin TEXT,
  family TEXT, direction TEXT, first_seen TEXT, bar_time TEXT, bar_close TEXT, price REAL,
  entry REAL, stop REAL, target REAL, qty INTEGER, conditions TEXT, quality TEXT,
  UNIQUE (kind, day, filter_id, symbol));
CREATE TABLE IF NOT EXISTS outcome (
  signal_id INTEGER, horizon TEXT, result TEXT, r REAL, ret_pct REAL, best_pct REAL, worst_pct REAL,
  exit_price REAL, exit_time TEXT, costs REAL, resolved_at TEXT, PRIMARY KEY (signal_id, horizon));
CREATE INDEX IF NOT EXISTS signal_filter ON signal (filter_id);
CREATE TRIGGER IF NOT EXISTS signal_no_update BEFORE UPDATE ON signal BEGIN SELECT RAISE(ABORT, 'the ledger is append-only'); END;
CREATE TRIGGER IF NOT EXISTS signal_no_delete BEFORE DELETE ON signal BEGIN SELECT RAISE(ABORT, 'the ledger is append-only'); END;
CREATE TRIGGER IF NOT EXISTS outcome_no_update BEFORE UPDATE ON outcome BEGIN SELECT RAISE(ABORT, 'the ledger is append-only'); END;
CREATE TRIGGER IF NOT EXISTS outcome_no_delete BEFORE DELETE ON outcome BEGIN SELECT RAISE(ABORT, 'the ledger is append-only'); END;
"""


def _conn():
    with _LOCK:
        if _STATE["conn"] is None or _STATE["db"] != DB:
            DB.parent.mkdir(parents=True, exist_ok=True)
            from . import store as S
            S._set_aside(DB, "signals' record")
            c = sqlite3.connect(DB, check_same_thread=False, isolation_level=None)
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(SCHEMA)
            _STATE.update(conn=c, db=DB)
        return _STATE["conn"]


def close():
    with _LOCK:
        if _STATE["conn"] is not None:
            _STATE["conn"].close()
        _STATE.update(conn=None, db=None)


def version(f):
    """A short hash of what a filter tests, so a changed filter starts a new record."""
    core = {k: f.get(k) for k in ("timeframe", "bias", "all", "any", "market", "universe", "fixed")}
    return hashlib.sha1(json.dumps(core, sort_keys=True, default=str).encode()).hexdigest()[:10]


def _isin_of():
    try:
        from . import symbols as SYM
        d = SYM._read().get("isin") or {}
        return {s: i for i, s in d.items()}
    except Exception:
        return {}


def _direction(bias, fam):
    from . import score as SCORE
    if fam in SCORE.SETUP or bias not in ("bull", "bear"):
        return "setup"
    return "long" if bias == "bull" else "short"


def record(kind, hits, filters, day, settings=None, plan_fn=None):
    """Write the signals of one saved scan. Signals already in the ledger for that day are left alone.
    Returns how many were new."""
    from . import plan as PLAN
    from . import score as SCORE
    plan_fn = plan_fn or PLAN.for_symbol
    by_id = {f["id"]: f for f in filters}
    isin = _isin_of()
    try:                               # the plan is kept at full size; the market's condition is kept next to it
        from . import marketcheck as MC
        market = MC.brief(MC.state())
    except Exception:
        market = None
    rows = []
    for h in hits:
        f = by_id.get(h["filter_id"])
        if f is None:
            continue
        det = h.get("details") or {}
        fam = SCORE.family(f)
        try:
            p = plan_fn(h["symbol"], kind, f["bias"], settings) or {}
        except Exception:
            p = {}
        q = {k: det[k] for k in ("verified", "forming", "suspect") if det.get(k)}
        if market:
            q["market"] = market
        rows.append((kind, str(day), f["id"], version(f), h["symbol"], isin.get(h["symbol"]), fam, _direction(f["bias"], fam),
                     det.get("first_seen") or M.now_ist().isoformat(timespec="seconds"), det.get("bar_time"), det.get("bar_close"),
                     det.get("close"), p.get("entry"), p.get("stop"), p.get("target1"), p.get("qty"),
                     json.dumps(det.get("conditions") or [], default=str), json.dumps(q)))
    if not rows:
        return 0
    with _LOCK:
        c = _conn()
        before = c.total_changes
        c.execute("BEGIN")
        c.executemany("INSERT OR IGNORE INTO signal (kind, day, filter_id, filter_version, symbol, isin, family, direction, first_seen,"
                      " bar_time, bar_close, price, entry, stop, target, qty, conditions, quality)"
                      " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        c.execute("COMMIT")
        return c.total_changes - before


# ----------------------------------------------------------------------------- outcomes
def _bars(sym, tf):
    from . import data as D
    return D._load(sym, tf)


def _after_signal(daily, day, now=None, sym=None):
    """Finished daily bars after the signal's day, oldest first: today's counts once the market has shut, because an
    outcome is never changed once it is written."""
    if daily is None or not len(daily):
        return daily
    now = now or M.now_ist()
    idx = pd.DatetimeIndex([t.date() for t in daily.index])
    from . import data as D
    shut = now.hour * 60 + now.minute >= 15 * 60 + 30 and (sym is None or D.whole_day(sym, "1d", now.date()))
    done = idx <= pd.Timestamp(now.date()) if shut else idx < pd.Timestamp(now.date())
    return daily[(idx > pd.Timestamp(day)) & done]


def _started_at(side, entry, bars):
    """The price a plan was entered at: its entry, or the open of the bar that opened past it (as in play)."""
    buy = side == "long"
    for _, b in bars.iterrows():
        o, h, l = (float(b.get(k, b["close"])) for k in ("open", "high", "low"))
        if (h >= entry) if buy else (l <= entry):
            return max(o, entry) if buy else min(o, entry)
    return entry


def play(side, entry, stop, target, bars, square_off=None):
    """Play a plan out on bars (open, high, low, close; oldest first). Returns (result, exit price, exit time) where
    result is target, stop, gap stop, time, or None when the price never reached the entry. Pure, so it is testable.
    The entry is a stop order: it fills at the entry, or at the open when the bar opens past it. The stop counts first
    when one bar touches both the stop and the target (the bar does not say which came first)."""
    buy = side == "long"
    filled = False
    last = None
    for t, b in bars.iterrows():
        if square_off is not None and t.strftime("%H:%M") > square_off:
            break
        o, h, l, c = (float(b.get(k, b["close"])) for k in ("open", "high", "low", "close"))
        last = (c, t)
        if not filled:
            if (buy and h >= entry) or (not buy and l <= entry):
                filled = True
                start = o if (buy and o > entry) or (not buy and o < entry) else entry
                if (buy and start <= stop) or (not buy and start >= stop):
                    return "gap stop", start, t
                # once filled inside this bar, only a touch of the stop counts in the same bar (stop first)
                if (buy and l <= stop) or (not buy and h >= stop):
                    return "stop", stop, t
                if (buy and c >= target and start < target) or (not buy and c <= target and start > target):
                    return "target", target, t
            continue
        if (buy and o <= stop) or (not buy and o >= stop):
            return "gap stop", o, t
        if (buy and l <= stop) or (not buy and h >= stop):
            return "stop", stop, t
        if (buy and o >= target) or (not buy and o <= target):
            return "target", o, t
        if (buy and h >= target) or (not buy and l <= target):
            return "target", target, t
    if not filled:
        return None, None, None
    return "time", last[0], last[1]


DAY_COMPLETE = "15:10"       # an intraday plan is settled once that day's candles reach this start


def _written_after(sym, day):
    """The day's candles were stored after its close: a stock whose last trade came earlier than 15:10 just did not trade."""
    from . import data as D
    m5, d = _bars(sym, "5m"), pd.Timestamp(day).date()
    if m5 is None or not len(m5):
        return False
    later = (m5.index[-1].date() - d).days
    return later >= 2 or (later == 0 and D.whole_day(sym, "5m", d))        # the evenings since asked for that day again


def _scale(s, tf):
    """A split or bonus after the signal's day put the stored candles on another scale: the factor for its prices."""
    try:
        from . import adjust as ADJ
        return ADJ.factor_since(s["symbol"], s["day"], tf)
    except Exception:
        return 1.0


def _scaled(s, f):
    if f == 1.0:
        return s
    s = dict(s)
    for k in ("entry", "stop", "target", "price"):
        if s.get(k):
            s[k] = s[k] * f
    if s.get("qty"):
        s["qty"] = max(1, int(round(s["qty"] / f)))
    return s


def _resolve_plan(s, today, now):
    if not (s["entry"] and s["stop"] and s["target"]) or s["direction"] not in ("long", "short"):
        return None
    risk = abs(s["entry"] - s["stop"])
    if risk <= 0:
        return None
    if s["kind"] == "intraday":
        if s["day"] == str(today) and now.strftime("%H:%M") <= "15:30":
            return None                                        # the session is not over yet
        m5 = _bars(s["symbol"], "5m")
        if m5 is None or not len(m5):
            return None
        start = pd.Timestamp(s["bar_close"] or s["bar_time"] or f"{s['day']} 09:15")
        start = start.tz_convert(M.IST) if start.tzinfo else start.tz_localize(M.IST)
        day_bars = m5[(m5.index >= start) & (pd.DatetimeIndex([t.date() for t in m5.index]) == pd.Timestamp(s["day"]))]
        last = day_bars.index[-1].strftime("%H:%M") if len(day_bars) else ""
        if last < DAY_COMPLETE and not (last >= "14:30" and _written_after(s["symbol"], s["day"])):
            return None                                        # the rest of that day is not in yet: an outcome is for good
        f = _scale(s, "5m")
        s = _scaled(s, f)
        risk *= f
        res, px, t = play(s["direction"], s["entry"], s["stop"], s["target"], day_bars, square_off=SQUARE_OFF)
        product, bars = "intraday", day_bars
    else:
        after = _after_signal(_bars(s["symbol"], "1d"), s["day"], now, s["symbol"])
        if after is None or not len(after):
            return None
        f = _scale(s, "1d")
        s = _scaled(s, f)
        risk *= f
        res, px, t = play(s["direction"], s["entry"], s["stop"], s["target"], after.iloc[:PLAN_DAYS])
        if res in (None, "time") and len(after) < PLAN_DAYS:
            return None                                        # still running, or may still start
        product, bars = "delivery", after
    if res is None:
        return {"result": "not started", "r": None, "exit_price": None, "exit_time": None, "costs": 0.0}
    from . import costs as COST
    sgn = 1 if s["direction"] == "long" else -1
    qty = s["qty"] or max(int(100000 // s["entry"]), 1)
    at = _started_at(s["direction"], s["entry"], bars)
    buy_v, sell_v = (at * qty, px * qty) if sgn > 0 else (px * qty, at * qty)
    ch = COST.charges(product, buy_v, sell_v)["total"]
    r = (sgn * (px - at) * qty - ch) / (risk * qty)
    return {"result": res, "r": round(r, 3), "exit_price": round(px, 2), "exit_time": str(t), "costs": round(ch, 2)}


def _resolve_days(s, n, now=None):
    after = _after_signal(_bars(s["symbol"], "1d"), s["day"], now, s["symbol"])
    if after is None or len(after) < n or not s["price"]:
        return None
    s = _scaled(s, _scale(s, "1d"))
    w = after.iloc[:n]
    sgn = 1 if s["direction"] != "short" else -1
    ref = float(s["price"])
    ret = sgn * (float(w["close"].iloc[-1]) / ref - 1) * 100
    hi, lo = float(w["high"].max()), float(w["low"].min())
    best = (hi / ref - 1) * 100 if sgn > 0 else (1 - lo / ref) * 100
    worst = (lo / ref - 1) * 100 if sgn > 0 else (1 - hi / ref) * 100
    risk = abs(s["entry"] - s["stop"]) if s["entry"] and s["stop"] else None
    r = (ret / 100 * ref / risk) if risk else None
    return {"result": "measured", "r": round(r, 3) if r is not None else None, "ret_pct": round(ret, 2),
            "best_pct": round(best, 2), "worst_pct": round(worst, 2), "exit_price": round(float(w["close"].iloc[-1]), 2),
            "exit_time": str(w.index[-1])[:10]}


def resolve(today=None, now=None, limit=5000):
    """Add the outcomes that the stored bars now settle. Returns how many were added."""
    now = now or M.now_ist()
    today = today or now.date()
    with _LOCK:
        c = _conn()
        c.row_factory = sqlite3.Row
        have = {}
        for sid, hz in c.execute("SELECT signal_id, horizon FROM outcome"):
            have.setdefault(sid, set()).add(hz)
        oldest = str(pd.Timestamp(today) - pd.Timedelta(days=GIVE_UP_DAYS))[:10]
        todo = [dict(r) for r in c.execute("SELECT * FROM signal WHERE day >= ? ORDER BY id", (oldest,))
                if len(have.get(r["id"], ())) < 1 + len(HORIZONS)][:limit]
        c.row_factory = None
    out = []
    stamp = now.isoformat(timespec="seconds")
    for s in todo:
        done = have.get(s["id"], set())
        jobs = [("plan", lambda s=s: _resolve_plan(s, today, now))] + [(f"{n}d", lambda s=s, n=n: _resolve_days(s, n, now)) for n in HORIZONS]
        for hz, fn in jobs:
            if hz in done:
                continue
            try:
                o = fn()
            except Exception:
                o = None
            if o:
                out.append((s["id"], hz, o.get("result"), o.get("r"), o.get("ret_pct"), o.get("best_pct"), o.get("worst_pct"),
                            o.get("exit_price"), o.get("exit_time"), o.get("costs"), stamp))
    if out:
        with _LOCK:
            c = _conn()
            c.execute("BEGIN")
            c.executemany("INSERT OR IGNORE INTO outcome VALUES (?,?,?,?,?,?,?,?,?,?,?)", out)
            c.execute("COMMIT")
    return len(out)


# ----------------------------------------------------------------------------- the record
def _summary(rows):
    plan = [r for r in rows if r["plan_result"] is not None]
    started = [r for r in plan if r["plan_result"] != "not started" and r["plan_r"] is not None]
    wins = [r for r in started if r["plan_r"] > 0]
    out = {"signals": len(rows), "resolved": len(plan), "started": len(started),
           "win_rate": round(100 * len(wins) / len(started)) if started else None,
           "avg_r": round(sum(r["plan_r"] for r in started) / len(started), 2) if started else None}
    gains = [r["plan_r"] for r in wins]
    losses = [-r["plan_r"] for r in started if r["plan_r"] <= 0]
    if started:
        p = len(wins) / len(started)
        aw = sum(gains) / len(gains) if gains else 0.0
        al = sum(losses) / len(losses) if losses else 0.0
        out["expectancy"] = round(p * aw - (1 - p) * al, 2)    # equals the average R; spelled out for the reader
    else:
        out["expectancy"] = None
    for n in HORIZONS:
        xs = [r[f"ret_{n}d"] for r in rows if r[f"ret_{n}d"] is not None]
        out[f"ret_{n}d"] = round(sum(xs) / len(xs), 2) if xs else None
    return out


def _rows():
    with _LOCK:
        c = _conn()
        c.row_factory = sqlite3.Row
        q = ("SELECT s.id, s.kind, s.filter_id, s.family, s.direction, s.symbol, s.day, s.filter_version,"
             " (SELECT result FROM outcome WHERE signal_id=s.id AND horizon='plan') AS plan_result,"
             " (SELECT r FROM outcome WHERE signal_id=s.id AND horizon='plan') AS plan_r,"
             + ", ".join(f"(SELECT ret_pct FROM outcome WHERE signal_id=s.id AND horizon='{n}d') AS ret_{n}d" for n in HORIZONS)
             + " FROM signal s")
        rows = [dict(r) for r in c.execute(q)]
        c.row_factory = None
    return rows


def scorecard():
    """Win rate, average R after charges and expectancy per filter and per family, with the family weight the
    ledger would suggest. Only signals from each filter's current definition count toward that filter's line."""
    from . import scanner as SC
    from . import score as SCORE
    rows = _rows()
    current = {f["id"]: version(f) for f in SC.filters(all_=True)}
    by_f, by_fam = {}, {}
    for r in rows:
        if current.get(r["filter_id"]) == r["filter_version"]:
            by_f.setdefault(r["filter_id"], []).append(r)
        by_fam.setdefault(r["family"], []).append(r)
    fams = {}
    for k, rs in by_fam.items():
        s = _summary(rs)
        n, e = s["started"], s["avg_r"] or 0.0
        s["label"] = SCORE.family_label(k)
        s["weight"] = round((n * e + K * E0) / (n + K), 3)
        s["enough"] = n >= K
        fams[k] = s
    return {"filters": {str(fid): _summary(rs) for fid, rs in by_f.items()}, "families": fams,
            "total": len(rows), "k": K, "weights_in_use": dict(SCORE.WEIGHTS) or None,
            "note": "Plan results are after charges; 1, 3 and 5-day moves are before charges. The score keeps equal "
                    "family weights; the suggested weights are shown, not used."}


def signals(filter_id=None, limit=200):
    """The latest signals with their outcomes, newest first."""
    with _LOCK:
        c = _conn()
        c.row_factory = sqlite3.Row
        q, args = "SELECT * FROM signal", []
        if filter_id is not None:
            q, args = q + " WHERE filter_id=?", [int(filter_id)]
        rows = [dict(r) for r in c.execute(q + " ORDER BY id DESC LIMIT ?", args + [int(limit)])]
        for r in rows:
            r["quality"] = json.loads(r["quality"] or "{}")
            r.pop("conditions", None)
            r["outcomes"] = {o["horizon"]: dict(o) for o in c.execute("SELECT * FROM outcome WHERE signal_id=?", (r["id"],))}
        c.row_factory = None
    return rows
