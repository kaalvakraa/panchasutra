"""The CPU harness: the real engine, fed by a simulated Angel One stream for 520 stocks, on a shifted clock, with
what the app's screens ask for. It records the engine's processor use every second, how late prices reach the push
channel, and when each scan finished, and writes a JSON file and a Markdown summary per run.

    python -m ps.perfbench [--scenarios steady,scan,free,lab,hidden] [--secs 90] [--warm 20] [--out DIR]
                           [--seed DIR] [--stocks 520] [--exe PATH] [--compete] [--probe] [--compare A.json B.json]

Scenarios (each starts at the clock time shown, on a Tuesday, whatever the real time is):
    steady  12:00  broker stream, two screens' push channels (300 and 520 stocks), status every 3 s     (T1, T12)
    scan    14:59  as steady, across the 15:00 mark, where every intraday filter has a new candle       (T2)
    free    12:00  no broker (prices from stored bars), one push channel of 300 stocks                 (T9)
    lab     12:00  as steady, plus Market Lab's dashboard polling                                     (T6, engine side)
    hidden  12:00  no screens: the app minimised or in the tray, status every 30 s                    (T4, engine side)

--compete runs packaging/cpu_competitor.py (one busy process per logical processor) alone first and then during
the run, and reports how much of its speed it kept (T10, T13). --probe does the same with packaging/latency_probe.py
(T11). --compare checks that two runs built identical candles (T13).

Nothing here touches the internet: the engine runs with PANCHASUTRA_OFFLINE=1, and its data folder is a copy of a
seed made once (made-up prices for --stocks stocks, one end-of-day scan and the explanation models). psutil is used
when installed (it is in the CI and developer environments, not in the app).
"""
import argparse
import hashlib
import http.client
import json
import os
import pickle
import shutil
import socket
import sqlite3
import statistics
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
IST = ZoneInfo("Asia/Kolkata")
DAY = "2026-12-22"           # a Tuesday: the engine's clock is moved to it, so the real date does not matter
PREV = "2026-12-21"
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0      # CREATE_NO_WINDOW: no console windows pop up

SCENARIOS = {
    "steady": {"start": "12:00:00", "sse": [300, 520], "status": 3.0},
    "scan": {"start": "14:59:20", "sse": [300], "status": 3.0},
    "free": {"start": "12:00:00", "sse": [300], "status": 3.0, "free": True},
    "lab": {"start": "12:00:00", "sse": [300], "status": 3.0, "lab": True},
    "hidden": {"start": "12:00:00", "sse": [], "status": 30.0},
    "every1": {"start": "12:00:30", "sse": [300], "status": 3.0, "settings": {"intraday_every": 1}},   # part 4: a scan a minute
}


def syms(n):
    return [f"SB{i:04d}" for i in range(n)]


def pct(xs, q):
    xs = sorted(xs)
    if not xs:
        return None
    return xs[min(len(xs) - 1, int(round(q / 100 * (len(xs) - 1))))]


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


# ---------------------------------------------------------------- the seed (made once, copied for every run)

def make_seed(folder, n):
    """Runs in its own process, with PANCHASUTRA_DATA pointing at `folder` (see seed())."""
    from ps import clock
    clock.install()
    from sm import market as M
    from sx import market as MX
    for m in (M, MX):
        m._HOLI_MEM.update(days=set(), until=float("inf"))
    import pandas as pd
    from ps import data as D, scanner as SC, soak, store as S, xai as X
    names = syms(n)
    t = time.time()
    soak.seed_history(names, DAY)
    print(f"history for {n} stocks: {time.time() - t:.0f} s", flush=True)
    u = {"fno": names[:220], "cash": names, "fetched": time.time() + 10 ** 8}
    (D.DIR / "universe.json").write_text(json.dumps(u))
    D._UNIV_MEM.update(d=u, until=time.time() + 10 ** 9)
    (M.DATA / "brokers").mkdir(parents=True, exist_ok=True)
    (M.DATA / "brokers" / "nse.json").write_text(json.dumps({s: [str(100000 + i), ""] for i, s in enumerate(names)}))
    # made-up keys for the simulated stream (the engine never logs in: PANCHASUTRA_SIM_WS answers instead)
    (M.DATA / "settings.json").write_text(json.dumps({"mode": "angel", "angel": {
        "api_key": "test", "client_code": "test", "mpin": "0000", "totp_secret": "AAAAAAAAAAAAAAAA"}}))
    S.init()
    t = time.time()
    r = SC.scan("eod", save=True, now=pd.Timestamp(f"{PREV} 16:20", tz=M.IST), today=pd.Timestamp(PREV).date())
    print(f"end-of-day scan: {time.time() - t:.0f} s, {r.get('hits')} hits", flush=True)
    t = time.time()
    X.train_due(log=lambda m: None, force=True)
    print(f"explanation models: {time.time() - t:.0f} s", flush=True)
    (Path(folder) / "seed.json").write_text(json.dumps({"stocks": n, "day": DAY, "made": time.time()}))


