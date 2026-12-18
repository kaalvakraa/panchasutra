import numpy as np
import pandas as pd

from ps import indicators as I
from tests.helpers import walk


def ref_rsi(close, n):
    """Plain-loop Wilder RSI, written independently of the vectorised one."""
    d = np.diff(close)
    gains, losses = np.maximum(d, 0), np.maximum(-d, 0)
    ag, al = gains[:n].mean(), losses[:n].mean()
    out = [np.nan] * (n + 1)
    out[n] = 100 - 100 / (1 + ag / al)
    for i in range(n, len(d)):
        ag = (ag * (n - 1) + gains[i]) / n
        al = (al * (n - 1) + losses[i]) / n
        out.append(100 - 100 / (1 + ag / al))
    return np.array(out)


def test_rsi_matches_wilder_reference():
    df = walk(200, seed=3)
    got = I.rsi(df["close"], 14).to_numpy()
    exp = ref_rsi(df["close"].to_numpy(), 14)
    assert np.allclose(got[14:], exp[14:], atol=1e-9)
    assert np.isnan(got[:14]).all()


def test_rsi_extremes():
    up = pd.Series(np.arange(1, 40, dtype=float))
    assert I.rsi(up, 14).iloc[-1] == 100
    flat = pd.Series([5.0] * 40)
    assert I.rsi(flat, 14).iloc[-1] == 50


def test_dmi_follows_trend():
    df = walk(150, seed=1, drift=0.004)
    pdi, mdi, adx = I.dmi(df["high"], df["low"], df["close"], 14)
    assert pdi.iloc[-1] > mdi.iloc[-1]
    assert 0 <= adx.iloc[-1] <= 100
    df = walk(150, seed=1, drift=-0.004)
    pdi, mdi, _ = I.dmi(df["high"], df["low"], df["close"], 14)
    assert mdi.iloc[-1] > pdi.iloc[-1]


def test_ichimoku_cloud_is_displaced_26_bars():
    df = walk(120, seed=2)
    f = I.build(df, False)
    h, l = df["high"], df["low"]
    conv = (h.rolling(9).max() + l.rolling(9).min()) / 2
    base = (h.rolling(26).max() + l.rolling(26).min()) / 2
    assert np.isclose(f["span_a"].iloc[-1], ((conv + base) / 2).iloc[-27])
    assert f["cloud_top"].iloc[-1] == max(f["span_a"].iloc[-1], f["span_b"].iloc[-1])


def test_narrow_range_and_range_position():
    df = walk(30, seed=4)
    c = df["close"].iloc[-1]
    df.iloc[-1, df.columns.get_loc("open")] = c
    df.iloc[-1, df.columns.get_loc("high")] = c + 0.0001
    df.iloc[-1, df.columns.get_loc("low")] = c - 0.0001
    f = I.build(df, False)
    assert f["range"].iloc[-1] < f["min_range_prev3"].iloc[-1]
    assert f["min_range_prev3"].iloc[-1] == (df["high"] - df["low"]).iloc[-4:-1].min()
    assert 0 <= f["range_pos"].dropna().min() and f["range_pos"].dropna().max() <= 1


def test_intraday_vwap_resets_each_day_and_first_low():
    df = walk(150, intraday=True, seed=5)
    f = I.build(df, True)
    day2 = df.index.date == df.index.date[-1]
    first = df[day2].iloc[0]
    assert np.isclose(f["vwap"][day2].iloc[0], (first.high + first.low + first.close) / 3)
    assert (f["first_low"][day2] == first.low).all()


def test_every_field_the_filters_use_exists():
    import json
    from pathlib import Path
    from ps import engine as E
    fl = json.loads((Path(__file__).resolve().parent.parent / "ps" / "filters" / "panchasutra_filters.json").read_text())
    assert len(fl) == 28
    for f in fl:
        assert E.validate(f, I.FIELDS) == [], f["name"]
