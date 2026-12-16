"""Panchasutra engine: Market Lab, the scanner, live prices and the local data service, with no window of its own.

The Panchasutra app (the Flutter front end in flutter_app/) starts this program in the background and talks to
it at http://127.0.0.1:<port>/api/... . Keeping the scans in their own program means the app window never
waits for them, so it stays smooth while a scan or a history download runs.

    python engine.py [--port 8810] [--parent-pid PID]

With --parent-pid the engine closes by itself when that program (the app) closes. The port it got is written
to engine.json in the data folder, next to the log file.

Data (price history, scans, broker settings) lives in %LOCALAPPDATA%\\Panchasutra\\data on Windows and
~/.panchasutra/data elsewhere, the same folder the earlier desktop window used."""
import argparse
import json
import os
import sys
import threading
import time

from desktop import APP, data_dir, free_port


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


def main(argv=None):
    ap = argparse.ArgumentParser(description="Panchasutra engine (no window)")
    ap.add_argument("--port", type=int, default=0, help="port to listen on (default: 8810, or a free one)")
    ap.add_argument("--parent-pid", type=int, default=0, help="close when this process ends")
    ap.add_argument("--scanner-only", action="store_true",
                    help="run only live prices and the Panchasutra scans, without Market Lab's Sector Map, Smart Money, "
                         "Strategy Lab and news")
    a = ap.parse_args(argv)

    d = data_dir()
    d.mkdir(parents=True, exist_ok=True)
    os.environ["PANCHASUTRA_DATA"] = str(d)
    if getattr(sys, "frozen", False) or not sys.stdout:  # built without a console: keep a log file
        log = open(d / "engine.log", "a", buffering=1, encoding="utf-8")
        sys.stdout = sys.stderr = log
    if a.parent_pid:
        threading.Thread(target=watch_parent, args=(a.parent_pid,), daemon=True).start()
    info = d / "engine.json"

    def stage(text, percent, **extra):                  # the app reads this to show its start-up progress bar
        info.write_text(json.dumps({"pid": os.getpid(), "stage": text, "percent": percent, "started": time.time(), **extra}))

    stage("Loading the scanner", 20)
    import app                                           # imported after PANCHASUTRA_DATA is set

    port = a.port or free_port(app.PORT)
    stage("Loading stock lists and starting Market Lab", 50)
    srv = app.serve(port, scanner_only=a.scanner_only)
    stage("Ready", 100, port=port)
    print(f"{APP} engine running at http://127.0.0.1:{port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
