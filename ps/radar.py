"""STOCKS IN RADAR: what your own trade setups and your own indicators pick on every stock's finished daily candles.

A trade setup picks a stock when its script asks for an entry on the last finished candle ("new entry"), and lists the
stocks it is already in a trade with (ps/setups.py tests it). An indicator picks a stock when, in this order:

1. an alertcondition() of the script is true on that candle;
2. a plotshape(), plotchar() or plotarrow() is true on it;
3. the rule you chose for it is met: one of its lines crosses above or below another line, the close or a level.

A script with none of the three says so and asks for a rule. It is never guessed what a line means.

A signal is new when it is true now and was not on the candle before; otherwise it says for how many candles it has been
on. Everything runs by itself after each day's candles are in and after a script, its settings or its rule changed: in
the background, one script at a time, stepping aside for scans and the screen (ps/cpu.py). Nothing here is an order."""
import json
import math
import threading
import time

import numpy as np

from . import data as D
from . import files
from . import pine as P
from . import pinedata as PD
from . import pinestore as STORE
from . import setups as SU

FILE = D.DIR / "radar.json"                # what each indicator picked, and why a script could not be run
RULES = D.DIR / "radar_rules.json"         # {script number: the rule you chose}
OPS = {"crosses_above": "crosses above", "crosses_below": "crosses below"}
CLOSE = "$close"                           # the stock's close as one side of a rule
SHOW = 12                                  # stocks of a list sent at once; "show all" asks for the rest
STATE = {"running": None, "done": 0, "total": 0}
_LOCK = threading.Lock()
_QUEUE = {}                                # script number -> not before this time
_WORKER = {"t": None}
_VER = {}                                  # script number -> goes up when it is asked for again: a run of the old one stops
_TRIED = {}                                # script number -> what was tried last by itself, so a failure is not repeated all day


# ----------------------------------------------------------------------------- your rules
def rules():
    try:
        d = files.load(RULES, {})
    except OSError:
        return {}
    return {k: v for k, v in d.items() if isinstance(v, dict) and v.get("op") in OPS and "a" in v and "b" in v} if isinstance(d, dict) else {}


def _number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def rule_words(rule):
    side = lambda v: "the close" if v == CLOSE else f"{v:g}" if _number(v) else f'"{v}"'
    return f"{side(rule['a'])} {OPS[rule['op']]} {side(rule['b'])}"


def set_rule(sid, rule):
    """Keep the rule for one indicator (None takes it away). Raises ValueError saying what is wrong with it."""
    s = script(sid)
    if s is None or s["kind"] == "strategy":
        raise ValueError("That indicator is no longer saved.")
    if rule is not None:
        if not isinstance(rule, dict) or rule.get("op") not in OPS:
            raise ValueError("Choose whether the line crosses above or below.")
        about = describe(s)
        if about["error"]:
            raise ValueError("The script does not run: " + about["error"])
        a, b = rule.get("a"), rule.get("b")
        if isinstance(b, str) and b != CLOSE and b not in about["lines"]:
            try:
                b = float(b)
            except ValueError:
                raise ValueError("Choose a line on the right side, or type a number as the level.") from None
        if a != CLOSE and a not in about["lines"]:
            raise ValueError("Choose one of the script's lines, or the close, on the left side.")
        if not isinstance(b, str) and not _number(b):
            raise ValueError("The level must be a number.")
        if a == b:
            raise ValueError("A line cannot cross itself: choose something else on one side.")
        rule = {"a": a, "op": rule["op"], "b": b}
    with _LOCK:
        d = files.load(RULES, {})
        d = d if isinstance(d, dict) else {}
        d.pop(str(s["id"]), None)
        if rule is not None:
            d[str(s["id"])] = rule
        files.write(RULES, json.dumps(d, indent=1, ensure_ascii=False))
    changed(s["id"])
    return rule


# ----------------------------------------------------------------------------- what a script has to say
def script(sid):
    return next((x for x in STORE.load() if x["id"] == STORE.number(sid)), None)


_ABOUT = {}


def _made_up(n=160):
    """Candles only to see which lines a script draws."""
    c = 100 + 10 * np.sin(np.arange(n) / 9.0) + np.arange(n) * 0.05
    return [{"time": 1700019900 + i * 86400, "open": float(x) - 0.4, "high": float(x) + 1, "low": float(x) - 1, "close": float(x), "volume": 100000 + 1000 * (i % 7)}
            for i, x in enumerate(c)]


