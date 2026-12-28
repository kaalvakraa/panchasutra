"""NSE cash 2000: NSE's daily files read, kept, put right for splits, the stocks chosen, and everything run on them.
The files are made up, in the layout NSE documents for its UDiFF bhavcopy."""
import datetime as dt
import io
import urllib.error
import zipfile

import numpy as np
import pytest

from ps import adjust as ADJ
from ps import api as API
from ps import bhavcopy as BH
from ps import data as D
from ps import nse2000 as N
from ps import pinestore as STORE
from ps import radar as R
from ps import scanner as SC
from ps import setups as SU
from ps import userfilters as UF
from sm import market as M

HEAD = ("TradDt,BizDt,Sgmt,Src,FinInstrmTp,FinInstrmId,ISIN,TckrSymb,SctySrs,XpryDt,FininstrmActlXpryDt,StrkPric,OptnTp,FinInstrmNm,OpnPric,HghPric,LwPric,ClsPric,"
        "LastPric,PrvsClsgPric,UndrlygPric,SttlmPric,OpnIntrst,ChngInOpnIntrst,TtlTradgVol,TtlTrfVal,TtlNbOfTxsExctd,SsnId,NewBrdLotQty,Rmks,Rsvd1,Rsvd2,Rsvd3,Rsvd4")
LAST = dt.date(2026, 12, 24)
CR = 1e7


def bday(n, end=LAST):
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= dt.timedelta(days=1)
    return out[::-1]


def line(day, sym, close, open_=None, high=None, low=None, series="EQ", isin=None, prev=None, value=50 * CR, volume=None, name=None):
    o = open_ if open_ is not None else close
    h, lo = high if high is not None else max(o, close) * 1.01, low if low is not None else min(o, close) * 0.99
    isin = isin or f"INE{abs(hash(sym)) % 1000:03d}A01011"
    volume = value / close if volume is None else volume
    return (f"{day},{day},CM,NSE,STK,1,{isin},{sym},{series},,,,,{name or sym + ' LIMITED'},{o:.2f},{h:.2f},{lo:.2f},{close:.2f},{close:.2f},"
            f"{(prev if prev is not None else close):.2f},,{close:.2f},,,{volume:.0f},{value:.2f},1000,F1,1,,,,,")


def file(day, lines, head=HEAD, zipped=True):
    raw = "\n".join([head, *lines]).encode()
    if not zipped:
        return raw
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr(f"BhavCopy_NSE_CM_0_0_0_{day:%Y%m%d}_F_0000.csv", raw)
    return b.getvalue()


@pytest.fixture(autouse=True)
def own(tmp_path, monkeypatch):
    from ps import chartprefs as CP
    for mod, name, f in [(N, "DIR", "n"), (N, "DAYS", "n/days"), (N, "META", "n/meta.json"), (N, "RESULT", "n/result.json"), (ADJ, "PATH", "adj.json"), (STORE, "FILE", "pine.json"),
                         (R, "RULES", "rules.json"), (R, "FILE", "radar.json"), (SU, "FILE", "setups.json"), (CP, "FILE", "prefs.json"), (UF, "FILE", "mine.json"), (SC, "SETTINGS", "settings.json")]:
        monkeypatch.setattr(mod, name, tmp_path / f)
    (tmp_path / "n").mkdir()
    monkeypatch.setattr(D, "universe", lambda refresh=False: {"fno": ["UP"], "cash": ["UP"], "fetched": 1})
    monkeypatch.setattr(M, "now_ist", lambda: dt.datetime(2026, 12, 25, 11, 0, tzinfo=M.IST))        # the evening file of the 24th is there
    monkeypatch.setattr(R, "_ABOUT", {})
    N._PANEL.update(key=None, p=None)
    N._TRIED["at"] = 0.0
    N.STATE.update(job=None, done=0, total=0, error=None, text="", cancel=False)
    N.STATE["job"] = None


def keep(day, lines):
    N.put(day, BH.table(file(day, lines), day, least=1))


