"""End-of-day prices from NSE's own MCP server (added under Connectors), in place of Yahoo.

We have not seen NSE's tool list from here, so the tool for daily prices is found by its name, description and
inputs (or picked by hand in the app), and the answer is read whether it comes as structured data, JSON text or
CSV. Anything that does not work falls back to Yahoo for that stock, and the reason is kept for the status line.

NSE's bhavcopy prices are not adjusted for splits and bonus issues, so a jump between one day's close and the next
day's open that matches a usual split ratio (2:1, 5:1, 10:1, 1:1 bonus ...) rescales the days before it.

NSE says this data is for information and learning, not for real-time trading or commercial products. We ask for
one stock at a time with a pause between requests, once a day."""
import csv
import datetime as dt
import io
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from lab import bars as B
from sm import market as M

from . import connectors as C

GIVE_UP = 8          # requests that must all fail before NSE counts as down for this refresh
STATE = {"source": None, "tool": None, "ok": 0, "failed": 0, "total": 0, "running": False, "last": None, "error": None}
_LOCK = threading.Lock()

SYM_KEYS = ("symbol", "ticker", "stock", "scrip", "security", "tradingsymbol", "symbol_name", "stock_symbol")
FROM_KEYS = ("from", "start", "from_date", "start_date", "fromdate", "startdate", "date_from", "from_dt")
TO_KEYS = ("to", "end", "to_date", "end_date", "todate", "enddate", "date_to", "to_dt")
COLS = {
    "date": ("date", "timestamp", "trade_date", "tradedate", "traddt", "ch_timestamp", "mtimestamp", "business_date", "bizdt", "day"),
    "open": ("open", "open_price", "opnpric", "ch_opening_price", "openprice", "open_px"),
    "high": ("high", "high_price", "hghpric", "ch_trade_high_price", "highprice", "high_px"),
    "low": ("low", "low_price", "lwpric", "ch_trade_low_price", "lowprice", "low_px"),
    "close": ("close", "close_price", "clspric", "ch_closing_price", "closeprice", "close_px"),
    "volume": ("volume", "total_traded_quantity", "ttltradgvol", "ch_tot_traded_qty", "tottrdqty", "traded_quantity", "qty", "volume_traded"),
}
RATIOS = (1.5, 2, 2.5, 3, 4, 5, 10, 20, 1 / 2, 1 / 5, 1 / 10)


def _norm(k):
    return re.sub(r"[^a-z0-9]", "", str(k).lower())


# ----------------------------------------------------------------------------- which tool
def _score(tool):
    """How much a tool looks like 'daily price history for one stock'. 0 means not at all."""
    name, desc = _norm(tool.get("name")), (tool.get("description") or "").lower()
    inputs = [_norm(i["name"]) for i in tool.get("inputs") or []]
    if not any(i in {_norm(k) for k in SYM_KEYS} for i in inputs):
        return 0
    s = 0
    if "hist" in name or "bhav" in name:
        s += 4
    if "hist" in desc or "ohlc" in desc or "bhavcopy" in desc:
        s += 2
    if any(w in name for w in ("equity", "stock", "price", "eod", "daily")):
        s += 2
    if any(w in name for w in ("index", "indices", "derivative", "option", "future", "fno")):
        s -= 5
    if any(i in {_norm(k) for k in FROM_KEYS} for i in inputs):
        s += 2
    return max(s, 0)


def pick_tool(auto=False):
    """(connector name, tool) for daily prices: only the one chosen in the app ("Use for daily prices"). The NSE
    connector is experimental and untested (its tool names are guessed), so the end-of-day refresh downloads
    daily bars from Yahoo unless the user picks a tool. With `auto`, the best match among tested connectors
    (used only to suggest a tool on the Connectors screen). None when nothing fits."""
    lst = C.listing()
    choice = lst.get("eod_tool")
    if not choice and not auto:
        return None
    best = None
    for c in lst["connectors"]:
        if not c.get("enabled", True) or not (c.get("test") or {}).get("ok"):
            continue
        for t in c["test"].get("tools") or []:
            if choice and choice.get("connector") == c["name"] and choice.get("tool") == t["name"]:
                return c["name"], t
            if choice:
                continue
            sc = _score(t) + (1 if "nseindia" in c["url"] else 0)
            if sc >= 5 and (best is None or sc > best[0]):
                best = (sc, c["name"], t)
    return (best[1], best[2]) if best else None


