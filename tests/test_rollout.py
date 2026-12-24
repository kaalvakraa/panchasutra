"""What a stranger's computer needs (24 Dec 2026, before the app went to other people)."""
import re
import subprocess
from pathlib import Path

from lab import brokers as LB
from ps import about as AB

ROOT = Path(__file__).parent.parent
WEB = ROOT / "web"


def test_no_page_loads_anything_from_another_website():
    """The chart library came from unpkg.com, on the page where broker keys are typed; the fonts from Google."""
    for f in [*WEB.glob("*.html"), *WEB.glob("*.css"), WEB / "vendor/fonts/fonts.css"]:
        s = f.read_text(encoding="utf-8")
        for tag in re.findall(r"<(?:script|link|iframe|img)\b[^>]*>", s):
            assert not re.search(r"""(?:src|href)=["']?(?:https?:)?//""", tag), (f.name, tag[:120])
        assert not re.search(r"@import|url\(\s*[\"']?(?:https?:)?//", s), f.name


def test_every_bundled_file_a_page_names_is_there():
    for f in WEB.glob("*.html"):
        for u in re.findall(r"""(?:src|href)=["'](/[^"'?#]+\.(?:js|css|ico|png))["']""", f.read_text(encoding="utf-8")):
            assert (WEB / u.lstrip("/")).is_file(), (f.name, u)
    fonts = WEB / "vendor/fonts"
    names = re.findall(r"url\(([^)]+)\)", (fonts / "fonts.css").read_text(encoding="utf-8"))
    assert len(names) == 24 and all((fonts / n).read_bytes()[:4] == b"wOF2" for n in names)
    for lic in ("fonts/inter-LICENSE.txt", "fonts/jetbrains-mono-LICENSE.txt", "fonts/barlow-condensed-LICENSE.txt", "lightweight-charts-LICENSE.txt"):
        assert (WEB / "vendor" / lic).stat().st_size > 1000


def test_the_installer_ships_the_cpp_runtime_and_asks_about_your_data():
    wf = (ROOT / ".github/workflows/windows-installer.yml").read_text(encoding="utf-8")
    test = (ROOT / "packaging/install_test.ps1").read_text(encoding="utf-8")
    for f in ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
        assert f in wf and f in test
    assert "check_dlls.py" in wf
    iss = (ROOT / "packaging/panchasutra.iss").read_text(encoding="utf-8")
    assert "CurUninstallStepChanged" in iss and "IDNO) = IDYES" in iss and "ArchitecturesAllowed=x64compatible" in iss


def test_a_release_waits_for_the_install_test_and_is_a_draft():
    wf = (ROOT / ".github/workflows/windows-installer.yml").read_text(encoding="utf-8")
    rel = wf[wf.index("\n  release:"):]
    assert "needs: [build, install, screens]" in rel and "draft: true" in rel
    assert wf.count("contents: write") == 1 and "contents: write" in rel


def test_the_app_and_the_installer_say_the_same_before_you_start():
    dart = (ROOT / "flutter_app/lib/first_run.dart").read_text(encoding="utf-8")
    said = "".join(re.findall(r"'([^'\n]*)'", dart[dart.index("const beforeYouStart"):dart.index("/// A one-time notice")])).replace("\\n", "\n")
    page = (ROOT / "packaging/before_you_start.txt").read_text(encoding="utf-8-sig")
    assert said.strip() == page.split("\n", 2)[2].strip()
    assert "not a SEBI-registered" in said and "not been shown to make money" in said


def test_privacy_names_every_service_the_app_calls():
    text = AB.privacy()
    for w in ("Yahoo", "NSE", "Google News", "Wikipedia", "api.ipify.org", "GitHub", "Your broker", "Google script", "never sent"):
        assert w in text, w
    code = "".join(p.read_text(encoding="utf-8") for d in ("ps", "lab", "sm", "sx") for p in (ROOT / d).rglob("*.py"))
    hosts = set(re.findall(r"https://([a-z0-9.-]*(?:yahoo|nseindia|google|wikipedia|ipify|github|unpkg|gstatic|sentry|amplitude|posthog)[a-z0-9.-]*)", code))
    assert hosts <= {"query1.finance.yahoo.com", "query2.finance.yahoo.com", "www.nseindia.com", "nsearchives.nseindia.com", "mcp.nseindia.in",
                     "news.google.com", "script.google.com", "en.wikipedia.org", "api.ipify.org", "api.github.com", "github.com", "finance.yahoo.com"}, hosts


def test_only_brokers_that_ran_on_a_real_account_say_so():
    used = {b.id for b in LB.ALL.values() if b.proof}
    assert used == {"fyers", "angel"} and "not yet in Panchasutra" in LB.ALL["angel"].proof
    assert LB.ALL["fyers"].tested and LB.ALL["fyers"].history_tested and LB.ALL["fyers"].stream_tested
