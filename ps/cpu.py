"""How much of the computer the engine takes, and when (docs/perf/cpu-architecture.md).

The engine is a background service: it runs below the priority of the programs you are using (and of the app's own
window) for the whole process, so when the PC is busy they get the processor first and the engine takes what they
leave. All its threads are equal: a lowered thread holding Python's lock would stall the live feed. Correctness does
not depend on speed: candles close by the exchange's time (ps/feed/candles.py, ps/live.py), so a slower engine gives
later results, never different ones.

Windows calls are made with ctypes and are no-ops elsewhere. Keep this module free of heavy imports: engine.py
calls boot() before anything loads numpy."""
import ctypes
import os
import sys
import threading

WIN = sys.platform == "win32"
BELOW_NORMAL_PRIORITY_CLASS, NORMAL_PRIORITY_CLASS, IDLE_PRIORITY_CLASS = 0x00004000, 0x00000020, 0x00000040
ProcessPowerThrottling = 4                      # PROCESS_INFORMATION_CLASS
EXECUTION_SPEED, IGNORE_TIMER_RESOLUTION = 0x1, 0x4
JobObjectCpuRateControlInformation = 15
CPU_RATE_ENABLE, CPU_RATE_HARD_CAP = 0x1, 0x4
BLAS_VARS = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS",
             "NUMEXPR_MAX_THREADS", "GOTO_NUM_THREADS")
STATE = {"priority": None, "eco_qos": None, "job": False, "cap": None, "blas": None}


def cap_threads():
    """One thread for numpy's maths libraries (PANCHASUTRA_BLAS_THREADS to change it). Forced rather than defaulted,
    so a user-wide OMP_NUM_THREADS cannot win. Must run before numpy is first imported (packaging/rthook_threads.py
    does it in the built app, engine.py again for runs from source)."""
    n = os.environ.get("PANCHASUTRA_BLAS_THREADS", "1").strip() or "1"
    if not n.isdigit() or int(n) < 1:
        n = "1"
    for k in BLAS_VARS:
        os.environ[k] = n
    STATE["blas"] = int(n)
    return int(n)


class _THROTTLE(ctypes.Structure):              # PROCESS_POWER_THROTTLING_STATE
    _fields_ = [("Version", ctypes.c_ulong), ("ControlMask", ctypes.c_ulong), ("StateMask", ctypes.c_ulong)]


class _CPU_RATE(ctypes.Structure):              # JOBOBJECT_CPU_RATE_CONTROL_INFORMATION
    _fields_ = [("ControlFlags", ctypes.c_ulong), ("CpuRate", ctypes.c_ulong)]   # 1/100 % of the whole machine


_k32 = None


def _kernel32():
    global _k32
    if _k32 is None and WIN:
        from ctypes import wintypes as W
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        for name, res, args in (
                ("GetCurrentProcess", W.HANDLE, []), ("GetCurrentThread", W.HANDLE, []),
                ("SetPriorityClass", W.BOOL, [W.HANDLE, W.DWORD]), ("GetPriorityClass", W.DWORD, [W.HANDLE]),
                ("SetProcessInformation", W.BOOL, [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD]),
                ("SetThreadDescription", ctypes.c_long, [W.HANDLE, W.LPCWSTR]),
                ("CreateJobObjectW", W.HANDLE, [ctypes.c_void_p, W.LPCWSTR]),
                ("AssignProcessToJobObject", W.BOOL, [W.HANDLE, W.HANDLE]),
                ("SetInformationJobObject", W.BOOL, [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD])):
            f = getattr(k, name, None)
            if f is not None:
                f.restype, f.argtypes = res, args
        _k32 = k
    return _k32


