"""Test configuration: isolated temp data dir + env file, mocked GitHub (no network)."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

import pytest

_TMP = Path(tempfile.mkdtemp(prefix="devsource-test-"))
os.environ["DEVSOURCE_ENV_FILE"] = str(_TMP / "test.env")
os.environ["DEVSOURCE_DATA_DIR"] = str(_TMP / "data")
os.environ["GITHUB_TOKEN"] = "ghp_testtokentesttokentesttoken00"
os.environ["DEVSOURCE_LOG_LEVEL"] = "WARNING"


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(_TMP, ignore_errors=True)


def user_node(i: int, **over) -> dict:
    """A GitHub GraphQL user node like the PROFILES_QUERY returns."""
    node = {
        "databaseId": 1000 + i,
        "id": f"U_node{i}",
        "login": f"dev{i}",
        "name": f"Dev {i}",
        "email": f"dev{i}@example.com" if i % 2 == 0 else "",
        "bio": "Backend engineer building APIs with FastAPI",
        "company": "@Acme",
        "location": "Austin, TX",
        "websiteUrl": f"https://dev{i}.example.com",
        "twitterUsername": None,
        "isHireable": i % 3 == 0,
        "avatarUrl": f"https://avatars.githubusercontent.com/u/{1000 + i}?v=4",
        "url": f"https://github.com/dev{i}",
        "createdAt": "2015-01-01T00:00:00Z",
        "updatedAt": "2026-11-01T00:00:00Z",
        "followers": {"totalCount": 10},
        "repositories": {"totalCount": 5},
        "socialAccounts": {"nodes": [{"provider": "LINKEDIN", "url": f"https://www.linkedin.com/in/dev{i}", "displayName": "x"}]},
        "contributionsCollection": {
            "totalCommitContributions": 20, "totalPullRequestContributions": 2, "totalIssueContributions": 0,
            "totalPullRequestReviewContributions": 0, "totalRepositoryContributions": 1,
        },
        "topRepos": {"nodes": [{
            "name": f"api{i}", "url": f"https://github.com/dev{i}/api{i}", "description": "REST API service",
            "stargazerCount": 3, "pushedAt": "2026-11-10T00:00:00Z", "primaryLanguage": {"name": "Python"},
            "languages": {"nodes": [{"name": "Python"}, {"name": "Shell"}]},
            "repositoryTopics": {"nodes": [{"topic": {"name": "fastapi"}}]},
        }]},
    }
    node.update(over)
    return node


def rest_payload(node: dict) -> tuple[dict, list[dict]]:
    """The same developer as the public REST API returns it: (/users/{login}, /users/{login}/repos)."""
    user = {
        "id": node["databaseId"], "node_id": node["id"], "login": node["login"], "type": "User",
        "name": node["name"], "email": node["email"] or None, "bio": node["bio"], "company": node["company"],
        "location": node["location"], "blog": node["websiteUrl"], "twitter_username": node["twitterUsername"],
        "hireable": node["isHireable"], "avatar_url": node["avatarUrl"], "html_url": node["url"],
        "created_at": node["createdAt"], "updated_at": node["updatedAt"],
        "followers": node["followers"]["totalCount"], "public_repos": node["repositories"]["totalCount"],
    }
    repos = [{
        "name": r["name"], "html_url": r["url"], "description": r["description"], "homepage": r.get("homepageUrl"),
        "stargazers_count": r["stargazerCount"], "pushed_at": r["pushedAt"], "fork": False,
        "language": (r.get("primaryLanguage") or {}).get("name"),
        "topics": [t["topic"]["name"] for t in r["repositoryTopics"]["nodes"]],
    } for r in node["topRepos"]["nodes"]]
    return user, repos


def is_readme_query(body: dict) -> bool:
    return "query Readmes" in (body.get("query") or "")


def readme_reply(body: dict, readmes: dict[str, str] | None = None) -> dict:
    """GraphQL answer to the profile-README query: `readmes` maps login -> README text (others have none)."""
    readmes = readmes or {}
    data = {}
    for key, login in (body.get("variables") or {}).items():
        text = readmes.get(login)
        data["u" + key[1:]] = {"a": {"text": text}, "b": None} if text is not None else None
    return {"data": data}


@pytest.fixture
def node_factory():
    return user_node
