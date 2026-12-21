"""Install the Android app on a running emulator (or phone) and walk through it, as a person would.

Checks that the engine starts inside the app and answers, opens every section through the bottom bar and the
menu, takes a picture of each, leaves the app to see that the scanner keeps running in the background, and saves
the app's log. Used by the Android workflow; also works by hand with one device connected over adb.

    python3 tools/android/emulator_walk.py --apk Panchasutra.apk --out shots
"""
import argparse
import base64
import io
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

PKG = "com.kaalvakra.panchasutra"


def adb(*args, check=True, text=True, timeout=120):
    r = subprocess.run(["adb", *args], capture_output=True, text=text, timeout=timeout)
    if check and r.returncode != 0:
        raise RuntimeError(f"adb {' '.join(args)}: {r.stderr or r.stdout}")
    return r.stdout


def shot(out, name):
    png = subprocess.run(["adb", "exec-out", "screencap", "-p"], capture_output=True, timeout=60).stdout
    (out / f"{name}.png").write_bytes(png)
    print(f"  picture: {name}.png ({len(png) // 1024} KB)", flush=True)
    if os.environ.get("PS_SHOTS_TO_LOG"):          # a small copy in the log, for reading the run without the artifact
        try:
            from PIL import Image
            im = Image.open(io.BytesIO(png)).convert("RGB")
            im.thumbnail((360, 800))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=60)
            print(f"SHOT {name} " + base64.b64encode(buf.getvalue()).decode(), flush=True)
        except Exception as e:
            print(f"  (no small copy: {e})", flush=True)


