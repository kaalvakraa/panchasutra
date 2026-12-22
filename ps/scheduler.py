"""When the scans run: the intraday scan on every 5-minute mark from 09:20 to 15:30 IST on trading days (a few
seconds after the mark, once the candle that closed on it has sealed), and the
EOD scan once after the EOD time (16:15 IST by default). On the first start it downloads the price history the
filters need, then runs an EOD scan on it so the screen has results straight away."""
import threading
import time

from sm import market as M

from . import brokerdata as BD
from . import data as D
from . import live as LIVE
from . import scanner as SC
from . import store as S
from . import xai as XAI

STATE = {"next_intraday": None, "last_error": None}
EOD_RETRY = 20 * 60          # after an end-of-day run that failed, wait this long before trying again


def _slot(now):
    m = now.hour * 60 + now.minute
    if not (9 * 60 + 20 <= m <= 15 * 60 + 30) or m % 5:
        return None
    return now.strftime("%Y-%m-%d %H:%M")


def _next_slot(now):
    m = now.hour * 60 + now.minute
    if not M.is_trading_day(now.date()) or m > 15 * 60 + 30:
        return None
    nxt = max(9 * 60 + 20, (m // 5 + 1) * 5)
    if nxt > 15 * 60 + 30:
        return None
    return f"{nxt // 60:02d}:{nxt % 60:02d}"


def _grace():
    try:
        return max(3, min(55, int(SC.seal_grace())))
    except Exception:
        return 20


def _sealed(now):
    """The 1-minute candle that ended on this mark has closed on the feed's own clock (its watermark has passed the
    mark plus the grace), so a busy computer scans the same candles, a little later. Without a live broker feed, or
    from second 55 on, the scan goes ahead anyway."""
    if now.second >= 55 or not LIVE.active():
        return True
    mark = now.replace(second=0, microsecond=0).timestamp()
    return LIVE.watermark() >= mark + LIVE.GRACE


def _eod_due(now):
    hh, mm = (int(x) for x in SC.settings()["eod_time"].split(":"))
    return M.is_trading_day(now.date()) and now.hour * 60 + now.minute >= hh * 60 + mm and not S.latest_scan("eod", now.date().isoformat())


def priority(u):
    """Stocks the intraday filters scan, most-used first: F&O stocks (5 of the 7 intraday filters), then the
    rest of the NSE cash list."""
    fno = list(u["fno"])
    return fno + [x for x in u["cash"] if x not in set(fno)]


_RANKED = {}       # what -> (latest scan ids, list): the rankings below change only when a new scan is saved


def _latest_ids():
    out = []
    for k in ("intraday", "eod"):
        try:
            x = S.scans(k, 1)
            out.append(x[0]["id"] if x else None)
        except Exception:
            out.append(None)
    return (M.now_ist().date(), *out)


def _ranked(what, fn):
    key = _latest_ids()
    hit = _RANKED.get(what)
    if hit and hit[0] == key:
        return list(hit[1])
    v = fn()
    _RANKED[what] = (key, v)
    return list(v)


def stream_priority():
    return _ranked("stream", _stream_priority)


def _stream_priority():
    """Which stocks get your broker's live stream first (after the indices and your own list): the latest top 10
    of the end-of-day and intraday scores, today's intraday hits, the stocks one condition short of an intraday
    filter (nearest a trigger), then F&O stocks, then the rest. The broker reads
    this when the stream connects (each morning, and whenever your list changes)."""
    from . import score as SCORE
    out = []
    for kind in ("intraday", "eod"):
        try:
            out += [e["symbol"] for e in SCORE.top(kind, 10)["top"]]
        except Exception:
            pass
    try:
        s = S.latest_scan("intraday", M.now_ist().date().isoformat())
        if s:
            out += [h["symbol"] for h in S.hits(s["id"])]
            # then the stocks nearest a trigger: one condition short of an intraday filter
            near = sorted((st for st in S.stats(s["id"]) if st["near"]), key=lambda st: -len(st["near"]))
            out += [st["symbol"] for st in near]
    except Exception:
        pass
    try:
        out += priority(D.universe())
    except Exception:
        pass
    seen = set()
    return [x for x in out if not (x in seen or seen.add(x))]


def _start_feed(log):
    """ps/feed: the stream pool across every connected broker, REST budgets and the push channel."""
    from . import paper as PAPER
    from . import score as SCORE
    from .feed import runtime as RT

    def _top10():
        out = []
        for kind in ("intraday", "eod"):
            try:
                out += [e["symbol"] for e in SCORE.top(kind, 10)["top"]]
            except Exception:
                pass
        return out

    def top10():
        return _ranked("top10", _top10)

    def hits():
        try:
            s = S.latest_scan("intraday", M.now_ist().date().isoformat())
            return [h["symbol"] for h in S.hits(s["id"])] if s else []
        except Exception:
            return []
    RT.PRIO.update(paper=PAPER.open_symbols, top10=top10, hits=hits, universe=lambda: stream_priority())
    RT.install(log)
    _bg(RT.run, log=log)


def _broker_fill(u, log):
    BD.fill_today(priority(u), log=log)


def _deep_history(u, log):
    """Months of the broker's 1-minute history: background work (after 15:35, or while you are away)."""
    from . import cpu
    if BD.deep_history_due():
        with cpu.job("backfill.deep", "background"):
            BD.intraday_history(priority(u), log=log)
        BD.mark_deep_history()


def _train(log):
    from . import cpu
    with cpu.job("train.xai", "background"):
        XAI.train_due(log=log)


def _bg(fn, *a, **k):
    threading.Thread(target=fn, args=a, kwargs=k, daemon=True).start()


def run(log=print):
    S.init()
    LIVE.AN.STREAM_PRIORITY["fn"] = stream_priority
    from . import paper as PAPER
    LIVE.AN.STREAM_FIRST["fn"] = PAPER.open_symbols
    _start_feed(log)
    PAPER.start()                                # paper trades fill and close while the app is open
    _bg(LIVE.run, log=log)
    from . import marketcheck as MC
    _bg(MC.run, log=log)                         # Nifty's and VIX's daily candles, for the market condition
    u = D.universe()
    if D.need_bootstrap(u):
        log("panchasutra: first run, downloading price history for the filters (keep the app open, about 20-40 minutes)")
        D.bootstrap(u, log=log)
    if not S.scans("eod", 1):
        _bg(SC.run_quiet, "eod", log=log, refresh=False)
    # the SHAP explanation models (trained if missing or a week old) and the broker's deep history wait for a
    # background window: after 15:35, or while you are away from the computer (ps/cpu.background_allowed)
    st = {"done": set(), "filled_day": None, "eod_tried": 0.0, "u_day": M.now_ist().date(), "u": u,
          "train_due": True, "deep_due": True}
    while True:
        try:
            tick(st, M.now_ist(), log)
        except Exception as e:
            STATE["last_error"] = str(e)[:200]
            log(f"panchasutra scheduler: {e}")
        time.sleep(5)


def tick(st, now, log=print, clock=time.time):
    """One pass of the scheduler loop (every 5 s): start whatever is due at `now`."""
    if now.date() != st["u_day"]:                  # a new day: the stock lists may have changed (refreshed weekly)
        st["u_day"], st["done"] = now.date(), set()
        st["u"] = D.universe()
    u = st["u"]
    # once a day, as soon as the broker is live after the open: today's candles so far from its history
    if (st["filled_day"] != now.date() and M.is_trading_day(now.date()) and now.hour * 60 + now.minute >= 9 * 60 + 16
            and LIVE.active() and BD.STATE["running"] is False):
        st["filled_day"] = now.date()
        _bg(_broker_fill, u, log)
    if st.get("symbols_day") != now.date() and now.hour >= 8:      # once a day: renamed or missing stocks
        st["symbols_day"] = now.date()
        from . import symbols as SYM
        _bg(SYM.daily, log=log)
    if st.get("train_due") or st.get("deep_due"):
        from . import cpu
        if cpu.background_allowed(now=now):
            if st.get("train_due"):
                st["train_due"] = False
                _bg(_train, log)
            if st.get("deep_due") and LIVE.active():   # the deep history comes from your broker
                st["deep_due"] = False
                _bg(_deep_history, u, log)
    STATE["next_intraday"] = _next_slot(now)
    slot = _slot(now) if M.is_trading_day(now.date()) else None
    if slot and slot not in st["done"] and now.second >= _grace() and _sealed(now):   # the candle that closed on the mark has sealed
        st["done"].add(slot)
        _bg(SC.run_quiet, "intraday", log=log)
    if _eod_due(now) and not SC.RUNNING["eod"] and clock() - st["eod_tried"] > EOD_RETRY:
        st["eod_tried"] = clock()                  # a failed run (network down, say) is retried later, not every 5 s
        SC.run_now("eod", log=log)
        STATE["last_error"] = None
        _bg(_models, log)


def _models(log=print):
    """After the end-of-day scan: retrain a model that is a week old; otherwise check whether the market has drifted
    away from what it was trained on (self-healing retrains it then)."""
    from . import cpu
    from . import heal as HEAL
    with cpu.job("train.xai", "background"):
        XAI.train_due(log=log)
    for kind in XAI.KINDS:
        try:
            HEAL.check_drift(kind, log=log)
        except Exception as e:
            log(f"panchasutra: drift check for {kind} failed: {e}")
