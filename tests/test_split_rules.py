"""What counts as a split, the repair of candles that were rescaled by mistake, and honest base prices on an ex-date."""
import json

import numpy as np
import pandas as pd
import pytest

from lab import bars as B
from ps import adjust as ADJ
from sm import market as M


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(B, "ROOT", tmp_path / "bars")
    monkeypatch.setattr(ADJ, "PATH", tmp_path / "adjustments.json")
    return tmp_path


def days(n, close=100.0, end="2026-12-23", freq="B"):
    ix = pd.date_range(end=end, periods=n, freq=freq, tz=M.IST) + pd.Timedelta(hours=9, minutes=15)
    c = np.full(n, float(close))
    return pd.DataFrame({"open": c, "high": c * 1.01, "low": c * .99, "close": c, "volume": 1000.0}, index=ix)


def hours(d, scale=1.0):
    """Six hourly bars for each daily bar."""
    return pd.concat([d.assign(**{c: d[c] * scale for c in ADJ.PRICE}).set_axis(d.index + pd.Timedelta(hours=h)) for h in range(6)]).sort_index()


def test_one_unfinished_candle_never_rescales_history(store):
    old = days(300)
    old.iloc[-1, old.columns.get_loc("close")] = 97.0                  # stored while the market was open
    B.path("X", "1d").parent.mkdir(parents=True)
    old.to_pickle(B.path("X", "1d"))
    assert ADJ.save("X", "1d", days(22)) is None
    got = pd.read_pickle(B.path("X", "1d"))
    assert (got.close == 100.0).all() and ADJ.recent("X", days=999) == []


def test_a_small_steady_factor_needs_five_finished_bars(store):
    few, _, _ = ADJ.reconcile(days(4, 100), days(4, 95)), None, None
    assert few[1] is None
    out, f, ex = ADJ.reconcile(days(30, 100), days(12, 95))            # a rights issue: every shared day is 5% lower
    assert f == pytest.approx(.95) and out.close.iloc[0] == pytest.approx(95)


def test_days_that_agree_in_between_mean_it_was_not_a_split(store):
    old, new = days(30, 100), days(30, 100)
    for i in (2, 9, 20):
        old.iloc[i, old.columns.get_loc("close")] = 200.0
    assert ADJ.reconcile(old, new)[1] is None


@pytest.mark.parametrize("f,yes", [(.2, True), (.5, True), (2, True), (.05, True), (2 / 3, True), (1.06, False), (.978, False), (1.0287, False)])
def test_split_like(f, yes):
    assert ADJ.split_like(f) is yes


def test_intraday_bars_follow_the_daily_scale(store):
    """BOSCHLTD, 23 Dec: 20 to 1 in the daily bars, but only 5 to 1 in the stored hourly bars before the ex-date."""
    d = days(30, 160)
    h = hours(d)
    before = h.index < d.index[-1].normalize()
    h.loc[before, ADJ.PRICE] *= 4
    for tf, x in (("1d", d), ("60m", h)):
        B.path("Y", tf).parent.mkdir(parents=True)
        x.to_pickle(B.path("Y", tf))
    assert ADJ.align("Y") == ["60m"]
    got = pd.read_pickle(B.path("Y", "60m"))
    assert got.close.max() == pytest.approx(160) and got.volume[before].iloc[0] == pytest.approx(4000)
    assert ADJ.align("Y") == []


def test_a_real_crash_is_not_a_split(store):
    d = days(30, 100)
    h = hours(d, 1.12)
    for tf, x in (("1d", d), ("60m", h)):
        B.path("Z", tf).parent.mkdir(parents=True)
        x.to_pickle(B.path("Z", tf))
    assert ADJ.align("Z") == []


def test_repair_downloads_doubtful_stocks_once(store):
    rows = [{"symbol": "A", "ex_date": "2026-12-24", "factor": 1.0617, "source": "yahoo 1d", "found": "x", "timeframes": ["1d"]},
            {"symbol": "B", "ex_date": "2026-12-17", "factor": .2, "source": "yahoo 60m", "found": "x", "timeframes": ["60m"]},
            {"symbol": "C", "ex_date": "2026-12-10", "factor": .5, "source": "nse 1d jump", "found": "x", "timeframes": ["1d"]}]
    ADJ.PATH.write_text(json.dumps(rows))
    asked = []
    assert ADJ.repair(lambda s: asked.append(s) or s != "A", log=lambda m: None) == ["B"]       # A could not be downloaded
    assert ADJ.doubtful() == ["A"]
    assert ADJ.repair(lambda s: asked.append(s) or True, log=lambda m: None) == ["A"]
    assert asked == ["A", "B", "A"] and ADJ.doubtful() == []
    assert {r["symbol"] for r in json.loads(ADJ.PATH.read_text())} == {"B", "C"}