# ------------------------------------------------------------------------------------------------ reading a file
def test_a_file_is_read_with_its_value_name_and_previous_close():
    rows = BH.table(file(LAST, [line(LAST, "ABC", 100, 99, 102, 98, prev=97, value=12345678.9, name="Abc Ltd"), line(LAST, "TRADE2", 50, series="BE"),
                                line(LAST, "TINY", 20, series="SM"), line(LAST, "BOND", 1000, series="GS"), line(LAST, "M&M", 3000)]), LAST, least=1)
    assert [r["sym"] for r in rows] == ["ABC", "TRADE2", "TINY", "M&M"]
    a = rows[0]
    assert (a["open"], a["high"], a["low"], a["close"], a["prev"], a["value"], a["name"], a["series"]) == (99, 102, 98, 100, 97, 12345678.9, "Abc Ltd", "EQ")
    assert BH.table(file(LAST, [line(LAST, "ABC", 100)], zipped=False), LAST, least=1)[0]["sym"] == "ABC"


def test_it_is_strict_about_what_it_needs_and_tolerant_about_the_rest():
    few = "SctySrs , tckrsymb,ClsPric,OpnPric,LwPric,HghPric,SomethingNew"
    r = BH.table(("\ufeff" + few + "\nEQ,ABC,10,9,8,11,x\n\n").encode(), LAST, least=1)[0]
    assert (r["sym"], r["close"], r["value"], r["prev"], r["isin"]) == ("ABC", 10, 0, 0, "")
    with pytest.raises(BH.BadFile, match="no column ClsPric"):
        BH.table(file(LAST, [line(LAST, "ABC", 1)], HEAD.replace("ClsPric", "Closing")), LAST, least=1)
    with pytest.raises(BH.BadFile, match="is of 23 Dec 2026, not of 24 Dec 2026"):
        BH.table(file(LAST, [line(dt.date(2026, 12, 23), "ABC", 1)]), LAST, least=1)
    with pytest.raises(BH.BadFile, match="only 1 shares"):
        BH.table(file(LAST, [line(LAST, "ABC", 1)]), LAST)
    for raw in (b"", b"<html>Not found</html>", b"PK\x03\x04broken", file(LAST, [])):
        with pytest.raises(BH.BadFile):
            BH.table(raw, LAST, least=1)


def test_rows_that_make_no_sense_are_left_out():
    bad = [line(LAST, "NOPRICE", 10).replace(",10.00,", ",,", 1), line(LAST, "UPSIDE", 10, high=8, low=9), line(LAST, "OUTSIDE", 10, 10, 9, 8), line(LAST, "NEG", -5)]
    assert [r["sym"] for r in BH.table(file(LAST, [line(LAST, "OK", 10), *bad]), LAST, least=1)] == ["OK"]
    with pytest.raises(BH.BadFile, match="made no sense"):
        BH.table(file(LAST, [line(LAST, "OK", 10), *(line(LAST, f"B{i}", -1) for i in range(30))]), LAST, least=1)


def test_the_email_scans_reader_does_not_take_another_days_file():
    raw = file(LAST, [line(LAST, "ABC", 100)])
    assert "ABC" in BH.parse(raw, LAST) and BH.parse(raw, dt.date(2026, 12, 23)) == {} and "ABC" in BH.parse(raw)


# ------------------------------------------------------------------------------------------------ downloading
def answers(days, asked=None, least_rows=600):
    def get(day):
        if asked is not None:
            asked.append(day)
        if day not in days:
            raise urllib.error.HTTPError("u", 404, "Not Found", None, None)
        return file(day, [line(day, f"S{i}", 100 + i % 7) for i in range(least_rows)])
    return get


