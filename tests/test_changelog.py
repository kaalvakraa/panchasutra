"""The log of your own scripts, and its opt-in backup to your private GitHub repository. No network: GitHub is faked."""
import base64
import json

import pytest

from lab import secure
from ps import changelog as CL
from ps import pinestore as STORE
from ps import pine as P


class GitHub:
    def __init__(self, private=True, push=True):
        self.private, self.can_push, self.files, self.commits, self.fail = private, push, {}, [], False

    def __call__(self, method, path, token, body=None):
        assert token == "test-token"
        if self.fail:
            raise ValueError("GitHub cannot be reached right now.")
        if "/contents/" not in path:
            return {"private": self.private, "permissions": {"push": self.can_push}}
        f = path.split("/contents/")[1]
        if method == "GET":
            return {"sha": "s"} if f in self.files else {}
        assert ("sha" in body) == (f in self.files)
        self.commits.append(body["message"])
        if method == "DELETE":
            del self.files[f]
        else:
            self.files[f] = base64.b64decode(body["content"]).decode()
        return {}


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.setattr(CL, "LOG", tmp_path / "log.jsonl")
    monkeypatch.setattr(CL, "CONF", tmp_path / "conf.json")
    monkeypatch.setattr(STORE, "FILE", tmp_path / "pine.json")
    monkeypatch.setitem(secure.PROTECT, "on", lambda: True)
    monkeypatch.setitem(secure.PROTECT, "fn", lambda b: b[::-1])
    monkeypatch.setitem(secure.PROTECT, "unfn", lambda b: b[::-1])
    monkeypatch.setattr(CL.threading, "Thread", lambda target, daemon=True: type("T", (), {"start": lambda self: None})())
    return tmp_path


def on(gh, **kw):
    return CL.set_up({"repo": "https://github.com/someone/my-strategies.git", "token": "test-token", **kw}, call=gh)


def test_every_version_is_logged_once(box):
    sid = STORE.post("/api/ps/pine/save", {"name": "Cross", "code": P.EXAMPLE})["id"]
    STORE.post("/api/ps/pine/save", {"id": sid, "name": "Cross", "code": P.EXAMPLE})                    # no change
    STORE.post("/api/ps/pine/save", {"id": sid, "name": "Cross", "code": P.EXAMPLE + "\n// v2"})
    STORE.post("/api/ps/pine/delete", {"id": sid})
    es = CL.entries()
    assert [(e["action"], e["version"]) for e in es] == [("added", 1), ("changed", 2), ("deleted", 2)]
    assert es[0]["content"] == P.EXAMPLE and CL.view()["changes"][0]["action"] == "deleted" and "content" not in CL.view()["changes"][0]


def test_the_backup_is_off_until_you_switch_it_on(box):
    CL.note("strategy", "saved", 1, "A", "x")
    gh = GitHub()
    assert CL.push(gh) == 0 and gh.commits == [] and CL.view()["on"] is False


def test_a_public_repository_is_refused(box):
    with pytest.raises(ValueError, match="public"):
        on(GitHub(private=False))
    with pytest.raises(ValueError, match="write"):
        on(GitHub(push=False))
    with pytest.raises(ValueError, match="your-name/repository-name"):
        CL.set_up({"repo": "nonsense", "token": "t"}, call=GitHub())
    assert not CL.CONF.exists()


def test_changes_are_committed_in_order_renamed_and_deleted(box):
    gh = GitHub()
    v = on(gh)
    assert v["on"] and v["repo"] == "someone/my-strategies" and "test-token" not in CL.CONF.read_text() + json.dumps(v)
    CL.note("strategy", "saved", 1, "My setup", "one")
    CL.note("strategy", "saved", 1, "My setup", "two")
    assert CL.push(gh) == 2 and gh.files["strategies/my-setup-1.pine"] == "two"
    CL.note("strategy", "saved", 1, "Better name", "two")
    CL.push(gh)
    assert "strategies/my-setup-1.pine" not in gh.files and gh.files["strategies/better-name-1.pine"] == "two"
    CL.note("strategy", "deleted", 1, "Better name", "two")
    CL.push(gh)
    assert set(gh.files) == {"CHANGELOG.md"} and "Strategy deleted" in gh.files["CHANGELOG.md"]
    n = len(gh.commits)
    CL.push(gh)
    assert len(gh.commits) == n                                    # nothing new, nothing sent


def test_what_fails_waits_and_a_repository_made_public_stops_it(box):
    gh = GitHub()
    on(gh)
    CL.note("indicator", "saved", 3, "I", "x")
    gh.fail = True
    assert CL.push(gh) == 0 and CL.view()["waiting"] == 1 and "cannot be reached" in CL.STATE["error"]
    gh.fail, gh.private = False, False
    assert CL.push(gh) == 0 and "public now" in CL.STATE["error"]
    gh.private = True
    assert CL.push(gh) == 1 and CL.view()["waiting"] == 0 and CL.STATE["error"] is None


def test_switching_off_and_forgetting(box):
    gh = GitHub()
    on(gh)
    assert CL.set_up({"on": False})["on"] is False and CL.view()["has_token"]
    assert CL.set_up({"on": True}, call=gh)["on"]                  # the saved token is used again
    CL.set_up({"forget": True})
    assert not CL.CONF.exists()


def test_without_encryption_no_token_is_kept(box, monkeypatch):
    monkeypatch.setitem(secure.PROTECT, "on", lambda: False)
    with pytest.raises(ValueError, match="Windows"):
        on(GitHub())
    assert not CL.CONF.exists()
