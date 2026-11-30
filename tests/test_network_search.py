"""Network and hybrid discovery end-to-end against a mocked GitHub (REST users/followers/following + GraphQL).

Accounts use ids 500+ so they never collide with the profiles other test modules cache.
"""

import asyncio
import json
import re

import pytest

httpx = pytest.importorskip("httpx")
pytest.importorskip("sqlalchemy")
pytest.importorskip("fastapi")

from sqlalchemy import select  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.database import session_scope  # noqa: E402
from app.integrations.github import client as gh_client  # noqa: E402
from app.main import run_migrations  # noqa: E402
from app.models import Candidate, SearchJob, SearchJobProfile, SearchJobResult  # noqa: E402
from app.services import search_service  # noqa: E402
from app.services.search_service import SearchParamsError, normalize_params, parse_seeds  # noqa: E402
from tests.conftest import is_readme_query, readme_reply, user_node  # noqa: E402

# Who follows whom. 503 lives in India (rejected, so never explored); 508 has no location (needs review).
GRAPH = {
    501: {"followers": [502, 503, 504], "following": [502, 505]},
    502: {"followers": [506, 501], "following": [507]},
    503: {"followers": [511], "following": []},
    504: {"followers": [508], "following": []},
    505: {"followers": [], "following": [509]},
    506: {"followers": [510], "following": []},  # depth 2: not explored when max_depth = 2
    508: {"followers": [512], "following": []},
    520: {"followers": [530, 531], "following": []},  # hybrid: found by direct search, used as seed
    521: {"followers": [], "following": [532]},
    600: {"followers": list(range(601, 751)), "following": []},  # a hub with 150 followers
}
OVERRIDES = {503: {"location": "Pune, India"}, 508: {"location": None}}
DIRECT_RESULTS = [520, 521, 522, 523, 524]
QUALIFIED_FROM_501 = {501, 502, 504, 505, 506, 507, 509}

PATH_RE = re.compile(r"^/users/([A-Za-z0-9-]+)(?:/(followers|following))?$")


def node(n: int) -> dict:
    return user_node(n, **OVERRIDES.get(n, {}))


def rest_user(n: int) -> dict:
    return {"id": 1000 + n, "node_id": f"U_node{n}", "login": f"dev{n}", "type": "User"}


def make_handler(log: dict, hook=None):
    def handler(req: httpx.Request):
        if hook:
            hook(req)
        path = req.url.path
        if path == "/search/users":
            log["search"] += 1
            items = [rest_user(n) for n in DIRECT_RESULTS] if int(req.url.params["page"]) == 1 else []
            return httpx.Response(200, json={"total_count": len(DIRECT_RESULTS), "items": items})
        if path == "/graphql":
            body = json.loads(req.content)
            if is_readme_query(body):
                return httpx.Response(200, json=readme_reply(body))
            ids = body["variables"]["ids"]
            log["profiles"] += [int(i.replace("U_node", "")) for i in ids]
            return httpx.Response(200, json={"data": {"nodes": [node(int(i.replace("U_node", ""))) for i in ids]}})
        m = PATH_RE.match(path)
        if m and m.group(1).startswith("dev") and m.group(1)[3:].isdigit():
            n, relation = int(m.group(1)[3:]), m.group(2)
            if relation is None:
                return httpx.Response(200, json=rest_user(n))
            page, per_page = int(req.url.params["page"]), int(req.url.params["per_page"])
            log["lists"].append((n, relation, page))
            ids = GRAPH.get(n, {}).get(relation, [])
            chunk = ids[(page - 1) * per_page : page * per_page]
            return httpx.Response(200, json=[rest_user(x) for x in chunk])
        return httpx.Response(404, json={"message": "Not Found"})
    return handler


async def _nosleep(_s):
    return None


@pytest.fixture
def github(monkeypatch):
    log = {"search": 0, "profiles": [], "lists": [], "hook": None}
    real = gh_client.GitHubClient

    def factory(token, **kw):
        kw.setdefault("transport", httpx.MockTransport(make_handler(log, lambda req: log["hook"] and log["hook"](req))))
        kw.setdefault("sleep", _nosleep)
        return real(token, **kw)
    monkeypatch.setattr(search_service, "GitHubClient", factory)
    get_settings().ensure_dirs()
    run_migrations()
    return log


