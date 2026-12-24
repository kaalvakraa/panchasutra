"""The intraday model's list (ps/ai_intraday.picks): honest verdict, ranked by strength, signals only while they can be
traded, and only stocks that have the latest candle."""
import numpy as np
import pandas as pd
import pytest

from ps import ai_intraday as AI

LEAF = {"f": [-1], "t": [0.0], "l": [-1], "r": [-1], "v": [0.0], "c": [100.0]}


def candles(seed, days=6, cut=0):
    rng = np.random.default_rng(seed)
    idx = pd.DatetimeIndex([t for d in pd.bdate_range("2026-12-14", periods=days, tz="Asia/Kolkata") for t in pd.date_range(d + pd.Timedelta(hours=9, minutes=15), periods=75, freq="5min")])
    c = 500 * np.exp(np.cumsum(rng.standard_normal(len(idx)) * 0.0015))
    o = np.r_[c[0], c[:-1]]
    df = pd.DataFrame({"open": o, "high": np.maximum(o, c) * 1.001, "low": np.minimum(o, c) * 0.999, "close": c, "volume": rng.uniform(1e4, 2e4, len(idx))}, index=idx)
    return df.iloc[:len(df) - cut]


def model(avg_r, days=30):
    split = {"f": [AI.NAMES.index("rsi14"), -1, -1], "t": [50.0, 0, 0], "l": [1, -1, -1], "r": [2, -1, -1], "v": [0.0, -1.0, 1.0], "c": [100.0, 50.0, 50.0]}
    side = {"auc": 0.5, "picked": 100, "win": 45.0, "avg_r": avg_r, "all_avg_r": -0.1, "base_win": 40.0}
    return {"trained": "2026-12-20T16:00:00+05:30", "version": AI.MODEL_VERSION, "models": {"long": {"base": 0.0, "trees": [split]}, "short": {"base": -2.0, "trees": [LEAF]}},
            "threshold": {"long": 0.6, "short": 0.6}, "test_days": days, "test": {"long": side, "short": side}}


@pytest.fixture()
def picks(monkeypatch):
    data = {f"S{k}": candles(k) for k in range(6)} | {"LATE": candles(9, cut=5)}
    monkeypatch.setattr(AI, "load", lambda: model(-0.14))
    monkeypatch.setattr(AI, "_symbols", lambda: list(data))
    monkeypatch.setattr(AI.D, "intraday_5m", lambda s, live=None: data[s])
    monkeypatch.setattr(AI, "_PICKS", {"key": None, "d": None, "busy": False})
    return lambda now: AI.picks(now=pd.Timestamp(now, tz="Asia/Kolkata"), wait=True)


def test_ranked_with_levels_and_reasons(picks):
    d = picks("2026-12-21 16:00")
    assert d["stocks"] == 6 and "LATE" not in [p["symbol"] for p in d["picks"]]
    assert [p["over"] for p in d["picks"]] == sorted((p["over"] for p in d["picks"]), reverse=True)
    p = d["picks"][0]
    assert p["side"] == "buy" and p["stop"] < p["price"] < p["target"] and p["why"]
    assert (p["target"] - p["price"]) / (p["price"] - p["stop"]) == pytest.approx(AI.TARGET_ATR / AI.STOP_ATR, abs=0.02)
    assert d["signals"] == 0 and d["note"]                # after the close nothing can start


def test_a_signal_only_while_a_trade_can_start(picks):
    d = picks("2026-12-21 11:00")
    assert d["note"] is None and d["signals"] == sum(p["chance"] >= p["need"] for p in d["picks"])


def test_the_verdict_never_flatters():
    assert AI.verdict(model(-0.14))["level"] == "practice" and "-0.14R" in AI.verdict(model(-0.14))["text"]
    assert AI.verdict(model(0.2, days=8))["level"] == "practice"          # too few days
    assert AI.verdict(model(0.2))["level"] == "some"
