"""History downloads for every broker: the request each one sends and how its answer becomes candles.
Built from each broker's published API pages; no network (the request function is replaced)."""
import datetime as dt
import json

import pandas as pd
import pytest

from lab import brokers as LB
from ps import brokerdata as BD
from sm import market as M

T0 = int(dt.datetime(2026, 12, 15, 9, 15, tzinfo=M.IST).timestamp())     # 15 Dec 2026 09:15 IST
T1 = T0 + 3600


def grab(monkeypatch, answer):
    seen = {}

    def fake(who, url, headers=None, body=None, form=None, text=None, timeout=20, method=None):
        seen.update(url=url, h=headers or {}, body=body, text=text, method=method)
        return answer(url) if callable(answer) else answer
    monkeypatch.setattr(LB, "call", fake)
    return seen


def test_time_helpers():
    assert LB.ist_text(T0) == "2026-12-15 09:15"
    assert LB.iso_epoch("2026-12-15T09:15:00+05:30") == T0
    assert LB.iso_epoch("2026-12-15T03:45:00Z") == T0
    assert LB.iso_epoch("2026-12-15 09:15:00") == T0                       # no offset: India time
    assert LB.candles([["2026-12-15T09:20:00+05:30", 1, 2, 0.5, 1.5, 10], [T0, 1, 1, 1, 1, 1], ["bad"]]) == \
        [[T0, 1.0, 1.0, 1.0, 1.0, 1.0], [T0 + 300, 1.0, 2.0, 0.5, 1.5, 10.0]]
    with pytest.raises(ValueError, match="slow down"):
        LB.hist_fail("X", "Access denied because of exceeding access rate")


def test_every_broker_says_what_it_can_do():
    have = {b: LB.ALL[b].history_tfs for b in LB.ALL}
    assert not have["kotak"] and not have["paytm"]
    for b in ("angel", "zerodha", "upstox", "dhan", "groww", "fyers", "fivepaisa", "mstock"):
        assert set(have[b]) == {"1m", "5m", "60m", "1d"}, b
        assert all(LB.ALL[b].history_span.get(tf) for tf in have[b]), b
    assert set(have["shoonya"]) == set(have["flattrade"]) == {"1m", "5m", "60m"}
    assert [b for b in LB.ALL if LB.ALL[b].kind == "ws" or LB.ALL[b].stream] == \
        [b for b in LB.ALL if b not in ("groww", "paytm")]
    c = LB.ALL["upstox"].card()
    assert c["streams"] and not c["stream_tested"] and c["history"] == ["1m", "5m", "60m", "1d"]


def test_angel(monkeypatch):
    seen = grab(monkeypatch, {"status": True, "data": [["2026-12-15T09:15:00+05:30", 10, 11, 9, 10.5, 100]]})
    out = LB.ALL["angel"].history({"api_key": "K"}, {"jwt": "J"}, "2885", "5m", T0, T1)
    assert out == [[T0, 10.0, 11.0, 9.0, 10.5, 100.0]]
    assert seen["url"].endswith("/historical/v1/getCandleData") and seen["h"]["Authorization"] == "Bearer J"
    assert seen["body"] == {"exchange": "NSE", "symboltoken": "2885", "interval": "FIVE_MINUTE", "fromdate": "2026-12-15 09:15", "todate": "2026-12-15 10:15"}
    grab(monkeypatch, {"status": False, "message": "Access denied because of exceeding access rate"})
    with pytest.raises(ValueError, match="slow down"):
        LB.ALL["angel"].history({"api_key": "K"}, {"jwt": "J"}, "2885", "5m", T0, T1)


def test_zerodha(monkeypatch):
    seen = grab(monkeypatch, {"status": "success", "data": {"candles": [["2026-12-15T09:15:00+0530", 1, 2, 0.5, 1.5, 7]]}})
    out = LB.ALL["zerodha"].history({"api_key": "K"}, {"token": "T"}, 738561, "60m", T0, T1)
    assert out == [[T0, 1.0, 2.0, 0.5, 1.5, 7.0]]
    assert seen["url"].startswith("https://api.kite.trade/instruments/historical/738561/60minute?from=2026-12-15%2009%3A15%3A00")
    assert seen["h"]["Authorization"] == "token K:T"


def test_upstox_today_and_past(monkeypatch):
    def answer(url):
        if "/intraday/" in url:
            return {"status": "success", "data": {"candles": [["2026-12-16T09:15:00+05:30", 5, 6, 4, 5.5, 50, 0]]}}
        return {"status": "success", "data": {"candles": [["2026-12-15T09:15:00+05:30", 1, 2, 0.5, 1.5, 7, 0]]}}
    urls = []
    monkeypatch.setattr(LB, "call", lambda who, url, *a, **k: urls.append(url) or answer(url))
    monkeypatch.setattr(LB.time, "time", lambda: T0 + 86400 + 3600)        # "now" is 16 Dec 10:15
    out = LB.ALL["upstox"].history({}, {"token": "T"}, "NSE_EQ|INE002A01018", "5m", T0, T0 + 86400 + 3600)
    assert [c[0] for c in out] == [T0, T0 + 86400]
    assert urls[0].endswith("/v3/historical-candle/intraday/NSE_EQ%7CINE002A01018/minutes/5")
    assert urls[1].endswith("/v3/historical-candle/NSE_EQ%7CINE002A01018/minutes/5/2026-12-15/2026-12-15")


