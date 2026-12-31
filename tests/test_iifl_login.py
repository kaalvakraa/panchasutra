"""IIFL from the keys to "You are logged in", over the app's real server. IIFL's own page is played by `iifl_page`, which does
what its script does (markets.iiflcapital.com, read on 31 December 2026): it takes the return address from the link as it is
written, without undoing any %3A, and adds the rest of the link and the login code to it."""
import hashlib
import urllib.request
from urllib.error import HTTPError

import pytest

import app
from lab import brokers as B, prices as LP
from ps.feed import iifl as IF

from test_http import base, call  # noqa: F401  (the server)

KEYS = {"broker": "iifl", "app_key": "MYKEY", "app_secret": "MYSECRET", "redirect": "http://127.0.0.1:8810/broker/iifl/callback"}


def iifl_page(link, code="CODE123", client="AB1234"):
    """Where IIFL sends the browser after the login."""
    q = dict(p.partition("=")[::2] for p in link.split("?", 1)[1].split("&"))
    more = "&".join(f"{k}={v}" for k, v in q.items() if k not in ("redirecturl", "appkey", "v"))
    return q["redirecturl"] + ("&" if "?" in q["redirecturl"] else "?") + (more + "&" if more else "") + f"authcode={code}&clientid={client}"


@pytest.fixture
def iifl(tmp_path, monkeypatch):
    """IIFL's server: gives a session for the right checksum. Returns the answers it gave."""
    monkeypatch.setattr(LP, "SETTINGS", tmp_path / "settings.json")
    monkeypatch.setattr(LP, "OLD_SECRETS", tmp_path / "none.json")
    monkeypatch.setitem(LP._CACHE, "key", None)
    monkeypatch.setattr(LP, "_PENDING", {})
    monkeypatch.setattr(LP, "_SESSIONS", {})
    monkeypatch.setattr(LP, "_CUR", {})
    asked, how = [], {"refuse": None}

    def answer(who, url, headers=None, body=None, **k):
        assert url == "https://api.iiflcapital.com/v1/getusersession"
        asked.append(body)
        if how["refuse"]:
            raise B.Refused(f"IIFL Capital refused: {how['refuse']}")
        if body["checkSum"] != hashlib.sha256(b"AB1234" + b"CODE123" + b"MYSECRET").hexdigest():
            raise B.Refused("IIFL Capital refused: Invalid checksum")
        return {"status": "Ok", "userSession": "SESSION-1"}
    monkeypatch.setattr(B, "call", answer)
    return asked, how


def come_back(base, address):  # noqa: F811
    """The browser opens the address IIFL gave: no key, no header, as a real return."""
    assert address.startswith("http://127.0.0.1:8810/broker/iifl/callback?"), address
    try:
        with urllib.request.urlopen(address.replace("http://127.0.0.1:8810", base), timeout=20) as r:
            return r.status, r.read().decode()
    except HTTPError as e:
        return e.code, e.read().decode()


def start(base):  # noqa: F811
    code, r = call(base, "/api/rt/keys", KEYS)
    assert code == 200 and r["ok"], r
    return r["login_url"]


def test_save_log_in_come_back_and_stay_logged_in(base, iifl):  # noqa: F811
    link = start(base)
    code, page = come_back(base, iifl_page(link))
    assert code == 200 and "You are logged in" in page and "IIFL Capital is connected" in page
    assert LP.mode() == "iifl" and LP._PENDING == {}
    s = call(base, "/api/rt/status")[1]
    assert s["mode"] == "iifl" and "iifl" in s["saved"]
    raw = LP.SETTINGS.read_text(encoding="utf-8")
    assert "MYSECRET" not in str(s) and "SESSION-1" not in str(s)               # never handed to a page
    if app.os.name == "nt":
        assert "MYSECRET" not in raw and "SESSION-1" not in raw                 # and not readable on the disk
    LP._SESSIONS.clear()                                                         # the app is closed and opened again
    LP._CACHE["key"] = None
    assert LP._session("iifl") == {"token": "SESSION-1", "client": "AB1234"}
    # the next day: only the login, not the keys
    code, r = call(base, "/api/rt/login", {"broker": "iifl"})
    assert code == 200 and "appkey=MYKEY&redirecturl=http://127.0.0.1:8810/" in r["login_url"]
    assert "You are logged in" in come_back(base, iifl_page(r["login_url"]))[1]


