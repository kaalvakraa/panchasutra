"""Your own calls: the levels you typed for a stock, one for the end of day and one for intraday.

A call holds the side (buy or sell), the entry, the stop loss, 1 to 10 targets, the trailing stop, what the stop does after
target 1, a quantity (or none: then it follows your risk setting) and your note. It is a plan on paper: saving one never
opens a trade. The rules for targets and trails are the shared ones (ps/levels.py).

Kept in calls.json. Until version 0.4 a stock had one plan with one target, in notes.json: those are read once and become
end-of-day calls. The old file is left as it was.

A call that breaks a rule is refused, and the answer names the box. Only the stock window, which saves as you type, may
keep a half-finished one: it is a draft, marked with what is missing, and drafts never go into the PDF.

The PDF of all calls: the pages are drawn by web/callpdf.js (one drawing code for one stock and for all) and come here one
at a time; they go straight to a file, so twenty calls need no more memory than one."""
import json
import re
import secrets
import shutil
import threading
import time

from sm import market as M

from . import costs as COSTS
from . import data as D
from . import files
from . import levels as L
from . import notes as NOTES
from . import paper as PAPER
from . import plan as PLAN

KINDS = ("eod", "intraday")
MAX_ROWS = 100
MAX_PRICE = 10_000_000
JOB_AGE = 30 * 60.0                  # a PDF nobody finished is thrown away after this many seconds
MAX_PDF_PAGES = 400
AFTER_WORDS = {"leave": "After target 1 the stop stays where it is",
               "entry": "After target 1 the stop moves to the entry plus charges (when target 1 is at least 1R away)",
               "step": "After each target the stop moves to the target before it (after target 1: to the entry plus charges)"}
_LOCK = threading.RLock()
JOBS = {}


class CallError(ValueError):
    """What is wrong with a call, and the box it is in: side, entry, stop, target1 to target10, targets, trail, qty, note."""

    def __init__(self, text, box):
        super().__init__(text)
        self.box = box


# ------------------------------------------------------------------------------------------------ the file
def _file():
    return NOTES.FILE.with_name("calls.json")


def _key(sym, kind):
    return f"{sym}|{kind}"


def _load():
    d = files.load(_file(), None)
    if isinstance(d, dict) and isinstance(d.get("calls"), dict):
        return {k: v for k, v in d["calls"].items() if isinstance(v, dict) and v.get("symbol") and v.get("kind") in KINDS}
    return _from_notes()


def _write(calls):
    files.write(_file(), json.dumps({"version": 1, "calls": calls}, indent=1, ensure_ascii=False))


def _from_notes():
    """The plans of notes.json as end-of-day calls. One that breaks today's rules stays as a draft, nothing is dropped."""
    old = files.load(NOTES.FILE, {})
    out = {}
    for sym, n in (old.items() if isinstance(old, dict) else ()):
        if not isinstance(n, dict) or not NOTES.SYMBOL.match(str(sym)):
            continue
        raw = {"symbol": sym, "kind": "eod", "side": n.get("side"), "entry": n.get("buy"), "stop": n.get("stop"),
               "targets": [{"price": n["target"]}] if n.get("target") else [], "after_t1": "leave", "note": n.get("text") or ""}
        out[_key(sym, "eod")] = {**_draft(raw), "created": n.get("updated"), "updated": n.get("updated"), "saved_price": None}
    return out


# ------------------------------------------------------------------------------------------------ checking what was typed
def _plain(v):
    """A typed number: "₹1,235.50" is a price too."""
    return re.sub(r"[₹,\s]", "", v) if isinstance(v, str) else v


def _empty(v):
    return v is None or (isinstance(v, str) and not _plain(v))


def _side(v):
    s = {"long": "buy", "short": "sell"}.get(str(v or "buy").lower(), str(v or "buy").lower())
    if s not in ("buy", "sell"):
        raise CallError("Side must be buy or sell.", "side")
    return s


def _kind(v):
    k = v or "eod"
    if k not in KINDS:
        raise ValueError("kind must be eod or intraday")
    return k


