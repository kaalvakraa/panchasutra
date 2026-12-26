"""Intraday notifications (v0.3 part 5): after a scheduled intraday scan, the hits that are new today become one
Windows toast for that scan (the app shows it; see flutter_app/lib/alerts.dart), and today's list behind the bell.

New means the first time today this stock appears for this filter (the user's own screeners included): a stock that
stays in a filter scan after scan does not pop up again. Kept in SQLite (table alerts), cleared on the next trading
day. Nothing is sent while intraday scanning is off, while muted for today, or when the setting is off.
"""
import time

from sm import market as M

from . import events as EV
from . import scanner as SC
from . import store as S

SCHEMA = """CREATE TABLE IF NOT EXISTS alerts (day TEXT, t REAL, scan_id INTEGER, filter_id INTEGER, symbol TEXT, bias TEXT,
  title TEXT, line TEXT, info_only INTEGER, UNIQUE(day, filter_id, symbol))"""
# notify_filters: the filters to be told about; [] is all of them (what every install starts with), [0] none (no filter has number 0)
DEFAULTS = {"notify_on": True, "notify_filters": [], "notify_side": "both", "notify_min_families": 0, "notify_sound": True,
            "notify_skip_suspect": True, "notify_mute_day": None}


def settings():
    st = SC.settings()
    return {k: st.get(k, v) for k, v in DEFAULTS.items()}


def _rupees(x):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    s = f"{x:,.2f}"                                   # Indian grouping: 1,23,456.78
    whole, frac = s.split(".")
    digits = whole.replace(",", "")
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        head = ",".join([head[max(0, i - 2):i] for i in range(len(head), 0, -2)][::-1])
        whole = head + "," + tail
    return f"₹{whole}.{frac}"


def line(hit, title, entry=None):
    """'▲ RELIANCE · Bullish breakout · buy above ₹2,950.00' (▼ and 'sell below' for a short)."""
    short = str(hit.get("bias") or "").startswith("bear")
    arrow, word = ("▼", "sell below") if short else ("▲", "buy above")
    px = _rupees(entry) if entry is not None else None
    return f"{arrow} {hit['symbol']} · {title}" + (f" · {word} {px}" if px else "")


def group(scan_time, items, limit=4):
    """One toast for one scan: {title: 'Intraday 10:25 · 4 new', lines: up to 4, more: '+3 more' or ''}."""
    n = len(items)
    return {"title": f"Intraday {scan_time} · {n} new", "lines": [i["line"] for i in items[:limit]],
            "more": f"+{n - limit} more" if n > limit else "", "symbols": [i["symbol"] for i in items],
            "info_only": all(i.get("info_only") for i in items) if items else False}


def wanted(hit, st, families=None):
    """Does this hit pass the notification settings (filters, side, families, suspect prices)?"""
    if st["notify_filters"] and hit["filter_id"] not in st["notify_filters"]:
        return False
    short = str(hit.get("bias") or "").startswith("bear")
    if st["notify_side"] == "long" and short or st["notify_side"] == "short" and not short:
        return False
    if st["notify_skip_suspect"] and (hit.get("details") or {}).get("suspect"):
        return False
    if st["notify_min_families"] and int(families or 0) < int(st["notify_min_families"]):
        return False
    return True


def family_counts(hits, filters):
    """{(symbol, short): how many different filter families hit this stock on that side in this scan} (ps/score.py's
    families: filters that describe the same idea count once)."""
    from . import score as SCORE
    fl, out = {f["id"]: f for f in filters}, {}
    for h in hits:
        f = fl.get(h["filter_id"])
        if f is not None:
            out.setdefault((h["symbol"], str(h.get("bias") or "").startswith("bear")), set()).add(SCORE.family(f))
    return {k: len(v) for k, v in out.items()}


def on_scan(scan_id, hits, filters, now=None, plan=None):
    """After a scheduled intraday scan: record today's new hits, and publish one 'new_hits' event for the toast.
    Returns the toast (or None when there is nothing to show, or notifications are off, muted or scanning is off)."""
    now = now or M.now_ist()
    st = settings()
    day = now.date().isoformat()
    if not SC.settings().get("intraday_on", True) or not st["notify_on"] or st["notify_mute_day"] == day:
        return None
    titles = {f["id"]: f.get("title") or f.get("name") for f in filters}
    from . import paper as PAPER
    late = now.hour * 60 + now.minute >= PAPER.cutoff_minutes()            # no paper trade opens any more: still shown, labelled "info only"
    fresh = []
    fams = family_counts(hits, filters) if st["notify_min_families"] else {}
    with S.conn() as c:
        c.execute(SCHEMA)
        c.execute("DELETE FROM alerts WHERE day < ?", (day,))            # cleared on the next trading day
        for h in hits:
            if not wanted(h, st, fams.get((h["symbol"], str(h.get("bias") or "").startswith("bear")))):
                continue
            title = titles.get(h["filter_id"], f"filter #{h['filter_id']}")
            entry = None
            if plan is not None:
                try:
                    p = plan(h["symbol"], h.get("bias"))
                    entry = p.get("entry") if p else None
                except Exception:
                    entry = None
            ln = line(h, title, entry) + (" · info only" if late else "")
            cur = c.execute("INSERT OR IGNORE INTO alerts VALUES (?,?,?,?,?,?,?,?,?)",
                            (day, time.time(), scan_id, h["filter_id"], h["symbol"], h.get("bias"), title, ln, int(late)))
            if cur.rowcount:
                fresh.append({"symbol": h["symbol"], "filter_id": h["filter_id"], "line": ln, "info_only": late})
    if not fresh:
        return None
    toast = {**group(now.strftime("%H:%M"), fresh), "scan_id": scan_id, "sound": bool(st["notify_sound"])}
    EV.publish("new_hits", toast)
    return toast


def today(now=None):
    """Today's alerts, newest first (the bell in the status bar)."""
    day = (now or M.now_ist()).date().isoformat()
    with S.conn() as c:
        c.execute(SCHEMA)
        rows = c.execute("SELECT t, scan_id, filter_id, symbol, bias, title, line, info_only FROM alerts WHERE day = ? ORDER BY t DESC, symbol",
                         (day,)).fetchall()
    gone = {f["id"] for f in SC.removed_filters()}               # a screener you removed since
    return [{"t": r[0], "scan_id": r[1], "filter_id": r[2], "symbol": r[3], "bias": r[4], "title": r[5], "line": r[6], "info_only": bool(r[7])}
            for r in rows if r[2] not in gone]


def mute_today(now=None):
    SC.save_settings({"notify_mute_day": (now or M.now_ist()).date().isoformat()})
    return {"muted": True}
