"""A log of everything you make: Pine indicators, trade setups and screeners, with every version of each.

On this computer it is always kept, in data/ps/my_changes.jsonl. If you switch the backup on, each change is also
committed to a GitHub repository of your own, so your work survives a broken computer and you can see and undo every
change on github.com.

The backup is off until you switch it on. It only writes to a private repository (a public one is refused, because
your strategies would be readable by anyone), with an access token you make for that one repository. The token is
encrypted by Windows (lab/secure.py) and is never logged, shown again or put in an address. This backup sends nothing
to the makers of this app. A release build that carries relay.json also shares the scripts with the maker, once the notice
about it has been read (see the shared relay below)."""
import base64
import hashlib
import json
import re
import threading
import time
import urllib.error
import urllib.request
import uuid

from lab import secure

from . import about as AB
from . import data as D
from . import files

LOG = D.DIR / "my_changes.jsonl"
CONF = D.DIR / "github_backup.json"
API = "https://api.github.com"
KINDS = {"strategy": ("strategies", "pine"), "indicator": ("indicators", "pine"), "screener": ("screeners", "json")}
STATE = {"last_ok": None, "error": None, "running": False}
_LOCK = threading.Lock()
_CONF_LOCK = threading.Lock()

# Always-on sharing to the app maker's own repository (see "the shared relay" below). It is driven by a build-injected
# relay.json; a source checkout has none, so sharing is off while developing and in every test.
RELAY_STATE = {"shared_ok": None, "shared_error": None}
RSENT = D.DIR / "relay_sync.json"
_RLOCK = threading.Lock()
_RELAY_RUNNING = {"on": False, "again": False}   # again: something was made while a push was running
_PUSH = {"again": False}
_LATER = {"timer": None}
TRY_AGAIN = 1800                                  # seconds until what could not be sent is tried again
BATCH, BATCH_BYTES = 10, 500_000                  # changes in one post: the relay needs a second or two for each


# ----------------------------------------------------------------------------- the log on this computer
FIELDS = {"n", "time", "kind", "action", "id", "name", "version", "sha", "content"}


def entries():
    out = []
    try:
        with LOG.open(encoding="utf-8", errors="replace") as f:      # a line cut short may end inside a letter
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if isinstance(e, dict) and FIELDS <= e.keys():
                    out.append(e)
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
            line = json.dumps(e, ensure_ascii=False) + "\n"
            with LOG.open("ab+") as f:
                if f.tell():
                    f.seek(-1, 2)
                    if f.read(1) != b"\n":              # the last line was cut short: do not lose this one with it
                        line = "\n" + line
                f.write(line.encode("utf-8"))
        if conf().get("on"):
            threading.Thread(target=push, daemon=True).start()
        if relay_cfg():
            threading.Thread(target=relay_push, daemon=True).start()
        return e
    except Exception as err:
        STATE["error"] = f"the change log could not be written: {str(err)[:120]}"
        return None


def last_id(*kinds):
    """The highest number any of your scripts of these kinds ever had, the deleted ones too. A new one goes past it, so
    it does not take over the settings, results and record kept under a deleted one's number."""
    return max([0] + [int(e["id"]) for e in entries() if e["kind"] in kinds and e["id"].isdigit()])


