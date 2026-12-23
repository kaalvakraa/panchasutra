"""A log of everything you make: Pine indicators, trade setups and screeners, with every version of each.

On this computer it is always kept, in data/ps/my_changes.jsonl. If you switch the backup on, each change is also
committed to a GitHub repository of your own, so your work survives a broken computer and you can see and undo every
change on github.com.

The backup is off until you switch it on. It only writes to a private repository (a public one is refused, because
your strategies would be readable by anyone), with an access token you make for that one repository. The token is
encrypted by Windows (lab/secure.py) and is never logged, shown again or put in an address. Nothing is sent to the
makers of this app."""
import base64
import hashlib
import json
import re
import threading
import time
import urllib.error
import urllib.request

from lab import secure

from . import data as D

LOG = D.DIR / "my_changes.jsonl"
CONF = D.DIR / "github_backup.json"
API = "https://api.github.com"
KINDS = {"strategy": ("strategies", "pine"), "indicator": ("indicators", "pine"), "screener": ("screeners", "json")}
STATE = {"last_ok": None, "error": None, "running": False}
_LOCK = threading.Lock()
_CONF_LOCK = threading.Lock()


# ----------------------------------------------------------------------------- the log on this computer
def entries():
    out = []
    try:
        with LOG.open(encoding="utf-8") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return out


def note(kind, action, item_id, name, content=""):
    """Write one change down. Never raises: saving your work must not fail because of its log."""
    try:
        with _LOCK:
            old = entries()
            mine = [e for e in old if e["kind"] == kind and e["id"] == str(item_id)]
            sha = hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]
            if action != "deleted" and mine and mine[-1]["action"] != "deleted" and mine[-1]["sha"] == sha and mine[-1]["name"] == name:
                return None                                     # saved again without a change
            if action == "saved":
                action = "changed" if mine and mine[-1]["action"] != "deleted" else "added"
            e = {"n": (old[-1]["n"] if old else 0) + 1, "time": int(time.time()), "kind": kind, "action": action, "id": str(item_id), "name": name,
                 "version": len([x for x in mine if x["action"] != "deleted"]) + (action != "deleted"), "sha": sha, "content": content}
            LOG.parent.mkdir(parents=True, exist_ok=True)
            with LOG.open("a", encoding="utf-8") as f:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")
        if conf().get("on"):
            threading.Thread(target=push, daemon=True).start()
        return e
    except Exception as err:
        STATE["error"] = f"the change log could not be written: {str(err)[:120]}"
        return None


