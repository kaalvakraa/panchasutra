"""Paper trading: pretend trades at real prices. Nothing here ever sends an order to a broker.

A trade starts as an order: buy or sell a quantity at the market price (it fills at once) or at a price (it waits
until the price gets there). It can carry a stop and up to ten targets, each with its share of the position, and a
trailing stop (ps/levels.py). At a target its share is sold; at the stop everything that is left is. The trade is over
when nothing is left, and counts as one trade. Intraday trades close at 15:20 IST; delivery trades stay open until you
close them.

Prices come from your broker's feed when one is connected (streamed or polled, see lab.prices), otherwise from
Yahoo's delayed quote, refreshed every 15 seconds for the stocks you hold or look at. A loop checks every second.

How fills are worked out (so the results are not better than a real account would get):
- Between two checks the price may have moved further than the two samples show. Each check looks at the range
  the price covered since the last one: the two samples plus any new day high or low the feed reports. A stop or
  target touched inside that range counts as hit.
- When the stop and a target were both touched in one range, the stop is taken as hit first, for all that is left.
- A stop raised in a check (by a target that was hit or by the trailing stop) counts from the next check on, never for
  the prices that raised it. Only you can loosen a stop.
- Trailing follows fresh prices only, so it works only while the app is open with a live or polled price. A delivery
  trade's stop and targets that were crossed on a day the app was closed are worked out later from that day's candle,
  the stop first; the trailing stop does not move for such days.
- A stop exits at the stop price (less slippage); a target exits at the target price.
- At the first check of a day, a trade whose stop or target the opening price jumped past exits at the open.
  A waiting order the open jumped past fills at the open.
- An intraday trade that no check saw for more than five minutes (the app was closed, the PC asleep, no fresh price) is
  worked out from the finished 5-minute candles of that time, the stop first, before the live price goes on. What the
  candles cannot tell is written in the journal as not known.
- Intraday trades belong to one session. One that is still open after it (the app was closed or the PC asleep at 15:20)
  is closed at that session's 15:20 price, and a waiting intraday order lapses at the cutoff (15:15 by default).
- Charges (ps/costs.json) and slippage (ps/costs.py) are taken off every closed trade; open trades show the
  estimate if closed now. Both can be switched off in the paper trading settings. The entry is charged once; each
  part sold is an order of its own; the demat (DP) charge of a delivery sale is taken once per stock and day.
- R is what the whole trade made after charges, for each rupee first at risk (the distance from the fill to the stop at
  the fill, for all its shares). It does not change when the stop moves.

Everything is kept in a SQLite file, data/ps/paper.db, on this computer: the trades, the settings and an
append-only journal of every order, fill, change and exit. A copy is made once a day in data/ps/backups (the last
14 are kept), and the trades can be exported to a CSV file."""
import csv
import json
import re
import sqlite3
import threading
import time
import urllib.parse

from lab import trail as TRAIL
from sm import market as M

from . import costs as COST
from . import data as D
from . import files
from . import levels as LV

PATH = M.DATA / "ps" / "paper.json"           # the old store; moved into the database on first start
DB = M.DATA / "ps" / "paper.db"
BACKUPS = M.DATA / "ps" / "backups"
EXPORTS = M.DATA / "ps" / "exports"
KEEP_BACKUPS = 14
_LOCK = threading.RLock()
_STATE = {"doc": None, "conn": None, "db": None, "saved": {}, "events": [], "backup_day": None}
_QUOTES = {}                  # symbol -> {"ltp", "prev", "high", "low", "open", "t", "src": "delayed"} from Yahoo
_WATCH = {}                   # symbol -> time it was last looked at (kept fresh for 90 seconds)
_MARK = {}                    # trade id -> {"ltp", "high", "low", "day"}: what the last check saw
_LOOP = {"thread": None, "last_yahoo": {}, "restream_at": 0.0, "reconnect_at": 0.0}
SQUARE_OFF = (15, 20)          # intraday trades close at 15:20 IST
YAHOO_EVERY = 15.0            # seconds between delayed quotes of one stock
SYMBOL = re.compile(r"^[A-Z0-9][A-Z0-9&_-]{0,24}$")
DEFAULTS = {"capital": 100000.0, "risk_pct": 1.0, "costs": True, "slippage": "auto", "trail": "smart", "intraday_cutoff": "15:15",
            "max_position_pct": 20.0, "capital_set": False,
            "trail_intraday": None, "trail_delivery": None, "after_t1": "entry"}         # None: as "trail" says (smart or off)
POLLED_MAX_AGE = 60.0         # a polled price may fill an order while it is at most this old
WAIT_LIVE = "waiting for a live price"
SCHEMA = """
CREATE TABLE IF NOT EXISTS trades(id INTEGER PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT, t TEXT NOT NULL, trade_id INTEGER,
                                  kind TEXT NOT NULL, data TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT, 'the journal is append-only'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT, 'the journal is append-only'); END;
"""


def _now():
    return time.time()


def _iso(t=None):
    return M.now_ist().strftime("%Y-%m-%d %H:%M:%S") if t is None else time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))


# ----------------------------------------------------------------------------- storage
NOTICE = {"damaged": None}


def _blank():
    return {"settings": dict(DEFAULTS), "trades": [], "next_id": 1}


def _conn():
    with _LOCK:
        if _STATE["conn"] is None or _STATE["db"] != str(DB):
            if _STATE["conn"] is not None:
                try:
                    _STATE["conn"].close()
                except Exception:
                    pass
            DB.parent.mkdir(parents=True, exist_ok=True)
            done = files.sound_db(DB, list(BACKUPS.glob("paper-*.db")) if BACKUPS.exists() else ())
            if done:
                NOTICE["damaged"] = done
                from .scheduler import _tell_damaged
                _tell_damaged("paper trading", done)
            c = sqlite3.connect(str(DB), check_same_thread=False, isolation_level=None, timeout=10)
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            c.executescript(SCHEMA)
            _STATE["conn"], _STATE["db"] = c, str(DB)
        return _STATE["conn"]


def _read_db():
    c = _conn()
    trades = [json.loads(r[0]) for r in c.execute("SELECT data FROM trades ORDER BY id")]
    sets = {k: json.loads(v) for k, v in c.execute("SELECT k, v FROM settings")}
    return trades, sets


def _migrate_json():
    """The trades of the old paper.json, moved into the database once (the file is renamed, not deleted)."""
    try:
        d = json.loads(PATH.read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict) or not isinstance(d.get("trades"), list):
        return None
    try:
        PATH.rename(PATH.with_suffix(".json.migrated"))
    except OSError:
        pass
    return d


def _doc():
    with _LOCK:
        if _STATE["doc"] is None:
            trades, sets = _read_db()
            d = _blank()
            d["trades"] = trades
            d["settings"].update({k: v for k, v in sets.items() if k in DEFAULTS})
            d["next_id"] = int(sets.get("next_id") or 1 + max([t.get("id", 0) for t in trades] or [0]))
            _STATE["saved"] = {t["id"]: json.dumps(t, sort_keys=True) for t in trades}
            for t in trades:
                _upgrade(t)
            if not trades and not sets:
                old = _migrate_json()
                if old:
                    d["trades"] = old["trades"]
                    for t in d["trades"]:
                        _upgrade(t)
                    d["settings"].update({k: v for k, v in (old.get("settings") or {}).items() if k in DEFAULTS})
                    d["next_id"] = int(old.get("next_id") or 1 + max([t.get("id", 0) for t in old["trades"]] or [0]))
                    _STATE["doc"] = d
                    _STATE["events"].append((_iso(), None, "migrated", {"trades": len(old["trades"]), "from": "paper.json"}))
                    _save()
                    return d
            _STATE["doc"] = d
        return _STATE["doc"]


def _event(t, what, **data):
    """One line of the journal: what happened to a trade, kept for good."""
    _STATE["events"].append((_iso(), t["id"] if t else None, what, data))
    try:                                   # the app's events channel (toasts, the open screen refreshes)
        from . import events as EV
        EV.publish("paper", {"what": what, "trade": t["id"] if t else None, "symbol": (t or {}).get("symbol")})
    except Exception:
        pass


def _save(keep=False):
    """Write what changed (trades, settings, the journal's new lines) in one transaction. When that fails, what you asked for
    did not happen. keep: a check of the prices did happen, so it stays in memory and is written with the next check."""
    with _LOCK:
        d = _STATE["doc"]
        if d is None:
            return
        c = _conn()
        rows = []
        for t in d["trades"]:
            j = json.dumps(t, sort_keys=True)
            if _STATE["saved"].get(t["id"]) != j:
                rows.append((t["id"], j))
        ids = {t["id"] for t in d["trades"]}
        gone = [i for i in _STATE["saved"] if i not in ids]
        sets = dict(d["settings"], next_id=d["next_id"])
        ev = list(_STATE["events"])
        try:
            c.execute("BEGIN IMMEDIATE")
            c.executemany("INSERT OR REPLACE INTO trades(id, data) VALUES (?, ?)", rows)
            c.executemany("DELETE FROM trades WHERE id = ?", [(i,) for i in gone])
            c.executemany("INSERT OR REPLACE INTO settings(k, v) VALUES (?, ?)", [(k, json.dumps(v)) for k, v in sets.items()])
            c.executemany("INSERT INTO events(t, trade_id, kind, data) VALUES (?, ?, ?, ?)",
                          [(a, b, k, json.dumps(x, default=str)) for a, b, k, x in ev])
            c.execute("COMMIT")
        except Exception as e:
            try:
                c.execute("ROLLBACK")
            except sqlite3.Error:
                pass                                  # a full disk has rolled it back already
            if keep:
                _STATE["unsaved"] = True
            else:
                _STATE["doc"] = None                  # what is on disk is what happened: read it again
                del _STATE["events"][:]
            if isinstance(e, sqlite3.OperationalError):
                raise ValueError(f"Not saved: the paper trading file could not be written ({e}). Is the disk full?") from e
            raise
        for i, j in rows:
            _STATE["saved"][i] = j
        for i in gone:
            _STATE["saved"].pop(i, None)
        del _STATE["events"][:len(ev)]


def journal(limit=200, trade_id=None):
    """The journal's latest lines, newest first."""
    _doc()
    q = "SELECT seq, t, trade_id, kind, data FROM events" + (" WHERE trade_id = ?" if trade_id is not None else "") + " ORDER BY seq DESC LIMIT ?"
    args = ((trade_id,) if trade_id is not None else ()) + (int(limit),)
    with _LOCK:
        return [{"seq": a, "time": b, "trade": c, "kind": k, **json.loads(x)} for a, b, c, k, x in _conn().execute(q, args)]


def backup(today=None):
    """A copy of the database for today in data/ps/backups (once a day; the last 14 kept). Returns its path."""
    day = today or M.now_ist().strftime("%Y-%m-%d")
    dest = BACKUPS / f"paper-{day}.db"
    with _LOCK:
        if _STATE["backup_day"] == day and dest.exists():
            return dest
        _doc()
        BACKUPS.mkdir(parents=True, exist_ok=True)
        if not dest.exists():
            tmp = dest.with_suffix(".tmp")
            out = sqlite3.connect(str(tmp))
            try:
                _conn().backup(out)
            finally:
                out.close()
            tmp.replace(dest)
        _STATE["backup_day"] = day
    for old in sorted(BACKUPS.glob("paper-*.db"))[:-KEEP_BACKUPS]:
        try:
            old.unlink()
        except OSError:
            pass
    return dest


EXPORT_COLUMNS = ("id", "symbol", "side", "qty", "product", "status", "source", "origin", "created", "price", "stop", "target",
                  "fill_time", "fill_price", "fill_src", "exit_time", "exit_price", "exit_reason", "exit_src", "gross_pnl",
                  "costs", "pnl", "slippage_pct", "note", "r", "targets", "parts", "trail", "after_t1")


def export_csv():
    """Every paper trade in a CSV file in data/ps/exports. Returns its path."""
    d = _doc()
    EXPORTS.mkdir(parents=True, exist_ok=True)
    dest = EXPORTS / f"paper-trades-{M.now_ist().strftime('%Y%m%d-%H%M%S')}.csv"
    with _LOCK:
        rows = [{**t, "r": _result_r(t) if t["status"] == "closed" else None, "targets": _targets_text(t), "parts": _parts_text(t),
                 "trail": LV.words(_cfg(t), _kind(t)), "after_t1": t.get("after_t1") if t.get("targets") else None} for t in d["trades"]]
    with open(dest, "w", newline="", encoding="utf-8-sig") as f:          # with the mark Excel needs to show ₹ and Indian scripts
        w = csv.writer(f)
        w.writerow(EXPORT_COLUMNS)
        for t in rows:
            c = t.get("costs")
            w.writerow([_cell(c.get("total") if isinstance(c, dict) else c) if k == "costs" else _cell(t.get(k)) for k in EXPORT_COLUMNS])
    return dest


def _targets_text(t):
    """The targets in one cell: "110 (4 shares, hit); 120 (6 shares)"."""
    return "; ".join(f"{LV.plain(g['price'])} ({g.get('qty', 0)} shares{', hit' if g.get('done') else ''})" for g in t.get("targets") or [])