def describe(s):
    """{"alerts", "shapes": how many of each the script has, "lines": the names of its plots, "levels": its hlines,
    "error"}. Read from a run on made-up candles, kept until the script or its settings change."""
    given = SU.inputs(s["id"])
    key = (s.get("updated"), s.get("code"), json.dumps(given, sort_keys=True))
    hit = _ABOUT.get(s["id"])
    if hit and hit[0] == key:
        return hit[1]
    code = str(s.get("code") or "")
    out = {**P.signal_calls(code), "lines": [], "levels": [], "error": None}
    r = P.run(code, _made_up(), "1d", inputs=given, data=PD.Data("", "1d", daily=lambda x: None, nifty5=lambda: None), latest=True)
    if r["ok"]:
        out.update(lines=[x["name"] for x in r["latest"]["lines"]], levels=r["latest"]["levels"])
    else:
        out["error"] = r["error"]
    _ABOUT[s["id"]] = (key, out)
    return out


def picked(latest, rule, closes):
    """The signals that are true on a stock's last candle, [{"title", "for"}], from the first of the three kinds that has
    any. closes: the last two closes. A rule that names a line the script no longer draws raises ValueError."""
    for kind in ("alert", "shape"):
        on = [{"title": x["title"], "for": x["for"]} for x in latest["signals"] if x["kind"] == kind and x["now"]]
        if on:
            return on
    if not rule:
        return []
    lines = {x["name"]: x["last"] for x in latest["lines"]}

    def side(v):
        if v == CLOSE:
            return closes
        if _number(v):
            return [v, v]
        if v not in lines:
            raise ValueError(f'your rule uses "{v}", which the script no longer draws: choose the rule again')
        return lines[v]
    (a0, a1), (b0, b1) = side(rule["a"]), side(rule["b"])
    if None in (a0, a1, b0, b1):
        return []
    hit = a0 <= b0 and a1 > b1 if rule["op"] == "crosses_above" else a0 >= b0 and a1 < b1
    return [{"title": rule_words(rule), "for": 1}] if hit else []


# ----------------------------------------------------------------------------- results
def results():
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(sid, row):
    with _LOCK:
        d = results()
        keep = {str(x["id"]) for x in STORE.load()}
        d = {k: v for k, v in d.items() if k in keep}
        if str(sid) in keep:
            d.pop(str(sid), None)
            if row is not None:
                d[str(sid)] = row
        files.write(FILE, json.dumps(d, ensure_ascii=False))


class Stopped(Exception):
    """The script was changed or deleted while it was being run on every stock."""


def run_over(s, symbols, loader, rule=None, step=None, min_bars=SU.MIN_BARS):
    """One indicator on many stocks' daily candles. loader(sym) -> table. step(k) is called before each stock and may raise.
    Returns the row kept for it: the stocks it picked, how many were checked, could not run, or are too new."""
    given, prices = SU.inputs(s["id"]), PD.Data("", "1d")
    picks, used, n_failed, n_short, failed, days = [], 0, 0, 0, None, {}
    for k, sym in enumerate(symbols):
        if step:
            step(k)
        df = loader(sym)
        rows = SU._rows(df) if df is not None else []
        if len(rows) < min_bars:
            n_short += 1
            continue
        r = P.run(s["code"], rows, "1d", sym, inputs=given, data=prices.stock(sym), latest=True)
        if not r["ok"]:
            n_failed += 1
            failed = failed or f"{sym}: {r['error']}"
            if used == 0 and n_failed > 5:
                raise RuntimeError(failed)
            continue
        used += 1
        day = r["times"][-1]
        days[day] = days.get(day, 0) + 1
        on = picked(r["latest"], rule, [x["close"] for x in rows[-2:]])
        if on:
            picks.append({"sym": sym, "signals": on, "new": any(x["for"] == 1 for x in on), "day": day, **SU.last_candle(rows)})
    if not used and n_failed:
        raise RuntimeError(failed)
    last = max(days) if days else None                    # a stock without the day's candle says nothing about the day
    picks = sorted((x for x in picks if x["day"] == last), key=lambda x: (not x["new"], -x["value"]))
    return {"time": int(time.time()), "updated": s.get("updated"), "inputs": given, "rule": rule, "last_day": last, "stocks": days.get(last, 0),
            "n_behind": used - days.get(last, 0), "n_failed": n_failed, "failed": failed, "n_short": n_short,
            "n_new": sum(x["new"] for x in picks), "n_on": sum(not x["new"] for x in picks), "picks": picks}


