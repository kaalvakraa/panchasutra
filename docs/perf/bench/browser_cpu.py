"""Open an engine page in headless Chrome (signed in with a one-time code) and measure the CPU of all Chrome processes
for a while, with nobody touching the page.
    python browser_cpu.py PORT TOKEN PATH SECONDS [--warm 8]"""
import json, subprocess, sys, tempfile, time, urllib.request, urllib.parse
import psutil
port, token, path, secs = int(sys.argv[1]), sys.argv[2], sys.argv[3], float(sys.argv[4])
warm = float(sys.argv[5]) if len(sys.argv) > 5 else 8.0
req = urllib.request.Request(f"http://127.0.0.1:{port}/api/auth/code", data=b"{}", method="POST",
                             headers={"X-Panchasutra-Token": token, "X-Requested-With": "marketlab", "Content-Type": "application/json"})
code = json.loads(urllib.request.urlopen(req).read())["code"]
url = f"http://127.0.0.1:{port}/auth?" + urllib.parse.urlencode({"code": code, "next": path})
prof = tempfile.mkdtemp()
p = subprocess.Popen(["google-chrome", "--headless=new", "--no-sandbox", "--disable-gpu-sandbox", f"--user-data-dir={prof}",
                      "--window-size=1400,900", "--no-first-run", "--disable-background-timer-throttling",
                      "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows", url],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(warm)
root = psutil.Process(p.pid)
def tree():
    return [root] + root.children(recursive=True)
def cpu():
    tot, by = 0.0, {}
    for q in tree():
        try:
            t = q.cpu_times(); c = t.user + t.system
            kind = next((a.split("=")[1] for a in q.cmdline() if a.startswith("--type=")), "browser")
            by[kind] = by.get(kind, 0) + c; tot += c
        except psutil.Error:
            pass
    return tot, by
c0, b0 = cpu(); w0 = time.time()
time.sleep(secs)
c1, b1 = cpu(); w1 = time.time()
print(json.dumps({"path": path, "cores": round((c1 - c0) / (w1 - w0), 3),
                  "by_type": {k: round((b1.get(k, 0) - b0.get(k, 0)) / (w1 - w0), 3) for k in b1}}))
p.terminate()
try:
    p.wait(5)
except Exception:
    p.kill()
