"""
desktop.py - run VS Upscale in its own native window instead of a browser tab.

    python desktop.py          (run_desktop.bat does this without a console window)

The UI is the same Flask app, served on 127.0.0.1 and shown in a native webview (Microsoft Edge WebView2 on
Windows, so there is no browser chrome, no tabs, and its own taskbar entry). What the window adds over a tab:
  * "Open video" uses the real Windows file dialog,
  * closing the window while an encode/setup is running asks first, and quitting stops vspipe/ffmpeg properly,
  * window state, localStorage and settings persist between runs (data/webview),
  * if the app is already running (port in use), the window just attaches to that instance.

If pywebview is missing or cannot start, it falls back to opening your browser, so the launcher never leaves you
with nothing. Output of a windowless run (pythonw) goes to data/desktop.log.
"""
from __future__ import annotations

import json
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

BASE = Path(__file__).parent.resolve()
DATA = BASE / "data"
TITLE = "VS Upscale"
VIDEO_TYPES = ("Video files (*.mkv;*.mp4;*.avi;*.mov;*.webm;*.m2ts;*.ts;*.wmv;*.flv;*.mpg;*.mpeg;*.m4v;*.ogm;*.vob)",
               "Image files (*.webp;*.png;*.jpg;*.jpeg)")


def redirect_std_streams() -> None:
    """pythonw has no console: sys.stdout/sys.stderr are None and logging/print would misbehave. Use a log file."""
    if sys.stdout is None or sys.stderr is None:
        DATA.mkdir(exist_ok=True)
        log = open(DATA / "desktop.log", "a", encoding="utf-8", buffering=1)
        log.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
        if sys.stdout is None:
            sys.stdout = log
        if sys.stderr is None:
            sys.stderr = log


def port_in_use(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def is_our_app(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=3) as r:
            d = json.loads(r.read().decode("utf-8"))
        return isinstance(d, dict) and "filters" in d and "backends" in d
    except Exception:
        return False


def free_port(preferred: int) -> int:
    if not port_in_use(preferred):
        return preferred
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_ready(port: int, timeout: float = 40.0) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        if port_in_use(port):
            return True
        time.sleep(0.15)
    return False


def pick_file(window, initial: str) -> dict:
    """The window's own open-file dialog, same answer shape as the /api/pick endpoint."""
    import webview
    kind = getattr(getattr(webview, "FileDialog", None), "OPEN", None) or webview.OPEN_DIALOG
    kw = {"allow_multiple": False, "file_types": VIDEO_TYPES}
    if initial and os.path.isdir(initial):
        kw["directory"] = initial
    result = window.create_file_dialog(kind, **kw)
    return {"paths": [os.path.normpath(p) for p in (result or [])]}


def confirm_quit(window, appmod):
    """pywebview 'closing' handler: returning False keeps the window open."""
    busy = appmod.busy_summary() if appmod is not None else []
    if not busy:
        return None
    ok = window.create_confirmation_dialog(TITLE, "Still working:\n  - " + "\n  - ".join(busy) +
                                           "\n\nQuit and cancel everything?")
    return None if ok else False


def main(block_when_no_window: bool = True) -> int:
    redirect_std_streams()
    preferred = int(os.environ.get("PORT", "8787"))

    appmod = server = None
    if port_in_use(preferred) and is_our_app(preferred):
        port = preferred                                    # attach to the instance that is already running
        print(f"attaching to the running instance on port {port}")
    else:
        import app as appmod                                # noqa: PLW0621  (imported late: heavy, and not needed when attaching)
        from werkzeug.serving import make_server
        port = free_port(preferred)
        server = make_server("127.0.0.1", port, appmod.app, threaded=True)
        threading.Thread(target=server.serve_forever, daemon=True, name="flask").start()
        print(f"serving on port {port}")
    if not wait_ready(port):
        print("the UI server did not start", file=sys.stderr)
        return 1
    url = f"http://127.0.0.1:{port}/"

    def cleanup() -> None:
        if appmod is not None:
            appmod.shutdown_all()
        if server is not None:
            threading.Thread(target=server.shutdown, daemon=True).start()

    try:
        import webview
    except Exception as e:                                  # pywebview/pythonnet not installed or not importable
        print(f"pywebview unavailable ({e}); opening the browser instead", file=sys.stderr)
        webbrowser.open(url)
        if block_when_no_window and server is not None:
            try:
                threading.Event().wait()
            except KeyboardInterrupt:
                cleanup()
        return 0

    window = webview.create_window(TITLE, url, width=1440, height=920, min_size=(1000, 640))
    if appmod is not None:
        appmod.PICK_HOOK = lambda initial: pick_file(window, initial)
    window.events.closing += lambda: confirm_quit(window, appmod)
    window.events.closed += cleanup
    try:
        webview.settings["ALLOW_DOWNLOADS"] = True          # the diagnostics zip is a download
    except Exception:
        pass
    storage = str(DATA / "webview")
    try:
        webview.start(private_mode=False, storage_path=storage)   # keep localStorage between runs
    except TypeError:                                       # old pywebview without those arguments
        webview.start()
    cleanup()
    return 0


if __name__ == "__main__":
    sys.exit(main())