def _parts_text(t):
    """The parts sold in one cell: "4 at 110 on 2026-12-16 11:00:00, target 1 hit; ..."."""
    return "; ".join(f"{p['qty']} at {LV.plain(p['price'])} on {p['time']}, {p['why']}" for p in t.get("parts") or [])


def _cell(v):
    """A CSV cell that a spreadsheet will not run as a formula."""
    if v is None:
        return ""
    s = str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@") and not _isnum(s) else s


def _isnum(s):
    try:
        float(s)
        return True
    except ValueError:
        return False


def settings():
    s = {**DEFAULTS, **_doc()["settings"]}
    if not s.get("capital_set") and float(s.get("capital") or 0) != DEFAULTS["capital"]:
        s["capital_set"] = True                    # a capital saved before this setting existed counts as set
    old = "off" if s.get("trail") == "off" else "smart"
    for k, kind in (("trail_intraday", "intraday"), ("trail_delivery", "eod")):
        try:
            s[k] = LV.trail(s.get(k) or old, 1.0, kind)
        except (ValueError, TypeError):
            s[k] = {"mode": old}
    s["trail"] = "off" if s["trail_intraday"]["mode"] == s["trail_delivery"]["mode"] == "off" else "smart"      # for older readers
    if s.get("after_t1") not in LV.AFTER_T1:
        s["after_t1"] = "entry"
    return s


def set_settings(body):
    with _LOCK:
        s = dict(_doc()["settings"])                 # a refused change leaves everything as it was
        if "capital" in body:
            c = _num(body["capital"], "capital")
            if not 1000 <= c <= 1e10:
                raise ValueError("Capital must be from Rs 1,000 to Rs 1,000 crore.")
            s["capital"] = c
        if "risk_pct" in body:
            r = _num(body["risk_pct"], "risk per trade")
            if not 0.05 <= r <= 10:
                raise ValueError("Risk per trade must be from 0.05% to 10%.")
            s["risk_pct"] = r
        if "costs" in body:
            if not isinstance(body["costs"], bool):
                raise ValueError("costs must be true or false.")
            s["costs"] = body["costs"]
        if "slippage" in body:
            if body["slippage"] not in ("auto", "off"):
                raise ValueError("slippage must be auto or off.")
            s["slippage"] = body["slippage"]
        if "trail" in body:
            if body["trail"] not in ("smart", "off"):
                raise ValueError("trail must be smart or off.")
            s.update(trail=body["trail"], trail_intraday=None, trail_delivery=None)
        for k, kind in (("trail_intraday", "intraday"), ("trail_delivery", "eod")):
            if k in body:
                s[k] = LV.trail(body[k], 1.0, kind)
        if "after_t1" in body:
            s["after_t1"] = _after_choice(body["after_t1"])
        if "intraday_cutoff" in body:
            v = str(body["intraday_cutoff"]).strip()
            try:
                h, m = (int(x) for x in v.split(":"))
            except ValueError:
                raise ValueError("The intraday cutoff must be a time like 15:15.")
            if not (9 * 60 + 15 <= h * 60 + m <= 15 * 60 + 20):
                raise ValueError("The intraday cutoff must be from 09:15 to 15:20.")
            s["intraday_cutoff"] = f"{h:02d}:{m:02d}"
        if "max_position_pct" in body:
            mp = _num(body["max_position_pct"], "largest position")
            if not 1 <= mp <= 100:
                raise ValueError("The largest position must be from 1% to 100% of capital.")
            s["max_position_pct"] = mp
        if "capital" in body:
            s["capital_set"] = True
        _doc()["settings"].update(s)
        _event(None, "settings", **{k: body[k] for k in ("capital", "risk_pct", "costs", "slippage", "trail", "trail_intraday", "trail_delivery", "after_t1",
                                                             "intraday_cutoff", "max_position_pct") if k in body})
        _save()
        return settings()


def _after_choice(v):
    if v not in LV.AFTER_T1:
        raise ValueError("After target 1 the stop can: " + ", ".join(LV.AFTER_T1) + ".")
    return v


def reset():
    with _LOCK:
        d = _doc()
        n = len(d["trades"])
        s = d["settings"]
        _STATE["doc"] = _blank()
        _STATE["doc"]["settings"] = s
        _STATE["doc"]["next_id"] = d["next_id"]           # numbers are never reused, so the journal stays readable
        for x in (_MARK, _SAVED_AT, _REPLAY_AT, _WAIT_DAYS, _WAIT_FIVE, _AT_CLOSE):
            x.clear()
        _event(None, "reset", trades=n)
        _save()


# ----------------------------------------------------------------------------- prices
def _an():
    try:
        from lab import prices as AN
        return AN
    except Exception:
        return None


def broker_quote(sym, _checked=False):
    AN = _an()
    if AN is None or not (_checked or AN.enabled()):
        return None
    v = AN.HUB.get(sym)
    if not v or not v.get("ltp"):
        return None
    return {"ltp": float(v["ltp"]), "prev": v.get("prev"), "t": v.get("t") or _now(), "src": "live" if v.get("src") == "stream" else "polled",
            "high": v.get("high"), "low": v.get("low"), "open": v.get("open"), "recv": v.get("rt"), "via": v.get("via")}


def fresh(q, now=None):
    """Fills, stops and targets use fresh prices only: a live (streamed) price, or a polled one at most 60 s old.
    Never a delayed (Yahoo) or last-close price, nor a streamed price from an earlier day or a connection that has
    gone silent: a stream's last price stays in memory after the stream has ended."""
    if not q:
        return False
    now = now or _now()
    if q.get("src") == "live":
        got = q.get("recv")
        if not got:
            return True
        if int(float(got) + 19800) // 86400 != int(now + 19800) // 86400:
            return False
        return now - float(got) <= POLLED_MAX_AGE or _stream_ok(q.get("via"))
    if q.get("src") == "polled":
        return now - float(q.get("recv") or q.get("t") or 0) <= POLLED_MAX_AGE
    return False


def _stream_ok(via):
    """A stock may not trade for minutes; its last price still stands while its stream is healthy."""
    if not via:
        return False
    from .feed import runtime as RT
    return f"{via}#1" in RT.HUB.conns and RT.stream_healthy(via, within=15.0)


def fresh_quote(sym, now=None):
    q = broker_quote(sym)
    return q if fresh(q, now) else None


def cutoff_minutes(s=None):
    """The time after which no intraday paper ticket opens (default 15:15), in minutes after midnight."""
    v = str((s or settings()).get("intraday_cutoff") or "15:15")
    try:
        h, m = (int(x) for x in v.split(":"))
        return h * 60 + m
    except ValueError:
        return 15 * 60 + 15


def _yahoo(sym):
    y = urllib.parse.quote(D.B.yahoo(sym))
    d = M.get_json(f"https://query1.finance.yahoo.com/v8/finance/chart/{y}?interval=1m&range=1d", 8)["chart"]["result"][0]
    meta = d.get("meta") or {}
    ltp = meta.get("regularMarketPrice")
    if not ltp:
        raise LookupError(f"no price for {sym}")
    return {"ltp": float(ltp), "prev": meta.get("chartPreviousClose") or meta.get("previousClose"), "t": _now(), "src": "delayed",
            "high": meta.get("regularMarketDayHigh"), "low": meta.get("regularMarketDayLow"), "open": _first_open(d),
            "mt": meta.get("regularMarketTime")}


def _first_open(d):
    try:
        for o in (d.get("indicators") or {}).get("quote", [{}])[0].get("open") or []:
            if o:
                return float(o)
    except (AttributeError, IndexError, TypeError, ValueError):
        pass
    return None


def _last_close(sym):
    try:
        df = D._load(sym, "5m")
        if df is None or not len(df):
            df = D._load(sym, "1d")
        if df is None or not len(df):
            return None
        d = D._load(sym, "1d")
        prev = M.prev_close(df.index[-1], d)
        return {"ltp": float(df["close"].iloc[-1]), "prev": prev, "t": df.index[-1].timestamp(), "src": "last close"}
    except Exception:
        return None


def quote(sym, fetch=False):
    """The latest price of one stock and where it came from: 'live' (your broker's stream), 'polled' (your broker,
    asked every few seconds), 'delayed' (Yahoo) or 'last close' (stored bars). With `fetch`, ask Yahoo now when
    there is no broker price and the cached one is old."""
    q = broker_quote(sym)
    if q:
        return q
    q = _QUOTES.get(sym)
    if fetch and (q is None or _now() - q["t"] > YAHOO_EVERY):
        try:
            q = _QUOTES[sym] = _yahoo(sym)
            _LOOP["last_yahoo"][sym] = _now()
        except Exception:
            pass
    return q or _last_close(sym)


def watch(sym):
    _WATCH[sym] = _now()


_CLOSE = {}                  # symbol -> (time, last-close quote): the stored bars change a few times a day at most
CLOSE_TTL = 60.0


def _last_close_cached(sym, now):
    hit = _CLOSE.get(sym)
    if hit is None or now - hit[0] > CLOSE_TTL:
        hit = _CLOSE[sym] = (now, _last_close(sym))
    return hit[1]


def quotes(symbols):
    """Prices for many stocks at once, without asking any website (for the scan screens and the push channel, which
    asks four times a second). Whether a broker is on is checked once per call, and last-close prices (read from the
    stored bars, a file look-up each) are kept for a minute."""
    AN, now, out = _an(), _now(), {}
    live = AN is not None and AN.enabled()
    for s in symbols[:600]:
        b = broker_quote(s, _checked=True) if live else None
        if b:                                                  # closed market: the change of the last session, never 0%
            from lab import prices as AN
            b = {**b, "prev": AN.day_base(s, b["ltp"], b.get("prev"))}
        q = b or _QUOTES.get(s) or _last_close_cached(s, now)
        if q:
            out[s] = _public_quote(q)
    return out


def _public_quote(q):
    prev = q.get("prev")
    chg = (100.0 * (q["ltp"] - prev) / prev) if prev else None
    out = {"ltp": round(q["ltp"], 2), "src": q["src"], "t": q["t"], "chg_pct": round(chg, 2) if chg is not None else None}
    if q.get("recv"):
        out["recv"] = q["recv"]
    if q.get("via"):
        out["via"] = q["via"]
    return out


def feed_info():
    AN = _an()
    if AN is None or not AN.enabled():
        return {"broker": None, "text": "No broker connected: prices are Yahoo's, about 15 minutes late, refreshed every 15 seconds."}
    st = AN.STATUS
    name = AN.mode()
    streamed, limit = st.get("streamed") or 0, st.get("stream_limit") or 0
    if st.get("state") != "live":
        return {"broker": name, "state": st.get("state"), "text": f"Your broker ({name}) is {st.get('state')}; until it is live, prices are Yahoo's (delayed)."}
    txt = f"Your broker ({name}) is live. {streamed} stocks stream tick by tick" + (f" (your plan allows {limit})" if limit else "") + \
          "; the rest are asked every few seconds. Your paper trades are streamed first."
    return {"broker": name, "state": "live", "streamed": streamed, "stream_limit": limit, "polled": st.get("polled") or 0, "text": txt}


def open_symbols():
    """Stocks with an open or waiting paper trade, newest first: the broker streams these first."""
    out = []
    for t in reversed(_doc()["trades"]):
        if t["status"] in ("open", "pending") and t["symbol"] not in out:
            out.append(t["symbol"])
    return out


def follow_renames(names):
    """{old: new}: open and waiting trades go on under the stock's new symbol; the old one has no prices any more."""
    with _LOCK:
        moved = [t for t in _doc()["trades"] if t["status"] in ("open", "pending") and t["symbol"] in names]
        for t in moved:
            old, t["symbol"] = t["symbol"], names[t["symbol"]]
            _event(t, "renamed", old=old, new=t["symbol"])
        if moved:
            _save()
    return len(moved)


def _make_live(sym):
    """A new paper trade's stock: make sure the broker carries it, and streams it if there is room."""
    AN = _an()
    if AN is None or not AN.enabled():
        return
    f = AN._CUR.get("feed")
    if f is None:
        return
    now = _now()
    if sym not in getattr(f, "names", {}):
        if now - _LOOP["reconnect_at"] > 60:          # the feed's stock list is fixed when it connects
            _LOOP["reconnect_at"] = now
            AN.reconnect()
    elif sym not in getattr(f, "live_stream", set()) and now - _LOOP["restream_at"] > 20:
        _LOOP["restream_at"] = now
        f.restream()


# ----------------------------------------------------------------------------- trades
def _num(v, what):
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"The {what} must be a number.") from None
    if x != x or x in (float("inf"), float("-inf")):
        raise ValueError(f"The {what} must be a number.")
    return x


def clean_symbol(s):
    s = str(s or "").strip().upper()
    if s.endswith(".NS"):
        s = s[:-3]
    if not SYMBOL.match(s):
        raise ValueError("Give a stock's NSE symbol, like RELIANCE or TATAMOTORS.")
    return s


def _sgn(t):
    return 1 if t["side"] == "buy" else -1


def _kind(t):
    return "intraday" if t.get("product") == "intraday" else "eod"


def _cfg(t):
    """The trade's trailing stop. Older trades have true or false; a damaged one is off."""
    try:
        return LV.trail(t.get("trail"), 1.0, _kind(t))
    except (ValueError, TypeError):
        return {"mode": "off"}


