"""Fetched-profiles store: every GitHub profile a search fetched, whatever its outcome.

Written by the search engine, read by the database site (app/viewer.py) and the Excel archive.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from sqlalchemy import Select, String, case, cast, delete, func, or_, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.integrations.github.parsing import ProfileData
from app.models import Profile, utcnow
from app.services.location import normalize_location

OUTCOMES = ("qualified", "review", "rejected")
SORTABLE = {
    "name": func.lower(func.coalesce(Profile.name, Profile.login)),
    "login": func.lower(Profile.login),
    "location": func.lower(Profile.location),
    "company": func.lower(Profile.company),
    "followers": Profile.followers,
    "public_repos": Profile.public_repos,
    "recent_contributions": Profile.recent_contributions,
    "last_active_at": Profile.last_active_at,
    "outcome": Profile.outcome,
    "score": func.json_extract(Profile.qualification, "$.evidence.score"),
    "last_seen_at": Profile.last_seen_at,
}


def upsert(db: Session, p: ProfileData, raw: dict | None, *, outcome: str | None, qualification: dict | None,
           source: str | None, via_login: str | None, job_id: int | None) -> None:  # fmt: skip
    """Insert or refresh one fetched profile (one row per GitHub account)."""
    now = utcnow()
    country, region = normalize_location(p.location)
    first = {c.kind: c.value for c in reversed(p.contacts)}  # first contact of each kind wins
    values = dict(
        github_id=p.github_id, login=p.login, name=p.name, avatar_url=p.avatar_url, html_url=p.html_url,
        location=p.location, country_code=country, region=region, company=p.company, bio=p.bio,
        email=first.get("email"), linkedin_url=first.get("linkedin"), website_url=p.website_url,
        portfolio_url=p.portfolio_url, twitter_username=p.twitter_username, is_hireable=p.is_hireable,
        followers=p.followers, public_repos=p.public_repos, languages=p.languages, skills=p.skills,
        recent_contributions=p.recent_contributions, last_active_at=p.last_active_at,
        github_created_at=p.created_at, outcome=outcome, qualification=qualification, source=source,
        via_login=via_login, job_id=job_id, last_seen_at=now, raw=raw,
    )  # fmt: skip
    stmt = sqlite_insert(Profile).values(first_seen_at=now, **values)
    stmt = stmt.on_conflict_do_update(
        index_elements=["github_id"], set_={k: stmt.excluded[k] for k in values if k != "github_id"}
    )
    db.execute(stmt)


def count(db: Session) -> int:
    return db.scalar(select(func.count(Profile.id))) or 0


@dataclass
class ProfileFilter:
    q: str | None = None
    outcome: str | None = None
    country: str | None = None
    language: str | None = None
    has_email: bool = False
    has_linkedin: bool = False
    has_portfolio: bool = False

    @classmethod
    def from_mapping(cls, m) -> ProfileFilter:
        def b(key: str) -> bool:
            return str(m.get(key, "")).lower() in {"1", "true", "yes", "on"}

        outcome = (m.get("outcome") or "").strip()
        country = (m.get("country") or "").strip().upper()
        return cls(
            q=(m.get("q") or "").strip()[:200] or None,
            outcome=outcome if outcome in OUTCOMES else None,
            country=country if len(country) == 2 else None,
            language=(m.get("language") or "").strip()[:40] or None,
            has_email=b("has_email"),
            has_linkedin=b("has_linkedin"),
            has_portfolio=b("has_portfolio"),
        )


def _like(s: str) -> str:
    return "%" + s.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def apply_filter(stmt: Select, f: ProfileFilter) -> Select:
    if f.q:
        # every word must appear somewhere: name, username, location, company, bio, email, links, languages, skills
        cols = [Profile.name, Profile.login, Profile.location, Profile.company, Profile.bio, Profile.email,
                Profile.portfolio_url, Profile.linkedin_url, cast(Profile.languages, String),
                cast(Profile.skills, String)]  # fmt: skip
        for word in f.q.split()[:8]:
            stmt = stmt.where(or_(*[func.lower(c).like(_like(word), escape="\\") for c in cols]))
    if f.outcome:
        stmt = stmt.where(Profile.outcome == f.outcome)
    if f.country:
        stmt = stmt.where(Profile.country_code == f.country)
    if f.language:
        stmt = stmt.where(func.lower(cast(Profile.languages, String)).like(_like(f'"{f.language}"'), escape="\\"))
    if f.has_email:
        stmt = stmt.where(Profile.email.is_not(None))
    if f.has_linkedin:
        stmt = stmt.where(Profile.linkedin_url.is_not(None))
    if f.has_portfolio:
        stmt = stmt.where(Profile.portfolio_url.is_not(None))
    return stmt


def search(db: Session, f: ProfileFilter, page: int = 1, size: int = 50, sort: str | None = None,
           desc: bool = False) -> tuple[list[Profile], int]:  # fmt: skip
    size, page = max(1, min(size, 500)), max(1, page)
    total = db.scalar(select(func.count()).select_from(apply_filter(select(Profile.id), f).subquery())) or 0
    col = SORTABLE.get(sort or "")
    if col is None:
        order = Profile.last_seen_at.desc()
    else:
        order = col.desc().nullslast() if desc else col.asc().nullslast()
    stmt = apply_filter(select(Profile), f).order_by(order, Profile.id).offset((page - 1) * size).limit(size)
    return list(db.scalars(stmt)), total


def matching(db: Session, f: ProfileFilter, limit: int) -> Iterator[Profile]:
    yield from db.scalars(apply_filter(select(Profile), f).order_by(Profile.id).limit(limit)).yield_per(500)


def stats(db: Session) -> dict:
    def n(cond):
        return func.coalesce(func.sum(case((cond, 1), else_=0)), 0)

    row = db.execute(select(
        func.count(Profile.id), n(Profile.outcome == "qualified"), n(Profile.outcome == "review"),
        n(Profile.outcome == "rejected"), n(Profile.email.is_not(None)), n(Profile.linkedin_url.is_not(None)),
        n(Profile.portfolio_url.is_not(None)),
    )).one()  # fmt: skip
    keys = ("total", "qualified", "review", "rejected", "email", "linkedin", "portfolio")
    return dict(zip(keys, (int(x or 0) for x in row), strict=True))


def get(db: Session, profile_id: int) -> Profile | None:
    return db.get(Profile, profile_id)


def clear(db: Session) -> int:
    return db.execute(delete(Profile)).rowcount or 0