def test_a_download_can_be_stopped_and_goes_on_where_it_was():
    days = bday(8)
    todo = N.missing(want=8)
    assert todo == days[::-1]                                              # the newest first: useful from the first minutes
    asked = []
    inner = answers(days, asked)

    def get(day):
        if len(asked) == 3:
            N.cancel()
        return inner(day)
    assert N.fetch_days(todo, get, pace=0, log=lambda m: None) == 4
    assert N.have() == days[-4:] and N.missing(want=8) == days[:4][::-1]
    N.STATE["cancel"] = False
    N.fetch_days(N.missing(want=8), get := answers(days, asked := []), pace=0, log=lambda m: None)
    assert N.have() == days and set(asked) == set(days[:4]) and N.missing(want=8) == []


def test_a_day_without_a_file_was_a_holiday_and_is_not_asked_again():
    days = bday(6)
    N.fetch_days(N.missing(want=6), answers(set(days) - {days[1]}), pace=0, log=lambda m: None)
    assert N.meta()["no_file"] == [days[1].isoformat()]
    assert N.missing(want=6) == [bday(7)[0]]                               # one more day further back instead
    # only that day left to ask: NSE is asked for a day that is known to be there before believing it
    N._set_meta(no_file=[])
    N.fetch_days([days[1]], answers(set()), pace=0, log=lambda m: None)
    assert N.meta()["no_file"] == []
    N.fetch_days([days[1]], answers(set(days) - {days[1]}), pace=0, log=lambda m: None)
    assert N.meta()["no_file"] == [days[1].isoformat()]


def test_a_moved_address_and_a_refusal_are_said_and_stop_the_download():
    asked = []
    N.fetch_days(bday(40)[::-1], answers(set(), asked), pace=0, log=lambda m: None)
    assert len(asked) == 10 and "may have moved" in N.STATE["error"] and N.meta()["no_file"] == []

    def refuse(day):
        asked.append(day)
        raise urllib.error.HTTPError("u", 403, "Forbidden", None, None)
    asked.clear()
    N.fetch_days(bday(40)[::-1], refuse, pace=0, log=lambda m: None)
    assert len(asked) == 4 and "error 403" in N.STATE["error"]
    N.fetch_days([LAST], lambda d: b"<html>", pace=0, log=lambda m: None)
    assert "could not be used" in N.STATE["error"] and N.have() == []


def test_the_evening_file_waits_until_it_is_out():
    at = lambda d, h, m=0: dt.datetime(2026, 12, d, h, m, tzinfo=M.IST)
    assert N.last_out(at(24, 18, 0)) == dt.date(2026, 12, 23) and N.last_out(at(24, 18, 20)) == LAST
    assert N.last_out(at(27, 12)) == dt.date(2026, 12, 25)                 # a Sunday


def test_a_new_file_comes_each_evening_only_when_switched_on_and_never_in_market_hours(monkeypatch):
    began = []
    monkeypatch.setattr(N, "_background", lambda fn, *a: (began.append(a[0]), N.STATE.update(job=None)))
    at = lambda d, h: dt.datetime(2026, 12, d, h, 0, tzinfo=M.IST)
    days = bday(5)
    for d in days[:3]:
        keep(d, [line(d, "A", 10)])
    N.look(at(24, 20), log=lambda m: None)
    assert began == []                                                     # never asked for: nothing is downloaded
    N._set_meta(on=True)
    assert not N.look(at(24, 11), log=lambda m: None) and began == []
    assert N.look(at(24, 20), log=lambda m: None, clock=lambda: 1e6)
    assert began == [[days[4], days[3]]]
    assert not N.look(at(24, 20), log=lambda m: None, clock=lambda: 1e6 + 60)          # not again at once
    assert N.look(at(24, 20), log=lambda m: None, clock=lambda: 1e6 + 1300)


def test_a_damaged_day_is_dropped_and_fetched_again():
    days = bday(3)
    for d in days:
        keep(d, [line(d, "A", 10)])
    N._path(days[1]).write_bytes(b"half a file")
    assert len(N.panel().days) == 2 and N.missing(want=3) == [days[1]]
    N.META.write_text("{broken")
    assert N.meta() == {"on": False, "no_file": [], "picks": None}


