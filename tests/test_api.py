"""API + HTMX partial tests with an isolated SQLite DB (GitHub is never called)."""

import io
import zipfile

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sqlalchemy")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from app.database import session_scope  # noqa: E402
from app.integrations.github.parsing import parse_profile  # noqa: E402
from app.main import app  # noqa: E402
from app.repositories import candidates as repo  # noqa: E402
from tests.conftest import user_node  # noqa: E402

H = {"X-DevSource": "1"}


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:  # runs lifespan -> migrations on the temp DB
        with session_scope() as db:
            for i in range(1, 7):
                repo.upsert_profile(db, parse_profile(user_node(i)))
        yield c


def cid(login):
    with session_scope() as db:
        from sqlalchemy import select

        from app.models import Candidate
        return db.scalar(select(Candidate.id).where(Candidate.login == login))


def test_pages_render(client):
    for path in ("/", "/saved", "/history", "/exports", "/settings"):
        r = client.get(path)
        assert r.status_code == 200, path
        assert "DevSource" in r.text
    assert "ghp_testtokentest" not in client.get("/settings").text  # token value never rendered


def test_security_headers_and_csrf(client):
    r = client.get("/api/health")
    assert r.headers["x-frame-options"] == "SAMEORIGIN" and "default-src 'self'" in r.headers["content-security-policy"]
    assert client.post("/api/lists", json={"name": "x"}).status_code == 403  # missing header
    assert client.post("/api/lists", json={"name": "x"}, headers={**H, "Origin": "https://evil.example"}).status_code == 403


def test_list_filter_sort_and_stats(client):
    r = client.get("/api/candidates", params={"size": 2, "page": 1, "sort": "name", "dir": "asc"}).json()
    assert r["last_row"] == 6 and r["last_page"] == 3 and len(r["data"]) == 2
    emails = client.get("/api/candidates", params={"has_email": "1"}).json()
    assert emails["last_row"] == 3 and all(row["primary_email"] for row in emails["data"])
    assert client.get("/api/candidates", params={"q": "dev4"}).json()["last_row"] == 1
    s = client.get("/api/candidates/stats").json()
    assert s == {"total": 6, "email": 3, "phone": 0, "resume": 0, "linkedin": 6, "portfolio": 6, "complete": 0,
                 "qualified": 0, "review": 0, "all": 6}
    assert client.get("/api/candidates", params={"has_portfolio": "1"}).json()["data"][0]["portfolio_url"]
    # missing data is null, never fabricated
    no_email = client.get("/api/candidates", params={"q": "dev1"}).json()["data"][0]
    assert no_email["primary_email"] is None and no_email["primary_phone"] is None


def test_status_save_lists_bulk(client):
    c1, c2 = cid("dev1"), cid("dev2")
    r = client.patch(f"/api/candidates/{c1}", json={"status": "Shortlisted", "is_saved": True}, headers=H).json()
    assert r["status"] == "Shortlisted" and r["is_saved"]
    assert client.patch(f"/api/candidates/{c1}", json={"status": "Bogus"}, headers=H).status_code == 422
    r = client.post("/api/candidates/bulk", json={"action": "add_to_list", "ids": [c1, c2], "list_name": "AI Engineers"}, headers=H)
    assert r.json()["count"] == 2
    lists = client.get("/api/lists").json()
    li = next(x for x in lists if x["name"] == "AI Engineers")
    assert li["count"] == 2
    assert client.get("/api/candidates", params={"list_id": li["id"]}).json()["last_row"] == 2
    assert client.get("/api/candidates", params={"saved_only": "1"}).json()["last_row"] >= 2
    # select-all-filtered path
    r = client.post("/api/candidates/bulk", json={"action": "status", "status": "Under review", "filter": {"has_email": "1"}}, headers=H)
    assert r.json()["count"] == 3


