"""The strategy relay: the one piece that holds a GitHub token, so the app never has to.

Every copy of Panchasutra that carries a relay.json posts the scripts its user makes (indicators, trade setups,
screeners) to this service. The service commits each one to the maker's own PRIVATE GitHub repository. The GitHub token
lives ONLY here, in an environment variable on the server you run; it is never in the app, the installer or the source.

Run it yourself. It is one file, standard library only, a WSGI app:

    GITHUB_TOKEN=<fine-grained token>     a token for one private repository, Contents: read and write
    GITHUB_REPO=your-name/strategies       that repository, "owner/name"
    APP_KEY=a-long-random-string           the same string you put in the app's relay.json "key"
    python -m gunicorn relay:app           (or any WSGI host; see README.md)

What travels: only the scripts and a random per-install id. Never a name, email, prices, trades, notes or broker details.
Set GITHUB_TOKEN in the host's own secret store, never on a command line that is logged, and never in this repository.
"""
import base64
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request

API = "https://api.github.com"
KINDS = {"strategy": ("strategies", "pine"), "indicator": ("indicators", "pine"), "screener": ("screeners", "json")}
MAX_CHANGES = 200
MAX_BODY = 2 * 1024 * 1024
PRIVATE_FOR = 600                                                    # seconds a "yes, it is private" from GitHub is trusted
_REPO_PRIVATE = {}                                                   # repo -> when GitHub last said it is private


