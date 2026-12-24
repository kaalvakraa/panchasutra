"""Panchasutra engine: Market Lab, the scanner, live prices and the local data service, with no window of its own.

The Panchasutra app (the Flutter front end in flutter_app/) starts this program in the background and talks to
it at http://127.0.0.1:<port>/api/... . Keeping the scans in their own program means the app window never
waits for them, so it stays smooth while a scan or a history download runs. The engine also runs below normal
priority (ps/cpu.py), so the programs you are using get the processor first.

    python engine.py [--port 8810] [--parent-pid PID]

With --parent-pid the engine closes by itself when that program (the app) closes. The port it got and this
launch's key (the app sends it with every request) are written to engine.json in the data folder, next to the
log file. Only one engine runs per data folder: a second one sees the lock (engine.lock) and stops at once, and
the app uses the running one.

Port 8810 is used when it is free, otherwise any free port. Broker logins that send you back to the app (Kite,
Upstox, FYERS and the like) are registered with 8810, so they need 8810 to be free; the log says so when it is not.

Data (price history, scans, broker settings) lives in %LOCALAPPDATA%\\Panchasutra\\data on Windows and
~/.panchasutra/data elsewhere, the same folder the earlier desktop window used."""
import argparse
import json
import os
import sys
import threading
import time

from ps import cpu, files                                # first: no numpy yet, so the thread caps take effect
cpu.cap_threads()

from desktop import APP, data_dir, free_port  # noqa: E402


def parent_alive(pid):
    if sys.platform == "win32":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x00100000, False, pid)        # SYNCHRONIZE
        if not h:
            return False
        try:
            return k.WaitForSingleObject(h, 0) == 0x102  # WAIT_TIMEOUT: still running
        finally:
            k.CloseHandle(h)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def watch_parent(pid):
    while parent_alive(pid):
        time.sleep(2)
    print(f"{APP} app closed; engine stopping", flush=True)
    os._exit(0)


def single_instance(path):
    """Hold a lock on `path` for as long as this engine runs. Returns the open file, or None when another engine
    already holds it."""
    f = open(path, "a+")
    try:
        if sys.platform == "win32":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def write_private(path, text):
    """Write a file that only you can read (on Windows the data folder is already yours alone)."""
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    files.replace(tmp, path)                             # the app may be reading it at this moment


def open_log(d, limit=5_000_000):
    """The log file; a large one is put aside (engine.old.log) and a new one started, so it cannot grow for ever."""
    p = d / "engine.log"
    try:
        if p.stat().st_size > limit:
            os.replace(p, d / "engine.old.log")
    except OSError:                                      # none yet, or an engine that is running has it open
        pass
    return open(p, "a", buffering=1, encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Panchasutra engine (no window)")
    ap.add_argument("--port", type=int, default=0, help="port to listen on (default: 8810, or a free one)")
    ap.add_argument("--parent-pid", type=int, default=0, help="close when this process ends")
    ap.add_argument("--scanner-only", action="store_true",
                    help="run only live prices and the Panchasutra scans, without Market Lab's Sector Map, Smart Money, "
                         "Strategy Lab and news")
    ap.add_argument("--eod-once", action="store_true", help="one end-of-day run and its email, no window or server (v0.3)")
    ap.add_argument("--source", choices=("cloud", "pc"), default="pc", help="with --eod-once: who sends the summary")
    ap.add_argument("--last-attempt", choices=("true", "false"), default="false", help="with --eod-once: send whatever there is")
    a = ap.parse_args(argv)

    d = data_dir()
    d.mkdir(parents=True, exist_ok=True)
    os.environ["PANCHASUTRA_DATA"] = str(d)
    if getattr(sys, "frozen", False) or not sys.stdout:  # built without a console: keep a log file
        sys.stdout = sys.stderr = open_log(d)
    from ps import clock                                 # test runs only (PANCHASUTRA_TEST=1): the CPU harness
    for what in clock.install():
        print(f"test run: {what}", flush=True)
    lock = single_instance(d / "engine.lock")
    if lock is None:
        print(f"{APP} engine is already running for this data folder; the app uses that one", flush=True)
        return 3
    if a.eod_once:                                       # the daily email's headless run (cloud job or PC)
        from ps import eod_once
        return eod_once.run(a.source, a.last_attempt == "true", log=lambda m: print(m, flush=True))
    st = cpu.boot()                                      # below normal priority: your programs get the processor first
    print(f"processor: priority {st['priority'] or 'unchanged'}, {st['blas']} maths thread", flush=True)
    if a.parent_pid:
        threading.Thread(target=watch_parent, args=(a.parent_pid,), daemon=True).start()
    info = d / "engine.json"

    def stage(text, percent, **extra):                  # the app reads this to show its start-up progress bar
        write_private(info, json.dumps({"pid": os.getpid(), "stage": text, "percent": percent, "started": time.time(), **extra}))

    stage("Loading the scanner", 20)
    import app                                           # imported after PANCHASUTRA_DATA is set
    from lab import brokers as BR

    port = a.port or free_port(app.PORT)
    if port != BR.PORT:
        print(f"port {BR.PORT} is taken, so the engine uses {port}. Broker logins that send you back to "
              f"http://127.0.0.1:{BR.PORT}/broker/... will not reach it until {BR.PORT} is free again.", flush=True)
    app.PORT = BR.PORT = port                            # the login address stays on BR.HOME_PORT: it must match the broker app
    stage("Loading stock lists and starting Market Lab", 50)
    srv = app.serve(port, scanner_only=a.scanner_only)
    cpu.start_watchdog(parent=a.parent_pid or None, log=lambda m: print(m, flush=True))   # steps down when the app runs hot
    stage("Ready", 100, port=port, token=app.TOKEN, preferred_port=8810)
    print(f"{APP} engine running at http://127.0.0.1:{port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()                     # the built engine may start helper processes
    sys.exit(main() or 0)
