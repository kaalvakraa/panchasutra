"""v0.3 part 6: the daily end-of-day email. The report (PC, cloud, partial, failure), the relay client against a local
stand-in for the Apps Script (with its redirect), the precheck's decisions, --eod-once end to end, and no URL or token
in any log line. Loopback only."""
import base64
import datetime as dt
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from ps import eod_once as EO, relay as RL, report as REP

DAY = dt.date(2026, 12, 21)
TOKEN = "t0k3n-for-tests-only"


def fixture(source="pc", partial=False):
    row = lambda s: {"symbol": s, "counts": "4 filters · 3 families", "close": 2940.5, "entry": 2950.0, "stop": 2900.0,
                     "target1": 3025.0, "target2": 3100.0, "qty": 20, "risk_rupees": 1000.0}
    return {"day": DAY, "source": source, "coverage": (515, 520), "market": "Nifty uptrend · VIX normal",
            "long": [row("RELIANCE"), row("TCS")], "short": [row("INFY")],
            "filters": [{"title": "Bullish breakout", "hits": 5, "new": 2}, {"title": "My screener", "hits": 1, "new": 1, "yours": True}],
            "hits": [{"symbol": "RELIANCE", "filter": "Bullish breakout", "bias": "bull", "close": 2940.5},
                     {"symbol": "INFY", "filter": "Bearish breakdown", "bias": "bear", "close": 1500.0}],
            "paper": "today ₹1,200.00", "issues": ["5 stocks had no candle"], "prices": "NSE bhavcopy (515 stocks)", "partial": partial}


def test_the_pc_report():
    r = REP.build(fixture())
    assert r["subject"] == "Panchasutra · End of day · Mon 21 Dec 2026 · 1 long · 1 short"
    assert "Coverage: 515/520 stocks" in r["text"] and "Nifty uptrend" in r["text"] and "Paper trading" in r["text"]
    assert "Sent by your PC" in r["text"] and REP.DISCLAIMER in r["text"] and "My screener: 1 (1 new) · yours" in r["text"]
    assert "buy above ₹2,950.00" in r["text"] and "sell below" in r["text"]
    assert "cid:mark" in r["html"] and "http" not in r["html"] and len(r["html"].encode()) < 200_000
    assert r["inline"][0]["cid"] == "mark"
    csv = base64.b64decode(r["attachments"][0]["base64"]).decode()
    assert csv.splitlines()[0] == "symbol,filter,side,close,entry,stop" and "INFY,Bearish breakdown,short" in csv


def test_the_cloud_report_has_no_paper_section_and_says_partial():
    r = REP.build(fixture("cloud", partial=True))
    assert "\nPaper trading\n" not in r["text"] and "Sent by the cloud scan (no paper trading section)" in r["text"]
    assert r["partial"] and "(partial" in r["text"]


def test_the_failure_email():
    r = REP.failure(DAY, "NSE and Yahoo did not answer", "2026-12-18")
    assert r["subject"] == "Panchasutra · End-of-day scan failed today · Mon 21 Dec 2026"
    assert "NSE and Yahoo did not answer" in r["text"] and "2026-12-18" in r["text"]


def test_rupees_use_indian_grouping():
    assert REP.rupees(1234567.5) == "₹12,34,567.50" and REP.rupees(950) == "₹950.00" and REP.rupees(None) == "–"


# ---------------------------------------------------------------- a stand-in for the Apps Script relay

class FakeRelay:
    """Code.gs's rules: a bad token is refused, one summary a day (force resends), notes per sender."""
    def __init__(self):
        self.sent, self.status, self.calls, self.replies = {}, [], [], {}
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), self.handler())
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/macros/s/x/exec"

    def handler(self):
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.calls.append(req)
                if req.get("token") != TOKEN:
                    out = {"ok": False, "error": "bad_token"}
                elif req["kind"] == "check":
                    out = {"ok": True, "trading_day": True, "summary_sent": req["date"] in fake.sent, "pc_active": False}
                elif req["kind"] == "status":
                    fake.status.append(req.get("stage"))
                    out = {"ok": True}
                elif req["kind"] == "summary":
                    if req["date"] in fake.sent and not req.get("force"):
                        out = {"ok": True, "sent": False, "reason": "already_sent"}
                    else:
                        fake.sent[req["date"]] = req
                        out = {"ok": True, "sent": True}
                else:
                    out = {"ok": True, "sent": True}
                key = str(len(fake.calls))
                fake.replies[key] = out
                self.send_response(302)                 # as Apps Script does: the answer is behind a redirect
                self.send_header("Location", f"http://127.0.0.1:{fake.srv.server_address[1]}/echo?k={key}")
                self.end_headers()

            def do_GET(self):
                k = self.path.split("k=")[-1]
                body = json.dumps(fake.replies.get(k, {"ok": False})).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
        return H


