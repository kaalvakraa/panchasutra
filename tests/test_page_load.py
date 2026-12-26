"""Market Lab's pages: nothing repaints for ever, and the script editor keeps its buttons in sight."""
import re
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web"


def test_no_animation_runs_for_ever_at_full_speed():
    """Each repaint of a page makes the app draw its whole window again: on a 144 Hz screen one glowing tile cost two
    processor cores. A never-ending animation may only change in steps, except a spinner shown while something loads."""
    for f in ("smart.html", "sector.html", "stock.html", "lab.html", "index.html", "polish.css"):
        for a in re.findall(r"animation:([^;}]*infinite[^;}]*)", (WEB / f).read_text(encoding="utf-8")):
            assert "steps(" in a or a.startswith("rps "), (f, a)


def test_the_editor_scrolls_its_help_not_its_buttons():
    s = (WEB / "stock.html").read_text(encoding="utf-8")
    box = re.search(r"#pined \.pbox\{([^}]*)\}", s).group(1)
    assert "grid-template-rows:minmax(0,1fr)" in box and "height:94vh" in box
    assert "min-height:360px" not in re.search(r"#pcode\{([^}]*)\}", s).group(1)