def test_fair_base():
    assert M.fair_base(3270, 58600, 2736.75) == 2736.75            # NSE's cached close is from before the split
    assert M.fair_base(104, 100, 90) == 100
    assert M.fair_base(60, 100, 101) == 100                        # both sources agree: the fall is real
    assert M.fair_base(60, 100) is None and M.fair_base(None, 5) is None and M.fair_base(10, None, 0) is None


def test_smart_money_uses_the_fair_base(monkeypatch):
    from sm import feed as F
    t = pd.date_range("2026-12-23 09:15", periods=60, freq="1min", tz=M.IST).tz_convert("UTC")
    cl = pd.Series(np.linspace(2900, 3270, 60), index=t)
    monkeypatch.setattr(F, "fetch", lambda *a, **k: None)
    monkeypatch.setattr(F, "INDICES", {})
    monkeypatch.setitem(F.GOT, "BOSCHLTD.NS", {"ltp": 3270.0, "prev": 2736.75, "closes": cl, "time": 0})
    monkeypatch.setattr(F, "_broker_closes", lambda s, c: (c, False))
    for k, v in {"meta": {"BOSCHLTD": {"name": "Bosch", "ltp": 58000.0, "prev": 54735.0, "open": 58600.0}}, "daily": {"BOSCHLTD": {"pdh": 55000.0, "pdl": 54000.0, "pdc": 54735.0, "range": 2.0}},
                 "industry": {}, "stocks": {}, "indices": {}}.items():
        monkeypatch.setitem(F.STATE, k, v)
    F.cycle(True, False)
    r = F.STATE["stocks"]["BOSCHLTD"]
    assert r["pct"] == pytest.approx(19.49, abs=.05) and r["from_open"] == pytest.approx(12.76, abs=.05) and "pdh" not in r


def test_the_day_change_is_from_yesterdays_close_not_from_before_the_chart():
    import pandas as pd
    from sm import market as M
    d = pd.DataFrame({"close": [500.0, 1235.5, 1235.0, 1240.0]}, index=pd.to_datetime(["2021-12-23", "2026-12-21", "2026-12-22", "2026-12-23"]).tz_localize(M.IST) + pd.Timedelta(hours=9, minutes=15))
    now = pd.Timestamp("2026-12-23 12:00", tz=M.IST)
    assert M.prev_close(now.timestamp(), d) == 1235.0 and M.prev_close(now, None, d) == 1235.0
    assert M.prev_close(now, d.iloc[:1]) is None and M.prev_close(None, d) is None            # five years old is not yesterday


def test_the_sector_pages_chart_measures_from_yesterday(monkeypatch):
    import app
    from lab import charttf as TF
    days = pd.date_range("2026-11-02", periods=30, freq="B", tz="Asia/Kolkata") + pd.Timedelta(hours=9, minutes=15)
    df = pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0, "close": [100.0 + k for k in range(30)], "volume": 1e5}, index=days)
    monkeypatch.setattr(TF, "yahoo", lambda y, tf, get: (df, {"regularMarketPrice": 129.0, "regularMarketTime": int(days[-1].timestamp()), "chartPreviousClose": 12.0}))
    got = app.chart("RELIANCE", "1d")
    assert got["ltp"] == 129.0 and got["prev"] == 128.0


def test_loose_intraday_rows_never_become_candles(tmp_path, monkeypatch):
    """Yahoo's extra row while the market trades, and a broker's rows after 15:30."""
    monkeypatch.setattr(B, "ROOT", tmp_path)
    t = pd.to_datetime(["2026-12-18 09:15", "2026-12-18 09:20", "2026-12-18 09:21:38", "2026-12-18 15:25", "2026-12-18 15:30", "2026-12-18 15:35"], format="mixed").tz_localize("Asia/Kolkata")
    df = pd.DataFrame({k: 100.0 for k in ("open", "high", "low", "close", "volume")}, index=t)
    B.path("X", "5m").parent.mkdir(parents=True)
    df.to_pickle(B.path("X", "5m"))                       # already stored by an earlier version
    assert [x.strftime("%H:%M") for x in B.load("X", "5m").index] == ["09:15", "09:20", "15:25"]
    ADJ.save("X", "5m", df)
    assert len(pd.read_pickle(B.path("X", "5m"))) == 3
    hours = df.set_axis(pd.to_datetime(["2026-12-18 09:15", "2026-12-18 10:15", "2026-12-18 10:39:12", "2026-12-18 14:15", "2026-12-18 15:15", "2026-12-18 15:35"], format="mixed").tz_localize("Asia/Kolkata"))
    B.save("X", "60m", hours)
    assert [x.strftime("%H:%M") for x in B.load("X", "60m").index] == ["09:15", "10:15", "14:15", "15:15"]
    assert len(B.clean(df, "1d")) == 6