@pytest.fixture
def fake():
    f = FakeRelay()
    yield f
    f.srv.shutdown()


def test_the_relay_client_follows_the_redirect_and_sends_once(fake):
    r = RL.Relay(fake.url, TOKEN, "cloud", calendar=lambda: {"holidays": ["2026-12-25"], "special": {}}, sleep=lambda s: None)
    assert r.check("2026-12-21")["summary_sent"] is False
    rep = REP.build(fixture("cloud"))
    assert r.summary("2026-12-21", rep)["sent"] is True
    assert r.summary("2026-12-21", rep)["sent"] is False                      # the first one wins
    assert r.summary("2026-12-21", rep, force=True)["sent"] is True
    assert fake.calls[0]["holidays"] == ["2026-12-25"] and fake.calls[0]["source"] == "cloud"


def test_a_bad_token_is_not_retried_and_nothing_leaks(fake):
    r = RL.Relay(fake.url, "wrong-token", "pc", sleep=lambda s: None)
    with pytest.raises(RL.RelayError) as e:
        r.check("2026-12-21")
    assert e.value.kind == "bad_token" and len(fake.calls) == 1
    assert fake.url not in str(e.value) and "wrong-token" not in str(e.value) + repr(r)


def test_an_unreachable_relay_is_retried_twice():
    slept = []
    r = RL.Relay("http://127.0.0.1:9/exec", TOKEN, "pc", sleep=slept.append)
    with pytest.raises(RL.RelayError) as e:
        r.check("2026-12-21")
    assert e.value.kind == "unreachable" and slept == [2, 4] and "127.0.0.1:9" not in str(e.value)


# ---------------------------------------------------------------- the precheck

class Stub:
    def __init__(self, check=None, fail=None):
        self.c, self.fail, self.st = check or {}, fail, []

    def check(self, date):
        if self.fail:
            raise RL.RelayError(self.fail)
        return self.c

    def status(self, date, stage, note="", coverage=""):
        self.st.append(stage)


def utc(y, mo, d, h, m):
    return dt.datetime(y, mo, d, h, m, tzinfo=dt.timezone.utc)


@pytest.mark.parametrize("when,trigger,force,stub,special,want", [
    (utc(2026, 12, 25, 12, 17), "schedule", False, Stub(), {}, (False, False)),                        # holiday
    (utc(2026, 12, 26, 12, 17), "schedule", False, Stub(), {}, (False, False)),                        # Saturday
    (utc(2026, 12, 26, 12, 17), "schedule", False, Stub({}), {"2026-12-26": {"open": "18:00"}}, (True, False)),   # special session
    (utc(2026, 12, 21, 12, 17), "schedule", False, Stub({"summary_sent": True}), {}, (False, False)),  # already sent
    (utc(2026, 12, 21, 12, 17), "schedule", True, Stub({"summary_sent": True}), {}, (True, False)),    # forced
    (utc(2026, 12, 21, 12, 17), "schedule", False, Stub({"pc_active": True}), {}, (False, False)),     # the PC is on it
    (utc(2026, 12, 21, 15, 47), "schedule", False, Stub({"pc_active": True}), {}, (True, True)),       # last attempt
    (utc(2026, 12, 21, 13, 17), "workflow_dispatch", False, Stub({}), {}, (True, True)),               # by hand
    (utc(2026, 12, 21, 12, 17), "schedule", False, Stub(fail="unreachable"), {}, (True, False)),      # relay down
])
def test_the_precheck_decisions(when, trigger, force, stub, special, want):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
    import daily_precheck as PC
    assert PC.decide(when, trigger, force, stub, {"2026-12-25"}, special, log=lambda m: None) == want
    if want == (False, False) and stub.c.get("pc_active"):
        assert stub.st == ["waiting for the PC"]