def _price(v, what, box):
    if _empty(v):
        raise CallError(f"Give the {what}.", box)
    try:
        x = L._num(_plain(v), f"The {what}")
    except ValueError as e:
        raise CallError(str(e), box) from None
    if x >= MAX_PRICE:
        raise CallError(f"The {what} is too large.", box)
    x = round(x, 2)
    if not x:
        raise CallError(f"The {what} must be more than 0.", box)
    return x


def _rows(raw):
    """The targets as typed, without the empty boxes at the end: [{"price", "percent"}]."""
    if raw is not None and not isinstance(raw, list):
        raise CallError("Send the targets as a list.", "targets")
    out = [{"price": _plain(t.get("price")), "percent": _plain(t.get("percent"))} if isinstance(t, dict) else {"price": _plain(t), "percent": None}
           for t in raw or []]
    while out and _empty(out[-1]["price"]) and _empty(out[-1]["percent"]):
        out.pop()
    return out


def _note(v):
    text = str(v or "")
    if len(text) > NOTES.MAX_TEXT:
        raise CallError(f"Notes can be up to {NOTES.MAX_TEXT} characters.", "note")
    return text


def check(body):
    """A complete call, clean, from what was typed. Raises CallError with the box that is wrong."""
    sym, kind, side = NOTES._clean_symbol(body.get("symbol")), _kind(body.get("kind")), _side(body.get("side"))
    sgn = 1 if side == "buy" else -1
    entry = _price(body.get("entry"), "buy price" if side == "buy" else "sell price", "entry")
    stop = _price(body.get("stop"), "stop loss", "stop")
    try:
        L.stop_ok(sgn, entry, stop)
    except ValueError as e:
        raise CallError(str(e), "stop") from None
    rows = _rows(body.get("targets"))
    if not rows:
        raise CallError("Give at least one target.", "target1")
    for i, t in enumerate(rows, 1):                       # an empty box between two targets: say which, rather than close the gap
        if _empty(t["price"]):
            raise CallError(f"Target {i} is empty: fill it in or remove it.", f"target{i}")
        if len(rows) <= L.MAX_TARGETS:
            _price(t["price"], f"price of target {i}", f"target{i}")
    try:
        tg = L.targets(rows, sgn, entry, stop)
    except ValueError as e:
        m = re.match(r"Target (\d+)", str(e))
        raise CallError(str(e), f"target{m[1]}" if m else "targets") from None
    tr = body.get("trail")
    if isinstance(tr, dict):
        tr = {k: _plain(v) for k, v in tr.items()}
    try:
        tr = L.trail(tr, stop, kind)
    except ValueError as e:
        raise CallError(str(e), "trail") from None
    after = body.get("after_t1") or "entry"
    if after not in L.AFTER_T1:
        raise CallError("After target 1 the stop can stay, go to the entry, or step up.", "after_t1")
    qty = _plain(body.get("qty"))
    if _empty(qty):
        qty = None
    else:
        try:
            q = L._num(qty, "The quantity")
        except ValueError as e:
            raise CallError(str(e), "qty") from None
        if q != int(q) or q > 10_000_000:
            raise CallError("The quantity must be a whole number of shares, up to 1,00,00,000.", "qty")
        qty = int(q)
    return {"symbol": sym, "kind": kind, "side": side, "entry": entry, "stop": stop, "targets": tg, "trail": tr, "after_t1": after, "qty": qty,
            "own_shares": any(not _empty(t["percent"]) for t in rows), "note": _note(body.get("note")), "complete": True, "problem": None, "box": None}


def _typed(v):
    """A box of a draft as it was typed: a number, or up to 30 characters of text."""
    if _empty(v) or isinstance(v, (bool, list, dict)):
        return None
    try:
        return round(L._num(_plain(v), ""), 4)
    except ValueError:
        return str(v)[:30]


