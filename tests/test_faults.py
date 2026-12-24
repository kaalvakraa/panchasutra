"""Fault injection: a stream that stops mid-session, repeated prices, an expired broker login, NSE down or giving
odd answers, and a restart mid-day. The app must recover and must not turn stale or missing data into signals."""
import datetime as dt
import time

import pandas as pd

from ps import brokerdata as BD
from ps import live as LIVE
from ps import nse as N
from ps import replay as R
from ps import scanner as SC
from sm import market as M

DAY = "2026-12-16"


def ist(s):
    return pd.Timestamp(f"{DAY} {s}", tz=M.IST)


ANY_15M = [{"id": 90, "name": "x", "title": "Any 15-minute close", "bias": "bull", "scan": "intraday", "universe": "nse_cash",
            "timeframe": "15m", "in_score": True, "enabled": True, "all": [{"field": "m15.close", "op": ">", "ref": 0}]}]


def test_a_stock_whose_stream_stopped_gives_no_signal(monkeypatch):
    monkeypatch.setattr(SC, "filters", lambda all_=False: ANY_15M)
    ticks = R.synth_day(["LIVEA", "CUT"], DAY, seed=1, every=5.0, end="12:00")
    cut = ist("11:00").timestamp()
    ticks = [x for x in ticks if not (x[1] == "CUT" and x[0] >= cut)]      # CUT's prices stop at 11:00
    R.replay(ticks, DAY, slots=[])
    from ps import data as D
    u = {"cash": ["LIVEA", "CUT"], "fno": []}
    run = lambda now: SC.scan("intraday", frames_fn=lambda s, t: D.frames(s, t, live_1m=LIVE.bars_1m(s), today=now.date()),
                              universe=u, today=now.date(), save=False, now=now)
    assert {h["symbol"] for h in run(ist("11:10"))["hits"]} == {"LIVEA", "CUT"}
    assert {h["symbol"] for h in run(ist("11:50"))["hits"]} == {"LIVEA"}      # CUT's 10:45 candle is too old now
    assert {h["symbol"] for h in run(ist("16:00"))["hits"]} == {"LIVEA", "CUT"}  # after the close, the last candle counts


def test_repeated_prices_add_no_volume():
    LIVE._load_day(dt.date(2026, 12, 16))
    t = ist("10:00:05").timestamp()
    for _ in range(5):
        LIVE.take("DUP", 50.0, 500, t)
    LIVE.take("DUP", 50.5, 520, t + 3)
    LIVE.take("DUP", 50.5, 520, t + 3)
    b = LIVE.bars_1m("DUP").iloc[-1]
    assert b["volume"] == 20 and b["close"] == 50.5


def test_a_restart_mid_day_keeps_the_candles(tmp_path, monkeypatch):
    monkeypatch.setattr(LIVE, "LIVE", tmp_path)
    day = dt.date(2026, 12, 16)
    LIVE._load_day(day)
    t = ist("10:00:05").timestamp()
    LIVE.take("RS", 10.0, 100, t)
    LIVE.take("RS", 11.0, 150, t + 70)
    LIVE._save()
    LIVE.BARS.clear()
    LIVE._load_day(day)
    LIVE.take("RS", 12.0, 160, t + 75)
    b = LIVE.bars_1m("RS")
    assert len(b) == 2 and b["close"].iloc[-1] == 12.0 and b["volume"].sum() == 60


def test_an_expired_broker_login_stops_the_download_cleanly(monkeypatch):
    BD.USAGE.unlink(missing_ok=True)
    BD._STAMPS.clear()
    calls = []

    def history(sym, tf, start, end):
        calls.append(sym)
        if len(calls) > 3:
            raise PermissionError("token expired, log in again")
        return [[int(start) + 300 * i, 1, 2, 0.5, 1.5, 10] for i in range(3)]
    saved = []
    n = BD.fill_today([f"S{i}" for i in range(10)], log=lambda *a: None, history=history, budget=(100, 1000),
                      save=lambda s, tf, df: saved.append(s), now=ist("10:30").to_pydatetime())
    assert n == 3 and saved == ["S0", "S1", "S2"]
    assert not BD.STATE["running"] and "token expired" in BD.STATE["error"]
    BD.USAGE.unlink(missing_ok=True)


class _Client:
    def __init__(self, fn):
        self.fn = fn

    def call(self, tool, args):
        return self.fn(args)


TOOL = {"name": "get_equity_history", "inputSchema": {"type": "object", "properties": {"symbol": {"type": "string"}}}}


def test_nse_down_sends_everything_to_yahoo_without_waiting_for_each_stock(monkeypatch):
    calls = []

    def fn(args):
        calls.append(args["symbol"])
        time.sleep(0.2)                                   # a timeout, shortened
        raise OSError("timed out")
    monkeypatch.setattr(N, "pick_tool", lambda: ("nse", TOOL))
    monkeypatch.setattr(N.C, "client", lambda name: _Client(fn))
    syms = [f"S{i}" for i in range(200)]
    t0 = time.time()
    failed = N.refresh(syms, pause=0, workers=2, log=lambda *a: None, today=dt.date(2026, 12, 16))
    assert sorted(failed) == sorted(syms)
    assert len(calls) <= N.GIVE_UP + 2 and time.time() - t0 < 5
    assert "200 of 200" in N.STATE["error"]


def test_an_odd_nse_answer_sends_that_stock_to_yahoo(monkeypatch):
    def fn(args):
        if args["symbol"] == "ODD":
            raise KeyError("data")                        # a shape the reader didn't expect
        return {"is_error": True, "text": "no data"}
    monkeypatch.setattr(N, "pick_tool", lambda: ("nse", TOOL))
    monkeypatch.setattr(N.C, "client", lambda name: _Client(fn))
    failed = N.refresh(["ODD", "NONE"], pause=0, workers=1, log=lambda *a: None, today=dt.date(2026, 12, 16))
    assert sorted(failed) == ["NONE", "ODD"]