def priority(cls=BELOW_NORMAL_PRIORITY_CLASS):
    """The whole process's priority class. True when Windows accepted it (always False elsewhere, where the engine
    lowers itself with nice(5) instead)."""
    if not WIN:
        try:
            os.nice(5)
            STATE["priority"] = "nice+5"
        except (OSError, AttributeError):
            pass
        return False
    k = _kernel32()
    ok = bool(k.SetPriorityClass(k.GetCurrentProcess(), cls))
    if ok:
        STATE["priority"] = {BELOW_NORMAL_PRIORITY_CLASS: "below normal", NORMAL_PRIORITY_CLASS: "normal",
                             IDLE_PRIORITY_CLASS: "idle"}.get(cls, hex(cls))
    return ok


def priority_class():
    if not WIN:
        return None
    k = _kernel32()
    return int(k.GetPriorityClass(k.GetCurrentProcess()))


def eco_qos(state):
    """Windows 11 efficiency mode for the engine. True: on (lower clock speed, efficiency cores); False: explicitly
    off (the feed must not be slowed while you watch prices); None: let Windows decide."""
    if not WIN:
        return False
    k = _kernel32()
    mask = 0 if state is None else EXECUTION_SPEED | IGNORE_TIMER_RESOLUTION
    st = _THROTTLE(1, mask, mask if state else 0)
    ok = bool(k.SetProcessInformation(k.GetCurrentProcess(), ProcessPowerThrottling, ctypes.byref(st), ctypes.sizeof(st)))
    if ok:
        STATE["eco_qos"] = state
    return ok


def name_thread(text):
    """A name for the current thread, seen in Process Explorer and used to sort CPU by kind of work."""
    try:
        threading.current_thread().name = text
    except Exception:
        pass
    k = _kernel32()
    if k is not None and getattr(k, "SetThreadDescription", None) is not None:
        try:
            k.SetThreadDescription(k.GetCurrentThread(), text)
        except Exception:
            pass


class Job:
    """The engine's own Windows job object. No limit is set until the watchdog's last step (cap())."""
    def __init__(self):
        self.h, self.ok = None, False
        k = _kernel32()
        if k is None:
            return
        self.h = k.CreateJobObjectW(None, None)
        self.ok = bool(self.h) and bool(k.AssignProcessToJobObject(self.h, k.GetCurrentProcess()))

    def cap(self, percent_of_machine):
        """A hard cap on the whole engine's CPU, in percent of the machine (all logical processors = 100); None
        removes it. Only the watchdog's last step uses it: while the cap bites, the live feed waits too."""
        if not self.ok:
            return False
        info = _CPU_RATE(0, 0) if percent_of_machine is None else \
            _CPU_RATE(CPU_RATE_ENABLE | CPU_RATE_HARD_CAP, max(1, min(10000, int(percent_of_machine * 100))))
        ok = bool(_kernel32().SetInformationJobObject(self.h, JobObjectCpuRateControlInformation, ctypes.byref(info), ctypes.sizeof(info)))
        if ok:
            STATE["cap"] = percent_of_machine
        return ok


JOB = None

# ---------------------------------------------------------------- jobs, and when background work may run

STATS = {}          # job name -> {"cls", "runs", "cpu_s", "wall_s", "last_ms", "max_ms"} (GET /api/ps/perf)
CLASSES = ("realtime", "interactive", "periodic", "background")
# Share of wall time a batch job may compute, per performance mode (the rest it sleeps, holding no lock, so the live
# feed and the screens' requests run in between). Real-time work is never held back; interactive work pauses both.
DUTY = {"light": {"periodic": 0.35, "background": 0.15}, "balanced": {"periodic": 0.60, "background": 0.35},
        "full": {"periodic": 1.0, "background": 1.0}}
SLICE = 0.02                    # seconds of work between two looks at the gate
INTERACTIVE_PAUSE = 2.0         # a request from the screen pauses batch work for at most this long
POLICY = {"mode": None}         # the mode in effect (the watchdog and battery saver may set a lower one than chosen)
INTERACTIVE = {"n": 0}
_COUNT = threading.Lock()       # two requests ending at once must both be counted: one lost would hold batch work back for good
_SLOT = threading.Condition()
_SLOTS = {"busy": 0, "periodic_waiting": 0}
_LOCAL = threading.local()


