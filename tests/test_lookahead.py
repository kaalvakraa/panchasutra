"""Look-ahead checks: nothing a filter or the SHAP model sees at a bar may depend on a later bar."""
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from ps import engine as E
from ps import indicators as I
from ps import xai as XAI

from helpers import walk

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("intraday", [False, True])
def test_every_indicator_at_a_bar_is_the_same_without_the_later_bars(intraday):
    df = walk(420, seed=5, intraday=intraday)
    full = I.build(df, intraday)
    for k in (60, 130, 211, 300, 419):
        part = I.build(df.iloc[:k + 1], intraday)
        a, b = part.iloc[-1], full.iloc[k]
        for col in full.columns:
            x, y = a[col], b[col]
            assert (pd.isna(x) and pd.isna(y)) or np.isclose(x, y, rtol=1e-9, atol=1e-9), (col, k, x, y)


def test_shap_features_at_a_bar_are_the_same_without_the_later_bars():
    df = walk(400, seed=6)
    full = XAI.feature_table(I.build(df, False))
    part = XAI.feature_table(I.build(df.iloc[:251], False))
    pd.testing.assert_series_equal(part.iloc[-1], full.iloc[250], check_names=False)


def test_no_filter_looks_at_a_future_bar():
    for f in json.loads((ROOT / "ps/filters/panchasutra_filters.json").read_text()):
        for r in E.refs(f):
            assert E.parse(r)[2] <= 0
    with pytest.raises(ValueError):
        E.parse("d.close[1]")


def test_shap_training_never_sees_the_test_period():
    t = np.arange(1000, dtype="int64")
    t_end = t + 5                                     # each answer is known 5 bars later
    tr, te = XAI.split(t, t_end)
    assert te.sum() > 100 and tr.sum() > 700
    assert t_end[tr].max() < t[te].min()              # every training answer is known before the first test row
    assert not (tr & te).any()


def test_shap_rows_record_when_each_answer_is_known(monkeypatch):
    frames = {s: walk(600, seed=i) for i, s in enumerate("ABC")}
    monkeypatch.setattr(XAI.D, "_load", lambda sym, tf: frames[sym])
    X, y, t, t_end = XAI.training_rows("eod", list("ABC"), log=lambda *a: None)
    ahead = XAI.KINDS["eod"]["ahead"]
    assert len(X) == len(y) == len(t) == len(t_end) and (t_end > t).all()
    idx = frames["A"].index.asi8
    pos = np.searchsorted(idx, t[: 50])
    assert (t_end[:50] == idx[pos + ahead]).all()
