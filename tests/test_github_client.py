import pytest

httpx = pytest.importorskip("httpx")

from app.integrations.github.client import GitHubAuthError, GitHubClient, GitHubError, GitHubServerError  # noqa: E402


async def _nosleep(_s):
    return None


def client_with(handler, **kw):
    return GitHubClient("ghp_x" * 5, transport=httpx.MockTransport(handler), sleep=_nosleep, **kw)


async def test_search_users_parses_and_tracks_rate():
    def handler(req):
        assert req.headers["authorization"].startswith("Bearer ")
        assert req.url.params["q"] == "type:user language:Python"
        return httpx.Response(200, headers={"x-ratelimit-resource": "search", "x-ratelimit-remaining": "29",
                                            "x-ratelimit-limit": "30", "x-ratelimit-reset": "9999999999"},
                              json={"total_count": 2, "items": [{"id": 1, "node_id": "A", "login": "a", "type": "User"},
                                                                 {"id": 2, "node_id": "B", "login": "org", "type": "Organization"}]})
    async with client_with(handler) as gh:
        res = await gh.search_users("type:user language:Python")
        assert res["total_count"] == 2 and [i["login"] for i in res["items"]] == ["a"]
        assert gh.rate.buckets["search"].remaining == 29


async def test_retries_secondary_rate_limit_then_succeeds():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(403, headers={"retry-after": "2"}, json={"message": "You have exceeded a secondary rate limit"})
        return httpx.Response(200, json={"total_count": 0, "items": []})
    async with client_with(handler) as gh:
        await gh.search_users("q")
    assert calls["n"] == 2


async def test_backoff_on_server_errors_and_gives_up():
    def handler(req):
        return httpx.Response(502)
    async with client_with(handler, max_retries=2) as gh:
        with pytest.raises(GitHubError):
            await gh.search_users("q")


async def test_auth_error_is_not_retried():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        return httpx.Response(401, json={"message": "Bad credentials"})
    async with client_with(handler) as gh:
        with pytest.raises(GitHubAuthError):
            await gh.search_users("q")
    assert calls["n"] == 1


async def test_graphql_rate_limited_retry_and_partial_errors():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(200, json={"errors": [{"type": "RATE_LIMITED", "message": "slow down"}]})
        return httpx.Response(200, json={"data": {"rateLimit": {"remaining": 4990, "limit": 5000}, "nodes": [{"login": "a"}, None]},
                                         "errors": [{"type": "NOT_FOUND", "message": "gone"}]})
    async with client_with(handler) as gh:
        nodes = await gh.fetch_profiles(["A", "B"], "2026-01-01T00:00:00Z")
        assert nodes == [{"login": "a"}]
        assert gh.rate.buckets["graphql"].remaining == 4990


async def test_cancel_during_wait():
    flag = {"cancel": False}

    def handler(req):
        flag["cancel"] = True
        return httpx.Response(429, headers={"retry-after": "30"})
    from app.integrations.github.client import GitHubCancelled
    async with client_with(handler, should_cancel=lambda: flag["cancel"]) as gh:
        with pytest.raises(GitHubCancelled):
            await gh.search_users("q")


async def test_non_json_body_is_retried_then_succeeds():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(200, content=b"<html>upstream timed out</html>")
        return httpx.Response(200, json={"total_count": 0, "items": []})
    async with client_with(handler) as gh:
        res = await gh.search_users("q")
    assert calls["n"] == 2 and res["total_count"] == 0


async def test_non_json_body_gives_up_as_server_error():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        return httpx.Response(200, content=b"")
    async with client_with(handler, max_retries=2) as gh:
        with pytest.raises(GitHubServerError, match="not JSON"):
            await gh.fetch_profiles(["A"], "2026-01-01T00:00:00Z")
    assert calls["n"] == 3


async def test_per_call_retry_budget():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        return httpx.Response(502)
    async with client_with(handler) as gh:  # max_retries defaults to 5
        with pytest.raises(GitHubServerError):
            await gh.fetch_profiles(["A", "B"], "2026-01-01T00:00:00Z", retries=1)
    assert calls["n"] == 2