# ------------------------------------------------------------------------------------------------ splits and names
def closes(p, sym):
    return [round(x, 2) for x in p.frame(sym)["close"]]


def test_a_split_is_put_right_by_nses_own_previous_close_or_by_the_jump():
    d = bday(4)
    for k, day in enumerate(d):
        after = k >= 2
        keep(day, [line(day, "SPLIT", 20 if after else 100, prev=20 if after else 100, volume=1000),
                   line(day, "BONUS", 80 if after else 100, prev=80 if after else 100),          # 1 for 4: only the previous close tells
                   line(day, "RAW", 50.5 if after else 100, 50 if after else 100, prev=100 if k <= 2 else 50.5),       # NSE left it: the jump tells
                   line(day, "FELL", 80 if after else 100, prev=100 if k <= 2 else 80),            # a real fall of a fifth
                   line(day, "ODD", 70 if after else 100, prev=100 if k <= 2 else 70)])
    p = N.panel()
    assert closes(p, "SPLIT") == [20, 20, 20, 20] and list(p.frame("SPLIT")["volume"]) == [5000, 5000, 1000, 1000]
    assert closes(p, "BONUS") == [80, 80, 80, 80]
    assert closes(p, "RAW") == [50, 50, 50.5, 50.5]
    assert closes(p, "FELL") == [100, 100, 80, 80] and closes(p, "ODD") == [100, 100, 70, 70]
    assert p.splits[p.at["SPLIT"]] == [(d[2], 0.2)] and p.at["FELL"] not in p.splits


def test_the_files_stay_as_nse_published_them():
    d = bday(2)
    keep(d[0], [line(d[0], "X", 100)])
    keep(d[1], [line(d[1], "X", 10, prev=10)])
    N.panel()
    assert float(N._read_day(d[0])["close"][0]) == 100


def test_a_missing_day_between_does_not_make_a_split():
    d = bday(3)
    keep(d[0], [line(d[0], "X", 100)])
    keep(d[2], [line(d[2], "X", 78, 79, prev=80)])
    assert closes(N.panel(), "X") == [100, 78]


def test_a_split_on_record_from_the_normal_list_counts():
    d = bday(3)
    ADJ.record("X", d[1], 0.8, "yahoo 1d", ["1d"])
    ADJ.record("Y", d[1], 0.8, "yahoo 1d", ["1d"])
    for k, day in enumerate(d):
        keep(day, [line(day, "X", 81 if k else 100, prev=100 if k < 2 else 81), line(day, "Y", 100, prev=100)])
    p = N.panel()
    assert closes(p, "X") == [80, 81, 81] and closes(p, "Y") == [100, 100, 100]


def test_a_renamed_share_keeps_its_history_and_a_new_one_does_not_take_it():
    d = bday(4)
    keep(d[0], [line(d[0], "OLD", 10, isin="INE111A01011"), line(d[0], "KEEP", 5, isin="INE222A01011")])
    keep(d[1], [line(d[1], "OLD", 11, isin="INE111A01011"), line(d[1], "KEEP", 5, isin="INE222A01011")])
    keep(d[2], [line(d[2], "NEW", 12, isin="INE111A01011"), line(d[2], "KEEP", 5, isin="INE222A01011")])
    keep(d[3], [line(d[3], "NEW", 13, isin="INE111A01011"), line(d[3], "KEEP", 5, isin="INE222A01011")])
    p = N.panel()
    assert closes(p, "NEW") == [10, 11, 12, 13] and p.frame("OLD") is None and len(p.stocks) == 2


# ------------------------------------------------------------------------------------------------ which stocks
def market(n=25, extra=lambda k, day: []):
    d = bday(n)
    for k, day in enumerate(d):
        keep(day, [line(day, "BIG", 100, value=500 * CR), line(day, "MID", 100, value=10 * CR), line(day, "SLIM", 100, value=2 * CR), *extra(k, day)])
    return d