def _draft(body):
    """The call when it is complete, else what was typed with what is missing."""
    try:
        return check(body)
    except CallError as e:
        if e.box == "note":
            raise
        sym, kind = NOTES._clean_symbol(body.get("symbol")), _kind(body.get("kind"))
        try:
            side = _side(body.get("side"))
        except CallError:
            side = "buy"
        try:
            rows = _rows(body.get("targets"))[:L.MAX_TARGETS]
        except CallError:
            rows = []
        tr = body.get("trail")
        tr = {k: _typed(tr[k]) if k in ("value", "by", "start_r") else tr[k] for k in ("mode", "value", "by", "start", "start_r") if tr.get(k) not in (None, "")} \
            if isinstance(tr, dict) and tr.get("mode") in L.MODES else {"mode": "off"}
        if tr.get("start") not in (None, "now", "r", "t1"):
            tr.pop("start")
        return {"symbol": sym, "kind": kind, "side": side, "entry": _typed(body.get("entry")), "stop": _typed(body.get("stop")),
                "targets": [{"price": _typed(t["price"]), "percent": _typed(t["percent"])} for t in rows], "trail": tr,
                "after_t1": body.get("after_t1") if body.get("after_t1") in L.AFTER_T1 else "entry", "qty": _typed(body.get("qty")),
                "own_shares": any(not _empty(t["percent"]) for t in rows), "note": _note(body.get("note")), "complete": False, "problem": str(e), "box": e.box}


def _blank(c):
    return not c["complete"] and not c["note"].strip() and c["entry"] is None and c["stop"] is None and c["qty"] is None and not c["targets"]


