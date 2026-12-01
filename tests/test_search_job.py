"""End-to-end search job against a mocked GitHub (REST search + GraphQL)."""

import asyncio

import pytest

httpx = pytest.importorskip("httpx")
pytest.importorskip("sqlalchemy")
pytest.importorskip("fastapi")

from sqlalchemy import select  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.database import session_scope  # noqa: E402
from app.integrations.github import client as gh_client  # noqa: E402
from app.main import run_migrations  # noqa: E402
from app.models import Candidate, SearchJob, SearchJobResult  # noqa: E402
from app.services import search_service  # noqa: E402
from tests.conftest import is_readme_query, readme_reply, rest_payload, user_node  # noqa: E402

TOTAL = 30


def dev_node(i: int) -> dict:
    # every 3rd developer lives in India -> filtered out for a US search
    return user_node(i, location="Pune, India") if i % 3 == 0 else user_node(i)


def github_handler(counter):
    def handler(req: httpx.Request):
        counter["requests"] += 1
        counter["authorized"] += "authorization" in req.headers
        if counter.get("reject_token") and "authorization" in req.headers:  # a deleted / expired token
            return httpx.Response(401, json={"message": "Bad credentials"})
        if req.url.path == "/rate_limit":
            return httpx.Response(200, json={"resources": {"core": {"limit": 5000, "remaining": 4999, "reset": 0}}})
        if req.url.path.startswith("/users/dev"):  # public REST profile (used without a token)
            login, _, rest = req.url.path.removeprefix("/users/").partition("/")
            user, repos = rest_payload(dev_node(int(login.removeprefix("dev"))))
            counter["rest"] += 1
            return httpx.Response(200, json=repos if rest == "repos" else user,
                                  headers={"x-ratelimit-resource": "core", "x-ratelimit-remaining": "50", "x-ratelimit-limit": "60"})
        if req.url.path == "/search/users":
            page = int(req.url.params["page"])
            counter["queries"].append(req.url.params["q"])
            if counter.get("empty_when") and counter["empty_when"](req.url.params["q"]):
                return httpx.Response(200, json={"total_count": 0, "items": []})
            if "location:" in req.url.params["q"] and "Texas" not in req.url.params["q"] and "United States" not in req.url.params["q"]:
                return httpx.Response(200, json={"total_count": 0, "items": []})
            items = [{"id": 1000 + i, "node_id": f"U_node{i}", "login": f"dev{i}", "type": "User"}
                     for i in range(TOTAL)] if page == 1 else []
            return httpx.Response(200, json={"total_count": TOTAL, "items": items},
                                  headers={"x-ratelimit-resource": "search", "x-ratelimit-remaining": "28", "x-ratelimit-limit": "30"})
        if req.url.path.endswith("/readme"):  # /repos/{login}/{login}/readme (no token)
            counter["readme_rest"] += 1
            login = req.url.path.split("/")[2]
            text = (counter.get("readmes") or {}).get(login)
            if text is None:
                return httpx.Response(404, json={"message": "Not Found"})
            import base64
            return httpx.Response(200, json={"content": base64.b64encode(text.encode()).decode(), "encoding": "base64"})
        if req.url.path == "/graphql":
            import json
            body = json.loads(req.content)
            if is_readme_query(body):
                counter["readme_graphql"] += 1
                counter["readme_logins"] += list(body["variables"].values())
                return httpx.Response(200, json=readme_reply(body, counter.get("readmes")))
            counter["graphql"] += 1
            ids = body["variables"]["ids"]
            if counter["graphql_fail"] and (failure := counter["graphql_fail"](ids)) is not None:
                return failure
            nodes = [dev_node(int(nid.replace("U_node", ""))) for nid in ids]
            return httpx.Response(200, json={"data": {"rateLimit": {"remaining": 4900, "limit": 5000}, "nodes": nodes}})
        return httpx.Response(404)
    return handler


async def _nosleep(_s):
    return None


@pytest.fixture
def mocked_github(monkeypatch):
    # graphql_fail: optional ids -> httpx.Response to make GitHub fail on some profile batches
    counter = {"requests": 0, "graphql": 0, "rest": 0, "authorized": 0, "graphql_fail": None,
               "readme_graphql": 0, "readme_rest": 0, "readmes": None, "readme_logins": [], "queries": []}
    real = gh_client.GitHubClient

    def factory(token, **kw):
        kw.setdefault("transport", httpx.MockTransport(github_handler(counter)))
        kw.setdefault("sleep", _nosleep)  # retries and backoff without real waiting
        return real(token, **kw)
    monkeypatch.setattr(search_service, "GitHubClient", factory)
    get_settings().ensure_dirs()  # this module may run before anything else creates the temp data dir
    run_migrations()
    return counter


