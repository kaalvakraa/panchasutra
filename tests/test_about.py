"""F18: About endpoint, notices file and the generator that writes it."""
import subprocess
import sys
from pathlib import Path

from ps import about as A
from ps import api

ROOT = Path(__file__).resolve().parent.parent


def test_about_reports_version_and_no_fingerprints_from_source():
    a = api.get("/api/ps/about", {})
    assert a["version"] == "dev" and a["licence"] == "MIT"
    assert a["fingerprints"] == []           # only the installed app has programs to fingerprint


def test_build_info_file_wins(tmp_path, monkeypatch):
    (tmp_path / "build_info.json").write_text('{"version": "0.2.0.7", "commit": "abc1234", "built": "x"}')
    monkeypatch.setattr(A, "ROOT", tmp_path)
    assert A.build_info()["version"] == "0.2.0.7"


def test_sha256_matches_hashlib(tmp_path):
    import hashlib
    f = tmp_path / "x.bin"
    f.write_bytes(b"panchasutra" * 1000)
    assert A.sha256(f) == hashlib.sha256(f.read_bytes()).hexdigest()
    assert A.sha256(tmp_path / "missing") is None


def test_notices_name_the_required_works():
    t = api.get("/api/ps/notices", {})["text"]
    for need in ("Market Lab", "Qlib", "Alpha158", "Wikipedia", "CC BY-SA", "paho-mqtt is not used", "numpy", "pandas",
                 "websocket-client", "webview_windows", "tray_manager", "window_manager"):
        assert need in t, need


def test_generator_runs_and_finds_no_copyleft(tmp_path):
    out = tmp_path / "n.txt"
    r = subprocess.run([sys.executable, str(ROOT / "packaging" / "third_party_notices.py"), "--out", str(out)],
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr
    text = out.read_text()
    assert "Python packages in the engine" in text and "Flutter packages in the app" in text
    sys.path.insert(0, str(ROOT / "packaging"))
    import third_party_notices as T
    lock = T._lock_packages(ROOT / "flutter_app" / "pubspec.lock")
    if all(T._package_dir(n, v) for n, (v, k) in lock.items() if k != "direct dev" and not v.startswith("0.0.0")):
        assert "leak_tracker" not in text   # test-only packages are not listed as shipped (when every package can be read)


def test_installer_ships_the_notices():
    assert "THIRD_PARTY_NOTICES.txt" in (ROOT / "packaging" / "panchasutra.spec").read_text()
    assert "THIRD_PARTY_NOTICES.txt" in (ROOT / "packaging" / "panchasutra.iss").read_text()