# ------------------------------------------------------------------------------------------------ what the numbers mean
def _costs_per_share(c, qty, exit_price, st):
    """(charges a share for in and out at `exit_price`, slippage a share on one market-style fill), as ps/plan.py counts them."""
    if not st.get("costs", True):
        return 0.0, 0.0
    n = qty or max(1, int(100000 // c["entry"]))
    product = "delivery" if c["kind"] == "eod" and c["side"] == "buy" else "intraday"
    a, b = n * c["entry"], n * exit_price
    fees = COSTS.charges(product, *((a, b) if c["side"] == "buy" else (b, a)))["total"] / n
    slip = c["entry"] * COSTS.slippage_pct(c["symbol"])[0] / 100 if st.get("slippage") != "off" else 0.0
    return fees, slip


def numbers(c, st=None):
    """Risk, quantity and the R of every target of a complete call. R is the distance from the entry to the stop; the net R
    has the charges of buying and selling and the slippage of the entry taken off."""
    st = st or PAPER.settings()
    sgn, risk = (1 if c["side"] == "buy" else -1), abs(c["entry"] - c["stop"])
    qty, frm = c.get("qty"), "yours"
    if not qty:
        frm = "risk"
        qty = PLAN.shares(c["entry"], c["stop"], st) if st.get("capital_set") else None
    parts = L.quantities(qty or 0, c["targets"])
    tg = []
    for t, q in zip(c["targets"], parts):
        fees, slip = _costs_per_share(c, qty, t["price"], st)
        r = sgn * (t["price"] - c["entry"]) / risk
        tg.append({**t, "qty": q if qty else None, "r": round(r, 2), "r_net": round(r - (fees + slip) / risk, 2)})
    fees, slip = _costs_per_share(c, qty, c["stop"], st)
    loss = risk + fees + 2 * slip
    note = None
    if frm == "risk" and qty is None:
        note = "Set your capital in Settings to get a quantity"
    elif frm == "risk" and not qty:
        note = "Your risk setting allows less than one share"
    return {"targets": tg, "risk_share": round(risk, 2), "risk_pct": round(100 * risk / c["entry"], 2), "qty_used": qty, "qty_from": frm, "qty_note": note,
            "risk_rupees": round(qty * risk, 2) if qty else None, "loss_rupees": round(qty * loss, 2) if qty else None,
            "capital_needed": round(qty * c["entry"], 2) if qty else None, "r_stop_net": round(-loss / risk, 2), "costs_included": bool(st.get("costs", True)),
            "trail_words": L.words(c["trail"], c["kind"]), "after_words": AFTER_WORDS[c["after_t1"]]}


def _warnings(c, n, st, splits=()):
    out = []
    if c["kind"] == "eod" and c["side"] == "sell":
        out.append("A short in the cash market must be closed the same day. Holding it longer needs futures.")
    if n["targets"][0]["r_net"] <= 0:
        out.append("Target 1 does not cover the charges.")
    left = 100 - sum(t["percent"] for t in c["targets"])
    if left > 0.01:
        out.append(f"{left:g}% has no target: only the stop ends it.")
    if n["qty_used"] and n["qty_used"] < len(c["targets"]):
        out.append(f"With {n['qty_used']} share{'' if n['qty_used'] == 1 else 's'} only the nearest targets get one.")
    if n["capital_needed"] and st.get("capital_set") and n["capital_needed"] > float(st["capital"]):
        out.append("This needs more than your whole capital.")
    try:
        atr = (PLAN._bars(c["symbol"], "m15" if c["kind"] == "intraday" else "d") or {}).get("atr")
    except Exception:
        atr = None
    fees, slip = _costs_per_share(c, n["qty_used"], c["entry"], st)
    out += L.warnings(c["trail"], c["entry"], c["stop"], atr, (fees + slip) / c["entry"])
    for a in splits:
        if a.get("symbol") == c["symbol"] and str(a.get("ex_date"))[:10] > str(c.get("levels_at") or c.get("updated") or "9")[:10]:
            out.append(f"A split or bonus on {str(a['ex_date'])[:10]} changed this stock's prices after you saved this call: check every level.")
            break
    return out


def _splits():
    from . import adjust as ADJ
    try:
        return ADJ.recent(days=400)
    except Exception:
        return []


def public(c, st=None, splits=()):
    """A call for the screens and the PDF: what was typed, and what it means when it is complete."""
    out = {"note": "", **c}
    if not c.get("complete"):
        return out
    st = st or PAPER.settings()
    try:
        n = numbers(c, st)
        return {**out, **n, "warnings": _warnings(c, n, st, splits)}
    except (KeyError, TypeError, ValueError, ZeroDivisionError):          # a file changed by hand
        return {**out, "complete": False, "problem": "This saved call cannot be read. Open it and type its levels again.", "box": None}


def totals(calls, st=None):
    """What all of them together put at risk and need, against your capital."""
    st = st or PAPER.settings()
    done = [c for c in calls if c.get("complete") and c.get("qty_used")]
    risk, need = sum(c["risk_rupees"] for c in done), sum(c["capital_needed"] for c in done)
    cap, known = float(st.get("capital") or 0), bool(st.get("capital_set"))
    warn = []
    if known and need > cap + 0.005:
        warn.append(f"Together these need ₹{_inr(need)}, more than your capital of ₹{_inr(cap)}: you cannot take them all.")
    return {"calls": len(done), "risk_rupees": round(risk, 2), "capital_needed": round(need, 2), "capital": cap if known else None,
            "risk_pct": round(100 * risk / cap, 2) if known and cap else None, "warnings": warn}


def _inr(v):
    s = f"{v:.0f}"
    head, tail = s[:-3], s[-3:]
    return re.sub(r"(\d)(?=(\d\d)+$)", r"\1,", head) + "," + tail if head else tail


def _prices(symbols):
    """The prices of now, without asking any website: {symbol: {"ltp", "label", "tag", "t"}}."""
    try:
        from .feed import runtime as RT
        q = RT.tag_quotes(PAPER.quotes(sorted(set(symbols))))
        return {s: {k: v.get(k) for k in ("ltp", "label", "tag", "t")} for s, v in q.items()}
    except Exception:
        return {}


def _partial(body):
    """What can already be said about a row that is not complete: the risk, and the targets before the first wrong box."""
    try:
        side = _side(body.get("side"))
        c = {"entry": _price(body.get("entry"), "entry", "entry"), "stop": _price(body.get("stop"), "stop", "stop")}
        L.stop_ok(1 if side == "buy" else -1, c["entry"], c["stop"])
        risk = abs(c["entry"] - c["stop"])
        return {"risk_share": round(risk, 2), "risk_pct": round(100 * risk / c["entry"], 2)}
    except ValueError:
        return {}


def check_rows(body):
    """The live numbers of the rows on screen, saved or not. Nothing is kept."""
    rows, st, out = _body_rows(body), PAPER.settings(), []
    for r in rows:
        try:
            c = check(r)
            n = numbers(c, st)
            out.append({"ok": True, **c, **n, "note": "", "warnings": _warnings(c, n, st)})
        except ValueError as e:
            out.append({"ok": False, "problem": str(e), "box": getattr(e, "box", None), **_partial(r)})
    return {"ok": True, "rows": out, "totals": totals([r for r in out if r["ok"]], st)}


def _body_rows(body):
    rows = body.get("rows")
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise ValueError("Send the calls as a list.")
    if len(rows) > MAX_ROWS:
        raise ValueError(f"At most {MAX_ROWS} calls at once.")
    return rows


def from_r(body):
    """Targets as multiples of each row's own risk: [1, 2, 3] is one, two and three times the distance to its stop."""
    rs = body.get("r")
    if not isinstance(rs, list) or not rs:
        raise ValueError("Give the targets as multiples of the risk, like 1, 2, 3.")
    if len(rs) > L.MAX_TARGETS:
        raise ValueError(f"At most {L.MAX_TARGETS} targets.")
    rs = [L._num(_plain(x), f"Target {i}'s multiple") for i, x in enumerate(rs, 1)]
    if any(b <= a for a, b in zip(rs, rs[1:])) or rs[-1] > 100:
        raise ValueError("The multiples must go up, like 1, 2, 3, and stay under 100.")
    out = []
    for r in _body_rows(body):
        try:
            side = _side(r.get("side"))
            sgn, entry, stop = (1 if side == "buy" else -1), _price(r.get("entry"), "entry", "entry"), _price(r.get("stop"), "stop loss", "stop")
            L.stop_ok(sgn, entry, stop)
            step, risk = PLAN.tick(entry), abs(entry - stop)
            tg = [PLAN._round(entry + sgn * k * risk, step, side == "buy") for k in rs]
            if tg[-1] <= 0:
                raise CallError("A target would be below zero.", "targets")
            L.targets(tg, sgn, entry, stop)
            out.append({"ok": True, "targets": tg})
        except ValueError as e:
            out.append({"ok": False, "problem": str(e), "box": getattr(e, "box", None)})
    return {"ok": True, "rows": out}


# ------------------------------------------------------------------------------------------------ keeping, reading, deleting
def _keep(calls, c, price=None):
    """Puts one checked call into `calls`, with its times, and the price of the moment its levels were set."""
    k, now = _key(c["symbol"], c["kind"]), M.now_ist().isoformat(timespec="seconds")
    old = calls.get(k)
    levels = ("side", "entry", "stop", "targets")
    same = old is not None and all(old.get(x) == c.get(x) for x in levels) and old.get("complete") == c["complete"]
    c["created"] = (old or {}).get("created") or now
    typed = [x for x in c if x not in ("created", "updated", "levels_at", "saved_price")]
    c["updated"] = old.get("updated") or now if old is not None and all(old.get(x) == c[x] for x in typed) else now      # "Save all" also sends rows nobody touched
    c["levels_at"] = old.get("levels_at") or old.get("updated") if same else now                 # a new note does not make old levels new
    c["saved_price"] = old.get("saved_price") if same else price
    calls[k] = c
    return c


def save(body):
    """One call. With "draft": true a half-finished one is kept too (the stock window saves as you type), and one with
    nothing in it is removed."""
    draft = body.get("draft") is True
    c = _draft(body) if draft else check(body)
    price = _prices([c["symbol"]]).get(c["symbol"])
    with _LOCK:
        calls = _load()
        if "note" not in body:
            c["note"] = (calls.get(_key(c["symbol"], c["kind"])) or {}).get("note", "")
        if _blank(c):
            if calls.pop(_key(c["symbol"], c["kind"]), None) is not None:
                _write(calls)
            return {"ok": True, "call": None}
        _keep(calls, c, price)
        _write(calls)
    return {"ok": True, "call": public(c, splits=_splits())}


def save_all(body):
    """The good rows are kept and the bad ones come back with the reason and the box: [{"ok", "call" or "problem"}]."""
    rows, out, good = _body_rows(body), [], []
    prices = _prices([str(r.get("symbol") or "").upper() for r in rows])
    st = PAPER.settings()
    with _LOCK:
        calls = _load()
        for r in rows:
            try:
                c = check(r)
                if "note" not in r:                      # the table has no note box open: the saved note stays
                    c["note"] = (calls.get(_key(c["symbol"], c["kind"])) or {}).get("note", "")
                good.append(_keep(calls, c, prices.get(c["symbol"])))
                out.append({"ok": True, "call": public(c, st)})
            except ValueError as e:
                out.append({"ok": False, "problem": str(e), "box": getattr(e, "box", None)})
        if good:
            _write(calls)
    return {"ok": True, "saved": len(good), "rows": out}


def one(sym, kind):
    return _load().get(_key(NOTES._clean_symbol(sym), _kind(kind)))


def for_stock(sym):
    """Both calls of a stock, for its window."""
    sym = NOTES._clean_symbol(sym)
    calls, st, sp = _load(), PAPER.settings(), _splits()
    return {"symbol": sym, "calls": {k: public(calls[_key(sym, k)], st, sp) if _key(sym, k) in calls else None for k in KINDS}, "defaults": L.DEFAULTS}


def listing(kind="all"):
    """Every call, the last changed first, with what all complete ones need together."""
    if kind not in ("all", *KINDS):
        raise ValueError("kind must be eod, intraday or all")
    st, sp = PAPER.settings(), _splits()
    rows = [public(c, st, sp) for c in _load().values() if kind in ("all", c["kind"])]
    rows.sort(key=lambda c: str(c.get("updated") or ""), reverse=True)
    return {"calls": rows, "totals": totals(rows, st), "defaults": L.DEFAULTS, "max_targets": L.MAX_TARGETS}


def delete(body):
    sym, kind = NOTES._clean_symbol(body.get("symbol")), _kind(body.get("kind"))
    with _LOCK:
        calls = _load()
        if calls.pop(_key(sym, kind), None) is None:
            raise ValueError("That call is no longer saved.")
        _write(calls)
    return {"ok": True}


# ------------------------------------------------------------------------------------------------ the PDF, page by page
def _folder():
    f = NOTES.FILE.with_name("pdf_parts")
    f.mkdir(parents=True, exist_ok=True)
    return f


def _drop(job):
    j = JOBS.pop(job, None)
    if j:
        j["file"].close()
        j["part"].unlink(missing_ok=True)
    return j


def _job(job):
    j = JOBS.get(str(job or ""))
    if j is None:
        raise ValueError("This PDF is no longer being made. Start it again.")
    j["at"] = time.time()
    return j


def pdf_start(body):
    """A new PDF. keys: [["TCS", "eod"], ...] for the calls to put in (only complete ones go in), or symbol for the stock
    window's own page. The calls come back as they are now: what is changed meanwhile does not get in half-way."""
    now = time.time()
    with _LOCK:
        for k in [k for k, j in JOBS.items() if now - j["at"] > JOB_AGE]:
            _drop(k)
        if len(JOBS) >= 4:
            _drop(min(JOBS, key=lambda k: JOBS[k]["at"]))
        for f in _folder().glob("*.part"):               # left by an engine that was closed in the middle of one
            if f.stem not in JOBS and now - f.stat().st_mtime > JOB_AGE:
                f.unlink(missing_ok=True)
    left = []
    if body.get("symbol"):
        sym = NOTES._clean_symbol(body["symbol"])
        calls, name, title = [], sym, f"{sym} trade note"
        c = one(sym, body.get("kind"))
        subject = (c or {}).get("note", "")
        if c:
            calls = [public(c, splits=_splits())]
    else:
        keys = body.get("keys")
        if not isinstance(keys, list) or not keys or not all(isinstance(k, list) and len(k) == 2 for k in keys):
            raise ValueError("Choose at least one call for the PDF.")
        if len(keys) > MAX_ROWS:
            raise ValueError(f"A PDF can hold up to {MAX_ROWS} calls.")
        saved, st, sp = _load(), PAPER.settings(), _splits()
        calls = []
        for s, k in dict.fromkeys((str(s).upper(), str(k)) for s, k in keys):
            c = saved.get(_key(s, k))
            v = public(c, st, sp) if c else None
            if v and v["complete"]:
                calls.append(v)
            else:
                left.append(f"{s} ({'intraday' if k == 'intraday' else 'end of day'})")
        if not calls:
            raise ValueError("None of these calls is complete, so there is nothing to put in the PDF.")
        name, title, subject = "Panchasutra_calls", "My trade calls", ", ".join(c["symbol"] for c in calls)
    prices = _prices([c["symbol"] for c in calls])
    for c in calls:
        c["price_now"] = prices.get(c["symbol"])
    job = secrets.token_hex(8)
    part = _folder() / f"{job}.part"
    f = open(part, "wb")
    j = {"at": now, "part": part, "file": f, "pdf": NOTES.PdfWriter(f), "seen": set(), "name": name, "title": title, "subject": subject,
         "calls": calls, "left_out": left, "lock": threading.Lock()}
    with _LOCK:
        JOBS[job] = j
    return {"ok": True, "job": job, **pdf_job(job)}


def pdf_job(job):
    j = _job(job)
    return {"job": job, "calls": j["calls"], "left_out": j["left_out"], "totals": totals(j["calls"]), "pages": len(j["seen"]),
            "made": M.now_ist().isoformat(timespec="seconds")}


def pdf_page(body):
    """One page picture. n is its place in the PDF, so the summary can be drawn last and still come first."""
    j, n = _job(body.get("job")), body.get("n")
    if isinstance(n, bool) or not isinstance(n, int) or not 0 <= n < 10_000:
        raise ValueError("n must be the page's place in the PDF")
    pic = NOTES.picture(body.get("image"))
    with j["lock"]:
        if n not in j["seen"]:                           # the same page sent twice counts once
            if len(j["seen"]) >= MAX_PDF_PAGES:
                raise ValueError(f"A PDF can have up to {MAX_PDF_PAGES} pages.")
            j["pdf"].page(pic, n)
            j["seen"].add(n)
    return {"ok": True, "pages": len(j["seen"])}


def pdf_finish(body):
    j = _job(body.get("job"))
    with j["lock"]:
        if not j["seen"]:
            raise ValueError("There is nothing to put in the PDF.")
        j["pdf"].finish(j["title"], j["subject"])
        j["file"].close()
        with _LOCK:                                      # two PDFs ready at the same moment would pick the same free name
            try:
                path = NOTES.new_path(j["name"])
                shutil.move(str(j["part"]), str(path))
            except OSError:                              # Windows can keep programs out of Documents: next to the app's data then
                path = NOTES.new_path(j["name"], NOTES.FILE.with_name("exports"))
                shutil.move(str(j["part"]), str(path))
    with _LOCK:
        JOBS.pop(body.get("job"), None)
    return {"ok": True, "path": str(path), "pages": len(j["seen"]), "opened": NOTES.show(path) if body.get("open", True) else False}


def pdf_cancel(body):
    with _LOCK:
        return {"ok": True, "cancelled": _drop(str(body.get("job") or "")) is not None}


def get(path, q):
    if path == "/api/ps/calls/pdf":
        return pdf_job(str(q.get("job") or ""))
    if q.get("symbol") or q.get("sym"):
        return for_stock(q.get("symbol") or q.get("sym"))
    return listing(q.get("kind") or "all")


POSTS = {"save": save, "save_all": save_all, "check": check_rows, "from_r": from_r, "delete": delete, "pdf/start": pdf_start, "pdf/page": pdf_page,
         "pdf/finish": pdf_finish, "pdf/cancel": pdf_cancel}


def post(path, body):
    f = POSTS.get(path[len("/api/ps/calls/"):])
    return f(body) if f else None
