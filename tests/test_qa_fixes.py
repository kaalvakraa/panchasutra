"""Regression tests for the faults found in the QA pass after the relay and the Pine trade setups: each failed before its fix."""
import base64
import datetime as dt
import hashlib
import http.client
import importlib.util
import io
import json
import sys
import threading
import time
import urllib.error
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import app
import engine
from helpers import walk
from lab import bars as B
from lab import demand as DEMAND
from lab import prices as AN
from lab import secure
from lab import swing_live as SW
from ps import about as AB
from ps import adjust as ADJ
from ps import api as API
from ps import brokerdata as BD
from ps import changelog as CL
from ps import chartprefs as CP
from ps import connectors as CONN
from ps import data as D
from ps import forecast as FO
from ps import indicators as I
from ps import ledger as LED
from ps import notes as NOTES
from ps import paper as PAPER
from ps import pine as P
from ps import pinestore as STORE
from ps import plan as PLAN
from ps import report as REP
from ps import scanner as SC
from ps import scheduler as SCH
from ps import setups as SU
from ps import store as S
from ps import userfilters as UF
from ps.feed import chartdata as CD
from sm import market as M
from sx import live as SL
from sx import universe as U

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("strategy_relay_qa", ROOT / "tools" / "strategy-relay" / "relay.py")
relay = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(relay)


def ist(s):
    return pd.Timestamp(s).tz_localize(M.IST).to_pydatetime()


def stamped(df, h=9, m=15):
    return df.set_axis(df.index.tz_localize(M.IST) + pd.Timedelta(hours=h, minutes=m))


# ----------------------------------------------------------------------------- files
@pytest.mark.skipif(sys.platform != "win32", reason="only Windows refuses to replace an open file")
def test_a_save_waits_for_a_reader_instead_of_failing(tmp_path, monkeypatch):
    monkeypatch.setattr(NOTES, "FILE", tmp_path / "notes.json")
    NOTES.save({"symbol": "TCS", "text": "one"})
    engine.write_private(tmp_path / "engine.json", "a")
    held = [open(tmp_path / "calls.json", "rb"), open(tmp_path / "engine.json", "rb")]     # another request, and the app, are reading
    threading.Timer(0.2, lambda: [f.close() for f in held]).start()
    assert NOTES.save({"symbol": "TCS", "text": "two"})["text"] == "two"
    engine.write_private(tmp_path / "engine.json", "b")
    assert (tmp_path / "engine.json").read_text() == "b"


