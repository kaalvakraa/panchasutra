"""Opens every Market Lab page from a running engine in Microsoft Edge (the same browser engine as the app's
WebView2), waits for it to load, and fails on a script error in the page or a server error. Saves a screenshot of
each page. Used by the Windows workflow:  python packaging/check_pages.py http://127.0.0.1:8810 shots/"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

PAGES = ["/", "/smart.html", "/sector.html", "/lab.html", "/panchasutra.html"]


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
            resp = page.goto(base + path, wait_until="load", timeout=60000)
            page.wait_for_timeout(6000)                       # let the page's own requests and charts finish
            title = page.title()
            body = page.inner_text("body")[:2000]
            name = path.strip("/").replace(".html", "") or "index"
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
