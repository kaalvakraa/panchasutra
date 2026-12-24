"""The explanation model: gradient-boosted trees and exact SHAP values (ps/xai.py)."""
import math
from itertools import combinations

import numpy as np
import pandas as pd

from ps import indicators as I
from ps import xai as X


def _data(n=4000, seed=1):
    rng = np.random.default_rng(seed)
    Xm = rng.normal(size=(n, 5))
    logit = 1.5 * Xm[:, 0] - 1.0 * (Xm[:, 1] > 0.5) + 0.8 * Xm[:, 0] * (Xm[:, 2] > 0)
    y = (rng.random(n) < 1 / (1 + np.exp(-logit))).astype(float)
    return Xm, y


def test_model_learns_and_ranks():
    Xm, y = _data()
    m = X.fit(Xm[:3000], y[:3000], trees=60)
    a = X.auc(y[3000:], X.margin(m, Xm[3000:]))
    assert a > 0.75
    p = X.predict(m, Xm[:5])
    assert ((p > 0) & (p < 1)).all()


def test_shap_values_add_up_and_match_brute_force():
    Xm, y = _data(1500, 2)
    m = X.fit(Xm, y, trees=8)
    x = Xm[7]
    phi, expected = X.shap_values(m, x)
    assert math.isclose(phi.sum() + expected, float(X.margin(m, x)[0]), rel_tol=1e-9, abs_tol=1e-9)
    # brute force over all features with the same value function
    d = len(x)

    def v(S):
        return m["base"] + sum(X._cond_exp(t, x, frozenset(S)) for t in m["trees"])

    for i in range(d):
        rest = [j for j in range(d) if j != i]
        tot = 0.0
        for n in range(d):
            for S in combinations(rest, n):
                w = math.factorial(n) * math.factorial(d - n - 1) / math.factorial(d)
                tot += w * (v(set(S) | {i}) - v(S))
        assert math.isclose(tot, phi[i], abs_tol=1e-9)
    # a feature no tree splits on gets nothing
    assert abs(phi[3]) < 1e-12 or any(3 in t["f"] for t in m["trees"])


def test_features_from_indicators():
    rng = np.random.default_rng(3)
    c = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 300)))
    df = pd.DataFrame({"open": c, "high": c * 1.01, "low": c * 0.99, "close": c, "volume": rng.integers(1000, 5000, 300).astype(float)},
                      index=pd.date_range("2025-01-01", periods=300, freq="B"))
    ft = X.feature_table(I.build(df, False))
    assert list(ft.columns) == X.NAMES
    assert ft.iloc[-1].notna().all()


def test_train_and_explain_on_saved_history(tmp_path, monkeypatch):
    rng = np.random.default_rng(4)
    store = {}
    for s in ("AAA", "BBB", "CCC"):
        c = 100 * np.exp(np.cumsum(rng.normal(0, 0.012, 700)))
        store[s] = pd.DataFrame({"open": c, "high": c * 1.01, "low": c * 0.99, "close": c,
                                 "volume": rng.integers(1000, 5000, 700).astype(float)},
                                index=pd.date_range("2023-01-02", periods=700, freq="B", tz="Asia/Kolkata"))
    monkeypatch.setattr(X, "DIR", tmp_path)
    monkeypatch.setattr(X.D, "_load", lambda sym, tf: store.get(sym))
    monkeypatch.setattr(X.D, "frames", lambda sym, tfs, **k: {"d": I.build(store[sym], False)})
    X._MODELS.clear()
    X._CACHE.clear()
    s = X.train("eod", symbols=list(store))
    assert s["rows"] > 1000 and s["auc"] is not None
    e = X.explain("AAA", "eod")
    assert e["method"] == "SHAP" and 0 < e["chance"] < 1 and e["items"]
    assert "chance to close higher 5 trading days later" in e["text"]
    assert X.explain("AAA", "combined")["chance"] == e["chance"]
    X._MODELS.clear()
    assert X.summary("eod")["rows"] == s["rows"]          # saved and read back