def nodes():
    """Every on-screen element with its label and centre, from Android's accessibility tree (Flutter fills it)."""
    try:
        adb("shell", "uiautomator", "dump", "/sdcard/ui.xml", timeout=60)
        xml = adb("exec-out", "cat", "/sdcard/ui.xml", timeout=60)
        root = ET.fromstring(xml[xml.index("<"):])
    except Exception as e:
        print(f"  (could not read the screen: {e})", flush=True)
        return []
    out = []
    for n in root.iter("node"):
        label = " ".join(x for x in (n.get("text") or "", n.get("content-desc") or "") if x).strip()
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", n.get("bounds") or "")
        if label and m:
            x1, y1, x2, y2 = map(int, m.groups())
            out.append((label, (x1 + x2) // 2, (y1 + y2) // 2, y1))
    return out


def find(label, exact=False, lowest=False):
    hits = [n for n in nodes() if (n[0].split("\n")[0].strip() == label if exact else label in n[0])]
    if not hits:
        return None
    return max(hits, key=lambda n: n[3]) if lowest else hits[0]


ANR = {"ours": 0}


def dismiss_system_dialogs():
    """The emulator's own apps (the launcher, for one) sometimes stop answering on a slow machine; Android then puts
    "... isn't responding" over every app. Press Wait so the walk can go on."""
    for n in nodes():
        if "isn't responding" in n[0] or "isn\u2019t responding" in n[0]:
            if "Panchasutra" in n[0]:
                ANR["ours"] += 1
            w = [m for m in nodes() if m[0].strip() == "Wait"]
            if w:
                adb("shell", "input", "tap", str(w[0][1]), str(w[0][2]))
                print("  (pressed Wait on an Android system dialog)", flush=True)
                time.sleep(2)
            return


def tap(label, **kw):
    n = find(label, **kw)
    if not n:
        dismiss_system_dialogs()
        n = find(label, **kw)
    if not n:
        return False
    adb("shell", "input", "tap", str(n[1]), str(n[2]))
    return True


def status(timeout=5):
    with urllib.request.urlopen("http://127.0.0.1:8810/api/ps/status", timeout=timeout) as r:
        return json.loads(r.read())


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--apk", required=True)
    ap.add_argument("--out", default="shots")
    ap.add_argument("--wait", type=int, default=420, help="seconds to wait for the engine on first start")
    a = ap.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    report = {"steps": []}

    def step(name, ok, detail=""):
        report["steps"].append({"step": name, "ok": bool(ok), "detail": detail})
        print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}", flush=True)

    adb("wait-for-device")
    print(adb("shell", "getprop", "ro.build.version.release").strip(), adb("shell", "getprop", "ro.product.cpu.abi").strip(), flush=True)
    adb("logcat", "-c", check=False)
    t0 = time.time()
    adb("install", "-r", "-g", a.apk, timeout=600)
    step("install the APK", True, f"{time.time() - t0:.0f} s, {Path(a.apk).stat().st_size / 1e6:.0f} MB")
    adb("shell", "pm", "grant", PKG, "android.permission.POST_NOTIFICATIONS", check=False)
    adb("forward", "tcp:8810", "tcp:8810")

    t0 = time.time()
    adb("shell", "am", "start", "-W", "-n", f"{PKG}/.MainActivity", "--ez", "ps_semantics", "true")
    first = None
    while time.time() - t0 < a.wait:
        try:
            s = status()
            first = time.time() - t0
            break
        except Exception:
            time.sleep(2)
    step("engine starts inside the app and answers", first is not None,
         f"first answer after {first:.0f} s" if first is not None else f"no answer in {a.wait} s")
    if first is not None:
        report["status_keys"] = sorted(s)
        report["data"] = s.get("data")
    time.sleep(8)
    shot(out, "01-start")

    # the app connects to the engine and shows its sections (the first-run setup may be in front: skip it)
    t1 = time.time()
    seen = None
    while time.time() - t1 < 120:
        dismiss_system_dialogs()
        for label in ("Skip setup", "Skip", "Not now"):
            if find(label, exact=True):
                tap(label, exact=True)
                time.sleep(2)
        if find("Intraday") and find("More"):
            seen = time.time() - t1
            break
        time.sleep(3)
    step("app screens appear (bottom bar with Intraday and More)", seen is not None)
    if seen is None:
        print("labels on screen:", [n[0][:60] for n in nodes()][:60], flush=True)
    shot(out, "02-home")

    for i, label in enumerate(["Top 10", "Intraday", "EOD", "Paper"], start=3):
        ok = tap(label, exact=True, lowest=True)
        time.sleep(4)
        shot(out, f"{i:02d}-{label.lower().replace(' ', '')}")
        step(f"bottom bar: {label}", ok)

    prev = "Paper"
    for i, label in enumerate(["28 filters", "Connectors", "Health", "Settings", "Market Lab"], start=7):
        # the bar's last button reads More, or the name of the section open from the menu
        opened = tap("More", exact=True, lowest=True) or tap(prev, exact=True, lowest=True)
        prev = label
        time.sleep(2)
        ok = opened and tap(label, exact=True)
        time.sleep(10 if label == "Market Lab" else 4)
        shot(out, f"{i:02d}-{label.lower().replace(' ', '')}")
        step(f"menu: {label}", ok)

    # Market Lab drawn at computer width, zoomed out
    if tap("Desktop layout"):
        time.sleep(15)                         # the page loads again at computer width
        shot(out, "11b-marketlab-desktop")
        tap("Fit the phone")
        time.sleep(2)

    # a stock's chart from the search at the top (from Top 10, so the screen reader is not busy with a web page)
    tap("Top 10", exact=True, lowest=True)
    time.sleep(3)
    found_search = False
    for _ in range(4):
        if tap("Find a stock"):
            found_search = True
            break
        time.sleep(3)
    if not found_search:
        step("stock search opens the RELIANCE chart page", False, "the search button was not found on screen")
    else:
        time.sleep(2)
        for ch in "RELIANCE":                  # one letter at a time: the field drops letters typed all at once
            adb("shell", "input", "text", ch)
            time.sleep(0.4)
        time.sleep(3)
        shot(out, "12-search")
        hit = [n for n in nodes() if n[0].startswith("RELIANCE")]
        if hit:
            adb("shell", "input", "tap", str(hit[-1][1]), str(hit[-1][2]))
            # the chart page loads from the engine, which may be busy with the first scans: allow a minute
            t2, page = time.time(), None
            while time.time() - t2 < 60 and page is None:
                time.sleep(5)
                page = find("Export PDF")
            shot(out, "13-chart")
            step("stock search opens the RELIANCE chart page", find("RELIANCE chart") is not None and page is not None,
                 f"page drawn after {time.time() - t2:.0f} s" if page else "the page had not drawn after 60 s")
            adb("shell", "input", "keyevent", "BACK")
            time.sleep(2)
        else:
            step("stock search lists RELIANCE", False, "no RELIANCE in the list (stock list not downloaded yet?)")
            adb("shell", "input", "keyevent", "BACK")

    # leave the app: the scanner keeps answering in the background, and its notification shows
    adb("shell", "input", "keyevent", "HOME")
    time.sleep(20)
    try:
        status()
        bg = True
    except Exception:
        bg = False
    note = PKG in adb("shell", "dumpsys", "notification", "--noredact", check=False)
    step("scanner keeps running with the app in the background", bg)
    step("the 'scanner running' notification shows", note)
    adb("shell", "cmd", "statusbar", "expand-notifications", check=False)
    time.sleep(2)
    shot(out, "14-notification")
    adb("shell", "cmd", "statusbar", "collapse", check=False)

    log = adb("logcat", "-d", "-v", "time", check=False, timeout=120)
    mine = "\n".join(line for line in log.splitlines() if "python" in line.lower() or PKG in line or "Panchasutra" in line or "flutter" in line.lower())
    (out / "logcat.txt").write_text(mine)
    py = [line for line in mine.splitlines() if "python.std" in line]
    print(f"--- the engine's last {min(80, len(py))} log lines (of {len(py)})", flush=True)
    for line in py[-80:]:
        print("   ", line[:300], flush=True)
    tracebacks = mine.count("Traceback")
    report["tracebacks"] = tracebacks
    report["fatal"] = "FATAL EXCEPTION" in log and PKG in log
    step("no crash of the app", not report["fatal"])
    step("the app never stopped answering (no 'Panchasutra isn't responding')", ANR["ours"] == 0 and "ANR in " + PKG not in log)
    (out / "report.json").write_text(json.dumps(report, indent=2))
    lines = ["| Step | Result | Detail |", "|---|---|---|"] + [
        f"| {r['step']} | {'pass' if r['ok'] else '**fail**'} | {r['detail']} |" for r in report["steps"]]
    lines.append(f"\nPython tracebacks in the log: {tracebacks} (network refusals on a fresh emulator are expected to show some).")
    (out / "report.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    must = ["engine starts inside the app and answers", "app screens appear (bottom bar with Intraday and More)", "no crash of the app"]
    return 0 if all(r["ok"] for r in report["steps"] if r["step"] in must) else 1


if __name__ == "__main__":
    sys.exit(main())
