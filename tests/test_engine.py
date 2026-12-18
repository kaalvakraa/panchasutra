import pandas as pd

from ps import engine as E


def fr(**tfs):
    return {tf: pd.DataFrame(cols) for tf, cols in tfs.items()}


DMI_UP = {"name": "x", "timeframe": "1d", "all": [{"field": "d.pdi14", "op": ">", "ref": "d.mdi14"},
                                                    {"field": "d.pdi14[-1]", "op": "<=", "ref": "d.mdi14[-1]"}]}


def test_crossover_matches_only_on_the_cross_bar():
    f = fr(d={"pdi14": [10, 20, 30], "mdi14": [25, 25, 25]})
    r = E.evaluate(f, DMI_UP)
    assert r["match"] and r["passed"] == 2
    f = fr(d={"pdi14": [10, 30, 31], "mdi14": [25, 25, 25]})       # crossed one bar earlier
    assert not E.evaluate(f, DMI_UP)["match"]


def test_between_is_exclusive_and_between_incl_is_inclusive():
    f = fr(d={"rsi14": [40.0]})
    assert E.check(f, {"field": "d.rsi14", "op": "between", "ref": [40, 42]})["ok"] is False
    assert E.check(f, {"field": "d.rsi14", "op": "between_incl", "ref": [38, 40]})["ok"] is True


def test_mult_scales_the_right_side():
    f = fr(d={"volume": [100, 100, 160], "vol_sma5": [100, 100, 100]})
    c = {"field": "d.volume", "op": ">", "ref": "d.vol_sma5[-1]", "mult": 1.5}
    r = E.check(f, c)
    assert r["ok"] and r["values"] == {"lhs": 160, "rhs": 150}


def test_sequence_falling_then_turn():
    # +DI fell 5 bars in a row, then turned up (filter #10)
    flt = {"name": "x", "timeframe": "1d", "all": [{"field": "d.pdi14", "op": ">", "ref": "d.pdi14[-1]"},
                                                   {"sequence": "d.pdi14", "from": -1, "steps": 5, "direction": "falling"}]}
    f = fr(d={"pdi14": [30, 28, 26, 24, 22, 20, 21]})
    assert E.evaluate(f, flt)["match"]
    f = fr(d={"pdi14": [30, 28, 29, 24, 22, 20, 21]})
    assert not E.evaluate(f, flt)["match"]


def test_mixed_timeframes_and_numbers():
    flt = {"name": "gfs", "timeframe": "1d", "all": [{"field": "mo.rsi14", "op": ">", "ref": 60}, {"field": "w.rsi14", "op": ">", "ref": 60},
                                                    {"field": "d.rsi14", "op": "between_incl", "ref": [38, 42]}]}
    f = fr(mo={"rsi14": [65.0]}, w={"rsi14": [61.0]}, d={"rsi14": [39.0]})
    assert E.evaluate(f, flt)["match"]


def test_missing_data_is_not_a_match():
    f = fr(d={"pdi14": [20.0], "mdi14": [10.0]})                    # no bar before: [-1] missing
    r = E.evaluate(f, DMI_UP)
    assert not r["match"] and r["missing"]
    assert E.check(f, {"field": "h1.rsi14", "op": ">", "ref": 60})["ok"] is None


def test_quirk_fix_swaps_the_volume_reference():
    flt = {"name": "x", "timeframe": "15m", "all": [{"field": "m15.volume", "op": ">", "ref": "d.vol_sma20"}],
           "fix": {"replace_refs": {"d.vol_sma20": "m15.vol_sma20"}}}
    assert E.apply_fix(flt)["all"][0]["ref"] == "m15.vol_sma20"
    assert E.timeframes(E.apply_fix(flt)) == {"m15"}


def test_validate_catches_bad_definitions():
    assert E.validate({"name": "x", "timeframe": "1d", "all": [{"field": "d.nope", "op": ">", "ref": 1}]}, ["close"])
    assert E.validate({"name": "x", "timeframe": "1d", "all": [{"field": "q.close", "op": ">", "ref": 1}]}, ["close"])
