"""Paper trading: pretend trades at real prices. Nothing here ever sends an order to a broker.

A trade starts as an order: buy or sell a quantity at the market price (it fills at once) or at a price (it waits
until the price gets there). It can carry a stop and a target; when the price reaches either, the trade closes by
itself. Intraday trades close at 15:20 IST; delivery trades stay open until you close them.

Prices come from your broker's feed when one is connected (streamed or polled, see lab.prices), otherwise from
Yahoo's delayed quote, refreshed every 15 seconds for the stocks you hold or look at. A loop checks every second.

How fills are worked out (so the results are not better than a real account would get):
- Between two checks the price may have moved further than the two samples show. Each check looks at the range
  the price covered since the last one: the two samples plus any new day high or low the feed reports. A stop or
  target touched inside that range counts as hit.
- When the stop and the target were both touched in one range, the stop is taken as hit first.
- A stop exits at the stop price (less slippage); a target exits at the target price.
- At the first check of a day, a trade whose stop or target the opening price jumped past exits at the open.
  A waiting order the open jumped past fills at the open.
- Intraday trades belong to one session. One that is still open after it (the app was closed or the PC asleep at 15:20)
  is closed at that session's 15:20 price, and a waiting intraday order lapses at the cutoff (15:15 by default).
- Charges (ps/costs.json) and slippage (ps/costs.py) are taken off every closed trade; open trades show the
  estimate if closed now. Both can be switched off in the paper trading settings.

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
            "max_position_pct": 20.0, "capital_set": False}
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
            if not trades and not sets:
                old = _migrate_json()
                if old:
                    d["trades"] = old["trades"]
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


def _save():
    """Write what changed (trades, settings, the journal's new lines) in one transaction."""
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
        c.execute("BEGIN IMMEDIATE")
        try:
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
            _STATE["doc"] = None                      # what is on disk is what happened: read it again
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
                  "costs", "pnl", "slippage_pct", "note")


