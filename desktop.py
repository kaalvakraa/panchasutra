"""Panchasutra desktop app: starts the Market Lab server with the Panchasutra scanner on this computer and opens
it in its own window (Microsoft Edge WebView2 on Windows, through pywebview). If no window can be opened, it
opens the default browser instead.

Data (price history, scans, broker settings) lives in %LOCALAPPDATA%\\Panchasutra\\data on Windows and
~/.panchasutra/data elsewhere, so it survives reinstalling and is never inside the program folder. API keys
for the optional AI explanation stay in the OS keychain."""
import os
import socket
import sys
import threading
import time
import urllib.request
from pathlib import Path

APP = "Panchasutra"


def data_dir():
    if os.environ.get("PANCHASUTRA_DATA"):
        return Path(os.environ["PANCHASUTRA_DATA"])
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / APP / "data"
    return Path.home() / ".panchasutra" / "data"


def free_port(preferred=8810):
    for port in (preferred, 0):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
            except OSError:
                continue
    raise RuntimeError("no free port")


def main():
    d = data_dir()
    d.mkdir(parents=True, exist_ok=True)
    os.environ["PANCHASUTRA_DATA"] = str(d)
    if getattr(sys, "frozen", False):                    # windowed build: no console, so keep a log file
        log = open(d / "panchasutra.log", "a", buffering=1, encoding="utf-8")
        sys.stdout = sys.stderr = log
    import app                                           # imported after PANCHASUTRA_DATA is set

    port = free_port(app.PORT)
    srv = app.serve(port)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    for _ in range(50):                                  # wait until the server answers
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ps/status", timeout=1)
            break
        except Exception:
            time.sleep(0.2)
    print(f"{APP} running at http://127.0.0.1:{port}/panchasutra.html", flush=True)
    url = app.sign_in_url(port, "/panchasutra.html")
    try:
        import webview
        webview.create_window(APP, url, width=1360, height=880, min_size=(900, 600))
        webview.start()                                  # returns when the window is closed
    except Exception as e:
        print(f"No app window ({e}); opening the browser instead", flush=True)
        import webbrowser
        webbrowser.open(app.sign_in_url(port, "/panchasutra.html"))
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
    srv.shutdown()


if __name__ == "__main__":
    main()