async def run_job(params, mgr=None):
    mgr = mgr or search_service.SearchJobManager()
    job_id = await mgr.start({"ignore_cache": True, **params})
    await asyncio.wait_for(mgr._task, timeout=20)
    return job_id


def results(job_id):
    with session_scope() as db:
        rows = db.execute(
            select(Candidate.github_id, SearchJobResult)
            .join(SearchJobResult, SearchJobResult.candidate_id == Candidate.id)
            .where(SearchJobResult.job_id == job_id)
        ).all()
        return {gid - 1000: r for gid, r in rows}


# ------------------------------------------------------------------ parameters
def test_seed_parsing_and_validation():
    assert parse_seeds("@dev501, https://github.com/Dev502  dev501") == ["dev501", "Dev502"]
    assert parse_seeds(["a-b", "c"]) == ["a-b", "c"]
    with pytest.raises(SearchParamsError, match="not a GitHub username or repository"):
        parse_seeds("bad_name!")
    with pytest.raises(SearchParamsError, match="at most"):
        parse_seeds(",".join(f"u{i}" for i in range(11)))
    with pytest.raises(SearchParamsError, match="seed"):
        normalize_params({"mode": "network"})
    p = normalize_params({"mode": "hybrid", "max_depth": 9, "neighbors_limit": 1, "auto_seeds": 0, "activity_days": 0})
    assert (p["max_depth"], p["neighbors_limit"], p["auto_seeds"]) == (3, 10, 0)
    assert p["activity_days"] == 0  # "any time" used to be turned into 90 days


# ------------------------------------------------------------- network search
async def test_bfs_respects_depth_cycles_and_independent_qualification(github):
    job_id = await run_job({"mode": "network", "seeds": "dev501", "max_depth": 2})
    with session_scope() as db:
        job = db.get(SearchJob, job_id)
        assert job.status == "completed", job.message
        assert (job.matched, job.review, job.rejected) == (7, 1, 1)
        assert job.duplicates == 2  # 502 again in 501's following, 501 again in 502's followers
        # traversal state is dropped once the search is finished
        assert not db.scalars(select(SearchJobProfile).where(SearchJobProfile.job_id == job_id)).all()
        review = db.scalar(select(Candidate).where(Candidate.github_id == 1508))
        assert review.qualification_status == "review"
        assert review.qualification["criteria"]["location"] == "unknown"
        assert db.scalar(select(Candidate).where(Candidate.github_id == 1503)) is None  # rejected: not stored

    res = results(job_id)
    assert {n for n, r in res.items() if r.outcome == "qualified"} == QUALIFIED_FROM_501
    assert res[501].source == "seed" and res[501].depth == 0
    assert (res[506].source, res[506].depth, res[506].via_login, res[506].relation) == ("network", 2, "dev502", "follower")
    assert (res[507].via_login, res[507].relation) == ("dev502", "following")
    # breadth-first: the seed first, then its qualified connections; never the rejected 503,
    # the review-only 508, or anyone at the depth limit
    expanded = [n for n, rel, _ in github["lists"] if rel == "followers"]
    assert expanded == [501, 502, 504, 505]
    assert not {510, 511, 512} & set(github["profiles"])  # never even fetched
    assert len(github["profiles"]) == len(set(github["profiles"]))  # each profile fetched once


async def test_depth_one_only_explores_the_seed(github):
    job_id = await run_job({"mode": "network", "seeds": "dev501", "max_depth": 1})
    assert {n for n, r in results(job_id).items() if r.outcome == "qualified"} == {501, 502, 504, 505}
    assert {n for n, _, _ in github["lists"]} == {501}


async def test_connection_limit_and_pagination(github):
    job_id = await run_job({"mode": "network", "seeds": "dev600", "max_depth": 1, "neighbors_limit": 120})
    with session_scope() as db:
        assert db.get(SearchJob, job_id).discovered == 1 + 120  # the seed + 120 of its 150 followers
    assert [(n, page) for n, rel, page in github["lists"] if rel == "followers"] == [(600, 1), (600, 2)]


async def test_request_budget_stops_the_search(github):
    job_id = await run_job({"mode": "network", "seeds": "dev600", "max_depth": 2, "neighbors_limit": 500,
                            "request_budget": 20})
    with session_scope() as db:
        job = db.get(SearchJob, job_id)
        assert job.status == "completed" and "budget" in job.message
        assert 20 <= job.api_requests <= 26  # stops at the first page boundary after the budget