def test_drawer_contacts_and_dnc(client):
    c3 = cid("dev3")
    r = client.get(f"/partials/candidates/{c3}/drawer")
    assert r.status_code == 200 and "dev3" in r.text
    r = client.post(f"/partials/candidates/{c3}/contacts", data={"kind": "phone", "value": "+1 (512) 555-0100",
                    "source": "candidate_provided", "verification": "verified", "permission": "permitted"}, headers=H)
    assert "Contact added" in r.text and r.headers.get("hx-trigger")
    assert client.get(f"/api/candidates/{c3}").json()["primary_phone"] == "+1 (512) 555-0100"
    r = client.post(f"/partials/candidates/{c3}/contacts", data={"kind": "email", "value": "not-an-email"}, headers=H)
    assert "Not a valid email" in r.text
    client.post(f"/partials/candidates/{c3}/dnc", data={"value": "1", "opt_out": "1"}, headers=H)
    row = client.get(f"/api/candidates/{c3}").json()
    assert row["do_not_contact"] and row["status"] == "Do not contact"
    # opted out: every contact permission revoked -> no usable phone/linkedin anymore
    assert row["primary_phone"] is None and row["linkedin_url"] is None


def _pdf():
    return b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


def _docx():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", "<w:document/>")
    return buf.getvalue()


def test_resume_upload_validation_and_view(client):
    c4 = cid("dev4")
    bad = client.post(f"/partials/candidates/{c4}/resume", files={"file": ("cv.pdf", b"MZ evil exe", "application/pdf")}, headers=H)
    assert "not a PDF" in bad.text
    bad = client.post(f"/partials/candidates/{c4}/resume", files={"file": ("cv.exe", _pdf(), "application/octet-stream")}, headers=H)
    assert "Only PDF and DOCX" in bad.text
    ok = client.post(f"/partials/candidates/{c4}/resume", files={"file": ("../../cv.pdf", _pdf(), "application/pdf")}, headers=H)
    assert "Resume uploaded" in ok.text
    assert client.get(f"/api/candidates/{c4}").json()["has_resume"]
    v = client.get(f"/api/candidates/{c4}/resume")
    assert v.status_code == 200 and v.headers["content-type"] == "application/pdf" and v.content.startswith(b"%PDF")
    ok = client.post(f"/partials/candidates/{c4}/resume", files={"file": ("cv.docx", _docx(), "application/octet-stream")}, headers=H)
    assert "Resume uploaded" in ok.text  # replaces the PDF
    assert client.get(f"/api/candidates/{c4}/resume").headers["content-type"].startswith("application/vnd.openxml")


def test_export_authorized_only(client, tmp_path):
    from openpyxl import load_workbook
    r = client.post("/api/exports", json={"format": "xlsx", "scope": "filtered", "filter": {},
                    "columns": ["login", "primary_email", "primary_phone", "do_not_contact"]}, headers=H)
    assert r.status_code == 200, r.text
    data = client.get(f"/api/exports/{r.json()['id']}/download").content
    p = tmp_path / "e.xlsx"
    p.write_bytes(data)
    rows = {row[0]: row for row in load_workbook(p).active.iter_rows(min_row=2, values_only=True)}
    assert rows["dev2"][1] == "dev2@example.com"
    assert rows["dev3"][2] in (None, "") and rows["dev3"][3] == "Yes"  # DNC -> no contact details
    assert client.get("/api/exports").json()[0]["row_count"] == 6
    prefs = client.get("/api/preferences").json()
    assert prefs["export"]["columns"] == ["login", "primary_email", "primary_phone", "do_not_contact"]


def test_preferences_roundtrip_and_reset(client):
    client.put("/api/preferences", json={"theme": "dark", "table": {"density": "comfortable", "columns": [{"field": "name"}]}}, headers=H)
    p = client.get("/api/preferences").json()
    assert p["theme"] == "dark" and p["table"]["density"] == "comfortable" and p["table"]["page_size"] == 50
    client.put("/api/preferences", json={"table": {"columns": None}, "not_allowed": 1}, headers=H)
    p = client.get("/api/preferences").json()
    assert p["table"]["columns"] is None and "not_allowed" not in p


def test_token_endpoint_never_echoes(client):
    r = client.put("/api/settings/token", json={"token": "ghp_" + "a" * 36}, headers=H)
    assert r.json() == {"configured": True}
    assert client.put("/api/settings/token", json={"token": "short"}, headers=H).status_code == 422


def test_delete_candidate_removes_files(client):
    c4 = cid("dev4")
    assert client.delete(f"/api/candidates/{c4}", headers=H).json()["ok"]
    assert client.get(f"/api/candidates/{c4}").status_code == 404


