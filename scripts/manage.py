"""DevSource process manager: start | stop | status. Called by start.bat / stop.bat.

* start: if DevSource already answers on its port, just open the browser (no second instance).
         Otherwise launch scripts/server.py in the background (no console window), wait until
         healthy, then open the default browser.
* stop:  graceful shutdown via a one-time key in data/devsource.pid; falls back to killing the PID.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import get_settings  # noqa: E402

settings = get_settings()
URL = f"http://127.0.0.1:{settings.port}"
PID_FILE = settings.data_dir / "devsource.pid"
LOG_FILE = settings.data_dir / "logs" / "server-console.log"


def healthy(timeout: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(f"{URL}/api/health", timeout=timeout) as r:  # noqa: S310 - localhost only
            return json.loads(r.read().decode()).get("app") == "DevSource"
    except (urllib.error.URLError, OSError, ValueError):
        return False


def port_in_use() -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", settings.port)) == 0


def read_pid() -> dict | None:
    try:
        return json.loads(PID_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def pid_alive(pid: int) -> bool:
    if sys.platform.startswith("win"):
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True)
        return str(pid) in out.stdout
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def start(open_browser: bool = True) -> int:
    settings.ensure_dirs()
    if healthy():
        print(f"DevSource is already running at {settings.app_url}")
        if open_browser:
            webbrowser.open(URL)
        return 0
    if port_in_use():
        print(f"ERROR: port {settings.port} is used by another program. Set DEVSOURCE_PORT in .env.")
        return 1
    info = read_pid()
    if info and pid_alive(int(info.get("pid", 0))):
        print("A previous DevSource process is still shutting down; waiting...")
        time.sleep(3)

    python = Path(sys.executable)
    if sys.platform.startswith("win"):
        pyw = python.with_name("pythonw.exe")
        if pyw.exists():
            python = pyw
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    log = LOG_FILE.open("ab")
    kwargs: dict = {"cwd": str(ROOT), "stdout": log, "stderr": log, "stdin": subprocess.DEVNULL}
    if sys.platform.startswith("win"):
        kwargs["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED | NEW_GROUP | NO_WINDOW
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen([str(python), str(ROOT / "scripts" / "server.py")], **kwargs)

    print("Starting DevSource", end="", flush=True)
    for _ in range(60):
        time.sleep(0.5)
        print(".", end="", flush=True)
        if healthy(timeout=1):
            print(f"\nDevSource is running at {settings.app_url}")
            print(f"Database site: {settings.viewer_url}")
            if open_browser:
                webbrowser.open(URL)
            return 0
    print(f"\nERROR: DevSource did not start. See {LOG_FILE} and {settings.log_dir / 'devsource.log'}")
    return 1


def stop() -> int:
    info = read_pid()
    if not info:
        if healthy():
            print("DevSource is running but no PID file was found; close it from Task Manager (pythonw.exe).")
            return 1
        print("DevSource is not running.")
        return 0
    pid = int(info.get("pid", 0))
    try:
        req = urllib.request.Request(  # noqa: S310 - localhost only
            f"{URL}/api/system/shutdown", method="POST",
            headers={"X-DevSource": "1", "X-Shutdown-Key": info.get("key", "")},
        )
        urllib.request.urlopen(req, timeout=20).read()  # noqa: S310
    except (urllib.error.URLError, OSError):
        pass
    for _ in range(40):
        if not pid_alive(pid):
            break
        time.sleep(0.5)
    if pid_alive(pid):
        print("Graceful shutdown timed out; terminating process.")
        if sys.platform.startswith("win"):
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        else:
            os.kill(pid, 9)
    PID_FILE.unlink(missing_ok=True)
    print("DevSource stopped. Any running search was saved and can be resumed.")
    return 0


def status() -> int:
    print(f"DevSource is {'running at ' + URL if healthy() else 'not running'}")
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "start":
        sys.exit(start(open_browser="--no-browser" not in sys.argv))
    if cmd == "stop":
        sys.exit(stop())
    sys.exit(status())
