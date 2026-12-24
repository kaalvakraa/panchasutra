"""Broker keys encrypted at rest (Windows Data Protection, swapped for a stand-in here), one engine per data folder,
and the private engine.json."""
import json
import os
import sys

import pytest

import engine
from lab import prices as AN
from lab import secure as SEC


@pytest.fixture
def fake_dpapi(monkeypatch, tmp_path):
    monkeypatch.setattr(AN, "SETTINGS", tmp_path / "settings.json")
    monkeypatch.setattr(AN, "OLD_SECRETS", tmp_path / "secrets.json")
    flip = lambda b: bytes(x ^ 0x5A for x in b)
    monkeypatch.setitem(SEC.PROTECT, "fn", lambda b: b"enc:" + flip(b))
    monkeypatch.setitem(SEC.PROTECT, "unfn", lambda b: flip(b[4:]) if b.startswith(b"enc:") else (_ for _ in ()).throw(OSError("bad")))
    monkeypatch.setitem(SEC.PROTECT, "on", lambda: True)
    return tmp_path / "settings.json"


def test_secret_fields_and_logins_are_encrypted_on_disk(fake_dpapi):
    AN._write({"mode": "zerodha", "zerodha": {"api_key": "KEY123456", "api_secret": "SECRET987654"},
               "sessions": {"zerodha": {"day": "2026-12-18", "access_token": "TOKEN-ABCDEF"}}})
    raw = fake_dpapi.read_text()
    for plain in ("KEY123456", "SECRET987654", "TOKEN-ABCDEF"):
        assert plain not in raw
    d = json.loads(raw)
    assert d["mode"] == "zerodha" and SEC.is_sealed(d["zerodha"]["api_secret"]) and SEC.is_sealed(d["sessions"])
    back = AN._read()
    assert back["zerodha"] == {"api_key": "KEY123456", "api_secret": "SECRET987654"}
    assert back["sessions"]["zerodha"]["access_token"] == "TOKEN-ABCDEF"
    assert AN.saved("zerodha")


def test_non_secret_fields_stay_readable(fake_dpapi):
    AN._write({"dhan": {"client_id": "1100", "pin": "4321", "totp_secret": "ABCDEFGH"}})
    d = json.loads(fake_dpapi.read_text())
    assert d["dhan"]["client_id"] == "1100" and SEC.is_sealed(d["dhan"]["pin"])


def test_keys_saved_in_plain_text_by_an_earlier_version_get_encrypted(fake_dpapi):
    fake_dpapi.write_text(json.dumps({"mode": "zerodha", "zerodha": {"api_key": "KEY123456", "api_secret": "SECRET987654"}}))
    assert AN.protect_saved()
    assert "SECRET987654" not in fake_dpapi.read_text()
    assert AN._read()["zerodha"]["api_secret"] == "SECRET987654"
    assert not AN.protect_saved()                         # nothing left to do


def test_a_value_from_another_computer_is_asked_for_again(fake_dpapi):
    fake_dpapi.write_text(json.dumps({"zerodha": {"api_key": "KEY123456", "api_secret": SEC.PREFIX + "bm90IG91cnM="}}))
    before = SEC.STATE["unreadable"]
    assert AN._read()["zerodha"]["api_secret"] == "" and not AN.saved("zerodha")
    assert SEC.STATE["unreadable"] > before


def test_without_dpapi_values_are_kept_as_they_are(monkeypatch):
    monkeypatch.setitem(SEC.PROTECT, "on", lambda: False)
    assert SEC.seal("abc") == "abc"


def test_errors_never_repeat_a_saved_key(fake_dpapi):
    AN._write({"zerodha": {"api_key": "KEY123456", "api_secret": "SECRET987654"}})
    assert "SECRET987654" not in AN._clean("broker said: bad secret SECRET987654", "zerodha")


def test_only_one_engine_per_data_folder(tmp_path):
    first = engine.single_instance(tmp_path / "engine.lock")
    assert first is not None
    if sys.platform != "win32":                           # flock is per open file: a second open sees the lock
        assert engine.single_instance(tmp_path / "engine.lock") is None
    first.close()
    again = engine.single_instance(tmp_path / "engine.lock")
    assert again is not None
    again.close()


@pytest.mark.skipif(sys.platform == "win32", reason="file modes")
def test_engine_json_is_readable_only_by_you(tmp_path):
    p = tmp_path / "engine.json"
    engine.write_private(p, json.dumps({"token": "x"}))
    assert (os.stat(p).st_mode & 0o777) == 0o600


def test_status_tells_the_app_when_the_broker_needs_a_login_or_keys_cannot_be_read(monkeypatch):
    from ps import api as API
    from lab import prices as AN
    from lab import secure as SEC
    monkeypatch.setitem(SEC.STATE, "unreadable", 2)
    monkeypatch.setitem(AN.STATUS, "state", "login")
    b = API._broker_line()
    assert b["state"] == "login" and b["keys_unreadable"] == 2
    assert set(b) == {"state", "name", "mode", "error", "keys_unreadable", "second"}
