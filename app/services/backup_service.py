"""Database backups: consistent copies of the SQLite file in data/backups.

SQLite's online backup API is used rather than a file copy: copying the file while the app writes
to it (WAL mode) can produce a broken copy. A backup is made automatically at startup when the newest
one is more than a day old, before "Delete all data", and on demand from Settings. The newest
`KEEP` backups are kept.

Restore: stop DevSource (stop.bat), copy a backup over data/devsource.db, delete devsource.db-wal and
devsource.db-shm next to it, then start DevSource again.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from app.config import get_settings

log = logging.getLogger("devsource.backup")

KEEP = 7
AUTO_EVERY = timedelta(hours=24)
NAME_RE = re.compile(r"^devsource-\d{8}-\d{6}(?:-[a-z]+)?\.db$")


def backup_dir() -> Path:
    return get_settings().data_dir / "backups"


def create_backup(reason: str = "manual") -> Path:
    """Write a consistent copy of the database and prune old backups. Returns the new file."""
    s = get_settings()
    folder = backup_dir()
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    tag = re.sub(r"[^a-z]", "", reason.lower())[:20]
    target = folder / f"devsource-{stamp}{'-' + tag if tag else ''}.db"
    partial = target.with_suffix(".db.part")
    src = sqlite3.connect(str(s.database_path))
    try:
        dst = sqlite3.connect(str(partial))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    partial.replace(target)  # a crash mid-backup never leaves a half-written .db behind
    log.info("Database backed up to %s", target.name)
    prune()
    return target


def list_backups() -> list[dict]:
    folder = backup_dir()
    if not folder.exists():
        return []
    rows = []
    for p in folder.iterdir():
        if p.is_file() and NAME_RE.match(p.name):
            st = p.stat()
            rows.append({"name": p.name, "size": st.st_size,
                         "created": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")})  # fmt: skip
    return sorted(rows, key=lambda r: r["name"], reverse=True)  # names start with the timestamp


def prune(keep: int = KEEP) -> int:
    removed = 0
    for row in list_backups()[keep:]:
        try:
            (backup_dir() / row["name"]).unlink()
            removed += 1
        except OSError:
            log.warning("Could not delete old backup %s", row["name"])
    return removed


def resolve(name: str) -> Path | None:
    """The path of a backup by file name, or None (never anything outside the backup folder)."""
    if not NAME_RE.match(name or ""):
        return None
    p = backup_dir() / name
    return p if p.is_file() else None


def auto_backup() -> Path | None:
    """At startup: back up when there is no backup from the last day (and there is data to back up)."""
    s = get_settings()
    if not s.database_path.exists() or s.database_path.stat().st_size == 0:
        return None
    newest = list_backups()[:1]
    if newest and datetime.now() - datetime.fromisoformat(newest[0]["created"]) < AUTO_EVERY:
        return None
    return create_backup("auto")