def test_what_is_left_out_is_counted_with_its_reason():
    def extra(k, day):
        out = [line(day, "SME1", 50, series="SM"), line(day, "GOLDFUND", 60, isin="INF204KB17I5"), line(day, "PENNY", 9.99), line(day, "POOR", 40, value=0.02 * CR),
               line(day, "TFT", 70, series="BE")]
        if k < 24:
            out.append(line(day, "GONE", 30))
        if k % 5:
            out.append(line(day, "RARE", 30))
        if k >= 5 and k % 7:                                               # absent on 3 of the last 20 days: too often
            out.append(line(day, "PATCHY", 30))
        if k == 0:
            out.append(line(day, "LONGGONE", 30))
        return out
    market(25, extra)
    p = N.panel()
    ids, out = N.choose(p)
    assert [p.stocks[j]["sym"] for j in ids] == ["BIG", "TFT", "MID", "SLIM"]
    assert out == {"sme": 1, "fund": 1, "no_candle": 1, "rarely": 2, "cheap": 1, "small": 1, "beyond": 0}
    ids, out = N.choose(p, size=2)
    assert len(ids) == 2 and out["beyond"] == 2


def test_one_huge_day_does_not_make_a_stock_traded():
    market(25, lambda k, day: [line(day, "SPIKE", 50, value=5000 * CR if k == 20 else 0.02 * CR)])
    p = N.panel()
    assert "SPIKE" not in [p.stocks[j]["sym"] for j in N.choose(p)[0]]


def test_the_flags_of_a_stock():
    def extra(k, day):
        last = k == 24
        return [line(day, "LOCKED", 105 if last else 100, *((105, 105, 105) if last else ())), line(day, "UPPER", 120 if last else 100, 104 if last else 100, 120 if last else 101),
                line(day, "LOWER", 90 if last else 100, 98 if last else 100, 99 if last else 101, 90 if last else 99), line(day, "STRONG", 107 if last else 100, 101 if last else 100, 107 if last else 101),
                line(day, "TFT", 70, series="BZ"), line(day, "SPLIT", 20 if k > 20 else 100, prev=20 if k > 20 else 100)]
    market(25, extra)
    p = N.panel()
    N.choose(p)
    f = {s: N.facts(p, p.at[s]) for s in p.at}
    assert f["LOCKED"]["circuit"] and f["UPPER"]["circuit"] and f["LOWER"]["circuit"] and "circuit" not in f["STRONG"] and "circuit" not in f["BIG"]
    assert f["TFT"]["delivery_only"] and "delivery_only" not in f["BIG"]
    assert f["SPLIT"]["split"]["factor"] == 0.2 and f["SPLIT"]["chg"] == 0.0
    assert (f["SLIM"]["band"], f["MID"]["band"], f["BIG"]["band"]) == (0, 1, 2) and f["MID"]["median"] == 10 * CR


# ------------------------------------------------------------------------------------------------ running things on them
def rising(k, n, start=50.0):
    return start * (1 + 0.004 * k) * (1.06 if k == n - 1 else 1)


@pytest.fixture
def year():
    n = 262
    d = bday(n)
    rng = np.random.default_rng(4)
    noise = rng.normal(0, 0.004, n)
    for k, day in enumerate(d):
        up = rising(k, n) * (1 + (noise[k] if k < n - 1 else 0))
        was = rising(k - 1, n) * (1 + noise[k - 1]) if k else up
        lines = [line(day, "UP", up, was, up * 1.004, min(was, up) * 0.99, value=(300 if k == n - 1 else 100) * CR), line(day, "DOWN", 400 - k, value=30 * CR),
                 line(day, "THINUP", up / 2, was / 2, up / 2 * 1.004, min(was, up) / 2 * 0.99, value=(6 if k == n - 1 else 2) * CR), line(day, "FLAT", 100, value=80 * CR)]
        if k >= n - 60:
            lines.append(line(day, "YOUNG", up, was, up * 1.004, min(was, up) * 0.99, value=60 * CR))
        keep(day, lines)
    return d


