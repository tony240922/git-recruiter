"""Map GitHub user data to plain profile data (pure, no I/O).

Input is a GraphQL user node (PROFILES_QUERY). Without a token, `rest_to_node` builds the same shape
from the public REST API (fewer fields: no contribution counts, social accounts or pinned items).

Contact policy (enforced here, at the only place GitHub data becomes contact data):
  * email: only the profile's public email field, or an address the user explicitly
    wrote in their public bio. Never commit-history emails, never guessed addresses.
  * phone: never extracted automatically. Phones are candidate-provided / manual only.
  * LinkedIn: from GitHub social accounts, website field or bio link.
  * resume: only a public link that is clearly labelled as a resume/CV.
  * portfolio: the profile's website (or a personal link in the bio, or their <login>.github.io page)
    plus the projects they pinned on GitHub. Links are recorded, never fetched.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urlparse

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,24}\b")
URL_RE = re.compile(r"https?://[^\s<>\"')]+", re.IGNORECASE)
LINKEDIN_RE = re.compile(r"(?:https?://)?(?:[a-z]{2,3}\.)?linkedin\.com/in/[A-Za-z0-9_%\-]+/?", re.IGNORECASE)
RESUME_HINT_RE = re.compile(r"(resume|résumé|curriculum|\bcv\b|/cv[./-]|cv\.pdf)", re.IGNORECASE)
NOREPLY_RE = re.compile(r"noreply|no-reply|users\.noreply\.github\.com", re.IGNORECASE)
# Links that are profiles on other services, not a personal portfolio site
SOCIAL_HOSTS = (
    "linkedin.com", "github.com", "twitter.com", "x.com", "facebook.com", "instagram.com", "youtube.com",
    "tiktok.com", "threads.net", "bsky.app", "mastodon.social", "t.me", "discord.gg", "discord.com",
    "reddit.com", "stackoverflow.com", "kaggle.com", "leetcode.com",
)  # fmt: skip
MAX_PORTFOLIO_PROJECTS = 6


@dataclass
class ContactData:
    kind: str
    value: str
    source: str
    verification: str = "published"
    source_detail: str | None = None


@dataclass
class RepoData:
    name: str
    url: str
    description: str | None
    primary_language: str | None
    languages: list[str]
    topics: list[str]
    stars: int
    pushed_at: datetime | None
    homepage: str | None = None


@dataclass
class ProfileData:
    github_id: int
    node_id: str
    login: str
    name: str | None
    bio: str | None
    company: str | None
    location: str | None
    website_url: str | None
    twitter_username: str | None
    is_hireable: bool
    avatar_url: str | None
    html_url: str
    created_at: datetime | None
    followers: int
    public_repos: int
    recent_contributions: int
    last_active_at: datetime | None
    languages: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    repositories: list[RepoData] = field(default_factory=list)
    contacts: list[ContactData] = field(default_factory=list)
    # False when the data came from the REST API (no token): contribution counts are not available
    contributions_known: bool = True
    portfolio_url: str | None = None
    portfolio_projects: list[dict] = field(default_factory=list)
    portfolio_source: str | None = None  # pinned (chosen by the developer) | top (their best-starred repos)


def parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def normalize_url(url: str | None) -> str | None:
    if not url:
        return None
    url = url.strip().rstrip(".,;")
    if not url:
        return None
    if not re.match(r"^https?://", url, re.IGNORECASE):
        url = "https://" + url
    return url


def clean_company(company: str | None) -> str | None:
    if not company:
        return None
    c = company.strip().lstrip("@").strip()
    return c or None


def extract_contacts(node: dict) -> list[ContactData]:
    contacts: list[ContactData] = []
    seen: set[tuple[str, str]] = set()

    def add(kind: str, value: str, source: str, verification: str = "published", detail: str | None = None):
        key = (kind, value.lower())
        if key in seen:
            return
        seen.add(key)
        contacts.append(ContactData(kind, value, source, verification, detail))

    profile_email = (node.get("email") or "").strip()
    if profile_email and not NOREPLY_RE.search(profile_email) and EMAIL_RE.fullmatch(profile_email):
        add("email", profile_email.lower(), "github_profile", "published", "Public email on GitHub profile")

    bio = node.get("bio") or ""
    for m in EMAIL_RE.finditer(bio):
        email = m.group(0).lower()
        if not NOREPLY_RE.search(email):
            add("email", email, "github_bio", "unverified", "Written in public GitHub bio")

    website = normalize_url(node.get("websiteUrl"))
    social = ((node.get("socialAccounts") or {}).get("nodes")) or []
    for acc in social:
        if not acc:  # GitHub can return null entries in a list
            continue
        url = normalize_url(acc.get("url"))
        if not url:
            continue
        if (acc.get("provider") or "").upper() == "LINKEDIN" or LINKEDIN_RE.search(url):
            add("linkedin", url.rstrip("/"), "github_social", "published", "GitHub social account")

    candidate_links = [website] if website else []
    candidate_links += [normalize_url(u) for u in URL_RE.findall(bio)]
    candidate_links += [normalize_url(m.group(0)) for m in LINKEDIN_RE.finditer(bio)]
    for url in filter(None, candidate_links):
        if LINKEDIN_RE.search(url):
            add("linkedin", url.rstrip("/"), "github_profile" if url == website else "github_bio")
        elif RESUME_HINT_RE.search(url):
            add("resume_link", url, "github_profile" if url == website else "github_bio", "unverified",
                "Public link labelled as resume/CV")
        elif url == website:
            add("website", url, "github_profile", "published", "Website field on GitHub profile")
    return contacts


def is_incomplete(node: dict | None) -> bool:
    """GitHub sometimes answers under load with null entries where a profile's repositories should be.
    Such a profile must be fetched again, not judged (its language would look unknown) or cached."""
    repos = ((node or {}).get("topRepos") or {}).get("nodes") or []
    return any(r is None for r in repos)


def is_portfolio_link(url: str | None) -> bool:
    """A personal site (not LinkedIn, a resume, or a profile on a social / code-hosting service)."""
    if not url or LINKEDIN_RE.search(url) or RESUME_HINT_RE.search(url):
        return False
    host = (urlparse(url).hostname or "").lower().removeprefix("www.")
    return bool(host) and "." in host and not any(host == h or host.endswith("." + h) for h in SOCIAL_HOSTS)


def _project(r: dict) -> dict:
    homepage = normalize_url(r.get("homepageUrl"))
    return {
        "name": r.get("name") or "",
        "url": r.get("url") or "",
        "description": (r.get("description") or "").strip()[:300] or None,
        "homepage": homepage if is_portfolio_link(homepage) else None,
        "language": (r.get("primaryLanguage") or {}).get("name"),
        "stars": int(r.get("stargazerCount") or 0),
    }


def extract_portfolio(node: dict) -> tuple[str | None, list[dict], str | None]:
    """(portfolio link, showcased projects, where the projects come from)."""
    login = (node.get("login") or "").lower()
    own = [r for r in ((node.get("topRepos") or {}).get("nodes") or []) if r and r.get("name")]
    pinned_block = node.get("pinnedItems")
    pinned = [r for r in ((pinned_block or {}).get("nodes") or []) if r and r.get("name")]

    links = [normalize_url(node.get("websiteUrl"))] + [normalize_url(u) for u in URL_RE.findall(node.get("bio") or "")]
    url = next((u for u in links if is_portfolio_link(u)), None)
    has_pages = node.get("_hasPagesRepo") or any((r.get("name") or "").lower() == f"{login}.github.io"
                                                 for r in pinned + own)  # fmt: skip
    if url is None and has_pages:
        url = f"https://{login}.github.io"  # their GitHub Pages site

    if pinned:
        return url, [_project(r) for r in pinned[:MAX_PORTFOLIO_PROJECTS]], "pinned"
    # nothing pinned (or not available without a token): their most-starred recent repositories
    top = sorted(own, key=lambda r: -int(r.get("stargazerCount") or 0))[:3]
    return url, [_project(r) for r in top], ("top" if top else None)


def parse_profile(node: dict) -> ProfileData | None:
    if not node or node.get("databaseId") is None or not node.get("login"):
        return None
    contributions_known = node.get("contributionsCollection") is not None
    cc = node.get("contributionsCollection") or {}
    recent = sum(
        int(cc.get(k) or 0)
        for k in (
            "totalCommitContributions",
            "totalPullRequestContributions",
            "totalIssueContributions",
            "totalPullRequestReviewContributions",
            "totalRepositoryContributions",
        )
    )
    repos: list[RepoData] = []
    lang_count: dict[str, int] = {}
    topics_all: dict[str, int] = {}
    for r in ((node.get("topRepos") or {}).get("nodes")) or []:
        if not r:
            continue
        langs = [n["name"] for n in ((r.get("languages") or {}).get("nodes") or []) if n and n.get("name")]
        topics = [
            n["topic"]["name"]
            for n in ((r.get("repositoryTopics") or {}).get("nodes") or [])
            if n and n.get("topic")
        ]
        primary = (r.get("primaryLanguage") or {}).get("name")
        repos.append(
            RepoData(
                name=r.get("name") or "",
                url=r.get("url") or "",
                description=r.get("description"),
                primary_language=primary,
                languages=langs,
                topics=topics,
                stars=int(r.get("stargazerCount") or 0),
                pushed_at=parse_dt(r.get("pushedAt")),
                homepage=normalize_url(r.get("homepageUrl")),
            )
        )
        for lang in langs or ([primary] if primary else []):
            lang_count[lang] = lang_count.get(lang, 0) + 1
        for t in topics:
            topics_all[t] = topics_all.get(t, 0) + 1

    languages = [k for k, _ in sorted(lang_count.items(), key=lambda kv: (-kv[1], kv[0]))]
    skills = [k for k, _ in sorted(topics_all.items(), key=lambda kv: (-kv[1], kv[0]))][:15]
    pushes = [r.pushed_at for r in repos if r.pushed_at]
    last_active = max(pushes) if pushes else None
    portfolio_url, projects, projects_source = extract_portfolio(node)

    return ProfileData(
        github_id=int(node["databaseId"]),
        node_id=node.get("id") or "",
        login=node["login"],
        name=(node.get("name") or "").strip() or None,
        bio=(node.get("bio") or "").strip() or None,
        company=clean_company(node.get("company")),
        location=(node.get("location") or "").strip() or None,
        website_url=normalize_url(node.get("websiteUrl")),
        twitter_username=node.get("twitterUsername"),
        is_hireable=bool(node.get("isHireable")),
        avatar_url=node.get("avatarUrl"),
        html_url=node.get("url") or f"https://github.com/{node['login']}",
        created_at=parse_dt(node.get("createdAt")),
        followers=int(((node.get("followers") or {}).get("totalCount")) or 0),
        public_repos=int(((node.get("repositories") or {}).get("totalCount")) or 0),
        recent_contributions=recent,
        last_active_at=last_active,
        languages=languages,
        skills=skills,
        repositories=repos,
        contacts=extract_contacts(node),
        contributions_known=contributions_known,
        portfolio_url=portfolio_url,
        portfolio_projects=projects,
        portfolio_source=projects_source,
    )


def rest_to_node(user: dict, repos: list[dict]) -> dict:
    """Build a PROFILES_QUERY-shaped node from the public REST API (/users/{login} + /users/{login}/repos).

    Used without a token. Not available this way: contribution counts (left unknown), social accounts,
    pinned projects and per-repository language breakdowns (the primary language is used).
    """
    own = [r for r in repos if isinstance(r, dict) and not r.get("fork")]
    own.sort(key=lambda r: r.get("pushed_at") or "", reverse=True)
    pages_repo = f"{(user.get('login') or '').lower()}.github.io"
    return {
        "_source": "rest",
        "_hasPagesRepo": any((r.get("name") or "").lower() == pages_repo for r in own),
        "databaseId": user.get("id"),
        "id": user.get("node_id"),
        "login": user.get("login"),
        "name": user.get("name"),
        "email": user.get("email"),
        "bio": user.get("bio"),
        "company": user.get("company"),
        "location": user.get("location"),
        "websiteUrl": user.get("blog") or None,
        "twitterUsername": user.get("twitter_username"),
        "isHireable": bool(user.get("hireable")),
        "avatarUrl": user.get("avatar_url"),
        "url": user.get("html_url"),
        "createdAt": user.get("created_at"),
        "updatedAt": user.get("updated_at"),
        "followers": {"totalCount": user.get("followers") or 0},
        "repositories": {"totalCount": user.get("public_repos") or 0},
        "socialAccounts": {"nodes": []},
        "contributionsCollection": None,
        "pinnedItems": None,
        "topRepos": {"nodes": [{
            "name": r.get("name"),
            "url": r.get("html_url"),
            "description": r.get("description"),
            "homepageUrl": r.get("homepage"),
            "stargazerCount": r.get("stargazers_count") or 0,
            "pushedAt": r.get("pushed_at"),
            "primaryLanguage": {"name": r["language"]} if r.get("language") else None,
            "languages": {"nodes": [{"name": r["language"]}] if r.get("language") else []},
            "repositoryTopics": {"nodes": [{"topic": {"name": t}} for t in (r.get("topics") or [])]},
        } for r in own[:10]]},  # fmt: skip
    }