def mode():
    """The performance mode in effect: light, balanced (the default) or full. Battery saver makes it Light (a
    setting), and the watchdog may have stepped it down for a while (POLICY["mode"])."""
    if POLICY["mode"]:
        return POLICY["mode"]
    if POLICY.get("saver"):
        try:
            from . import scanner as SC
            if SC.settings().get("perf_battery_light", True):
                return "light"
        except Exception:
            return "light"
    try:
        from . import scanner as SC
        m = SC.settings().get("performance", "balanced")
    except Exception:
        m = "balanced"
    return m if m in DUTY else "balanced"


def slots():
    return 2 if mode() == "full" else 1


class interactive:
    """Around a request from the screen: batch work steps aside for it (at most 2 s)."""
    def __enter__(self):
        with _COUNT:
            INTERACTIVE["n"] += 1
        return self

    def __exit__(self, *exc):
        with _COUNT:
            INTERACTIVE["n"] = max(0, INTERACTIVE["n"] - 1)
        return False


class Cancelled(Exception):
    pass


class job:
    """A piece of batch work:  with cpu.job("scan.intraday", "periodic") as j: for x in items: j.gate(); ...

    Periodic and background jobs share one slot (two in Full), periodic first. Inside, gate() between items keeps
    the job to its duty cycle (DUTY), steps aside while the screen is waiting for an answer, and lets a waiting
    periodic job go before a background one. CPU and wall time are counted per name for GET /api/ps/perf. A job
    started inside another one on the same thread shares its slot."""
    def __init__(self, name, cls="periodic", full_speed=False, duty=0.0):
        assert cls in CLASSES, cls
        self.name, self.cls = name, cls
        self.full_speed = full_speed          # scans: on time matters more than a flat processor graph (no duty cycle)
        self.nested = False
        self.duty = duty                      # at least this share of the time (something you wait for in market hours)

    def _take(self):
        with _SLOT:
            if self.cls == "periodic":
                _SLOTS["periodic_waiting"] += 1
            try:
                while _SLOTS["busy"] >= slots() or (self.cls == "background" and _SLOTS["periodic_waiting"]):
                    _SLOT.wait(1.0)
                _SLOTS["busy"] += 1
            finally:
                if self.cls == "periodic":
                    _SLOTS["periodic_waiting"] -= 1

    def _give(self):
        with _SLOT:
            _SLOTS["busy"] = max(0, _SLOTS["busy"] - 1)
            _SLOT.notify_all()

    def __enter__(self):
        import time
        depth = getattr(_LOCAL, "depth", 0)
        self.nested = depth > 0
        _LOCAL.depth = depth + 1
        if not self.nested and self.cls in ("periodic", "background"):
            self._take()
        self.t0, self.c0 = time.perf_counter(), time.thread_time()
        self.mark = self.t0
        self._outer = getattr(_LOCAL, "job", None)
        if self._outer is None:
            _LOCAL.job = self
        self._old = threading.current_thread().name
        if not self.nested:
            name_thread(f"ps:job:{self.name}")
        return self

    def gate(self):
        """Between two items of work. Cheap when there is nothing to do (a clock read)."""
        import time
        if self.cls not in ("periodic", "background"):
            return
        now = time.perf_counter()
        ran = now - self.mark
        if ran < SLICE:
            return
        d = 1.0 if self.full_speed else max(self.duty, DUTY[mode()][self.cls])
        if d < 1.0:
            time.sleep(ran * (1 - d) / d)
        t = time.perf_counter()
        while INTERACTIVE["n"] and time.perf_counter() - t < INTERACTIVE_PAUSE:
            time.sleep(0.05)
        self.paused = getattr(self, "paused", 0.0) + (time.perf_counter() - t)
        if self.cls == "background" and not self.nested and _SLOTS["periodic_waiting"]:
            self._give()                         # a scan is due: it goes first, this resumes after it
            self._take()
        self.mark = time.perf_counter()

    def __exit__(self, *exc):
        import time
        wall, cpu_s = time.perf_counter() - self.t0, time.thread_time() - self.c0
        _LOCAL.depth = max(0, getattr(_LOCAL, "depth", 1) - 1)
        if getattr(_LOCAL, "job", None) is self:
            _LOCAL.job = self._outer
        if not self.nested and self.cls in ("periodic", "background"):
            self._give()
        s = STATS.setdefault(self.name, {"cls": self.cls, "runs": 0, "cpu_s": 0.0, "wall_s": 0.0, "last_ms": 0, "max_ms": 0})
        s["runs"] += 1
        s["cpu_s"] = round(s["cpu_s"] + cpu_s, 3)
        s["wall_s"] = round(s["wall_s"] + wall, 3)
        s["last_ms"] = int(cpu_s * 1000)
        s["max_ms"] = max(s["max_ms"], s["last_ms"])
        s["paused_s"] = round(s.get("paused_s", 0.0) + getattr(self, "paused", 0.0), 3)   # stepped aside for the screen
        if not self.nested:
            try:
                threading.current_thread().name = self._old
            except Exception:
                pass
        return False