def test_every_filter_a_daily_file_can_answer_runs_and_the_others_say_why(year):
    cat = {x["name"]: x for x in N.catalog()}
    fl = [x for x in cat.values() if x["kind"] == "filter"]
    assert len(fl) == 28
    assert "within the day" in cat["Intraday bullish breakout"]["na"] and "monthly" in cat["Bullish GFS (multi-timeframe RSI)"]["na"]
    ready = [x["key"] for x in fl if not x["na"]]
    assert len(ready) == 19
    r = N.scan(ready)
    assert r["stocks"] == 5 and r["days"] == 262 and len(r["items"]) == 19 and not any(v["failed"] for v in r["items"].values())
    ema = next(v for v in r["items"].values() if v["name"] == "EMA RSI bullish combo")
    assert ema["short"] == 1                                               # YOUNG has 60 candles, an EMA of 89 needs 200
    assert next(v for v in r["items"].values() if v["name"] == "NR4")["short"] == 0


def test_the_numbers_are_the_same_as_the_normal_scans(year):
    """One screener engine: a stock's candles give the same answer here as in the end-of-day scan."""
    fl = [f for f in SC.filters() if f["scan"] == "eod" and not any("mo." in str(c) for c in f["all"])]
    p = N.panel()
    from ps import indicators as I
    fr = lambda sym, tfs: {"d": I.build(p.frame(sym, plain=True), False), "w": I.build(D._period(p.frame(sym, plain=True), "W-FRI"), False)}
    monkey = {"fno": ["UP", "DOWN", "FLAT"], "cash": ["UP", "DOWN", "FLAT"]}
    a = SC.scan("eod", frames_fn=fr, universe=monkey, today=LAST, save=False)
    want = {(h["filter_id"], h["symbol"]) for h in a["hits"] if h["filter_id"] in {f["id"] for f in fl}}
    r = N.scan([f"f:{f['id']}" for f in fl])
    got = {(int(k[2:]), s) for k, v in r["items"].items() for s in v["syms"] if s in monkey["cash"]}
    assert got == want and got


def own_things():
    s = UF.save({"title": "Above its 200-day average", "bias": "bull", "all": [{"field": "d.close", "op": ">", "ref": "d.sma_close_200"}]})
    setup = STORE.post("/api/ps/pine/save", {"code": '//@version=5\nstrategy("Jump")\nif close > close[1] * 1.03\n    strategy.entry("L", strategy.long)'})
    ind = STORE.post("/api/ps/pine/save", {"code": '//@version=5\nindicator("Volume alert")\nalertcondition(volume > 2 * ta.sma(volume, 20), "Twice the volume")\nplot(close)'})
    none = STORE.post("/api/ps/pine/save", {"code": '//@version=5\nindicator("Just a line")\nplot(close, "c")'})
    return f"s:{s['id']}", f"t:{setup['id']}", f"i:{ind['id']}", f"i:{none['id']}"


def test_own_screeners_setups_indicators_and_the_apps_strategies(year):
    s, t, i, none = own_things()
    cat = {x["key"]: x for x in N.catalog()}
    assert "choose a rule" in cat[none]["na"] and cat[s]["kind"] == "screener" and len([x for x in cat.values() if x["kind"] == "strategy"]) == 23
    r = N.scan([s, t, i, none, "w:20-day breakout", "w:52-week high + volume"])
    it = r["items"]
    assert none not in it
    assert set(it[s]["syms"]) == {"UP", "THINUP"} and it[s]["short"] == 1
    assert set(it[t]["syms"]) == {"UP", "THINUP"} and it[t]["short"] == 1
    assert set(it[i]["syms"]) == {"UP", "THINUP"} and it[i]["said"]["UP"] == [["Twice the volume", 1]]
    assert set(it["w:20-day breakout"]["syms"]) == {"UP", "THINUP"} == set(it["w:52-week high + volume"]["syms"])
    R.set_rule(int(none[2:]), {"a": "c", "op": "crosses_above", "b": 105})
    assert N.scan([none])["items"][none]["syms"] == ["UP"]