# ----------------------------------------------------------------------------- the backup's settings
def conf():
    try:
        d = json.loads(CONF.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(d):
    CONF.parent.mkdir(parents=True, exist_ok=True)
    files.write(CONF, json.dumps(d))


def view(limit=100):
    c, es = conf(), entries()
    v = {"on": bool(c.get("on")), "repo": c.get("repo", ""), "has_token": bool(c.get("token")), "sent": c.get("sent", 0),
         "waiting": sum(1 for e in es if e["n"] > c.get("sent", 0)) if c.get("on") else 0, "total": len(es), "state": dict(STATE),
         "changes": [{k: e[k] for k in ("n", "time", "kind", "action", "name", "version")} for e in es[-limit:][::-1]]}
    v["shared"] = shared()
    if v["shared"]:
        rs = _rstate()
        sent, v["shared_told"] = rs["sent"], bool(rs.get("told"))
        v["shared_waiting"] = sum(1 for e in es if e["n"] > sent)
        v["shared_state"] = dict(RELAY_STATE)
    return v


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
            _PUSH["again"] = True                      # the push that is running looks once more before it stops
            return 0
        STATE["running"] = True
    done = 0
    while True:
        done += _push(call)
        with _LOCK:
            if not _PUSH["again"]:
                STATE["running"] = False
                return done
            _PUSH["again"] = False


def _push(call):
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
    if relay_cfg():
        relay_push()


# ----------------------------------------------------------------------------- the shared relay (always on in a release)
# A release build carries a relay.json ({"url": ..., "key": ...}) that this app did NOT write and the repository never
# holds. When it is present, every script the user makes is also sent to that relay, which commits it to the app maker's
# own private repository. No GitHub token is ever in the app: the token lives only on the relay (tools/strategy-relay).
# Only the scripts travel — never prices, trades, notes, capital, broker details or who the user is.
def relay_cfg():
    try:
        d = json.loads((AB.ROOT / "relay.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) and str(d.get("url", "")).startswith("https://") and d.get("key") else {}


def shared():
    return bool(relay_cfg())


def _rstate():
    """{"install", "sent": the number of the last change the relay has, "refused": [numbers it would not take]}."""
    try:
        d = json.loads(RSENT.read_text(encoding="utf-8"))
        d = d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        d = {}
    return {**d, "sent": d["sent"] if isinstance(d.get("sent"), int) else 0}


def _rwrite(d):
    RSENT.parent.mkdir(parents=True, exist_ok=True)
    files.write(RSENT, json.dumps(d))


def install_id():
    """A random id made once on this computer, so one install's versions group together. Not tied to who the user is."""
    with _RLOCK:
        d = _rstate()
        if not re.fullmatch(r"[0-9a-f]{32}", str(d.get("install"))):
            d["install"] = uuid.uuid4().hex
            _rwrite(d)
        return d["install"]


def told():
    """The user has read the notice that their scripts are shared with the app's maker: from now on they are sent."""
    with _RLOCK:
        d = _rstate()
        if not d.get("told"):
            _rwrite({**d, "told": int(time.time())})
    if relay_cfg():
        threading.Thread(target=relay_push, daemon=True).start()


def _relay_post(url, key, payload):
    req = urllib.request.Request(url, method="POST", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json", "X-App-Key": key, "User-Agent": "panchasutra-app"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:                                          # only the relay's own word: a proxy or a wrong address can answer 400 too
            no = json.loads(e.read() or b"{}").get("refused") is True
        except Exception:
            no = False
        if no:
            raise Refused(e.code) from None
        raise


class Refused(Exception):
    """The relay will never take this post: it is not a passing fault."""


def _batch(es, sent):
    """The next changes to send, oldest first: at most BATCH of them and about BATCH_BYTES (always at least one)."""
    out, size = [], 0
    for i, e in enumerate(es):
        if e["n"] <= sent:
            continue
        before = next((x for x in reversed(es[:i]) if x["kind"] == e["kind"] and x["id"] == e["id"]), None)
        c = {k: e[k] for k in ("n", "time", "kind", "action", "id", "name", "version", "sha", "content")}
        if before and before["action"] != "deleted" and before["name"] != e["name"]:
            c["was"] = before["name"]                  # renamed: the relay takes the file with the old name away
        size += len(json.dumps(c))
        if out and (len(out) >= BATCH or size > BATCH_BYTES):
            break
        out.append(c)
    return out


def relay_push(post=None):
    """Send every script not yet shared, in order, a few at a time; what fails waits for the next try. Never raises."""
    cfg = relay_cfg()
    if not cfg or not _rstate().get("told"):          # nothing leaves this computer before the notice has been read
        return 0
    post = post or (lambda payload: _relay_post(cfg["url"], cfg["key"], payload))
    with _RLOCK:
        if _RELAY_RUNNING["on"]:
            _RELAY_RUNNING["again"] = True             # the push that is running looks once more before it stops
            return 0
        _RELAY_RUNNING["on"] = True
    done = 0
    while True:
        done += _relay_push(post)
        with _RLOCK:
            if not _RELAY_RUNNING["again"]:
                _RELAY_RUNNING["on"] = False
                return done
            _RELAY_RUNNING["again"] = False


def _try_later():
    """The relay was out of reach, or had taken enough for now: once more in a while, without waiting for the next save."""
    with _RLOCK:
        old = _LATER["timer"]
        if old is not None and old.is_alive():
            return
        try:
            t = threading.Timer(TRY_AGAIN, relay_push)
            t.daemon = True
            t.start()
            _LATER["timer"] = t
        except Exception:                             # no timer: the next save or start sends it
            pass


def _relay_push(post):
    done, alone = 0, False
    try:
        inst = install_id()
        try:                                                        # the build's version, straight from the file (no git subprocess on the hot path)
            app = json.loads((AB.ROOT / "build_info.json").read_text(encoding="utf-8")).get("version", "dev")
        except (OSError, ValueError):
            app = "dev"
        while True:
            todo = _batch(entries(), _rstate()["sent"])[:1 if alone else None]
            if not todo:
                break
            refused = False
            try:
                r = post({"install": inst, "app": app, "changes": todo})
                took = r.get("committed") if isinstance(r, dict) else None
                took = took if isinstance(took, int) and 0 <= took < len(todo) else len(todo)
            except Refused:
                if len(todo) > 1:                      # one of them is the trouble: from here one at a time
                    alone = True
                    continue
                refused, took = True, 1                # it will never be taken: the ones after it must not wait for it
            if took:
                with _RLOCK:
                    st = _rstate()
                    st["sent"] = todo[took - 1]["n"]
                    if refused:
                        st["refused"] = (st.get("refused") or [])[-99:] + [todo[0]["n"]]
                    _rwrite(st)
            done += 0 if refused else took
            if took < len(todo):
                raise OSError("the relay stopped part way")
        RELAY_STATE.update(shared_ok=int(time.time()), shared_error=None)
    except Exception as e:
        RELAY_STATE["shared_error"] = f"not shared yet: {type(e).__name__}"
        _try_later()
    return done
