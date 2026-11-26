"""Run DevSource (used by manage.py start): the app on DEVSOURCE_PORT and the read-only database site on
DEVSOURCE_VIEWER_PORT, in one process. Both bind to 127.0.0.1 only and stop together."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

import uvicorn  # noqa: E402

from app.config import get_settings  # noqa: E402


def _config(app, host: str, port: int) -> uvicorn.Config:
    # timeout_graceful_shutdown: never wait more than 5 s for open connections when stopping
    # (the progress stream ends by itself; this covers anything else a browser keeps open)
    return uvicorn.Config(app, host=host, port=port, log_level="warning", access_log=False, timeout_graceful_shutdown=5)


def _port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


async def _serve(app, settings) -> None:
    main = uvicorn.Server(_config(app, settings.host, settings.port))
    app.state.server = main
    viewer, viewer_task = None, None
    if _port_free(settings.host, settings.viewer_port):
        from app.viewer import create_viewer

        viewer = uvicorn.Server(_config(create_viewer(), settings.host, settings.viewer_port))
        viewer_task = asyncio.create_task(viewer.serve())
        await asyncio.sleep(0)  # let it start first, so the app's own signal handling (Ctrl+C) wins
    else:
        print(f"Database site not started: port {settings.viewer_port} is in use (set DEVSOURCE_VIEWER_PORT)",
              file=sys.stderr)  # fmt: skip
    try:
        await main.serve()
    finally:
        if viewer is not None:
            viewer.should_exit = True  # the database site stops with the app
            await asyncio.gather(viewer_task, return_exceptions=True)


def main() -> None:
    settings = get_settings()
    settings.ensure_dirs()
    from app.main import app

    key = secrets.token_urlsafe(24)
    app.state.shutdown_key = key
    pid_file = settings.data_dir / "devsource.pid"
    pid_file.write_text(json.dumps({"pid": os.getpid(), "port": settings.port, "key": key}), encoding="utf-8")
    try:
        asyncio.run(_serve(app, settings))
    finally:
        try:
            data = json.loads(pid_file.read_text(encoding="utf-8"))
            if data.get("pid") == os.getpid():
                pid_file.unlink(missing_ok=True)
        except (OSError, ValueError):
            pass


if __name__ == "__main__":
    main()