def test_the_ranked_list_counts_families_then_liquidity_never_the_change(year):
    s, t, i, _ = own_things()
    N.files.write(N.RESULT, N.json.dumps(N.scan([s, t, i, "w:20-day breakout", "w:52-week high + volume", "f:1", "f:10", "f:18", "f:28"])))
    r = N.rows("all", 0)
    assert [x["sym"] for x in r["rows"]][:2] == ["UP", "THINUP"]
    up = r["rows"][0]
    assert up["agree"] >= 4 and "the app's swing strategies" in up["long"] and "Volume alert" in up["also"]        # two swing strategies are one family
    assert up["plan"]["entry"] > up["close"] and up["median"] == 100 * CR
    five = N.rows()
    assert [x["sym"] for x in five["rows"]][0] == "UP" and five["hidden"] == 1 and "THINUP" not in [x["sym"] for x in five["rows"]]
    one = N.rows(i, 0)
    assert one["rows"][0]["said"] == [["Twice the volume", 1]] and one["total"] == 2
    assert N.rows("all", 0, q="thin")["total"] == 1 and N.rows("all", 0, limit=1)["total"] >= 2
    with pytest.raises(ValueError):
        N.rows("f:99")


def test_no_plan_at_a_circuit_nor_for_a_short_that_cannot_be_held():
    facts = lambda sym, **k: {"sym": sym, "name": "", "series": "EQ", "close": 100, "chg": 5, "high": 101, "low": 95, "atr": 3, "value": 1e9, "median": 1e9, "band": 2, "candles": 260, **k}
    N.RESULT.write_text(N.json.dumps({"day": "2026-12-24", "items": {"f:1": {"name": "a", "kind": "filter", "bias": "bull", "family": "dmi", "syms": ["LOCKED", "FREE"]},
                                                                      "f:28": {"name": "b", "kind": "filter", "bias": "bear", "family": "dmi", "syms": ["UP", "WEAK"]}},
                                      "facts": {"LOCKED": facts("LOCKED", circuit=True), "FREE": facts("FREE"), "UP": facts("UP"), "WEAK": facts("WEAK")}}))
    by = {x["sym"]: x for x in N.rows()["rows"]}
    assert by["LOCKED"]["plan"] is None and "circuit" in by["LOCKED"]["no_plan"] and by["FREE"]["plan"]["side"] == "buy"
    assert by["UP"]["plan"]["side"] == "sell" and by["WEAK"]["plan"] is None and by["WEAK"]["trade"]["tradable"] is False


def test_a_script_that_fails_does_not_end_the_run(year):
    bad = STORE.post("/api/ps/pine/save", {"code": '//@version=5\nindicator("Loops")\nx = 0\nwhile close > 1\n    x := x + 1\nalertcondition(x > 1, "a")\nplot(x)'})
    r = N.scan([f"i:{bad['id']}", "f:6"]) if not next(x for x in N.catalog() if x["key"] == f"i:{bad['id']}")["na"] else None
    assert r is None and "does not run" in next(x for x in N.catalog() if x["key"] == f"i:{bad['id']}")["na"]
    some = STORE.post("/api/ps/pine/save", {"code": '//@version=5\nindicator("Sometimes")\nx = 0\nfor i = 0 to (close > 350 ? 20000 : 1)\n    x += 1\nalertcondition(x > 0, "a")\nplot(x)'})
    r = N.scan([f"i:{some['id']}", "f:6"])
    v = r["items"][f"i:{some['id']}"]
    assert v["failed"] == 1 and "DOWN" in v["why"] and v["error"] is None and len(v["syms"]) == 3