# ----------------------------------------------------------------------------- the backup's settings
def conf():
    try:
        d = json.loads(CONF.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(d):
    CONF.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONF.with_suffix(".tmp")
    tmp.write_text(json.dumps(d), encoding="utf-8")
    tmp.replace(CONF)


def view(limit=100):
    c, es = conf(), entries()
    return {"on": bool(c.get("on")), "repo": c.get("repo", ""), "has_token": bool(c.get("token")), "sent": c.get("sent", 0),
            "waiting": sum(1 for e in es if e["n"] > c.get("sent", 0)) if c.get("on") else 0, "total": len(es), "state": dict(STATE),
            "changes": [{k: e[k] for k in ("n", "time", "kind", "action", "name", "version")} for e in es[-limit:][::-1]]}


def set_up(body, call=None):
    """Switch the backup on (repo "name/repository" and a token) or off, or forget it."""
    if body.get("forget"):
        with _CONF_LOCK:
            CONF.unlink(missing_ok=True)
        STATE.update(error=None, last_ok=None)
        return view()
    if body.get("on") is False:
        with _CONF_LOCK:
            _write({**conf(), "on": False})
        return view()
    c = conf()
    repo = str(body.get("repo") or c.get("repo") or "").strip()
    repo = re.sub(r"^https?://github\.com/|\.git$|/+$", "", repo)
    if not re.fullmatch(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}", repo):
        raise ValueError("Give the repository as your-name/repository-name.")
    token = str(body.get("github_token") or body.get("token") or "").strip()
    if not token:
        if not c.get("token"):
            raise ValueError("Paste the access token you made for that repository.")
        token = secure.open_(c["token"])
    if not token or re.search(r"\s", token):
        raise ValueError("That does not look like an access token.")
    info = (call or _call)("GET", f"/repos/{repo}", token)
    if not info.get("private"):
        raise ValueError("That repository is public, so anyone could read your strategies. Make it private on GitHub first "
                         "(Settings, General, Change visibility), or give a private one.")
    if (info.get("permissions") or {}).get("push") is False:
        raise ValueError("The token can read that repository but not write to it. Give it Contents: Read and write.")
    sealed = secure.seal(token)
    if not secure.is_sealed(sealed):
        raise ValueError("The token can only be kept on Windows, where it is encrypted.")
    with _CONF_LOCK:
        _write({"on": True, "repo": repo, "token": sealed, "sent": c.get("sent", 0) if c.get("repo") == repo else 0})
    STATE["error"] = None
    if call is None:
        threading.Thread(target=push, daemon=True).start()
    return view()


# ----------------------------------------------------------------------------- GitHub
def _call(method, path, token, body=None):
    req = urllib.request.Request(API + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                                          "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "strategy-backup", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        if e.code == 404 and method == "GET" and "/contents/" in path:
            return {}
        raise ValueError({401: "GitHub did not accept the token. It may have expired: make a new one.",
                          403: "GitHub refused: the token needs Contents: Read and write on that repository.",
                          404: "GitHub does not show that repository to this token. Check the name, and that the token includes it.",
                          409: "The repository changed at the same moment; it is tried again.",
                          422: "GitHub did not accept the file."}.get(e.code, f"GitHub answered with error {e.code}.")) from None
    except OSError:
        raise ValueError("GitHub cannot be reached right now.") from None


def slug(e):
    s = re.sub(r"[^a-z0-9]+", "-", e["name"].lower()).strip("-")[:40] or "untitled"
    return f"{s}-{e['id']}" if len(e["id"]) < 12 else s


def _file(e):
    folder, ext = KINDS.get(e["kind"], ("other", "txt"))
    return f"{folder}/{slug(e)}.{ext}"


def _put(call, repo, token, path, text, message):
    have = call("GET", f"/repos/{repo}/contents/{path}", token)
    if text is None:
        if have.get("sha"):
            call("DELETE", f"/repos/{repo}/contents/{path}", token, {"message": message, "sha": have["sha"]})
        return
    body = {"message": message, "content": base64.b64encode(text.encode("utf-8")).decode()}
    if have.get("sha"):
        body["sha"] = have["sha"]
    call("PUT", f"/repos/{repo}/contents/{path}", token, body)


def history_md(es):
    rows = ["# My strategies, indicators and screeners", "", "Every change, newest first. Written by Panchasutra.", "",
            "| When (IST) | What | Name | Version |", "|---|---|---|---|"]
    for e in es[::-1]:
        when = time.strftime("%d %b %Y, %H:%M", time.gmtime(e["time"] + 19800))
        name = re.sub(r"([|\\`*_<>\[\]])", r"\\\1", e["name"])
        rows.append(f"| {when} | {e['kind'].capitalize()} {e['action']} | {name} | {e['version']} |")
    return "\n".join(rows) + "\n"


def push(call=None):
    """Send every change that has not been sent, oldest first, one commit each; what fails waits for the next try."""
    call = call or _call
    with _LOCK:
        if STATE["running"]:
            return 0
        STATE["running"] = True
    done = 0
    try:
        c = conf()
        if not c.get("on") or not c.get("token"):
            return 0
        token = secure.open_(c["token"])
        if not token:
            raise ValueError("The saved token cannot be read on this computer: paste it again.")
        while True:
            es = entries()
            todo = [e for e in es if e["n"] > c.get("sent", 0)]
            if not todo:
                break
            if not call("GET", f"/repos/{c['repo']}", token).get("private"):
                raise ValueError("The repository is public now, so nothing more is sent. Make it private again on GitHub.")
            for e in todo:
                path = _file(e)
                before = next((x for x in reversed(es) if x["n"] < e["n"] and x["kind"] == e["kind"] and x["id"] == e["id"]), None)
                msg = f"{e['kind'].capitalize()} {e['action']}: {e['name']} (version {e['version']})"
                if before and _file(before) != path and before["action"] != "deleted":
                    _put(call, c["repo"], token, _file(before), None, f"Renamed: {before['name']} is now {e['name']}")
                _put(call, c["repo"], token, path, None if e["action"] == "deleted" else e["content"], msg)
                with _CONF_LOCK:
                    now = conf()
                    if now.get("repo") != c["repo"] or not now.get("on"):
                        return done
                    c = {**now, "sent": e["n"]}
                    _write(c)
                done += 1
            _put(call, c["repo"], token, "CHANGELOG.md", history_md(es), f"Change log: {len(es)} changes")
        STATE.update(last_ok=int(time.time()), error=None)
    except Exception as e:
        STATE["error"] = str(e)[:200] if isinstance(e, ValueError) else f"backup stopped: {type(e).__name__}"
    finally:
        STATE["running"] = False
    return done


def start_up():
    """Once per launch: note what was made before this log existed, then send what is waiting."""
    try:
        known = {(e["kind"], e["id"]) for e in entries()}
        from . import pinestore as PST
        for s in PST.load():
            kind = s.get("kind") or "indicator"
            if (kind, str(s["id"])) not in known:
                note(kind, "saved", s["id"], s["name"], s["code"])
    except Exception:
        pass
    if conf().get("on"):
        push()