async def run_job(params):
    mgr = search_service.SearchJobManager()
    job_id = await mgr.start(params)
    await asyncio.wait_for(mgr._task, timeout=20)
    return mgr, job_id


async def test_search_finds_filters_and_dedupes(mocked_github):
    mgr, job_id = await run_job({"country": "US", "region": "Texas", "language": "Python", "max_results": 100})
    with session_scope() as db:
        job = db.get(SearchJob, job_id)
        assert job.status == "completed", job.message
        assert job.discovered == TOTAL
        assert job.matched == TOTAL - len(range(0, TOTAL, 3))
        results = db.scalars(select(SearchJobResult).where(SearchJobResult.job_id == job_id)).all()
        assert len(results) == job.matched
        # nobody from India stored as a candidate
        assert not db.scalars(select(Candidate).where(Candidate.country_code == "IN")).all()
        c = db.scalars(select(Candidate).where(Candidate.login == "dev2")).one()
        assert c.has_email and c.has_linkedin and not c.has_phone

    graphql_first = mocked_github["graphql"]
    # second identical search: profiles come from the cache, no GraphQL calls, no duplicate candidates
    mgr2, job2 = await run_job({"country": "US", "region": "Texas", "language": "Python", "max_results": 100})
    assert mocked_github["graphql"] == graphql_first
    with session_scope() as db:
        assert db.get(SearchJob, job2).cache_hits == TOTAL
        assert len(db.scalars(select(Candidate).where(Candidate.login == "dev2")).all()) == 1


async def test_max_results_respected(mocked_github):
    mgr, job_id = await run_job({"country": "US", "region": "Texas", "max_results": 5, "ignore_cache": True})
    with session_scope() as db:
        assert db.get(SearchJob, job_id).matched == 5


async def test_interrupted_job_resumes_from_checkpoint(mocked_github):
    with session_scope() as db:
        job = SearchJob(status="interrupted", params=search_service.normalize_params({"country": "US", "region": "Texas"}),
                        checkpoint={"shards": [{"location": "Texas"}], "shard_index": 0, "page": 1}, error_log=[])
        db.add(job)
        db.flush()
        job_id = job.id
    mgr = search_service.SearchJobManager()
    await mgr.resume(job_id)
    await asyncio.wait_for(mgr._task, timeout=20)
    with session_scope() as db:
        assert db.get(SearchJob, job_id).status == "completed"


async def test_works_without_a_token_over_the_public_rest_api(mocked_github, monkeypatch):
    monkeypatch.setattr(get_settings(), "github_token", None)
    mgr, job_id = await run_job({"country": "US", "region": "Texas", "ignore_cache": True})
    with session_scope() as db:
        job = db.get(SearchJob, job_id)
        assert job.status == "completed", job.message
        assert job.matched == TOTAL - len(range(0, TOTAL, 3))  # same people as with a token
        c = db.scalars(select(Candidate).where(Candidate.login == "dev2")).one()
        assert c.portfolio_url == "https://dev2.example.com" and c.qualification["criteria"]["activity"] == "pass"
    assert mocked_github["graphql"] == 0  # GraphQL needs a token
    assert mocked_github["rest"] == 2 * TOTAL  # /users/{login} + /users/{login}/repos per profile
    assert mocked_github["authorized"] == 0  # no token is ever sent
    assert not mgr.progress.authenticated


US_DEVS = TOTAL - len(range(0, TOTAL, 3))


async def test_heavy_profile_batch_is_split_not_lost(mocked_github, monkeypatch):
    # GitHub times out (502) on a 20-profile batch but answers smaller ones
    monkeypatch.setattr(get_settings(), "graphql_batch_size", 20)
    mocked_github["graphql_fail"] = lambda ids: httpx.Response(502) if len(ids) > 10 else None
    mgr, job_id = await run_job({"country": "US", "region": "Texas", "ignore_cache": True})
    with session_scope() as db:
        job = db.get(SearchJob, job_id)
        assert job.status == "completed", job.message
        assert job.errors == 0 and job.matched == US_DEVS
    # batch 0-19: 1 try + SPLIT_RETRIES, then halves 0-9 and 10-19; batch 20-29 succeeds at once
    assert mocked_github["graphql"] == 1 + search_service.SPLIT_RETRIES + 2 + 1