def gate():
    """gate() for code that may or may not run inside a job (a scan called from a test runs without one)."""
    j = getattr(_LOCAL, "job", None)
    if j is not None:
        j.gate()


def idle_seconds():
    """How long since your last key press or mouse move (Windows; None elsewhere)."""
    if not WIN:
        return None
    from ctypes import wintypes as W

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", W.UINT), ("dwTime", W.DWORD)]
    li = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li)):
        return None
    now = ctypes.windll.kernel32.GetTickCount() & 0xFFFFFFFF
    return ((now - li.dwTime) & 0xFFFFFFFF) / 1000.0


_SYS = {"last": None, "busy": None}


def _system_times():
    if not WIN:
        try:
            with open("/proc/stat") as f:
                v = [int(x) for x in f.readline().split()[1:]]
            return v[3] + v[4], sum(v)
        except OSError:
            return None
    from ctypes import wintypes as W
    i, k, u = W.FILETIME(), W.FILETIME(), W.FILETIME()
    if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(i), ctypes.byref(k), ctypes.byref(u)):
        return None
    ft = lambda f: f.dwHighDateTime << 32 | f.dwLowDateTime
    return ft(i), ft(k) + ft(u)                      # kernel time includes idle time


def system_busy():
    """The share of the whole machine in use since the last call (0..1), or None the first time."""
    t = _system_times()
    if t is None:
        return None
    last, _SYS["last"] = _SYS["last"], t
    if last is None or t[1] <= last[1]:
        return _SYS["busy"]
    _SYS["busy"] = max(0.0, min(1.0, 1 - (t[0] - last[0]) / (t[1] - last[1])))
    return _SYS["busy"]


IDLE_S, IDLE_BUSY = 180, 0.40
BG_FROM, BG_UNTIL = (15, 35), (9, 10)


def background_allowed(explicit=False, now=None, mode=None):
    """May training, deep backfills and the swing scan run now? Yes after 15:35 IST (and before 09:10), on days the
    market is shut, in the Full performance mode, when asked ("Train now"), or when you have been away from the
    keyboard for 3 minutes and the computer is less than 40% busy. Never in market hours otherwise."""
    if explicit:
        return True
    try:
        from sm import market as M
        now = now or M.now_ist()
        if not M.is_trading_day(now.date()):
            return True
        mins = now.hour * 60 + now.minute
        if mins >= BG_FROM[0] * 60 + BG_FROM[1] or mins < BG_UNTIL[0] * 60 + BG_UNTIL[1]:
            return True
    except Exception:
        return True
    if mode is None:
        try:
            from . import scanner as SC
            mode = SC.settings().get("performance", "balanced")
        except Exception:
            mode = "balanced"
    if mode == "full":
        return True
    idle, busy = idle_seconds(), system_busy()
    return idle is not None and idle >= IDLE_S and busy is not None and busy < IDLE_BUSY


