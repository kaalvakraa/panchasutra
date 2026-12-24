"""Regression tests for the parts of the code read last: brokers and their history, the processor counter, the index
strategies, company reports, recordings, the swing research and the connector client."""
import datetime as dt
import io
import json
import re
import sys
import threading
import urllib.error
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from lab import bars as BARS
from lab import brokers as B
from lab import features as F
from lab import live as LV
from lab import research as R
from lab import strategies as ST
from lab import swing_an as AN
from lab import swing_pf as PF
from ps import brokerdata as BD
from ps import connectors as CONN
from ps import cpu
from ps import mcp
from ps import replay as RP
from sm import feed as SF
from sm import market as M

ROOT = Path(__file__).resolve().parent.parent
NOW = dt.datetime(2026, 12, 23, 11, 0, tzinfo=M.IST)
OPEN = NOW.replace(hour=9, minute=15).timestamp()


# ----------------------------------------------------------------------------- brokers
def _answers(monkeypatch, code, body):
    def urlopen(*a, **k):
        raise urllib.error.HTTPError("https://x.example/", code, "x", {}, io.BytesIO(body))
    monkeypatch.setattr(B.urllib.request, "urlopen", urlopen)


def test_too_fast_is_not_a_refused_login(monkeypatch):
    _answers(monkeypatch, 403, b"Access denied because of exceeding access rate")          # Angel One's own words
    with pytest.raises(ValueError, match="slow down") as e:
        B.call("Angel One", "https://apiconnect.angelone.in/rest/x")
    assert not isinstance(e.value, B.Refused)
    _answers(monkeypatch, 403, json.dumps({"message": "Invalid Token"}).encode())
    with pytest.raises(B.Refused, match="Invalid Token"):
        B.call("Angel One", "https://apiconnect.angelone.in/rest/x")


@pytest.mark.parametrize("answer, refused", [({"s": "error", "code": -429, "message": "request limit reached"}, False), ({"s": "error", "code": -16, "message": "Could not authenticate the user"}, True)])
def test_fyers_keeps_todays_login_when_it_only_asks_to_slow_down(monkeypatch, answer, refused):
    monkeypatch.setattr(B, "call", lambda *a, **k: answer)
    with pytest.raises(ValueError) as e:
        list(B.Fyers().sweep({"api_key": "k"}, {"token": "t"}, {"TCS": "NSE:TCS-EQ"}, {"prime": False}))
    assert isinstance(e.value, B.Refused) is refused


def test_a_damaged_stock_list_is_downloaded_again(monkeypatch, tmp_path):
    monkeypatch.setattr(B, "DIR", tmp_path)
    monkeypatch.setattr(B, "_NSE", {"t": 0, "d": {}})
    (tmp_path / "nse.json").write_text('{"TCS": ["115')
    rows = "\n".join(["tradingsymbol,exchange_token,segment"] + [f"S{i},{i},NSE" for i in range(1200)])

    def urlopen(req, timeout=0):
        if "kite" not in req.full_url:
            raise OSError("not this one")
        return io.BytesIO(rows.encode())
    monkeypatch.setattr(B.urllib.request, "urlopen", urlopen)
    assert len(B.nse_list()) == 1200 and len(json.loads((tmp_path / "nse.json").read_text())) == 1200


@pytest.mark.parametrize("base, ok", [("https://cis.kotaksecurities.com", True), ("https://evilkotakneo.com", False), ("https://kotakneo.com", True)])
def test_kotaks_login_is_only_sent_to_its_own_addresses(monkeypatch, base, ok):
    monkeypatch.setattr(B, "totp", lambda s: "1")
    monkeypatch.setattr(B, "call", lambda who, url, h, body=None: {"data": {"status": "success", "sid": "s", "token": "t", "baseUrl": base}})
    k = {"access_token": "a", "mobile": "9999999999", "ucc": "AB123", "mpin": "1", "totp_secret": "x"}
    if ok:
        assert B.Kotak().login(k)["base"] == base
    else:
        with pytest.raises(B.Refused):
            B.Kotak().login(k)


# ----------------------------------------------------------------------------- candles from the broker
@pytest.fixture
def usage(monkeypatch, tmp_path):
    monkeypatch.setattr(BD, "USAGE", tmp_path / "usage.json")
    monkeypatch.setattr(BD, "STATE", dict(BD.STATE, retry_at=None))
    monkeypatch.setattr(BD, "_STAMPS", [])
    monkeypatch.setattr(BD.time, "sleep", lambda s: None)


def _fill(symbols, history):
    got = []
    BD.fill_today(symbols, log=lambda m: None, history=history, budget=(1000, 1000), save=lambda s, tf, d: got.append(s), now=NOW)
    return got