def _date_format(tool, key):
    d = next((i.get("description") or "" for i in tool.get("inputs") or [] if i["name"] == key), "") + " " + (tool.get("description") or "")
    d = d.upper()
    if "DD-MM-YYYY" in d:
        return "%d-%m-%Y"
    if "DD/MM/YYYY" in d:
        return "%d/%m/%Y"
    if "DD-MMM-YYYY" in d:
        return "%d-%b-%Y"
    return "%Y-%m-%d"


def arguments(tool, sym, start, end):
    args = {}
    for i in tool.get("inputs") or []:
        k, n = i["name"], _norm(i["name"])
        if n in {_norm(x) for x in SYM_KEYS}:
            args[k] = sym
        elif n in {_norm(x) for x in FROM_KEYS}:
            args[k] = start.strftime(_date_format(tool, k))
        elif n in {_norm(x) for x in TO_KEYS}:
            args[k] = end.strftime(_date_format(tool, k))
        elif n == "series":
            args[k] = "EQ"
    return args


# ----------------------------------------------------------------------------- reading the answer
def _records(obj, depth=0):
    """The first list of rows (dicts with a close price) anywhere in a JSON answer."""
    if depth > 6:
        return None
    if isinstance(obj, list) and obj and isinstance(obj[0], dict):
        keys = {_norm(k) for k in obj[0]}
        if keys & {_norm(k) for k in COLS["close"]}:
            return obj
    if isinstance(obj, dict):
        for v in obj.values():
            r = _records(v, depth + 1)
            if r:
                return r
    if isinstance(obj, list):
        for v in obj[:5]:
            r = _records(v, depth + 1)
            if r:
                return r
    return None


def _num(v):
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace(",", "").strip())
    except ValueError:
        return None


def _day(v):
    if isinstance(v, (int, float)) and v > 1e9:
        return pd.Timestamp(v / 1000 if v > 1e11 else v, unit="s", tz="UTC").tz_convert(M.IST).date()
    s = str(v).strip()
    for f in ("%Y-%m-%d", "%d-%m-%Y", "%d-%b-%Y", "%d/%m/%Y", "%Y%m%d", "%d %b %Y"):
        try:
            return dt.datetime.strptime(s[:11].strip(), f).date()
        except ValueError:
            pass
    try:
        return pd.Timestamp(s).date()
    except (ValueError, TypeError):
        return None


def to_frame(result):
    """Daily bars from a tool answer ({"text", "data"}). Index: the day at 09:15 IST, like stored Yahoo bars."""
    rows = _records(result.get("data")) if result.get("data") is not None else None
    text = (result.get("text") or "").strip()
    if rows is None and text:
        try:
            rows = _records(json.loads(text))
        except ValueError:
            m = re.search(r"[\[{].*[\]}]", text, re.S)          # JSON inside a sentence
            if m:
                try:
                    rows = _records(json.loads(m.group(0)))
                except ValueError:
                    rows = None
            if rows is None and "," in text:
                rows = list(csv.DictReader(io.StringIO(text)))
    if not rows:
        return None
    keys = {_norm(k): k for k in rows[0]}
    col = {}
    for want, names in COLS.items():
        k = next((keys[_norm(n)] for n in names if _norm(n) in keys), None)
        if k is None and want != "volume":
            return None
        col[want] = k
    out = []
    for r in rows:
        d = _day(r.get(col["date"]))
        o, h, l, c = (_num(r.get(col[x])) for x in ("open", "high", "low", "close"))
        if d is None or None in (o, h, l, c) or c <= 0:
            continue
        v = _num(r.get(col["volume"])) if col["volume"] else 0
        out.append((pd.Timestamp(d).tz_localize(M.IST) + pd.Timedelta(hours=9, minutes=15), o, h, l, c, v or 0.0))
    if not out:
        return None
    df = pd.DataFrame(out, columns=["t", "open", "high", "low", "close", "volume"]).set_index("t").sort_index()
    return df[~df.index.duplicated(keep="last")]


# ----------------------------------------------------------------------------- splits and saving
def adjust_splits(df, since=None, found=None):
    """Rescale the days before a split or bonus jump. Only jumps of 30% or more that sit within 3.5% of a usual
    ratio count, so a big real move is left alone. `since`: only look for jumps from this day on."""
    df = df.astype(float)
    gap = df["close"].shift(1) / df["open"]
    for i in range(1, len(df)):
        if since is not None and df.index[i] < since:
            continue
        g = gap.iloc[i]
        if not (g >= 1.3 or g <= 1 / 1.3):
            continue
        r = min(RATIOS, key=lambda x: abs(g / x - 1))
        if abs(g / r - 1) > 0.035:
            continue
        before = df.index < df.index[i]
        df.loc[before, ["open", "high", "low", "close"]] /= r
        df.loc[before, "volume"] *= r
        if found is not None:
            found.append((df.index[i], 1 / r))
        gap = df["close"].shift(1) / df["open"]
    return df


