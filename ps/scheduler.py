"""When the scans run: the intraday scan at every interval mark (Settings > Scans: every 1, 3, 5, 10, 15, 30 or 60
minutes, 5 by default) from 09:15 plus the interval to 15:30 IST on trading days, a few seconds after the mark once
the candle that closed on it has sealed, unless intraday scanning is switched off; and the
EOD scan once after the EOD time (16:15 IST by default). On the first start it downloads the price history the
filters need, then runs an EOD scan on it so the screen has results straight away."""
import datetime as dt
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


OPEN_M, CLOSE_M = 9 * 60 + 15, 15 * 60 + 30


def every():
    """Minutes between intraday scans (Settings > Scans)."""
    try:
        e = int(SC.settings().get("intraday_every", 5))
    except (TypeError, ValueError):
        e = 5
    return e if e in SC.EVERY else 5


def scanning_on():
    """Intraday scanning is switched on (the Intraday screen, the status bar, the tray and Settings all show it)."""
    return SC.settings().get("intraday_on", True) is not False


def _slot(now, step=None):
    step = step or every()
    m = now.hour * 60 + now.minute
    if not (OPEN_M + step <= m <= CLOSE_M) or (m - OPEN_M) % step:
        return None
    return now.strftime("%Y-%m-%d %H:%M")


