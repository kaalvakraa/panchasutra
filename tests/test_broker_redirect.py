"""The daily login's return address: brokers that compare it with the one saved in the user's app (FYERS, IIFL) get exactly
that one. No network: only the addresses are built, and the exchange is a stand-in."""
from urllib.parse import parse_qs, urlparse

import pytest

from lab import brokers as B, prices as LP

OURS = "http://127.0.0.1:8810/broker/{}/callback"
FYERS_PAGE = "https://trade.fyers.in/api-login/redirect-uri/index.html"
KEYS = {"fyers": {"api_key": "ABCDEFGHIJ-100", "api_secret": "secret-1"}, "iifl": {"app_key": "KEY1", "app_secret": "secret-1"}}
SENT = {"fyers": "redirect_uri", "iifl": "redirecturl"}


@pytest.fixture(autouse=True)
def own_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(LP, "SETTINGS", tmp_path / "settings.json")
    monkeypatch.setattr(LP, "OLD_SECRETS", tmp_path / "none.json")
    monkeypatch.setattr(LP, "restart", lambda *a, **k: None)
    monkeypatch.setitem(LP._CACHE, "key", None)
    monkeypatch.setattr(LP, "_PENDING", {})


def sent(bid, url):
    return parse_qs(urlparse(url).query)[SENT[bid]][0]


@pytest.mark.parametrize("bid", ["fyers", "iifl"])
def test_the_login_sends_the_address_saved_in_the_broker_app(bid):
    assert sent(bid, LP.save_keys({"broker": bid, **KEYS[bid]})) == OURS.format(bid)               # nothing said: ours
    theirs = "https://example.com/Back/?x=1"
    assert sent(bid, LP.login_url(bid, theirs)) == theirs                                          # letter for letter
    assert sent(bid, LP.login_url(bid)) == theirs                                                  # and remembered
    assert LP.public_status()["redirects"] == {bid: theirs}
    assert sent(bid, LP.save_keys({"broker": bid, **KEYS[bid]})) == theirs                         # new keys keep it
    assert sent(bid, LP.login_url(bid, OURS.format(bid))) == OURS.format(bid) and LP.public_status()["redirects"] == {}
    assert LP.saved(bid)


def test_it_can_be_given_with_the_keys_and_goes_with_them():
    url = LP.save_keys({"broker": "fyers", **KEYS["fyers"], "redirect": f" {FYERS_PAGE} "})
    assert sent("fyers", url) == FYERS_PAGE == B.ALL["fyers"].card()["own_page"]
    LP.forget_keys("fyers")
    assert LP.public_status()["redirects"] == {}


@pytest.mark.parametrize("bad", ["trade.fyers.in/x", "http://example.com/x", "javascript:alert(1)", "https://a b.com/", "https://u:p@example.com/",
                                 "https://example.com:port/", "https://" + "a" * 400])
def test_an_address_that_cannot_be_right_is_refused_and_nothing_is_saved(bad):
    with pytest.raises(ValueError, match="redirect address"):
        LP.save_keys({"broker": "fyers", **KEYS["fyers"], "redirect": bad})
    assert not LP.saved("fyers")


def test_every_daily_broker_shows_one_address_even_on_another_port(monkeypatch):
    monkeypatch.setattr(B, "PORT", 50123)                       # 8810 was taken, the engine moved
    daily = [b for b in B.ALL.values() if b.daily]
    assert {b.id for b in daily} == {"zerodha", "fyers", "shoonya", "flattrade", "paytm", "iifl"}
    for b in daily:
        c = b.card()
        assert c["redirect"] == OURS.format(b.id) and any(c["redirect"] in s[1] for s in c["steps"]), b.id
        url = b.login_url({f["key"]: "K" for f in b.fields}, "st")
        assert c["sends_redirect"] == ("127.0.0.1" in url), b.id       # the box is there exactly for those that send one


@pytest.mark.parametrize("paste", ["{p}?s=ok&code=200&auth_code=THE.CODE-of_fyers.123456&state={st}", "auth_code=THE.CODE-of_fyers.123456&state={st}",
                                   " THE.CODE-of_fyers.123456 "])
def test_a_fyers_login_is_finished_with_the_address_or_the_code_alone(paste, monkeypatch):
    url = LP.save_keys({"broker": "fyers", **KEYS["fyers"], "redirect": FYERS_PAGE})
    got = []
    monkeypatch.setattr(B, "call", lambda name, u, *a, **k: got.append(k["body"]["code"]) or {"access_token": "tok"})
    st = parse_qs(urlparse(url).query)["state"][0]
    assert LP.finish_login("fyers", LP.pasted_answer("fyers", paste.format(p=FYERS_PAGE, st=st))) == "FYERS"
    assert got == ["THE.CODE-of_fyers.123456"]


def test_a_login_of_someone_else_is_still_refused():
    LP.save_keys({"broker": "fyers", **KEYS["fyers"]})
    with pytest.raises(ValueError, match="does not belong"):
        LP.finish_login("fyers", LP.pasted_answer("fyers", FYERS_PAGE + "?auth_code=abc&state=other"))
    with pytest.raises(ValueError, match="did not send a login code"):
        LP.finish_login("fyers", LP.pasted_answer("fyers", "https://trade.fyers.in/api-login/error/index.html"))
