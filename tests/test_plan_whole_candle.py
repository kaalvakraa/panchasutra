"""24 Dec 2026: the Top 10's intraday trade plans were made from the first five minutes of the last 15-minute candle, or
from a candle an hour old: the plan read the stored candles only (a broker's are downloaded once, when the app opens),
and took a candle for finished by the clock alone. Levels above Rs 1,000 were not on the NSE's price steps, and "1.5 : 1"
said nothing of the costs, which on such narrow stops take most of it."""
import os

import pandas as pd
import pytest

from lab import bars as B
from ps import live as LIVE
from ps import plan as PLAN
from sm import market as M

DAY = "2026-12-24 "
SAIL = [("15:00", 153.13, 153.58, 153.06, 153.40), ("15:05", 153.40, 153.55, 153.10, 153.50), ("15:10", 153.50, 153.50, 153.21, 153.22),
        ("15:15", 153.25, 153.25, 152.93, 153.25), ("15:20", 153.25, 153.28, 152.71, 152.89), ("15:25", 152.90, 153.00, 152.85, 152.95)]


def ist(s):
    return pd.Timestamp(s, tz=M.IST).to_pydatetime()


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(B, "ROOT", tmp_path)
    monkeypatch.setattr(M, "is_trading_day", lambda d=None: True)
    for k, v in (("BARS", {}), ("_FEED", {"t": 0.0}), ("_WM", {"t": 0.0})):
        monkeypatch.setattr(LIVE, k, v)
    PLAN._CACHE.clear()

    class App:
        def clock(self, t):
            monkeypatch.setattr(M, "now_ist", lambda: ist(DAY + t))
            monkeypatch.setattr(LIVE.time, "time", lambda: ist(DAY + t).timestamp())

        def store(self, candles, downloaded):
            old = pd.date_range("2026-12-23 09:15", periods=75, freq="5min", tz=M.IST)
            d = pd.DataFrame({"open": 153.2, "high": 153.45, "low": 152.95, "close": 153.2, "volume": 1000.0}, index=old)
            for t, *ohlc in candles:
                d.loc[pd.Timestamp(DAY + t, tz=M.IST)] = [*ohlc, 1000.0]
            p = B.path("SAIL", "5m")
            if p.exists():
                p.unlink()
            B.save("SAIL", "5m", d)
            ns = int(ist(DAY + downloaded).timestamp() * 1e9)
            os.utime(p, ns=(ns, ns))

        def live(self, minutes, feed):
            LIVE.BARS["SAIL"] = {int(ist(DAY + t).timestamp()): [o, h, l, c, 100.0] for t, o, h, l, c in minutes}
            LIVE._FEED["t"] = ist(DAY + feed).timestamp()

        def plan(self, bias="bear"):
            return PLAN.for_symbol("SAIL", "intraday", bias)
    yield App()
    PLAN._CACHE.clear()


def test_the_clock_alone_does_not_finish_a_candle(app):
    app.store(SAIL[:4], "15:20:20")                    # downloaded at 15:20: the 15:15 candle has five of its fifteen minutes
    app.clock("15:40")
    p = app.plan()
    assert p["bar"] == DAY + "15:00" and p["entry"] == 153.05
    assert (p["entry"], p["stop"]) != (152.92, 153.25)                       # what the screen said


def test_the_whole_candle_is_used_once_it_is_in(app):
    app.store(SAIL, "16:07")
    app.clock("16:10")
    p = app.plan()
    assert p["bar"] == DAY + "15:15" and p["entry"] == 152.70 and p["stop"] == pytest.approx(153.28, abs=0.011)
    assert "over" in p["bar_note"]


def test_with_a_broker_the_plan_follows_the_live_candles_not_the_mornings_file(app):
    app.store([("09:15", 150, 150.5, 149.5, 150), ("09:20", 150, 150.2, 149.8, 150)], "09:25")
    app.live([(f"13:{m:02d}", 153, 153 + m / 100, 152.5, 153) for m in range(0, 46)], "13:46")
    app.clock("13:46:10")
    p = app.plan()
    assert p["bar"] == DAY + "13:30" and p["entry"] == 152.49 and p["bar_note"] is None


def test_a_plan_made_as_the_candle_closes_is_not_kept_without_its_last_minute(app):
    mins = [(f"13:{m:02d}", 153, 153.2, 152.8, 153) for m in range(0, 44)] + [("13:44", 153, 153.1, 151.0, 151.2)]
    app.store([], "09:25")
    app.live(mins, "13:45:01")
    app.clock("13:45:01")
    assert app.plan()["bar"] == DAY + "13:15"           # 13:44's prices are not all in yet
    LIVE._FEED["t"] = ist(DAY + "13:45:05").timestamp()
    app.clock("13:45:05")
    p = app.plan()
    assert p["bar"] == DAY + "13:30" and p["entry"] == 150.99