def seed(folder, n):
    folder = Path(folder)
    try:
        if json.loads((folder / "seed.json").read_text()).get("stocks") == n:
            return folder
    except (OSError, ValueError):
        pass
    folder.mkdir(parents=True, exist_ok=True)
    print(f"making the test data ({n} stocks, a few minutes, once) in {folder}", flush=True)
    env = {**os.environ, "PANCHASUTRA_DATA": str(folder), "PANCHASUTRA_TEST": "1", "PANCHASUTRA_OFFLINE": "1"}
    subprocess.run([sys.executable, "-m", "ps.perfbench", "--make-seed", str(folder), "--stocks", str(n)],
                   cwd=ROOT, env=env, check=True, creationflags=NO_WINDOW)
    return folder


# ---------------------------------------------------------------- measuring a process tree

class CPU:
    """CPU-seconds used by a process and its children, sampled from outside."""
    def __init__(self, pid):
        self.pid = pid
        try:
            import psutil
            self.ps = psutil
        except ImportError:
            self.ps = None

    def seconds(self):
        if self.ps is None:
            return _cpu_seconds_win(self.pid) if sys.platform == "win32" else None
        try:
            p = self.ps.Process(self.pid)
            total = sum(p.cpu_times()[:2])
            for c in p.children(recursive=True):
                try:
                    total += sum(c.cpu_times()[:2])
                except self.ps.Error:
                    pass
            return total
        except self.ps.Error:
            return None

    def rss_mb(self):
        """Memory of the whole tree (a virtual environment's python.exe is a small launcher that starts the real one)."""
        if self.ps is None:
            return None
        try:
            p = self.ps.Process(self.pid)
            total = p.memory_info().rss
            for c in p.children(recursive=True):
                try:
                    total += c.memory_info().rss
                except self.ps.Error:
                    pass
            return total / 2 ** 20
        except self.ps.Error:
            return None


def _cpu_seconds_win(pid):
    import ctypes
    from ctypes import wintypes as W
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        a, b, c, d = W.FILETIME(), W.FILETIME(), W.FILETIME(), W.FILETIME()
        if not k.GetProcessTimes(h, ctypes.byref(a), ctypes.byref(b), ctypes.byref(c), ctypes.byref(d)):
            return None
        ft = lambda f: (f.dwHighDateTime << 32 | f.dwLowDateTime) / 1e7
        return ft(c) + ft(d)
    finally:
        k.CloseHandle(h)


# ---------------------------------------------------------------- what the app's screens ask for