def test_the_precheck_prints_for_github_output(monkeypatch, capsys, tmp_path):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
    import daily_precheck as PC
    monkeypatch.delenv("PS_RELAY_URL", raising=False)
    monkeypatch.setenv("PANCHASUTRA_DATA", str(tmp_path))
    PC.main()
    out = capsys.readouterr().out.split()
    assert len(out) == 2 and out[0] in ("run=true", "run=false") and out[1] in ("last=true", "last=false")


# ---------------------------------------------------------------- --eod-once end to end (fixture data, the fake relay)

@pytest.fixture
def eod(monkeypatch, tmp_path):
    from ps import data as D, scanner as SC, store as S
    monkeypatch.setattr(S, "DB", tmp_path / "scans.db")            # its own: an older scan of another test is not today's
    monkeypatch.setattr(S, "_READY", False)
    calls = {"scan": 0, "logs": []}
    monkeypatch.setattr(EO, "trading_day", lambda day: True)
    monkeypatch.setattr(EO, "_universe", lambda log: {"cash": ["A", "B"], "fno": []})
    monkeypatch.setattr(EO, "refresh_cloud", lambda u, day, log: "NSE bhavcopy (2 stocks)")
    cover = {"have": 2}
    monkeypatch.setattr(D, "eod_coverage", lambda syms, day: (cover["have"], 2, []))
    monkeypatch.setattr(SC, "run_now", lambda kind, log=None, refresh=True: calls.__setitem__("scan", calls["scan"] + 1) or {"hits": 2})
    monkeypatch.setattr(REP, "gather", lambda day, source, coverage, prices, partial=False, issues=None: {**fixture(source, partial), "coverage": coverage})
    return calls, cover


def now():
    from sm import market as M
    return dt.datetime(2026, 12, 21, 17, 47, tzinfo=M.IST)


def test_eod_once_sends_exactly_once(fake, eod):
    calls, _ = eod
    rel = RL.Relay(fake.url, TOKEN, "cloud", sleep=lambda s: None)
    logs = []
    assert EO.run("cloud", False, now=now(), rel=rel, log=logs.append) == 0
    assert EO.run("cloud", True, now=now(), rel=rel, log=logs.append) == 0
    assert len(fake.sent) == 1 and fake.status[0] == "starting" and calls["scan"] == 2
    assert not any(fake.url in m or TOKEN in m for m in logs)


def test_eod_once_waits_for_data_then_sends_partial_on_the_last_attempt(fake, eod):
    calls, cover = eod
    cover["have"] = 1                                   # 1 of 2: below 95%
    rel = RL.Relay(fake.url, TOKEN, "cloud", sleep=lambda s: None)
    assert EO.run("cloud", False, now=now(), rel=rel, log=lambda m: None) == 0
    assert fake.sent == {} and "waiting for data" in fake.status and calls["scan"] == 0
    assert EO.run("cloud", True, now=now(), rel=rel, log=lambda m: None) == 0
    assert list(fake.sent.values())[0]["partial"] is True


def test_eod_once_failure_on_the_last_attempt_emails_why(fake, eod, monkeypatch):
    from ps import scanner as SC
    monkeypatch.setattr(SC, "run_now", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("Yahoo did not answer")))
    rel = RL.Relay(fake.url, TOKEN, "cloud", sleep=lambda s: None)
    assert EO.run("cloud", False, now=now(), rel=rel, log=lambda m: None) == 1
    assert fake.sent == {} and "failed" in fake.status
    assert EO.run("cloud", True, now=now(), rel=rel, log=lambda m: None) == 1
    s = list(fake.sent.values())[0]
    assert s["subject"].startswith("Panchasutra · End-of-day scan failed today") and "Yahoo did not answer" in s["text"]


def test_eod_once_exits_at_once_on_a_holiday(monkeypatch):
    monkeypatch.setattr(EO, "trading_day", lambda day: False)
    assert EO.run("cloud", False, now=now(), rel=None, log=lambda m: None) == 0


def test_eod_once_with_an_unreachable_relay_exits_2(eod):
    rel = RL.Relay("http://127.0.0.1:9/exec", TOKEN, "cloud", sleep=lambda s: None)
    assert EO.run("cloud", True, now=now(), rel=rel, log=lambda m: None) == 2