def scan(sid, symbols=None, loader=None, log=print):
    """One indicator on every stock, kept in radar.json. None when it has no signal and no rule: there is nothing to look for."""
    from . import cpu
    s = script(sid)
    if s is None or s["kind"] == "strategy":
        return None
    about, rule, ver = describe(s), rules().get(str(s["id"])), _VER.get(s["id"], 0)
    if not about["error"] and not (about["alerts"] or about["shapes"] or rule):
        _save(s["id"], None)
        return None
    syms = symbols if symbols is not None else SU.all_stocks()

    def step(k):
        cpu.gate()
        STATE.update(done=k)
        if _VER.get(s["id"], 0) != ver:
            raise Stopped()
    STATE.update(running=s["id"], done=0, total=len(syms))
    try:
        row = run_over(s, syms, loader or SU.finished, rule, step)
        log(f"panchasutra: indicator \"{s['name']}\" checked on {row['stocks']} stocks: {row['n_new']} new, {row['n_on']} still on")
    except Stopped:
        return None
    except Exception as e:
        row = _error_row(s, e, rule)
        log(f"panchasutra: indicator \"{s['name']}\" could not run: {row['error']}")
    finally:
        STATE["running"] = None
    _save(s["id"], row)
    return row


def _error_row(s, e, rule=None):
    return {"time": int(time.time()), "updated": s.get("updated"), "inputs": SU.inputs(s["id"]), "rule": rule, "error": str(e)[:300]}


# ----------------------------------------------------------------------------- when it runs
def stale():
    """The scripts whose answer is missing, or older than the script, its settings, its rule or the last day's candles."""
    scripts = STORE.load()
    if not scripts:
        return []
    out, have, rr, day = SU.stale(), results(), rules(), SU.candles_day()
    for s in scripts:
        if s["kind"] == "strategy":
            continue
        r, rule = have.get(str(s["id"])), rr.get(str(s["id"]))
        if r is None:
            about = describe(s)
            if about["error"] or about["alerts"] or about["shapes"] or rule:
                out.append(s["id"])
        elif r.get("updated") != s.get("updated") or r.get("inputs", {}) != SU.inputs(s["id"]) or r.get("rule") != rule or SU.behind(r, day):
            out.append(s["id"])
    return out


def ask(sids, wait=0.0):
    """Put scripts in the queue, one at a time, not sooner than `wait` seconds from now."""
    due = time.time() + wait
    with _LOCK:
        for sid in sids:
            _QUEUE.pop(sid, None)
            _QUEUE[sid] = due
            _VER[sid] = _VER.get(sid, 0) + 1
    if sids:
        _start()


def changed(sid, wait=1.0):
    """A script was saved, deleted or given another rule."""
    if script(sid) is None:
        with _LOCK:
            _QUEUE.pop(sid, None)
            _VER[sid] = _VER.get(sid, 0) + 1
            d = files.load(RULES, {})
            if isinstance(d, dict) and d.pop(str(sid), None) is not None:
                files.write(RULES, json.dumps(d, indent=1, ensure_ascii=False))
        _ABOUT.pop(sid, None)
        _save(sid, None)
        return
    ask([sid], wait)


def settings_changed():
    """The settings box of a script was saved: it is saved at every step of a slider, so this waits a little."""
    ask([x for x in stale() if x not in _QUEUE and x != STATE["running"]], 6.0)


def look(log=print):
    """Now and then (ps/scheduler.py): whatever is out of date runs, when background work may."""
    from . import cpu
    if not STORE.load() or _QUEUE or STATE["running"] or not cpu.background_allowed():
        return
    after_close(log)


def after_close(log=print):
    """After the end-of-day scan: every script on the day's candles. A script that could not run is not tried again
    until it, its settings or the day changed."""
    day, todo = SU.candles_day(), []
    for sid in stale():
        s = script(sid)
        key = (s.get("updated"), json.dumps(SU.inputs(sid), sort_keys=True), json.dumps(rules().get(str(sid)), sort_keys=True), day) if s else None
        if s and _TRIED.get(sid) != key:
            _TRIED[sid] = key
            todo.append(sid)
    ask(todo)


def _start():
    with _LOCK:
        if _WORKER["t"] is not None and _WORKER["t"].is_alive():
            return
        _WORKER["t"] = threading.Thread(target=_work, name="ps:radar", daemon=True)
        _WORKER["t"].start()


def _work(log=print):
    while True:
        with _LOCK:
            if not _QUEUE:
                _WORKER["t"] = None
                return
            now = time.time()
            ready = [k for k, t in _QUEUE.items() if t <= now]
            sid = max(ready, key=_QUEUE.get) if ready else min(_QUEUE, key=_QUEUE.get)      # what you asked for last goes first
            due = _QUEUE[sid] - now
            if due <= 0:
                del _QUEUE[sid]
        if due > 0:
            time.sleep(min(due, 0.5))
            continue
        try:
            run_one(sid, log=log)
        except Exception as e:                      # one script's trouble must not stop the others
            log(f"panchasutra: stocks in radar: {type(e).__name__}: {e}")


