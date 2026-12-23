"""Every /api/ps/ page the engine answers is asked once: none may crash. Health once did (a missing import) while every
other test passed, because none of them called it."""
import re
from pathlib import Path

import pytest

from ps import api as API

SRC = (Path(__file__).resolve().parent.parent / "ps" / "api.py").read_text(encoding="utf-8")
GET = SRC[SRC.index("\ndef get(path, q):"):SRC.index("\ndef ", SRC.index("\ndef get(path, q):") + 5)]
ROUTES = sorted(set(re.findall(r'"(/api/ps/[a-z_/]+)"', GET)))
ASKS_THE_INTERNET = {"/api/ps/news", "/api/ps/broker/check"}


def test_the_routes_were_found():
    assert len(ROUTES) >= 20 and {"/api/ps/health", "/api/ps/status", "/api/ps/email", "/api/ps/perf", "/api/ps/alerts"} <= set(ROUTES)


@pytest.mark.parametrize("path", [r for r in ROUTES if r not in ASKS_THE_INTERNET])
def test_no_route_crashes(path, monkeypatch):
    monkeypatch.setattr(API.D, "universe", lambda refresh=False: {"cash": ["TCS"], "fno": ["TCS"]})
    try:
        API.get(path, {})
    except ValueError:
        pass                          # it needs a question (a stock, a number) and says so: a clean 400, not a crash


def test_health_has_the_holiday_reminder_and_the_email_line():
    import datetime as dt
    h = API.get("/api/ps/health", {})
    assert "text" in h["holidays"] and h["email"]["on"] is False
    assert API.holiday_reminder(dt.date(2026, 12, 23))["warn"] is True and API.holiday_reminder(dt.date(2026, 6, 1))["warn"] is False


@pytest.mark.parametrize("path", ["/api/ps/email/test", "/api/ps/email/resend"])
def test_the_email_buttons_work(path, monkeypatch):
    from ps import eod_once as EO, report as REP
    sent = []

    class Relay:
        def test(self, date, subject, text):
            sent.append(date)
            return {"sent": True}

        def summary(self, date, report, force=False):
            sent.append((date, force))
            return {"sent": True}
    monkeypatch.setattr(EO, "pc_relay", lambda: Relay())
    monkeypatch.setattr(REP, "gather", lambda *a, **k: {})
    monkeypatch.setattr(REP, "build", lambda d: {"subject": "s", "text": "t"})
    monkeypatch.setattr(API.D, "universe", lambda: {"cash": [], "fno": []})
    assert API.post(path, {})["sent"] is True and len(sent) == 1
    monkeypatch.setattr(EO, "pc_relay", lambda: None)
    with pytest.raises(ValueError, match="relay URL"):
        API.post(path, {})
