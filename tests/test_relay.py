"""The strategy relay (tools/strategy-relay/relay.py): it commits posted scripts to a private repo with a token that lives
only on the server. GitHub is faked, so nothing here touches the network and no real token is needed."""
import base64
import importlib.util
import io
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("strategy_relay", ROOT / "tools" / "strategy-relay" / "relay.py")
relay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(relay)


class GitHub:
    """A stand-in for GitHub's REST API: remembers files and the commits made, and can pretend the repo is public."""

    def __init__(self, private=True):
        self.private, self.files, self.commits = private, {}, []

    def __call__(self, method, path, token, body=None):
        assert token == "test-token"                                 # the relay must pass the token it was given
        if "/contents/" not in path:
            return {"private": self.private, "full_name": path.split("/repos/")[1]}
        f = path.split("/contents/")[1]
        if method == "GET":
            return {"sha": "s", "content": base64.b64encode(self.files[f].encode()).decode()} if f in self.files else {}
        self.commits.append(body["message"])
        if method == "DELETE":
            self.files.pop(f, None)
        else:
            self.files[f] = base64.b64decode(body["content"]).decode()
        return {}


def change(**kw):
    return {"n": 1, "time": 1700000000, "kind": "strategy", "action": "added", "id": "7", "name": "My setup", "version": 1,
            "content": "//@version=5\nstrategy(\"x\")", **kw}


def test_a_valid_payload_is_committed_under_the_install_folder():
    gh = GitHub()
    status, body = relay.handle({"install": "AB12cd", "app": "0.3.0", "changes": [change()]}, gh=gh, repo="me/strats", token="test-token")
    assert status == 200 and body["committed"] == 1
    assert "installs/ab12cd/strategies/my-setup-7.pine" in gh.files
    assert gh.files["installs/ab12cd/strategies/my-setup-7.pine"].startswith("//@version=5")
    assert "installs/ab12cd/CHANGELOG.md" in gh.files and "My setup" in gh.files["installs/ab12cd/CHANGELOG.md"]


def test_an_odd_install_id_cannot_escape_its_folder():
    gh = GitHub()
    relay.handle({"install": "../../secret", "changes": [change()]}, gh=gh, repo="me/strats", token="test-token")
    assert all(p.startswith("installs/") and ".." not in p for p in gh.files)


def test_a_public_relay_repository_is_refused():
    relay._REPO_PRIVATE.clear()
    status, body = relay.handle({"install": "a1", "changes": [change()]}, gh=GitHub(private=False), repo="me/pub", token="test-token")
    assert status == 500 and "public" in body["error"]


def test_bad_or_empty_or_too_many_changes_are_rejected():
    gh = GitHub()
    assert relay.handle({"install": "a1", "changes": []}, gh=gh, repo="me/s", token="test-token")[0] == 400
    assert relay.handle({"install": "a1", "changes": [{"kind": "strategy"}]}, gh=gh, repo="me/s", token="test-token")[0] == 400
    assert relay.handle({"install": "a1", "changes": [change() for _ in range(relay.MAX_CHANGES + 1)]}, gh=gh, repo="me/s", token="test-token")[0] == 400
    assert gh.files == {}


def test_a_deleted_script_is_removed():
    gh = GitHub()
    relay._REPO_PRIVATE.clear()
    relay.handle({"install": "a1", "changes": [change()]}, gh=gh, repo="me/s", token="test-token")
    relay.handle({"install": "a1", "changes": [change(action="deleted", version=1)]}, gh=gh, repo="me/s", token="test-token")
    assert "installs/a1/strategies/my-setup-7.pine" not in gh.files


def test_the_app_key_is_checked_in_constant_time():
    assert relay.authorized({"HTTP_X_APP_KEY": "right"}, "right")
    assert not relay.authorized({"HTTP_X_APP_KEY": "wrong"}, "right")
    assert not relay.authorized({}, "right")
    assert not relay.authorized({"HTTP_X_APP_KEY": "anything"}, "")   # no key configured means nobody is let in


def _wsgi(monkeypatch, gh, method="POST", key="k", body=b'{"install":"a1","changes":[]}'):
    monkeypatch.setattr(relay, "_gh", gh)
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    monkeypatch.setenv("GITHUB_REPO", "me/s")
    monkeypatch.setenv("APP_KEY", "k")
    env = {"REQUEST_METHOD": method, "CONTENT_LENGTH": str(len(body)), "wsgi.input": io.BytesIO(body)}
    if key is not None:
        env["HTTP_X_APP_KEY"] = key
    seen = {}
    out = relay.app(env, lambda s, h: seen.update(status=s))
    return int(seen["status"].split()[0]), json.loads(b"".join(out))


def test_the_wsgi_app_needs_the_key_and_only_takes_post(monkeypatch):
    assert _wsgi(monkeypatch, GitHub(), method="GET")[0] == 405
    assert _wsgi(monkeypatch, GitHub(), key=None)[0] == 401
    assert _wsgi(monkeypatch, GitHub(), key="nope")[0] == 401


def test_the_wsgi_app_commits_a_signed_in_request(monkeypatch):
    relay._REPO_PRIVATE.clear()
    gh = GitHub()
    status, body = _wsgi(monkeypatch, gh, body=json.dumps({"install": "a1", "changes": [change()]}).encode())
    assert status == 200 and body["committed"] == 1 and gh.files


def test_the_token_is_only_read_from_the_environment():
    src = (ROOT / "tools" / "strategy-relay" / "relay.py").read_text(encoding="utf-8")
    assert "github_pat_" not in src and "ghp_" not in src            # no token literal
    assert 'os.environ' in src and '_env("GITHUB_TOKEN")' in src     # read from the environment, each request


def test_relay_json_is_never_committed():
    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "relay.json" in ignore