class Clients:
    def __init__(self, port, token, offset):
        self.port, self.token, self.offset = port, token, offset
        self.stop = threading.Event()
        self.stats = {"push_msgs": 0, "push_bytes": 0, "gets": 0, "errors": 0}
        self.delay_recv, self.delay_exch = [], []
        self.measuring = False
        self.threads = []

    def _headers(self, extra=None):
        return {"X-Panchasutra-Token": self.token, **(extra or {})}

    def push(self, symbols):
        def run():
            while not self.stop.is_set():
                try:
                    c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
                    c.request("GET", "/api/ps/live/stream?symbols=" + ",".join(symbols), headers=self._headers({"Accept": "text/event-stream"}))
                    r = c.getresponse()
                    while not self.stop.is_set():
                        line = r.fp.readline()
                        if not line:
                            break
                        if not line.startswith(b"data:"):
                            continue
                        now = time.time() + self.offset
                        if self.measuring:
                            self.stats["push_msgs"] += 1
                            self.stats["push_bytes"] += len(line)
                            try:
                                for q in json.loads(line[5:]).get("quotes", {}).values():
                                    if q.get("recv"):
                                        self.delay_recv.append(now - float(q["recv"]))
                                        t = float(q.get("t") or 0)
                                        t = t / 1000 if t > 1e11 else t
                                        if t:
                                            self.delay_exch.append(now - t)
                            except ValueError:
                                pass
                except OSError:
                    self.stats["errors"] += 1
                    self.stop.wait(1)
        self.threads.append(threading.Thread(target=run, daemon=True))

    def poll(self, path, every):
        def run():
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
            while not self.stop.is_set():
                t = time.monotonic()
                try:
                    c.request("GET", path, headers=self._headers())
                    c.getresponse().read()
                    self.stats["gets"] += self.measuring
                except OSError:
                    self.stats["errors"] += 1
                    c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
                self.stop.wait(max(0.0, every - (time.monotonic() - t)))
        self.threads.append(threading.Thread(target=run, daemon=True))

    def start(self):
        for t in self.threads:
            t.start()


def helper(script, *args):
    return subprocess.Popen([sys.executable, str(ROOT / "packaging" / script), *map(str, args)], cwd=ROOT,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, creationflags=NO_WINDOW)


def helper_result(p, timeout=30):
    try:
        out, _ = p.communicate(timeout=timeout)
        return json.loads(out.strip().splitlines()[-1])
    except Exception:
        p.kill()
        return None


# ---------------------------------------------------------------- one run

