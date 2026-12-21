"""Opens every Market Lab page from a running engine in Microsoft Edge (the same browser engine as the app's
WebView2), waits for it to load, and fails on a script error in the page or a server error. Saves a screenshot of
each page. Used by the Windows workflow:  python packaging/check_pages.py http://127.0.0.1:8810 shots/"""
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

PAGES = ["/", "/smart.html", "/sector.html", "/lab.html", "/panchasutra.html", "/stock.html?sym=RELIANCE&sub=Check&noopen=1"]


def _stock_window(page, out):
    """Use the stock window as a person would: every timeframe, a Pine Script indicator saved and drawn, the trade
    plan and notes, Export PDF. Problems come back as text (which fails the page) through the page's own errors."""
    notes = []
    page.wait_for_selector("#mtfs button", timeout=30000)
    for label in ("1m", "3m", "15m", "30m", "1H", "2H", "4H", "W", "M", "D"):
        page.click(f"#mtfs button:text-is('{label}')")
        page.wait_for_timeout(2500)
        n = page.evaluate("MD && MD.candles ? MD.candles.length : 0")
        notes.append(f"{label}:{n}")
        if not n:
            raise RuntimeError(f"the {label} chart has no candles")
    page.click("#mlay button[data-pinemenu]")
    page.click("#pmenu button[data-pineedit]")
    page.wait_for_selector("#pined", state="visible")
    page.click("#pex")
    page.click("#prun")
    page.wait_for_function("document.querySelector('#pmsg').textContent.startsWith('It runs')", timeout=20000)
    page.click("#psave")
    page.wait_for_function("document.querySelector('#pmsg').textContent.startsWith('Saved')", timeout=20000)
    page.click("#pclose")
    page.wait_for_function("PINE.drawn >= 2 && KC.studies('pine_').length >= 1", timeout=20000)
    page.fill("#pbuy", "100")
    page.fill("#ptgt", "120")
    page.fill("#pstop", "95")
    page.fill("#pnote", "Checking the stock window: breakout over the base, out below 95.")
    page.wait_for_timeout(1500)
    page.screenshot(path=f"{out}/stock-window.png", full_page=True)
    page.click("#ppdf")
    page.wait_for_function("document.querySelector('#ppdfmsg').textContent.startsWith('Saved to') || "
                           "document.querySelector('#ppdfmsg').textContent.startsWith('The PDF was not made')", timeout=60000)
    msg = page.inner_text("#ppdfmsg")
    if not msg.startswith("Saved to"):
        raise RuntimeError(msg)
    page.evaluate("TSTRAT = 'ai_intraday'; LAY.trades = true; MTF = '5m'; loadChart()")
    page.wait_for_function("TR && TR.ai", timeout=30000)
    print("    stock window:", " ".join(notes), "|", msg, "|", page.inner_text("#tpanel")[:160].replace("\n", " "))
    return " stock window checked"


def signed(base, path):
    """The page's address through a one-time sign-in code, as the app opens it (the engine's key never goes in an
    address). The key comes from the engine's own engine.json in PANCHASUTRA_DATA."""
    data = os.environ.get("PANCHASUTRA_DATA")
    try:
        token = json.loads((Path(data) / "engine.json").read_text(encoding="utf-8"))["token"]
    except Exception:
        return base + path
    req = urllib.request.Request(base + "/api/auth/code", data=b"{}", headers={"X-Panchasutra-Token": token, "X-Requested-With": "marketlab",
                                                                               "Content-Type": "application/json"})
    code = json.loads(urllib.request.urlopen(req, timeout=10).read())["code"]
    return f"{base}/auth?" + urllib.parse.urlencode({"code": code, "next": path})


def main(base, out):
    Path(out).mkdir(parents=True, exist_ok=True)
    bad = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        for path in PAGES:
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            errors, warnings, server = [], [], []
            page.on("pageerror", lambda e: errors.append(str(e)[:300]))
            page.on("console", lambda m: warnings.append(m.text[:200]) if m.type == "error" else None)
            missing = []
            page.on("response", lambda r: server.append(f"{r.status} {r.url}") if r.status >= 500 else
                    (missing.append(f"{r.status} {r.url}") if r.status >= 400 else None))
            resp = page.goto(signed(base, path), wait_until="load", timeout=60000)
            page.wait_for_timeout(6000)                       # let the page's own requests and charts finish
            title = page.title()
            body = page.inner_text("body")[:2000]
            name = path.strip("/").split("?")[0].replace(".html", "") or "index"
            if path.startswith("/stock.html"):
                try:
                    body += _stock_window(page, out)
                except Exception as e:                    # noqa: any failure in the walk-through fails the page
                    errors.append(f"stock window: {e}"[:300])
            page.screenshot(path=f"{out}/{name}.png", full_page=True)
            ok = resp is not None and resp.ok and not errors and not server and len(body.strip()) > 20
            print(f"{'OK ' if ok else 'BAD'} {path}  title={title!r}  script errors={len(errors)}  server errors={len(server)}  console errors={len(warnings)}")
            for e in errors + server:
                print("   ", e)
            for w in warnings[:5]:
                print("    console:", w)
            for m in missing[:5]:
                print("    not found:", m)
            if not ok:
                bad.append(path)
            page.close()
        browser.close()
    if bad:
        print("Pages with problems:", ", ".join(bad))
        return 1
    print("Every Market Lab page loaded without script or server errors.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1].rstrip("/"), sys.argv[2] if len(sys.argv) > 2 else "shots"))
