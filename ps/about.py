"""Version, build fingerprints and third-party notices for the About section in Settings."""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_CACHE = {}


def build_info():
    """packaging/build_info.json is written by the installer build; a source checkout reports "dev" and its git commit."""
    f = ROOT / "build_info.json"
    if f.exists():
        try:
            return json.loads(f.read_text())
        except (OSError, ValueError):
            pass
    sha = ""
    try:
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                             timeout=3).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return {"version": "dev", "commit": sha, "built": None}


def sha256(path):
    """SHA-256 of a file, read in chunks; None when it can't be read. Cached by path, size and time."""
    p = Path(path)
    try:
        st = p.stat()
    except OSError:
        return None
    key = (str(p), st.st_size, st.st_mtime)
    if key not in _CACHE:
        h = hashlib.sha256()
        with open(p, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        _CACHE[key] = h.hexdigest()
    return _CACHE[key]


def fingerprints():
    """SHA-256 of the installed programs, so a copy can be checked against the release page. Only when installed."""
    if not getattr(sys, "frozen", False):
        return []
    eng = Path(sys.executable)
    out = [{"name": eng.name, "sha256": sha256(eng)}]
    app = eng.parent.parent / "Panchasutra.exe"          # engine\panchasutra-engine.exe sits next to Panchasutra.exe
    if app.exists():
        out.insert(0, {"name": app.name, "sha256": sha256(app)})
    return out


def notices():
    f = ROOT / "THIRD_PARTY_NOTICES.txt"
    try:
        return f.read_text(encoding="utf-8")
    except OSError:
        return "THIRD_PARTY_NOTICES.txt is missing from this copy of the app."


def privacy():
    """PRIVACY.md as plain text for the About screen."""
    try:
        t = (ROOT / "PRIVACY.md").read_text(encoding="utf-8")
    except OSError:
        return "PRIVACY.md is missing from this copy of the app."
    return t.replace("**", "").replace("`", "").replace("# ", "")


def about():
    return {**build_info(), "fingerprints": fingerprints(), "python": sys.version.split()[0],
            "licence": "MIT", "notices_lines": notices().count("\n")}