async def test_non_json_profile_response_does_not_stop_the_search(mocked_github):
    # Replays the first real run: GitHub answered a profile batch with a body that was not JSON
    mocked_github["graphql_fail"] = lambda ids: httpx.Response(200, content=b"") if "U_node1" in ids else None
    mgr, job_id = await run_job({"country": "US", "region": "Texas", "ignore_cache": True})
    with session_scope() as db:
        job = db.get(SearchJob, job_id)
        assert job.status == "completed", job.message
        assert job.errors == 1 and "not JSON" in job.error_log[-1]["message"]
        # only the smallest batch holding dev1 (dev0-dev4) is lost; its US developers are dev1, dev2, dev4
        assert job.matched == US_DEVS - 3


async def test_every_fetched_profile_is_saved_whatever_the_outcome(mocked_github):
    from app.models import Profile

    mgr, job_id = await run_job({"country": "US", "region": "Texas", "ignore_cache": True})
    with session_scope() as db:
        rows = db.scalars(select(Profile).where(Profile.job_id == job_id)).all()
        assert len(rows) == TOTAL  # qualified and rejected alike
        assert sum(r.outcome == "rejected" for r in rows) == len(range(0, TOTAL, 3))
        assert all(r.raw and r.raw["login"] == r.login for r in rows)  # the full GitHub response is kept


async def test_a_rejected_token_does_not_stop_the_search(mocked_github, monkeypatch):
    # a saved token GitHub no longer accepts (deleted / expired): the search continues without it
    from pydantic import SecretStr

    monkeypatch.setattr(get_settings(), "github_token", SecretStr("ghp_deletedtokenxxxxxxxxxxxxxxxxxxxxxx"))
    mocked_github["reject_token"] = True
    mgr, job_id = await run_job({"country": "US", "region": "Texas", "ignore_cache": True})
    with session_scope() as db:
        job = db.get(SearchJob, job_id)
        assert job.status == "completed", job.message
        assert job.matched == TOTAL - len(range(0, TOTAL, 3))
        assert "rejected the saved token" in job.error_log[0]["message"]
    assert not mgr.progress.authenticated and mocked_github["graphql"] == 0


async def test_only_new_people_skips_existing_candidates(mocked_github):
    await run_job({"country": "US", "region": "Texas", "ignore_cache": True})  # everyone is a candidate now
    mgr, job_id = await run_job({"country": "US", "region": "Texas", "ignore_cache": True, "new_only": True})
    with session_scope() as db:
        job = db.get(SearchJob, job_id)
        assert job.status == "completed" and job.matched == 0
    assert mgr.progress.known == TOTAL - len(range(0, TOTAL, 3))


async def test_incomplete_answers_are_fetched_again_and_never_cached(mocked_github):
    # under load GitHub sometimes returns null repositories: the first answer for dev1..dev29 is incomplete
    answered = set()

    def incomplete_once(ids):
        if any(i in answered for i in ids):
            return None
        answered.update(ids)
        nodes = [dev_node(int(i.replace("U_node", ""))) | {"topRepos": {"nodes": [None]}} for i in ids]
        return httpx.Response(200, json={"data": {"nodes": nodes}})
    mocked_github["graphql_fail"] = incomplete_once
    mgr, job_id = await run_job({"country": "US", "region": "Texas", "ignore_cache": True})
    with session_scope() as db:
        job = db.get(SearchJob, job_id)
        assert job.status == "completed" and job.matched == TOTAL - len(range(0, TOTAL, 3))
        assert job.review == 0  # nobody wrongly left with an "unknown" language
        c = db.scalars(select(Candidate).where(Candidate.login == "dev2")).one()
        assert c.languages == ["Python", "Shell"]


async def test_one_unreadable_profile_does_not_stop_the_search(mocked_github, monkeypatch):
    real = search_service.parse_profile

    def flaky(node):
        if node.get("login") == "dev4":
            raise ValueError("unexpected shape")
        return real(node)
    monkeypatch.setattr(search_service, "parse_profile", flaky)
    mgr, job_id = await run_job({"country": "US", "region": "Texas", "ignore_cache": True})
    with session_scope() as db:
        job = db.get(SearchJob, job_id)
        assert job.status == "completed" and job.matched == TOTAL - len(range(0, TOTAL, 3)) - 1
        assert any("@dev4" in e["message"] for e in job.error_log)