def test_the_old_link_ended_on_iifls_own_site():
    old = "https://markets.iiflcapital.com/?v=1&appkey=K&redirecturl=http%3A%2F%2F127.0.0.1%3A8810%2Fbroker%2Fiifl%2Fcallback&state=s"
    assert iifl_page(old).startswith("http%3A%2F%2F127")                        # not an address: the browser stays on IIFL's site
    assert iifl_page(IF.login_url("K", KEYS["redirect"], "s")).startswith("http://127.0.0.1:8810/broker/iifl/callback?state=s&authcode=")


@pytest.mark.parametrize("why,want", [("Invalid checksum", "Invalid checksum"), ("IP address not whitelisted", "as the static IP."), ("Invalid IP", "Show my public IP")])
def test_a_refusal_says_why_and_the_next_try_works(base, iifl, why, want):  # noqa: F811
    iifl[1]["refuse"] = why
    link = start(base)
    code, page = come_back(base, iifl_page(link))
    assert code == 400 and "The login did not finish" in page and want in page, page
    iifl[1]["refuse"] = None
    assert come_back(base, iifl_page(link))[0] == 200


def test_a_return_that_is_not_this_login_is_refused(base, iifl):  # noqa: F811
    link = start(base)
    good = iifl_page(link)
    state = good.split("state=")[1].split("&")[0]
    assert "does not belong" in come_back(base, good.replace(state, "other"))[1] and not iifl[0]
    assert "did not send a login code" in come_back(base, good.split("&authcode")[0])[1] and not iifl[0]
    assert come_back(base, good)[0] == 200
    code, page = come_back(base, good)                                           # the page reloaded
    assert code == 400 and "Press Log in" in page


@pytest.mark.parametrize("broken", [False, True])
def test_the_address_can_be_pasted(base, iifl, broken):  # noqa: F811
    """What the browser shows when it did not come back, also the broken one that versions up to 0.3.0.92 ended on."""
    address = iifl_page(start(base))
    if broken:
        address = "https://markets.iiflcapital.com/http%3A%2F%2F127.0.0.1%3A8810%2Fbroker%2Fiifl%2Fcallback?" + address.split("?", 1)[1]
    code, r = call(base, "/api/rt/code", {"broker": "iifl", "url": address})
    assert code == 200 and r["ok"], r
    assert LP.mode() == "iifl"


def test_missing_keys_are_named(base, iifl):  # noqa: F811
    for gone in ("app_key", "app_secret"):
        code, r = call(base, "/api/rt/keys", {**KEYS, gone: " "})
        assert code == 400 and not LP.saved("iifl"), r
    code, r = call(base, "/api/rt/login", {"broker": "iifl"})
    assert code == 400 and "Save your IIFL Capital keys first" in r["error"]


# ----------------------------------------------------------------------------- after the login: prices and candles
NSEEQ = """Exchange,Underlying Instrument Symbol,Instrument ID,Instrument Type,Option Type,Strike Price,Underlying Instrument Name,Formatted Instrument Name,Trading Symbol,Series,qtyLimit,Expiry,Lot Size,Tick Size,mtfEligibility,leverage
NSEEQ,21STCENMGM,7750,0,,,21STCENMGM,21ST CENTURY MGMT SERVICE,21STCENMGM-BE,BE,343350,,1,0.01,N,0
NSEEQ,RELIANCE,2885,0,,,RELIANCE,RELIANCE INDUSTRIES LTD,RELIANCE-EQ,EQ,81195,,1,0.1,Y,3.73X
NSEEQ,RELIANCE,99999,0,,,RELIANCE,RELIANCE BOND,RELIANCE-N1,N1,1,,1,0.1,N,0
"""
INDEX = """Exchange,Underlying Instrument Symbol,Instrument ID,Instrument Type,Option Type,Strike Price,Underlying Instrument Name,Formatted Ins Name,Trading Symbol,qtyLimit,Expiry,Lot Size,Tick Size
NSEEQ,NIFTY 50,999920000,INDEX,,,NIFTY 50,NIFTY 50,NIFTY 50 INDEX,,,,0
NSEEQ,NIFTY BANK,999920005,INDEX,,,NIFTY BANK,BANK NIFTY,BANK NIFTY INDEX,,,,0
NSEEQ,NIFTY FIN SERVICE,999920041,INDEX,,,NIFTY FIN SERVICE,NIFTY FIN SERVICE,NIFTY FIN SERVICE,,,,0
NSEEQ,NIFTY MIDCAP SELECT,999920056,INDEX,,,NIFTY MIDCAP SELECT,NIFTY MIDCAP SELECT,NIFTY MIDCAP SELECT,,,,0
BSEEQ,SENSEX,999901,INDEX,,,SENSEX,SENSEX,SENSEX,,,,0
"""
S = {"token": "T", "client": "C"}


