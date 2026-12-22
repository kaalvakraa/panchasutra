"""v0.3 part 2: the owner's logo replaces Flutter's default everywhere (the mark up to 64 px, the full logo from
128 px), in the installer, on every page's tab, and the source artwork stays out of the installer."""
import hashlib
import re
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FLUTTER_DEFAULT_ICON_SHA1 = "2c6031875648498a461842f54b999f632e6d4f0e"


def ico_sizes(p):
    b = p.read_bytes()
    _, kind, n = struct.unpack_from("<HHH", b, 0)
    assert kind == 1, "not an icon file"
    out = []
    for i in range(n):
        w, h = b[6 + 16 * i], b[7 + 16 * i]
        out.append(256 if w == 0 else w)
    return sorted(set(out))


def test_the_app_icon_is_the_logo_in_every_windows_size():
    p = ROOT / "flutter_app" / "windows" / "runner" / "resources" / "app_icon.ico"
    assert hashlib.sha1(p.read_bytes()).hexdigest() != FLUTTER_DEFAULT_ICON_SHA1
    assert p.read_bytes() == (ROOT / "branding" / "windows" / "app_icon.ico").read_bytes()
    assert {16, 20, 24, 32, 40, 48, 64, 128, 256} <= set(ico_sizes(p))


def test_the_tray_icon_is_the_mark():
    p = ROOT / "flutter_app" / "assets" / "tray_icon.ico"
    assert p.read_bytes() == (ROOT / "branding" / "windows" / "tray_icon.ico").read_bytes()
    assert {16, 24, 32, 48, 64} <= set(ico_sizes(p)) and max(ico_sizes(p)) <= 64


def test_the_installer_uses_the_new_icon_and_wizard_pictures():
    iss = (ROOT / "packaging" / "panchasutra.iss").read_text(encoding="utf-8")
    assert re.search(r"^SetupIconFile=.*app_icon\.ico$", iss, re.M)
    assert "UninstallDisplayIcon={app}\\Panchasutra.exe" in iss
    assert "WizardImageFile=wizard_image.bmp,wizard_image_200.bmp" in iss
    assert "WizardSmallImageFile=wizard_small.bmp,wizard_small_200.bmp" in iss
    for f in ("wizard_image.bmp", "wizard_image_200.bmp", "wizard_small.bmp", "wizard_small_200.bmp"):
        assert (ROOT / "packaging" / f).read_bytes()[:2] == b"BM", f
    assert "panchasutra_logo_original" not in iss                      # the source artwork is not shipped


def test_every_page_has_a_tab_icon():
    for page in (ROOT / "web").glob("*.html"):
        assert 'rel="icon"' in page.read_text(encoding="utf-8"), page.name
    for f in ("favicon.ico", "icon-192.png", "icon-512.png", "apple-touch-icon.png", "mark-128.png"):
        assert (ROOT / "web" / f).stat().st_size > 1000, f


def test_the_app_shows_the_mark_and_ships_the_logo_files():
    main = (ROOT / "flutter_app" / "lib" / "main.dart").read_text(encoding="utf-8")
    assert "assets/branding/mark_128.png" in main and "'P5'" not in main
    assert "assets/branding/" in (ROOT / "flutter_app" / "pubspec.yaml").read_text(encoding="utf-8")
    for n in ("logo_128", "logo_256", "logo_512", "logo_1024", "mark_64", "mark_128", "mark_256", "mark_1024"):
        assert (ROOT / "flutter_app" / "assets" / "branding" / f"{n}.png").exists(), n
    assert not list((ROOT / "flutter_app" / "assets").rglob("*.jpg"))


def test_the_favicon_is_served(tmp_path):
    import threading
    import urllib.request
    import app
    srv = app.Server(("127.0.0.1", 0), app.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/favicon.ico", timeout=5) as r:
            assert r.status == 200 and r.headers["Content-Type"] == "image/x-icon" and r.read()[:4] == b"\0\0\1\0"
    finally:
        srv.shutdown()
