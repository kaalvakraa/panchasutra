"""The smart trailing stop (lab/trail.py) and its use in the swing, index, AI and paper systems."""
import numpy as np
import pytest

from lab import live as LV
from lab import swing as S
from lab import swing_live as SL
from lab import trail as T


def bars(closes, spread=1.0):
    c = np.asarray(closes, float)
    o = np.r_[c[0], c[:-1]]
    return o, np.maximum(o, c) + spread, np.minimum(o, c) - spread, c, np.full(len(c), 2.0)


def test_it_waits_then_protects_then_follows_and_never_goes_back():
    e, risk = 100.0, 4.0
    assert T.move(1, e, risk, 96, 105.9, 2.0) == 96                    # under 1.5R: untouched
    assert T.move(1, e, risk, 96, 106, 2.0, 0.002) == pytest.approx(100.2)      # the entry plus costs
    assert T.move(1, e, risk, 96, 110, 2.0) == 102                     # 4 ATR behind the best price
    assert T.move(1, e, risk, 96, 112, 2.0) == 106                     # 3 ATR from 3R
    assert T.move(1, e, risk, 96, 124, 2.0) == 119                     # 2.5 ATR from 6R
    assert T.move(1, e, risk, 119, 124, 9.0) == 119                    # a wilder market never lowers it


def test_shorts_mirror_longs():
    for best in (106, 110, 112, 124):
        long = T.move(1, 100, 4, 96, best, 2.0, 0.002)
        short = T.move(-1, 100, 4, 104, 200 - best, 2.0, 0.002)
        assert short == pytest.approx(200 - long)


def test_a_trade_without_a_first_stop_gets_one_only_in_profit():
    assert T.move(1, 100, 4, None, 104, 2.0) is None
    assert T.move(1, 100, 4, None, 110, 2.0) == 102


def test_follow_uses_only_earlier_candles():
    o, h, l, c, a = bars([100, 100, 104, 108, 112, 116, 120, 110, 100])
    j, px, why, path = T.follow(o, h, l, c, a, 1, 96.0)
    assert why == "trail" and px > 100 and path[0] == 96
    j2, px2, _, _ = T.follow(o[:j + 1], h[:j + 1], l[:j + 1], c[:j + 1], a[:j + 1], 1, 96.0)
    assert (j, px) == (j2, px2)                                        # later candles change nothing
    assert all(b >= x for x, b in zip(path, path[1:]))


def test_follow_fills_a_gap_at_the_open():
    o, h, l, c, a = bars([100, 100, 100, 100])
    o[2] = h[2] = l[2] = c[2] = 80.0
    assert T.follow(o, h, l, c, a, 1, 95.0)[:3] == (2, 80.0, "stop")


def test_every_built_in_system_offers_it():
    assert "smart" in S.EXITS and SL.EXIT_NAMES["smart"] and S.MAX_DAYS["smart"] and "smart" in LV.EXITS
    o, h, l, c, a = bars([100, 100, 104, 108, 112, 116, 120, 110, 100])
    j, px, why, tgt = LV._walk({"o": o, "h": h, "l": l, "c": c, "atr": a}, 1, 96.0, 100.0, 4.0, 8, "smart")
    assert why == "trail stop" and tgt is None and px > 100
    f = {"o": o, "h": h, "l": l, "c": c, "atr": a, "n": len(c)}
    assert S.follow(f, 1, 96.0, "smart")[1] > 100
