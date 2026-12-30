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


PARTS = ("smart.html", "sector.html", "lab.html")          # index.html puts each of these in a shadow root of its own


def test_a_click_seen_from_the_whole_page_is_not_looked_up_from_its_target():
    """Outside a part, an event's target is the part's host: target.closest(".search") never finds anything there."""
    for name in PARTS:
        s = (WEB / name).read_text(encoding="utf-8")
        for m in re.finditer(r"^(?:document|window)?\.?addEventListener\((.*)$", s, re.M):
            assert "e.target.closest" not in m.group(1), f"{name}: {m.group(0)[:120]}"


def test_every_page_opens_the_one_chart():
    """Smart Money, the Sector Map and the Swing Lab have no chart of their own: a click opens the stock window (KLineChart), in
    the dashboard or on a page opened by itself."""
    assert "/stock.html?" in (WEB / "polish.js").read_text(encoding="utf-8")
    for name in ("smart.html", "sector.html", "lab.html"):
        assert "__psChart(" in (WEB / name).read_text(encoding="utf-8"), name
    for f in WEB.rglob("*"):
        if f.suffix in (".html", ".js", ".css"):
            assert "LightweightCharts" not in f.read_text(encoding="utf-8"), f.name
    assert not list((WEB / "vendor").glob("lightweight*"))
    assert "Add custom trade (Pine Script)" in (WEB / "stock.html").read_text(encoding="utf-8") + (WEB / "stockwin.js").read_text(encoding="utf-8")


def test_what_a_part_puts_over_the_page_carries_its_own_look():
    css = (WEB / "polish.css").read_text(encoding="utf-8")
    for name in PARTS:
        s = (WEB / name).read_text(encoding="utf-8")
        if "document.body.appendChild(" in s:
            assert "#fullchart" in css and 'w.id = "fullchart"' in s and "w.style.cssText" in s, name


def test_words_on_coloured_buttons_can_be_read_in_the_dark_themes():
    """White on the pale accent of a dark theme, and the accent on a light blue that stays light, could hardly be read."""
    lab, sector, stock = ((WEB / n).read_text(encoding="utf-8") for n in ("lab.html", "sector.html", "stock.html"))
    assert re.search(r"\.btn2\.main\{background:var\(--x-2563eb\)[^}]*color:var\(--on\)", lab)
    assert re.search(r"\.period select\{[^}]*background:var\(--card\);color:var\(--blue\)", sector)
    assert "#sm.dark .note{color:var(--muted)}" in stock
