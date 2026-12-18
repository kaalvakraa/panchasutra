"""Integration: the real HTTP server (app.py) with every Market Lab page and the Panchasutra routes, from bars on
disk through the indicators, the filters, the database and the score to the JSON the Flutter app reads."""
import json
import threading
import urllib.error
import urllib.request

import pytest

import app
from lab import bars as B
from ps import data as D
from ps import scanner as SC
from ps import store as S

from helpers import walk


@pytest.fixture(scope="module")
def base():
    srv = app.Server(("127.0.0.1", 0), app.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    u = {"fno": ["AAA", "BBB"], "cash": ["AAA", "BBB", "CCC"], "fetched": 1}
    monkeypatch.setattr(D, "universe", lambda refresh=False: u)


def call(base, path, body=None, headers=None):
    h = {"X-Requested-With": "marketlab", "Content-Type": "application/json", app.TOKEN_HEADER: app.TOKEN} if headers is None else headers
    req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(), headers=h)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if r.headers.get_content_type() == "application/json" else raw.decode())
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, raw.decode()


@pytest.mark.parametrize("page,title", [("/", "Market Lab"), ("/smart.html", ""), ("/sector.html", ""), ("/lab.html", "")])
def test_every_market_lab_page_is_served(base, page, title):
    code, html = call(base, page)
    assert code == 200 and "<html" in html.lower() and title in html


@pytest.mark.parametrize("path", ["/api/ps/status", "/api/ps/progress", "/api/ps/filters", "/api/ps/scan?kind=eod",
                                  "/api/ps/scan?kind=intraday", "/api/ps/score?kind=eod&why=0", "/api/ps/score?kind=combined&why=0",
                                  "/api/ps/connectors", "/api/rt/status", "/api/rt/brokers", "/api/status", "/api/sm/replay/dates",
                                  "/api/lab/journal"])
def test_read_routes_answer_json(base, path):
    code, out = call(base, path)
    assert code == 200 and isinstance(out, dict)


@pytest.mark.parametrize("path", ["/api/ps/score?kind=bad", "/api/ps/score?n=abc", "/api/ps/score?n=0", "/api/ps/scan?kind=x",
                                  "/api/ps/scan?id=abc", "/api/ps/why"])
def test_bad_questions_get_400_not_500(base, path):
    code, out = call(base, path)
    assert code == 400 and out.get("error")


def test_files_outside_the_web_folder_are_not_served(base):
    for p in ("/../app.py", "/%2e%2e/app.py", "/..%2fapp.py"):
        code, _ = call(base, p)
        assert code == 404


def test_changes_need_the_local_page_header(base):
    code, _ = call(base, "/api/ps/settings", {"apply_fixes": True}, headers={"Content-Type": "application/json"})
    assert code == 403
    code, _ = call(base, "/api/ps/settings", {"apply_fixes": True},
                   headers={"X-Requested-With": "marketlab", "Origin": "https://evil.example"})
    assert code == 403


def test_settings_are_checked(base):
    for bad in ({"eod_time": "25:00"}, {"eod_time": "nonsense"}, {"eod_time": "10:00"}, {"free_intraday_universe": "all"},
                {"disabled": ["x"]}):
        code, out = call(base, "/api/ps/settings", bad)
        assert code == 400, bad
    code, out = call(base, "/api/ps/settings", {"eod_time": "6:05".replace("6", "16"), "apply_fixes": 1, "disabled": [22]})
    assert code == 200 and out["settings"]["eod_time"] == "16:05" and out["settings"]["apply_fixes"] is True
    code, out = call(base, "/api/ps/filters")
    assert [f["enabled"] for f in out["filters"] if f["id"] == 22] == [False]
    call(base, "/api/ps/settings", {"eod_time": "16:15", "apply_fixes": False, "disabled": []})


def test_run_rejects_unknown_kinds(base):
    code, out = call(base, "/api/ps/run", {"kind": "weekly"})
    assert code == 400


def test_bars_on_disk_to_score_end_to_end(base, monkeypatch):
    """Three stocks' daily bars saved as the downloader saves them, an EOD scan with the real 28 filters, then the
    score and the scan view through HTTP."""
    for i, sym in enumerate(("AAA", "BBB", "CCC")):
        B.save(sym, "1d", walk(400, seed=i, drift=0.002 * (1 - i)))
    today = walk(400).index[-1].date()
    res = SC.scan("eod", universe=D.universe(), today=today, source="test bars",
                  frames_fn=lambda s, t: D.frames(s, t, today=today))
    assert res["symbols"] == 3
    code, view = call(base, "/api/ps/scan?kind=eod")
    assert code == 200 and view["scan"]["id"] == res["id"] and len(view["filters"]) == len([f for f in SC.filters(True) if f["scan"] == "eod"])
    code, top = call(base, "/api/ps/score?kind=eod&why=0")
    assert code == 200
    for row in top["top"]:
        assert row["matched"] >= 1 and row["explanation"].startswith(row["symbol"])
    assert S.latest_scan("eod")["source"] == "test bars"
    # every hit of the saved scan is in the signal ledger, and the scorecard answers over HTTP
    hits = S.hits(res["id"])
    code, led = call(base, "/api/ps/ledger/signals?n=2000")
    keys = {(x["filter_id"], x["symbol"]) for x in led["signals"] if x["day"] == str(today) and x["kind"] == "eod"}
    assert code == 200 and {(h["filter_id"], h["symbol"]) for h in hits} <= keys
    code, card = call(base, "/api/ps/ledger")
    assert code == 200 and card["total"] >= len(hits) and "families" in card
    code, out = call(base, "/api/ps/ledger/resolve", {})
    assert code == 200 and out["ok"] is True