def export_csv():
    """Every paper trade in a CSV file in data/ps/exports. Returns its path."""
    d = _doc()
    EXPORTS.mkdir(parents=True, exist_ok=True)
    dest = EXPORTS / f"paper-trades-{M.now_ist().strftime('%Y%m%d-%H%M%S')}.csv"
    with _LOCK:
        rows = [dict(t) for t in d["trades"]]
    with open(dest, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(EXPORT_COLUMNS)
        for t in rows:
            c = t.get("costs")
            w.writerow([_cell(c.get("total") if isinstance(c, dict) else c) if k == "costs" else _cell(t.get(k)) for k in EXPORT_COLUMNS])
    return dest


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
            s["trail"] = body["trail"]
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
        _event(None, "settings", **{k: body[k] for k in ("capital", "risk_pct", "costs", "slippage", "trail", "intraday_cutoff", "max_position_pct")
                                    if k in body})
        _save()
        return dict(s)


def reset():
    with _LOCK:
        d = _doc()
        n = len(d["trades"])
        s = d["settings"]
        _STATE["doc"] = _blank()
        _STATE["doc"]["settings"] = s
        _STATE["doc"]["next_id"] = d["next_id"]           # numbers are never reused, so the journal stays readable
        _MARK.clear()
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


def place(body):
    """A new paper order. body: symbol, side (buy or sell), qty, price (empty for market), stop, target,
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
    if product == "intraday" and M.market_status() == "open":
        now = M.now_ist()
        cut = cutoff_minutes()
        if now.hour * 60 + now.minute >= cut:
            raise ValueError(f"No new intraday paper trades after {cut // 60:02d}:{cut % 60:02d}: intraday trades close at 15:20, "
                             "too soon to judge. Place a delivery trade, or wait for tomorrow.")
    trail = body.get("trail", settings().get("trail") != "off")
    if not isinstance(trail, bool):
        raise ValueError("trail must be true or false.")
    atr = _atr_for(sym, product) if trail else None
    source = "suggested" if body.get("source") == "suggested" else "manual"
    origin = str(body.get("origin") or "")[:80]
    slip, basis = _slippage_for(sym)
    with _LOCK:
        d = _doc()
        t = {"id": d["next_id"], "symbol": sym, "side": side, "qty": qty, "product": product, "price": price, "stop": stop,
             "target": target, "source": source, "origin": origin, "created": _iso(), "status": "pending",
             "dir": None if price is None else ("up" if price > q["ltp"] else "down"),
             "slippage_pct": slip, "slippage_basis": basis, "trail": trail, "atr": atr}
        d["next_id"] += 1
        d["trades"].append(t)
        _event(t, "order", symbol=sym, side=side, qty=qty, product=product, price=price, stop=stop, target=target,
               trail=trail, source=source, origin=origin, quote=round(q["ltp"], 2), quote_src=q.get("src"))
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
    """The trade's first risk, once it is filled: what the smart trailing stop measures from (lab/trail.py)."""
    px, buy = t["fill_price"], t["side"] == "buy"
    stop = t.get("stop")
    if stop is not None and ((buy and stop < px) or (not buy and stop > px)):
        risk = abs(px - stop)
    else:
        risk = 1.5 * t["atr"] if t.get("atr") else px * 0.015
    t["trail_from"] = {"entry": px, "risk": round(risk, 4), "best": px, "atr": t.get("atr") or round(risk / 1.5, 4), "first_stop": stop}


def _trail(t, lo, hi, px=None):
    """Move the stop after a check in which the price covered lo to hi and stood at px. Returns True when the stop moved."""
    if not t.get("trail"):
        return False
    if not t.get("trail_from"):
        _start_trail(t)
    f = t["trail_from"]
    buy = t["side"] == "buy"
    f["best"] = max(f["best"], hi) if buy else min(f["best"], lo)
    sgn = 1 if buy else -1
    cost = 2 * float(t.get("slippage_pct") or 0) / 100 + _charges(t, f["entry"])["total"] / max(f["entry"] * t["qty"], 1e-9)
    new = TRAIL.move(sgn, f["entry"], f["risk"], t.get("stop"), f["best"], f["atr"], cost)
    if new is None:
        return False
    from .plan import tick
    step = tick(new)
    new = round(round(new / step) * step, 2)
    old = t.get("stop")
    # moved in steps of a tenth of an ATR, so the journal stays readable
    if old is not None and sgn * (new - old) < max(0.05, 0.1 * f["atr"]):
        return False
    t["stop"], f["moved"] = new, True
    f["past"] = px is not None and sgn * (px - new) <= 0       # the price ran up and came back since the last check
    _event(t, "trailed", stop=new, was=old, best=round(f["best"], 2))
    return True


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
    wrong = _wrong_side(t["side"], px, t.get("stop"), t.get("target"))
    if wrong and kind != "limit":
        # the order was checked against an older price, and the market has moved past its stop or target since
        t.update(status="cancelled", exit_time=_iso(), note=f"Not filled: at {px:,.2f} the {wrong} was already passed.")
        t.pop("wait", None)
        _MARK.pop(t["id"], None)
        _event(t, "cancelled", by=f"{wrong} already passed", price=round(px, 2))
        return
    t.update(status="open", fill_price=round(px, 2), fill_time=_iso(), fill_src=q.get("src"), fill_kind=kind)
    t.pop("wait", None)
    if t.get("trail"):
        _start_trail(t)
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


def preview_charges(side, product, qty, entry, stop=None, target=None):
    """What the trade would cost in charges before it fills: the round trip if it ends at the target and if it ends
    at the stop, with the P&L after charges for each (slippage is added at the fill and is not in these figures)."""
    out = {"costs_on": bool(settings().get("costs", True))}
    for name, px in (("target", target), ("stop", stop)):
        if px is None or not qty or not entry:
            continue
        t = {"side": side, "qty": int(qty), "fill_price": float(entry), "product": product}
        ch = _charges(t, float(px))
        gross = (float(px) - float(entry)) * int(qty) * (1 if side == "buy" else -1)
        out[name] = {"charges": ch, "gross": round(gross, 2), "net": round(gross - ch.get("total", 0.0), 2)}
    return out


def _legs(t, exit_px):
    """Buy and sell values of a round trip."""
    if t["side"] == "buy":
        return t["qty"] * t["fill_price"], t["qty"] * exit_px
    return t["qty"] * exit_px, t["qty"] * t["fill_price"]


def _charges(t, exit_px):
    if not settings().get("costs", True):
        return {"total": 0.0}
    b, s_ = _legs(t, exit_px)
    return COST.charges(t["product"], b, s_)


def _close(t, px, why, src=None, slip=True, note=None):
    """Close at `px`. slip: a market-style exit (a stop, your own close, the 15:20 square-off) gets slippage;
    a target exit does not."""
    if slip and t.get("slippage_pct"):
        px = COST.worse(px, t["slippage_pct"], buying=t["side"] == "sell")
    px = round(px, 2)
    sgn = 1 if t["side"] == "buy" else -1
    gross = round(sgn * (px - t["fill_price"]) * t["qty"], 2)
    ch = _charges(t, px)
    t.update(status="closed", exit_price=px, exit_time=_iso(), exit_reason=why, exit_src=src,
             gross_pnl=gross, costs=ch, pnl=round(gross - ch["total"], 2))
    if note:
        t["note"] = note
    _MARK.pop(t["id"], None)
    _event(t, "closed", price=px, reason=why, src=src, gross_pnl=gross, costs=ch["total"], pnl=t["pnl"])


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
        q = quote(t["symbol"], fetch=True)
        if not q:
            raise ValueError(f"No price for {t['symbol']} right now; try again in a moment.")
        _close(t, q["ltp"], "closed by you", q["src"])
        _save()
        return trade_view(t)


def modify(body):
    """Change a trade's stop or target (or a waiting order's price). Everything is checked first; a change that is
    refused leaves the trade as it was. An open trade's stop may move past its entry to lock in a profit, as long as
    the price has not passed it."""
    tid = _id(body)
    with _LOCK:
        t = _find(tid)
        if t["status"] not in ("open", "pending"):
            raise ValueError("That trade is finished.")
        new = {}
        for k in ("stop", "target", "price"):
            if k not in body:
                continue
            if k == "price" and t["status"] != "pending":
                raise ValueError("The entry price of an open trade cannot change.")
            v = body[k]
            v = None if v in (None, "", 0, "0") else _num(v, k)
            if k == "price" and v is None:
                raise ValueError("A waiting order needs a price.")
            if v is not None and v <= 0:
                raise ValueError(f"The {k} must be above zero.")
            if v != t.get(k):                        # the edit box always sends both levels: only a changed one is checked
                new[k] = v
        if not new:
            if isinstance(body.get("trail"), bool) and body["trail"] != bool(t.get("trail")):
                t["trail"] = body["trail"]
                if t["trail"] and not t.get("atr"):
                    t["atr"] = _atr_for(t["symbol"], t["product"])
                _event(t, "changed", trail=t["trail"])
                _save()
            return trade_view(t)
        at = {**{k: t.get(k) for k in ("stop", "target", "price")}, **new}
        q = quote(t["symbol"]) or {}
        is_open = t["status"] == "open"
        ref = (q.get("ltp") if fresh(q) else None) or t.get("fill_price") if is_open else at["price"] or q.get("ltp")
        word = "price now" if is_open else "entry"
        wrong = _wrong_side(t["side"], ref, at["stop"] if "stop" in new or "price" in new else None,
                            at["target"] if "target" in new or "price" in new else None) if ref else None
        if wrong == "stop":
            raise ValueError(f"The stop must be below the {word} for a buy, and above it for a sell.")
        if wrong == "target":
            raise ValueError(f"The target must be above the {word} for a buy, and below it for a sell.")
        t.update(new)
        if isinstance(body.get("trail"), bool):
            t["trail"] = body["trail"]
        if is_open and "stop" in new and t.get("trail_from"):
            t["trail_from"].update(moved=False, past=False)         # your own stop from here, until the trail moves it on
        if "price" in new and q.get("ltp"):           # which way the price must now go to reach the order
            t["dir"] = "up" if new["price"] > q["ltp"] else "down"
        _event(t, "changed", **new)
        _save()
        return trade_view(t)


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


def _early(at):
    """A moment before that day's market opened (09:15 IST)."""
    return at is not None and int(float(at) + 19800) % 86400 < 9 * 3600 + 15 * 60


def _range(t, q, today):
    """The prices covered since this trade's last check: (low, high, opening price if this is the day's first look)."""
    px = q["ltp"]
    fresh = _qday(q) == today
    hi_q, lo_q, open_q = (q.get("high"), q.get("low"), q.get("open")) if fresh else (None, None, None)
    m = _MARK.get(t["id"])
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
    _LATE.pop(t["id"], None)
    t.pop("wait", None)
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
    for k in ("fill_price", "stop", "target", "price", "atr"):
        if t.get(k):
            v = t[k] * f
            t[k] = round(v, 4) if k == "atr" else round(round(v / tick(v)) * tick(v), 2) if k != "fill_price" else round(v, 4)
    for k in ("entry", "risk", "best", "atr", "first_stop"):
        if (t.get("trail_from") or {}).get(k):
            t["trail_from"][k] = round(t["trail_from"][k] * f, 4)
    was, t["qty"] = t["qty"], max(1, int(t["qty"] / f + 1e-6))
    t["note"] = f"Split or bonus: {was} shares became {t['qty']}, and the prices of this trade were changed to match."
    _event(t, "split", factor=round(f, 6), qty=t["qty"], was=was)
    return True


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
                    # the last live or polled price; without one, the last fresh price this trade was checked at.
                    # A check that came round more than 5 s after 15:20 takes the 15:20 price from today's live bars.
                    q = None
                    if (now_ist.hour * 60 + now_ist.minute) * 60 + now_ist.second > (SQUARE_OFF[0] * 60 + SQUARE_OFF[1]) * 60 + 5:
                        found = _square_off_live(t["symbol"], now_ist)
                        q = {"ltp": found[0], "src": found[1]} if found else None
                    q = q or fresh_quote(t["symbol"])
                    m = _MARK.get(t["id"])
                    if q is None and m and m["day"] == today and _now() - m.get("at", 0) <= 300:
                        q = {"ltp": m["ltp"], "src": "last live price seen"}
                    if q is None:              # no price of 15:20 (the PC slept, the feed is down): that day's candles will tell
                        continue
                    _close(t, q["ltp"], "intraday square-off at 15:20", q.get("src"))
                changed = True
                continue
            if not is_open:
                continue
            q = fresh_quote(t["symbol"])
            if not q:                          # delayed or last-close prices never fill, stop or hit a target
                if t["status"] == "pending" and t.get("wait") != WAIT_LIVE:
                    t["wait"] = WAIT_LIVE
                    changed = True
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
            m = _MARK.get(t["id"])
            if m is None or m["day"] != today:          # the first look of a day: was there a split or bonus overnight?
                s = _new_scale(t, q, today)
                if s is None:
                    continue                            # it looks like one; the broker's previous close will tell
                changed = s or changed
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
            buy = t["side"] == "buy"
            stop, target = t.get("stop"), t.get("target")
            if gap is not None and stop is not None and ((buy and gap <= stop) or (not buy and gap >= stop)):
                _close(t, gap, "stop hit at the open (the price opened past the stop)", q["src"])
                changed = True
                continue
            if gap is not None and target is not None and ((buy and gap >= target) or (not buy and gap <= target)):
                _close(t, gap, "target hit at the open (the price opened past the target)", q["src"], slip=False)
                changed = True
                continue
            stop_hit = stop is not None and ((buy and lo <= stop) or (not buy and hi >= stop))
            target_hit = target is not None and ((buy and hi >= target) or (not buy and lo <= target))
            trailed = (t.get("trail_from") or {}).get("moved")
            if stop_hit:
                if (t.get("trail_from") or {}).get("past"):       # the stop was never in the market at that price
                    stop = min(stop, q["ltp"]) if buy else max(stop, q["ltp"])
                _close(t, stop, "trailing stop hit" if trailed else "stop hit", q["src"],
                       note="The stop and the target were both touched between two checks; the stop is taken as first." if target_hit else None)
                changed = True
            elif target_hit:
                _close(t, target, "target hit", q["src"], slip=False)
                changed = True
            else:
                _MARK[t["id"]] = _mark_of(q, today)
                changed = _trail(t, lo, hi, q["ltp"]) or changed           # for the next check, never for this one
                hm = now_ist.strftime("%H:%M")
                if t["product"] == "delivery" and hm >= "15:20" and (t.get("seen") or ["", 0, ""])[::2] != [today, hm]:
                    t["seen"], changed = [today, q["ltp"], hm], True      # near the close, for the morning after (_new_scale)
        if changed:
            _save()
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
def trade_view(t, q=None):
    v = dict(t)
    if t["status"] in ("open", "pending"):
        q = q or quote(t["symbol"])
        if q:
            v["ltp"] = round(q["ltp"], 2)
            v["src"] = q["src"]
            v["price_time"] = q["t"]
            if t["status"] == "open" and t.get("trail") and t.get("trail_from"):
                f = t["trail_from"]
                v["trail_note"] = TRAIL.note(1 if t["side"] == "buy" else -1, f["entry"], f["risk"], t.get("stop"), f["best"])
            if t["status"] == "open":
                sgn = 1 if t["side"] == "buy" else -1
                gross = sgn * (q["ltp"] - t["fill_price"]) * t["qty"]
                exit_px = COST.worse(q["ltp"], t.get("slippage_pct") or 0, buying=t["side"] == "sell")
                est = sgn * (exit_px - t["fill_price"]) * t["qty"] - _charges(t, exit_px)["total"]
                v["gross_pnl"] = round(gross, 2)
                v["pnl"] = round(est, 2)                   # what you would keep if you closed now
                v["costs_est"] = round(gross - est, 2)     # charges and slippage of closing now
                v["pnl_pct"] = round(100 * sgn * (q["ltp"] - t["fill_price"]) / t["fill_price"], 2) if t["fill_price"] else None
            else:
                v["away_pct"] = round(100 * (t["price"] - q["ltp"]) / q["ltp"], 2) if q["ltp"] and t.get("price") else None
    elif t["status"] == "closed" and t.get("fill_price"):
        sgn = 1 if t["side"] == "buy" else -1
        v["pnl_pct"] = round(100 * sgn * (t["exit_price"] - t["fill_price"]) / t["fill_price"], 2)
    if isinstance(v.get("costs"), dict):
        v["costs_detail"] = v["costs"]
        v["costs"] = v["costs"].get("total", 0.0)
    return v


def free_capital():
    """Pretend money not in open trades: the capital, plus what closed trades made or lost."""
    with _LOCK:
        d = _doc()
        used = sum(t["fill_price"] * t["qty"] for t in d["trades"] if t["status"] == "open")
        made = sum(t.get("pnl") or 0 for t in d["trades"] if t["status"] == "closed")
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
    real = sum(t.get("pnl") or 0 for t in done if t["status"] == "closed")
    costs = sum(t.get("costs") or 0 for t in done if t["status"] == "closed")
    def day_part(t):
        """What today added to a trade: from its fill when that was today, else from yesterday's close."""
        if str(t.get("fill_time") or "").startswith(today):
            return t.get("pnl") or 0
        q = quote(t["symbol"]) or {}
        px = t.get("exit_price") if t["status"] == "closed" else t.get("ltp")
        prev = q.get("prev")
        if not prev:
            d_ = D._load(t["symbol"], "1d")
            prev = M.prev_close(_now(), d_)
        if not px or not prev:
            return 0
        if t["status"] != "closed" and _qday(q) != today:
            return 0                                       # no price from today (a weekend, before the open)
        return (px - prev) * t["qty"] * (1 if t["side"] == "buy" else -1)
    real_today = sum(t.get("pnl") or 0 for t in done if t["status"] == "closed" and str(t.get("exit_time", "")).startswith(today))
    used = sum(t["fill_price"] * t["qty"] for t in open_)
    wins = [t for t in done if t["status"] == "closed" and (t.get("pnl") or 0) > 0]
    closed_n = sum(1 for t in done if t["status"] == "closed")
    s = d["settings"]
    td = [t for t in done if t["status"] == "closed" and str(t.get("exit_time", "")).startswith(today)]
    best = max(td, key=lambda t: t.get("pnl") or 0, default=None)
    worst = min(td, key=lambda t: t.get("pnl") or 0, default=None)
    summary = {"closed": len(td), "won": sum(1 for t in td if (t.get("pnl") or 0) > 0),
               "lost": sum(1 for t in td if (t.get("pnl") or 0) < 0),
               "costs": round(sum(t.get("costs") or 0 for t in td), 2), "pnl": round(real_today, 2),
               "best": {"symbol": best["symbol"], "pnl": best.get("pnl")} if best else None,
               "worst": {"symbol": worst["symbol"], "pnl": worst.get("pnl")} if worst and worst is not best else None}
    return {"open": open_, "pending": pending, "history": done[:200], "today": summary,
            "totals": {"unrealized": round(unreal, 2), "realized": round(real, 2), "realized_today": round(real_today, 2),
                       "day": round(sum(day_part(t) for t in open_) + sum(day_part(t) for t in td), 2), "invested": round(used, 2), "capital": s["capital"],
                       "free": round(s["capital"] + real - used, 2), "closed": closed_n,
                       "win_rate": round(100 * len(wins) / closed_n) if closed_n else None, "costs": round(costs, 2)},
            "costs_as_of": COST.rates().get("as_of"),
            "settings": settings(), "feed": feed_info(), "market": M.market_status(), "time": _now()}


def search(q, limit=20):
    """Stocks whose symbol or name contains `q`, symbol matches first. Any well-formed symbol can be traded even
    when it is not in the lists, if a price is found for it."""
    q = str(q or "").strip().upper()
    if not q:
        return {"results": []}
    try:
        from sx import universe as U
        names = {k: (v or {}).get("name", "") for k, v in (U.U.get("list") or {}).items()}
    except Exception:
        names = {}
    syms = set(names)
    try:
        u = D.universe()
        syms |= set(u["cash"]) | set(u["fno"])
    except Exception:
        pass
    try:
        syms |= {p.stem for p in (D.B.ROOT / "1d").glob("*.pkl") if p.stem not in D.B.INDICES}
    except Exception:
        pass
    starts = sorted(s for s in syms if s.startswith(q))
    inside = sorted(s for s in syms if q in s and not s.startswith(q))
    by_name = sorted(s for s in syms if s not in starts and s not in inside and q in (names.get(s) or "").upper())
    picked = (starts + inside + by_name)[:limit]
    out = []
    for s in picked:
        qq = broker_quote(s) or _QUOTES.get(s) or _last_close(s)
        out.append({"symbol": s, "name": names.get(s, ""), **({"quote": _public_quote(qq)} if qq else {})})
    if q not in syms and SYMBOL.match(q):
        out.append({"symbol": q, "name": "Not in the stock lists; a price is looked up when you pick it", "unlisted": True})
    return {"results": out}