def test_a_run_from_the_page_and_what_the_page_shows(year, monkeypatch):
    monkeypatch.setattr(N, "_background", lambda fn, *a: fn(*a))
    v = API.get("/api/ps/nse2000", {})
    assert v["days"] == 262 and v["result"] is None and v["last_day"] == "2026-12-24" and "not checked" in v["surveillance"] and v["to_fetch"] == 0
    assert API.post("/api/ps/nse2000/run", {"picks": ["f:6", "f:1", "f:4"]})["started"]
    v = API.get("/api/ps/nse2000", {})
    assert [x["key"] for x in v["result"]["items"]] == ["f:6", "f:1"] and v["picks"] == ["f:6", "f:1", "f:4"] and v["state"]["job"] is None and not v["result"]["old"]
    assert isinstance(API.get("/api/ps/nse2000/list", {"item": "f:6", "min": "0"})["rows"], list)
    assert API.get("/api/ps/nse2000/why", {"sym": "UP", "item": "f:6"})["conditions"][0]["text"]
    for bad in ({"picks": []}, {"picks": "f:6"}, {"picks": ["f:4"]}, {}):
        with pytest.raises(ValueError):
            API.post("/api/ps/nse2000/run", bad)
    for bad in ({"min": "x"}, {"min": "nan"}, {"side": "up"}, {"item": "zzz"}):
        with pytest.raises(ValueError):
            API.get("/api/ps/nse2000/list", bad)
    for bad in ({}, {"sym": "NOPE", "item": "f:6"}, {"sym": "UP", "item": "t:1"}, {"sym": "UP", "item": "f:4"}):
        with pytest.raises(ValueError):
            API.get("/api/ps/nse2000/why", bad)
    # a screener removed since is not listed any more
    API.post("/api/ps/screeners/remove", {"id": 6})
    assert [x["key"] for x in API.get("/api/ps/nse2000", {})["result"]["items"]] == ["f:1"]
    N.RESULT.write_text("[]")
    assert API.get("/api/ps/nse2000", {})["result"] is None and N.rows()["rows"] == []


def test_nothing_runs_before_the_download_and_one_thing_runs_at_a_time(monkeypatch):
    with pytest.raises(ValueError, match="Download the daily files first"):
        N.run(["f:6"])
    assert N.rows() == {"rows": [], "total": 0, "hidden": 0} and N.panel() is None and N.frame("X") is None
    keep(LAST, [line(LAST, "A", 10)])
    N.STATE["job"] = "download"
    assert N.run(["f:6"]) is False and N.download() is False


def test_stop_ends_a_run_and_keeps_the_last_result(year, monkeypatch):
    monkeypatch.setattr(N, "_background", lambda fn, *a: fn(*a))
    N.run(["f:6"])
    before = N.result()
    real = N.panel

    def stopped():
        N.cancel()
        return real()
    monkeypatch.setattr(N, "panel", stopped)
    N.run(["f:1"])
    assert N.result() == before and N.STATE["job"] is None and N.STATE["text"] == "stopped" and N.STATE["error"] is None


def test_stop_while_the_files_are_read_leaves_nothing_half_read():
    d = bday(3)
    for day in d:
        keep(day, [line(day, "A", 10)])
    N.STATE.update(job="scan", cancel=True)
    with pytest.raises(InterruptedError):
        N.panel()
    N.STATE.update(job=None)
    assert len(N.panel().days) == 3


def test_the_normal_stores_are_not_touched(year):
    N.scan(["f:6"])
    assert D._load("FLAT", "1d") is None and ADJ._read() == []


def test_a_chart_of_a_stock_nobody_else_has(year):
    from ps.feed import chartdata as CD

    def unknown(y, tf):
        raise LookupError("No prices were found")
    df, src = CD.candles("THINUP", "1d", yahoo=unknown)
    assert len(df) == 262 and "NSE's daily files" in src["label"]
    assert len(CD.candles("THINUP", "1wk", yahoo=unknown)[0]) > 50
    for sym, tf in (("THINUP", "5m"), ("NOBODY", "1d")):
        with pytest.raises(LookupError):
            CD.candles(sym, tf, yahoo=unknown)

    def offline(y, tf):
        raise OSError("no net")
    assert len(CD.candles("THINUP", "1d", yahoo=offline)[0]) == 262