def test_one_connection_answers_many_questions_and_big_answers_are_gzipped(base):
    import gzip
    import http.client
    port = int(base.rsplit(":", 1)[1])
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    for path in ("/api/ps/status", "/api/ps/filters", "/smart.html", "/api/ps/filters", "/"):
        c.request("GET", path, headers={"Accept-Encoding": "gzip", app.TOKEN_HEADER: app.TOKEN})
        r = c.getresponse()
        raw = r.read()
        assert r.status == 200 and r.version == 11
        if r.getheader("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        if path == "/api/ps/filters":
            assert r.getheader("Content-Encoding") == "gzip" and len(json.loads(raw)["filters"]) == 28
        if path.endswith(".html") or path == "/":
            assert r.getheader("Content-Encoding") == "gzip" and b"<html" in raw.lower()
    sock = c.sock
    c.request("GET", "/api/ps/status")
    r = c.getresponse()
    assert r.getheader("Content-Encoding") is None and json.loads(r.read())
    assert c.sock is sock                                         # still the same connection
    c.close()


def test_a_refused_post_still_reads_its_body_so_the_next_question_works(base):
    import http.client
    port = int(base.rsplit(":", 1)[1])
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    c.request("POST", "/api/rt/mode", body=b'{"mode":"auto"}' * 50, headers={"Content-Type": "application/json"})
    r = c.getresponse()
    assert r.status == 403 and json.loads(r.read())["error"] == "forbidden"
    c.request("GET", "/api/ps/status")
    r = c.getresponse()
    assert r.status == 200 and isinstance(json.loads(r.read()), dict)
    c.request("POST", "/api/ps/settings", body=b"x" * 200001, headers={"X-Requested-With": "marketlab", app.TOKEN_HEADER: app.TOKEN})
    r = c.getresponse()
    assert r.status == 413
    r.read()
    c.close()


def test_pages_outside_the_web_folder_are_not_served(base):
    import http.client
    port = int(base.rsplit(":", 1)[1])
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    c.request("GET", "/../app.py", headers={"Accept-Encoding": "gzip"})
    r = c.getresponse()
    assert r.status in (400, 403, 404) or b"import" not in r.read()
    c.close()


@pytest.mark.parametrize("page", ["/", "/smart.html", "/sector.html", "/lab.html", "/panchasutra.html"])
def test_every_page_loads_the_shared_finish_first(base, page):
    with urllib.request.urlopen(base + page) as r:
        html = r.read().decode("utf-8")
    head = html[: html.lower().index("</head>")]
    assert '<link rel="stylesheet" href="/polish.css">' in head
    # the pause-while-hidden helper must run before any of the page's own scripts start their timers
    assert head.index("/polish.js") < head.index("<script>") if "<script>" in head else True


@pytest.mark.parametrize("path,kind", [("/polish.css", "text/css"), ("/polish.js", "javascript")])
def test_the_shared_finish_files_are_served(base, path, kind):
    with urllib.request.urlopen(base + path) as r:
        assert r.status == 200 and kind in r.headers.get("Content-Type", "")
        assert len(r.read()) > 200


def test_api_routes_need_this_launchs_key(base):
    code, out = call(base, "/api/ps/filters", headers={})
    assert code == 403 and "key" in out["error"]
    code, _ = call(base, "/api/ps/filters", headers={app.TOKEN_HEADER: "wrong"})
    assert code == 403
    code, _ = call(base, "/api/ps/status", headers={})                    # "is an engine here?" stays open
    assert code == 200
    code, _ = call(base, "/api/ps/settings", {"apply_fixes": False}, headers={"X-Requested-With": "marketlab", "Content-Type": "application/json"})
    assert code == 403


def test_market_lab_pages_get_the_key_as_a_strict_cookie(base):
    import http.client
    port = int(base.rsplit(":", 1)[1])
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    c.request("GET", "/smart.html")
    r = c.getresponse()
    r.read()
    cookie = r.getheader("Set-Cookie")
    assert cookie and "HttpOnly" in cookie and "SameSite=Strict" in cookie and app.TOKEN in cookie
    c.request("GET", "/api/ps/filters", headers={"Cookie": cookie.split(";")[0]})
    r = c.getresponse()
    assert r.status == 200 and json.loads(r.read())["filters"]
    c.request("GET", "/api/ps/filters", headers={"Cookie": cookie.split(";")[0], "Host": "evil.example"})
    r = c.getresponse()
    assert r.status == 403
    r.read()
    c.close()