def test_the_pc_keeps_the_relay_sealed_and_empty_on_a_fresh_install(tmp_path, monkeypatch):
    from sm import market as M
    monkeypatch.setattr(M, "DATA", tmp_path)
    assert EO.pc_settings() == {"on": False, "url_set": False, "token_set": False} and EO.pc_relay() is None
    with pytest.raises(ValueError):
        EO.save_pc(url="https://evil.example.com/x")
    EO.save_pc(url="https://script.google.com/macros/s/abc/exec", token=TOKEN, on=True)
    raw = (tmp_path / "email.json").read_text()
    from lab import secure as SEC
    if SEC.available():
        assert TOKEN not in raw and "script.google.com" not in raw
    assert EO.pc_settings() == {"on": True, "url_set": True, "token_set": True} and EO.pc_relay() is not None


def test_no_relay_secrets_in_the_repository():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    for f in list((root / "tools").rglob("*")) + list((root / ".github").rglob("*.yml")) + [root / "docs" / "APP_DESCRIPTION.md"]:
        if f.is_file():
            t = f.read_text(encoding="utf-8", errors="ignore")
            assert "script.google.com/macros/s/A" not in t, f       # a real deployment ID starts AKfy...
    gs = (root / "tools" / "daily-email" / "Code.gs").read_text(encoding="utf-8")
    assert "RELAY_TOKEN', (Utilities.getUuid()" in gs                # the token is made in the owner's account, never committed


def test_the_fallback_lists_are_in_the_repository_and_the_built_app():
    """They were once left out by .gitignore's data/ rule: present on the developer's PC, missing everywhere else."""
    import shutil
    import subprocess
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    for f in ("ps/data/nse_holidays.json", "ps/data/universe_fallback.csv"):
        assert (root / f).stat().st_size > 100, f
        if shutil.which("git") and (root / ".git").exists():
            r = subprocess.run(["git", "check-ignore", "-q", f], cwd=root)
            assert r.returncode == 1, f"{f} is ignored by git"
    assert '"ps" / "data"), "ps/data")' in (root / "packaging" / "panchasutra.spec").read_text(encoding="utf-8")


def test_the_pc_report_reads_the_real_paper_account(tmp_path, monkeypatch):
    """gather() itself, on an empty store: the paper section comes from the paper account, not from a stand-in."""
    from ps import data as D, paper as P, store as S
    monkeypatch.setattr(S, "DB", tmp_path / "ps.db")
    monkeypatch.setattr(S, "_READY", False, raising=False)
    monkeypatch.setattr(D, "universe", lambda refresh=False: {"cash": [], "fno": []})
    monkeypatch.setattr(P, "DB", tmp_path / "paper.db")            # another test's trades are not this account's
    monkeypatch.setattr(P, "PATH", tmp_path / "paper.json")
    monkeypatch.setattr(P, "_STATE", {"doc": None, "conn": None, "db": None, "saved": {}, "events": [], "backup_day": None})
    pc = REP.build(REP.gather(DAY, "pc", (0, 0), "x"))["text"]
    assert "\nPaper trading\n" in pc and "booked all time ₹" in pc and "could not be read" not in pc
    assert "\nPaper trading\n" not in REP.build(REP.gather(DAY, "cloud", (0, 0), "x"))["text"]


def test_new_means_new_since_an_earlier_day_not_the_last_scan(tmp_path, monkeypatch):
    from ps import data as D, plan as PLAN, scanner as SC, score as SCORE, store as S
    monkeypatch.setattr(S, "DB", tmp_path / "ps.db")
    monkeypatch.setattr(S, "_READY", False, raising=False)
    monkeypatch.setattr(D, "universe", lambda refresh=False: {"cash": ["A", "B"], "fno": []})
    monkeypatch.setattr(SC, "filters", lambda all_=False: [{"id": 8, "title": "X", "bias": "bull"}])
    monkeypatch.setattr(SCORE, "top", lambda *a, **k: {"top": []})
    monkeypatch.setattr(PLAN, "for_symbol", lambda *a, **k: None)
    hit = lambda s: {"filter_id": 8, "symbol": s, "bias": "bull", "details": {}}
    S.save_scan("eod", 1.0, "2026-12-18", "t", [hit("A")], [])
    S.save_scan("eod", 2.0, DAY.isoformat(), "t", [hit("A"), hit("B")], [])
    S.save_scan("eod", 3.0, DAY.isoformat(), "t", [hit("A"), hit("B")], [])          # the same day again
    assert REP.gather(DAY, "cloud", (2, 2), "x")["filters"] == [{"title": "X", "hits": 2, "new": 1, "yours": False}]
