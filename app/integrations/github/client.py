"""Async GitHub REST + GraphQL client with rate-limit handling and backoff.

* Reads x-ratelimit-* headers per resource (core / search / graphql).
* When a bucket is exhausted it waits until reset instead of failing.
* Honors Retry-After on secondary rate limits (403/429).
* Exponential backoff with jitter for 5xx, network errors and bodies that are not JSON.
* Raises GitHubServerError when GitHub keeps failing, so callers can retry with a smaller request.
* Never logs the token.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging
import random
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.integrations.github.parsing import rest_to_node
from app.integrations.github.queries import PROFILES_QUERY, VIEWER_QUERY, profile_readme_query

log = logging.getLogger("devsource.github")

API_URL = "https://api.github.com"
USER_AGENT = "DevSource/0.1 (personal recruiting tool)"


class GitHubError(Exception):
    pass


class GitHubAuthError(GitHubError):
    pass


class GitHubCancelled(GitHubError):
    pass


class GitHubServerError(GitHubError):
    """GitHub kept failing on the request (5xx, a body that is not JSON, a GraphQL timeout).

    Typical for a GraphQL query that is too expensive: a smaller request may succeed.
    """


class GitHubNotFound(GitHubError):
    pass


# GitHub usernames: alphanumeric or single hyphens, no leading/trailing hyphen, at most 39 characters
LOGIN_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}$")


@dataclass
class Bucket:
    limit: int | None = None
    remaining: int | None = None
    reset_at: float | None = None  # epoch seconds

    def to_dict(self) -> dict:
        return {"limit": self.limit, "remaining": self.remaining, "reset_at": self.reset_at}


@dataclass
class RateLimitState:
    buckets: dict[str, Bucket] = field(
        default_factory=lambda: {"core": Bucket(), "search": Bucket(), "graphql": Bucket()}
    )
    waiting_until: float | None = None
    waiting_reason: str | None = None

    def update_from_headers(self, headers: httpx.Headers) -> None:
        resource = headers.get("x-ratelimit-resource")
        if not resource:
            return
        b = self.buckets.setdefault(resource, Bucket())
        try:
            if "x-ratelimit-limit" in headers:
                b.limit = int(headers["x-ratelimit-limit"])
            if "x-ratelimit-remaining" in headers:
                b.remaining = int(headers["x-ratelimit-remaining"])
            if "x-ratelimit-reset" in headers:
                b.reset_at = float(headers["x-ratelimit-reset"])
        except ValueError:
            pass

    def to_dict(self) -> dict:
        return {
            **{k: v.to_dict() for k, v in self.buckets.items()},
            "waiting_until": self.waiting_until,
            "waiting_reason": self.waiting_reason,
        }


def _is_timeout(error: dict) -> bool:
    """GitHub reports a GraphQL query that ran too long as an error, often with HTTP 200."""
    message = str(error.get("message") or "").lower()
    return "timeout" in message or "something went wrong while executing your query" in message


SleepFn = Callable[[float], Awaitable[None]]


class GitHubClient:
    def __init__(
        self,
        token: str | None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        max_retries: int = 5,
        sleep: SleepFn | None = None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> None:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": USER_AGENT,
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._client = httpx.AsyncClient(
            base_url=API_URL,
            headers=headers,
            timeout=httpx.Timeout(30.0, connect=10.0),
            transport=transport,
        )
        self.rate = RateLimitState()
        self.max_retries = max_retries
        self._sleep = sleep or asyncio.sleep
        self._should_cancel = should_cancel or (lambda: False)
        self.request_count = 0
        self.authenticated = bool(token)

    async def __aenter__(self) -> GitHubClient:
        return self

    async def __aexit__(self, *exc) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    # ------------------------------------------------------------------ core
    async def _wait(self, seconds: float, reason: str) -> None:
        seconds = max(0.0, min(seconds, 3700.0))
        self.rate.waiting_until = time.time() + seconds
        self.rate.waiting_reason = reason
        log.info("GitHub wait %.0fs: %s", seconds, reason)
        try:
            # sleep in small slices so cancellation is responsive
            left = seconds
            while left > 0:
                if self._should_cancel():
                    raise GitHubCancelled()
                step = min(left, 1.0)
                await self._sleep(step)
                left -= step
        finally:
            self.rate.waiting_until = None
            self.rate.waiting_reason = None

    async def _preflight(self, resource: str) -> None:
        b = self.rate.buckets.get(resource)
        if b and b.remaining == 0 and b.reset_at:
            delay = b.reset_at - time.time() + 1
            if delay > 0:
                await self._wait(delay, f"{resource} rate limit exhausted")

    async def request_json(
        self,
        method: str,
        url: str,
        *,
        resource: str = "core",
        retries: int | None = None,
        expect: type = dict,
        **kwargs,
    ) -> Any:
        """Send a request and return its JSON body (an object, or an array with `expect=list`).

        `retries` caps retries of transient failures (network errors, 5xx, a body that is not the
        expected JSON) for this call; it defaults to `max_retries`. Rate-limit waits have their own budget.
        """
        retries = self.max_retries if retries is None else retries
        attempt = 0  # transient failures
        limited = 0  # rate-limit waits
        while True:
            if self._should_cancel():
                raise GitHubCancelled()
            await self._preflight(resource)
            try:
                self.request_count += 1
                resp = await self._client.request(method, url, **kwargs)
            except (httpx.TransportError, httpx.TimeoutException) as exc:
                attempt += 1
                if attempt > retries:
                    raise GitHubError(f"Network error after {attempt - 1} retries: {exc}") from exc
                await self._wait(self._backoff(attempt), f"network error ({type(exc).__name__})")
                continue

            self.rate.update_from_headers(resp.headers)

            if resp.status_code == 401:
                raise GitHubAuthError("GitHub rejected the token (401). Check the token in Settings.")

            if resp.status_code in (403, 429):
                retry_after = resp.headers.get("retry-after")
                remaining = resp.headers.get("x-ratelimit-remaining")
                if retry_after or remaining == "0" or "rate limit" in resp.text.lower():
                    limited += 1
                    if limited > self.max_retries + 3:
                        raise GitHubError("Rate limited repeatedly; giving up for now.")
                    if retry_after:
                        delay = float(retry_after)
                    elif remaining == "0" and resp.headers.get("x-ratelimit-reset"):
                        delay = float(resp.headers["x-ratelimit-reset"]) - time.time() + 1
                    else:
                        delay = 60.0 * limited  # secondary limit without hint
                    await self._wait(delay, "GitHub rate limit")
                    continue
                raise GitHubError(f"GitHub returned 403: {self._message(resp)}")

            if resp.status_code >= 500 or resp.status_code == 499:  # 499: GitHub gave up on a slow request
                attempt += 1
                if attempt > retries:
                    raise GitHubServerError(f"GitHub server error {resp.status_code}")
                await self._wait(self._backoff(attempt), f"GitHub {resp.status_code}")
                continue

            if resp.status_code == 404:
                raise GitHubNotFound(f"Not found on GitHub: {url}")
            if resp.status_code == 422:
                raise GitHubError(f"Invalid search query: {self._message(resp)}")
            if resp.status_code >= 400:
                raise GitHubError(f"GitHub returned {resp.status_code}: {self._message(resp)}")

            if resp.status_code == 204:  # No Content (e.g. contributors of an empty repository)
                return expect()
            data = self._json_body(resp, expect)
            if data is None:
                # e.g. an empty or HTML body from GitHub's front end after a query timed out
                attempt += 1
                if attempt > retries:
                    raise GitHubServerError(f"GitHub returned an invalid response (HTTP {resp.status_code}, not JSON)")
                await self._wait(self._backoff(attempt), "invalid response from GitHub")
                continue
            return data

    @staticmethod
    def _backoff(attempt: int) -> float:
        return min(60.0, (2 ** (attempt - 1))) + random.uniform(0, 1)  # noqa: S311 - jitter only

    @staticmethod
    def _json_body(resp: httpx.Response, expect: type = dict) -> Any:
        """The parsed body if it is JSON of the expected type (object or array), else None."""
        try:
            data = resp.json()
        except ValueError:  # includes JSONDecodeError and UnicodeDecodeError
            return None
        return data if isinstance(data, expect) else None

    @classmethod
    def _message(cls, resp: httpx.Response) -> str:
        data = cls._json_body(resp)
        return str(data.get("message", ""))[:300] if data is not None else resp.text[:300]

    # ------------------------------------------------------------- endpoints
    async def search_users(self, query: str, page: int = 1, per_page: int = 100) -> dict:
        data = await self.request_json(
            "GET",
            "/search/users",
            resource="search",
            params={"q": query, "page": page, "per_page": per_page},
        )
        return {
            "total_count": int(data.get("total_count") or 0),
            "incomplete": bool(data.get("incomplete_results")),
            "items": [
                {"id": it.get("id"), "node_id": it.get("node_id"), "login": it.get("login")}
                for it in data.get("items") or []
                if it.get("type", "User") == "User"
            ],
        }

    async def graphql(self, query: str, variables: dict | None = None, *, retries: int | None = None) -> dict:
        attempt = 0
        while True:
            payload = await self.request_json(
                "POST",
                "/graphql",
                resource="graphql",
                retries=retries,
                json={"query": query, "variables": variables or {}},
            )
            data = payload.get("data") or {}
            rl = data.get("rateLimit")
            if rl:
                b = self.rate.buckets.setdefault("graphql", Bucket())
                b.remaining = rl.get("remaining", b.remaining)
                b.limit = rl.get("limit", b.limit)
            errors = payload.get("errors") or []
            if any(e.get("type") == "RATE_LIMITED" for e in errors):
                attempt += 1
                if attempt > self.max_retries:
                    raise GitHubError("GraphQL rate limited repeatedly")
                b = self.rate.buckets.get("graphql")
                delay = (b.reset_at - time.time() + 1) if b and b.reset_at else 60.0
                await self._wait(delay, "GraphQL rate limit")
                continue
            fatal = [e for e in errors if e.get("type") not in ("NOT_FOUND", "FORBIDDEN")]
            if fatal and not data.get("nodes"):
                message = "GraphQL error: " + "; ".join(str(e.get("message"))[:200] for e in fatal)
                if any(_is_timeout(e) for e in fatal):
                    raise GitHubServerError(message)
                raise GitHubError(message)
            if errors:
                log.debug("GraphQL partial errors: %s", [e.get("message") for e in errors][:5])
            return data

    async def fetch_profiles(self, node_ids: list[str], since_iso: str, *, retries: int | None = None) -> list[dict]:
        if not node_ids:
            return []
        data = await self.graphql(PROFILES_QUERY, {"ids": node_ids, "since": since_iso}, retries=retries)
        return [n for n in (data.get("nodes") or []) if n]

    async def fetch_profile_rest(self, login: str) -> dict | None:
        """One profile without a token: /users/{login} + /users/{login}/repos (2 core requests),
        returned in the same shape as a GraphQL profile node. None if the account does not exist."""
        if not LOGIN_RE.fullmatch(login or ""):
            return None
        try:
            user = await self.request_json("GET", f"/users/{login}")
        except GitHubNotFound:
            return None
        if user.get("type", "User") != "User" or user.get("id") is None:
            return None
        try:
            repos = await self.request_json(
                "GET", f"/users/{login}/repos", expect=list, params={"type": "owner", "sort": "pushed", "per_page": 30}
            )
        except GitHubNotFound:
            repos = []
        return rest_to_node(user, repos)

    async def profile_readmes(self, logins: list[str]) -> dict[str, str | None]:
        """The text of each user's profile README (repository <login>/<login>), None when they have none.
        With a token: one GraphQL request for the whole list. Without: one REST request per user."""
        logins = [x for x in logins if LOGIN_RE.fullmatch(x or "")]
        if not logins:
            return {}
        if self.authenticated:
            data = await self.graphql(profile_readme_query(len(logins)), {f"l{i}": x for i, x in enumerate(logins)})
            out: dict[str, str | None] = {}
            for i, login in enumerate(logins):
                repo = data.get(f"u{i}") or {}
                out[login] = ((repo.get("a") or {}).get("text") or (repo.get("b") or {}).get("text")) or None
            return out
        out = {}
        for login in logins:
            try:
                body = await self.request_json("GET", f"/repos/{login}/{login}/readme")
            except GitHubNotFound:
                out[login] = None
                continue
            raw = body.get("content") or ""
            if body.get("encoding") != "base64":
                out[login] = raw or None
                continue
            try:
                out[login] = base64.b64decode(raw).decode("utf-8", "replace")
            except (ValueError, binascii.Error):
                out[login] = None
        return out

    async def get_user(self, login: str) -> dict | None:
        """Public account basics for a username, or None if no such user (organizations are skipped)."""
        if not LOGIN_RE.fullmatch(login or ""):
            return None
        try:
            data = await self.request_json("GET", f"/users/{login}")
        except GitHubNotFound:
            return None
        if data.get("type", "User") != "User" or data.get("id") is None:
            return None
        return {"id": int(data["id"]), "node_id": data.get("node_id"), "login": data.get("login")}

    async def repo_contributors(self, owner: str, repo: str, limit: int = 20) -> list[dict]:
        """A repository's top contributors (most commits first); bots and anonymous authors are left out."""
        if not LOGIN_RE.fullmatch(owner or "") or not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", repo or ""):
            return []
        try:
            data = await self.request_json(
                "GET", f"/repos/{owner}/{repo}/contributors", expect=list, params={"per_page": min(100, limit)}
            )
        except GitHubNotFound:
            return []
        return [
            {"id": int(u["id"]), "node_id": u.get("node_id"), "login": u.get("login")}
            for u in data
            if isinstance(u, dict) and u.get("id") is not None and u.get("type", "User") == "User"
        ][:limit]

    async def user_connections(self, login: str, relation: str, page: int = 1, per_page: int = 100) -> list[dict]:
        """One page of a user's public followers (relation="followers") or following list."""
        if relation not in ("followers", "following"):
            raise ValueError(f"Unknown relation {relation!r}")
        if not LOGIN_RE.fullmatch(login or ""):
            return []
        try:
            data = await self.request_json(
                "GET", f"/users/{login}/{relation}", expect=list, params={"per_page": per_page, "page": page}
            )
        except GitHubNotFound:  # account deleted or renamed since it was discovered
            return []
        return [
            {"id": int(u["id"]), "node_id": u.get("node_id"), "login": u.get("login")}
            for u in data
            if isinstance(u, dict) and u.get("id") is not None and u.get("type", "User") == "User"
        ]

    async def viewer(self) -> dict:
        data = await self.graphql(VIEWER_QUERY)
        return {"login": (data.get("viewer") or {}).get("login"), "rate": data.get("rateLimit")}

    async def rate_limit(self) -> dict:
        data = await self.request_json("GET", "/rate_limit")
        res = data.get("resources") or {}
        for name in ("core", "search", "graphql"):
            r = res.get(name)
            if r:
                self.rate.buckets[name] = Bucket(r.get("limit"), r.get("remaining"), r.get("reset"))
        return self.rate.to_dict()