def _same_times(old, new):
    """The stored days at the times NSE's rows carry (sources stamp a day differently), for comparing prices."""
    at = {t.date(): t for t in new.index}
    o = old[[d in at for d in old.index.date]]
    return o.set_axis(pd.DatetimeIndex([at[d] for d in o.index.date])) if len(o) else o


def merge(sym, new):
    """Put NSE's days into the stored daily history (same days replaced), fix split jumps, save."""
    p = B.path(sym, "1d")
    p.parent.mkdir(parents=True, exist_ok=True)
    old, new = B.read(p), B.tidy(new, "1d")
    if old is not None and len(old):
        old.index = old.index.tz_localize(M.IST) if old.index.tz is None else old.index.tz_convert(M.IST)
        from . import adjust as ADJ
        new = ADJ.on_scale(sym, _same_times(old, new), new)       # NSE's days are never adjusted: a split already known stays known
        days = set(new.index.date)
        old = old[[d not in days for d in old.index.date]]
        df = pd.concat([old, new]).sort_index()
    else:
        df = new
    since = new.index[0] - pd.Timedelta(days=1)
    found = []
    df = adjust_splits(df, since=since, found=found)
    with _LOCK:
        B.write(df, p)
    if found:
        from . import adjust as ADJ
        for ex, factor in found:
            row = ADJ.record(sym, ex, factor, "nse 1d jump", ["1d"])
            done = [x for x in ("60m", "5m") if x not in row["timeframes"] and ADJ.rescale(sym, x, ex, factor)]
            ADJ.record(sym, ex, factor, "nse 1d jump", done)
        ADJ.align(sym)
    return df


# ----------------------------------------------------------------------------- the daily refresh
def available():
    return pick_tool() is not None


def refresh(symbols, days=40, workers=2, pause=0.4, log=print, today=None):
    """Daily bars for the last `days` days from NSE, one request per stock. Returns the symbols that failed
    (the caller fetches those from Yahoo)."""
    pt = pick_tool()
    if not pt:
        STATE.update(source=None, error="No NSE connector with a daily-price tool. Add and test one under Connectors.")
        return list(symbols)
    name, tool = pt
    STATE.update(source=name, tool=tool["name"], ok=0, failed=0, total=len(symbols), running=True, error=None)
    end = today or M.now_ist().date()
    start = end - dt.timedelta(days=days)
    failed, errors = [], []
    local = threading.local()
    lock = threading.Lock()

    def one(sym):
        with lock:
            # NSE down: once the first GIVE_UP requests have all failed, the rest go straight to Yahoo instead of
            # each waiting for its own timeout
            down = STATE["ok"] == 0 and STATE["failed"] >= GIVE_UP
        if down:
            with lock:
                failed.append(sym)
                STATE["failed"] += 1
            return
        try:
            if getattr(local, "client", None) is None:
                local.client = C.client(name)
            r = local.client.call(tool["name"], arguments(tool, sym, start, end))
            df = None if r["is_error"] else to_frame(r)
            if df is None or not len(df):
                raise ValueError(f"no daily prices in the answer for {sym}: {(r.get('text') or '')[:120]}")
            merge(sym, df)
            with lock:
                STATE["ok"] += 1
        except Exception as e:                 # any failure, even an odd answer, sends this stock to Yahoo
            local.client = None
            with lock:
                failed.append(sym)
                errors.append(str(e) or type(e).__name__)
                STATE["failed"] += 1
        time.sleep(pause)

    try:
        with ThreadPoolExecutor(workers) as ex:
            list(ex.map(one, symbols))
    finally:
        STATE.update(running=False, last=time.time())
    from . import heal as HEAL
    if STATE["ok"] == 0 and failed:
        HEAL.source_state("nse", "down", f"NSE's connector did not answer ({(errors[0] if errors else 'no answer')[:120]})")
    elif STATE["ok"]:
        HEAL.source_state("nse", "ok")
    if errors:
        STATE["error"] = f"{len(failed)} of {len(symbols)} stocks came from Yahoo instead. First problem: {errors[0][:200]}"
        log(f"nse: {STATE['error']}")
    log(f"nse: daily bars for {STATE['ok']} stocks from {name}/{tool['name']}")
    return failed