def market_hours(now=None):
    """09:10 to 15:35 IST on a trading day: when the live feed matters most."""
    try:
        from sm import market as M
        now = now or M.now_ist()
        m = now.hour * 60 + now.minute
        return M.is_trading_day(now.date()) and 9 * 60 + 10 <= m < 15 * 60 + 35
    except Exception:
        return False


def eco_policy(ui, now=None, mode_=None):
    """Efficiency mode for the engine (design D3): on while the app is hidden or the market is shut (scans and
    training then take a little longer, using less power and heat); explicitly off while you are watching prices in
    market hours, so the feed is never slowed then; always off in Full."""
    if (mode_ or mode()) == "full":
        return False
    shown = ui in ("visible", "unfocused")
    return not (shown and market_hours(now))


def apply_eco(ui=None):
    ui = ui or STATE.get("ui") or "visible"
    STATE["ui"] = ui
    want = eco_policy(ui)
    if STATE["eco_qos"] != want:
        eco_qos(want)
    return want


# ---------------------------------------------------------------- the watchdog (design section 4.2)

ORDER = ("full", "balanced", "light", "light+cap")
# mode in effect -> (share of the machine, cores, seconds): step down when the app stays at or above the smaller of
# the two for that long. Balanced also steps down when the whole PC is 90% busy for 30 s while the app takes at
# least min(15%, 0.6 core): someone else needs the machine.
TRIGGER = {"full": (0.60, 3.0, 120), "balanced": (0.35, 1.5, 60), "light": (0.20, 0.8, 60)}
BUSY_PC, BUSY_FOR, BUSY_APP = 0.90, 30, (0.15, 0.6)
HOLD_S = 600                 # at least 10 minutes at each level, and 10 quiet minutes before stepping back up
GRACE_S = 300                # nothing in the first 5 minutes after start
WD = {"step": None, "since": 0.0, "until": None, "pinned_day": None, "samples": [], "why": "", "started": None,
      "last": {}, "hold_down": False}


