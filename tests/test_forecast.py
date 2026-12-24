"""The 5-day model (ps/forecast.py): no look-ahead, an honest record, and a ranking with reasons. Synthetic prices."""
import numpy as np
import pandas as pd
import pytest

from ps import forecast as FO
from ps import xai as X


def prices(n_days=560, n=60, seed=3, drift=0.0):
    """Random walks; with `drift`, a stock's strength over the last 60 days carries on (something to learn)."""
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("2023-01-02", periods=n_days, tz="Asia/Kolkata")
    lean = np.repeat(rng.standard_normal((n_days // 60 + 1, n)), 60, axis=0)[:n_days] * drift
    c = 100 * np.exp(np.cumsum(rng.standard_normal((n_days, n)) * 0.015 + lean, axis=0))
    o = np.vstack([c[:1], c[:-1]]) * (1 + rng.standard_normal((n_days, n)) * 0.002)
    out = {}
    for k in range(n):
        out[f"S{k}"] = pd.DataFrame({"open": o[:, k], "high": np.maximum(o, c)[:, k] * 1.004, "low": np.minimum(o, c)[:, k] * 0.996, "close": c[:, k],
                                     "volume": rng.uniform(1e5, 2e5, n_days)}, index=days)
    return out


@pytest.fixture()
def small(tmp_path, monkeypatch):
    monkeypatch.setattr(FO, "FILE", tmp_path / "forecast.json")
    monkeypatch.setattr(FO, "TREES", {"rel": dict(trees=12, lr=0.2, max_depth=3), "top": dict(trees=12, lr=0.2, max_depth=3)})
    monkeypatch.setattr(FO, "_MODEL", {"m": None, "mtime": None})
    monkeypatch.setattr(FO, "_TODAY", {"key": None, "d": None})


def test_a_feature_never_changes_when_later_days_arrive():
    d = prices(330, 35)
    p = FO.panel(d, d.get)
    whole = FO.features(p)
    early = FO.features({k: v.iloc[:-7] for k, v in p.items()})
    for k in FO.NAMES:
        np.testing.assert_allclose(whole[k][:-7], early[k], rtol=1e-4, atol=1e-5, equal_nan=True, err_msg=k)


def test_the_record_finds_a_real_pattern_and_no_pattern_in_noise(small):
    d = prices(drift=0.006)
    good = FO.train(d, d.get, log=lambda *_: None, blocks=2, block=60)["record"]
    assert good["edge"] > 0.5 and good["t"] > 2 and good["top10"] - good["average"] == pytest.approx(good["edge"], abs=0.02)
    assert good["after_cost"] == pytest.approx(good["top10"] - 0.22, abs=0.011)
    d = prices(seed=9)
    assert abs(FO.train(d, d.get, log=lambda *_: None, blocks=2, block=60)["record"]["edge"]) < 0.6


def test_training_rows_end_before_the_checked_block(small, monkeypatch):
    seen = []
    real = FO._fit
    monkeypatch.setattr(FO, "_fit", lambda f, m, y, t: (seen.append(np.flatnonzero(m.any(axis=1)).max()), real(f, m, y, t))[1])
    d = prices()
    FO.train(d, d.get, log=lambda *_: None, blocks=2, block=60)
    n = 560
    assert seen[0] < n - 120 - FO.AHEAD and seen[1] < n - 60 - FO.AHEAD       # the answers were known before the block
    assert seen[2] == n - FO.AHEAD - 1                                          # the model in use learns from every known answer


def test_the_ranking_explains_itself(small, monkeypatch):
    d = prices(drift=0.006)
    FO.train(d, d.get, log=lambda *_: None, blocks=1, block=60)
    p = FO.panel(d, d.get)
    monkeypatch.setattr(FO, "panel", lambda *a: p)
    got = FO.picks(5)
    assert [x["rank"] for x in got["picks"]] == [1, 2, 3, 4, 5] and got["ranked"] == 60
    top = got["picks"][0]
    assert top["stop"] < top["close"] and len(top["why"]) == 3
    e = FO.explain(top["symbol"])
    assert e["place"] == 1 and "place 1 of 60" in e["text"] and FO.explain("NOPE") is None
    m, x = FO.load(), FO._TODAY["d"]["x"][0]
    phi, expected = X.shap_values(m["models"]["top"], x)
    assert expected + phi.sum() == pytest.approx(float(X.margin(m["models"]["top"], x)[0]))


def test_without_a_model_it_says_so(small):
    got = FO.picks()
    assert got["picks"] == [] and "not been trained" in got["note"] and FO.explain("S1") is None and FO.due()


def test_the_top_10_does_not_wait_for_the_table_and_it_is_made_once(small, monkeypatch):
    import threading
    import time
    d = prices(drift=0.006)
    FO.train(d, d.get, log=lambda *_: None, blocks=1, block=60)
    p, go, made = FO.panel(d, d.get), threading.Event(), []

    def slow(*a):
        made.append(1)
        assert go.wait(20)
        return p
    monkeypatch.setattr(FO, "panel", slow)
    monkeypatch.setattr(FO, "_WARM", {"on": False, "failed": None, "until": 0.0})
    t = time.monotonic()
    for s in ("S1", "S2", "S3"):
        with pytest.raises(X.NotYet):
            X.explain(s, "eod", wait=False)
    assert time.monotonic() - t < 2
    got = []
    waiting = [threading.Thread(target=lambda: got.append(FO.picks(1)["ranked"])) for _ in range(3)]          # other screens asking meanwhile
    [w.start() for w in waiting]
    go.set()
    [w.join(20) for w in waiting]
    assert got == [60, 60, 60] and made == [1]
    assert X.explain("S1", "eod", wait=False)["of"] == 60


def test_a_table_that_cannot_be_made_is_not_waited_for_again_and_again(small, monkeypatch):
    import time
    d = prices(drift=0.006)
    FO.train(d, d.get, log=lambda *_: None, blocks=1, block=60)
    monkeypatch.setattr(FO, "panel", lambda *a: 1 / 0)
    monkeypatch.setattr(FO, "_WARM", {"on": False, "failed": None, "until": 0.0})
    with pytest.raises(X.NotYet):
        FO.explain("S1", wait=False)
    end = time.monotonic() + 10
    while FO._WARM["on"] and time.monotonic() < end:
        time.sleep(0.01)
    assert FO.explain("S1", wait=False) is None                # the older model's reasons are shown instead