async def test_event_stream_ends_when_server_stops():
    import asyncio
    from types import SimpleNamespace

    from app.routers.search import events

    server = SimpleNamespace(should_exit=False)

    class OpenTab:  # a client that never disconnects, like a DevSource tab left open
        app = SimpleNamespace(state=SimpleNamespace(server=server))

        async def is_disconnected(self):
            return False

    async def drain(it):
        return [chunk async for chunk in it]

    stream = (await events(OpenTab())).body_iterator
    assert (await stream.__anext__()).startswith("retry:")
    assert (await stream.__anext__()).startswith("data:")
    server.should_exit = True  # what stop.bat / Ctrl+C does
    assert await asyncio.wait_for(drain(stream), timeout=5) == []


def test_search_start_validates_network_parameters(client):
    # rejected before any job starts (GitHub is never called)
    r = client.post("/api/search/start", json={"mode": "network", "seeds": ""}, headers=H)
    assert r.status_code == 422 and "seed" in r.json()["detail"].lower()
    r = client.post("/api/search/start", json={"mode": "network", "seeds": "bad name!"}, headers=H)
    assert r.status_code == 422 and "not a GitHub username or repository" in r.json()["detail"]


def test_manual_review_and_qualification_filter(client):
    from app.services.matching import Criteria, qualify

    prof = parse_profile(user_node(7, location=None))
    with session_scope() as db:
        cid7 = repo.upsert_profile(db, prof)
        repo.set_qualification(db, cid7, qualify(prof, Criteria.from_params({"country": "US"})).to_dict())
    rows = client.get("/api/candidates", params={"qualification": "review"}).json()["data"]
    assert "dev7" in [r["login"] for r in rows] and {r["qualification"] for r in rows} == {"review"}
    row = client.get(f"/api/candidates/{cid7}").json()
    assert row["qualification_unknown"] == ["Location"]

    drawer = client.get(f"/partials/candidates/{cid7}/drawer").text
    assert "Needs review" in drawer and '"decision": "qualified"' in drawer and "no reliable signal for professional experience" in drawer
    assert "Portfolio" in drawer and "dev7.example.com" in drawer and "api7" in drawer  # site + top project
    r = client.post(f"/partials/candidates/{cid7}/review", data={"decision": "qualified"}, headers=H)
    assert r.status_code == 200 and "Marked as qualified" in r.text
    row = client.get(f"/api/candidates/{cid7}").json()
    assert row["qualification"] == "qualified" and row["qualification_manual"]

    # a later automatic evaluation does not overwrite your decision
    with session_scope() as db:
        repo.set_qualification(db, cid7, {"outcome": "review", "criteria": {"location": "unknown"}, "evidence": {}})
    assert client.get(f"/api/candidates/{cid7}").json()["qualification"] == "qualified"
    client.post(f"/partials/candidates/{cid7}/review", data={"decision": "clear"}, headers=H)
    assert client.get(f"/api/candidates/{cid7}").json()["qualification"] == "review"
    r = client.post(f"/partials/candidates/{cid7}/review", data={"decision": "maybe"}, headers=H)
    assert "Unknown review decision" in r.text


def test_review_queue_decisions_over_the_json_api(client):
    from app.services.matching import Criteria, qualify

    prof = parse_profile(user_node(8, location=None))
    with session_scope() as db:
        cid8 = repo.upsert_profile(db, prof)
        repo.set_qualification(db, cid8, qualify(prof, Criteria.from_params({"country": "US"})).to_dict())
    assert client.post(f"/api/candidates/{cid8}/review", json={"decision": "rejected"}).status_code == 403  # header
    r = client.post(f"/api/candidates/{cid8}/review", json={"decision": "rejected"}, headers=H)
    assert r.status_code == 200 and r.json()["qualification"] == "rejected" and r.json()["qualification_manual"]
    ids = [x["login"] for x in client.get("/api/candidates", params={"qualification": "review"}).json()["data"]]
    assert "dev8" not in ids  # decided: it leaves the review queue
    assert client.post(f"/api/candidates/{cid8}/review", json={"decision": "maybe"}, headers=H).status_code == 422
    assert client.post("/api/candidates/999999/review", json={"decision": "qualified"}, headers=H).status_code == 404
    page = client.get("/").text
    assert "Review one by one" in page and "ds-review-bar" in page