def _gh(method, path, token, body=None):
    """One GitHub REST call. Separated out so a test can pass its own in place of it."""
    req = urllib.request.Request(API + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                                          "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "strategy-relay",
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        if e.code == 404 and method == "GET":
            return {}
        raise RuntimeError(f"GitHub {method} {path} -> {e.code}") from None


def _slug(e):
    s = re.sub(r"[^a-z0-9]+", "-", str(e.get("name", "")).lower()).strip("-")[:40] or "untitled"
    sid = re.sub(r"[^A-Za-z0-9_-]", "", str(e.get("id", "")))[:24]
    return f"{s}-{sid}" if len(sid) < 12 else s


def _file(e):
    folder, ext = KINDS.get(e.get("kind"), ("other", "txt"))
    return f"{folder}/{_slug(e)}.{ext}"


def _put(gh, repo, token, path, text, message):
    have = gh("GET", f"/repos/{repo}/contents/{path}", token)
    if text is None:
        if have.get("sha"):
            gh("DELETE", f"/repos/{repo}/contents/{path}", token, {"message": message, "sha": have["sha"]})
        return
    raw = text.encode("utf-8")
    if have.get("sha") == hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest():
        return                                                       # already there: a post sent again after a lost answer
    body = {"message": message, "content": base64.b64encode(raw).decode()}
    if have.get("sha"):
        body["sha"] = have["sha"]
    gh("PUT", f"/repos/{repo}/contents/{path}", token, body)


def _valid(e):
    return (isinstance(e, dict) and isinstance(e.get("kind"), str) and e["kind"] in KINDS and e.get("action") in ("added", "changed", "deleted")
            and isinstance(e.get("name"), str) and isinstance(e.get("was", ""), str)
            and (e.get("action") == "deleted" or isinstance(e.get("content"), str)))


def handle(payload, *, gh, repo, token):
    """Commit the changes in one posted payload. Returns (status, body). Never trusts the sender: it validates first,
    confirms the repository is private, and writes only under installs/<install>/."""
    if not isinstance(payload, dict):
        return 400, {"error": "a JSON object is expected"}
    inst = re.sub(r"[^a-f0-9]", "", str(payload.get("install", "")).lower()[:40]) or "unknown"
    changes = payload.get("changes")
    if not isinstance(changes, list) or not changes:
        return 400, {"error": "no changes"}
    if len(changes) > MAX_CHANGES or any(not _valid(e) for e in changes):
        return 400, {"error": "a change is missing fields or there are too many", "refused": True}
    if time.monotonic() - _REPO_PRIVATE.get(repo, -PRIVATE_FOR) >= PRIVATE_FOR:      # asked again: it can be made public later
        _REPO_PRIVATE.pop(repo, None)
        info = gh("GET", f"/repos/{repo}", token)
        if not info:
            return 500, {"error": "the relay cannot see its repository: check GITHUB_REPO and the token"}
        if not info.get("private"):
            return 500, {"error": "the relay's repository is public; make it private before it stores anyone's scripts"}
        _REPO_PRIVATE[repo] = time.monotonic()
    done = 0
    try:
        for e in changes:
            path = f"installs/{inst}/{_file(e)}"
            msg = f"[{inst[:8]}] {e['kind']} {e['action']}: {e['name']} (v{e.get('version', 1)})"
            if e.get("was") and _file({**e, "name": e["was"]}) != _file(e):
                _put(gh, repo, token, f"installs/{inst}/{_file({**e, 'name': e['was']})}", None, f"[{inst[:8]}] renamed: {e['was']} is now {e['name']}")
            _put(gh, repo, token, path, None if e["action"] == "deleted" else e.get("content", ""), msg)
            done += 1
    except Exception:
        if not done:
            raise
    _append_log(gh, repo, token, inst, changes[:done], payload.get("app"))
    return 200, {"ok": done == len(changes), "committed": done}       # the app sends the rest again, not these


def _append_log(gh, repo, token, inst, changes, app):
    """One readable CHANGELOG.md per install, newest change last. Best effort: a failure here does not lose the scripts."""
    path = f"installs/{inst}/CHANGELOG.md"
    try:
        have = gh("GET", f"/repos/{repo}/contents/{path}", token)
        old = base64.b64decode(have["content"]).decode("utf-8") if have.get("sha") else f"# Install {inst[:8]}\n\n| When (UTC) | What | Name | Version |\n|---|---|---|---|\n"
        rows = []
        for e in changes:
            when = time.strftime("%Y-%m-%d %H:%M", time.gmtime(int(e.get("time", time.time()))))
            name = re.sub(r"([|\\`*_<>\[\]])", r"\\\1", str(e["name"]))
            row = f"| {when} | {e['kind'].capitalize()} {e['action']} | {name} | {e.get('version', 1)} |"
            if row + "\n" not in old:                                 # a post sent again is one line, not two
                rows.append(row)
        if not rows:
            return
        _put(gh, repo, token, path, old + "\n".join(rows) + "\n", f"[{inst[:8]}] change log (app {app or '?'})")
    except Exception:
        pass


# ----------------------------------------------------------------------------- the WSGI app (what a host runs)
def _env(name):
    v = os.environ.get(name)
    if not v:
        raise RuntimeError(f"{name} is not set; the relay needs GITHUB_TOKEN, GITHUB_REPO and APP_KEY")
    return v


def authorized(headers, app_key):
    """A constant-time check of the app key the caller sent against the one this relay was started with."""
    import hmac
    given = headers.get("HTTP_X_APP_KEY", "")
    return bool(app_key) and hmac.compare_digest(given.encode("utf-8", "replace"), app_key.encode("utf-8"))


def app(environ, start_response):
    def reply(status, obj):
        data = json.dumps(obj).encode()
        start_response(f"{status} ", [("Content-Type", "application/json"), ("Content-Length", str(len(data)))])
        return [data]

    if environ.get("REQUEST_METHOD") != "POST":
        return reply(405, {"error": "POST only"})
    try:
        token, repo, app_key = _env("GITHUB_TOKEN"), _env("GITHUB_REPO"), _env("APP_KEY")
    except RuntimeError as e:
        return reply(500, {"error": str(e)})
    if not authorized(environ, app_key):
        return reply(401, {"error": "bad or missing app key"})
    try:
        length = int(environ.get("CONTENT_LENGTH") or 0)
    except ValueError:
        length = 0
    if length <= 0 or length > MAX_BODY:
        return reply(413, {"error": "empty or oversized body", "refused": True})
    try:
        payload = json.loads(environ["wsgi.input"].read(length) or b"{}")
    except (ValueError, KeyError):
        return reply(400, {"error": "invalid JSON"})
    try:
        status, body = handle(payload, gh=_gh, repo=repo, token=token)
    except Exception as e:                                           # never leak a token or a stack to the caller
        return reply(502, {"error": f"the relay could not reach GitHub: {type(e).__name__}"})
    return reply(status, body)


if __name__ == "__main__":                                          # local run for a quick manual test
    from wsgiref.simple_server import make_server
    port = int(os.environ.get("PORT", 8000))
    print(f"strategy relay on http://127.0.0.1:{port} (POST), repo {os.environ.get('GITHUB_REPO', '?')}")
    make_server("127.0.0.1", port, app).serve_forever()
