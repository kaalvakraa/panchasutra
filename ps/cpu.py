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
_SLOT = threading.Condition()
_SLOTS = {"busy": 0, "periodic_waiting": 0}
_LOCAL = threading.local()


def mode():
    """The performance mode in effect: light, balanced (the default) or full."""
    if POLICY["mode"]:
        return POLICY["mode"]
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
        INTERACTIVE["n"] += 1
        return self

    def __exit__(self, *exc):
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
    def __init__(self, name, cls="periodic"):
        assert cls in CLASSES, cls
        self.name, self.cls = name, cls
        self.nested = False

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
        d = DUTY[mode()][self.cls]
        if d < 1.0:
            time.sleep(ran * (1 - d) / d)
        t = time.perf_counter()
        while INTERACTIVE["n"] and time.perf_counter() - t < INTERACTIVE_PAUSE:
            time.sleep(0.05)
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