async def test_unknown_seeds(github):
    job_id = await run_job({"mode": "network", "seeds": "ghost, dev505", "max_depth": 1})
    with session_scope() as db:
        job = db.get(SearchJob, job_id)
        assert job.status == "completed" and job.errors == 1
        assert "@ghost was not found" in job.error_log[0]["message"]
    job_id = await run_job({"mode": "network", "seeds": "ghost"})
    with session_scope() as db:
        job = db.get(SearchJob, job_id)
        assert job.status == "failed" and "seed" in job.message


async def test_interrupted_network_search_resumes_without_repeating_work(github):
    mgr = search_service.SearchJobManager()

    def stop_app_once(req):  # the app is closed right after dev502's followers come back
        if req.url.path == "/users/dev502/followers" and not mgr._stopping:
            mgr._stopping = mgr._cancel = True
    github["hook"] = stop_app_once
    job_id = await run_job({"mode": "network", "seeds": "dev501", "max_depth": 2}, mgr)
    with session_scope() as db:
        assert db.get(SearchJob, job_id).status == "interrupted"

    github["hook"] = None
    mgr2 = search_service.SearchJobManager()
    await mgr2.resume(job_id)
    await asyncio.wait_for(mgr2._task, timeout=20)
    with session_scope() as db:
        job = db.get(SearchJob, job_id)
        assert job.status == "completed", job.message
        assert (job.matched, job.review, job.rejected) == (7, 1, 1)
    assert {n for n, r in results(job_id).items() if r.outcome == "qualified"} == QUALIFIED_FROM_501
    # the seed's lists were fetched once: its expansion was recorded before the interruption
    assert [x for x in github["lists"] if x[0] == 501] == [(501, "followers", 1), (501, "following", 1)]


# -------------------------------------------------------------- hybrid search
async def test_hybrid_combines_direct_results_and_their_networks(github):
    job_id = await run_job({"mode": "hybrid", "region": "Texas", "auto_seeds": 2, "max_results": 20})
    res = results(job_id)
    assert {n for n, r in res.items() if r.source == "direct"} == set(DIRECT_RESULTS)
    assert {n: (r.via_login, r.depth) for n, r in res.items() if r.source == "network"} == {
        530: ("dev520", 1), 531: ("dev520", 1), 532: ("dev521", 1)}
    # only the first two qualified direct results became seeds
    assert {n for n, _, _ in github["lists"]} == {520, 521, 530, 531, 532}
    with session_scope() as db:
        job = db.get(SearchJob, job_id)
        assert job.status == "completed" and job.matched == 8 and job.mode == "hybrid"


async def test_hybrid_hands_over_to_the_network_at_half_the_target(github):
    job_id = await run_job({"mode": "hybrid", "region": "Texas", "seeds": "dev501", "auto_seeds": 0, "max_results": 6})
    res = results(job_id)
    assert sum(r.outcome == "qualified" for r in res.values()) == 6
    assert {n for n, r in res.items() if r.source == "direct"} == set(DIRECT_RESULTS)  # one page, then network
    assert github["search"] == 1


def test_repository_seeds_are_accepted():
    assert parse_seeds("fastapi/fastapi, https://github.com/pallets/flask.git, @gvanrossum") == [
        "fastapi/fastapi", "pallets/flask", "gvanrossum"]
    with pytest.raises(SearchParamsError):
        parse_seeds("owner/re po!")


async def test_repository_seed_uses_its_top_contributors(github, monkeypatch):
    from app.integrations.github import client as gh_client_mod

    real_request = gh_client_mod.GitHubClient.request_json

    async def with_contributors(self, method, url, **kw):  # the mocked GitHub also serves one repository
        if url == "/repos/acme/proj/contributors":
            return [rest_user(501), rest_user(505), {"id": 9, "login": "ci-bot", "type": "Bot"}]
        return await real_request(self, method, url, **kw)
    monkeypatch.setattr(gh_client_mod.GitHubClient, "request_json", with_contributors)

    job_id = await run_job({"mode": "network", "seeds": "acme/proj", "max_depth": 1})
    res = results(job_id)
    assert (res[501].source, res[501].via_login, res[501].relation) == ("seed", "acme/proj", "contrib")
    # both contributors were explored (their followers / following), the bot was skipped
    assert {n for n, _, _ in github["lists"]} == {501, 505}
    assert {502, 504, 509} <= {n for n, r in res.items() if r.outcome == "qualified"}
