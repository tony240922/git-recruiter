"""Qualify a fetched profile against the search criteria (pure, no I/O).

GitHub user search cannot filter by role, company, keywords or recent activity, and profiles found
through someone's network were not filtered at all, so every profile is evaluated here independently.

Each active criterion gets a verdict: PASS, FAIL or UNKNOWN (the profile does not say). Nothing is
assumed from a developer's connections. Outcome:
  * qualified - every criterion passes
  * review    - nothing fails, but something is unknown (e.g. no location set): left for manual review
  * rejected  - at least one criterion fails
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from app.integrations.github.parsing import ProfileData
from app.services.location import FAIL, PASS, UNKNOWN, location_verdict

ROLE_KEYWORDS: dict[str, list[str]] = {
    "Backend": ["backend", "back-end", "api", "django", "fastapi", "flask", "microservice", "server"],
    "Full stack": ["full stack", "fullstack", "full-stack", "react", "frontend", "web developer"],
    "Machine learning / AI": [
        "machine learning", "ml", "ai", "deep learning", "pytorch", "tensorflow", "llm", "nlp",
        "computer vision", "data scientist", "genai", "transformers",
    ],
    "Data engineering": ["data engineer", "etl", "spark", "airflow", "dbt", "pipeline", "kafka", "warehouse"],
    "DevOps / SRE / Platform": ["devops", "sre", "kubernetes", "terraform", "infrastructure", "platform", "cloud"],
    "Mobile": ["android", "ios", "mobile", "flutter", "react native", "kotlin", "swift"],
    "Security": ["security", "appsec", "pentest", "infosec", "vulnerability"],
}  # fmt: skip

ROLES = ["All", *ROLE_KEYWORDS.keys()]

QUALIFIED, REVIEW, REJECTED = "qualified", "review", "rejected"

CRITERION_LABELS = {
    "location": "Location",
    "language": "Language",
    "activity": "Recent public activity",
    "role": "Engineering role",
    "keywords": "Technical keywords",
    "company": "Company",
    "followers": "Min followers",
    "repos": "Min public repos",
    "account_age": "Min account age",
    "hireable": "Available for hire",
    "email": "Public email",
    "contact": "Any contact link",
}


@dataclass
class Criteria:
    country: str | None = "US"
    region: str | None = None
    language: str | None = "Python"
    role: str = "All"
    activity_days: int = 90
    keywords: list[str] = field(default_factory=list)
    company: str | None = None
    min_followers: int = 0
    min_repos: int = 0
    min_account_years: int = 0
    hireable_only: bool = False
    require_email: bool = False
    require_any_contact: bool = False

    @classmethod
    def from_params(cls, p: dict) -> Criteria:
        kw = p.get("keywords") or ""
        keywords = [k.strip().lower() for k in (kw.split(",") if isinstance(kw, str) else kw) if k.strip()]
        country = p.get("country") or None
        return cls(
            country=None if country == "ANY" else country,
            region=(p.get("region") or "").strip() or None,
            language=p.get("language") or None,
            role=p.get("role") or "All",
            activity_days=int(p.get("activity_days") or 0),
            keywords=keywords,
            company=(p.get("company") or "").strip() or None,
            min_followers=int(p.get("min_followers") or 0),
            min_repos=int(p.get("min_repos") or 0),
            min_account_years=int(p.get("min_account_years") or 0),
            hireable_only=bool(p.get("hireable_only")),
            require_email=bool(p.get("require_email")),
            require_any_contact=bool(p.get("require_any_contact")),
        )


@dataclass
class Qualification:
    outcome: str
    criteria: dict[str, str]  # criterion -> PASS / FAIL / UNKNOWN
    evidence: dict

    @property
    def failed(self) -> list[str]:
        return [k for k, v in self.criteria.items() if v == FAIL]

    @property
    def unknown(self) -> list[str]:
        return [k for k, v in self.criteria.items() if v == UNKNOWN]

    def to_dict(self) -> dict:
        return {"outcome": self.outcome, "criteria": dict(self.criteria), "evidence": dict(self.evidence)}


def _haystack(p: ProfileData) -> str:
    parts = [p.bio or "", p.company or "", " ".join(p.languages), " ".join(p.skills)]
    for r in p.repositories:
        parts += [r.name, r.description or "", " ".join(r.topics)]
    return " ".join(parts).lower()


def _contains_term(hay: str, term: str) -> bool:
    return re.search(rf"(?<![a-z0-9]){re.escape(term.lower())}(?![a-z0-9])", hay) is not None


def _relevant_repos(p: ProfileData, language: str | None) -> int:
    if not language or language.lower() == "any":
        return len(p.repositories)
    lang = language.lower()
    return sum(
        1 for r in p.repositories
        if lang in {x.lower() for x in r.languages} or (r.primary_language or "").lower() == lang
    )  # fmt: skip


def match_score(p: ProfileData, relevant_repos: int, recently_active: bool) -> int:
    """0-100: how strong and how reachable a profile looks. Used to rank results, never to reject anyone.

    activity 30 · relevant repositories 20 · impact (stars 15, followers 10) · reachability 20 · open to work 5
    """
    if p.contributions_known:
        activity = 30 * min(p.recent_contributions, 300) / 300
    else:  # no contribution counts without a token: a recent push is all we know
        activity = 20 if recently_active else 0
    work = 20 * min(relevant_repos, 5) / 5
    stars = sum(r.stars for r in p.repositories)
    impact = 15 * min(math.log10(1 + stars) / 3, 1) + 10 * min(math.log10(1 + p.followers) / 3, 1)
    kinds = {ct.kind for ct in p.contacts}
    reach = 10 * ("email" in kinds) + 5 * ("linkedin" in kinds) + 5 * bool(p.portfolio_url)
    return round(activity + work + impact + reach + (5 if p.is_hireable else 0))


def qualify(p: ProfileData, c: Criteria, now: datetime | None = None) -> Qualification:
    now = now or datetime.now(UTC).replace(tzinfo=None)  # naive UTC throughout
    v: dict[str, str] = {}
    # Text we can match role / keywords against; with no bio and no repositories there is nothing to judge.
    has_text = bool(p.bio or p.repositories)
    hay = _haystack(p)

    if c.country or c.region:
        v["location"] = location_verdict(p.location, c.country, c.region)

    if c.language and c.language.lower() != "any":
        if not p.repositories:
            v["language"] = UNKNOWN
        else:
            v["language"] = PASS if c.language.lower() in {x.lower() for x in p.languages} else FAIL

    if c.activity_days > 0:
        cutoff = now - timedelta(days=c.activity_days)
        active = p.recent_contributions > 0 or (p.last_active_at is not None and p.last_active_at >= cutoff)
        # without contribution counts (no token) a quiet own-repo history does not prove inactivity
        v["activity"] = PASS if active else (FAIL if p.contributions_known else UNKNOWN)

    terms = ROLE_KEYWORDS.get(c.role, []) if c.role and c.role != "All" else []
    if terms:
        v["role"] = PASS if any(_contains_term(hay, t) for t in terms) else (FAIL if has_text else UNKNOWN)

    if c.keywords:
        v["keywords"] = PASS if all(_contains_term(hay, k) for k in c.keywords) else (FAIL if has_text else UNKNOWN)

    if c.company:
        v["company"] = UNKNOWN if not p.company else (PASS if c.company.lower() in p.company.lower() else FAIL)

    if c.min_followers:
        v["followers"] = PASS if p.followers >= c.min_followers else FAIL
    if c.min_repos:
        v["repos"] = PASS if p.public_repos >= c.min_repos else FAIL
    account_years = (now - p.created_at).days / 365.25 if p.created_at else None
    if c.min_account_years:
        if account_years is None:
            v["account_age"] = UNKNOWN
        else:
            v["account_age"] = PASS if account_years >= c.min_account_years else FAIL

    kinds = {ct.kind for ct in p.contacts}
    if c.hireable_only:
        v["hireable"] = PASS if p.is_hireable else FAIL
    if c.require_email:
        v["email"] = PASS if "email" in kinds else FAIL
    if c.require_any_contact:
        v["contact"] = PASS if kinds & {"email", "linkedin", "website", "resume_link"} else FAIL

    relevant = _relevant_repos(p, c.language)
    window = now - timedelta(days=c.activity_days or 90)
    recently_active = p.recent_contributions > 0 or (p.last_active_at is not None and p.last_active_at >= window)
    evidence = {
        "score": match_score(p, relevant, recently_active),
        "relevant_repos": relevant,
        "recent_contributions": p.recent_contributions,
        "last_active_at": p.last_active_at.isoformat() if p.last_active_at else None,
        "account_years": round(account_years, 1) if account_years is not None else None,
        "experience": UNKNOWN,  # GitHub has no reliable signal for professional experience
    }
    values = set(v.values())
    outcome = REJECTED if FAIL in values else REVIEW if UNKNOWN in values else QUALIFIED
    return Qualification(outcome, v, evidence)


def no_match_message(checked: int, fails: dict[str, int], known: int = 0) -> str:
    """Why a search that checked profiles kept nobody: the criteria they failed most often."""
    if known and not fails:
        return f"Everyone who qualified ({known}) is already one of your candidates (\"only new people\" is on)."
    top = sorted(fails.items(), key=lambda kv: -kv[1])[:3]
    if not top:
        return f"Checked {checked:,} profiles; none qualified."
    reasons = ", ".join(f"{CRITERION_LABELS.get(k, k)} ({n:,})" for k, n in top)
    return f"Checked {checked:,} profiles; none qualified. Most often not met: {reasons}. Loosen those filters."
