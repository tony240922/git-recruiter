"""Fetched-profiles store: archive to Excel at the limit, and the read-only database site."""

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sqlalchemy")

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402
from sqlalchemy import func, select  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.database import session_scope  # noqa: E402
from app.integrations.github.parsing import parse_profile  # noqa: E402
from app.main import run_migrations  # noqa: E402
from app.models import Candidate, ExportRecord, Profile  # noqa: E402
from app.repositories import candidates as cand_repo  # noqa: E402
from app.repositories import profiles as repo  # noqa: E402
from app.services.matching import Criteria, qualify  # noqa: E402
from app.services.profile_archive import archive_if_over_limit  # noqa: E402
from app.services.search_service import normalize_params  # noqa: E402
from app.viewer import create_viewer  # noqa: E402
from tests.conftest import user_node  # noqa: E402

IDS = range(900, 906)


@pytest.fixture
def stored():
    get_settings().ensure_dirs()
    run_migrations()
    crit = Criteria.from_params({"country": "US", "language": "Python", "activity_days": 90})
    with session_scope() as db:
        repo.clear(db)
        for i in IDS:
            node = user_node(i, location="Pune, India") if i == 903 else user_node(i)
            p = parse_profile(node)
            repo.upsert(db, p, node, outcome=qualify(p, crit).outcome, qualification=qualify(p, crit).to_dict(),
                        source="direct", via_login=None, job_id=None)
    return list(IDS)


def test_broad_and_deep_are_the_search_types():
    assert normalize_params({"mode": "broad"})["mode"] == "direct"
    assert normalize_params({"mode": "deep"})["mode"] == "hybrid"


def test_upsert_keeps_one_row_per_account(stored):
    with session_scope() as db:
        p = parse_profile(user_node(900, name="Renamed"))
        repo.upsert(db, p, None, outcome="review", qualification=None, source="network", via_login="x", job_id=7)
        rows = db.scalars(select(Profile).where(Profile.github_id == 1900)).all()
        assert len(rows) == 1 and rows[0].name == "Renamed" and rows[0].outcome == "review"


def test_archive_saves_excel_then_clears_only_profiles(stored, monkeypatch):
    with session_scope() as db:
        cand_repo.upsert_profile(db, parse_profile(user_node(901)))  # a candidate must survive the archive
        candidates_before = db.scalar(select(func.count(Candidate.id)))
    monkeypatch.setattr(get_settings(), "profile_archive_limit", len(IDS))
    assert archive_if_over_limit() is None  # not over the limit yet

    monkeypatch.setattr(get_settings(), "profile_archive_limit", len(IDS) - 1)
    result = archive_if_over_limit()
    assert result["rows"] == len(IDS)
    ws = load_workbook(result["file"]).active
    assert ws["A1"].value == "GitHub username" and ws.max_row == len(IDS) + 1
    assert {ws.cell(row=r, column=1).value for r in range(2, ws.max_row + 1)} == {f"dev{i}" for i in IDS}
    with session_scope() as db:
        assert repo.count(db) == 0
        assert db.scalar(select(func.count(Candidate.id))) == candidates_before
        assert db.scalars(select(ExportRecord).where(ExportRecord.file_path == result["file"])).one().row_count == len(IDS)


def test_database_site_search_and_read_only(stored):
    with TestClient(create_viewer()) as c:
        assert "Database" in c.get("/").text
        assert c.get("/api/stats").json()["total"] == len(IDS)
        assert c.get("/api/profiles", params={"q": "dev902"}).json()["last_row"] == 1
        rejected = c.get("/api/profiles", params={"outcome": "rejected"}).json()
        assert [r["login"] for r in rejected["data"]] == ["dev903"] and rejected["data"][0]["failed"] == ["Location"]
        assert c.get("/api/profiles", params={"country": "IN"}).json()["last_row"] == 1
        assert c.get("/api/profiles", params={"has_email": "1"}).json()["last_row"] == 3  # even ids publish an email
        assert c.get("/api/profiles", params={"q": "fastapi austin"}).json()["last_row"] == len(IDS) - 1  # all words
        detail = c.get(f"/api/profiles/{rejected['data'][0]['id']}").json()
        assert detail["repos"][0]["name"] == "api903" and detail["portfolio_url"] == "https://dev903.example.com"
        assert c.post("/api/profiles").status_code == 405  # read-only site
        xlsx = c.get("/download.xlsx", params={"outcome": "qualified"})
        assert xlsx.status_code == 200 and xlsx.content[:2] == b"PK"
    assert not list((get_settings().data_dir / "tmp").glob("*.xlsx"))  # the temporary file is removed


def test_database_site_shows_score_and_recorded_phone(stored):
    from app.services import candidate_service as svc

    with session_scope() as db:
        cid = cand_repo.upsert_profile(db, parse_profile(user_node(904)))
        svc.add_contact(db, cand_repo.get(db, cid), kind="phone", value="+1 512 555 0100", source="candidate_provided",
                        verification="verified", permission="permitted")
    with TestClient(create_viewer()) as c:
        row = c.get("/api/profiles", params={"q": "dev904"}).json()["data"][0]
        assert row["phone"] == "+1 512 555 0100" and isinstance(row["score"], int)
        top = c.get("/api/profiles", params={"sort": "score", "dir": "desc", "size": 2}).json()["data"]
        assert top[0]["score"] >= top[1]["score"]
