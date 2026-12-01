"""Background search jobs: direct, network and hybrid discovery.

* Direct search: GitHub REST user search (location x language), sharded past the 1,000-result cap.
* Network search: breadth-first exploration of seed developers' public followers / following
  lists, within a depth limit and a per-profile connection limit. Only seeds and developers who
  qualified themselves are explored further, so the walk never spreads through unrelated accounts.
* Hybrid search: direct search for part of the target, then the networks of its first qualified
  results (plus any seeds you entered), then direct search again if more are needed.

Every discovered account is recorded once per job (search_job_profiles, keyed by GitHub id). That
deduplicates overlapping shards and cycles in the follow graph, and makes jobs resumable. Profiles
are fetched in batched GraphQL calls and qualified independently (services/matching.py): nothing
is assumed from who someone follows.

One job runs at a time inside the FastAPI process (asyncio task). Progress is held in memory for
the SSE stream and checkpointed to SQLite after every page.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import timedelta

from sqlalchemy import delete, select

from app.config import get_settings
from app.database import session_scope
from app.integrations.github.client import (
    LOGIN_RE,
    GitHubAuthError,
    GitHubCancelled,
    GitHubClient,
    GitHubError,
    GitHubServerError,
)
from app.integrations.github.parsing import ProfileData, is_incomplete, parse_profile, resume_links_in_readme
from app.integrations.github.search_query import (
    SEARCH_RESULT_CAP,
    Shard,
    build_user_query,
    empty_search_message,
    initial_shards,
    max_created_for,
    narrowing_filters,
    split_shard,
)
from app.models import JOB_RESUMABLE, ProfileCache, utcnow
from app.repositories import candidates as cand_repo
from app.repositories import jobs as job_repo
from app.repositories import preferences as prefs_repo
from app.repositories import profiles as profile_repo
from app.services.location import search_terms_for
from app.services.matching import QUALIFIED, REVIEW, Criteria, Qualification, no_match_message, qualify
from app.services.profile_archive import archive_if_over_limit

log = logging.getLogger("devsource.search")

MAX_PAGES_PER_SHARD = SEARCH_RESULT_CAP // 100
# A profile batch larger than this is retried only briefly, then split in half when GitHub keeps
# failing on it (502s / timeouts on the heavy profile query). Smaller batches get the full retries.
MIN_SPLIT_BATCH = 5
SPLIT_RETRIES = 2
README_BATCH = 10  # profile READMEs read per GraphQL request (resume links)

MODES = ("direct", "network", "hybrid")
# What the finder offers: Broad = GitHub search by filters; Deep = the same, then the networks of the best matches
MODE_ALIASES = {"broad": "direct", "deep": "hybrid"}
MAX_SEEDS = 10
HYBRID_DIRECT_SHARE = 0.5
# Phases per mode: (kind, share of max_results at which the phase hands over to the next one)
PHASES: dict[str, list[tuple[str, float]]] = {
    "direct": [("direct", 1.0)],
    "network": [("network", 1.0)],
    "hybrid": [("direct", HYBRID_DIRECT_SHARE), ("network", 1.0), ("direct", 1.0)],
}
RELATIONS = ("followers", "following")
REPO_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
REPO_SEED_CONTRIBUTORS = 20  # a repository seed adds its top contributors (by commits) as seeds
_SEED_PREFIX_RE = re.compile(r"^(?:https?://)?(?:www\.)?github\.com/", re.IGNORECASE)


class SearchConflict(Exception):
    pass


class SearchParamsError(ValueError):
    """Invalid search parameters; the message is shown to the user."""


class JobStop(Exception):
    """End a job early with a final status (request budget reached, no usable seeds)."""

    def __init__(self, status: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass
class Found:
    """A GitHub account the job discovered, and how."""

    github_id: int
    node_id: str | None
    login: str | None
    depth: int = 0
    source: str = "direct"  # direct | seed | network
    via_login: str | None = None
    relation: str | None = None  # follower (follows via_login) | following (followed by via_login)


@dataclass
class _Run:
    """Per-run settings shared by the phases."""

    gh: GitHubClient
    params: dict
    criteria: Criteria
    since: str
    activity_days: int
    cache_days: int
    sem: asyncio.Semaphore
    graphql: bool = True  # with a token: batched GraphQL; without: public REST, 2 requests per profile


@dataclass
class Progress:
    job_id: int | None = None
    status: str = "idle"
    message: str | None = None
    mode: str = "direct"
    authenticated: bool = True  # False: no token, GitHub's public limits (60 requests / hour)
    phase: str | None = None  # direct | network
    discovered: int = 0
    processed: int = 0
    matched: int = 0  # qualified candidates
    review: int = 0  # information missing: left for manual review
    rejected: int = 0
    duplicates: int = 0
    known: int = 0  # already candidates, skipped because of "only new people"
    fail_counts: dict = field(default_factory=dict)  # criterion -> rejected profiles that failed it (this run)
    errors: int = 0
    cache_hits: int = 0
    api_requests: int = 0
    request_budget: int = 0
    max_results: int = 0
    shard_index: int = 0
    shard_total: int = 0
    seeds: int = 0
    frontier: int = 0  # profiles whose networks are still to explore
    depth: int = 0  # depth currently being explored
    current_query: str | None = None
    last_error: str | None = None
    elapsed_base: float = 0.0
    run_started: float | None = None
    rate: dict = field(default_factory=dict)

    @property
    def elapsed(self) -> float:
        extra = (time.monotonic() - self.run_started) if self.run_started else 0.0
        return round(self.elapsed_base + extra, 1)

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("run_started", None)
        d.pop("elapsed_base", None)
        d["elapsed"] = self.elapsed
        return d


def parse_seeds(value) -> list[str]:
    """Seed usernames from a list or a comma / space separated string ("@login" and profile URLs work)."""
    text = ",".join(str(v) for v in value) if isinstance(value, list) else str(value or "")
    seeds: list[str] = []
    seen: set[str] = set()
    for item in re.split(r"[\s,;]+", text):
        seed = _SEED_PREFIX_RE.sub("", item.strip()).strip("/").lstrip("@")
        seed = re.sub(r"\.git$", "", seed)
        if not seed:
            continue
        owner, _, repo = seed.partition("/")
        valid = LOGIN_RE.fullmatch(owner) and (not repo or REPO_NAME_RE.fullmatch(repo))
        if not valid:
            raise SearchParamsError(f"'{item[:60]}' is not a GitHub username or repository (owner/name).")
        if seed.lower() not in seen:
            seen.add(seed.lower())
            seeds.append(seed)
    if len(seeds) > MAX_SEEDS:
        raise SearchParamsError(f"Use at most {MAX_SEEDS} seeds.")
    return seeds


def normalize_params(p: dict) -> dict:
    """Clamp and clean user-supplied search parameters. Raises SearchParamsError for unusable input."""

    def num(key, default, lo, hi):
        value = p.get(key)
        if value is None or value == "":
            return default
        try:
            return max(lo, min(hi, int(value)))
        except (TypeError, ValueError):
            return default

    country = p.get("country") or "US"
    mode = str(p.get("mode") or "direct").lower()
    mode = MODE_ALIASES.get(mode, mode)
    mode = mode if mode in MODES else "direct"
    seeds = parse_seeds(p.get("seeds"))
    if mode == "network" and not seeds:
        raise SearchParamsError("Network search needs at least one seed GitHub username.")
    return {
        "mode": mode,
        "country": country if country in ("US", "IN", "ANY") else "US",
        "region": str(p.get("region") or "").strip()[:80],
        "language": str(p.get("language") or "Python").strip()[:40],
        "role": str(p.get("role") or "All")[:60],
        "activity_days": num("activity_days", 90, 0, 365),
        "keywords": str(p.get("keywords") or "").strip()[:200],
        "company": str(p.get("company") or "").strip()[:100],
        "name": str(p.get("name") or "").replace('"', "").strip()[:100],  # a person's name to look for
        "max_results": num("max_results", 200, 1, 5000),
        "min_followers": num("min_followers", 0, 0, 100000),
        "min_repos": num("min_repos", 0, 0, 10000),
        "min_account_years": num("min_account_years", 0, 0, 20),
        "hireable_only": bool(p.get("hireable_only")),
        "require_email": bool(p.get("require_email")),
        "require_any_contact": bool(p.get("require_any_contact")),
        "ignore_cache": bool(p.get("ignore_cache")),
        "review_unknown": bool(p.get("review_unknown", True)),
        "new_only": bool(p.get("new_only")),  # skip people who are already candidates
        "request_budget": num("request_budget", 1000, 20, 20000),
        # network / hybrid
        "seeds": seeds,
        "max_depth": num("max_depth", 2, 1, 3),
        "neighbors_limit": num("neighbors_limit", 100, 10, 500),
        "auto_seeds": num("auto_seeds", 5, 0, 10),
    }


def _upgrade_checkpoint(ck: dict) -> dict:
    """Checkpoints from before network search held the direct-search state at the top level."""
    if "shards" in ck and "direct" not in ck:
        return {"phase": 0, "direct": {"shards": ck["shards"], "shard_index": ck.get("shard_index", 0),
                                       "page": ck.get("page", 1)}}  # fmt: skip
    return ck


class SearchJobManager:
    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._resume_event = asyncio.Event()
        self._resume_event.set()
        self._cancel = False
        self._stopping = False
        self.progress = Progress()
        self.last_rate: dict = {}
        self._req_base = 0

    # ----------------------------------------------------------- public API
    @property
    def active(self) -> bool:
        return self._task is not None and not self._task.done()

    def snapshot(self) -> dict:
        d = self.progress.to_dict()
        d["rate"] = self.last_rate
        d["active"] = self.active
        return d

    async def start(self, params: dict) -> int:
        if self.active:
            raise SearchConflict("A search is already running. Pause or cancel it first.")
        params = normalize_params(params)
        with session_scope() as db:
            job = job_repo.create(db, params)
            job_id = job.id
            prefs_repo.set_many(db, {"last_search": params})
        self._launch(job_id)
        return job_id

    async def resume(self, job_id: int) -> None:
        if self.active and self.progress.job_id == job_id and self.progress.status == "paused":
            self._set_status("running", "Resumed")
            self._resume_event.set()
            return
        if self.active:
            raise SearchConflict("Another search is running.")
        with session_scope() as db:
            job = job_repo.get(db, job_id)
            if job is None or job.status not in JOB_RESUMABLE:
                raise SearchConflict("This search cannot be resumed.")
        self._launch(job_id)

    def pause(self, job_id: int) -> None:
        if self.active and self.progress.job_id == job_id and self.progress.status == "running":
            self._resume_event.clear()
            self._set_status("paused", "Paused - finishing the current batch")

    def cancel(self, job_id: int) -> None:
        if self.active and self.progress.job_id == job_id:
            self._cancel = True
            self._resume_event.set()
            self.progress.message = "Cancelling..."

    async def shutdown(self) -> None:
        if self.active and self._task:
            self._stopping = True
            self._cancel = True
            self._resume_event.set()
            try:
                await asyncio.wait_for(self._task, timeout=15)
            except (TimeoutError, asyncio.CancelledError):
                self._task.cancel()

    async def refresh_candidate(self, candidate_id: int) -> None:
        """Re-fetch one candidate from GitHub (used by the drawer)."""
        settings = get_settings()
        with session_scope() as db:
            c = cand_repo.get(db, candidate_id)
            if c is None or not c.node_id:
                raise GitHubError("Candidate has no GitHub node id")
            node_id, login = c.node_id, c.login
        token = settings.github_token.get_secret_value() if settings.github_token else None
        since = (utcnow() - timedelta(days=90)).strftime("%Y-%m-%dT%H:%M:%SZ")
        nodes: list[dict] = []
        if token:
            try:
                async with GitHubClient(token) as gh:
                    nodes = await gh.fetch_profiles([node_id], since)
                    await self._readme_into(gh, nodes)
                    self.last_rate = gh.rate.to_dict()
            except GitHubAuthError:
                token = None  # the saved token was rejected: fetch the public profile without it
        if not token:
            async with GitHubClient(None) as gh:
                node = await gh.fetch_profile_rest(login)
                nodes = [node] if node else []
                await self._readme_into(gh, nodes)
                self.last_rate = gh.rate.to_dict()
        prof = parse_profile(nodes[0]) if nodes else None
        if prof is None:
            raise GitHubError("Profile not found on GitHub")
        await asyncio.to_thread(self._upsert_one, prof)

    @staticmethod
    async def _readme_into(gh: GitHubClient, nodes: list[dict]) -> None:
        """Refresh: read the profile README for resume links too (a failed lookup keeps earlier links)."""
        if not nodes or not nodes[0].get("login"):
            return
        login = nodes[0]["login"]
        try:
            texts = await gh.profile_readmes([login])
        except GitHubAuthError:
            raise
        except GitHubError as exc:
            log.info("Could not read @%s's profile README: %s", login, exc)
            return
        if login in texts:
            nodes[0]["_readmeResumes"] = resume_links_in_readme(texts[login], login, nodes[0].get("name"))

    # ------------------------------------------------------------ internals
    @staticmethod
    def _upsert_one(prof: ProfileData) -> None:
        with session_scope() as db:
            cand_repo.upsert_profile(db, prof)

    def _launch(self, job_id: int) -> None:
        self._cancel = False
        self._stopping = False
        self._resume_event.set()
        self._task = asyncio.create_task(self._run(job_id), name=f"search-job-{job_id}")

    def _set_status(self, status: str, message: str | None = None) -> None:
        self.progress.status = status
        if message is not None:
            self.progress.message = message
        job_id = self.progress.job_id
        if job_id:
            with session_scope() as db:
                job = job_repo.get(db, job_id)
                if job:
                    job.status = status
                    job.message = message

    async def _wait_if_paused(self) -> None:
        if not self._resume_event.is_set():
            started = self.progress.run_started
            if started:
                self.progress.elapsed_base += time.monotonic() - started
                self.progress.run_started = None
            await self._resume_event.wait()
            self.progress.run_started = time.monotonic()

    async def _gate(self) -> None:
        """Before every GitHub page request: honor pause, cancel and the request budget."""
        await self._wait_if_paused()
        if self._cancel:
            raise GitHubCancelled()
        p = self.progress
        if p.request_budget and p.api_requests >= p.request_budget:
            raise JobStop("completed", f"Stopped at the API request budget ({p.request_budget} requests).")

    def _target_reached(self) -> bool:
        return self.progress.matched >= self.progress.max_results

    def _sync(self, gh: GitHubClient) -> None:
        self.last_rate = gh.rate.to_dict()
        self.progress.api_requests = self._req_base + gh.request_count

    def _store_counters(self, job) -> None:
        p = self.progress
        job.discovered, job.processed, job.matched = p.discovered, p.processed, p.matched
        job.review, job.rejected, job.duplicates = p.review, p.rejected, p.duplicates
        job.errors, job.cache_hits, job.api_requests = p.errors, p.cache_hits, p.api_requests
        job.duration_seconds = p.elapsed

    def _save_checkpoint(self, ck: dict) -> None:
        with session_scope() as db:
            job = job_repo.get(db, self.progress.job_id)
            if job is None:
                return
            job.checkpoint = dict(ck)
            self._store_counters(job)

    def _record_error(self, msg: str) -> None:
        p = self.progress
        p.errors += 1
        p.last_error = msg[:300]
        log.warning("Search job %s error: %s", p.job_id, msg)
        with session_scope() as db:
            job = job_repo.get(db, p.job_id)
            if job:
                job.error_log = ([*job.error_log, {"at": utcnow().isoformat(), "message": msg[:300]}])[-50:]

    async def _run(self, job_id: int) -> None:
        settings = get_settings()
        problem = None
        with session_scope() as db:
            job = job_repo.get(db, job_id)
            ck = _upgrade_checkpoint(dict(job.checkpoint or {}))
            runtime = prefs_repo.get(db, "runtime") or {}
            try:
                params = normalize_params(dict(job.params))  # fills in options added since the job was created
            except SearchParamsError as exc:
                params, problem = dict(job.params), str(exc)
            self.progress = Progress(
                job_id=job_id, status="running", message="Starting search", mode=params.get("mode", "direct"),
                discovered=job.discovered, processed=job.processed, matched=job.matched, review=job.review,
                rejected=job.rejected, duplicates=job.duplicates, errors=job.errors, cache_hits=job.cache_hits,
                api_requests=job.api_requests, request_budget=params.get("request_budget", 0),
                max_results=params.get("max_results", 200), elapsed_base=job.duration_seconds or 0.0,
                run_started=time.monotonic(),
            )  # fmt: skip
            self._req_base = job.api_requests or 0
            job.status = "running"
            job.started_at = job.started_at or utcnow()
            job.message = "Running"

        if problem:
            self._finish("failed", problem)
            return
        # The token is optional: without one, GitHub's public REST limits apply (about 60 requests / hour).
        # A saved token GitHub no longer accepts (deleted, expired) must not stop the search.
        token = settings.github_token.get_secret_value() if settings.github_token else None
        token = await self._usable_token(token)
        self.progress.authenticated = bool(token)
        if not token:
            self.progress.message = "No GitHub token: public limits (about 30 profiles per hour)"

        activity_days = params.get("activity_days") or 0
        phases = PHASES[params["mode"]]
        try:
            async with GitHubClient(token, should_cancel=lambda: self._cancel) as gh:
                run = _Run(
                    gh=gh, params=params, criteria=Criteria.from_params(params),
                    since=(utcnow() - timedelta(days=activity_days or 365)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    activity_days=activity_days,
                    cache_days=max(0, int(runtime.get("profile_cache_days", 7) or 0)),
                    sem=asyncio.Semaphore(max(1, min(int(runtime.get("concurrency", 4) or 4), 8))),
                    graphql=bool(token),
                )  # fmt: skip
                await self._evaluate_pending(run)
                while ck.get("phase", 0) < len(phases) and not self._target_reached():
                    kind, share = phases[ck.get("phase", 0)]
                    self.progress.phase = kind
                    if kind == "direct":
                        await self._direct_phase(run, ck, max(1, math.ceil(self.progress.max_results * share)))
                    else:
                        await self._network_phase(run, ck)
                    ck["phase"] = ck.get("phase", 0) + 1
                    self._save_checkpoint(ck)
                p = self.progress
                empty = None
                if p.discovered == 0 and any(kind == "direct" for kind, _ in phases):
                    empty = await self._explain_empty(run)  # say which filter to loosen, not just "complete"

            p = self.progress
            if self._target_reached():
                self._finish("completed", f"Reached the maximum of {p.max_results} qualified candidates")
            elif empty:
                self._finish("completed", empty)
            elif p.matched == 0 and p.review == 0 and (p.processed or p.known):
                self._finish("completed", no_match_message(p.processed, p.fail_counts, p.known))
            else:
                self._finish("completed", "Search complete - no more profiles within the configured limits")
        except JobStop as stop:
            self._finish(stop.status, stop.message)
        except GitHubCancelled:
            if self._stopping:
                self._finish("interrupted", "Stopped with the application. Resume to continue.")
            else:
                self._finish("cancelled", "Cancelled")
        except GitHubAuthError as exc:  # the token stopped working during the search
            self._record_error(str(exc))
            self._finish("failed", "GitHub stopped accepting the token during the search. Resume to continue "
                                   "(it continues without the token if GitHub still rejects it).")  # fmt: skip
        except Exception as exc:  # never crash the server because of a job
            log.exception("Search job %s failed", job_id)
            self._record_error(f"Unexpected error: {exc}")
            self._finish("failed", f"Stopped after an unexpected error: {exc}. You can resume it.")

    async def _usable_token(self, token: str | None) -> str | None:
        """The saved token if GitHub accepts it; None (search without it) if GitHub rejects it."""
        if not token:
            return None
        try:
            async with GitHubClient(token, max_retries=1, should_cancel=lambda: self._cancel) as gh:
                self.last_rate = await gh.rate_limit()  # free: /rate_limit does not count against the limits
            return token
        except GitHubAuthError:
            self._record_error("GitHub rejected the saved token (deleted or expired), so this search runs without it. "
                               "Add a new token or remove it in Settings.")  # fmt: skip
            return None
        except GitHubError:
            return token  # GitHub not reachable right now: keep the token; the search retries on its own

    # ------------------------------------------------------------- direct search
    async def _direct_phase(self, run: _Run, ck: dict, cap: int) -> None:
        """GitHub user search, shard by shard and page by page, until `cap` qualified candidates."""
        params, page_size = run.params, get_settings().search_page_size
        d = ck.setdefault("direct", {})
        if not d.get("shards"):
            country = None if params.get("country") == "ANY" else params.get("country")
            terms = search_terms_for(country, params.get("region"))
            d.update(shards=[s.to_dict() for s in initial_shards(terms)], shard_index=0, page=1)
        shards: list[dict] = d["shards"]
        max_created = max_created_for(params.get("min_account_years"))
        self.progress.shard_total = len(shards)

        while d["shard_index"] < len(shards) and self.progress.matched < cap:
            await self._gate()
            idx, page = d["shard_index"], d["page"]
            shard = Shard.from_dict(shards[idx])
            q = build_user_query(
                shard, params.get("language"), params.get("min_followers"), params.get("min_repos"), max_created,
                name=params.get("name"),
            )  # fmt: skip
            self.progress.current_query = q
            self.progress.shard_index = idx
            self.progress.message = f"Searching {shard.location or 'all locations'} (page {page})"
            try:
                res = await run.gh.search_users(q, page=page, per_page=page_size)
            except (GitHubAuthError, GitHubCancelled):
                raise
            except GitHubError as exc:
                self._record_error(f"Search failed for '{q}': {exc}")
                d.update(shard_index=idx + 1, page=1)
                continue
            finally:
                self._sync(run.gh)

            if page == 1 and res["total_count"] > SEARCH_RESULT_CAP:
                pieces = split_shard(shard)
                if len(pieces) > 1:
                    shards[idx : idx + 1] = [s.to_dict() for s in pieces]
                    self.progress.shard_total = len(shards)
                    self._save_checkpoint(ck)
                    continue

            items = [it for it in res["items"] if it.get("id") is not None]
            fresh = self._count_page(ck, f"direct:{page}:{json.dumps(shards[idx], sort_keys=True)}", len(items))
            self.progress.message = f"Searching {shard.location or 'all locations'} (page {page}): checking profiles"
            await self._discover(run, [Found(int(it["id"]), it.get("node_id"), it.get("login")) for it in items],
                                 fresh=fresh)  # fmt: skip

            if len(res["items"]) < page_size or page >= MAX_PAGES_PER_SHARD:
                d.update(shard_index=idx + 1, page=1)
            else:
                d["page"] = page + 1
            self._save_checkpoint(ck)
        self.progress.current_query = None

    async def _explain_empty(self, run: _Run) -> str:
        """GitHub returned nobody: ask it how many people match with each filter left out (one search request
        each, on the broadest location term), so the message can say which filter to loosen."""
        p = run.params
        country = None if p.get("country") == "ANY" else p.get("country")
        location = search_terms_for(country, p.get("region"))[0] or None
        country_wide = search_terms_for(country, None)[0] or None
        base = {"location": location, "language": p.get("language"), "min_followers": p.get("min_followers"),
                "min_repos": p.get("min_repos"), "max_created": max_created_for(p.get("min_account_years")),
                "name": p.get("name")}  # fmt: skip
        self.progress.message = "Nobody found: checking which filter is too narrow"
        counts: list[tuple[str, int]] = []
        for key, label in narrowing_filters(p, country_wide):
            q = dict(base)
            if key == "region":
                q["location"] = country_wide
            elif key == "country":
                q["location"] = None
            elif key == "min_account_years":
                q["max_created"] = None
            else:
                q[key] = None
            query = build_user_query(Shard(q["location"] or ""), q["language"], q["min_followers"], q["min_repos"],
                                     q["max_created"], name=q["name"])  # fmt: skip
            try:
                res = await run.gh.search_users(query, page=1, per_page=1)
            except (GitHubAuthError, GitHubCancelled):
                raise
            except GitHubError as exc:
                log.info("Could not check the filters of an empty search: %s", exc)
                return "GitHub found no users matching these filters. Loosen some of them and search again."
            finally:
                self._sync(run.gh)
            counts.append((label, int(res.get("total_count") or 0)))
        return empty_search_message(counts, location)

    # ------------------------------------------------------------ network search
    async def _network_phase(self, run: _Run, ck: dict) -> None:
        """Breadth-first walk over seeds' followers / following, within the depth and connection limits."""
        job_id, max_depth = self.progress.job_id, run.params["max_depth"]
        n = ck.setdefault("network", {})
        if not n.get("seeded"):
            await self._seed(run, ck)
            n["seeded"] = True
            self._save_checkpoint(ck)
        with session_scope() as db:
            self.progress.seeds = job_repo.seed_count(db, job_id)
        if not self.progress.seeds:
            if run.params["mode"] == "network":
                raise JobStop("failed", "None of the seed usernames could be found on GitHub.")
            return

        while not self._target_reached():
            await self._gate()
            with session_scope() as db:
                node = job_repo.next_frontier(db, job_id, max_depth)
                self.progress.frontier = job_repo.frontier_count(db, job_id, max_depth)
            if node is None:
                break
            resume_rel = n.get("relation") if n.get("node") == node.github_id else None
            start = RELATIONS.index(resume_rel) if resume_rel in RELATIONS else 0
            for relation in RELATIONS[start:]:
                page = int(n.get("page") or 1) if relation == resume_rel else 1
                await self._expand(run, ck, node, relation, page)
                if self._target_reached():
                    return
            with session_scope() as db:
                job_repo.mark_expanded(db, job_id, node.github_id)
            n.update(node=None, relation=None, page=1)
            self._save_checkpoint(ck)
        self.progress.frontier = 0

    async def _seed(self, run: _Run, ck: dict) -> None:
        """Resolve the seeds: usernames, and repositories (owner/name) whose top contributors become seeds.
        Seeds are candidates too, qualified like anyone else."""
        found: list[Found] = []
        for seed in run.params.get("seeds") or []:
            await self._gate()
            is_repo = "/" in seed
            self.progress.message = f"Reading {seed}'s top contributors" if is_repo else f"Looking up seed @{seed}"
            try:
                if is_repo:
                    owner, repo = seed.split("/", 1)
                    users = await run.gh.repo_contributors(owner, repo, REPO_SEED_CONTRIBUTORS)
                else:
                    user = await run.gh.get_user(seed)
                    users = [user] if user else []
            except (GitHubAuthError, GitHubCancelled):
                raise
            except GitHubError as exc:
                self._record_error(f"Seed {seed}: {exc}")
                continue
            finally:
                self._sync(run.gh)
            if not users:
                self._record_error(f"Seed {seed} has no public contributors (or was not found)" if is_repo else
                                   f"Seed @{seed} was not found on GitHub (or is not a personal account)")  # fmt: skip
                continue
            found += [Found(u["id"], u["node_id"], u["login"], 0, "seed", seed if is_repo else None,
                            "contrib" if is_repo else None) for u in users]  # fmt: skip
        fresh = self._count_page(ck, "seeds", len(found))
        await self._discover(run, found, fresh=fresh)
        ids = [f.github_id for f in found]
        with session_scope() as db:
            if run.params["mode"] == "hybrid" and run.params.get("auto_seeds"):
                ids += job_repo.top_direct_qualified(db, self.progress.job_id, run.params["auto_seeds"])
            job_repo.promote_seeds(db, self.progress.job_id, ids)

    async def _expand(self, run: _Run, ck: dict, node, relation: str, page: int) -> None:
        """Fetch one relation (followers or following) of `node`, page by page, up to the connection limit."""
        limit = run.params["neighbors_limit"]
        per_page = min(100, limit)
        fetched = (page - 1) * per_page
        rel = "follower" if relation == "followers" else "following"
        self.progress.depth = node.depth + 1
        while fetched < limit and not self._target_reached():
            await self._gate()
            self.progress.message = f"Exploring @{node.login}'s {relation} (depth {node.depth + 1}, page {page})"
            try:
                users = await run.gh.user_connections(node.login, relation, page, per_page)
            except (GitHubAuthError, GitHubCancelled):
                raise
            except GitHubError as exc:
                self._record_error(f"Could not list @{node.login}'s {relation}: {exc}")
                return
            finally:
                self._sync(run.gh)
            got = len(users)
            users = users[: limit - fetched]
            fresh = self._count_page(ck, f"network:{node.github_id}:{relation}:{page}", len(users))
            await self._discover(run, [
                Found(u["id"], u.get("node_id"), u.get("login"), node.depth + 1, "network", node.login, rel)
                for u in users
            ], fresh=fresh)  # fmt: skip
            fetched += len(users)
            ck["network"].update(node=node.github_id, relation=relation, page=page + 1)
            self._save_checkpoint(ck)
            if got < per_page:
                return
            page += 1

    # ---------------------------------------------------- shared evaluation path
    def _count_page(self, ck: dict, key: str, n: int) -> bool:
        """Count a page of accounts as discovered, once. A resumed job reads again the page it stopped on;
        that page was counted the first time, so its accounts are neither discovered nor duplicates again.
        Returns False for such a re-read page."""
        if ck.get("counted") == key:
            return False
        self.progress.discovered += n
        ck["counted"] = key
        self._save_checkpoint(ck)
        return True

    async def _discover(self, run: _Run, found: list[Found], fresh: bool = True) -> None:
        """Register newly seen accounts (skipping ones this job already saw), then evaluate them."""
        if not found:
            return
        new = await asyncio.to_thread(self._register, found)
        if fresh:
            self.progress.duplicates += len(found) - len(new)
        await self._evaluate(run, new)

    def _register(self, found: list[Found]) -> list[Found]:
        with session_scope() as db:
            new = job_repo.register_profiles(db, self.progress.job_id, [asdict(f) for f in found])
        return [Found(**f) for f in new]

    async def _evaluate_pending(self, run: _Run) -> None:
        """Accounts registered but not evaluated when the job last stopped."""
        while True:
            with session_scope() as db:
                rows = job_repo.pending_profiles(db, self.progress.job_id)
                found = [Found(r.github_id, r.node_id, r.login, r.depth, r.source, r.via_login, r.relation)
                         for r in rows]  # fmt: skip
            if not found:
                return
            await self._gate()
            await self._evaluate(run, found)

    async def _evaluate(self, run: _Run, found: list[Found]) -> None:
        """Fetch profiles (cache first), qualify each one independently, store the results."""
        if not found:
            return
        github_ids = [f.github_id for f in found]
        cached = {} if run.params.get("ignore_cache") or run.cache_days == 0 else await asyncio.to_thread(
            self._load_cache, github_ids, run.cache_days, run.activity_days
        )
        if run.graphql:  # profiles cached without a token lack contributions and pinned projects
            cached = {gid: n for gid, n in cached.items() if n.get("_source") != "rest"}
        self.progress.cache_hits += len(cached)
        missing = [f for f in found if f.github_id not in cached]
        if run.graphql:
            fetched_nodes = await self._fetch_graphql(run, [f.node_id for f in missing if f.node_id])
        else:
            fetched_nodes = await self._fetch_rest(run, [f.login for f in missing if f.login])
        self._sync(run.gh)

        # match by GitHub's numeric id: node ids can come back in a different format than requested
        nodes = {**cached, **{n["databaseId"]: n for n in fetched_nodes if n.get("databaseId") is not None}}
        evaluated: list[tuple[Found, ProfileData | None, Qualification | None]] = []
        for f in found:
            try:
                prof = parse_profile(nodes[f.github_id]) if f.github_id in nodes else None
                q = qualify(prof, run.criteria) if prof else None
            except Exception as exc:  # one malformed profile must never stop the search
                log.exception("Could not read the profile of @%s", f.login)
                self._record_error(f"Skipped @{f.login}: its GitHub profile could not be read ({exc})")
                prof, q = None, None
            if prof is None:
                evaluated.append((f, None, None))
                continue
            self.progress.processed += 1
            evaluated.append((f, prof, q))

        evaluated, readme_nodes = await self._add_readme_resumes(run, evaluated, nodes, cached)
        counts = await asyncio.to_thread(self._persist, fetched_nodes, evaluated, run, nodes, readme_nodes)
        self.progress.matched += counts["qualified"]
        self.progress.review += counts["review"]
        self.progress.rejected += counts["rejected"]
        self.progress.known += counts["known"]
        archived = await asyncio.to_thread(archive_if_over_limit)
        if archived:
            self.progress.message = f"Saved {archived['rows']} profiles to Excel and cleared the profile store"

    async def _add_readme_resumes(self, run: _Run, evaluated: list, nodes: dict[int, dict],
                                  cached: dict[int, dict]) -> tuple[list, list[dict]]:  # fmt: skip
        """Candidates worth keeping (qualified / review) whose profile shows no resume link: look for a link
        labelled resume / CV in their public profile README. The result is kept with the profile
        (`_readmeResumes`, also when nothing is found) so it is looked up once. Returns the evaluations with
        re-read profiles, and the cached profiles that gained a README result."""
        want = {
            f.github_id: prof.login for f, prof, q in evaluated
            if q is not None and q.outcome in (QUALIFIED, REVIEW) and f.github_id in nodes
            and "_readmeResumes" not in nodes[f.github_id] and not any(c.kind == "resume_link" for c in prof.contacts)
        }  # fmt: skip
        if not want:
            return evaluated, []
        self.progress.message = f"Looking for resumes in {len(want)} profile README(s)"
        texts = await self._fetch_readmes(run, list(want.values()))
        out, touched = [], []
        for f, prof, q in evaluated:
            login = want.get(f.github_id)
            if login is not None and login in texts:
                node = nodes[f.github_id]
                node["_readmeResumes"] = resume_links_in_readme(texts[login], login, prof.name)
                prof = parse_profile(node) or prof
                if f.github_id in cached:
                    touched.append(node)
            out.append((f, prof, q))
        return out, touched

    async def _fetch_readmes(self, run: _Run, logins: list[str]) -> dict[str, str | None]:
        """Profile README texts by login (None: they have none). Logins whose lookup failed are left out,
        so they are tried again the next time the profile is seen."""
        texts: dict[str, str | None] = {}

        async def fetch(batch: list[str]) -> None:
            async with run.sem:
                await self._wait_if_paused()
                if self._cancel:
                    raise GitHubCancelled()
                try:
                    texts.update(await run.gh.profile_readmes(batch))
                except (GitHubAuthError, GitHubCancelled):
                    raise
                except GitHubError as exc:
                    log.info("Could not read %s profile README(s): %s", len(batch), exc)
                finally:
                    self._sync(run.gh)

        size = README_BATCH if run.graphql else 1
        await asyncio.gather(*(fetch(logins[i : i + size]) for i in range(0, len(logins), size)))
        return texts

    async def _fetch_graphql(self, run: _Run, node_ids: list[str]) -> list[dict]:
        """With a token: profiles in batched GraphQL requests. Profiles GitHub returned incomplete (null
        repositories, which happens under load) are fetched once more in small batches."""
        batch_size = get_settings().graphql_batch_size

        async def fetch(batch: list[str]) -> list[dict]:
            async with run.sem:
                await self._wait_if_paused()
                if self._cancel:
                    raise GitHubCancelled()
                try:
                    return await self._fetch_batch(run.gh, batch, run.since)
                finally:
                    self.last_rate = run.gh.rate.to_dict()

        batches = [node_ids[i : i + batch_size] for i in range(0, len(node_ids), batch_size)]
        nodes = [n for batch in await asyncio.gather(*(fetch(b) for b in batches)) for n in batch]
        incomplete = [n["id"] for n in nodes if is_incomplete(n) and n.get("id")]
        if incomplete:
            log.info("Re-fetching %s profile(s) GitHub returned incomplete", len(incomplete))
            small = [incomplete[i : i + MIN_SPLIT_BATCH] for i in range(0, len(incomplete), MIN_SPLIT_BATCH)]
            again = {n["id"]: n for b in await asyncio.gather(*(fetch(s) for s in small)) for n in b if n.get("id")}
            nodes = [again.get(n.get("id"), n) if is_incomplete(n) else n for n in nodes]
        return nodes

    async def _fetch_rest(self, run: _Run, logins: list[str]) -> list[dict]:
        """Without a token: one profile at a time over the public REST API (2 requests each)."""

        async def fetch(login: str) -> dict | None:
            async with run.sem:
                await self._wait_if_paused()
                if self._cancel:
                    raise GitHubCancelled()
                try:
                    return await run.gh.fetch_profile_rest(login)
                except (GitHubAuthError, GitHubCancelled):
                    raise
                except GitHubError as exc:
                    self._record_error(f"Profile @{login} failed: {exc}")
                    return None
                finally:
                    self._sync(run.gh)

        return [n for n in await asyncio.gather(*(fetch(x) for x in logins)) if n]

    async def _fetch_batch(self, gh: GitHubClient, batch: list[str], since: str) -> list[dict]:
        """Fetch one batch of profiles. If GitHub keeps failing on it, fetch it as two halves
        instead, so one bad batch loses at most a few profiles and never stops the search."""
        splittable = len(batch) > MIN_SPLIT_BATCH
        try:
            return await gh.fetch_profiles(batch, since, retries=SPLIT_RETRIES if splittable else None)
        except (GitHubAuthError, GitHubCancelled):
            raise
        except GitHubServerError as exc:
            if not splittable:
                self._record_error(f"Profile batch failed: {exc}")
                return []
            log.info("Profile batch of %s failed (%s); retrying as two smaller batches", len(batch), exc)
            mid = len(batch) // 2
            first = await self._fetch_batch(gh, batch[:mid], since)
            return first + await self._fetch_batch(gh, batch[mid:], since)
        except GitHubError as exc:
            self._record_error(f"Profile batch failed: {exc}")
            return []

    @staticmethod
    def _load_cache(github_ids: list[int], cache_days: int, activity_days: int) -> dict[int, dict]:
        if not github_ids:
            return {}
        cutoff = utcnow() - timedelta(days=cache_days)
        with session_scope() as db:
            rows = db.scalars(
                select(ProfileCache).where(
                    ProfileCache.github_id.in_(github_ids),
                    ProfileCache.fetched_at >= cutoff,
                    ProfileCache.activity_days == activity_days,
                )
            ).all()
            # incomplete answers cached before this check existed are fetched again
            return {r.github_id: r.payload for r in rows if not is_incomplete(r.payload)}

    def _persist(self, fetched_nodes: list[dict], evaluated: list, run: _Run, nodes: dict[int, dict],
                 readme_nodes: list[dict] = ()) -> dict:  # fmt: skip
        """Save every fetched profile; store qualified (up to the maximum) and review candidates; record statuses."""
        job_id, p = self.progress.job_id, self.progress
        counts = {"qualified": 0, "review": 0, "rejected": 0, "known": 0}
        statuses: dict[int, str] = {}
        with session_scope() as db:
            # "only new people": candidates you already have are saved and explored, but not counted as results
            known = cand_repo.existing_github_ids(db, [f.github_id for f, _, q in evaluated if q]) \
                if run.params.get("new_only") else set()  # fmt: skip
            if run.cache_days > 0:
                now = utcnow()
                for node in fetched_nodes:
                    if not node.get("id") or is_incomplete(node):  # an incomplete answer is never cached
                        continue
                    row = db.get(ProfileCache, node["id"])
                    if row:
                        row.payload, row.fetched_at, row.activity_days = node, now, run.activity_days
                        row.github_id = node.get("databaseId") or row.github_id
                    else:
                        db.add(ProfileCache(node_id=node["id"], github_id=node.get("databaseId") or 0,
                                            activity_days=run.activity_days, payload=node, fetched_at=now))  # fmt: skip
                for node in readme_nodes:  # cached profiles whose README was just read keep that result
                    row = db.get(ProfileCache, node.get("id") or "")
                    if row:
                        row.payload = dict(node)
            room = max(0, p.max_results - p.matched)
            review_room = (p.max_results - job_repo.count_results(db, job_id, REVIEW)) if run.params.get(
                "review_unknown", True) else 0  # fmt: skip
            for f, prof, q in evaluated:
                if q is None:  # no longer on GitHub, or its batch failed (recorded as a job error)
                    statuses[f.github_id] = "skipped"
                    continue
                statuses[f.github_id] = q.outcome
                profile_repo.upsert(db, prof, nodes.get(f.github_id), outcome=q.outcome, qualification=q.to_dict(),
                                    source=f.source, via_login=f.via_login, job_id=job_id)  # fmt: skip
                if f.github_id in known and q.outcome in (QUALIFIED, REVIEW):
                    counts["known"] += 1
                    continue
                if q.outcome == QUALIFIED:
                    if counts["qualified"] < room and self._store(db, f, prof, q):
                        counts["qualified"] += 1
                elif q.outcome == REVIEW:
                    counts["review"] += 1
                    if review_room > 0 and self._store(db, f, prof, q):
                        review_room -= 1
                else:
                    counts["rejected"] += 1
                    for crit in q.failed:
                        p.fail_counts[crit] = p.fail_counts.get(crit, 0) + 1
            job_repo.set_profile_statuses(db, job_id, statuses)
        return counts

    def _store(self, db, f: Found, prof: ProfileData, q: Qualification) -> bool:
        cid = cand_repo.upsert_profile(db, prof)
        qd = q.to_dict()
        cand_repo.set_qualification(db, cid, qd)
        return job_repo.add_result(
            db, self.progress.job_id, cid, outcome=q.outcome, qualification=qd,
            source=f.source, depth=f.depth, via_login=f.via_login, relation=f.relation,
        )  # fmt: skip

    def _finish(self, status: str, message: str) -> None:
        p = self.progress
        if p.run_started:
            p.elapsed_base += time.monotonic() - p.run_started
            p.run_started = None
        p.status = status
        p.message = message
        p.current_query = None
        with session_scope() as db:
            job = job_repo.get(db, p.job_id)
            if job:
                job.status = status
                job.message = message[:500]
                self._store_counters(job)
                if status in ("completed", "cancelled", "failed"):
                    job.finished_at = utcnow()
                if status in ("completed", "cancelled"):
                    job_repo.clear_profiles(db, p.job_id)  # traversal state is not needed any more
        log.info("Search job %s %s: %s", p.job_id, status, message)


def purge_profile_cache(max_age_days: int) -> int:
    cutoff = utcnow() - timedelta(days=max(1, max_age_days))
    with session_scope() as db:
        res = db.execute(delete(ProfileCache).where(ProfileCache.fetched_at < cutoff))
        return res.rowcount or 0


manager = SearchJobManager()