def _upgrade(t):
    """An open or waiting trade saved by an earlier version, in today's form: its one target is a target for all of it."""
    if not isinstance(t, dict) or t.get("status") not in ("open", "pending"):
        return
    t["trail"] = _cfg(t)
    good = [g for g in t["targets"] if isinstance(g, dict) and g.get("price")] if isinstance(t.get("targets"), list) else None
    if good is None:
        good = [{"price": t["target"], "percent": 100.0, "qty": t["qty"]}] if t.get("target") else []
    t["targets"] = good
    if not isinstance(t.get("parts"), list):
        t["parts"] = []
    if t.get("after_t1") not in LV.AFTER_T1:
        t["after_t1"] = "entry"
    f = t.get("trail_from") or {}
    if "risk" not in t and f.get("first_stop") is not None:
        t["risk"] = f.get("risk")


def _left(t):
    """The shares still held (or still to be bought back, for a short)."""
    return 0 if t["status"] in ("closed", "cancelled") else t["qty"] - sum(p["qty"] for p in t.get("parts") or [])


def _open_targets(t, empty=False):
    """[(number, target)] of the targets still to be hit, nearest first; empty: also those whose share is less than one whole
    share. Nothing is sold at such a one, but the price reaching it counts for the stop and the trail."""
    return [(n, g) for n, g in enumerate(t.get("targets") or [], 1) if not g.get("done") and (g.get("qty") or empty)]


def _allot(t):
    """Whole shares for each open target, out of the shares that are left, and the next target for older readers."""
    todo, left = [g for g in t["targets"] if not g.get("done")], _left(t)
    total = sum(g["percent"] for g in todo)
    if todo and left > 0:
        whole = total + _sold_percent(t) >= 99.99                   # nothing stays without a target: they share all that is left
        f = 100 / total if whole else t["qty"] / left
        for g, n in zip(todo, LV.quantities(left, [{"percent": g["percent"] * f} for g in todo])):
            g["qty"] = n
    _next_target(t)


def _sold_percent(t):
    return sum(g["percent"] for g in t.get("targets") or [] if g.get("done"))


def _next_target(t):
    todo = _open_targets(t)
    if todo:
        t["target"] = todo[0][1]["price"]
    elif not any(g.get("done") for g in t["targets"]) or _left(t) > 0:
        t["target"] = None


def _saved_targets(rows):
    return [{"price": g["price"], "percent": g["percent"], "qty": 0} for g in rows]


def place(body):
    """A new paper order. body: symbol, side (buy or sell), qty, price (empty for market), stop, targets (a list of
    {"price", "percent"}, or one `target`), trail and after_t1 (ps/levels.py; the settings' when left out),
    product (intraday or delivery), source (suggested or manual), origin (where it came from, shown in the list)."""
    sym = clean_symbol(body.get("symbol"))
    side = str(body.get("side") or "").lower()
    if side not in ("buy", "sell"):
        raise ValueError("Side must be buy or sell.")
    qty = _num(body.get("qty"), "quantity")
    if qty != int(qty) or not 1 <= qty <= 10_000_000:
        raise ValueError("Quantity must be a whole number of shares, from 1 to 1,00,00,000.")
    qty = int(qty)
    product = str(body.get("product") or "intraday").lower()
    if product not in ("intraday", "delivery"):
        raise ValueError("Product must be intraday or delivery.")
    if product == "delivery" and side == "sell":
        raise ValueError("Short selling is intraday only, as on NSE. Choose intraday for a sell.")
    price = body.get("price")
    price = None if price in (None, "", 0, "0") else _num(price, "price")
    stop = body.get("stop")
    stop = None if stop in (None, "", 0, "0") else _num(stop, "stop")
    target = body.get("target")
    target = None if target in (None, "", 0, "0") else _num(target, "target")
    for v, what in ((price, "price"), (stop, "stop"), (target, "target")):
        if v is not None and v <= 0:
            raise ValueError(f"The {what} must be above zero.")
    q = quote(sym, fetch=True)
    if not q:
        raise ValueError(f"No price found for {sym}. Check the symbol (NSE symbols, like RELIANCE) and the internet connection.")
    ref = price or q["ltp"]
    if stop is not None and ((side == "buy" and stop >= ref) or (side == "sell" and stop <= ref)):
        raise ValueError("The stop must be below the entry for a buy, and above it for a sell.")
    if target is not None and ((side == "buy" and target <= ref) or (side == "sell" and target >= ref)):
        raise ValueError("The target must be above the entry for a buy, and below it for a sell.")
    sgn, kind = (1 if side == "buy" else -1), "intraday" if product == "intraday" else "eod"
    if body.get("targets") is not None and not isinstance(body["targets"], list):
        raise ValueError("targets must be a list.")
    rows = LV.targets(body["targets"] if body.get("targets") is not None else [target], sgn, ref, stop)
    st = settings()
    if body.get("trail") is not None:
        trail = LV.trail(body["trail"], stop, kind)
        _needs_candles(trail, sym, product)
    else:
        trail = st["trail_intraday" if kind == "intraday" else "trail_delivery"]
        if stop is None and trail["mode"] not in ("off", "smart"):
            trail = {"mode": "off"}                          # the usual trail is measured from a stop, and this order has none
        elif trail["mode"] in ("atr", "candle") and _atr_for(sym, product) is None:
            trail = {"mode": "smart"}                        # your usual one needs candles this stock does not have
    after = _after_choice(body["after_t1"]) if body.get("after_t1") is not None else st["after_t1"]
    if product == "intraday" and M.market_status() == "open":
        now = M.now_ist()
        cut = cutoff_minutes()
        if now.hour * 60 + now.minute >= cut:
            raise ValueError(f"No new intraday paper trades after {cut // 60:02d}:{cut % 60:02d}: intraday trades close at 15:20, "
                             "too soon to judge. Place a delivery trade, or wait for tomorrow.")
    atr = _atr_for(sym, product)
    source = "suggested" if body.get("source") == "suggested" else "manual"
    origin = str(body.get("origin") or "")[:80]
    slip, basis = _slippage_for(sym)
    with _LOCK:
        d = _doc()
        t = {"id": d["next_id"], "symbol": sym, "side": side, "qty": qty, "product": product, "price": price, "stop": stop,
             "target": None, "targets": _saved_targets(rows), "after_t1": after, "parts": [], "source": source, "origin": origin, "created": _iso(), "status": "pending",
             "dir": None if price is None else ("up" if price > q["ltp"] else "down"),
             "slippage_pct": slip, "slippage_basis": basis, "trail": trail, "atr": atr}
        _allot(t)
        d["next_id"] += 1
        d["trades"].append(t)
        _event(t, "order", symbol=sym, side=side, qty=qty, product=product, price=price, stop=stop, target=t["target"],
               targets=[[g["price"], g["qty"]] for g in t["targets"]], trail=trail, after_t1=after, source=source, origin=origin, quote=round(q["ltp"], 2), quote_src=q.get("src"))
        if price is None:
            fq = fresh_quote(sym) if M.market_status() == "open" else None      # no fills while the market is shut
            if fq is not None:
                _fill(t, fq["ltp"], fq, "market")
            else:
                t["wait"] = WAIT_LIVE          # filled at the market once a live (or recent polled) price arrives
        if fresh(q) and t["status"] in ("open", "pending"):
            _MARK[t["id"]] = _mark_of(q, _today())
        _save()
    watch(sym)
    _make_live(sym)
    _ensure_loop()
    return trade_view(t)


def _atr_for(sym, product):
    """How far the stock usually moves in one candle (ATR 14): of the day for delivery, of 15 minutes for intraday."""
    try:
        from . import plan as PLAN
        b = PLAN._bars(sym, "d" if product == "delivery" else "m15")
        a = float(b["atr"]) if b and b.get("atr") else None
        return round(a, 4) if a and a == a and a > 0 else None
    except Exception:
        return None


def _start_trail(t):
    """The trade's first risk, once it is filled: what R and the trailing stop measure from."""
    px, buy = t["fill_price"], t["side"] == "buy"
    stop = t.get("stop")
    real = stop is not None and ((buy and stop < px) or (not buy and stop > px))
    if real:
        risk = abs(px - stop)
    else:
        risk = 1.5 * t["atr"] if t.get("atr") else px * 0.015
    t["risk"] = round(risk, 4) if real else None
    t["trail_from"] = {"entry": px, "risk": round(risk, 4), "best": px, "atr": t.get("atr") or round(risk / 1.5, 4), "first_stop": stop}


def _cost_share(t):
    """What the shares still held cost from entry to exit, as a share of the price: how far past the entry the stop must be
    for them not to end in a loss."""
    left, entry = max(1, _left(t)), t["fill_price"]
    return 2 * float(t.get("slippage_pct") or 0) / 100 + _charges(t, entry, left)["total"] / max(entry * left, 1e-9)


_CANDLES = {}                 # (symbol, timeframe) -> (when it was looked up, ps/plan.py's summary of the finished candles)


def _candles(t):
    """The finished candles a trade's trail reads: 15 minutes for intraday, days for delivery. Looked up every 15 seconds."""
    tf = "m15" if _kind(t) == "intraday" else "d"
    key, now = (t["symbol"], tf), _now()
    hit = _CANDLES.get(key)
    if hit is None or not 0 <= now - hit[0] < 15:
        try:
            from . import plan as PLAN
            b = PLAN._bars(t["symbol"], tf)
        except Exception:
            b = None
        hit = _CANDLES[key] = (now, b)
    return hit[1]


def _candle_after_fill(t, bar):
    """True when the candle that started at `bar` finished after the trade was filled: older ones say nothing about it."""
    import datetime as _dt
    fill = str(t.get("fill_time") or "")
    if _kind(t) != "intraday":
        return str(bar)[:10] >= fill[:10]
    try:
        return (_dt.datetime.strptime(str(bar)[:16], "%Y-%m-%d %H:%M") + _dt.timedelta(minutes=15)).strftime("%Y-%m-%d %H:%M:%S") > fill
    except ValueError:
        return False


def _trail(t, lo, hi, px=None):
    """After a check in which the price covered lo to hi and stood at px: remember the best price since the fill, and move the
    stop as the trade's trail says. Returns True when something is worth saving."""
    if not t.get("trail_from"):
        _start_trail(t)
    f, cfg, sgn = t["trail_from"], _cfg(t), _sgn(t)
    f["best"] = max(f["best"], hi) if sgn > 0 else min(f["best"], lo)
    dirty = False
    if abs(f["best"] - f.get("saved_best", f["entry"])) >= max(0.05, 0.1 * f["atr"]):
        f["saved_best"], dirty = f["best"], True
    mode = cfg["mode"]
    if mode == "off":
        return dirty
    b = _candles(t) if mode in ("smart", "atr", "candle") else None
    if b and b.get("atr") and b["atr"] > 0:
        f["atr"] = round(float(b["atr"]), 4)                      # the latest finished candle's
    hold = f.get("hold")                                         # you loosened the stop: it stays until the trade does better
    if hold:
        if sgn * (f["best"] - hold["best"]) <= 0 and not (mode == "candle" and b and b["bar"] != hold.get("bar")):
            return dirty
        f.pop("hold")
    extreme = None
    if mode == "candle" and b and b.get("lows") is not None and len(b["lows"]) >= cfg["value"] and _candle_after_fill(t, b["bar"]):
        extreme = float(min(b["lows"][-cfg["value"]:])) if sgn > 0 else float(max(b["highs"][-cfg["value"]:]))
    old = t.get("stop")
    new = LV.move(cfg, sgn, f["entry"], f["risk"], old, f["best"], f["atr"], _cost_share(t),
                  any(g.get("done") for g in t.get("targets") or []), extreme)
    if new is None or new == old:
        return dirty
    t["stop"], f["moved"] = new, True
    t.pop("stop_by", None)
    f["past"] = px is not None and sgn * (px - new) <= 0       # the price ran up and came back since the last check
    # written down in steps of a tenth of an ATR, so the journal stays readable
    told = f.get("told")
    if told is not None and old is not None and abs(new - told) < max(0.05, 0.1 * f["atr"]):
        return dirty
    f["told"] = new
    _event(t, "trailed", stop=new, was=old, best=round(f["best"], 2))
    return True


def _after_target(t, px):
    """A target was hit: move the stop as the trade says (stay, the entry plus costs, or the target before)."""
    done = [g for g in t["targets"] if g.get("done")]
    n, sgn, old = len(done), _sgn(t), t.get("stop")
    new = LV.after_target(t.get("after_t1") or "entry", sgn, t["fill_price"], t.get("risk"), old, t["targets"], n, _cost_share(t))
    if new is None or new == old or sgn * (done[-1]["price"] - new) <= 0:
        return
    t["stop"], t["stop_by"] = new, n
    if t.get("trail_from"):
        t["trail_from"].update(moved=False, past=sgn * (px - new) <= 0)
    _event(t, "stop moved", stop=new, was=old, why=f"target {n} was hit")


def _slippage_for(sym):
    if settings().get("slippage") == "off":
        return 0.0, "slippage switched off"
    try:
        return COST.slippage_pct(sym)
    except Exception:
        return float(COST.rates()["slippage_pct"]["unknown"]), "turnover not known"


