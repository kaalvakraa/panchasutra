"""One instrument list keyed by ISIN, and a daily check that every stock the filters scan can still be found.

NSE renames stocks now and then (a new symbol, the same ISIN). Yahoo, NSE and the brokers each look a stock up by
its symbol, so after a rename the old symbol quietly stops getting prices. Once a day this compares the scan list
with NSE's instrument list (the same list the brokers' live feeds use, with each stock's ISIN):

- unmapped: a stock on the scan list that the instrument list does not have (renamed, suspended or delisted).
  These are shown in Health and never dropped silently.
- renamed: an ISIN whose symbol changed since the last check. The stored price history is copied to the new
  symbol so its indicators keep their warm-up, and the rename is shown in Health.

Kept in data/ps/symbols.json."""
import json
import shutil
import threading
import time

from lab import bars as B
from sm import market as M

from .data import DIR

PATH = DIR / "symbols.json"
_LOCK = threading.Lock()
SKIP = {"NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"}       # indices: not on the equity list


def _read():
    try:
        d = json.loads(PATH.read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _instruments():
    from lab import brokers as BR
    return BR.nse_list()


def check(universe_syms, instruments=None, now=None):
    """Compare the scan list with the instrument list. Returns {"unmapped", "renamed", "checked", "total"}."""
    inst = instruments if instruments is not None else _instruments()
    prev = _read()
    by_isin_old = prev.get("isin", {})
    by_isin = {v[1]: s for s, v in inst.items() if isinstance(v, (list, tuple)) and len(v) > 1 and v[1]}
    renamed = list(prev.get("renamed", []))
    for isin, sym in by_isin.items():
        old = by_isin_old.get(isin)
        if old and old != sym and not any(r["isin"] == isin and r["new"] == sym for r in renamed):
            renamed.append({"isin": isin, "old": old, "new": sym, "found": (now or M.now_ist()).date().isoformat(),
                            "history_copied": _copy_history(old, sym)})
    unmapped = sorted(s for s in set(universe_syms) - SKIP if s not in inst)
    # a stock on the scan list under its old name: say what it is called now
    new_name = {r["old"]: r["new"] for r in renamed}
    out = {"unmapped": [{"symbol": s, "now": new_name.get(s)} for s in unmapped], "renamed": renamed[-50:],
           "checked": time.time(), "total": len(set(universe_syms) - SKIP),
           "isin": by_isin_old if not by_isin else {isin: s for isin, s in by_isin.items()}}
    with _LOCK:
        PATH.parent.mkdir(parents=True, exist_ok=True)
        PATH.write_text(json.dumps(out))
    return out


def _copy_history(old, new):
    """Copy the stored bars of a renamed stock to its new symbol (only where the new symbol has none yet)."""
    copied = []
    for tf in ("1d", "60m", "5m"):
        src, dst = B.path(old, tf), B.path(new, tf)
        if src.exists() and not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            copied.append(tf)
    return copied


def view():
    d = _read()
    return {"unmapped": d.get("unmapped", []), "renamed": d.get("renamed", []), "checked": d.get("checked"), "total": d.get("total")}


def daily(log=print):
    """The once-a-day check (from the scheduler). A failed download is logged, not raised."""
    from . import data as D
    try:
        u = D.universe()
        r = check(sorted(set(u["cash"]) | set(u["fno"])))
        inst = _instruments()
        names = {x["old"]: x["new"] for x in r["renamed"] if x["old"] not in inst and x["new"] in inst}
        if names:
            from . import paper as PAPER
            PAPER.follow_renames(names)
        if r["unmapped"]:
            log(f"panchasutra: {len(r['unmapped'])} stocks on the scan list are not on NSE's instrument list: "
                f"{', '.join(x['symbol'] for x in r['unmapped'][:8])}")
        return r
    except Exception as e:
        log(f"panchasutra: symbol check failed: {e}")
        return None
