"""v0.3 part 3: the web pages take their colours only from theme variables, so they can follow the app's theme."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
BLOCK = re.compile(r"(?:^|(?<=[}\s>;]))(?::root|html\.dark|html\.light|html\[data-theme[^\]]*\]|\[data-theme[^\]]*\])\s*\{[^{}]*\}", re.M)
HEX = re.compile(r"(?<![&\w-])#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})(?![0-9a-zA-Z_-])")
FILES = sorted(list(WEB.glob("*.html")) + list(WEB.glob("*.js")) + list(WEB.glob("*.css")))


def outside_blocks(text):
    blocks = [m.span() for m in BLOCK.finditer(text)]
    return [m.group(0) for m in HEX.finditer(text) if not any(a <= m.start() < b for a, b in blocks)]


def test_no_hex_colour_outside_the_theme_blocks():
    bad = {f.name: outside_blocks(f.read_text(encoding="utf-8"))[:5] for f in FILES}
    assert {k: v for k, v in bad.items() if v} == {}


def test_every_colour_variable_used_is_declared():
    css = (WEB / "polish.css").read_text(encoding="utf-8")
    declared = set(re.findall(r"--x-([0-9a-f]{6}):#\1", css))
    used = set()
    for f in FILES:
        used |= set(re.findall(r"--x-([0-9a-f]{6})", f.read_text(encoding="utf-8")))
    assert used and used <= declared


def test_every_page_loads_the_theme_helpers_first():
    for page in WEB.glob("*.html"):
        s = page.read_text(encoding="utf-8")
        assert "/polish.css" in s and "/polish.js" in s, page.name
        first = re.search(r"<script[^>]*>", s)
        assert first and "polish.js" in first.group(0), page.name
    js = (WEB / "polish.js").read_text(encoding="utf-8")
    assert "window.CV" in js and "window.__psTheme" in js