def _next_slot(now, step=None):
    step = step or every()
    m = now.hour * 60 + now.minute
    if not M.is_trading_day(now.date()) or m > CLOSE_M:
        return None
    nxt = OPEN_M + max(1, (m - OPEN_M) // step + 1) * step
    if nxt > CLOSE_M:
        return None
    return f"{nxt // 60:02d}:{nxt % 60:02d}"


def set_scanning(on, now=None):
    """Switch intraday scanning on or off (remembered between runs). Off: no scheduled intraday scans and no
    notifications; prices, charts, paper trading, the 15:20 close and the end-of-day scan carry on, and Run now works."""
    now = now or M.now_ist()
    SC.save_settings({"intraday_on": bool(on), "intraday_off_day": None if on else now.date().isoformat()})
    from . import events as EV
    EV.publish("intraday_switch", {"on": bool(on)})
    return {"on": bool(on), "every": every()}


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


TF_MIN = {"m1": 1, "m3": 3, "m5": 5, "m10": 10, "m15": 15, "m30": 30, "h1": 60}
LAST = {"day": None, "keys": None, "ver": None, "id": None}   # what the last full intraday scan read


def closed_keys(now, tfs):
    """For each intraday timeframe, how many of today's candles (anchored at 09:15) have closed at `now`. A scan
    with the same keys as the last one would read the same candles."""
    m = now.hour * 60 + now.minute - (9 * 60 + 15)
    out = {}
    for tf in tfs:
        k = TF_MIN.get(tf)
        if k is None:
            continue
        out[tf] = -(-375 // k) if m >= 375 else max(0, m // k)      # at 15:30 the day's short last candle closes too
    return out


def _data_ver():
    """Anything besides the clock that changes what a scan reads: settings, your screeners, filled-in candles."""
    from . import heal as HEAL
    from . import userfilters as UF
    try:
        uf = UF.FILE.stat().st_mtime_ns if UF.FILE.exists() else 0
    except Exception:
        uf = 0
    return (SC.settings_version(), uf, HEAL.FILL_VER["n"], BD.STATE.get("done_at"))


def _intraday(now, log=print):
    """The intraday scan at a mark. Only when at least one filter has a candle that closed since the last full scan
    (or something it reads changed) does it scan; otherwise the last scan is carried forward (design D7): at a
    5-minute interval two marks in three see no new 15-minute candle."""
    from . import cpu
    try:
        fl = [f for f in SC.filters() if f["scan"] == "intraday"]
        keys, ver = closed_keys(now, {SC._base_tf(f) for f in fl}), _data_ver()
        prev = S.latest_scan("intraday", now.date().isoformat())
        same = (LAST["day"] == now.date() and LAST["keys"] == keys and LAST["ver"] == ver and prev is not None
                and LAST["id"] is not None and not SC.settings().get("early_forming"))
        if same:
            src = S.latest_scan("intraday", now.date().isoformat())
            at = (src.get("as_of") or "")[11:16]
            names = sorted({f["timeframe"] for f in fl}, key=lambda t: TF_MIN.get(SC._base_tf({"timeframe": t}), 99))
            with cpu.job("scan.intraday.carry", "periodic", full_speed=True):
                r = SC.carry("intraday", src, f"carried from {at} (no new {' or '.join(names)} candle)", now)
            log(f"panchasutra: intraday scan carried forward: {r}")
            return r
        with cpu.job("scan.intraday", "periodic", full_speed=True):     # scans run at full speed in every mode
            r = SC.run_quiet("intraday", log=log)
        if isinstance(r, dict) and r.get("id"):
            LAST.update(day=now.date(), keys=keys, ver=ver, id=r["id"])
            _notify(r["id"], fl, log)
        return r
    except Exception as e:
        log(f"panchasutra: intraday scan failed: {e}")
        return {"error": str(e)[:200]}


def _email(what, now, log=print, stage="", note=""):
    """The PC's part of the daily email (Settings > Email): a status at each end-of-day attempt, the summary after the
    scan. The relay sends at most one summary a day, so the PC and the cloud never both send."""
    try:
        from . import eod_once as EO
        rel = EO.pc_relay()
        if rel is None:
            return
        date = now.date().isoformat()
        if what == "status":
            rel.status(date, stage, note)
            return
        from . import report as REP
        u = D.universe()
        have, total, _ = D.eod_coverage(sorted(set(u["cash"])), now.date())
        pct = float(SC.settings().get("eod_fresh_pct", 95.0))
        rep = REP.build(REP.gather(now.date(), "pc", (have, total), "your broker or NSE, then Yahoo",
                                   partial=not (total and 100.0 * have / total >= pct)))
        r = rel.summary(date, rep)
        log("panchasutra: daily email " + ("sent" if r.get("sent") else "already sent today"))
    except Exception as e:
        log(f"panchasutra: daily email: {type(e).__name__}")


def _notify(scan_id, filters, log=print):
    """The scan's new hits today: one toast (ps/alerts.py)."""
    try:
        from . import alerts as AL
        from . import plan as PLAN
        AL.on_scan(scan_id, S.hits(scan_id), filters, plan=lambda sym, bias: PLAN.for_symbol(sym, "intraday", bias))
    except Exception as e:
        log(f"panchasutra: notifications: {e}")


def eod_done(day):
    """The day's end-of-day scan is saved. One made before the close (you pressed Run now, or the app's first run) read
    candles that were still forming, and one in the first minutes after it Yahoo's prices of 15 minutes ago: neither counts."""
    s = S.latest_scan("eod", day.isoformat())
    if not s or s.get("started") is None:
        return bool(s)
    return float(s["started"]) >= dt.datetime.combine(day, dt.time(15, 45), tzinfo=M.IST).timestamp()


def _eod_due(now):
    hh, mm = (int(x) for x in SC.settings()["eod_time"].split(":"))
    at = max(hh * 60 + mm, D.CLOSE_KNOWN)            # never before the closing prices are out, whatever the setting says
    return M.is_trading_day(now.date()) and now.hour * 60 + now.minute >= at and not eod_done(now.date())


def missed_evening(now):
    """The last session whose end-of-day scan was never made (the app was closed that evening), when now is a good time
    to make up for it: outside market hours, before today's own scan is due. None otherwise."""
    if M.is_trading_day(now.date()) and now.hour * 60 + now.minute >= 9 * 60:
        return None
    d = now.date()
    for _ in range(12):
        d -= dt.timedelta(days=1)
        if M.is_trading_day(d):
            break
    else:
        return None
    last = S.latest_scan("eod")
    if not last or eod_done(d) or str(last.get("as_of") or "")[:10] > d.isoformat():
        return None                                      # nothing scanned yet: the first run's own work
    return d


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
    from . import cpu
    with cpu.job("backfill.today", "periodic"):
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
    from . import forecast as FO
    if FO.due():
        with cpu.job("train.five_day", "background"):
            FO.train(log=log)


def _bg(fn, *a, **k):
    threading.Thread(target=fn, args=a, kwargs=k, daemon=True).start()


def _tell_damaged(what, kept, log=print):
    log(f"panchasutra: the {what} file was damaged; {kept}")
    try:
        from . import heal as HEAL
        HEAL.event("file_damaged", f"the {what} file was damaged (a crash or a full disk can do that)", kept, level="repair")
    except Exception:
        pass


NO_HISTORY = "The price history could not be downloaded: Yahoo did not answer. It is tried again by itself."
NO_NET = "The stock list could not be downloaded. Is the internet connected? It is tried again every minute."


def _first_data(st, log=print):
    """The stock list and its price history, once: at the first start, or as soon after it as the internet allows. True when
    they are there."""
    u = st["u"] if st["u"]["cash"] else D.universe()
    if not u["cash"]:
        if STATE["last_error"] != NO_NET:
            log("panchasutra: no stock list yet (no internet?); trying again every minute")
        STATE["last_error"] = NO_NET
        return False
    st["u"] = u
    if STATE["last_error"] == NO_NET:
        STATE["last_error"] = None
    if D.need_bootstrap(u):
        log("panchasutra: first run, downloading price history for the filters (keep the app open, about 20-40 minutes)")
        D.bootstrap(u, log=log)
    if not D.have_any(u):
        STATE["last_error"] = NO_HISTORY
        return False
    if STATE["last_error"] == NO_HISTORY:
        STATE["last_error"] = None
    return True                                # with some of them the app works; the rest is fetched as it goes (tick)


def run(log=print):
    S.init()                                     # a damaged file is set aside: the app must start without it
    LIVE.AN.STREAM_PRIORITY["fn"] = stream_priority
    from . import paper as PAPER
    LIVE.AN.STREAM_FIRST["fn"] = PAPER.open_symbols
    _start_feed(log)
    try:
        PAPER.start()                            # paper trades fill and close while the app is open
    except Exception as e:                       # never at the cost of scans and prices
        STATE["last_error"] = f"paper trading could not start: {e}"[:200]
        log(f"panchasutra: paper trading could not start: {e}")
    _bg(LIVE.run, log=log)
    from . import marketcheck as MC
    _bg(MC.run, log=log)                         # Nifty's and VIX's daily candles, for the market condition
    u = D.universe()
    from . import changelog as CL
    _bg(CL.start_up)                             # your own scripts' change log, and its backup if you switched it on
    _bg(D.repair, log=log)                       # candles an earlier version rescaled by mistake, downloaded again
    # the SHAP explanation models (trained if missing or a week old) and the broker's deep history wait for a
    # background window: after 15:35, or while you are away from the computer (ps/cpu.background_allowed)
    _first_data({"u": u, "boot_at": 0.0}, log)
    if not S.scans("eod", 1) and D.have_any(D.universe()):
        _bg(SC.run_quiet, "eod", log=log, refresh=False)
    st = {"boot": not D.have_any(D.universe()), "boot_at": time.time(), "done": set(), "filled_day": None, "eod_tried": 0.0, "u_day": M.now_ist().date(), "u": u,
          "train_due": True, "deep_due": True}
    while True:
        try:
            tick(st, M.now_ist(), log)
        except Exception as e:
            STATE["last_error"] = str(e)[:200]
            log(f"panchasutra scheduler: {e}")
        time.sleep(5)


MARKS = ("boot_at", "eod_tried", "missed_tried", "missed_looked", "radar_looked")          # when something was last tried


def tick(st, now, log=print, clock=time.time):
    """One pass of the scheduler loop (every 5 s): start whatever is due at `now`."""
    t = clock()
    if t < st.get("ticked", t) - 60:               # the computer's clock was set back: a try "in the future" must not hold the next one up
        st.update({k: min(st[k], t) for k in MARKS if k in st})
    st["ticked"] = t
    if now.date() != st["u_day"]:                  # a new day: the stock lists may have changed (refreshed weekly)
        st["u_day"], st["done"] = now.date(), set()
        st["u"] = D.universe()
    if st.get("boot") and clock() - st.get("boot_at", 0.0) >= st.get("boot_wait", 60.0):       # the first start had no internet
        ok = _first_data(st, log)
        # the stock list is asked for every minute; a download that brought nothing, less and less often
        st.update(boot_at=clock(), boot_wait=60.0 if not st["u"]["cash"] else min(1800.0, 2 * st.get("boot_wait", 60.0)))
        if ok:
            st.update(boot=False, boot_wait=300.0)
            if not S.scans("eod", 1):
                _bg(SC.run_quiet, "eod", log=log, refresh=False)
    if st.get("boot"):
        return                                     # nothing below can work without stocks
    if "boot_at" in st and clock() - st["boot_at"] >= st.get("boot_wait", 300.0):           # stocks the first download missed
        st.update(boot_at=clock(), boot_wait=min(3600.0, 2 * st.get("boot_wait", 300.0)))
        if D.need_bootstrap(st["u"]) and not D.STATE.get("running"):
            _bg(D.bootstrap, st["u"], log=log)
    u = st["u"]
    # once a day, as soon as the broker is live after the open: today's candles so far from its history
    # (cut short by a new login or a dropped connection: it goes on with the stocks still missing)
    again = BD.STATE.get("retry_at")
    if ((st["filled_day"] != now.date() or (again and clock() >= again)) and M.is_trading_day(now.date()) and now.hour * 60 + now.minute >= 9 * 60 + 16
            and LIVE.active() and BD.STATE["running"] is False):
        st["filled_day"] = now.date()
        BD.STATE["retry_at"] = None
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
    if clock() - st.setdefault("radar_looked", clock()) > 120 and not SC.RUNNING["eod"]:      # not in the first two minutes: the start has enough to do
        st["radar_looked"] = clock()
        _bg(_radar, log)
        _bg(_nse2000, log)
    st_ = SC.settings()
    if (st_.get("intraday_on") is False and st_.get("intraday_auto_on") and M.is_trading_day(now.date())
            and now.hour * 60 + now.minute >= OPEN_M and (st_.get("intraday_off_day") or "") < now.date().isoformat()):
        set_scanning(True, now)                    # "turn back on at the next market open"
        log("panchasutra: intraday scanning is back on for today's session")
    on = scanning_on()
    STATE["next_intraday"] = _next_slot(now) if on else None
    STATE["intraday_on"] = on
    slot = _slot(now) if M.is_trading_day(now.date()) and on else None
    if slot and slot not in st["done"] and now.second >= _grace() and _sealed(now):   # the candle that closed on the mark has sealed
        st["done"].add(slot)
        _bg(_intraday, now, log)
    if clock() - st.get("missed_looked", 0.0) > 60 and not SC.RUNNING["eod"]:
        st["missed_looked"] = clock()
        day = missed_evening(now)
        if day and st.get("missed_day") != day and clock() - st.get("missed_tried", 0.0) > EOD_RETRY:
            st["missed_tried"] = clock()
            log(f"panchasutra: the end-of-day scan of {day} was missed (the app was closed); making it now")
            from . import cpu
            with cpu.job("scan.eod", "periodic", full_speed=True):
                r = SC.run_now("eod", log=log, session=day)
            if r.get("id") and eod_done(day):
                st["missed_day"] = day
    if _eod_due(now) and not SC.RUNNING["eod"] and clock() - st["eod_tried"] > EOD_RETRY:
        st["eod_tried"] = clock()                  # a failed run (network down, say) is retried later, not every 5 s
        from . import cpu
        _bg(_email, "status", now, log, stage="starting")
        try:
            with cpu.job("scan.eod", "periodic", full_speed=True):
                SC.run_now("eod", log=log)
        except SC.NotOutYet as e:
            _bg(_email, "status", now, log, stage="waiting for data", note=str(e)[:200])
            raise
        _bg(_email, "summary", now, log)
        _bg(_setups, log)
        STATE["last_error"] = None
        _bg(_models, log)


def _setups(log=print):
    """After the end-of-day scan: your own trade setups and indicators, checked on every stock (STOCKS IN RADAR)."""
    from . import radar as RADAR
    RADAR.after_close(log=log)


def _radar(log=print):
    """Now and then: a setup or an indicator whose list is out of date (a missed evening, an update of the app)."""
    try:
        from . import radar as RADAR
        RADAR.look(log=log)
    except Exception as e:
        log(f"panchasutra: stocks in radar: {e}")


def _nse2000(log=print):
    """Now and then: the evening's file for the NSE cash 2000 list, once you have switched it on (ps/nse2000.py)."""
    try:
        from . import nse2000 as N2
        N2.starter(log) or N2.look(log=log)
        N2.let_go()
    except Exception as e:
        log(f"panchasutra: NSE cash 2000: {e}")


def _models(log=print):
    """After the end-of-day scan: retrain a model that is a week old; otherwise check whether the market has drifted
    away from what it was trained on (self-healing retrains it then)."""
    from . import cpu
    from . import heal as HEAL
    with cpu.job("train.xai", "background"):
        XAI.train_due(log=log)
    from . import forecast as FO
    if FO.due():
        with cpu.job("train.five_day", "background"):
            FO.train(log=log)
    for kind in XAI.KINDS:
        try:
            HEAL.check_drift(kind, log=log)
        except Exception as e:
            log(f"panchasutra: drift check for {kind} failed: {e}")