async def test_graphql_timeout_error_is_server_error():
    def handler(req):
        return httpx.Response(200, json={"data": None, "errors": [{"message": (
            "Something went wrong while executing your query. This may be the result of a timeout, "
            "or it could be a GitHub bug.")}]})
    async with client_with(handler) as gh:
        with pytest.raises(GitHubServerError):
            await gh.fetch_profiles(["A"], "2026-01-01T00:00:00Z")


async def test_rate_limit_waits_do_not_use_up_server_error_retries():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        if calls["n"] <= 2:
            return httpx.Response(403, headers={"retry-after": "1"}, json={"message": "You have exceeded a secondary rate limit"})
        if calls["n"] == 3:
            return httpx.Response(502)
        return httpx.Response(200, json={"total_count": 0, "items": []})
    async with client_with(handler, max_retries=1) as gh:
        await gh.search_users("q")
    assert calls["n"] == 4


async def test_user_connections_pages_and_skips_organizations():
    def handler(req):
        assert req.url.path == "/users/octo-cat/followers"
        assert req.url.params["page"] == "2" and req.url.params["per_page"] == "50"
        return httpx.Response(200, json=[{"id": 1, "node_id": "A", "login": "a", "type": "User"},
                                         {"id": 2, "node_id": "B", "login": "org", "type": "Organization"}])
    async with client_with(handler) as gh:
        users = await gh.user_connections("octo-cat", "followers", page=2, per_page=50)
    assert users == [{"id": 1, "node_id": "A", "login": "a"}]


async def test_get_user_not_found_and_invalid_logins_make_no_request():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        return httpx.Response(404, json={"message": "Not Found"})
    async with client_with(handler) as gh:
        assert await gh.get_user("ghost") is None
        assert await gh.get_user("../rate_limit") is None
        assert await gh.user_connections("bad/name", "following") == []
    assert calls["n"] == 1


async def test_fetch_profile_rest_without_token():
    from tests.conftest import rest_payload, user_node

    user, repos = rest_payload(user_node(4))

    def handler(req):
        assert "authorization" not in req.headers
        if req.url.path == "/users/dev4":
            return httpx.Response(200, json=user)
        if req.url.path == "/users/dev4/repos":
            assert req.url.params["type"] == "owner" and req.url.params["sort"] == "pushed"
            return httpx.Response(200, json=repos)
        return httpx.Response(404, json={"message": "Not Found"})
    async with GitHubClient(None, transport=httpx.MockTransport(handler), sleep=_nosleep) as gh:
        node = await gh.fetch_profile_rest("dev4")
        assert node["databaseId"] == 1004 and node["_source"] == "rest" and node["topRepos"]["nodes"][0]["name"] == "api4"
        assert await gh.fetch_profile_rest("nobody") is None
        assert gh.request_count == 3


async def test_repo_contributors_skips_bots_and_handles_empty_repos():
    def handler(req):
        if req.url.path == "/repos/acme/empty/contributors":
            return httpx.Response(204)
        assert req.url.path == "/repos/acme/proj/contributors"
        return httpx.Response(200, json=[{"id": 1, "node_id": "A", "login": "ann", "type": "User"},
                                         {"id": 2, "node_id": "B", "login": "dependabot[bot]", "type": "Bot"}])
    async with client_with(handler) as gh:
        assert await gh.repo_contributors("acme", "proj") == [{"id": 1, "node_id": "A", "login": "ann"}]
        assert await gh.repo_contributors("acme", "empty") == []  # 204 No Content, not retried
        assert await gh.repo_contributors("acme", "bad name") == []


async def test_status_499_is_retried():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        return httpx.Response(499) if calls["n"] == 1 else httpx.Response(200, json={"total_count": 0, "items": []})
    async with client_with(handler) as gh:
        await gh.search_users("q")
    assert calls["n"] == 2
