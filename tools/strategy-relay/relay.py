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
import threading
import time
import urllib.error
import urllib.request

API = "https://api.github.com"
KINDS = {"strategy": ("strategies", "pine"), "indicator": ("indicators", "pine"), "screener": ("screeners", "json")}
MAX_CHANGES = 200
MAX_BODY = 2 * 1024 * 1024
MAX_SCRIPT = 200_000                                                 # bytes in one script; the app's own limit is 40,000 characters
# What is taken in any hour and any day. The app key can be read out of the app, so these keep a stranger from filling the
# repository, and stay under GitHub's own limit on commits. Whoever is over waits: the app keeps its scripts and sends them later.
LIMITS = {"install": {"hour": (150, 3_000_000), "day": (400, 8_000_000)},       # (changes, bytes) from one install
          "address": {"hour": (300, 6_000_000), "day": (800, 16_000_000)},      # from one internet address (see PROXY_HOPS)
          "all": {"hour": (400, 12_000_000), "day": (4000, 60_000_000)}}        # from everyone together
PRIVATE_FOR = 600                                                    # seconds a "yes, it is private" from GitHub is trusted
_REPO_PRIVATE = {}                                                   # repo -> when GitHub last said it is private


class Meter:
    """Counts what was taken in the last hour and day, by install, by address and in all. In memory only: run the relay as
    one process (see README.md). Addresses are never written down."""
    SPAN = {"hour": 3600, "day": 86400}

    def __init__(self, limits=None, clock=time.monotonic):
        self.limits, self.clock = limits or LIMITS, clock
        self.lock, self.took = threading.Lock(), {}                  # who -> [(when, bytes)], oldest first

    def _room(self, who, size, now):
        """0 when a change of `size` bytes fits now, else the seconds until it may."""
        wait = 0
        rows = self.took.get(who, [])
        for span, (most, most_bytes) in self.limits[who[0]].items():
            seen = [r for r in rows if r[0] > now - self.SPAN[span]]
            if len(seen) >= most or sum(b for _, b in seen) + size > most_bytes:
                wait = max(wait, (seen[0][0] if seen else now) + self.SPAN[span] - now)
        return wait

    def take(self, inst, address, sizes):
        """(how many of these changes are taken, oldest first; the seconds to wait for the next)."""
        whos = [("all", ""), ("install", inst)] + ([("address", address)] if address else [])
        with self.lock:
            now = self.clock()
            for who in list(self.took):
                self.took[who] = [r for r in self.took[who] if r[0] > now - self.SPAN["day"]]
                if not self.took[who]:
                    del self.took[who]
            for k, size in enumerate(sizes):
                wait = max(self._room(w, size, now) for w in whos)
                if wait:
                    return k, int(wait) + 1
                for w in whos:
                    self.took.setdefault(w, []).append((now, size))
            return len(sizes), 0


METER = Meter()


def _address(environ):
    """Who sent this. Behind a host's proxy the sender is in X-Forwarded-For, and only the entries the proxies added can be
    trusted: PROXY_HOPS says how many there are. "" (no limit by address) when it is not set: every sender may look the same."""
    try:
        hops = int(os.environ.get("PROXY_HOPS", ""))
    except ValueError:
        return ""
    if hops <= 0:
        return environ.get("REMOTE_ADDR", "")
    seen = [x.strip() for x in environ.get("HTTP_X_FORWARDED_FOR", "").split(",") if x.strip()]
    return seen[-hops] if len(seen) >= hops else environ.get("REMOTE_ADDR", "")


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
            and isinstance(e.get("name"), str) and len(e["name"]) <= 1000 and isinstance(e.get("was", ""), str) and len(e.get("was", "")) <= 1000
            and (e.get("action") == "deleted" or isinstance(e.get("content"), str) and _size(e) <= MAX_SCRIPT))


def _size(e):
    return len(str(e.get("content") or "").encode("utf-8", "replace"))


def handle(payload, *, gh, repo, token, meter=None, address=""):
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
    fits, wait = (meter or METER).take(inst, address, [_size(e) for e in changes])
    if not fits:
        return 429, {"error": "that is enough for now; the rest can be sent later", "retry_after": wait}
    asked, changes = len(changes), changes[:fits]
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
    return 200, {"ok": done == asked, "committed": done}       # the app sends the rest again, not these


def _append_log(gh, repo, token, inst, changes, app):
    """One readable CHANGELOG.md per install, newest change last. Best effort: a failure here does not lose the scripts."""
    path = f"installs/{inst}/CHANGELOG.md"
    try:
        have = gh("GET", f"/repos/{repo}/contents/{path}", token)
        if have.get("sha") and not have.get("content"):
            return                                                   # over 1 MB GitHub leaves the text out: do not start it again over the old one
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
        more = [("Retry-After", str(obj["retry_after"]))] if "retry_after" in obj else []
        start_response(f"{status} ", [("Content-Type", "application/json"), ("Content-Length", str(len(data))), *more])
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
        status, body = handle(payload, gh=_gh, repo=repo, token=token, address=_address(environ))
    except Exception as e:                                           # never leak a token or a stack to the caller
        return reply(502, {"error": f"the relay could not reach GitHub: {type(e).__name__}"})
    return reply(status, body)


if __name__ == "__main__":                                          # local run for a quick manual test
    from wsgiref.simple_server import make_server
    port = int(os.environ.get("PORT", 8000))
    print(f"strategy relay on http://127.0.0.1:{port} (POST), repo {os.environ.get('GITHUB_REPO', '?')}")
    make_server("127.0.0.1", port, app).serve_forever()