def test_a_stock_the_broker_refuses_does_not_stop_the_others(usage):
    asked = []

    def history(sym, tf, a, b):
        asked.append(sym)
        if sym.startswith("BAD"):
            raise B.Refused("invalid token") if sym != "BAD2" else LookupError("no name for it")
        return [[OPEN, 1, 1, 1, 1, 1]]
    syms = ["A", "BAD1", "C", "BAD2", "D", "BAD3", "BAD4"]
    assert _fill(syms, history) == ["A", "C", "D"]
    assert BD.filled_today() == {"A", "C", "D"} and BD.STATE["retry_at"]
    for _ in range(5):
        _fill(syms, history)
    assert asked.count("BAD1") == BD.TRIES and asked.count("A") == 1          # tried again a few times, not all day


def test_when_the_broker_answers_nothing_it_stops_and_marks_nothing(usage):
    asked = []

    def history(sym, tf, a, b):
        asked.append(sym)
        raise B.Refused("token expired")
    assert _fill(list("ABCDEFGH"), history) == [] and asked == ["A", "B", "C", "NIFTY"]
    assert not BD.filled_today() and BD.STATE["retry_at"] and not BD._usage().get("refused")


def test_a_stock_that_was_asked_for_too_fast_is_not_marked_as_filled(usage):
    def history(sym, tf, a, b):
        raise ValueError("X asked to slow down (too many requests).")
    _fill(["A"], history)
    assert not BD.filled_today() and BD.STATE["retry_at"]


# ----------------------------------------------------------------------------- the processor
def test_requests_ending_together_leave_no_count_behind(monkeypatch):
    monkeypatch.setitem(cpu.INTERACTIVE, "n", 0)
    old = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)

    def many():
        for _ in range(15000):
            with cpu.interactive():
                pass
    try:
        ts = [threading.Thread(target=many) for _ in range(6)]
        [t.start() for t in ts]
        [t.join() for t in ts]
    finally:
        sys.setswitchinterval(old)
    assert cpu.INTERACTIVE["n"] == 0


# ----------------------------------------------------------------------------- the index systems
def _walk(days=40, seed=3):
    rng = np.random.default_rng(seed)
    idx = pd.DatetimeIndex([pd.Timestamp(d, tz=M.IST) + pd.Timedelta(minutes=555 + 5 * k) for d in pd.bdate_range("2026-10-01", periods=days) for k in range(75)])
    c = 100 * np.exp(np.cumsum(rng.normal(0, .0012, len(idx))))
    o = np.r_[c[0], c[:-1]]
    return pd.DataFrame({"open": o, "high": np.maximum(o, c) + rng.random(len(c)) * .05, "low": np.minimum(o, c) - rng.random(len(c)) * .05, "close": c, "volume": 100.0}, index=idx)


@pytest.mark.parametrize("name", ["VWAP pullback", "Engulfing @EMA", "CPR breakout"])
def test_a_short_is_found_as_often_as_the_same_long_upside_down(name):
    df = _walk()
    twin = pd.DataFrame({"open": 200 - df.open, "high": 200 - df.low, "low": 200 - df.high, "close": 200 - df.close, "volume": df.volume})      # upside down around 100
    short, long_ = (int(np.sum(ST.STRATEGIES[name](F.build(x, None, 5, None, s))[0])) for x, s in ((F.mirror(df), -1), (twin, 1)))
    assert min(short, long_) >= 0.8 * max(short, long_) and long_ > 20


def test_index_charts_use_real_candles_and_finished_signals(monkeypatch):
    df = _walk(4)
    n = 75 * 3 + 20
    ts = [int(t.timestamp()) for t in df.index[:n]] + [int(df.index[n].timestamp()) + 87]          # Yahoo's loose row, at the second of the last trade
    q = {k: list(map(float, df[k].iloc[:n + 1])) for k in df.columns}
    monkeypatch.setattr(LV.M, "get_json", lambda *a, **k: {"chart": {"result": [{"timestamp": ts, "indicators": {"quote": [q]}}]}})
    monkeypatch.setattr(LV, "_CACHE", {})
    monkeypatch.setattr(LV.B, "load", lambda *a: None)
    d = LV.bars("NIFTY", "5m")
    assert len(d) == n and d.index[-1].second == 0
    monkeypatch.setattr(LV, "daily", lambda s: None)
    monkeypatch.setitem(LV.STRATEGIES, "always", lambda f: (np.ones(f["n"], bool), f["l"] - 1))
    monkeypatch.setattr(LV, "trend_mask", lambda g, t: np.r_[np.zeros(g["n"] - 1, bool), True])          # only the newest candle
    last = ts[n - 1]
    monkeypatch.setattr(LV.time, "time", lambda: last + 100)
    assert LV.chart_trades("NIFTY", "5m", "always")["trades"] == []                                      # it is still forming
    monkeypatch.setattr(LV.time, "time", lambda: last + 301)
    assert {t["status"] for t in LV.chart_trades("NIFTY", "5m", "always")["trades"]} == {"SIGNAL"}


