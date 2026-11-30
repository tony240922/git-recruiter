"""Database backups: consistent copies, pruning, the daily automatic copy, the API, and safety nets."""

import sqlite3
from datetime import datetime, timedelta

import pytest

pytest.importorskip("sqlalchemy")
pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.main import alembic_config, app, backup_before_upgrade, run_migrations  # noqa: E402
from app.services import backup_service  # noqa: E402

H = {"X-DevSource": "1"}


@pytest.fixture
def folder(tmp_path, monkeypatch):
    get_settings().ensure_dirs()
    run_migrations()
    monkeypatch.setattr(backup_service, "backup_dir", lambda: tmp_path)
    return tmp_path


def test_a_backup_is_a_complete_consistent_copy(folder):
    path = backup_service.create_backup("manual")
    assert path.parent == folder and backup_service.NAME_RE.match(path.name) and path.name.endswith("-manual.db")
    con = sqlite3.connect(path)
    try:
        assert con.execute("pragma integrity_check").fetchone() == ("ok",)
        assert con.execute("select count(*) from sqlite_master where name = 'candidates'").fetchone() == (1,)
    finally:
        con.close()
    assert not list(folder.glob("*.part"))  # nothing half-written left behind


def test_only_the_newest_backups_are_kept(folder):
    for day in range(1, 10):
        (folder / f"devsource-202611{day:02d}-120000-auto.db").write_bytes(b"x")
    (folder / "notes.txt").write_text("not a backup")
    assert backup_service.prune(keep=3) == 6
    assert [b["name"] for b in backup_service.list_backups()] == [
        "devsource-20261109-120000-auto.db", "devsource-20261108-120000-auto.db", "devsource-20261107-120000-auto.db"]
    assert (folder / "notes.txt").exists()  # other files are never touched


def test_automatic_backup_runs_at_most_once_a_day(folder):
    assert backup_service.auto_backup() is not None
    assert backup_service.auto_backup() is None  # a backup from the last day exists
    for p in folder.iterdir():  # make it old
        old = (datetime.now() - timedelta(days=2)).timestamp()
        import os
        os.utime(p, (old, old))
    assert backup_service.auto_backup() is not None


def test_backup_names_cannot_reach_other_files(folder):
    good = backup_service.create_backup("manual").name
    assert backup_service.resolve(good) is not None
    for bad in ("../devsource.db", "devsource.db", "..\\x.db", "devsource-20261130-120000.db/../../.env", ""):
        assert backup_service.resolve(bad) is None


def test_backup_api(folder):
    with TestClient(app) as client:
        assert client.post("/api/backups").status_code == 403  # the DevSource header is required
        r = client.post("/api/backups", headers=H)
        assert r.status_code == 200
        listing = client.get("/api/backups").json()
        assert r.json()["name"] in [b["name"] for b in listing["backups"]] and listing["keep"] == backup_service.KEEP
        dl = client.get(f"/api/backups/{r.json()['name']}")
        assert dl.status_code == 200 and dl.content[:15] == b"SQLite format 3"
        assert client.get("/api/backups/..%2F.env").status_code == 404
        assert "Back up now" in client.get("/settings").text


def test_delete_all_deletes_nothing_when_the_backup_fails(folder, monkeypatch):
    from app.database import session_scope
    from app.integrations.github.parsing import parse_profile
    from app.models import Candidate
    from app.repositories import candidates as repo
    from tests.conftest import user_node

    with session_scope() as db:
        repo.upsert_profile(db, parse_profile(user_node(41)))

    def broken(reason):
        raise OSError("disk full")
    monkeypatch.setattr(backup_service, "create_backup", broken)
    with TestClient(app) as client:
        r = client.post("/api/data/delete-all?confirm=DELETE", headers=H)
    assert r.status_code == 500 and "Nothing was deleted" in r.json()["detail"]
    with session_scope() as db:
        assert db.query(Candidate).filter(Candidate.login == "dev41").count() == 1


def test_database_is_copied_before_a_schema_upgrade(folder):
    from sqlalchemy import create_engine, text

    cfg = alembic_config()
    backup_before_upgrade(cfg)
    assert backup_service.list_backups() == []  # already up to date: nothing to protect against

    engine = create_engine(get_settings().database_url)
    with engine.begin() as conn:
        head = conn.execute(text("select version_num from alembic_version")).scalar_one()
        conn.execute(text("update alembic_version set version_num = '0001'"))  # pretend an upgrade is pending
    try:
        backup_before_upgrade(cfg)
    finally:
        with engine.begin() as conn:
            conn.execute(text("update alembic_version set version_num = :v"), {"v": head})
        engine.dispose()
    assert [b["name"].endswith("-upgrade.db") for b in backup_service.list_backups()] == [True]