class _Sampler:
    """CPU of the engine, the app window and its WebView2 processes, and of the whole PC, once a second."""
    def __init__(self, parent=None):
        self.parent, self.last, self.handles, self.tree, self.tree_at = parent, {}, {}, {}, 0.0
        self.logical = os.cpu_count() or 1

    def _proc_seconds(self, pid):
        if not WIN:
            return None
        from ctypes import wintypes as W
        k = ctypes.windll.kernel32
        h = self.handles.get(pid)
        if h is None:
            h = k.OpenProcess(0x1000, False, pid)            # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return None
            self.handles[pid] = h
        a, b, c, d = W.FILETIME(), W.FILETIME(), W.FILETIME(), W.FILETIME()
        if not k.GetProcessTimes(h, ctypes.byref(a), ctypes.byref(b), ctypes.byref(c), ctypes.byref(d)):
            k.CloseHandle(h)
            self.handles.pop(pid, None)
            return None
        ft = lambda f: (f.dwHighDateTime << 32 | f.dwLowDateTime) / 1e7
        return ft(c) + ft(d)

    def _webviews(self):
        """msedgewebview2.exe processes under the app window, read again every 5 s (Toolhelp32)."""
        import time
        if not WIN or not self.parent:
            return []
        if time.time() - self.tree_at < 5:
            return list(self.tree)
        self.tree_at = time.time()
        from ctypes import wintypes as W

        class PE(ctypes.Structure):
            _fields_ = [("dwSize", W.DWORD), ("cntUsage", W.DWORD), ("th32ProcessID", W.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                        ("th32ModuleID", W.DWORD), ("cntThreads", W.DWORD), ("th32ParentProcessID", W.DWORD),
                        ("pcPriClassBase", ctypes.c_long), ("dwFlags", W.DWORD), ("szExeFile", ctypes.c_wchar * 260)]
        k = ctypes.windll.kernel32
        snap = k.CreateToolhelp32Snapshot(0x2, 0)
        kids, names = {}, {}
        try:
            e = PE()
            e.dwSize = ctypes.sizeof(PE)
            ok = k.Process32FirstW(snap, ctypes.byref(e))
            while ok:
                kids.setdefault(e.th32ParentProcessID, []).append(e.th32ProcessID)
                names[e.th32ProcessID] = e.szExeFile.lower()
                ok = k.Process32NextW(snap, ctypes.byref(e))
        finally:
            k.CloseHandle(snap)
        out, todo = [], list(kids.get(self.parent, []))
        while todo:
            p = todo.pop()
            if names.get(p) == "msedgewebview2.exe":
                out.append(p)
            todo += kids.get(p, [])
        for pid in [p for p in self.handles if p not in out and p != self.parent]:
            k.CloseHandle(self.handles.pop(pid))
        self.tree = set(out)
        return out

    def sample(self):
        """{engine, ui, webview, app, system} in cores since the last call (None the first time)."""
        import time
        now = time.perf_counter()
        t = os.times()
        cur = {"engine": t.user + t.system}
        if self.parent:
            cur["ui"] = self._proc_seconds(self.parent)
            cur["webview"] = sum(x for x in (self._proc_seconds(p) for p in self._webviews()) if x is not None)
        busy = system_busy()
        prev, self.last = self.last, {"t": now, **cur}
        if not prev:
            return None
        dt = max(1e-3, now - prev["t"])
        out = {k: max(0.0, (cur[k] - prev[k]) / dt) for k in cur if cur.get(k) is not None and prev.get(k) is not None}
        out["app"] = sum(out.get(k, 0.0) for k in ("engine", "ui", "webview"))
        out["system"] = busy * self.logical if busy is not None else None
        return out


def _threshold(m, logical):
    share, cores, secs = TRIGGER[m]
    return min(share * logical, cores), secs


def decide(samples, current, chosen, logical, now, ui="visible", engine_cores=None):
    """One look at the last samples (newest last, one a second): the level to be at, and why. Steps down one level
    at a time, never above the level you chose, and back up only after 10 quiet minutes at the lower level."""
    lvl = current if current in ORDER else chosen
    if lvl != chosen and WD["since"] and now - WD["since"] < HOLD_S:
        return lvl, ""                                # at least 10 minutes at each level
    if lvl in TRIGGER:
        limit, secs = _threshold(lvl, logical)
        win = samples[-secs:]
        if len(win) >= secs and all(x.get("app", 0) >= limit for x in win) and (lvl != "light" or ui in ("visible", "unfocused")):
            return ORDER[ORDER.index(lvl) + 1], f"the app used {sum(x['app'] for x in win) / len(win):.2f} cores for {secs} s"
        if lvl == "balanced":
            share, cores = BUSY_APP
            w = samples[-BUSY_FOR:]
            if (len(w) >= BUSY_FOR and all((x.get("system") or 0) >= BUSY_PC * logical for x in w)
                    and all(x.get("app", 0) >= min(share * logical, cores) for x in w)):
                return "light", f"the computer was {BUSY_PC:.0%} busy for {BUSY_FOR} s and the app took a share of it"
    if lvl != chosen:
        up = ORDER[ORDER.index(lvl) - 1]
        ref = up if up in TRIGGER else "light"
        limit, _ = _threshold(ref, logical)
        quiet = samples[-HOLD_S:]
        if len(quiet) >= HOLD_S * 0.9 and all(x.get("app", 0) < limit / 2 for x in quiet):
            return up, "the app has been quiet for 10 minutes"
    return lvl, ""


def watchdog(parent=None, log=print, stop=None):
    """The watchdog thread: once a second, the app's CPU; steps the performance mode down when it stays too high
    (logged in Health, with Undo), and back up when it has been quiet. Also keeps the efficiency mode right as the
    market opens and closes."""
    import time
    name_thread("ps:rt:watchdog")
    from . import clock
    if clock.TEST and os.environ.get("PANCHASUTRA_WATCH_PARENT") != "1":
        parent = None                                # the CPU harness is not the app window: count the engine only
    smp = _Sampler(parent)
    WD["started"] = time.time()
    last_eco = 0.0
    while not (stop and stop.is_set()):
        time.sleep(1.0)
        try:
            x = smp.sample()
            if time.time() - last_eco >= 60:
                last_eco = time.time()
                apply_eco()
            feed_guard(log)
            if x is None:
                continue
            WD["last"] = x
            WD["samples"].append(x)
            del WD["samples"][:-HOLD_S - 5]
            step_once(log, smp.logical)
        except Exception as e:                       # the watchdog must never take the engine down
            log(f"processor watchdog: {e}")


LAG = {"behind": 0, "ok": 0, "raised": False}
LAG_UP_S, LAG_DOWN_S = 5.0, 1.0       # the live feed this far behind: normal priority; caught up for 60 s: below normal again


def feed_lag(now=None):
    """How far the live bars lag the clock (seconds), in market hours with a live broker; None otherwise."""
    import time
    try:
        from . import live as LIVE
        if not (market_hours() and LIVE.active()):
            return None
        wm = LIVE.watermark()
        return (now or time.time()) - wm if wm else None
    except Exception:
        return None


def feed_guard(log=print, lag=None):
    """The safety valve found by the harness (T13): below normal priority, a PC whose every core is busy with other
    programs starves the engine until the live feed falls a minute behind. While the feed lags more than 5 s for 3 s in
    a row in market hours, the engine runs at normal priority; once it has kept up for a minute, below normal again.
    Correctness never depended on it (candles close by the feed's own clock), freshness does."""
    lag = feed_lag() if lag is None else lag
    if lag is not None and lag > LAG_UP_S:
        LAG["behind"] += 1
        LAG["ok"] = 0
    elif lag is None or lag < LAG_DOWN_S:
        LAG["ok"] += 1
        LAG["behind"] = 0
    if not LAG["raised"] and LAG["behind"] >= 3:
        if priority(NORMAL_PRIORITY_CLASS) or not WIN:
            LAG["raised"] = True
            log(f"processor: the live feed is {lag:.0f} s behind (the PC is busy): normal priority until it has caught up")
    elif LAG["raised"] and LAG["ok"] >= 60:
        priority(BELOW_NORMAL_PRIORITY_CLASS)
        LAG["raised"] = False
        log("processor: the live feed has caught up: below normal priority again")
    return LAG["raised"]


def step_once(log=print, logical=None, now=None):
    import time
    from datetime import date
    now = now or time.time()
    logical = logical or os.cpu_count() or 1
    try:
        from . import scanner as SC
        st = SC.settings()
        chosen = st.get("performance", "balanced") if st.get("performance") in DUTY else "balanced"
        auto = st.get("perf_auto", True)
    except Exception:
        chosen, auto = "balanced", True
    if WD["pinned_day"] == date.today().isoformat() or not auto:
        if WD["step"]:
            _set_step(None, "", log, now, logical)
        return None
    if now - (WD["started"] or now) < GRACE_S or INTERACTIVE["n"] or _user_job():
        return None
    cur = WD["step"] or chosen
    if ORDER.index(cur) < ORDER.index(chosen):
        cur = chosen
    lvl, why = decide(WD["samples"], cur, chosen, logical, now, ui=STATE.get("ui", "visible"))
    if lvl != cur:
        _set_step(None if lvl == chosen else lvl, why, log, now, logical)
    return lvl


USER = {"t": 0.0}            # the last time you asked for work (Run now, Train now, PDF export, a Pine run)


def user_action():
    import time
    USER["t"] = time.time()


def _user_job():
    """For two minutes after you asked for work, its processor use is yours: the watchdog does not step down."""
    import time
    return time.time() - USER["t"] < 120


def _set_step(step, why, log, now, logical):
    """Take the watchdog's level into effect (None: back to your own choice)."""
    import time
    old = WD["step"]
    WD.update(step=step, since=now, why=why, until=now + HOLD_S if step else None)
    POLICY["mode"] = None if step is None else ("light" if step == "light+cap" else step)
    eng = (WD["last"] or {}).get("engine", 0)
    if step == "light+cap" and STATE.get("ui", "visible") in ("visible", "unfocused") and eng > 0.5 and JOB is not None:
        JOB.cap(50.0 / logical)                     # half a core for the whole engine: the last resort
    elif STATE.get("cap") is not None and JOB is not None:
        JOB.cap(None)
    try:
        from . import heal as HEAL
        until = time.strftime("%H:%M", time.localtime(now + HOLD_S))
        if step:
            HEAL.event("performance", f"{why[:1].upper() + why[1:]} (engine {(WD['last'] or {}).get('engine', 0):.2f}, "
                       f"window {(WD['last'] or {}).get('ui', 0) or 0:.2f}, web views {(WD['last'] or {}).get('webview', 0) or 0:.2f} cores)",
                       f"switched to {step.replace('+cap', ', with a cap on the engine')} until at least {until}", level="warn")
        elif old:
            HEAL.event("performance", why or "back to your own setting", "back to your performance setting", level="info")
    except Exception:
        pass
    log(f"processor: performance step {old or 'none'} -> {step or 'none'}: {why}")


def undo(today=None):
    """The Undo in Health and the status bar: back to your own setting for the rest of the day."""
    from datetime import date
    WD["pinned_day"] = today or date.today().isoformat()
    if WD["step"]:
        _set_step(None, "you chose Undo", print, __import__("time").time(), os.cpu_count() or 1)
    return status()


def status():
    """GET /api/ps/perf: the mode in effect, the watchdog's step, the latest CPU figures and the jobs."""
    import time
    last = WD["last"] or {}
    return {"mode": mode(), "step": WD["step"], "why": WD["why"], "until": WD["until"], "pinned": WD["pinned_day"],
            "priority": STATE["priority"], "eco_qos": STATE["eco_qos"], "blas_threads": STATE["blas"], "cap": STATE["cap"],
            "logical": os.cpu_count(), "now": {k: (round(v, 3) if isinstance(v, float) else v) for k, v in last.items()},
            "jobs": STATS, "ui": STATE.get("ui", "visible"), "t": time.time()}


def burn(cores, secs):
    """Test builds only (PANCHASUTRA_TEST=1): busy threads for the watchdog check (T14)."""
    import time
    from . import clock
    if not clock.TEST:
        raise PermissionError("only in a test run")
    cores, secs = max(0.1, min(4.0, float(cores))), max(1.0, min(600.0, float(secs)))
    end = time.time() + secs

    def spin(share):
        while time.time() < end:
            t = time.perf_counter()
            while time.perf_counter() - t < 0.01 * share:
                pass
            time.sleep(0.01 * (1 - share))
    n = int(cores) + (1 if cores % 1 else 0)
    for i in range(n):
        share = 1.0 if i < int(cores) else cores % 1
        threading.Thread(target=spin, args=(share,), daemon=True, name="ps:test:burn").start()
    return {"ok": True, "threads": n, "until": end}


def start_watchdog(parent=None, log=print):
    t = threading.Thread(target=watchdog, args=(parent, log), daemon=True)
    t.start()
    return t


def boot():
    """At engine start: below-normal priority, the job object, and a name for the main thread."""
    global JOB
    if STATE["blas"] is None:
        cap_threads()
    priority(BELOW_NORMAL_PRIORITY_CLASS)
    try:
        JOB = Job()
        STATE["job"] = JOB.ok
    except Exception:
        JOB = None
    name_thread("ps:main")
    return dict(STATE)