def run(name, sc, seed_dir, out_dir, secs, warm, n, exe=None, compete=False, probe=False, keep=False):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    data = out_dir / f"data-{name}"
    if data.exists():
        shutil.rmtree(data)
    shutil.copytree(seed_dir, data)
    if sc.get("free"):
        (data / "settings.json").write_text(json.dumps({"mode": "free"}))
    if sc.get("settings"):                        # scan settings for this run (ps/settings.json)
        p = data / "ps" / "settings.json"
        cur = json.loads(p.read_text()) if p.exists() else {}
        p.write_text(json.dumps({**cur, **sc["settings"]}))
    res = {"scenario": name, "secs": secs, "warm": warm, "stocks": n, "machine": machine(), "exe": bool(exe)}
    if compete:
        p = helper("cpu_competitor.py", "--secs", 20)
        res["compete_alone"] = helper_result(p, 60)
    if probe:
        p = helper("latency_probe.py", "--secs", 20)
        res["probe_alone"] = helper_result(p, 60)

    start_real = time.time() // 1 + 3                       # the stream's schedule starts here...
    h, m, s = map(int, sc["start"].split(":"))
    target = datetime.fromisoformat(DAY).replace(hour=h, minute=m, second=s, tzinfo=IST).timestamp()
    offset = target - (start_real + warm)                   # ...so the clock reads sc["start"] when measuring starts
    ws_port, port = free_port(), free_port()
    sim = subprocess.Popen([sys.executable, str(ROOT / "tools" / "sim_ws_server.py"), "--port", str(ws_port), "--stocks", str(n),
                            "--offset", str(offset), "--start", str(start_real)], cwd=ROOT, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, creationflags=NO_WINDOW)
    env = {**os.environ, "PANCHASUTRA_DATA": str(data), "PANCHASUTRA_TEST": "1", "PANCHASUTRA_OFFLINE": "1",
           "PANCHASUTRA_CLOCK_OFFSET": repr(offset), "PANCHASUTRA_SIM_WS": f"ws://127.0.0.1:{ws_port}/"}
    cmd = [exe] if exe else [sys.executable, str(ROOT / "engine.py")]
    eng = subprocess.Popen(cmd + ["--port", str(port), "--parent-pid", str(os.getpid())], cwd=ROOT, env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    sim_lines, t0 = [], time.time()
    threading.Thread(target=lambda: [sim_lines.append((time.time(), ln.strip())) for ln in sim.stdout], daemon=True).start()
    try:
        token = None
        for _ in range(240):
            try:
                info = json.loads((data / "engine.json").read_text())
                if info.get("stage") == "Ready":
                    token, port = info["token"], info["port"]
                    break
            except (OSError, ValueError, KeyError):
                pass
            if eng.poll() is not None:
                raise RuntimeError(f"the engine stopped at start-up (exit {eng.returncode}); see {data / 'engine.log'}")
            time.sleep(0.5)
        if not token:
            raise RuntimeError("the engine did not start within 2 minutes")
        res["started_s"] = round(time.time() - (start_real - 3), 1)
        cl = Clients(port, token, offset)
        for k in sc["sse"]:
            cl.push(syms(n)[:k])
        cl.poll("/api/ps/status", sc["status"])
        if sc.get("lab"):
            cl.poll("/api/sm/live", 4.0)
            cl.poll("/api/tick?syms=" + ",".join(syms(n)[:60]), 1.0)
            cl.poll("/api/lab/swing", 30.0)
        cl.start()
        cpu = CPU(eng.pid)
        time.sleep(max(0.0, start_real + warm - time.time()))
        cl.measuring = True
        helpers = {}
        if compete:
            helpers["compete"] = helper("cpu_competitor.py", "--secs", max(10, secs - 5))
        if probe:
            helpers["probe"] = helper("latency_probe.py", "--secs", max(10, secs - 5))
        samples, last, t_last = [], cpu.seconds(), time.time()
        t0 = t_last
        while time.time() - t0 < secs:
            time.sleep(1.0)
            c, t = cpu.seconds(), time.time()
            if c is not None and last is not None:
                samples.append([round(t - t0, 2), round((c - last) / (t - t_last), 3), cpu.rss_mb()])
            last, t_last = c, t
        cl.measuring = False
        for k, p in helpers.items():
            res[k] = helper_result(p, 60)
        cores = [x[1] for x in samples]
        win5 = [sum(cores[i:i + 5]) / 5 for i in range(max(0, len(cores) - 4))]
        sent = [(t, int(ln.split()[1])) for t, ln in sim_lines if ln.startswith("sent ")]
        in_win = [x for x in sent if t0 <= x[0] <= t0 + secs]
        res.update({
            "offset": offset, "samples": samples,
            "engine": {"mean": _r(statistics.mean(cores)) if cores else None, "median": _r(pct(cores, 50)),
                       "p95": _r(pct(cores, 95)), "max": _r(max(cores, default=None)), "max_5s": _r(max(win5, default=None)),
                       "rss_mb": _r(max((x[2] or 0 for x in samples), default=None), 0)},
            "ticks_per_s": _r((in_win[-1][1] - in_win[0][1]) / (in_win[-1][0] - in_win[0][0]), 0) if len(in_win) > 1 else None,
            "push": {"msgs_per_s": _r(cl.stats["push_msgs"] / secs, 1), "kb_per_s": _r(cl.stats["push_bytes"] / secs / 1024, 1),
                     "delay_recv_p50": _r(pct(cl.delay_recv, 50)), "delay_recv_p95": _r(pct(cl.delay_recv, 95)),
                     "delay_exch_p50": _r(pct(cl.delay_exch, 50)), "delay_exch_p95": _r(pct(cl.delay_exch, 95)),
                     "prices": len(cl.delay_recv)},
            "client_errors": cl.stats["errors"],
        })
        try:                                       # the engine's own accounting per job (CPU against wall time)
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            c.request("GET", "/api/ps/perf", headers={"X-Panchasutra-Token": token})
            res["jobs"] = json.loads(c.getresponse().read()).get("jobs")
        except (OSError, ValueError):
            res["jobs"] = None
        cl.stop.set()
        time.sleep(1.5 if not keep else 0)
    finally:
        for p in (eng, sim):
            if p.poll() is None:
                p.terminate()
        for p in (eng, sim):
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
    res["scans"] = scans(data, offset, t0, secs)
    res["candles"] = candle_digest(data)
    (out_dir / f"{name}.json").write_text(json.dumps(res, indent=1))
    if not keep:
        shutil.rmtree(data, ignore_errors=True)
    return res


def _r(x, d=3):
    return None if x is None else round(x, d)


def scans(data, offset, t0, secs):
    """The scans that ran while measuring: kind, the clock time they started, how long they took, and how long after
    their 5-minute mark they finished."""
    try:
        con = sqlite3.connect(data / "ps" / "panchasutra.db")
        rows = con.execute("SELECT kind, started, finished, n_hits, note FROM scans WHERE started >= ? ORDER BY started",
                           (t0 + offset - 60,)).fetchall()
        con.close()
    except sqlite3.Error:
        return []
    out = []
    for kind, a, b, hits, note in rows:
        at = datetime.fromtimestamp(a, IST)
        mark = at.replace(second=0, microsecond=0) - timedelta(minutes=at.minute % 5)
        out.append({"kind": kind, "started": at.strftime("%H:%M:%S"), "took_s": _r((b or a) - a, 1),
                    "done_after_mark_s": _r((b or a) - mark.timestamp(), 1), "hits": hits, "note": note})
    return out


def candle_digest(data):
    """A fingerprint of every finished 1-minute candle the engine saved: {minute (HH:MM): sha1 of all stocks' bars}."""
    d = {}
    try:
        d = pickle.loads((data / "ps" / "live" / f"{DAY}.pkl").read_bytes())["bars"]
    except (OSError, KeyError, pickle.UnpicklingError, EOFError):
        pass
    try:                                       # minutes saved since the snapshot (v0.3 saves only what changed)
        with open(data / "ps" / "live" / f"{DAY}.log", "rb") as f:
            while True:
                try:
                    rec = pickle.load(f)
                except EOFError:
                    break
                for sym, rows in rec.get("bars", {}).items():
                    d.setdefault(sym, {}).update(rows)
    except (OSError, pickle.UnpicklingError):
        pass
    if not d:
        return {}
    by_min = {}
    for sym, bars in d.items():
        for m, bar in bars.items():
            by_min.setdefault(int(m), []).append((sym, [round(float(x), 4) for x in bar]))
    out = {}
    for m in sorted(by_min)[:-1]:                      # the newest minute may still have been forming
        out[datetime.fromtimestamp(m, IST).strftime("%H:%M")] = hashlib.sha1(json.dumps(sorted(by_min[m])).encode()).hexdigest()[:12]
    return out


def compare(a, b):
    """Minutes that both runs finished: how many have identical candles for every stock."""
    da, db = json.loads(Path(a).read_text())["candles"], json.loads(Path(b).read_text())["candles"]
    both = sorted(set(da) & set(db))
    if len(both) > 2:
        both = both[1:-1]                             # each run joined and left the stream mid-minute
    same = [m for m in both if da[m] == db[m]]
    return {"minutes": len(both), "identical": len(same), "different": [m for m in both if da[m] != db[m]]}


def machine():
    out = {"os": sys.platform, "python": sys.version.split()[0], "logical": os.cpu_count()}
    try:
        import psutil
        out["physical"] = psutil.cpu_count(logical=False)
        out["ram_gb"] = round(psutil.virtual_memory().total / 2 ** 30, 1)
    except ImportError:
        pass
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                out["cpu"] = winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
        except OSError:
            pass
    out["ci"] = bool(os.environ.get("GITHUB_ACTIONS"))
    return out


def markdown(results):
    rows = ["| Run | Engine mean | median | p95 (1 s) | max (5 s) | Ticks/s | Push msgs/s | Push KB/s | Receipt→push p50 / p95 | Scans (took · done after mark) |",
            "|---|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        e, p = r.get("engine") or {}, r.get("push") or {}
        sc = "; ".join(f"{x['kind']} {x['started']}: {x['took_s']} s · +{x['done_after_mark_s']} s" for x in r.get("scans", [])) or "none"
        d = f"{p.get('delay_recv_p50')} / {p.get('delay_recv_p95')} s" if p.get("prices") else "–"
        rows.append(f"| {r['scenario']} | {e.get('mean')} | {e.get('median')} | {e.get('p95')} | {e.get('max_5s')} | {r.get('ticks_per_s')} | "
                    f"{p.get('msgs_per_s')} | {p.get('kb_per_s')} | {d} | {sc} |")
    extra = []
    for r in results:
        for k in ("compete", "probe"):
            if r.get(k) and r.get(k + "_alone"):
                a, b = r[k + "_alone"], r[k]
                if k == "compete":
                    extra.append(f"- {r['scenario']}: the competing program kept {100 * b['ops_per_s'] / a['ops_per_s']:.0f}% of its speed "
                                 f"({b['ops_per_s']:.0f} against {a['ops_per_s']:.0f} operations a second alone).")
                else:
                    extra.append(f"- {r['scenario']}: latency probe p99 {b['p99_ms']:.1f} ms against {a['p99_ms']:.1f} ms alone "
                                 f"(max {b['max_ms']:.1f} / {a['max_ms']:.1f} ms).")
    m = results[0]["machine"] if results else {}
    head = (f"Machine: {m.get('cpu', '?')}, {m.get('physical', '?')} cores / {m.get('logical', '?')} logical, "
            f"{m.get('ram_gb', '?')} GB, {'GitHub runner' if m.get('ci') else 'not a CI runner'}; Python {m.get('python')}. "
            f"Cores = CPU-seconds per second of the engine process (1.0 = one logical processor fully busy).")
    return "\n".join([head, "", *rows, "", *extra])


def main(argv=None):
    ap = argparse.ArgumentParser(description="Panchasutra CPU harness")
    ap.add_argument("--scenarios", default="steady,scan,free,hidden")
    ap.add_argument("--secs", type=float, default=90)
    ap.add_argument("--warm", type=float, default=20)
    ap.add_argument("--stocks", type=int, default=520)
    ap.add_argument("--out", default=str(ROOT / "data" / "perfbench"))
    ap.add_argument("--seed", default=None, help="folder for the seed (default: OUT/seed-STOCKS)")
    ap.add_argument("--exe", default=None, help="the built panchasutra-engine.exe instead of engine.py")
    ap.add_argument("--compete", action="store_true")
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--keep", action="store_true", help="keep each run's data folder")
    ap.add_argument("--label", default="", help="added to the output file names")
    ap.add_argument("--compare", nargs=2, metavar=("A", "B"))
    ap.add_argument("--make-seed", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.make_seed:
        return make_seed(a.make_seed, a.stocks)
    if a.compare:
        print(json.dumps(compare(*a.compare)))
        return 0
    sd = seed(a.seed or Path(a.out) / f"seed-{a.stocks}", a.stocks)
    results = []
    for name in [x for x in a.scenarios.split(",") if x]:
        print(f"{name}: running {a.secs:.0f} s after {a.warm:.0f} s of warm-up", flush=True)
        r = run(name + (f"-{a.label}" if a.label else ""), SCENARIOS[name], sd, a.out, a.secs, a.warm, a.stocks,
                exe=a.exe, compete=a.compete, probe=a.probe, keep=a.keep)
        r["scenario"] = name
        print(f"{name}: engine mean {r['engine']['mean']} cores, p95 {r['engine']['p95']}, ticks/s {r['ticks_per_s']}", flush=True)
        results.append(r)
    md = markdown(results)
    (Path(a.out) / f"summary{('-' + a.label) if a.label else ''}.md").write_text(md, encoding="utf-8")
    enc = sys.stdout.encoding or "utf-8"
    print(md.encode(enc, "replace").decode(enc))
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