def test_dhan(monkeypatch):
    seen = grab(monkeypatch, {"open": [1], "high": [2], "low": [0.5], "close": [1.5], "volume": [9], "timestamp": [T0]})
    out = LB.ALL["dhan"].history({}, {"token": "T"}, 1333, "5m", T0, T1)
    assert out == [[T0, 1.0, 2.0, 0.5, 1.5, 9.0]]
    assert seen["url"] == "https://api.dhan.co/v2/charts/intraday" and seen["h"] == {"access-token": "T"}
    assert seen["body"]["securityId"] == "1333" and seen["body"]["exchangeSegment"] == "NSE_EQ" and seen["body"]["interval"] == "5"
    seen = grab(monkeypatch, {"open": [], "high": [], "low": [], "close": [], "volume": [], "timestamp": []})
    LB.ALL["dhan"].history({}, {"token": "T"}, 13, "1d", T0, T1)
    assert seen["url"].endswith("/charts/historical") and seen["body"]["exchangeSegment"] == "IDX_I" and seen["body"]["instrument"] == "INDEX"


def test_groww(monkeypatch):
    seen = grab(monkeypatch, {"status": "SUCCESS", "payload": {"candles": [["2026-12-15T09:15:00", 1, 2, 0.5, 1.5, 9, None]]}})
    out = LB.ALL["groww"].history({}, {"token": "T"}, "NSE_WIPRO", "1m", T0, T1)
    assert out == [[T0, 1.0, 2.0, 0.5, 1.5, 9.0]]
    assert "groww_symbol=NSE-WIPRO" in seen["url"] and "candle_interval=1minute" in seen["url"] and "segment=CASH" in seen["url"]


def test_fivepaisa(monkeypatch):
    seen = grab(monkeypatch, {"status": "success", "data": {"candles": [["2026-12-15T09:15:00", 1, 2, 0.5, 1.5, 9]]}})
    out = LB.ALL["fivepaisa"].history({}, {"token": "T"}, 1660, "5m", T0, T1)
    assert out == [[T0, 1.0, 2.0, 0.5, 1.5, 9.0]]
    assert seen["url"] == "https://openapi.5paisa.com/V2/historical/N/C/1660/5m?from=2026-12-15&end=2026-12-15"
    assert seen["h"]["Authorization"] == "bearer T"


def test_mstock(monkeypatch):
    seen = grab(monkeypatch, {"status": True, "data": {"candles": [["2026-12-15T09:15:00+05:30", 1, 2, 0.5, 1.5, 9]]}})
    out = LB.ALL["mstock"].history({"api_key": "K"}, {"jwt": "J"}, "2885", "60m", T0, T1)
    assert out == [[T0, 1.0, 2.0, 0.5, 1.5, 9.0]]
    assert seen["method"] == "GET" and seen["body"]["interval"] == "ONE_HOUR" and seen["h"]["X-PrivateKey"] == "K"


def test_noren_shoonya_and_flattrade(monkeypatch):
    rows = [{"stat": "Ok", "time": "15-12-2026 09:20:00", "into": "2", "inth": "3", "intl": "1", "intc": "2.5", "intv": "40"},
            {"stat": "Ok", "time": "15-12-2026 09:15:00", "into": "1", "inth": "2", "intl": "0.5", "intc": "1.5", "intv": "9"}]
    seen = grab(monkeypatch, rows)
    out = LB.ALL["shoonya"].history({"user_id": "fa123"}, {"token": "T"}, "NSE|2885", "5m", T0, T1)
    assert out == [[T0, 1.0, 2.0, 0.5, 1.5, 9.0], [T0 + 300, 2.0, 3.0, 1.0, 2.5, 40.0]]
    assert seen["url"].endswith("/NorenWClientAPI/TPSeries") and seen["h"]["Authorization"] == "Bearer T"
    assert seen["body"] == {"uid": "FA123", "exch": "NSE", "token": "2885", "st": str(T0), "et": str(T1), "intrv": "5"}
    seen = grab(monkeypatch, rows)
    LB.ALL["flattrade"].history({"user_id": "ft1"}, {"token": "T"}, "NSE|2885", "1m", T0, T1)
    assert seen["url"].endswith("/PiConnectTP/TPSeries") and seen["text"].startswith("jData={") and seen["text"].endswith("&jKey=T")
    assert json.loads(seen["text"][6:seen["text"].index("&jKey")])["intrv"] == "1"
    grab(monkeypatch, {"stat": "Not_Ok", "emsg": "Error Occurred : 5 \"no data\""})
    assert LB.ALL["shoonya"].history({"user_id": "x"}, {"token": "T"}, "NSE|1", "5m", T0, T1) == []


def test_deep_history_splits_requests_by_the_brokers_span():
    calls = []

    def history(sym, tf, start, end):
        calls.append((tf, round((end - start) / 86400)))
        return [[int(end) - 300, 1, 1, 1, 1, 1]]
    saved = {}
    now = dt.datetime(2026, 12, 16, 15, 30, tzinfo=M.IST)
    n = BD.intraday_history(["SBIN"], history=history, budget=(1000, 100000), save=lambda s, tf, df: saved.setdefault(tf, df),
                            now=now, span={"60m": 88, "5m": 28})
    assert n == 1
    assert [c for c in calls if c[0] == "60m"] == [("60m", 88), ("60m", 88), ("60m", 24)]
    assert [c for c in calls if c[0] == "5m"] == [("5m", 28), ("5m", 2)]
    assert isinstance(saved["60m"], pd.DataFrame) and len(saved["60m"]) == 3
