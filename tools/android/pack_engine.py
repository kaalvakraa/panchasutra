"""Pack the Panchasutra engine for the Android app.

Writes flutter_app/android/app/src/main/python/pboot/engine.zip with the engine exactly as it runs on Windows:
engine.py, app.py, desktop.py, the ps/, lab/, sm/, sx/ packages, the web/ pages, the licence files and
build_info.json (version and commit, shown in Settings > About). Tests, the Flutter app and docs stay out.

    python3 tools/android/pack_engine.py [--version 0.2.0.12] [--commit abc1234]
"""
import argparse
import json
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "flutter_app" / "android" / "app" / "src" / "main" / "python" / "pboot" / "engine.zip"
FILES = ["engine.py", "app.py", "desktop.py", "requirements.txt", "LICENSE", "THIRD_PARTY_NOTICES.txt", "CHANGELOG.md"]
DIRS = ["ps", "lab", "sm", "sx", "web"]
SKIP_PARTS = {"__pycache__", ".pytest_cache"}
SKIP_SUFFIX = {".pyc", ".pyo"}


def files():
    for name in FILES:
        p = ROOT / name
        if p.exists():
            yield p
    for d in DIRS:
        for p in sorted((ROOT / d).rglob("*")):
            if p.is_file() and not (SKIP_PARTS & set(p.parts)) and p.suffix not in SKIP_SUFFIX:
                yield p


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default="dev")
    ap.add_argument("--commit", default="")
    a = ap.parse_args(argv)
    commit = a.commit
    if not commit:
        try:
            commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
        except OSError:
            commit = ""
    info = {"version": a.version, "commit": commit, "built": time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime()), "platform": "android"}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    fixed = (2026, 1, 1, 0, 0, 0)          # same bytes for the same code, so the app unpacks only when it changed
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for p in files():
            zi = zipfile.ZipInfo(p.relative_to(ROOT).as_posix(), fixed)
            zi.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(zi, p.read_bytes())
            n += 1
        zi = zipfile.ZipInfo("build_info.json", fixed)
        zi.compress_type = zipfile.ZIP_DEFLATED
        z.writestr(zi, json.dumps(info))
    print(f"{OUT.relative_to(ROOT)}: {n} files, {OUT.stat().st_size / 1e6:.1f} MB ({info['version']}, {commit or 'no commit'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