def _stop_entry(t):
    """An order waiting above the price to buy, or below it to sell, is a stop order: it fills at the market once
    touched, so it gets slippage. The other way round it is a limit order and fills at its price."""
    return (t["side"] == "buy" and t.get("dir") == "up") or (t["side"] == "sell" and t.get("dir") == "down")


def _fill(t, px, q, kind):
    """kind: market, stop entry, limit, or at the open (an order the opening price jumped past)."""
    slipped = kind in ("market", "stop entry") or (kind == "at the open" and _stop_entry(t))
    if slipped and t.get("slippage_pct"):
        px = COST.worse(px, t["slippage_pct"], buying=t["side"] == "buy")
    first = (t.get("targets") or [{}])[0].get("price")
    wrong = _wrong_side(t["side"], px, t.get("stop"), first)
    if wrong and kind != "limit":
        # the order was checked against an older price, and the market has moved past its stop or target since
        t.update(status="cancelled", exit_time=_iso(), note=f"Not filled: at {px:,.2f} the {wrong} was already passed.")
        t.pop("wait", None)
        _MARK.pop(t["id"], None)
        _event(t, "cancelled", by=f"{wrong} already passed", price=round(px, 2))
        return
    t.update(status="open", fill_price=round(px, 2), fill_time=_iso(), fill_src=q.get("src"), fill_kind=kind)
    t.pop("wait", None)
    _start_trail(t)
    m = _mark_of(q, _today())
    t["fill_range"] = {"low": m["low"], "high": m["high"]}          # the day so far at the fill, for _replay
    if t["product"] == "intraday":
        t["checked"] = dict(m, hm=M.now_ist().strftime("%H:%M"))     # what _catch_up goes on from
    if q.get("src") == "polled":
        t["note"] = "Polled fill: a price asked from your broker, at most a minute old."
    _event(t, "filled", price=t["fill_price"], how=kind, src=q.get("src"), slippage_pct=t.get("slippage_pct") if slipped else 0)


def _wrong_side(side, ref, stop, target):
    """'stop' or 'target' when that price is on the wrong side of `ref` for this side, else None."""
    buy = side == "buy"
    if stop is not None and (stop >= ref if buy else stop <= ref):
        return "stop"
    if target is not None and (target <= ref if buy else target >= ref):
        return "target"
    return None


def preview_charges(side, product, qty, entry, stop=None, target=None, targets=None, trail=None, symbol=None):
    """What the trade would cost in charges before it fills: the round trip if it ends at the target and if it ends
    at the stop, with the P&L after charges for each (slippage is added at the fill and is not in these figures).
    targets: a list of {"price", "percent"}: each part's figures, and all of them together. trail: what to know about it."""
    out = {"costs_on": bool(settings().get("costs", True))}
    if not qty or not entry:
        return out
    t = {"side": side, "qty": int(qty), "fill_price": float(entry), "product": product, "status": "open", "parts": [], "stop": stop}

    def leg(px, n, dp=True):
        ch = _charges(t, float(px), n, dp=dp)
        gross = (float(px) - float(entry)) * n * _sgn(t)
        return {"charges": ch, "gross": round(gross, 2), "net": round(gross - ch.get("total", 0.0), 2)}
    for name, px in (("target", target), ("stop", stop)):
        if px is not None:
            out[name] = leg(px, int(qty))
    risk = abs(float(entry) - float(stop)) * int(qty) if stop else 0
    if targets:
        rows = LV.targets(targets, _sgn(t), float(entry), stop)
        out["targets"] = []
        for i, (g, n) in enumerate(zip(rows, LV.quantities(int(qty), rows))):
            x = leg(g["price"], n, dp=i == 0) if n else {"charges": {"total": 0.0}, "gross": 0.0, "net": 0.0}
            out["targets"].append({**g, "qty": n, **x})
        total = {k: round(sum(x[k] for x in out["targets"]), 2) for k in ("gross", "net")}
        out["all"] = {**total, "charges": _add_up([x["charges"] for x in out["targets"]]), "qty": sum(x["qty"] for x in out["targets"])}
        if risk:
            out["all"]["r"] = round(total["net"] / risk, 2)
    if trail is not None:
        kind = "intraday" if product == "intraday" else "eod"
        cfg = LV.trail(trail, stop, kind)
        atr = _atr_for(symbol, product) if symbol else None
        out["trail"] = {"words": LV.words(cfg, kind), "atr": atr, "warnings": LV.warnings(cfg, float(entry), stop, atr, _cost_share(t))}
    return out


def _add_up(costs):
    """Several charges, name by name."""
    out = {}
    for c in costs:
        for k, v in c.items():
            out[k] = round(out.get(k, 0.0) + v, 2)
    return out or {"total": 0.0}


def _dp_due(t, day):
    """True unless this stock's demat charge for the day is paid: it is taken once per stock and day of selling."""
    if t.get("product") != "delivery" or not t.get("symbol"):
        return True
    for o in _doc()["trades"]:
        if o.get("symbol") != t["symbol"] or o.get("product") != "delivery":
            continue
        for p in o.get("parts") or [{"time": o.get("exit_time"), "costs": o.get("costs")}]:
            if str(p.get("time") or "")[:10] == day and isinstance(p.get("costs"), dict) and p["costs"].get("dp"):
                return False
    return True


def _charges(t, exit_px, qty=None, day=None, dp=None):
    """Charges for ending `qty` shares (all that are left when not given) at `exit_px`: this exit's own order, and its share of
    the entry's."""
    if not settings().get("costs", True):
        return {"total": 0.0}
    n = qty if qty is not None else _left(t) or t["qty"]
    return COST.part(t["product"], t["side"], t["qty"] * t["fill_price"], n / t["qty"], n * exit_px,
                     _dp_due(t, day or _today()) if dp is None else dp)


def _close(t, px, why, src=None, slip=True, note=None, qty=None, target=None, when=None):
    """End `qty` shares (all that are left when not given) at `px`; the trade is closed when none are left. slip: a market-style
    exit (a stop, your own close, the 15:20 square-off) gets slippage; a target exit does not. target: the number of the
    target that was hit. when: the time, for an exit worked out later."""
    if slip and t.get("slippage_pct"):
        px = COST.worse(px, t["slippage_pct"], buying=t["side"] == "sell")
    px = round(px, 2)
    left = _left(t)
    n = left if qty is None else min(int(qty), left)
    when = when or _iso()
    gross = round(_sgn(t) * (px - t["fill_price"]) * n, 2)
    ch = _charges(t, px, n, when[:10])
    part = {"qty": n, "price": px, "time": when, "why": why, "target": target, "src": src, "gross": gross, "costs": ch,
            "pnl": round(gross - ch["total"], 2)}
    if note:
        part["note"] = note
    if not isinstance(t.get("parts"), list):
        t["parts"] = []
    t["parts"].append(part)
    if n < left:
        _next_target(t)
        _event(t, "part closed", qty=n, left=left - n, price=px, reason=why, src=src, gross_pnl=gross, costs=ch["total"], pnl=part["pnl"],
               **({"note": note} if note else {}))
        return
    parts = t["parts"]
    gross, ch = round(sum(p["gross"] for p in parts), 2), _add_up([p["costs"] for p in parts])
    px = px if len(parts) == 1 else round(sum(p["qty"] * p["price"] for p in parts) / sum(p["qty"] for p in parts), 2)      # the average
    t.update(status="closed", exit_price=px, exit_time=when, exit_reason=why, exit_src=src,
             gross_pnl=gross, costs=ch, pnl=round(gross - ch["total"], 2))
    t.pop("wait", None)
    if note:
        t["note"] = note
    for x in (_MARK, _SAVED_AT, _REPLAY_AT, _WAIT_FIVE, _AT_CLOSE):
        x.pop(t["id"], None)
    _event(t, "closed", price=part["price"], reason=why, src=src, gross_pnl=gross, costs=ch["total"], pnl=t["pnl"],
           **({"parts": len(parts), "qty": n, "average": px} if len(parts) > 1 else {}), **({"note": note} if note else {}))


def _result_r(t, extra=0.0):
    """What the trade made after charges for each rupee first at risk, or None without a first stop. extra: an open part's."""
    if not t.get("risk") or not t.get("qty"):
        return None
    made = t.get("pnl") if t["status"] == "closed" else _booked(t) + extra
    return round((made or 0) / (t["risk"] * t["qty"]), 2)


def _booked(t):
    """What the parts already sold made, after their charges."""
    return round(sum(p["pnl"] for p in t.get("parts") or []), 2)


def cancel(body):
    tid = _id(body)
    with _LOCK:
        t = _find(tid)
        if t["status"] != "pending":
            raise ValueError("Only a waiting order can be cancelled; close an open trade instead.")
        t.update(status="cancelled", exit_time=_iso())
        _MARK.pop(t["id"], None)
        _event(t, "cancelled", by="you")
        _save()
        return trade_view(t)


def close(body):
    tid = _id(body)
    with _LOCK:
        t = _find(tid)
        if t["status"] != "open":
            raise ValueError("That trade is not open.")
        if M.market_status() != "open":
            raise ValueError("The market is closed, so nothing can be sold or bought now. Close it from 09:15 on the next trading day.")
        _before_you(t)
        q = quote(t["symbol"], fetch=True)
        if not q:
            raise ValueError(f"No price for {t['symbol']} right now; try again in a moment.")
        _close(t, q["ltp"], "closed by you", q["src"])
        _save()
        return trade_view(t)


def modify(body):
    """Change a trade's stop, targets, trail or what the stop does after target 1 (or a waiting order's price). Everything is
    checked first; a change that is refused leaves the trade as it was. An open trade's stop may move past its entry to
    lock in a profit, as long as the price has not passed it; you may also loosen it, which the trail never does.

    targets: the ones still to be hit, as {"price", "percent"} (percent of the whole position). filled: how many targets the
    list was made after, so a target hit meanwhile is not taken for a new one. target: only the next one."""
    tid = _id(body)
    with _LOCK:
        t = _find(tid)
        if t["status"] not in ("open", "pending"):
            raise ValueError("That trade is finished.")
        is_open = t["status"] == "open"
        if is_open and t["product"] == "delivery" and M.market_status() != "open" and _replay(t, M.now_ist(), False, True):
            _save()                                         # the days before now belong to the old levels
            if t["status"] != "open":
                raise ValueError(f"That trade has ended: {t['exit_reason']}.")
        if is_open:
            _before_you(t)
        new = {}
        for k in ("stop", "price"):
            if k not in body:
                continue
            if k == "price" and is_open:
                raise ValueError("The entry price of an open trade cannot change.")
            v = body[k]
            v = None if v in (None, "", 0, "0") else _num(v, k)
            if k == "price" and v is None:
                raise ValueError("A waiting order needs a price.")
            if v is not None and v <= 0:
                raise ValueError(f"The {k} must be above zero.")
            if v != t.get(k):                        # the edit box always sends both levels: only a changed one is checked
                new[k] = v
        done, used = [g for g in t["targets"] if g.get("done")], _sold_percent(t)
        now_rows = [{"price": g["price"], "percent": g["percent"]} for g in t["targets"] if not g.get("done")]
        rows = _wanted_targets(t, body, now_rows, used)
        if rows is not None and [_try_row(x) for x in rows] == [(g["price"], g["percent"]) for g in now_rows]:
            rows = None
        if rows is not None and isinstance(body.get("filled"), int) and body["filled"] != len(done):
            raise ValueError("A target was hit while you were changing them. Nothing was saved: open the box again.")
        at = {**{k: t.get(k) for k in ("stop", "price")}, **new}
        q = quote(t["symbol"]) or {}
        ref = (q.get("ltp") if fresh(q) or M.market_status() != "open" else None) or t.get("fill_price") if is_open else at["price"] or q.get("ltp")
        word = "price now" if is_open else "entry"
        if rows is None and "price" in new:
            rows = now_rows                              # the same targets against another entry
        first = _try_num(rows[0].get("price") if isinstance(rows[0], dict) else rows[0]) if rows else None
        wrong = _wrong_side(t["side"], ref, at["stop"] if "stop" in new or "price" in new else None, first) if ref else None
        if wrong == "stop":
            raise ValueError(f"The stop must be below the {word} for a buy, and above it for a sell.")
        if wrong == "target":
            raise ValueError(f"The target must be above the {word} for a buy, and below it for a sell.")
        if rows is not None:
            rows = LV.targets(rows, _sgn(t), ref, at["stop"], len(done) + 1, used, f"the {word}")
        elif "stop" in new and at["stop"] is None and now_rows and used + sum(g["percent"] for g in now_rows) < 99.99:
            raise ValueError("Shares under 100% leave a part without a target: it needs the stop.")
        cfg = was = _cfg(t)
        if body.get("trail") is not None and not (body["trail"] is True and was["mode"] != "off"):       # an older "on": it is on
            cfg = LV.trail(body["trail"], at["stop"], _kind(t))
        elif "stop" in new:
            cfg = LV.trail(was, at["stop"], _kind(t))        # a trail measured from the stop cannot do without it
        after = _after_choice(body["after_t1"]) if body.get("after_t1") is not None else t.get("after_t1")
        said = dict(new)
        if cfg != was:
            _needs_candles(cfg, t["symbol"], t["product"])
            t["trail"] = said["trail"] = cfg
            if not t.get("atr"):
                t["atr"] = _atr_for(t["symbol"], t["product"])
        if after != t.get("after_t1"):
            t["after_t1"] = said["after_t1"] = after
        old_stop = t.get("stop")
        t.update(new)
        if rows is not None:
            changed = rows != now_rows
            t["targets"] = done + _saved_targets(rows)
            _allot(t)
            if changed:
                said.update(target=t["target"], targets=[[g["price"], g["qty"]] for g in t["targets"] if not g.get("done")])
        if not said:
            return trade_view(t)
        if is_open and "stop" in new:
            _own_stop(t, old_stop, cfg != was)
        if is_open and ("stop" in new or rows is not None):
            _from_now(t, q)
        if "price" in new and q.get("ltp"):           # which way the price must now go to reach the order
            t["dir"] = "up" if new["price"] > q["ltp"] else "down"
        _event(t, "changed", **said)
        _save()
        return trade_view(t)