def test_stocks_and_indices_are_found_in_iifls_own_lists(tmp_path, monkeypatch):
    """The columns are those of IIFL's real files (31 December 2026)."""
    b = B.ALL["iifl"]
    monkeypatch.setattr(B, "DIR", tmp_path)
    monkeypatch.setattr(b, "_contracts", {"day": None, "map": {}})
    (tmp_path / "iifl_contracts.json").write_text('{"day": "%s", "map": {"RELIANCE-BAD": "1"}}' % B.M.now_ist().date())      # an earlier version's
    monkeypatch.setattr(b, "_text", lambda url, s=None: NSEEQ if "NSEEQ" in url else INDEX)
    assert b.wire(["RELIANCE", "21STCENMGM", "NOSUCH"]) == {"NIFTY": "999920000", "BANKNIFTY": "999920005", "FINNIFTY": "999920041", "MIDCPNIFTY": "999920056",
                                                           "RELIANCE": "2885", "21STCENMGM": "7750"}


def test_prices_are_asked_for_as_a_plain_list(monkeypatch):
    b, asked = B.ALL["iifl"], []

    def answer(who, url, headers=None, body=None, **k):
        asked.append(body)
        if not isinstance(body, list):
            raise B.Refused("IIFL Capital refused: HTTP 400")
        return {"status": "Ok", "result": [{"instrumentId": q["instrumentId"], "ltp": 101.5, "open": 100, "high": 102, "low": 99, "close": 98, "tradedVolume": 5000} for q in body]}
    monkeypatch.setattr(B, "call", answer)
    got = [x for part in b.sweep({}, S, {f"S{i}": str(i) for i in range(1, 121)}, {}) for x in part]
    assert [len(q) for q in asked] == [50, 50, 20] and asked[0][0] == {"exchange": "NSEEQ", "instrumentId": "1"}
    assert len(got) == 120 and got[0] == ("S1", {"ltp": 101.5, "open": 100, "high": 102, "low": 99, "prev": 98, "vol": 5000})


@pytest.mark.parametrize("result", [
    [{"instrumentId": "2885", "candles": [["2026-12-30T09:15:00", 1, 3, 0.5, 2, 10], ["2026-12-30T09:20:00", 2, 4, 1.5, 3, None]]}],
    {"candles": [["2026-12-30T09:15:00+05:30", 1, 3, 0.5, 2, 10], ["2026-12-30 09:20:00", 2, 4, 1.5, 3, 0]]},
    [[1798602300, 1, 3, 0.5, 2, 10], [1798602600000, 2, 4, 1.5, 3, 0], ["not a time", 1, 1, 1, 1, 1], None],
    ["1798602300|1|3|0.5|2|10", "1798602600|2|4|1.5|3|0"],
    [{"time": 1798602300, "open": 1, "high": 3, "low": 0.5, "close": 2, "volume": 10}, {"date": "2026-12-30T09:20", "open": 2, "high": 4, "low": 1.5, "close": 3}],
])
def test_candles_are_read_in_every_form(monkeypatch, result):
    monkeypatch.setattr(B, "call", lambda *a, **k: {"status": "Ok", "result": result})
    t = 1798602300
    assert B.ALL["iifl"].history({}, S, "2885", "5m", t - 100, t + 1000) == [[t, 1, 3, 0.5, 2, 10], [t + 300, 2, 4, 1.5, 3, 0]]


def test_a_question_iifl_does_not_understand_keeps_the_login(monkeypatch):
    def refuse(*a, **k):
        raise B.Refused("IIFL Capital refused: HTTP 400")
    monkeypatch.setattr(B, "call", refuse)
    with pytest.raises(ValueError, match="marketquotes, HTTP 400") as e:
        list(B.ALL["iifl"].sweep({}, S, {"A": "1"}, {}))
    assert not isinstance(e.value, B.Refused)
    monkeypatch.setattr(B, "call", lambda *a, **k: {"stat": "Not_ok", "emsg": "Invalid instrument"})      # said inside an HTTP 200
    with pytest.raises(ValueError, match="Invalid instrument"):
        list(B.ALL["iifl"].sweep({}, S, {"A": "1"}, {}))