def test_half_downloaded_and_live_candles_make_one_whole(app):
    app.store([("13:30", 153, 153.9, 152.6, 153.5)], "13:32")               # the stored part saw the high
    app.live([(f"13:{m:02d}", 153, 153.2, 152.4, 153) for m in range(32, 45)], "13:46")      # the live part the low
    app.clock("13:46:10")
    h, l = PLAN._bars("SAIL", "m15")["high"], PLAN._bars("SAIL", "m15")["low"]
    assert (h, l) == (153.9, 152.4)


def test_a_day_downloaded_before_the_close_is_not_a_finished_day(app):
    d = pd.DataFrame({"open": 150.0, "high": [155.0] * 20 + [152.0], "low": 148.0, "close": 150.0, "volume": 1.0},
                     index=pd.date_range("2026-12-04 09:15", periods=21, freq="D", tz=M.IST))
    B.save("SAIL", "1d", d)
    app.clock("16:00")
    for at, bar in (("14:00", "2026-12-23"), ("15:50", "2026-12-24")):
        ns = int(ist(DAY + at).timestamp() * 1e9)
        os.utime(B.path("SAIL", "1d"), ns=(ns, ns))
        assert PLAN.for_symbol("SAIL", "eod", "bull")["bar"].startswith(bar)


def test_a_candle_the_app_was_opened_in_is_not_a_signal_bar(app):
    """Opened at 15:13: two minutes of the 15:00 candle are not that candle."""
    app.store([], "15:12")
    app.live([(f"15:{m}", 153, 153.1, 152.9, 153) for m in (13, 14)] + [(f"15:{m}", 153, 153.1, 152.9, 153) for m in range(15, 17)], "15:17")
    app.clock("15:17:10")
    p = app.plan()
    assert p["bar"].startswith("2026-12-23") and "Old levels" in p["bar_note"]
    app.store([("15:00", 153, 154.5, 151.5, 153), ("15:05", 153, 153.2, 152.8, 153), ("15:10", 153, 153.2, 152.8, 153)], "15:18")      # the broker's candles arrive
    app.clock("15:18:10")
    p = app.plan()
    assert p["bar"] == DAY + "15:00" and p["entry"] == 151.49


def test_old_levels_say_so(app):
    app.store([("09:15", 150, 150.5, 149.5, 150), ("09:20", 150, 150.2, 149.8, 150), ("09:25", 150, 150.2, 149.8, 150), ("09:30", 150, 150.2, 149.8, 150)], "09:35")
    app.clock("11:00")
    assert "closed at 09:30" in app.plan()["bar_note"]


@pytest.mark.parametrize("price,step", [(153, 0.01), (249.99, 0.01), (250, 0.05), (972, 0.05), (1000, 0.05), (1065, 0.10), (5000, 0.10),
                                        (8346, 0.50), (10000, 0.50), (15000, 1.0), (20000, 1.0), (45000, 5.0)])
def test_levels_sit_on_the_nses_price_steps(price, step):
    assert PLAN.tick(price) == step
    for side in ("buy", "sell"):
        p = PLAN.make(side, price * 1.004, price * 0.996, price, price * 0.005)
        for k in ("entry", "stop", "target1", "target2"):
            assert abs(p[k] / step - round(p[k] / step)) < 1e-6, (side, k, p[k])


def test_reward_to_risk_after_costs(app, monkeypatch):
    from ps import costs as C
    monkeypatch.setattr(C, "slippage_pct", lambda s, t=None: (0.03, "liquid"))
    app.store(SAIL, "16:07")
    app.clock("16:10")
    p = app.plan()
    q = max(1, p["qty"])
    fee = C.charges("intraday", q * p["entry"], q * p["entry"])["total"] / q
    slip = p["entry"] * 0.0003
    win, loss = 1.5 * p["risk"] - fee - slip, p["risk"] + fee + 2 * slip
    assert p["rr"] == 1.5 and p["rr_net"] == pytest.approx(win / loss, abs=0.02) and 0.5 < p["rr_net"] < 1.1 < p["rr2_net"] < 2.4


def test_two_connections_upgrading_the_database_at_once(tmp_path):
    import sqlite3

    from ps import store as S

    class Slow(sqlite3.Connection):                      # looks, then finds the other one was quicker
        def execute(self, q, *a):
            if q.startswith("ALTER TABLE scans"):
                super().execute(q, *a)
            return super().execute(q, *a)
    c = sqlite3.connect(tmp_path / "x.db", factory=Slow)
    c.execute("CREATE TABLE scans (id INTEGER)")
    c.execute("CREATE TABLE stock_stats (scan_id INTEGER)")
    S._migrate(c)
    assert "missing" in {r[1] for r in c.execute("PRAGMA table_info(scans)")}