def _try_num(v):
    try:
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def _try_row(x):
    x = x if isinstance(x, dict) else {"price": x}
    return tuple(round(v, 2) if v is not None else None for v in (_try_num(x.get("price")), _try_num(x.get("percent"))))


def _wanted_targets(t, body, now, used):
    """The open targets a change asks for, unchecked, or None when it says nothing about them."""
    if body.get("targets") is not None:
        if not isinstance(body["targets"], list):
            raise ValueError("targets must be a list.")
        return body["targets"]
    if "target" not in body:
        return None
    v = body["target"]
    v = None if v in (None, "", 0, "0") else _num(v, "target")
    if v is not None and v <= 0:
        raise ValueError("The target must be above zero.")
    if v == (now[0]["price"] if now else None):
        return None
    if v is not None:
        return [{"price": v, "percent": now[0]["percent"] if now else 100 - used}] + now[1:]
    if len(now) < 2:
        return []
    return [{"price": now[1]["price"], "percent": now[0]["percent"] + now[1]["percent"]}] + now[2:]      # the next one takes its share


def _own_stop(t, old, new_trail):
    """You moved the stop: it is yours from here. One you loosened stays until the trade makes a new best price (or, for a trail
    behind candles, until the next candle), or the trail would put it back within a second."""
    f, stop, sgn = t.get("trail_from"), t["stop"], _sgn(t)
    t.pop("stop_by", None)
    if not f:
        return
    f.update(moved=False, past=False)
    f.pop("hold", None)
    f.pop("told", None)
    if f.get("first_stop") is None and stop is not None and sgn * (f["entry"] - stop) > 0:
        f.update(first_stop=stop, risk=round(sgn * (f["entry"] - stop), 4))
    if not new_trail and (stop is None or old is not None and sgn * (stop - old) < 0):
        f["hold"] = {"best": f["best"], "bar": (_candles(t) or {}).get("bar")}


def _from_now(t, q):
    """The levels changed: prices from before this moment say nothing about them."""
    now = M.now_ist()
    today = _today(now)
    if fresh(q):
        m = _MARK[t["id"]] = _mark_of(q, today)
    else:
        m = {"ltp": None, "high": None, "low": None, "day": today, "at": _now()}
        _MARK.pop(t["id"], None)
    if t["product"] == "delivery":
        was, days = t.get("checked") or {}, _missed(t, now)[1]
        if days or (was.get("day") == today and (was.get("hm") or "") < "15:25" and now.hour * 60 + now.minute >= 15 * 60 + 30):
            t["replayed"] = days[-1] if days else today
            _event(t, "missed days", first=days[0] if days else today, last=t["replayed"], not_known=days or [today],
                   note="The levels were changed before the candles of the time the app was closed were in: that time was not checked.")
    t["checked"] = dict(m, hm=now.strftime("%H:%M"))


def _id(body):
    try:
        return int(body.get("id"))
    except (TypeError, ValueError, OverflowError):
        raise ValueError("Give the trade's number.") from None


def _find(tid):
    for t in _doc()["trades"]:
        if t["id"] == tid:
            return t
    raise ValueError(f"No paper trade number {tid}.")


# ----------------------------------------------------------------------------- the loop
def _today(now_ist=None):
    return (now_ist or M.now_ist()).strftime("%Y-%m-%d")


def _qday(q):
    import datetime as _dt
    ts = q.get("mt") or q.get("t")
    try:
        return _dt.datetime.fromtimestamp(float(ts), M.IST).strftime("%Y-%m-%d")
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def _mark_of(q, today):
    fresh = _qday(q) == today
    return {"ltp": q["ltp"], "high": q.get("high") if fresh else None, "low": q.get("low") if fresh else None, "day": today, "at": _now()}


def _mark(t, today):
    """What the last check of a trade saw. After a restart, a delivery trade's as it was saved (at most five minutes old)."""
    m = _MARK.get(t["id"])
    if m is None:
        c = t.get("checked")
        if isinstance(c, dict) and c.get("day") == today and c.get("ltp"):
            return c
    return m


def _early(at):
    """A moment before that day's market opened (09:15 IST)."""
    return at is not None and int(float(at) + 19800) % 86400 < 9 * 3600 + 15 * 60


def _range(t, q, today):
    """The prices covered since this trade's last check: (low, high, opening price if this is the day's first look)."""
    px = q["ltp"]
    fresh = _qday(q) == today
    hi_q, lo_q, open_q = (q.get("high"), q.get("low"), q.get("open")) if fresh else (None, None, None)
    m, c = _mark(t, today), t.get("checked") or {}
    if m is None and c.get("day") == today and c.get("ltp") is None and not _early(c.get("at")):
        return px, px, None                          # you changed its levels today, before any fresh price
    since = str(t.get("fill_time") if t["status"] == "open" else t.get("created") or "")
    if m is not None and m["day"] == today and _early(m.get("at")) or m is None and since[:10] == today and since[11:16] < "09:15":
        m, since = None, ""                          # placed or last looked at before the open: the day starts with its opening price
    if m is not None and m["day"] == today:
        lo, hi = min(m["ltp"], px), max(m["ltp"], px)
        if hi_q is not None and m.get("high") is not None and hi_q > m["high"]:
            hi = max(hi, float(hi_q))
        if lo_q is not None and m.get("low") is not None and lo_q < m["low"]:
            lo = min(lo, float(lo_q))
        return lo, hi, None
    if m is None and since.startswith(today):
        return px, px, None                           # seen before today's restart: only the current price is sure
    lo, hi = px, px                                   # the first look of a new day: the day so far
    if hi_q is not None and lo_q is not None:
        lo, hi = min(lo, float(lo_q)), max(hi, float(hi_q))
    return lo, hi, (float(open_q) if open_q else None)


