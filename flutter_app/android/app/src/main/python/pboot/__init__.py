"""Starts the Panchasutra engine inside the Android app.

The engine is the same code the Windows app runs (engine.py, app.py, ps/, lab/, sm/, sx/ and web/). It comes packed
in engine.zip next to this file (tools/android/pack_engine.py makes it at build time). On the first start of each
new app version the zip is unpacked into the app's private storage, so the engine finds its pages and filter files
on disk exactly as it does on a computer. Then engine.main runs on this thread and serves http://127.0.0.1:<port>.

Data (price history, scans, paper trades, broker settings) lives in <files>/data and is kept across updates."""
import hashlib
import io
import os
import shutil
import sys
import time
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


class _Tee(io.TextIOBase):
    """Everything the engine prints goes to engine.log in the data folder (as in the installed Windows app) and to
    Android's log (logcat), where Chaquopy sends it."""

    def __init__(self, f, other):
        self.f, self.other = f, other

    def write(self, s):
        try:
            self.f.write(s)
        except Exception:
            pass
        try:
            if self.other:
                self.other.write(s)
        except Exception:
            pass
        return len(s)

    def flush(self):
        for x in (self.f, self.other):
            try:
                x and x.flush()
            except Exception:
                pass


def _digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def unpack(files_dir):
    """Unpack engine.zip into <files>/engine/<digest> unless that copy is already there; remove older copies.
    Returns the folder."""
    z = HERE / "engine.zip"
    tag = _digest(z)
    root = Path(files_dir) / "engine"
    dest = root / tag
    if not (dest / ".complete").exists():
        tmp = root / (tag + ".partial")
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        with zipfile.ZipFile(z) as zf:
            zf.extractall(tmp)
        (tmp / ".complete").write_text(time.strftime("%Y-%m-%d %H:%M:%S"))
        shutil.rmtree(dest, ignore_errors=True)
        os.replace(tmp, dest)
    for old in root.iterdir():                 # earlier versions of the engine
        if old.name != tag:
            shutil.rmtree(old, ignore_errors=True)
    return dest


def run(files_dir, port, version="dev"):
    """Unpack (when needed) and run the engine. Returns only when the engine stops: its exit code."""
    data = Path(files_dir) / "data"
    data.mkdir(parents=True, exist_ok=True)
    os.environ["PANCHASUTRA_DATA"] = str(data)
    os.environ["PANCHASUTRA_ANDROID"] = "1"
    os.environ.setdefault("HOME", str(files_dir))          # ~ means the app's own storage
    os.environ.setdefault("TZ", "Asia/Kolkata")
    # numpy's maths library would otherwise use every core at once and leave none for the screens
    for k in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ.setdefault(k, "2")
    log = open(data / "engine.log", "a", buffering=1, encoding="utf-8")
    sys.stdout = _Tee(log, sys.__stdout__)
    sys.stderr = _Tee(log, sys.__stderr__)
    print(f"--- Panchasutra for Android {version}, starting the engine at {time.strftime('%Y-%m-%d %H:%M:%S')}", flush=True)
    t0 = time.time()
    eng = unpack(files_dir)
    print(f"engine files ready in {time.time() - t0:.1f} s ({eng.name})", flush=True)
    sys.path.insert(0, str(eng))
    os.chdir(eng)
    import engine                                          # the engine's own entry point, unchanged
    code = engine.main(["--port", str(int(port))])
    return int(code or 0)