def _behind():
    """What the lists wait for when they do not move: one big job runs at a time."""
    from . import nse2000
    return "the NSE cash 2000 run" if nse2000.STATE["job"] == "scan" else None


def run_one(sid, symbols=None, loader=None, log=print):
    """One script on every stock: a setup through its test (ps/setups.py), an indicator through scan()."""
    from . import cpu
    s = script(sid)
    if s is None or (s["kind"] == "strategy" and SU.base_kind(s) == "intraday"):
        return None
    if s["kind"] != "strategy":
        with cpu.job("radar", "background"):
            return scan(sid, symbols, loader, log)
    while not SU.claim(sid):                        # a test you started from a chart is still running: before taking its place on the processor
        time.sleep(0.5)
    try:
        with cpu.job("radar", "background"):
            r = SU.test_all(sid, symbols, loader, log)
    finally:
        SU.STATE["running"] = None
    _save(sid, _error_row(s, r["error"]) if r and "error" in r else None)
    return r


# ----------------------------------------------------------------------------- what the page shows
def _group(s, have, tested, rule, full):
    sid, r = s["id"], have.get(str(s["id"]))
    setup, day = s["kind"] == "strategy", SU.base_kind(s) == "intraday"
    g = {"id": sid, "name": s["name"], "kind": s["kind"], "base": s.get("base"), "rule": None, "needs_rule": False, "error": None, "note": None, "result": None}
    if setup:
        if day:
            return {**g, "note": "This one trades within the day, on the 5-minute chart. The radar reads daily candles, so it has no list here."}
        t = tested.get(str(sid))
        fresh = t is not None and t.get("updated") == s.get("updated") and t.get("inputs", {}) == SU.inputs(sid)
        if r and r.get("error") and r.get("updated") == s.get("updated") and not (fresh and t.get("time", 0) >= r["time"]):
            return {**g, "error": r["error"], "time": r["time"]}
        if t:
            g["old"] = not fresh
            new, on = t.get("signals") or [], t.get("open") or []
            g["result"] = {"time": t.get("time"), "last_day": t.get("last_day"), "stocks": t.get("stocks", 0), "n_failed": t.get("n_failed", 0), "failed": t.get("failed"),
                           "n_short": t.get("n_short", 0), "n_behind": 0, "n_new": t.get("n_signals", len(new)), "n_on": t.get("n_open", len(on)),
                           "new": new if full else new[:SHOW], "on": on if full else on[:SHOW]}
        return g
    about = describe(s)
    g.update(rule=rule, rule_words=rule_words(rule) if rule else None, lines=about["lines"], levels=about["levels"], alerts=about["alerts"], shapes=about["shapes"],
             needs_rule=not about["error"] and not (about["alerts"] or about["shapes"] or rule))
    if about["error"]:
        return {**g, "error": about["error"]}
    if r and not g["needs_rule"]:
        g["old"] = r.get("updated") != s.get("updated") or r.get("inputs", {}) != SU.inputs(sid) or r.get("rule") != rule
        if r.get("error"):
            return {**g, "time": r["time"], **({} if g["old"] else {"error": r["error"]})}
        new, on = [x for x in r["picks"] if x["new"]], [x for x in r["picks"] if not x["new"]]
        g["result"] = {**{k: r.get(k) for k in ("time", "last_day", "stocks", "n_failed", "failed", "n_short", "n_behind", "n_new", "n_on")},
                       "new": new if full else new[:SHOW], "on": on if full else on[:SHOW]}
    return g


def view(sid=None):
    """Every group, or one with its whole lists (sid)."""
    scripts, have, tested, rr = STORE.load(), results(), SU.results(), rules()
    if sid is not None:
        scripts = [x for x in scripts if x["id"] == STORE.number(sid)]
        if not scripts:
            raise ValueError("That script is no longer saved.")
    now, waiting = STATE["running"] or SU.STATE["running"], list(_QUEUE)
    done, total = (STATE["done"], STATE["total"]) if STATE["running"] else (SU.STATE["done"], SU.STATE["total"])
    groups = []
    for s in sorted(scripts, key=lambda x: (x["kind"] != "strategy", x["id"])):
        g = _group(s, have, tested, rr.get(str(s["id"])), sid is not None)
        if s["id"] == now:
            g.update(running=True, done=done, total=total)
        elif s["id"] in waiting and not g["note"] and not g["needs_rule"]:
            g["waiting"] = True
        groups.append(g)
    return {"groups": groups, "running": now is not None or bool(waiting), "behind": _behind(), "show": SHOW}