def _session_of(stamp):
    """The session an intraday order placed or filled at `stamp` ("YYYY-MM-DD HH:MM:SS" IST) belongs to: that day's, or
    the next trading day's when the market had already shut (or was shut all day)."""
    import datetime as _dt
    try:
        t = _dt.datetime.strptime(str(stamp)[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    day = t.date()
    if t.hour * 60 + t.minute >= 15 * 60 + 30 or not M.is_trading_day(day):
        for _ in range(15):
            day += _dt.timedelta(days=1)
            if M.is_trading_day(day):
                break
    return day.isoformat()


def _over(t, now_ist):
    """True when the session this intraday trade belongs to has ended."""
    s = _session_of(t.get("fill_time") if t["status"] == "open" else t.get("created"))
    today = _today(now_ist)
    return bool(s) and (s < today or (s == today and now_ist.hour * 60 + now_ist.minute >= 15 * 60 + 30))


def _price_at_square_off(t):
    """The stored 5-minute candle that opened at 15:20 on the trade's own day: (price, where from), or None."""
    import datetime as _dt
    import pandas as _pd
    day = _session_of(t.get("fill_time"))
    try:
        df = D._load(t["symbol"], "5m")
        cut = _pd.Timestamp(_dt.datetime.fromisoformat(day)).tz_localize(M.IST) + _pd.Timedelta(hours=SQUARE_OFF[0], minutes=SQUARE_OFF[1])
        # nothing before 15:15: a file that ends where the app was closed says nothing about 15:20
        x = df[(df.index >= cut - _pd.Timedelta(minutes=5)) & (df.index <= cut)]
        if len(x):
            last = x.iloc[-1]
            return float(last["open"] if x.index[-1] == cut else last["close"]), "stored candle"
    except Exception:
        pass
    return None


def _square_off_live(sym, now_ist):
    """The 15:20 price from today's live 1-minute bars: the 15:20 bar's open (its first trade at or after 15:20:00),
    else the 15:19 bar's close. Used when the 15:20 check ran late (a busy computer), so the trade closes at the 15:20
    price, not at whatever the price was when the check came round."""
    try:
        from . import live as LIVE
        mark = int(now_ist.replace(hour=SQUARE_OFF[0], minute=SQUARE_OFF[1], second=0, microsecond=0).timestamp())
        with LIVE._LOCK:
            bars = dict(LIVE.BARS.get(sym) or {})
        if mark in bars:
            return float(bars[mark][0]), "15:20 candle"
        if mark - 60 in bars:
            return float(bars[mark - 60][3]), "15:19 candle"
    except Exception:
        pass
    return None


WAIT_DAY = "Its session is over. Waiting for that day's prices, to close it at the 15:20 price."
_LATE = {}               # trade id -> {"n": downloads tried, "at": when the last one ended, "busy"}
LATE_TRIES, LATE_WAIT = 4, 60.0


def _want_day(t):
    """Ask for the candles of the day a trade should have been closed on. False once that has been tried enough."""
    s = _LATE.setdefault(t["id"], {"n": 0, "at": 0.0, "busy": False})
    if s["busy"] or (s["at"] and s["n"] < LATE_TRIES and _now() - s["at"] < LATE_WAIT):
        return True
    if s["n"] >= LATE_TRIES:
        return False
    s["busy"] = True

    def go():
        try:
            ok = D.fetch(t["symbol"], "5m", "60d", lambda *_: None)
        except Exception:
            ok = False
        if ok:
            s["n"] += 1                       # only an answer counts: without internet it waits
        s.update(busy=False, at=_now())
    threading.Thread(target=go, daemon=True).start()
    return True


def _as_filled(t, px, like=None):
    """A stored price on the scale of the trade's own day: a split or bonus since then has rescaled the candles, not the fill.
    like: a price to tell the scale by, when it is not `px` itself."""
    from . import adjust as ADJ
    day = _session_of(t.get("fill_time"))
    try:
        for tf in ("5m", "1d"):
            f = ADJ.factor_since(t["symbol"], day, tf)
            if f != 1.0:                       # the nearer of the two: no share moves by a split's ratio in one session
                return px * min(1.0, 1 / f, key=lambda k: abs((like or px) * k / t["fill_price"] - 1))
    except Exception:
        pass
    return px


GAP = 5                  # minutes without a check after which an intraday trade is worked out from candles
YAHOO_LATE = 15          # minutes until a candle that has ended is whole in Yahoo's answer
_WAIT_FIVE = {}          # trade id -> what _catch_up waits for: since when, until when the candles must reach, the last download
_AT_CLOSE = {}           # trade id -> (day, the first fresh price of the 15:20 minute), while its candles are waited for


def _five(t, day):
    """(the finished 5-minute candles of a session before 15:20 as [(start, row)], the time up to which all of them are in)."""
    import datetime as _dt
    import pandas as _pd
    df = D._load(t["symbol"], "5m")
    if df is None or not len(df):
        return [], None
    five, end = _dt.timedelta(minutes=5), df.index[-1] + _dt.timedelta(minutes=5)
    try:                                       # the newest candle is whole when it was downloaded late enough
        got = _pd.Timestamp(D.B.path(t["symbol"], "5m").stat().st_mtime, unit="s", tz="UTC")
    except OSError:
        got = None
    upto = end if got is not None and got >= end + _dt.timedelta(minutes=YAHOO_LATE) else df.index[-1]
    cut = _pd.Timestamp(day).tz_localize(M.IST)
    x = df[(df.index >= cut) & (df.index < cut + _pd.Timedelta(hours=SQUARE_OFF[0], minutes=SQUARE_OFF[1])) & (df.index + five <= upto)]
    x = x[["open", "high", "low", "close"]].dropna()
    return list(zip(x.index, x.to_dict("records"))), upto


def _catch_up(t, now_ist, over=False, live=True, at_once=False):
    """An intraday trade that no check saw for more than five minutes: its stop and targets against the finished 5-minute
    candles since the last check, in order, the stop first. The trailing stop does not move for them. over: its session has
    ended. live: a fresh price goes on from here. Returns True when the trade was worked out, False when there was nothing to
    do, None while the candles are waited for (three minutes at most, from when they can be in)."""
    import datetime as _dt
    import pandas as _pd
    c, day = t.get("checked"), _session_of(t.get("fill_time"))
    if t["product"] != "intraday" or t["status"] != "open" or not isinstance(c, dict) or c.get("day") != day or not c.get("hm"):
        return False                                       # a trade from an earlier version: nothing is known, nothing is made up
    seen = _pd.Timestamp(f"{day} {c['hm']}").tz_localize(M.IST)
    end = _pd.Timestamp(day).tz_localize(M.IST) + _pd.Timedelta(hours=SQUARE_OFF[0], minutes=SQUARE_OFF[1])
    now = _pd.Timestamp(now_ist)
    till = end if over else min(now, end)
    if till <= seen or not over and till - seen <= _pd.Timedelta(minutes=GAP):
        return False
    w = _WAIT_FIVE.get(t["id"])
    if w is None or w["seen"] != seen or w["over"] != over:
        want = end if over else min(end, (now - _pd.Timedelta(minutes=YAHOO_LATE)).floor("5min"))
        w = _WAIT_FIVE[t["id"]] = {"seen": seen, "over": over, "want": want, "since": max(now, want + _pd.Timedelta(minutes=YAHOO_LATE)), "asked": None}
    rows, upto = _five(t, day)
    missing = w["want"] >= seen + _pd.Timedelta(minutes=5) and (upto is None or upto < w["want"])
    if missing and not at_once and now - w["since"] < _pd.Timedelta(seconds=UNSURE_MAX):
        if w["asked"] is None or now - w["asked"] >= _pd.Timedelta(seconds=LATE_WAIT):
            w["asked"] = now
            threading.Thread(target=lambda: D.fetch(t["symbol"], "5m", "60d", lambda *_: None), daemon=True).start()
        return None
    _WAIT_FIVE.pop(t["id"], None)
    sgn, five, unsure, sold = _sgn(t), _dt.timedelta(minutes=5), [], False
    k = _as_filled(t, 1.0, rows[0][1]["close"]) if rows else 1.0
    last, low, high, at = c.get("ltp"), c.get("low"), c.get("high"), seen
    said = f"The app was closed or had no fresh price: worked out later from the 5-minute candles of {day}, the stop first."
    for start, row in rows:
        if start + five <= seen or t["status"] != "open":
            continue
        o, h, l, close = (float(row[x]) * k for x in ("open", "high", "low", "close"))
        lo, hi = l, h
        if start <= seen:                                  # the last check was inside this candle: only what is surely after it counts
            known = [x for x in (last, close) if x]
            lo, hi, o = min(known), max(known), last or close
            if low is not None and l < low:
                lo = min(lo, l)
            if high is not None and h > high:
                hi = max(hi, h)
            stop, todo = t.get("stop"), _open_targets(t)
            near, far, near0, far0 = (lo, hi, l, h) if sgn > 0 else (hi, lo, h, l)
            if stop is not None and sgn * (near0 - stop) <= 0 < sgn * (near - stop) or todo and sgn * (far0 - todo[0][1]["price"]) >= 0 > sgn * (far - todo[0][1]["price"]):
                unsure.append(f"{start:%H:%M}")
        f, px = t.get("trail_from") or {}, close
        if f.get("past") and t.get("stop") is not None:     # the stop was moved past the price: out at the next one, unless that is back
            if sgn * (o - t["stop"]) > 0:
                f["past"] = False
            else:
                px = o
        sold = _check(t, lo, hi, None, px, "5-minute candle", f"{start + five:%Y-%m-%d %H:%M:00}", said) or sold
        last, at = close, start + five
        low, high = (None if low is None else min(low, l)), (None if high is None else max(high, h))
    if t["status"] == "open":
        stop, todo = t.get("stop"), _open_targets(t)
        near, far = (low, high) if sgn > 0 else (high, low)
        # after the last candle only a new low or high of the day tells more
        hidden = stop is not None and (near is None or sgn * (near - stop) <= 0) or todo and (far is None or sgn * (far - todo[0][1]["price"]) >= 0)
        if at < till and (missing or hidden or not live):
            unsure.append(f"{at:%H:%M} to {till:%H:%M}")
        m = {"ltp": last, "low": low, "high": high, "day": day, "at": _now() if live else at.timestamp()}
        t["checked"] = dict(m, hm=f"{till if live or over else at:%H:%M}")
        if live and last:
            _MARK[t["id"]] = m
    if sold or till - seen > _pd.Timedelta(minutes=GAP):
        _event(t, "missed days", first=f"{seen:%Y-%m-%d %H:%M}", last=f"{till if t['status'] == 'open' else at:%Y-%m-%d %H:%M}", sold=sold,
               note="Worked out later from the 5-minute candles, the stop first." + (
                   " Not known: whether the stop or a target was touched where the candles are missing or do not tell (" + ", ".join(unsure) + ")." if unsure else ""),
               **({"not_known": unsure} if unsure else {}))
    return True


def _before_you(t):
    """Before you change or close an intraday trade: the time that no check saw belongs to the old levels."""
    if _catch_up(t, M.now_ist(), live=fresh_quote(t["symbol"]) is not None, at_once=True):
        _save()
        if t["status"] != "open":
            raise ValueError(f"That trade has ended: {t['exit_reason']}.")


def _close_late(t, now_ist):
    """The app was closed (or the PC asleep) at 15:20: close the intraday trade at that day's 15:20 price, once that day's
    candles are in. Returns False while they are still being asked for."""
    found = _price_at_square_off(t)
    note = "Closed late: the app was not running at 15:20, so the price is from the stored candles of that day."
    if found is None:
        if _want_day(t):
            if t.get("wait") != WAIT_DAY:
                t["wait"] = WAIT_DAY
                _save()
            return False
        q = _last_close(t["symbol"])
        found = (q["ltp"], q["src"]) if q else (t["fill_price"], "entry")
        note = "Closed late: that day's 15:20 price could not be found, so this is the last price known, not a real 15:20 price."
    done = _catch_up(t, now_ist, over=True, live=False)      # the stop or a target passed before 15:20 comes first
    if done is None:
        if t.get("wait") != WAIT_DAY:
            t["wait"] = WAIT_DAY
            _save()
        return False
    _LATE.pop(t["id"], None)
    t.pop("wait", None)
    if t["status"] != "open":
        return True
    found = (_as_filled(t, found[0]), found[1])
    _close(t, found[0], "intraday square-off at 15:20", found[1], note=note)
    return True


def _session_before(day):
    import datetime as _dt
    d = _dt.date.fromisoformat(day)
    for _ in range(12):
        d -= _dt.timedelta(days=1)
        if M.is_trading_day(d):
            break
    return d.isoformat()


_UNSURE = {}             # trade id -> (day, since when it could not be told whether a step is a split)
UNSURE_MAX = 180.0


def _may_wait(t, today):
    u = _UNSURE.get(t["id"])
    if u is None or u[0] != today:
        _UNSURE[t["id"]] = (today, _now())
        threading.Thread(target=lambda: D.fetch(t["symbol"], "1d", "1mo", lambda *_: None), daemon=True).start()
        return True
    return _now() - u[1] < UNSURE_MAX


def _new_scale(t, q, today):
    """A split or bonus since this trade was last looked at: more shares at a lower price (or the other way), worth the same.
    True when the trade was changed, False when there was nothing, None while it cannot be told yet."""
    from . import adjust as ADJ
    since = str(t.get("scale_day") or t.get("fill_time") or t.get("created") or today)[:10]
    if since >= today:
        return False
    try:
        ADJ.morning([t["symbol"]], log=lambda *_: None)
        f = ADJ.factor_since(t["symbol"], since, "1d", today)
    except Exception:
        return False
    seen = t.get("seen") or []
    d = D._load(t["symbol"], "1d")
    d = d[[x.date().isoformat() < today for x in d.index]] if d is not None and len(d) else None
    has = d is not None and len(d) > 0
    if f == 1.0 and not has and q.get("prev") and len(seen) == 3 and seen[1] and seen[0] == _session_before(today) and seen[2] >= "15:20":
        # a stock without stored candles: the broker's previous close against the price this trade was last checked at
        x = float(q["prev"]) / float(seen[1])
        r = min(ADJ.RATIOS, key=lambda k: abs(max(x, 1 / x) / k - 1))
        if not 1 / 1.2 < x < 1.2 and abs(max(x, 1 / x) / r - 1) <= 0.06:
            f = 1 / r if x < 1 else float(r)
    import datetime as _dt
    if f == 1.0 and has and (_dt.date.fromisoformat(today) - d.index[-1].date()).days <= 12:       # older days say nothing about a step
        x = float(q.get("prev") or q["ltp"]) / float(d["close"].iloc[-1])
        whole = d.index[-1].date().isoformat() == _session_before(today) and D.whole_day(t["symbol"], "1d", d.index[-1].date())
        if not 0.8 < x < 1.25 and not (whole and q.get("prev")):
            # a big step, and either the stored days end too early or the broker has not said yesterday's close yet: ask for
            # the days, wait a little, then take it for what it looks like, a real move
            if _may_wait(t, today):
                return None
    _UNSURE.pop(t["id"], None)
    t["scale_day"] = today
    if f == 1.0:
        return False
    from .plan import tick
    for k in ("fill_price", "stop", "price", "atr", "risk"):
        if t.get(k):
            v = t[k] * f
            t[k] = round(v, 4) if k in ("atr", "risk") else round(round(v / tick(v)) * tick(v), 2) if k != "fill_price" else round(v, 4)
    for k in ("entry", "risk", "best", "atr", "first_stop", "saved_best", "told"):
        if (t.get("trail_from") or {}).get(k):
            t["trail_from"][k] = round(t["trail_from"][k] * f, 4)
    if ((t.get("trail_from") or {}).get("hold") or {}).get("best"):
        t["trail_from"]["hold"]["best"] = round(t["trail_from"]["hold"]["best"] * f, 4)
    for k in ("ltp", "low", "high"):
        for box in ("checked", "fill_range"):
            if (t.get(box) or {}).get(k):
                t[box][k] = round(t[box][k] * f, 4)
    cfg = t.get("trail")
    if isinstance(cfg, dict) and cfg.get("mode") == "rupees":
        cfg["value"] = max(0.01, round(cfg["value"] * f, 4))
    for g in t["targets"]:
        v = g["price"] * f
        g["price"] = round(round(v / tick(v)) * tick(v), 2)
    # the parts already sold: their shares and prices on the new scale, the money they brought as it was
    was, left = t["qty"], _left(t)
    for p in t["parts"]:
        p.update(qty=max(1, round(p["qty"] / f)), price=round(p["price"] * f, 4))
    for n, g in enumerate(t["targets"], 1):
        if g.get("done"):
            g["qty"] = sum(p["qty"] for p in t["parts"] if p.get("target") == n)
    t["qty"] = max(1, int(left / f + 1e-6)) + sum(p["qty"] for p in t["parts"])
    _allot(t)
    _CANDLES.clear()
    t["note"] = f"Split or bonus: {was} shares became {t['qty']}, and the prices of this trade were changed to match."
    _event(t, "split", factor=round(f, 6), qty=t["qty"], was=was)
    return True


# ----------------------------------------------------------------------------- one check of an open trade
def _check(t, lo, hi, gap, px, src, when=None, note=None):
    """The price covered lo to hi since the last check and stands at px. gap: the day's opening price, when this is the first
    look at the day. The stop from before this check goes first, for all that is left; then the targets, nearest first.
    Returns True when something was sold (or bought back)."""
    sgn, stop = _sgn(t), t.get("stop")
    f = t.get("trail_from") or {}
    if gap is not None and stop is not None and sgn * (gap - stop) <= 0:
        _close(t, gap, "stop hit at the open (the price opened past the stop)", src, note=note, when=when and when[:10] + " 09:15:00")
        return True
    if gap is not None and stop is not None and f.get("past"):
        f["past"] = False                                    # the day opened on the good side of the stop: it was in the market from there
    hit = False
    if gap is not None:
        for n, g in _open_targets(t, True):
            if sgn * (gap - g["price"]) >= 0:
                _target_hit(t, n, g, gap, src, when and when[:10] + " 09:15:00", note, " at the open (the price opened past the target)")
                hit = True
    far, near = (hi, lo) if sgn > 0 else (lo, hi)
    todo = _open_targets(t, True) if t["status"] == "open" else []
    if t["status"] == "open" and stop is not None and sgn * (near - stop) <= 0:
        if f.get("past"):                                    # the stop was never in the market at that price
            stop = min(stop, px) if sgn > 0 else max(stop, px)
        why = "trailing stop hit" if f.get("moved") else f"stop hit (moved after target {t['stop_by']})" if t.get("stop_by") else "stop hit"
        both = any(sgn * (far - g["price"]) >= 0 for _, g in todo)
        said = "The stop and the target were both touched between two checks; the stop is taken as first." if both else None
        _close(t, stop, why, src, note=" ".join(x for x in (note, said) if x) or None, when=when)
        return True
    if f.get("past") and sgn * (px - (stop or 0)) > 0:
        f["past"] = False
    for n, g in todo:
        if sgn * (far - g["price"]) >= 0:
            _target_hit(t, n, g, g["price"], src, when, note)
            hit = True
    if hit and t["status"] == "open":
        _after_target(t, px)                                # for the next check, never for this one
    return hit


def _target_hit(t, n, g, px, src, when, note, how=""):
    for x in t["targets"][:n]:                               # a nearer one without a whole share was passed on the way
        x["done"] = True
    if not g["qty"]:
        _next_target(t)
        _event(t, "target reached", target=n, price=g["price"], note="Its share is less than one whole share: nothing was sold.")
        return
    many = len(t["targets"]) > 1
    _close(t, px, f"target {n} hit{how}" if many else f"target hit{how}", src, slip=False, note=note, qty=g["qty"], target=n, when=when)


# ----------------------------------------------------------------------------- days the app was closed (delivery trades)
_SAVED_AT = {}                # trade id -> when its last check was last written to the file
_REPLAY_AT = {}               # trade id -> when the missed days were last looked for, while the market is shut
_WAIT_DAYS = {}               # trade id -> (day, since when the missed days' candles are waited for)
SAVE_CHECK = 300.0


def _missed(t, now_ist):
    """(the last check of a delivery trade, the sessions since then that no check saw, oldest first). The day of the last check
    is one of them when the app was closed before that day's end. A trade from an earlier version has no last check on file
    until its first one: nothing is known, and nothing is made up."""
    import datetime as _dt
    c = t.get("checked")
    if not isinstance(c, dict) or not c.get("day"):
        if not t.get("fill_range"):
            return None, []
        c = {"day": t["fill_time"][:10], "hm": t["fill_time"][11:16], "ltp": t["fill_price"], **t["fill_range"]}
    today, mins = now_ist.date(), now_ist.hour * 60 + now_ist.minute
    d, days = _dt.date.fromisoformat(c["day"]), []
    if d == today and mins < 15 * 60 + 30:
        return c, []
    done = str(t.get("replayed") or "")
    while d <= today and len(days) < 400:
        day = d.isoformat()
        over = d < today or (mins >= 15 * 60 + 30 and D.whole_day(t["symbol"], "1d", d) and _has_day(t["symbol"], d))
        if over and day > done and not (day == c["day"] and (c.get("hm") or "") >= "15:25") and M.is_trading_day(d):
            days.append(day)
        d += _dt.timedelta(days=1)
    return c, days


def _days_of(sym):
    """(a stock's daily candles, True when they are its own stored ones). A stock outside the usual lists has them in NSE's
    daily files only (ps/nse2000.py), where every day is whole."""
    df = D._load(sym, "1d")
    if df is not None and len(df):
        return df, True
    try:
        from . import nse2000
        return nse2000.frame(sym), False
    except Exception:
        return None, False


def _needs_candles(cfg, sym, product):
    """An ATR or candle trail cannot be worked out for a stock without any stored candles: refused, never made up."""
    if cfg["mode"] in ("atr", "candle") and _atr_for(sym, product) is None:
        raise ValueError(f"There are no {'15-minute' if product == 'intraday' else 'daily'} candles of {sym} on this computer, so this trailing stop cannot be worked out. "
                         "Choose percent, rupees or steps instead.")


def _has_day(sym, d):
    x = D._load(sym, "1d")
    return x is not None and len(x) > 0 and x.index[-1].date() >= d


def _rest_of_day(t, c, row):
    """(low, high, sure) of what is left of the last check's day, from that day's candle `row` (a low under the one seen at the
    last check came after it) and the stored 5-minute candles that start after the check."""
    import pandas as _pd
    known = [x for x in (c.get("ltp"), float(row["close"])) if x]
    lo, hi = min(known), max(known)
    sure = {"low": c.get("low") is not None, "high": c.get("high") is not None}
    if sure["low"] and row["low"] < c["low"]:
        lo = min(lo, float(row["low"]))
    if sure["high"] and row["high"] > c["high"]:
        hi = max(hi, float(row["high"]))
    try:
        df = D._load(t["symbol"], "5m")
        day = _pd.Timestamp(c["day"]).tz_localize(M.IST)
        if df is not None and len(df):
            x = df[(df.index >= _pd.Timestamp(f"{c['day']} {c['hm']}").tz_localize(M.IST)) & (df.index < day + _pd.Timedelta(days=1))]
            if len(x):
                lo, hi = min(lo, float(x["low"].min())), max(hi, float(x["high"].max()))
                if x.index[-1] >= day + _pd.Timedelta(hours=15, minutes=20):
                    sure = {"low": True, "high": True}
    except Exception:
        pass
    return lo, hi, sure


def _one_scale(c, d, days):
    """The candles of these days are on the scale of the trade: its last price lies in its own day's candle, and no day opens a
    fifth away from the close before (a split or bonus; with a live price _new_scale settles it first)."""
    last = None
    for day in [c["day"]] + [x for x in days if x != c["day"]]:
        if day not in d:
            continue
        r = d[day]
        if last is None and c.get("ltp") and day == c["day"] and not r["low"] * .97 <= c["ltp"] <= r["high"] * 1.03:
            return False
        if last and not 0.8 < r["open"] / last < 1.25:
            return False
        last = r["close"]
    return True


def _replay(t, now_ist, live, at_once=False):
    """A delivery trade on the sessions the app did not see: its stop and targets against the stored daily candles, the stop
    first. The trailing stop does not move for them. live: the day's first check with a fresh price, which waits up to three
    minutes for missing candles. Returns True when the trade changed, None while waiting."""
    if not live and not at_once and 0 <= _now() - _REPLAY_AT.get(t["id"], 0) < 30:
        return False                                           # looked half a minute ago
    _REPLAY_AT[t["id"]] = _now()
    c, days = _missed(t, now_ist)
    if not days:
        return False
    df, own = _days_of(t["symbol"])
    import datetime as _dt
    end = _dt.date.fromisoformat(days[-1])
    if df is None or not len(df) or df.index[-1].date() < end or (own and df.index[-1].date() == end and not D.whole_day(t["symbol"], "1d", end)):
        if not live:
            return False                                       # the evening download brings them
        if df is not None and len(df) and _wait_days(t, days[0], now_ist):
            return None
    d = {} if df is None else {x.date().isoformat(): row for x, row in zip(df.index, df.to_dict("records")) if x.date().isoformat() >= c["day"]}
    if not live and not _one_scale(c, d, days):
        return False
    _WAIT_DAYS.pop(t["id"], None)
    sold, unsure = False, []
    for day in days:
        row = d.get(day)
        if not row or not all(row.get(k) and row[k] == row[k] for k in ("open", "high", "low", "close")):
            unsure.append(day)
            continue
        lo, hi, gap = float(row["low"]), float(row["high"]), float(row["open"])
        if day == c["day"] and (c.get("hm") or "") >= "09:15":
            lo, hi, sure = _rest_of_day(t, c, row)
            gap, stop, todo = None, t.get("stop"), _open_targets(t)
            low_level, high_level = (stop, todo[0][1]["price"] if todo else None) if _sgn(t) > 0 else (todo[0][1]["price"] if todo else None, stop)
            if (low_level and not sure["low"] and row["low"] <= low_level < lo) or (high_level and not sure["high"] and row["high"] >= high_level > hi):
                unsure.append(day)                            # touched that day, but maybe before the last check
        sold = _check(t, lo, hi, gap, float(row["close"]), "daily candle", f"{day} 15:30:00",
                      f"The app was closed: worked out later from the candle of {day}, the stop first.") or sold
        if t["status"] != "open":
            break
    t["replayed"] = days[-1]
    _event(t, "missed days", days=len(days), first=days[0], last=days[-1], sold=sold,
           **({"not_known": unsure, "note": "Prices of these days are missing or do not tell whether the stop or a target was touched."} if unsure else {}))
    return True


def _wait_days(t, first, now_ist):
    """Ask for the missing daily candles once, and wait for them up to three minutes. False when the wait is over."""
    import datetime as _dt
    today = _today(now_ist)
    w = _WAIT_DAYS.get(t["id"])
    if w is None or w[0] != today:
        _WAIT_DAYS[t["id"]] = (today, _now())
        gone = (now_ist.date() - _dt.date.fromisoformat(first)).days
        rng = "1mo" if gone < 25 else "6mo" if gone < 170 else "2y"
        threading.Thread(target=lambda: D.fetch(t["symbol"], "1d", rng, lambda *_: None), daemon=True).start()
        return True
    return _now() - w[1] < UNSURE_MAX


def step(now_ist=None):
    """One check of every waiting and open trade against the latest prices. Returns True when something changed."""
    now_ist = now_ist or M.now_ist()
    today = _today(now_ist)
    changed = False
    is_open = M.market_status(now_ist) == "open"
    mins = now_ist.hour * 60 + now_ist.minute
    late = mins >= SQUARE_OFF[0] * 60 + SQUARE_OFF[1]
    cut = cutoff_minutes()
    with _LOCK:
        changed = _STATE.pop("unsaved", False)
        for t in _doc()["trades"]:
            if t["status"] not in ("pending", "open"):
                continue
            if t["product"] == "intraday" and _over(t, now_ist):       # its session ended without the app
                if t["status"] == "pending":
                    t.update(status="cancelled", exit_time=_iso(), note="Not filled in its session.")
                    t.pop("wait", None)
                    _MARK.pop(t["id"], None)
                    _event(t, "cancelled", by="end of its session")
                elif not _close_late(t, now_ist):
                    continue
                changed = True
                continue
            if t["product"] == "intraday" and is_open and t["status"] == "pending" and cut <= mins and not late:
                t.update(status="cancelled", exit_time=_iso(),
                         note=f"Not filled by {cut // 60:02d}:{cut % 60:02d}, the last time for a new intraday trade.")
                t.pop("wait", None)
                _MARK.pop(t["id"], None)
                _event(t, "cancelled", by="the intraday cutoff")
                changed = True
                continue
            if t["product"] == "intraday" and is_open and late:
                if t["status"] == "pending":
                    t.update(status="cancelled", exit_time=_iso(), note="Not filled by 15:20.")
                    _MARK.pop(t["id"], None)
                    _event(t, "cancelled", by="15:20 cut-off")
                else:
                    fq = fresh_quote(t["symbol"])
                    if fq and mins == SQUARE_OFF[0] * 60 + SQUARE_OFF[1]:      # a price of 15:26 is not that of 15:20
                        _AT_CLOSE.setdefault(t["id"], (today, fq))
                    fq = _AT_CLOSE[t["id"]][1] if _AT_CLOSE.get(t["id"], ("",))[0] == today else None
                    if fq:
                        s = _catch_up(t, now_ist)               # what was touched since the last check (the PC slept) comes first
                        if s is None:
                            continue
                        changed = s or changed
                        if t["status"] == "open" and (_mark(t, today) or {}).get("day") == today:
                            lo, hi, _ = _range(t, fq, today)
                            changed = _check(t, lo, hi, None, fq["ltp"], fq["src"]) or changed
                        if t["status"] != "open":
                            continue
                    # the last live or polled price; without one, the last fresh price this trade was checked at.
                    # A check that came round more than 5 s after 15:20 takes the 15:20 price from today's live bars.
                    q = None
                    if (now_ist.hour * 60 + now_ist.minute) * 60 + now_ist.second > (SQUARE_OFF[0] * 60 + SQUARE_OFF[1]) * 60 + 5:
                        found = _square_off_live(t["symbol"], now_ist)
                        q = {"ltp": found[0], "src": found[1]} if found else None
                    q = q or fq
                    m = _MARK.get(t["id"])
                    if q is None and m and m["day"] == today and _now() - m.get("at", 0) <= 300:
                        q = {"ltp": m["ltp"], "src": "last live price seen"}
                    if q is None:              # no price of 15:20 (the PC slept, the feed is down): that day's candles will tell
                        continue
                    _close(t, q["ltp"], "intraday square-off at 15:20", q.get("src"))
                changed = True
                continue
            missed = t["product"] == "delivery" and t["status"] == "open"
            if not is_open:
                changed = bool(missed and _replay(t, now_ist, False)) or changed
                continue
            q = fresh_quote(t["symbol"])
            if not q:                          # delayed or last-close prices never fill, stop or hit a target
                if t["status"] == "pending" and t.get("wait") != WAIT_LIVE:
                    t["wait"] = WAIT_LIVE
                    changed = True
                changed = bool(missed and _replay(t, now_ist, False)) or changed
                continue
            if t["status"] == "pending" and t.get("price") is None:      # a market order that waited for a live price
                _fill(t, q["ltp"], q, "market")
                if t["status"] == "open":
                    _MARK[t["id"]] = _mark_of(q, today)
                changed = True
                continue
            if t.get("wait"):
                t.pop("wait", None)
                changed = True
            if t["status"] == "open" and t["product"] == "intraday":
                s = _catch_up(t, now_ist)
                if s is None:
                    continue
                changed = s or changed
                if t["status"] != "open":
                    continue
            m = _mark(t, today)
            if m is None or m["day"] != today:          # the first look of a day: was there a split or bonus overnight?
                s = _new_scale(t, q, today)
                if s is None:
                    continue                            # it looks like one; the broker's previous close will tell
                changed = s or changed
                if missed:
                    s = _replay(t, now_ist, True)       # days the app was closed come before today
                    if s is None:
                        continue
                    changed = s or changed
                    if t["status"] != "open":
                        continue
            lo, hi, gap = _range(t, q, today)
            if t["status"] == "pending":
                p = t["price"]
                up = t.get("dir") == "up"
                if gap is None and m is None and _stop_entry(t) and ((up and q["ltp"] >= p) or (not up and q["ltp"] <= p)):
                    p = q["ltp"]                      # the first price it is checked at is already past it: that is what it costs
                if gap is not None and ((up and gap >= p) or (not up and gap <= p)):
                    _fill(t, gap, q, "at the open")
                    changed = True
                elif (up and hi >= p) or (not up and lo <= p):
                    _fill(t, p, q, "stop entry" if _stop_entry(t) else "limit")
                    changed = True
                _MARK[t["id"]] = _mark_of(q, today)
                continue
            changed = _check(t, lo, hi, gap, q["ltp"], q["src"]) or changed
            if t["status"] != "open":
                continue
            m = _MARK[t["id"]] = _mark_of(q, today)
            changed = _trail(t, lo, hi, q["ltp"]) or changed           # for the next check, never for this one
            hm = now_ist.strftime("%H:%M")
            t["checked"] = dict(m, hm=hm)                          # what a check after a restart, _replay or _catch_up goes on from
            if t["product"] == "delivery" and hm >= "15:20" and (t.get("seen") or ["", 0, ""])[::2] != [today, hm]:
                t["seen"], changed = [today, q["ltp"], hm], True          # near the close, for the morning after (_new_scale)
            if not 0 <= _now() - _SAVED_AT.get(t["id"], 0) < SAVE_CHECK:
                _SAVED_AT[t["id"]], changed = _now(), True
        if changed:
            _save(keep=True)
    return changed


def _refresh_delayed():
    """Yahoo quotes for stocks without a broker price: the ones with paper trades and the ones you are looking at."""
    now = _now()
    for s, seen in list(_WATCH.items()):
        if now - seen > 90:
            _WATCH.pop(s, None)
    want = set(open_symbols()) | set(_WATCH)
    for s in want:
        if broker_quote(s):
            continue
        if now - _LOOP["last_yahoo"].get(s, 0) < YAHOO_EVERY:
            continue
        _LOOP["last_yahoo"][s] = now
        try:
            _QUOTES[s] = _yahoo(s)
        except Exception:
            pass


def _run():
    n = 0
    while True:
        try:
            _refresh_delayed()
            step()
        except Exception:
            pass
        if n % 60 == 0:
            try:
                backup()
            except Exception:
                pass
        n += 1
        time.sleep(1.0)


def _ensure_loop():
    with _LOCK:
        th = _LOOP["thread"]
        if th is None or not th.is_alive():
            th = _LOOP["thread"] = threading.Thread(target=_run, name="paper-trading", daemon=True)
            th.start()


def start():
    """Start checking trades (once the engine is up, so trades fill and close while the app is open)."""
    _doc()
    _ensure_loop()


# ----------------------------------------------------------------------------- what the app shows
def _trail_note(t):
    """Where the trailing stop stands, in one line."""
    f, cfg, sgn, stop = t["trail_from"], _cfg(t), _sgn(t), t.get("stop")
    if cfg["mode"] == "smart":
        return TRAIL.note(sgn, f["entry"], f["risk"], stop, f["best"])
    if f.get("hold"):
        return "your own stop: the trail goes on once the trade makes a new best price"
    if not LV.started(cfg, sgn, f["entry"], f["risk"], f["best"], any(g.get("done") for g in t.get("targets") or [])):
        if cfg["start"] == "t1":
            return "waits for target 1 before it moves"
        return f"waits for +{cfg['start_r']:g}R ({f['entry'] + sgn * cfg['start_r'] * f['risk']:,.2f}) before it moves"
    locked = sgn * (stop - f["entry"]) / f["risk"] if stop is not None and f["risk"] else None
    return f"{LV.words(cfg, _kind(t))}; best price {f['best']:,.2f}" + (f"; {locked:+.1f}R locked in" if locked is not None and locked > 0 else "")


def trade_view(t, q=None):
    v = {k: x for k, x in t.items() if k not in ("checked", "fill_range", "replayed", "seen", "stop_by", "risk")}
    cfg = _cfg(t)
    v.update(trail=cfg, trail_words=LV.words(cfg, _kind(t)), left=_left(t), first_risk=t.get("risk"))
    if t["status"] in ("open", "pending"):
        todo = _open_targets(t)
        real = [n for n, g in enumerate(t["targets"], 1) if g.get("done") or g.get("qty")]
        if todo:
            v["next_target"] = {"n": todo[0][0], "of": len(real), "price": todo[0][1]["price"], "qty": todo[0][1]["qty"]}
        q = q or quote(t["symbol"])
        if t["status"] == "open":
            v["booked"] = _booked(t)
            if cfg["mode"] != "off" and t.get("trail_from"):
                v["trail_note"] = _trail_note(t)
        if q:
            v["ltp"] = round(q["ltp"], 2)
            v["src"] = q["src"]
            v["price_time"] = q["t"]
            if t["status"] == "open":
                sgn, left = _sgn(t), v["left"]
                gross = sgn * (q["ltp"] - t["fill_price"]) * left
                exit_px = COST.worse(q["ltp"], t.get("slippage_pct") or 0, buying=t["side"] == "sell")
                est = sgn * (exit_px - t["fill_price"]) * left - _charges(t, exit_px)["total"]
                v["gross_pnl"] = round(gross, 2)
                v["pnl"] = round(est, 2)                   # what you would keep from the shares left if you closed now
                v["costs_est"] = round(gross - est, 2)     # charges and slippage of closing now
                v["total_pnl"] = round(est + v["booked"], 2)
                v["r"] = _result_r(t, est)
                v["pnl_pct"] = round(100 * sgn * (q["ltp"] - t["fill_price"]) / t["fill_price"], 2) if t["fill_price"] else None
            else:
                v["away_pct"] = round(100 * (t["price"] - q["ltp"]) / q["ltp"], 2) if q["ltp"] and t.get("price") else None
    elif t["status"] == "closed" and t.get("fill_price"):
        v["pnl_pct"] = round(100 * _sgn(t) * (t["exit_price"] - t["fill_price"]) / t["fill_price"], 2)
        v["r"] = _result_r(t)
    if isinstance(v.get("costs"), dict):
        v["costs_detail"] = v["costs"]
        v["costs"] = v["costs"].get("total", 0.0)
    return v


def free_capital():
    """Pretend money not in open trades: the capital, plus what closed trades and sold parts made or lost."""
    with _LOCK:
        d = _doc()
        used = sum(t["fill_price"] * _left(t) for t in d["trades"] if t["status"] == "open")
        made = sum((t.get("pnl") or 0) if t["status"] == "closed" else _booked(t) for t in d["trades"] if t["status"] in ("open", "closed"))
        return round(float(d["settings"]["capital"]) + made - used, 2)


def view():
    """Everything the Paper trading screen shows, asked for every second."""
    _ensure_loop()
    d = _doc()
    today = M.now_ist().strftime("%Y-%m-%d")
    open_, pending, done = [], [], []
    for t in reversed(d["trades"]):
        if t["status"] == "open":
            open_.append(trade_view(t))
        elif t["status"] == "pending":
            pending.append(trade_view(t))
        else:
            done.append(trade_view(t))
    unreal = sum(t.get("pnl") or 0 for t in open_)
    real = sum(t.get("pnl") or 0 for t in done if t["status"] == "closed") + sum(t["booked"] for t in open_)
    costs = sum(t.get("costs") or 0 for t in done if t["status"] == "closed") + sum(p["costs"]["total"] for t in open_ for p in t["parts"])

    def exits(t):
        """The parts of a trade sold today; a trade from an earlier version ended in one."""
        parts = t.get("parts") or ([{"qty": t["qty"], "price": t.get("exit_price"), "time": t.get("exit_time"), "pnl": t.get("pnl") or 0,
                                     "costs": {"total": t.get("costs") or 0}}] if t["status"] == "closed" else [])
        return [p for p in parts if str(p.get("time") or "").startswith(today)]

    def day_part(t):
        """What today added to a trade: from its fill when that was today, else from yesterday's close."""
        sold = exits(t)
        if str(t.get("fill_time") or "").startswith(today):
            return sum(p["pnl"] for p in sold) + ((t.get("pnl") or 0) if t["status"] == "open" else 0)
        q = quote(t["symbol"]) or {}
        prev = q.get("prev")
        if not prev:
            d_ = D._load(t["symbol"], "1d")
            prev = M.prev_close(_now(), d_)
        if not prev:
            return 0
        out = sum((p["price"] - prev) * p["qty"] for p in sold)
        if t["status"] == "open" and t.get("ltp") and _qday(q) == today:      # else no price from today (a weekend, before the open)
            out += (t["ltp"] - prev) * t["left"]
        return out * _sgn(t)
    ended = open_ + [t for t in done if t["status"] == "closed"]
    real_today = sum(p["pnl"] for t in ended for p in exits(t))
    used = sum(t["fill_price"] * t["left"] for t in open_)
    wins = [t for t in done if t["status"] == "closed" and (t.get("pnl") or 0) > 0]
    closed_n = sum(1 for t in done if t["status"] == "closed")
    s = d["settings"]
    td = [t for t in done if t["status"] == "closed" and str(t.get("exit_time", "")).startswith(today)]
    best = max(td, key=lambda t: t.get("pnl") or 0, default=None)
    worst = min(td, key=lambda t: t.get("pnl") or 0, default=None)
    summary = {"closed": len(td), "won": sum(1 for t in td if (t.get("pnl") or 0) > 0),
               "lost": sum(1 for t in td if (t.get("pnl") or 0) < 0),
               "parts": sum(len(exits(t)) for t in open_),
               "costs": round(sum(p["costs"]["total"] for t in ended for p in exits(t)), 2), "pnl": round(real_today, 2),
               "best": {"symbol": best["symbol"], "pnl": best.get("pnl")} if best else None,
               "worst": {"symbol": worst["symbol"], "pnl": worst.get("pnl")} if worst and worst is not best else None}
    return {"open": open_, "pending": pending, "history": done[:200], "today": summary,
            "totals": {"unrealized": round(unreal, 2), "realized": round(real, 2), "realized_today": round(real_today, 2),
                       "day": round(sum(day_part(t) for t in open_) + sum(day_part(t) for t in td), 2), "invested": round(used, 2), "capital": s["capital"],
                       "free": round(s["capital"] + real - used, 2), "closed": closed_n,
                       "win_rate": round(100 * len(wins) / closed_n) if closed_n else None, "costs": round(costs, 2)},
            "costs_as_of": COST.rates().get("as_of"),
            "settings": settings(), "feed": feed_info(), "market": M.market_status(), "time": _now()}


INDEX_NAMES = {"NIFTY": "Nifty 50 index", "SENSEX": "BSE Sensex index", "BANKNIFTY": "Nifty Bank index", "FINNIFTY": "Nifty Financial Services index",
               "MIDCPNIFTY": "Nifty Midcap Select index"}
_LISTED = {"day": None, "names": {}}


def _all_shares():
    """{symbol: name} of every NSE share in the newest daily file here (ps/nse2000.py); empty without one."""
    try:
        from . import bhavcopy as BH
        from . import nse2000 as N
        day = (N.have() or [None])[-1]
        if day != _LISTED["day"]:
            d = N._read_day(day) if day else None
            _LISTED.update(day=day, names={} if d is None else {str(s): str(n) for s, n, e, i in zip(d["sym"], d["name"], d["series"], d["isin"])
                                                                if e in BH.SHARES and not str(i).startswith("INF")})
        return _LISTED["names"]
    except Exception:
        return {}


def search(q, limit=20, index=False):
    """Stocks whose symbol or name contains `q`, symbol matches first, and among them the most traded kind (F&O) first. `index`:
    also Nifty, Sensex and the like (for a chart; they cannot be traded). Any well-formed symbol can be traded even when it is
    not in the lists, if a price is found for it."""
    q = " ".join(str(q or "").upper().split())
    if not q:
        return {"results": []}
    try:
        from sx import universe as U
        names = {k: (v or {}).get("name", "") for k, v in (U.U.get("list") or {}).items()}
    except Exception:
        names = {}
    listed = _all_shares()
    names = {**listed, **{k: v for k, v in names.items() if v or k not in listed}}
    syms, fno = set(names), set()
    try:
        u = D.universe()
        fno = set(u["fno"])
        syms |= set(u["cash"]) | fno
    except Exception:
        pass
    try:
        syms |= {p.stem for p in (D.B.ROOT / "1d").glob("*.pkl") if p.stem not in D.B.INDICES}
    except Exception:
        pass
    if index:
        syms |= set(INDEX_NAMES)
        names = {**names, **INDEX_NAMES}

    tight = q.replace(" ", "")                                 # a symbol has no spaces: "M & M", "tata motors"

    def place(s):
        """How well a stock fits: its symbol, the start of its symbol, the start of a word of its name, anywhere."""
        n = (names.get(s) or "").upper()
        fit = 0 if s == tight else 1 if s.startswith(tight) else 2 if (" " + n).find(" " + q) >= 0 else 3 if tight in s else 4 if q in n else None
        return None if fit is None else (fit, s not in fno and s not in INDEX_NAMES, s)
    picked = [p[2] for p in sorted(p for p in map(place, syms) if p)[:limit]]
    out = []
    for s in picked:
        qq = broker_quote(s)
        if qq:                                                 # a closed day: the last session's change, never 0%
            from lab import prices as AN
            qq = {**qq, "prev": AN.day_base(s, qq["ltp"], qq.get("prev"))}
        qq = qq or _QUOTES.get(s) or _last_close(s)
        out.append({"symbol": s, "name": names.get(s, ""), **({"quote": _public_quote(qq)} if qq else {})})
    if q not in syms and SYMBOL.match(q):
        out.append({"symbol": q, "name": "Not in the stock lists; a price is looked up when you pick it", "unlisted": True})
    return {"results": out}
