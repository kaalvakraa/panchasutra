"""Processor use of every part of Panchasutra on Windows, once a second (CI and developers only; needs psutil).

Groups: the app window (Panchasutra.exe), the engine (panchasutra-engine.exe, or python running engine.py), each
WebView2 process by its --type (browser, renderer, gpu-process, utility), Defender (MsMpEng.exe, to see what our
file writes cost) and the whole machine. Figures are in cores (1.0 = one logical processor fully busy).

    python packaging/cpu_sampler.py --secs 60 [--label minimised] [--csv out.csv] [--json out.json]

Prints one JSON line with the average, p95 and maximum per group.
"""
import argparse
import csv
import json
import os
import time

import psutil


def group(p):
    try:
        name = (p.name() or "").lower()
        if name == "panchasutra.exe":
            return "app"
        if name == "panchasutra-engine.exe":
            return "engine"
        if name in ("python.exe", "python3.exe", "python"):
            cmd = " ".join(p.cmdline())
            return "engine" if "engine.py" in cmd else None
        if name == "msedgewebview2.exe":
            cmd = " ".join(p.cmdline())
            kind = next((a.split("=", 1)[1] for a in cmd.split() if a.startswith("--type=")), "browser")
            return "webview:" + kind
        if name == "msmpeng.exe":
            return "defender"
    except (psutil.Error, OSError):
        return None
    return None


def ours(p, roots):
    """WebView2 processes count only if they belong to Panchasutra (their parent chain reaches the app)."""
    try:
        for a in p.parents():
            if a.pid in roots:
                return True
    except psutil.Error:
        pass
    return False


def sample(secs, label=""):
    seen, rows = {}, []
    psutil.cpu_percent(None)
    t_last = time.time()

    def scan():
        out = {}
        procs = list(psutil.process_iter(["name"]))
        roots = {p.pid for p in procs if group(p) in ("app", "engine")}
        for p in procs:
            g = group(p)
            if g is None or (g.startswith("webview") and roots and not ours(p, roots)):
                continue
            try:
                out[p.pid] = (g, sum(p.cpu_times()[:2]))
            except psutil.Error:
                pass
        return out
    seen = scan()
    end = time.time() + secs
    while time.time() < end:
        time.sleep(1.0)
        now, t = scan(), time.time()
        dt = t - t_last
        row = {"t": round(t, 1), "machine": psutil.cpu_percent(None) / 100 * (os.cpu_count() or 1)}
        for pid, (g, c) in now.items():
            if pid in seen:
                row[g] = row.get(g, 0.0) + max(0.0, c - seen[pid][1]) / dt
        rows.append(row)
        seen, t_last = now, t
    keys = sorted({k for r in rows for k in r if k != "t"})
    summ = {"label": label, "secs": secs, "logical": os.cpu_count()}
    for k in keys:
        xs = sorted(r.get(k, 0.0) for r in rows)
        summ[k] = {"mean": round(sum(xs) / len(xs), 3), "p95": round(xs[int(0.95 * (len(xs) - 1))], 3), "max": round(xs[-1], 3)}
    summ["app_total"] = round(sum(summ[k]["mean"] for k in keys if k == "app" or k == "engine" or k.startswith("webview")), 3)
    return summ, rows


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--secs", type=float, default=60)
    ap.add_argument("--label", default="")
    ap.add_argument("--csv")
    ap.add_argument("--json")
    a = ap.parse_args()
    summ, rows = sample(a.secs, a.label)
    if a.csv:
        keys = sorted({k for r in rows for k in r})
        with open(a.csv, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=keys)
            w.writeheader()
            w.writerows(rows)
    if a.json:
        with open(a.json, "w") as f:
            json.dump(summ, f, indent=1)
    print(json.dumps(summ))
