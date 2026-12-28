"""Targets and trailing stops (ps/levels.py)."""
import pytest

from ps import levels as L


def test_targets_in_order_and_split():
    assert L.targets([110, 120, 130], 1, 100) == [{"price": 110, "percent": 40}, {"price": 120, "percent": 30}, {"price": 130, "percent": 30}]
    assert [t["price"] for t in L.targets([{"price": 90}, {"price": ""}, {"price": 80}], -1, 100)] == [90, 80]
    assert L.targets([], 1, 100) == [] and sum(L.split(7)) == 100


@pytest.mark.parametrize("raw, sgn, stop, says", [
    ([99], 1, 95, "Target 1 must be above the entry"), ([110, 105], 1, 95, "Target 2 must be above target 1"),
    ([110, 110], 1, 95, "Target 2"), ([101], -1, 105, "below the entry"), (["x"], 1, 95, "Target 1 must be a number"),
    ([float("nan")], 1, 95, "more than 0"), ([True], 1, 95, "number"),
    ([{"price": 110, "percent": 80}, {"price": 120, "percent": 30}], 1, 95, "at most 100%"),
    ([{"price": 110, "percent": 50}], 1, None, "stop loss"), ([{"price": 110, "percent": 50}, 120], 1, 95, "or none of them"),
    (list(range(101, 112)), 1, 95, "At most 10")])
def test_targets_refused(raw, sgn, stop, says):
    with pytest.raises(ValueError, match=says):
        L.targets(raw, sgn, 100, stop)


def test_whole_shares():
    t3 = L.targets([110, 120, 130], 1, 100)
    assert L.quantities(10, t3) == [4, 3, 3] and L.quantities(2, t3) == [1, 1, 0] and L.quantities(1, t3) == [1, 0, 0]
    for q in range(1, 200):
        assert sum(L.quantities(q, t3)) == q
    half = L.targets([{"price": 110, "percent": 50}], 1, 100, 95)
    assert L.quantities(11, half) == [5] and L.quantities(0, half) == [0]


def test_trail_checked():
    assert L.trail(True) == {"mode": "smart"} and L.trail(False) == {"mode": "off"} and L.trail(None) == {"mode": "off"}
    assert L.trail({"mode": "percent"}, 95, "intraday") == {"mode": "percent", "value": 1.0, "start": "r", "start_r": 1.0}
    assert L.trail({"mode": "step", "value": 1, "by": .5, "start": "now"}, 95) == {"mode": "step", "value": 1.0, "by": .5, "start": "now"}
    for bad in ({"mode": "x"}, {"mode": "percent", "value": 25}, {"mode": "percent", "value": -1}, {"mode": "rupees"}, {"mode": "candle", "value": 1.5},
                {"mode": "step", "value": 1, "by": 2}, {"mode": "atr", "start": "later"}, 5):
        with pytest.raises(ValueError):
            L.trail(bad, 95)
    with pytest.raises(ValueError, match="stop loss first"):
        L.trail({"mode": "atr"})


@pytest.mark.parametrize("cfg, best, want", [
    ({"mode": "percent", "value": 5, "start": "now"}, 120, 114), ({"mode": "rupees", "value": 3, "start": "now"}, 120, 117),
    ({"mode": "atr", "value": 2, "start": "now"}, 120, 116), ({"mode": "step", "value": 1, "by": .5, "start": "now"}, 111, 95),
    ({"mode": "candle", "value": 2, "start": "now"}, 120, 107.99), ({"mode": "percent", "value": 5, "start": "r", "start_r": 3}, 120, 90),
    ({"mode": "percent", "value": 5, "start": "t1"}, 120, 90), ({"mode": "off"}, 120, 90)])
def test_moves_long_and_mirrored_short(cfg, best, want):
    assert L.move(cfg, 1, 100, 10, 90, best, atr=2, extreme=108) == pytest.approx(want)
    if cfg["mode"] not in ("percent", "candle"):
        assert L.move(cfg, -1, 100, 10, 110, 200 - best, atr=2) == pytest.approx(200 - want)


def test_never_loosens():
    import random
    r = random.Random(4)
    for _ in range(4000):
        sgn, m = r.choice((1, -1)), r.choice(L.MODES[1:])
        cfg = {"mode": m, "value": r.randint(1, 5), "by": 1, "start": r.choice(("now", "r", "t1")), "start_r": 1}
        entry, risk, best, stop = 100, 5, 100, 100 - sgn * 5
        for _ in range(12):
            best = max(best, best + r.uniform(-3, 4)) if sgn > 0 else min(best, best - r.uniform(-3, 4))
            new = L.move(cfg, sgn, entry, risk, stop, best, r.uniform(.5, 4), .002, r.random() < .5, best - sgn * r.uniform(0, 9))
            assert sgn * (new - stop) >= 0
            stop = new


def test_after_a_target():
    t = L.targets([110, 120, 130], 1, 100)
    assert L.after_target("leave", 1, 100, 5, 95, t, 1) == 95
    assert L.after_target("entry", 1, 100, 5, 95, t, 1, .003) == 100.3
    assert L.after_target("entry", 1, 100, 20, 80, t, 1) == 80                 # target 1 is nearer than 1R
    assert L.after_target("step", 1, 100, 5, 95, t, 2) == 110 and L.after_target("step", 1, 100, 5, 115, t, 2) == 115


def test_words():
    for m in L.MODES:
        assert L.words(L.trail({"mode": m, "value": 2}, 95))


def test_targets_added_to_a_trade_that_has_sold_a_part():
    two = L.targets([115, 125], 1, 108, 95, first=2, used=40, ref="the price now")
    assert [t["percent"] for t in two] == [30, 30]
    assert sum(t["percent"] for t in L.targets([110 + i for i in range(7)], 1, 100, first=2, used=40)) == pytest.approx(60, abs=1e-6)
    with pytest.raises(ValueError, match="Target 2 must be above the price now"):
        L.targets([107], 1, 108, 95, first=2, used=40, ref="the price now")
    with pytest.raises(ValueError, match="add up to 110%"):
        L.targets([{"price": 115, "percent": 70}], 1, 108, 95, first=2, used=40)
    with pytest.raises(ValueError, match="At most 10"):
        L.targets(list(range(111, 121)), 1, 100, 95, first=2, used=40)


def test_a_price_over_ten_thousand_is_written_whole():
    assert [L.plain(x) for x in (143500.55, 1000000.0, 110, .05, 1234.5)] == ["143500.55", "1000000", "110", "0.05", "1234.5"]
    with pytest.raises(ValueError, match="143500.55"):
        L.targets([143500], 1, 143500.55)
    assert "₹12345.67 behind" in L.words({"mode": "rupees", "value": 12345.67, "start": "now"})