def test_settings_are_never_half_written(tmp_path, monkeypatch):
    monkeypatch.setattr(SC, "SETTINGS", tmp_path / "settings.json")
    SC.save_settings({"eod_time": "17:05"})
    real = Path.write_text

    def cut(self, text, *a, **k):
        real(self, text[:len(text) // 2], *a, **k)
        raise OSError("the app was closed")
    monkeypatch.setattr(Path, "write_text", cut)
    with pytest.raises(OSError):
        SC.save_settings({"seal_grace": 30})
    monkeypatch.setattr(Path, "write_text", real)
    SC._SET.update(d=None, key=None)
    assert SC.settings()["eod_time"] == "17:05"


def test_a_candle_file_cut_short_is_made_again(tmp_path, monkeypatch):
    monkeypatch.setattr(B, "ROOT", tmp_path)
    df = stamped(walk(60))
    monkeypatch.setattr(D, "_download", lambda s, tf, r: df)
    assert D.fetch("TORN", "1d", "5y")
    p = B.path("TORN", "1d")
    p.write_bytes(p.read_bytes()[:400])
    assert B.load("TORN", "1d") is None
    assert D.fetch("TORN", "1d", "5y") and len(B.load("TORN", "1d")) == 60
    assert [x.name for x in p.parent.iterdir()] == ["TORN.pkl"]                 # nothing left lying about


def test_a_classification_or_history_file_cut_short_does_not_stop_the_engine(tmp_path, monkeypatch):
    monkeypatch.setattr(U, "CLS", tmp_path / "classification.json")
    monkeypatch.setattr(U, "HIST", tmp_path)
    monkeypatch.setattr(U, "U", {**U.U, "list": {}})
    monkeypatch.setattr(U, "YAHOO", {})
    U.CLS.write_text('{"TCS": {"sec')
    (tmp_path / "2026-12-01.pkl").write_bytes(b"\x80\x04cut")
    monkeypatch.setattr(U, "nifty500", lambda: {})
    monkeypatch.setattr(app.threading, "Thread", lambda *a, **k: type("T", (), {"start": lambda self: None})())
    app.boot(scanner_only=True)
    U.build_history(log=lambda m: None)


# ----------------------------------------------------------------------------- one daily candle a day
def test_a_brokers_midnight_candles_do_not_double_the_days(tmp_path, monkeypatch):
    monkeypatch.setattr(B, "ROOT", tmp_path)
    w = walk(180)
    ADJ.save("NEWCO", "1d", stamped(w))
    rows = [[int(t.timestamp()), *r] for t, r in zip(w.index.tz_localize(M.IST), w.to_numpy().tolist())]
    BD.daily_history(["NEWCO"], history=lambda s, tf, a, b: rows, budget=(1000, 1000), now=ist("2024-12-01"), log=lambda m: None)
    assert len(D._load("NEWCO", "1d")) == 180
    stamped(w, 0, 0).pipe(lambda x: pd.concat([x, stamped(w)])).sort_index().to_pickle(B.path("OLD", "1d"))      # stored doubled by an earlier version
    assert len(D._load("OLD", "1d")) == 180
    x = D._load("NEWCO", "1d")
    FO.panel([f"S{i}" for i in range(35)] + ["NEWCO"], loader=lambda s: pd.concat([x, x.set_axis(x.index - pd.Timedelta(days=400))]).sort_index() if s == "NEWCO" else stamped(walk(400, seed=1)))


def test_a_brokers_weeks_and_months_start_on_the_right_day(monkeypatch):
    broker = type("Kite", (), {"id": "zerodha", "name": "Zerodha", "history_tfs": ("1d",), "history_span": {"1d": 4000}})
    monkeypatch.setattr("lab.prices.history_broker", lambda: broker)
    monkeypatch.setattr("lab.prices.enabled", lambda: True)
    monkeypatch.setitem(app.AN.STATUS, "state", "live")
    days = pd.bdate_range("2026-11-23", "2026-12-11", tz=M.IST)
    rows = [[int(t.timestamp()), 100 + i, 101 + i, 99 + i, 100 + i, 10] for i, t in enumerate(days)]
    now = ist("2026-12-11 18:00").timestamp()
    wk, _ = CD.candles("QAWEEK", "1wk", now=now, fetch=lambda *a: rows)
    mo, _ = CD.candles("QAWEEK", "1mo", now=now, fetch=lambda *a: rows)
    assert wk["open"].tolist() == [100, 105, 110] and wk["volume"].tolist() == [50, 50, 50]
    assert mo["volume"].tolist() == [60, 90]


# ----------------------------------------------------------------------------- the end-of-day scan
def _eod_scan(monkeypatch, at, started):
    monkeypatch.setattr(M, "holidays", lambda: set())
    monkeypatch.setattr(S, "latest_scan", lambda kind, day=None: {"id": 1, "started": ist(started).timestamp()})
    return SCH._eod_due(ist(at))


def test_a_scan_made_before_the_close_does_not_stand_in_for_the_evening_one(monkeypatch):
    monkeypatch.setattr(SC, "settings", lambda: {**SC.DEFAULTS})
    assert _eod_scan(monkeypatch, "2026-12-16 16:20", "2026-12-16 11:00")
    assert not _eod_scan(monkeypatch, "2026-12-16 16:20", "2026-12-16 16:15")


@pytest.mark.parametrize("at,kept", [("2026-12-16 11:00", False), ("2026-12-16 16:15", True)])
def test_a_scan_before_the_close_writes_no_signals_of_the_day(monkeypatch, at, kept):
    flt = [{"id": 8, "name": "x", "title": "Any", "bias": "bull", "scan": "eod", "universe": "nse_cash", "timeframe": "1d", "in_score": True,
            "enabled": True, "all": [{"field": "d.close", "op": ">", "ref": 0}]}]
    monkeypatch.setattr(SC, "filters", lambda all_=False: flt)
    seen = []
    monkeypatch.setattr(LED, "record", lambda *a, **k: seen.append(a) or 1)
    S.init()
    d = pd.DataFrame({"close": [5.0], "rvol": [1.0]}, index=pd.DatetimeIndex(["2026-12-16"]))
    SC.scan("eod", frames_fn=lambda s, t: {"d": d}, universe={"cash": ["A"], "fno": []}, today=dt.date(2026, 12, 16), now=ist(at))
    assert bool(seen) is kept


# ----------------------------------------------------------------------------- the signal ledger
def _signal(**kw):
    return {"kind": "eod", "entry": 100.5, "stop": 95.5, "target": 108.0, "direction": "long", "day": "2026-11-03", "symbol": "X", "qty": 100,
            "bar_close": None, "bar_time": None, "price": 100.0, **kw}


def test_a_plan_entered_on_a_gap_counts_from_the_price_it_got(monkeypatch):
    idx = pd.date_range("2026-11-03 09:15", periods=3, freq="D", tz=M.IST)
    b = pd.DataFrame({"open": [100, 104, 108], "high": [100, 105, 109], "low": [99, 103.5, 107], "close": [100, 104.5, 108.5], "volume": 1.0}, index=idx)
    monkeypatch.setattr(LED, "_bars", lambda s, tf: b)
    r = LED._resolve_plan(_signal(), dt.date(2026, 11, 20), ist("2026-11-20 18:00"))
    assert r["result"] == "target" and 0.6 < r["r"] < 0.8                      # bought at 104, not at 100.5: 4 points of a 5 point risk
    down = b.assign(open=[100, 96, 92], high=[101, 96.5, 93], low=[100, 95, 91], close=[100, 95.5, 91.5])
    monkeypatch.setattr(LED, "_bars", lambda s, tf: down)
    r = LED._resolve_plan(_signal(direction="short", entry=99.5, stop=104.5, target=92.0), dt.date(2026, 11, 20), ist("2026-11-20 18:00"))
    assert r["result"] == "target" and 0.6 < r["r"] < 0.8


def test_an_outcome_is_not_settled_on_a_candle_still_forming(monkeypatch):
    idx = pd.date_range("2026-11-03 09:15", periods=2, freq="D", tz=M.IST)
    b = pd.DataFrame({k: [100.0, 107.0] for k in ("open", "high", "low", "close", "volume")}, index=idx)
    monkeypatch.setattr(LED, "_bars", lambda s, tf: b)
    assert LED._resolve_days(_signal(), 1, ist("2026-11-04 11:00")) is None
    assert LED._resolve_days(_signal(), 1, ist("2026-11-04 15:30"))["ret_pct"] == 7.0


# ----------------------------------------------------------------------------- plans and paper trades
def test_the_plan_follows_the_last_finished_candle(tmp_path, monkeypatch):
    monkeypatch.setattr(B, "ROOT", tmp_path)
    i = pd.date_range("2026-12-22 09:15", periods=75, freq="5min", tz=M.IST).append(pd.date_range("2026-12-23 09:15", periods=19, freq="5min", tz=M.IST))
    d = pd.DataFrame({"open": 100.0, "high": 102.0, "low": 98.0, "close": 100.0, "volume": 1.0}, index=i)
    d.iloc[-1] = [100, 100.1, 99.95, 100.05, 1]                                # 10:45, one minute old
    B.save("PLN", "5m", d)
    B.save("PLN", "1d", pd.DataFrame({"open": 100.0, "high": [105.0] * 20 + [101.0], "low": 95.0, "close": 100.0, "volume": 1.0},
                                     index=pd.date_range("2026-12-03 09:15", periods=21, freq="D", tz=M.IST)))
    monkeypatch.setattr(M, "now_ist", lambda: ist("2026-12-23 10:46"))
    assert PLAN.for_symbol("PLN", "intraday", "bull", {})["bar"] == "2026-12-23 10:30"
    assert PLAN.for_symbol("PLN", "eod", "bull", {})["bar"].startswith("2026-12-22")
    monkeypatch.setattr(M, "now_ist", lambda: ist("2026-12-23 15:31"))
    assert PLAN.for_symbol("PLN", "eod", "bull", {})["bar"].startswith("2026-12-23")


@pytest.fixture
def paper(tmp_path, monkeypatch):
    monkeypatch.setattr(PAPER, "DB", tmp_path / "paper.db")
    monkeypatch.setattr(PAPER, "PATH", tmp_path / "paper.json")
    monkeypatch.setitem(PAPER._STATE, "doc", None)
    PAPER._MARK.clear()
    clock, q = [ist("2026-12-23 10:00")], {}
    monkeypatch.setattr(M, "now_ist", lambda: clock[0])
    monkeypatch.setattr(PAPER, "_now", lambda: clock[0].timestamp())
    monkeypatch.setattr(PAPER, "broker_quote", lambda s, _checked=False: dict(q))
    monkeypatch.setattr(PAPER, "_make_live", lambda s: None)
    monkeypatch.setattr(PAPER, "_atr_for", lambda s, p: 2.0)
    monkeypatch.setattr(PAPER, "_slippage_for", lambda s: (0.0, "off"))

    def at(seconds, ltp, high, low):
        clock[0] += dt.timedelta(seconds=seconds)
        t = clock[0].timestamp()
        q.update(ltp=ltp, prev=100, high=high, low=low, open=100, t=t, recv=t, src="polled")
        PAPER.step()
        return PAPER._doc()["trades"][-1] if PAPER._doc()["trades"] else None
    yield at
    PAPER._conn().close()
    PAPER._STATE.update(conn=None, doc=None)


def test_a_trailing_stop_raised_past_the_price_exits_at_the_price(paper):
    paper(0, 100, 100.5, 99.5)
    PAPER.place({"symbol": "TCS", "side": "buy", "qty": 10, "stop": 96})
    paper(1, 100, 100.5, 99.5)
    t = paper(240, 104, 130, 99.5)                    # too short a sleep to ask for candles: up to 130 and back to 104 meanwhile
    assert t["stop"] > 120 and t["status"] == "open"
    t = paper(1, 104.1, 130, 99.5)
    assert t["status"] == "closed" and t["exit_price"] == 104.1                # nobody could have sold at 125


def test_a_refused_settings_change_changes_nothing(paper):
    with pytest.raises(ValueError):
        PAPER.set_settings({"capital": 500000, "risk_pct": 99})
    assert PAPER.settings()["capital"] == 100000.0


# ----------------------------------------------------------------------------- numbers of deleted scripts
@pytest.fixture
def scripts(tmp_path, monkeypatch):
    monkeypatch.setattr(CL, "LOG", tmp_path / "log.jsonl")
    monkeypatch.setattr(CL, "CONF", tmp_path / "conf.json")
    monkeypatch.setattr(CL, "RSENT", tmp_path / "relay_sync.json")
    monkeypatch.setattr(STORE, "FILE", tmp_path / "pine.json")
    monkeypatch.setattr(UF, "FILE", tmp_path / "my_screeners.json")
    monkeypatch.setattr(SU, "FILE", tmp_path / "setups.json")
    monkeypatch.setattr(CP, "FILE", tmp_path / "prefs.json")
    monkeypatch.setattr(SC, "SETTINGS", tmp_path / "settings.json")
    return tmp_path


def test_a_new_script_never_takes_over_a_deleted_ones_number(scripts):
    cond = [{"field": "d.close", "op": ">", "ref": 1}]
    old = UF.save({"title": "Old", "all": cond})["id"]
    SC.save_settings({"disabled": [old]})
    UF.delete(old)
    new = UF.save({"title": "New", "all": cond})["id"]
    assert new != old and next(f for f in SC.filters(all_=True) if f["id"] == new)["enabled"]
    one = STORE.post("/api/ps/pine/save", {"name": "A", "code": P.PS.EXAMPLE})["id"]
    SU._save(one, {"summary": {"n": 99}})
    CP.save({"pine_set": {str(one): {"inputs": {"Breakout length": 50}}}})
    STORE.post("/api/ps/pine/delete", {"id": one})
    two = STORE.post("/api/ps/pine/save", {"name": "B", "code": P.PS.EXAMPLE})["id"]
    assert SU.listing()["setups"][0]["result"] is None and SU.inputs(two) == {}


# ----------------------------------------------------------------------------- the change log and the relay, the app's side
def _on(monkeypatch):
    monkeypatch.setattr(CL, "relay_cfg", lambda: {"url": "https://relay.example.com/", "key": "k"})
    monkeypatch.setattr(CL.threading, "Thread", lambda target, daemon=True: type("T", (), {"start": lambda self: None})())
    CL.told()


def test_a_big_backlog_goes_in_posts_the_relay_can_take(scripts, monkeypatch):
    _on(monkeypatch)
    for i in range(60):
        CL.note("indicator", "saved", i, f"I{i}", "अ" * 20_000)
    posts = []
    assert CL.relay_push(post=posts.append) == 60
    assert all(len(json.dumps(p)) < relay.MAX_BODY and len(p["changes"]) <= 10 for p in posts)     # 10 commits fit in one answer's time
    assert [c["n"] for p in posts for c in p["changes"]] == list(range(1, 61))


def test_something_made_while_a_push_ends_is_sent_too(scripts, monkeypatch):
    _on(monkeypatch)
    CL.note("strategy", "saved", 1, "A", "one")
    real, sent, late = CL.entries, [], [False]

    def entries():
        out = real()
        if sent and not late[0]:                       # the push has just looked for the last time
            late[0] = True
            CL.note("strategy", "saved", 2, "B", "two")
            assert CL.relay_push(post=sent.append) == 0          # what note() starts: a push is running already
        return out
    monkeypatch.setattr(CL, "entries", entries)
    CL.relay_push(post=sent.append)
    assert [c["name"] for p in sent for c in p["changes"]] == ["A", "B"]


def test_the_owners_backup_also_looks_once_more(scripts, monkeypatch):
    monkeypatch.setattr(CL.threading, "Thread", lambda target, daemon=True: type("T", (), {"start": lambda self: None})())
    monkeypatch.setitem(secure.PROTECT, "on", lambda: True)
    monkeypatch.setitem(secure.PROTECT, "fn", lambda b: b[::-1])
    monkeypatch.setitem(secure.PROTECT, "unfn", lambda b: b[::-1])
    late = []

    def gh(method, path, token, body=None):
        if path.endswith("CHANGELOG.md") and method == "PUT" and not late:
            late.append(1)
            CL.note("strategy", "saved", 2, "B", "two")
            assert CL.push(gh) == 0
            raise ValueError("the last write failed")
        return {"private": True} if "/contents/" not in path else {}
    CL.set_up({"repo": "me/x", "token": "t"}, call=gh)
    CL.note("strategy", "saved", 1, "A", "one")
    CL.push(gh)
    assert CL.view()["waiting"] == 0


def test_one_change_the_relay_refuses_does_not_hold_up_the_rest(scripts, monkeypatch):
    monkeypatch.setattr(AB, "ROOT", scripts)
    (scripts / "relay.json").write_text(json.dumps({"url": "https://relay.example.com/", "key": "k"}))
    monkeypatch.setattr(CL.threading, "Thread", lambda target, daemon=True: type("T", (), {"start": lambda self: None})())
    CL.told()
    for i, name in enumerate(["A", "bad", "C"], 1):
        CL.note("strategy", "saved", i, name, "x")
    got = []

    def urlopen(req, timeout=0):
        ch = json.loads(req.data)["changes"]
        if any(c["name"] == "bad" for c in ch):
            raise urllib.error.HTTPError(req.full_url, 400, "bad", {}, io.BytesIO(b'{"refused": true}'))
        got.extend(c["name"] for c in ch)
        return type("R", (), {"read": lambda s: b"{}", "__enter__": lambda s: s, "__exit__": lambda *a: False})()
    monkeypatch.setattr(CL.urllib.request, "urlopen", urlopen)
    CL.relay_push()
    assert got == ["A", "C"] and CL.view()["shared_waiting"] == 0 and CL._rstate()["refused"] == [2]


def test_after_a_part_answer_only_the_rest_is_sent_again(scripts, monkeypatch):
    _on(monkeypatch)
    for i in range(3):
        CL.note("strategy", "saved", i, f"S{i}", "x")
    assert CL.relay_push(post=lambda p: {"ok": False, "committed": 1}) == 1 and CL.RELAY_STATE["shared_error"]
    posts = []
    CL.relay_push(post=posts.append)
    assert [c["name"] for c in posts[0]["changes"]] == ["S1", "S2"]


@pytest.mark.parametrize("content", ['{"install": "ab", "sent": null}', '{"install": "ab", "sent": "many"}', "[1]", "{cut"])
def test_a_damaged_sync_file_does_not_break_the_screen_or_the_sharing(scripts, monkeypatch, content):
    _on(monkeypatch)
    CL.note("strategy", "saved", 1, "A", "x")
    CL.RSENT.write_text(content)
    assert CL.view()["shared_waiting"] == 1 and CL.relay_push(post=lambda p: None) == 0        # that the notice was read is lost too: shown again
    CL.told()
    assert CL.relay_push(post=lambda p: None) == 1


def test_a_damaged_log_loses_only_the_damaged_line(scripts, monkeypatch):
    CL.note("strategy", "saved", 1, "A", "x")
    with CL.LOG.open("ab") as f:
        f.write(b'5\n{"n": 9}\n' + '{"n": 2, "name": "अ'.encode()[:-1])          # the computer went off in the middle of a letter
    assert CL.note("strategy", "saved", 2, "B", "y")["n"] == 2
    assert [e["name"] for e in CL.entries()] == ["A", "B"]


# ----------------------------------------------------------------------------- the relay's side
class GitHub:
    def __init__(self):
        self.private, self.files, self.commits, self.left = True, {}, [], 10 ** 9

    def __call__(self, method, path, token, body=None):
        if "/contents/" not in path:
            return {"private": self.private}
        f = path.split("/contents/")[1]
        if method == "GET":
            if f not in self.files:
                return {}
            raw = self.files[f].encode()
            return {"sha": hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest(), "content": base64.b64encode(raw).decode()}
        if self.left <= 0 and "CHANGELOG" not in f:
            raise RuntimeError("GitHub is busy")
        self.left -= 1
        self.commits.append(f)
        if method == "DELETE":
            del self.files[f]
        else:
            self.files[f] = base64.b64decode(body["content"]).decode()
        return {}


def change(n=1, **kw):
    return {"n": n, "time": 1700000000, "kind": "strategy", "action": "added", "id": str(n), "name": f"S{n}", "version": 1, "content": f"code {n}", **kw}


def hand(gh, *changes):
    return relay.handle({"install": "a1", "changes": list(changes)}, gh=gh, repo="me/qa", token="t")


@pytest.fixture(autouse=True)
def _fresh_relay():
    relay._REPO_PRIVATE.clear()


def test_a_post_sent_twice_is_committed_once():
    gh = GitHub()
    hand(gh, change(1), change(2))
    n, log = len(gh.commits), gh.files["installs/a1/CHANGELOG.md"]
    assert hand(gh, change(1), change(2))[0] == 200
    assert len(gh.commits) == n and gh.files["installs/a1/CHANGELOG.md"] == log


def test_the_relay_says_how_far_it_got():
    gh = GitHub()
    gh.left = 2
    status, body = hand(gh, change(1), change(2), change(3))
    assert status == 200 and body == {"ok": False, "committed": 2}
    assert "S2" in gh.files["installs/a1/CHANGELOG.md"] and "S3" not in gh.files["installs/a1/CHANGELOG.md"]
    gh.left = 0
    with pytest.raises(RuntimeError):
        hand(gh, change(4))


def test_a_renamed_script_leaves_no_copy_under_its_old_name(scripts, monkeypatch):
    _on(monkeypatch)
    gh = GitHub()
    CL.note("strategy", "saved", 7, "First name", "x")
    CL.relay_push(post=lambda p: relay.handle(p, gh=gh, repo="me/qa", token="t")[1])
    CL.note("strategy", "saved", 7, "Second name", "x")
    CL.relay_push(post=lambda p: relay.handle(p, gh=gh, repo="me/qa", token="t")[1])
    assert [f.split("/")[-1] for f in gh.files if f.endswith(".pine")] == ["second-name-7.pine"]


def test_a_repository_made_public_later_is_noticed(monkeypatch):
    gh, clock = GitHub(), [1000.0]
    monkeypatch.setattr(relay.time, "monotonic", lambda: clock[0])
    assert hand(gh, change(1))[0] == 200
    gh.private = False
    clock[0] += 3600
    assert hand(gh, change(2))[0] == 500 and "installs/a1/strategies/s2-2.pine" not in gh.files


def test_odd_keys_names_and_kinds_are_answered_not_crashed_on():
    assert not relay.authorized({"HTTP_X_APP_KEY": "clé"}, "right")
    assert hand(GitHub(), change(kind=["strategy"]))[0] == 400
    assert hand(GitHub(), change(name="  "))[0] == 200                        # a script without a name must not block the queue for ever


# ----------------------------------------------------------------------------- Pine Script
C5 = [{"time": 1750000000 + 300 * i, "open": 100 + i % 7, "high": 103 + i % 7, "low": 98 + i % 7, "close": 101 + (i * 3) % 7, "volume": 1000 + i} for i in range(60)]


def pine(body, tf="5m"):
    r = P.run('//@version=5\nindicator("x")\n' + body, C5, tf, "TCS")
    json.dumps(r, allow_nan=False)                                             # the chart has to be able to read the answer
    return r


def last(body, tf="5m"):
    r = pine(body, tf)
    assert r["ok"], r
    return r["plots"][0]["data"][-1]


def test_var_inside_a_function_keeps_its_value():
    assert last("count() =>\n    var int c = 0\n    c := c + 1\n    c\nplot(count())") == 60
    assert last("count() =>\n    var int c = 0\n    c := c + 1\n    c\na = count()\nb = count()\nplot(a + b)") == 120        # each call has its own
    own = "own(src, n) =>\n    var float e = na\n    e := na(e) ? src : e + 2 / (n + 1) * (src - e)\n    e\n"
    assert last(own + "plot(own(close, 9))") == pytest.approx(last("plot(ta.ema(close, 9))"), abs=1e-5)


def test_a_loop_counts_down_with_a_step():
    assert last("s = 0\nfor i = 6 to 0 by 2\n    s := s + i\nplot(s)") == 12
    assert last("s = 0\nfor i = 0 to 6 by 2\n    s := s + i\nplot(s)") == 12


def test_the_charts_timeframe_reads_as_in_pine():
    assert last("plot(timeframe.multiplier)", "15m") == 15 and last('plot(timeframe.period == "60" ? 1 : 0)', "60m") == 1
    assert last('plot(timeframe.period == "D" ? timeframe.multiplier : 0)', "1d") == 1


@pytest.mark.parametrize("body", ["plot(1e308 * 10)", "hline(1e308 * 10)\nplot(close)", "plot(close, linewidth = 1e308 * 10)", "plot(ta.sma(close, 1e308 * 10))",
                                  "plot(close[1e308 * 10])", "plot(math.round(1e308 * 10))"])
def test_endless_numbers_do_not_break_the_chart(body):
    pine(body)


@pytest.mark.parametrize("body", ["plot(math.pow(10, 5000000))", "x = 10\nfor i = 0 to 24\n    x := x * x\nplot(x)", 's = "aaaa"\nfor i = 0 to 26\n    s := s + s\nplot(close)'])
def test_numbers_and_texts_cannot_grow_until_the_app_freezes(body):
    t0 = time.time()
    P.run('//@version=5\nindicator("x")\n' + body, C5[:1], "5m")
    assert time.time() - t0 < 1


def test_words_in_a_title_are_not_code():
    assert P.check('//@version=5\nindicator("Supertrend strategy (ATR)")\nplot(close)') == []
    assert P.check('//@version=5\nindicator("x")\na = input.bool(true, "switch to line.new")\nplot(close)') == []
    assert P.check('//@version=5\nindicator("x")\nrequest.financial(1, 2, 3)\nplot(close)')
    assert P.check('//@version=5\nindicator("x")\nplot(' + "(" * 3000 + "1" + ")" * 3000 + ")") == ["the script is nested too deeply"]


def _day(step):
    t0 = int(dt.datetime(2026, 12, 16, 3, 45, tzinfo=dt.timezone.utc).timestamp())
    return [{"time": t0 + m * 60, "open": 100 + m / 10, "high": 100 + m / 10 + .2, "low": 100 + m / 10 - .05, "close": 100 + min(m + step, 375) / 10, "volume": 10}
            for m in range(0, 375, step)]


@pytest.mark.parametrize("tf,step", [("1m", 1), ("3m", 3), ("5m", 5), ("10m", 10), ("15m", 15), ("30m", 30), ("60m", 60), ("2h", 120)])
def test_every_timeframe_is_squared_off_at_the_1515_price(tf, step):
    r = P.run('//@version=5\nstrategy("s")\nif bar_index == 1\n    strategy.entry("L", strategy.long)\n', _day(step), tf, "X", smart=False)
    t = r["strategy"]["trades"][0]
    assert t["reason"] == "15:15 square-off" and t["p_out"] == 136.0            # at 15:15 this stock stands at 136, at 15:30 at 137.5


def test_after_the_last_entry_time_no_signal_is_shown():
    r = P.run('//@version=5\nstrategy("s")\nif close > open\n    strategy.entry("L", strategy.long)\n', _day(5), "5m", "X", smart=False)
    assert r["strategy"]["state"]["state"] == "NONE"


# ----------------------------------------------------------------------------- your own screeners
@pytest.mark.parametrize("cond", [{"field": "d.close", "op": "between", "ref": 5}, {"field": "d.rsi_2p5", "op": ">", "ref": 5}, {"field": "d.close", "op": ">", "ref": [1, 2]},
                                  {"sequence": "d.close", "from": 1, "steps": 2, "direction": "rising"}, {"field": "d.close", "op": ">", "ref": float("nan")}])
def test_a_condition_that_would_stop_every_scan_is_refused(scripts, cond):
    with pytest.raises(ValueError):
        UF.save({"title": "x", "all": [cond]})


def test_settings_with_a_decimal_multiplier_still_work():
    assert I.is_param("supertrend_10_2p5") and I.is_param("bbu_20_2p5") and I.is_param("rsi_14") and not I.is_param("bbu_2p5_2")


# ----------------------------------------------------------------------------- the server
@pytest.fixture(scope="module")
def base():
    srv = app.Server(("127.0.0.1", 0), app.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()


def ask(port, path, raw=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    h = {"X-Requested-With": "marketlab", app.TOKEN_HEADER: app.TOKEN} if headers is None else headers
    c.request("GET" if raw is None else "POST", path, raw, h)
    r = c.getresponse()
    out = r.status, dict(r.getheaders()), r.read()
    c.close()
    return out


@pytest.mark.parametrize("raw", [b"[]", b"5", b'"x"', b"null", b"[" * 60000], ids=["list", "number", "text", "null", "deep"])
def test_a_body_that_is_not_an_object_is_a_bad_request(base, raw):
    assert ask(base, "/api/ps/client", raw)[0] == 400


@pytest.mark.parametrize("path", ["/api/ps/ledger/signals?filter_id=" + "9" * 25, "/api/ps/paper/charges?qty=1e400&entry=5&stop=4", "/api/ps/paper/charges?qty=1&entry=nan&stop=4",
                                  "/api/horizon?range=bad", "/api/sm/replay?date=", "/api/sm/replay?date=2026-12-23&m=x", "/api/sm/chart?tf=zz", "/api/chart?tf=zz",
                                  "/api/lab/trades?sym=TCS&strat=custom:abc"])
def test_a_page_address_with_a_wrong_value_is_a_bad_request(base, path):
    assert ask(base, path)[0] == 400


@pytest.mark.parametrize("path,body", [("/api/ps/pine/delete", {"id": None}), ("/api/ps/pine/run", {"id": [1]}), ("/api/ps/screeners/delete", {}), ("/api/ps/setups/test", {"id": [1]}),
                                       ("/api/ps/email", {"relay_url": 5})])
def test_a_missing_or_odd_number_is_a_bad_request(base, path, body):
    assert ask(base, path, json.dumps(body).encode())[0] == 400


def test_deeply_nested_scan_text_is_answered(base):
    code, _, out = ask(base, "/api/ps/screeners/parse", json.dumps({"text": "(" * 5000}).encode())
    assert code == 200 and json.loads(out)["ok"] is False
    assert ask(base, "/api/ps/screeners/save", json.dumps({"definition": "x"}).encode())[0] == 200


def test_removing_a_connector_that_is_not_there(monkeypatch, tmp_path):
    monkeypatch.setattr(CONN, "FILE", tmp_path / "connectors.json")
    assert CONN.remove(None)["connectors"] == []


def test_an_answer_never_holds_nan(base, monkeypatch):
    monkeypatch.setattr(app.SW, "summary", lambda: {"IS": float("nan"), "x": [np.float64("inf"), 1.5], "t": (1, None)})
    assert json.loads(ask(base, "/api/lab/swing")[2], parse_constant=lambda c: pytest.fail(c)) == {"IS": None, "x": [None, 1.5], "t": [1, None]}


def test_a_sector_with_a_newly_listed_stock_opens(monkeypatch):
    sec = next(x for x in U.SECTORS if x["name"] == "Energy")
    monkeypatch.setitem(U.U, "list", {"OLD": {}, "NEW": {}})
    monkeypatch.setitem(U.U, "cls", {s: {"sector": sec["sector"][0], "industry": "X"} for s in ("OLD", "NEW")})
    monkeypatch.setitem(U.U, "hist", {"OLD": pd.DataFrame({k: np.linspace(90, 100, 80) for k in ("close", "high", "volume")}, index=pd.bdate_range(end="2026-12-22", periods=80))})
    monkeypatch.setitem(SL.S, "stocks", {s: {"ltp": 105.0, "pct": 1.0} for s in ("OLD", "NEW")})
    monkeypatch.setattr(app.N, "sector", lambda *a, **k: [])
    monkeypatch.setattr(app, "_C", {})
    v = app.sector_view("Energy", "today")
    assert v["n"] == 2 and v["inside"]["above50"] == 1


def test_the_address_the_program_opens_is_signed_in(base):
    code, h, _ = ask(base, app.sign_in_url(base, "/panchasutra.html").split(str(base), 1)[1], headers={})
    assert code == 303 and h["Location"] == "/panchasutra.html"
    assert ask(base, "/api/ps/filters", headers={"Cookie": h["Set-Cookie"].split(";")[0]})[0] == 200


# ----------------------------------------------------------------------------- Market Lab's loop and the daily email
def test_the_swing_loop_rests_while_market_lab_is_open(monkeypatch):
    passes = []

    class Stop(BaseException):
        pass

    def count(now=None):
        passes.append(1)
        if len(passes) > 50:
            raise Stop
        return False

    def rest(s):
        raise Stop
    monkeypatch.setattr(SW, "build_due", count)
    monkeypatch.setattr(SW, "scan", lambda log: None)
    monkeypatch.setattr(SW, "time", type("T", (), {"sleep": staticmethod(rest), "time": staticmethod(time.time)}))
    monkeypatch.setitem(SW.STATE, "live", {"ok": 1})
    monkeypatch.setattr(SW, "_saved", lambda now: None)
    monkeypatch.setitem(DEMAND.STATE, "until", time.time() + 60)
    with pytest.raises(Stop):
        SW.run(log=lambda m: None)
    assert len(passes) == 1                                                    # it went round millions of times a minute


def test_the_email_has_the_entries_and_your_own_quantities(monkeypatch):
    day = dt.date(2026, 12, 16)
    monkeypatch.setattr(S, "latest_scan", lambda kind, day=None: {"id": 1, "note": ""})
    monkeypatch.setattr(S, "hits", lambda i: [{"filter_id": 1, "symbol": "TCS", "bias": "bull"}])
    monkeypatch.setattr(S, "stats", lambda i: [{"symbol": "TCS", "close": 100.0}])
    monkeypatch.setattr(S, "scans", lambda *a: [])
    monkeypatch.setattr("ps.score.top", lambda *a, **k: {"top": [{"symbol": "TCS", "direction": "long"}]})
    monkeypatch.setattr("ps.marketcheck.state", lambda now=None: {"known": False, "text": "?"})
    monkeypatch.setattr(PLAN, "_bars", lambda s, tf: {"high": 102.0, "low": 98.0, "close": 100.0, "atr": 4.0, "bar": "2026-12-16"})
    mine = {**PAPER.DEFAULTS, "capital": 500000.0, "risk_pct": 2.0, "max_position_pct": 10.0, "capital_set": True}
    monkeypatch.setattr(PAPER, "settings", lambda: dict(mine))
    d = REP.gather(day, "pc", (1, 1), "x")
    assert d["long"][0]["qty"] == PLAN.for_symbol("TCS", "eod", "bull", mine)["qty"] != PLAN.for_symbol("TCS", "eod", "bull")["qty"]
    csv = base64.b64decode(REP.build(d)["attachments"][0]["base64"]).decode().splitlines()
    assert csv[1].split(",")[4:] == [str(d["long"][0]["entry"]), str(d["long"][0]["stop"])]


def test_the_tray_does_not_take_a_midday_scan_for_the_evenings(monkeypatch):
    monkeypatch.setattr(M, "now_ist", lambda: ist("2026-12-16 16:20"))
    monkeypatch.setattr(S, "latest_scan", lambda kind, day=None: {"id": 1, "started": ist("2026-12-16 11:00").timestamp()})
    assert API._today()["eod_done"] is False


def test_an_open_swing_trade_shows_where_the_smart_stop_stands_now(monkeypatch):
    c = np.r_[np.linspace(50, 100, 380), np.linspace(101, 140, 20)]
    d = stamped(pd.DataFrame({"open": c - .2, "high": c + .5, "low": c - .5, "close": c, "volume": 1e6}, index=pd.bdate_range(end="2026-12-22", periods=400)))
    monkeypatch.setattr(SW, "_load", lambda sym: d)
    fire = np.zeros(400, bool)
    fire[381] = True
    monkeypatch.setitem(SW.S.STRATS, SW.CAND["strat"], (lambda f: (fire, f["c"] - 5), "trend"))
    nifty = pd.DataFrame({"c": 2.0, "sma200": 1.0, "roc63": 0.0}, index=[x.date() for x in d.index])
    r = SW.trades_for("UPUP", None, "smart", nifty)
    assert r["state"]["state"] == "OPEN" and r["state"]["trail"] == r["trades"][-1]["trail"] > r["state"]["stop"] and r["state"]["trail_note"]
    assert "trail" not in SW.trades_for("UPUP", None, "time10", nifty)["state"]


# ----------------------------------------------------------------------------- what cannot be read is never written over
@pytest.fixture
def keys(tmp_path, monkeypatch):
    """Broker keys saved and sealed, with a stand-in for Windows' encryption that can be made to refuse."""
    opens = {"on": True}

    def unfn(b):
        if not opens["on"]:
            raise OSError("refused")
        return b[::-1]
    monkeypatch.setitem(secure.PROTECT, "on", lambda: True)
    monkeypatch.setitem(secure.PROTECT, "fn", lambda b: b[::-1])
    monkeypatch.setitem(secure.PROTECT, "unfn", unfn)
    monkeypatch.setattr(AN, "SETTINGS", tmp_path / "settings.json")
    monkeypatch.setattr(AN, "OLD_SECRETS", tmp_path / "secrets.json")
    monkeypatch.setattr(AN, "_CACHE", {"key": None, "d": {}, "looked": 0.0})
    monkeypatch.setattr(AN, "restart", lambda *a: None)
    fields = AN.B.ALL["angel"].fields
    AN._write({"mode": "angel", "angel": {f["key"]: "value-" + f["key"] for f in fields}})
    assert AN.saved("angel")
    return opens


def test_broker_keys_survive_a_moment_when_the_file_cannot_be_read(keys, monkeypatch):
    real = Path.read_text

    def refused(self, *a, **k):
        if self.name == "settings.json":
            raise PermissionError(13, "in use")
        return real(self, *a, **k)
    monkeypatch.setattr("ps.files.WAIT", 0.05)
    with monkeypatch.context() as m:
        m.setattr(Path, "read_text", refused)
        AN._CACHE.update(key=None, looked=0.0)
        with pytest.raises(ValueError, match="nothing was changed"):
            AN.set_mode("free")
    AN._CACHE.update(key=None, looked=0.0)
    assert AN.saved("angel") and AN.mode() == "angel"


def test_broker_keys_windows_would_not_open_are_not_blanked_by_the_next_save(keys):
    keys["on"] = False
    AN._CACHE.update(key=None, looked=0.0)
    assert not AN.saved("angel")
    AN.set_mode("free")
    keys["on"] = True
    AN._CACHE.update(key=None, looked=0.0)
    assert AN.saved("angel") and "_sealed" not in AN.SETTINGS.read_text()
    AN.forget_keys("angel")
    assert "angel" not in json.loads(AN.SETTINGS.read_text())


def test_a_damaged_file_of_scripts_is_kept_before_a_save_replaces_it(scripts):
    STORE.post("/api/ps/pine/save", {"code": P.EXAMPLE, "name": "Mine"})
    cut = STORE.FILE.read_text(encoding="utf-8")[:-20]
    STORE.FILE.write_text(cut, encoding="utf-8")
    assert STORE.post("/api/ps/pine/save", {"code": P.EXAMPLE, "name": "Next"})["ok"]
    assert STORE.FILE.with_name(STORE.FILE.name + ".damaged").read_text(encoding="utf-8") == cut


def test_a_saved_screener_that_cannot_run_is_left_out_of_the_scan(scripts):
    good = UF.save({"title": "good", "all": [{"field": "d.close", "op": ">", "ref": 5}]})
    UF._write([*UF.load(), {**good, "id": good["id"] + 1, "title": "bad", "all": [{"field": "d.close", "op": "between", "ref": 5}]}])
    run = [f["id"] for f in SC.filters() if f["id"] >= UF.FIRST_ID]
    assert run == [good["id"]]
    assert len([f for f in SC.filters(all_=True) if f["id"] >= UF.FIRST_ID]) == 2          # still listed, with its problem


@pytest.mark.parametrize("answer", [b"", b"<html>Bad Request</html>", b'{"error": "no"}'])
def test_only_the_relays_own_refusal_drops_a_change(scripts, monkeypatch, answer):
    monkeypatch.setattr(AB, "ROOT", scripts)
    (scripts / "relay.json").write_text(json.dumps({"url": "https://relay.example.com/", "key": "k"}))
    monkeypatch.setattr(CL.threading, "Thread", lambda target, daemon=True: type("T", (), {"start": lambda self: None})())
    CL.told()
    CL.note("strategy", "saved", 1, "A", "x")

    def urlopen(req, timeout=0):
        raise urllib.error.HTTPError(req.full_url, 400, "bad", {}, io.BytesIO(answer))
    monkeypatch.setattr(CL.urllib.request, "urlopen", urlopen)
    CL.relay_push()
    assert CL.view()["shared_waiting"] == 1 and not CL._rstate().get("refused")
    status, body = relay.handle({"install": "a" * 32, "changes": [{"kind": "x"}]}, gh=None, repo="me/x", token="t")
    assert status == 400 and body["refused"] is True


def test_the_engines_log_starts_again_when_it_is_large(tmp_path):
    for text in ("old line\n", "new line\n"):
        with engine.open_log(tmp_path, limit=5) as f:
            f.write(text)
    assert (tmp_path / "engine.log").read_text() == "new line\n" and (tmp_path / "engine.old.log").read_text() == "old line\n"


def test_nothing_is_shared_before_the_notice_was_read(scripts, monkeypatch):
    monkeypatch.setattr(CL, "relay_cfg", lambda: {"url": "https://relay.example.com/", "key": "k"})
    monkeypatch.setattr(CL.threading, "Thread", lambda target, daemon=True: type("T", (), {"start": lambda self: None})())
    CL.note("strategy", "saved", 1, "A", "x")
    sent = []
    assert CL.relay_push(post=sent.append) == 0 and not sent
    assert CL.view()["shared_told"] is False and CL.view()["shared_waiting"] == 1
    assert API.post("/api/ps/changes/told", {}) == {"ok": True}
    assert CL.view()["shared_told"] is True and CL.relay_push(post=sent.append) == 1


def test_an_ai_trade_still_running_is_open_and_not_in_the_record(monkeypatch):
    from ps import ai_intraday as AI
    t = pd.DatetimeIndex([pd.Timestamp(d, tz=M.IST) + pd.Timedelta(minutes=555 + 5 * k) for d in pd.bdate_range("2026-10-05", "2026-10-20") for k in range(75)])
    w = np.sin(np.arange(len(t))) * .01                        # quiet: neither the stop nor the target is reached
    df = pd.DataFrame({"open": 100.0, "high": 100.2 + w, "low": 99.8 - w, "close": 100.0 + w, "volume": 1000.0}, index=t)
    monkeypatch.setattr(AI, "load", lambda: {"models": {"long": 1, "short": 2}, "threshold": {"long": .5, "short": .5}, "test_from": "2026-10-01"})
    monkeypatch.setattr(AI, "_why", lambda *a: [])
    for smart in (None, "smart"):
        def at(clock):
            now = pd.Timestamp(f"2026-10-20 {clock}", tz=M.IST)
            seen = AI.closed_only(df, now)
            i = len(AI._session(seen)) - 4 if clock == "11:00" else len(df) - 40          # one trade, entered three candles ago
            monkeypatch.setattr(AI.X, "predict", lambda m, F: np.where(np.arange(len(F)) == i, .9 if m == 1 else 0, 0.0))
            return AI.trades_for("X", df=df, now=now, exit_mode=smart)
        r = at("11:00")
        assert [t["status"] for t in r["trades"]] == ["OPEN"] and r["summary"]["n"] == 0
        r = at("15:40")
        assert [t["status"] for t in r["trades"]] == ["CLOSED"] and r["summary"]["n"] == 1


def test_a_stock_without_prices_is_said_in_plain_words():
    from lab import charttf as TF

    def none(url):
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
    with pytest.raises(LookupError, match="No prices were found for ZZZZ"):
        TF.yahoo("ZZZZ.NS", "5m", none)


def test_a_setup_deleted_while_it_is_tested_leaves_no_result(scripts):
    SU._save(7, {"time": 1})
    assert SU.results() == {}


def test_what_the_relay_could_not_take_is_tried_again_by_itself(scripts, monkeypatch):
    _on(monkeypatch)
    timers = []

    class Timer:
        daemon = False

        def __init__(self, secs, fn):
            timers.append((secs, fn))

        def start(self):
            pass

        def is_alive(self):
            return True
    monkeypatch.setattr(CL.threading, "Timer", Timer)
    monkeypatch.setattr(CL, "_LATER", {"timer": None})
    CL.note("strategy", "saved", 1, "A", "x")

    def busy(p):
        raise OSError("429")
    CL.relay_push(post=busy)
    CL.relay_push(post=busy)
    assert timers == [(CL.TRY_AGAIN, CL.relay_push)]                 # one, however often it fails


# ----------------------------------------------------------------------------- Pine: when a candle ends, and offsets
def _pine(body, tf="5m", rows=None, head='indicator("t", overlay=true)'):
    rows = rows or [{"time": int(ist("2026-12-23 09:15").timestamp()) + 300 * i, "open": 10 + i, "high": 11 + i, "low": 9 + i, "close": 10 + i, "volume": 1} for i in range(6)]
    r = P.run(f"//@version=5\n{head}\n{body}\n", rows, tf, "X")
    assert r["ok"], r
    return r


@pytest.mark.parametrize("tf, start, end", [("5m", "2026-12-23 09:15", "2026-12-23 09:20"), ("60m", "2026-12-23 15:15", "2026-12-23 15:30"), ("4h", "2026-12-23 13:15", "2026-12-23 15:30"),
                                            ("1d", "2026-12-23 09:15", "2026-12-23 15:30"), ("1d", "2026-12-23 00:00", "2026-12-23 15:30"), ("1wk", "2026-12-21 00:00", "2026-12-25 15:30"),
                                            ("1mo", "2026-12-01 00:00", "2026-12-31 15:30"), ("1mo", "2026-10-01 00:00", "2026-10-30 15:30"), ("1mo", "2027-01-01 00:00", "2027-01-29 15:30")])
def test_time_close_is_when_the_candle_ends(tf, start, end):
    row = {"time": int(ist(start).timestamp()), "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1}
    got = _pine("plot((time_close - time) / 60000)", tf, [row])["plots"][0]["data"][0]
    assert got == (ist(end) - ist(start)).total_seconds() / 60


def test_offsets_move_plots_shapes_and_colours():
    r = _pine("plot(close, 'A', offset=2)\nplot(close, 'B', offset=-2)\nplot(close, 'C')\nplotshape(bar_index == 1, offset=3)\nplotshape(bar_index == 5, offset=3)\nplotarrow(bar_index == 4 ? 1 : 0, offset=-1)")
    assert [p["data"] for p in r["plots"]] == [[None, None, 10, 11, 12, 13], [12, 13, 14, 15, None, None], [10, 11, 12, 13, 14, 15]]
    assert sorted(s["i"] for s in r["shapes"]) == [3, 4]
    assert [w for w in r["warnings"] if "after the latest candle" in w] == ['"A" is moved 2 candles to the right: the part after the latest candle is not drawn']


def test_two_background_colours_do_not_wipe_each_other_out():
    r = _pine("bgcolor(bar_index == 1 ? color.red : na)\nbgcolor(bar_index == 3 ? color.green : na, offset=1)")
    assert [bool(c) for c in r["bgcolors"]] == [False, True, False, False, True, False]
    assert _pine("plot(close)")["bgcolors"] is None