async def test_resume_links_are_found_in_profile_readmes(mocked_github):
    mocked_github["readmes"] = {"dev2": "Hi!\n[![Resume](https://img.shields.io/badge/Resume-blue)](https://dev2.example.com/resume.pdf)"}
    mgr, job_id = await run_job({"country": "US", "region": "Texas", "ignore_cache": True})
    with session_scope() as db:
        assert db.get(SearchJob, job_id).status == "completed"
        c = db.scalars(select(Candidate).where(Candidate.login == "dev2")).one()
        assert c.has_resume and any(x.kind == "resume_link" and x.source == "github_readme"
                                    and x.value == "https://dev2.example.com/resume.pdf" for x in c.contacts)
        assert not db.scalars(select(Candidate).where(Candidate.login == "dev4")).one().has_resume
    asked = set(mocked_github["readme_logins"])
    assert asked == {f"dev{i}" for i in range(TOTAL) if i % 3}  # kept candidates only, never the rejected ones
    assert mocked_github["readme_graphql"] == 2  # 20 READMEs, 10 per request

    # the README result is kept with the cached profile: the same search again reads no README
    await run_job({"country": "US", "region": "Texas"})
    assert mocked_github["readme_graphql"] == 2


async def test_resume_links_without_a_token(mocked_github, monkeypatch):
    monkeypatch.setattr(get_settings(), "github_token", None)
    mocked_github["readmes"] = {"dev5": "[My CV](cv.pdf)"}
    await run_job({"country": "US", "region": "Texas", "ignore_cache": True})
    with session_scope() as db:
        c = db.scalars(select(Candidate).where(Candidate.login == "dev5")).one()
        assert c.has_resume and "https://github.com/dev5/dev5/blob/HEAD/cv.pdf" in [x.value for x in c.contacts]
    assert mocked_github["readme_rest"] == US_DEVS and mocked_github["readme_graphql"] == 0


async def test_readme_resume_survives_a_fetch_that_did_not_read_the_readme(mocked_github):
    from app.integrations.github.parsing import parse_profile
    from app.repositories import candidates as cand_repo

    with session_scope() as db:
        cid = cand_repo.upsert_profile(db, parse_profile(user_node(2, _readmeResumes=["https://x.io/cv.pdf"])))
        cand_repo.upsert_profile(db, parse_profile(user_node(2)))  # README not read this time: keep the link
        assert db.get(Candidate, cid).has_resume
        cand_repo.upsert_profile(db, parse_profile(user_node(2, _readmeResumes=[])))  # read, link gone: drop it
        assert not db.get(Candidate, cid).has_resume


async def test_a_resumed_page_is_not_counted_twice(mocked_github, monkeypatch):
    # the job stops while it checks the profiles of a page; on resume it reads that page again
    real, calls = search_service.SearchJobManager._evaluate, {"n": 0}

    async def crash_once(self, run, found):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("power cut")
        return await real(self, run, found)
    monkeypatch.setattr(search_service.SearchJobManager, "_evaluate", crash_once)
    mgr, job_id = await run_job({"country": "US", "region": "Texas", "ignore_cache": True})
    with session_scope() as db:
        assert db.get(SearchJob, job_id).status == "failed"
    await mgr.resume(job_id)
    await asyncio.wait_for(mgr._task, timeout=20)
    with session_scope() as db:
        job = db.get(SearchJob, job_id)
        assert job.status == "completed", job.message
        assert job.discovered == TOTAL and job.duplicates == 0  # was 2 x TOTAL discovered and TOTAL duplicates
        assert job.matched == US_DEVS


async def test_a_search_that_finds_nobody_says_which_filter_to_loosen(mocked_github):
    # nobody on GitHub has 100+ followers: the search must say so, not just "complete"
    mocked_github["empty_when"] = lambda q: "followers:>=100" in q
    mgr, job_id = await run_job({"country": "US", "region": "Texas", "language": "Python", "name": "henry",
                                 "min_followers": 100, "ignore_cache": True})
    with session_scope() as db:
        job = db.get(SearchJob, job_id)
        assert job.status == "completed" and job.discovered == 0
        assert job.message.startswith("No GitHub user matches all your filters. Loosen Min followers 100 first"), job.message
    # one extra search per filter, each with that filter left out
    checks = mocked_github["queries"][-4:]
    assert sum("followers:>=100" not in q for q in checks) == 1 and sum("henry" not in q for q in checks) == 1


async def test_a_search_where_nobody_qualifies_says_why(mocked_github):
    mgr, job_id = await run_job({"country": "US", "region": "Texas", "language": "Rust", "ignore_cache": True})
    with session_scope() as db:
        job = db.get(SearchJob, job_id)
        assert job.matched == 0 and job.review == 0
        assert job.message.startswith(f"Checked {TOTAL} profiles; none qualified. Most often not met: Language ({TOTAL})")
