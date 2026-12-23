"""Docs and behaviour must agree: the figures and wording the app description states are checked against the code."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOC = (ROOT / "docs" / "APP_DESCRIPTION.md").read_text(encoding="utf-8")


def test_version_matches_the_installer_build():
    wf = (ROOT / ".github" / "workflows" / "windows-installer.yml").read_text()
    assert "Version: 0.3.0" in DOC
    assert "--build-name 0.3.0" in wf and 'v="0.3.0.' in wf


def test_the_installer_can_be_built_before_the_workflow_is_on_main():
    wf = (ROOT / ".github" / "workflows" / "windows-installer.yml").read_text(encoding="utf-8")
    trigger = wf[wf.index("\non:"):wf.index("\npermissions:")]
    assert '"installer/**"' in trigger and "pull_request" not in trigger and "workflow_dispatch" in trigger
    assert "installer/<anything>" in DOC


def test_chartink_figures_match_the_measured_file():
    m = json.loads((ROOT / "ps" / "filters" / "chartink_match.json").read_text(encoding="utf-8"))["overall"]
    assert f"finds {round(m['recall'] * 100)}% of" in DOC
    assert f"{round(m['precision'] * 100)}% of the app's stocks are on Chartink" in DOC


def test_f7_wording():
    assert "Every broker except" not in DOC
    assert "Only Angel One's stream has run on a real account; no other broker has." in DOC
    assert "only Angel One's stream has run on a real account; no other broker has" in (ROOT / "README.md").read_text(encoding="utf-8")


def test_broker_limits_in_the_doc_match_the_limits_file():
    from ps.feed import limits as L
    std = L.LIMITS["fyers"]["standard"]
    assert std["stream_symbols"] == 100 and "100 symbols, one connection; the app uses 95" in DOC
    assert L.LIMITS["angel"]["default"]["stream_symbols"] == 1000 and "up to 1,000 tokens per session" in DOC
    assert L.LIMITS["kotak"]["default"]["per_subscribe"] == 200


def test_the_owner_steps_are_listed():
    for need in ("static IP with IIFL", "SEBI", "code-signing", "Yahoo Finance's and Chartink's terms", "screener author",
                 "tools/daily-email/README.md", "merge v0.3 into main", "Daily end-of-day email", "notifications appear"):
        assert need in DOC, need


def test_freshness_tags_in_the_doc_are_the_apps():
    from ps.feed import freshness as FR
    assert FR.HEALTHY_S == 5.0 and "in the last 5 s" in DOC
    assert FR.SILENT_S == 60.0 and "no tick for 60 s" in DOC
    app = (ROOT / "flutter_app" / "lib" / "trade.dart").read_text(encoding="utf-8")
    for icon in ("●", "◷", "◔", "■", "⚠"):
        assert icon in app and icon in DOC


def test_changelog_has_every_fix():
    log = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    for n in range(2, 20):
        assert re.search(rf"\bF{n}\b", log), f"F{n}"