# ----------------------------------------------------------------------------- company reports
def _company(monkeypatch, quarters):
    monkeypatch.setattr(R.U, "quote", lambda s: {"name": "X Ltd", "macro": "Industrials", "basic": "Cement", "mcap": 1e11})
    for k, v in (("quarters", lambda s: quarters), ("balance", lambda s: {}), ("wiki", lambda n: None), ("macro", dict)):
        monkeypatch.setattr(R, k, v)
    return R.build("X")


def _q(date, profit, income=100.0):
    return {"q": date, "date": date, "label": date, "income": income, "profit": profit, "pbt": None, "eps": None, "kind": ""}


def test_a_company_without_profit_figures_still_gets_its_report(monkeypatch):
    r = _company(monkeypatch, [_q(d, None) for d in ("2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31")])
    assert any("profit is not in NSE's filings" in x for x in r["summary"])


def test_the_yearly_growth_compares_the_same_quarter_when_one_is_missing(monkeypatch):
    r = _company(monkeypatch, [_q(*x) for x in (("2024-09-30", 1.0), ("2024-12-31", 50.0), ("2025-03-31", 60.0), ("2025-09-30", 70.0), ("2025-12-31", 100.0))])
    assert r["ttm"]["q_yoy"] == 100.0                      # December against December, not against the September before


# ----------------------------------------------------------------------------- recordings, research, connectors
def test_a_day_recorded_in_two_runs_is_read_whole(tmp_path, monkeypatch):
    monkeypatch.setattr(RP, "TICKS", tmp_path)
    day, f = dt.date(2026, 12, 23), tmp_path / "2026-12-23.csv.gz"
    for run in range(3):
        r = RP.Recorder()
        for i in range(6000):
            r.add(day, "A", 1000.0 + run * 10000 + i, 10.0, i, force=True)
        r._f.flush()
        cut = Path(r._f.name if isinstance(r._f.name, str) else r._f.buffer.name)
        raw = cut.read_bytes()
        r.close()
        cut.write_bytes(raw)                               # the engine was ended, the file never finished
    got = RP.read(f)
    assert len(got) == 18000 and [x[0] for x in got] == sorted(x[0] for x in got)
    assert RP.recordings() == ["2026-12-23"]


def test_one_bad_candle_file_does_not_stop_the_swing_research(tmp_path, monkeypatch):
    monkeypatch.setattr(BARS, "ROOT", tmp_path)
    (tmp_path / "1d").mkdir()
    twice = pd.DataFrame({k: 1.0 for k in ("open", "high", "low", "close", "volume")}, index=pd.DatetimeIndex(
        [pd.Timestamp("2026-12-22 00:00", tz=M.IST), pd.Timestamp("2026-12-22 09:15", tz=M.IST)]))
    twice.to_pickle(tmp_path / "1d" / "TWICE.pkl")
    twice.iloc[:1].to_pickle(tmp_path / "1d" / "GOOD.pkl")
    (tmp_path / "1d" / "CUT.pkl").write_bytes(b"cut")
    o, c = PF.panels()
    assert set(c.columns) == {"TWICE", "GOOD"} and len(c) == 1
    assert set(AN.ew_index()[1].columns) == {"TWICE", "GOOD"}


def test_a_connector_that_goes_silent_is_an_error_message(monkeypatch):
    class Silent:
        headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n):
            raise TimeoutError("timed out")
    monkeypatch.setattr(CONN, "_load", lambda: {"connectors": [{"name": "x", "url": "https://x.example/mcp"}]})
    r = CONN.call("x", "t", {}, opener=lambda *a, **k: Silent())
    assert r["ok"] is False and "stopped answering" in r["error"]
    with pytest.raises(mcp.McpError):
        mcp.Client("https://x.example/mcp", opener=lambda *a, **k: Silent()).connect()


def test_the_tiles_read_structure_after_an_hour():
    df = _walk(1)
    df.index = df.index.tz_convert("UTC")
    assert SF._read(df.iloc[:11]) is None and SF._read(df.iloc[:12]) is not None


def test_setup_closes_the_app_before_its_engine():
    """The app starts its engine again when that stops, so ending the engine first leaves files in use."""
    iss = (ROOT / "packaging" / "panchasutra.iss").read_text(encoding="utf-8")
    kills = [ln for ln in iss.splitlines() if "taskkill" in ln]
    assert len(kills) == 2 and all(re.search(r"/IM Panchasutra\.exe /F & taskkill /IM panchasutra-engine\.exe /F", ln) for ln in kills)
