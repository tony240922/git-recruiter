"""Candidate persistence: upserts, list queries, stats, duplicates."""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from sqlalchemy import Select, String, and_, case, cast, delete, func, or_, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session, selectinload

from app.integrations.github.parsing import ProfileData
from app.models import (
    Candidate,
    CandidateContact,
    CandidateListMember,
    CandidateRepository,
    RecruitmentRecord,
    SearchJobResult,
    utcnow,
)
from app.services.location import normalize_location

GITHUB_SOURCES = ("github_profile", "github_bio", "github_social", "github_repo", "github_readme")
QUALIFICATION_FILTERS = ("qualified", "review", "rejected")
SOURCE_PRIORITY = {"candidate_provided": 0, "manual": 1, "provider": 2, "github_profile": 3,
                   "github_social": 4, "github_bio": 5, "github_readme": 6, "github_repo": 7}  # fmt: skip

SORTABLE = {
    "name": func.lower(func.coalesce(Candidate.name, Candidate.login)),
    "login": Candidate.login,
    "primary_email": Candidate.primary_email,
    "primary_phone": Candidate.primary_phone,
    "has_resume": Candidate.has_resume,
    "linkedin_url": Candidate.linkedin_url,
    "location": Candidate.location,
    "company": func.lower(Candidate.company),
    "last_active_at": Candidate.last_active_at,
    "recent_contributions": Candidate.recent_contributions,
    "followers": Candidate.followers,
    "status": RecruitmentRecord.status,
    "qualification": Candidate.qualification_status,
    "score": func.json_extract(Candidate.qualification, "$.evidence.score"),
    "updated_at": Candidate.updated_at,
    "created_at": Candidate.created_at,
}


@dataclass
class CandidateFilter:
    q: str | None = None
    has_email: bool = False
    has_phone: bool = False
    has_resume: bool = False
    has_linkedin: bool = False
    has_portfolio: bool = False
    complete: bool = False
    job_id: int | None = None
    saved_only: bool = False
    list_id: int | None = None
    status: str | None = None
    tag: str | None = None
    country: str | None = None
    exclude_dnc: bool = False
    ids: list[int] | None = None
    qualification: str | None = None  # qualified | review | rejected
    extra: dict = field(default_factory=dict)

    @classmethod
    def from_mapping(cls, m) -> CandidateFilter:
        def b(key: str) -> bool:
            return str(m.get(key, "")).lower() in {"1", "true", "yes", "on"}

        def i(key: str) -> int | None:
            v = m.get(key)
            try:
                return int(v) if v not in (None, "", "null") else None
            except (TypeError, ValueError):
                return None

        ids = m.get("ids")
        if isinstance(ids, str):
            ids = [int(x) for x in ids.split(",") if x.strip().isdigit()]
        qual = (m.get("qualification") or "").strip()
        return cls(
            q=(m.get("q") or "").strip() or None,
            has_email=b("has_email"),
            has_phone=b("has_phone"),
            has_resume=b("has_resume"),
            has_linkedin=b("has_linkedin"),
            has_portfolio=b("has_portfolio"),
            complete=b("complete"),
            job_id=i("job_id"),
            saved_only=b("saved_only"),
            list_id=i("list_id"),
            status=(m.get("status") or "").strip() or None,
            tag=(m.get("tag") or "").strip() or None,
            country=(m.get("country") or "").strip() or None,
            exclude_dnc=b("exclude_dnc"),
            ids=list(ids) if ids else None,
            qualification=qual if qual in QUALIFICATION_FILTERS else None,
        )

    def without_contact_flags(self) -> CandidateFilter:
        """Same scope, contact filters removed (used for the statistics bar)."""
        return CandidateFilter(
            q=self.q, job_id=self.job_id, saved_only=self.saved_only, list_id=self.list_id,
            status=self.status, tag=self.tag, country=self.country, ids=self.ids,
            qualification=self.qualification,
        )  # fmt: skip


def _escape_like(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def apply_filter(stmt: Select, f: CandidateFilter) -> Select:
    stmt = stmt.outerjoin(RecruitmentRecord, RecruitmentRecord.candidate_id == Candidate.id)
    if f.job_id:
        stmt = stmt.join(
            SearchJobResult,
            and_(SearchJobResult.candidate_id == Candidate.id, SearchJobResult.job_id == f.job_id),
        )
    if f.list_id:
        stmt = stmt.join(
            CandidateListMember,
            and_(CandidateListMember.candidate_id == Candidate.id, CandidateListMember.list_id == f.list_id),
        )
    if f.ids is not None:
        stmt = stmt.where(Candidate.id.in_(f.ids))
    if f.q:
        like = f"%{_escape_like(f.q.lower())}%"
        cols = [Candidate.name, Candidate.login, Candidate.company, Candidate.location,
                Candidate.primary_email, Candidate.bio]  # fmt: skip
        conds = [func.lower(c).like(like, escape="\\") for c in cols]
        conds.append(func.lower(cast(Candidate.skills, String)).like(like, escape="\\"))
        conds.append(func.lower(cast(Candidate.languages, String)).like(like, escape="\\"))
        conds.append(func.lower(RecruitmentRecord.notes).like(like, escape="\\"))
        stmt = stmt.where(or_(*conds))
    if f.has_email:
        stmt = stmt.where(Candidate.has_email.is_(True))
    if f.has_phone:
        stmt = stmt.where(Candidate.has_phone.is_(True))
    if f.has_resume:
        stmt = stmt.where(Candidate.has_resume.is_(True))
    if f.has_linkedin:
        stmt = stmt.where(Candidate.has_linkedin.is_(True))
    if f.has_portfolio:
        stmt = stmt.where(Candidate.has_portfolio.is_(True))
    if f.complete:
        stmt = stmt.where(Candidate.has_email.is_(True), Candidate.has_phone.is_(True),
                          Candidate.has_resume.is_(True))  # fmt: skip
    if f.saved_only:
        stmt = stmt.where(Candidate.is_saved.is_(True))
    if f.status:
        if f.status == "New":
            stmt = stmt.where(or_(RecruitmentRecord.status.is_(None), RecruitmentRecord.status == "New"))
        else:
            stmt = stmt.where(RecruitmentRecord.status == f.status)
    if f.tag:
        stmt = stmt.where(cast(RecruitmentRecord.tags, String).like(
            f'%"{_escape_like(f.tag)}"%', escape="\\"))  # fmt: skip
    if f.country:
        stmt = stmt.where(Candidate.country_code == f.country)
    if f.exclude_dnc:
        stmt = stmt.where(or_(RecruitmentRecord.do_not_contact.is_(None),
                              RecruitmentRecord.do_not_contact.is_(False)))  # fmt: skip
    if f.qualification:
        stmt = stmt.where(Candidate.qualification_status == f.qualification)
    return stmt


def list_candidates(
    db: Session, f: CandidateFilter, page: int = 1, size: int = 50, sort: str | None = None, desc: bool = False
) -> tuple[list[Candidate], int]:
    size = max(1, min(size, 500))
    page = max(1, page)
    base = apply_filter(select(Candidate.id), f)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0

    stmt = apply_filter(
        select(Candidate).options(selectinload(Candidate.recruitment), selectinload(Candidate.contacts)), f
    )
    col = SORTABLE.get(sort or "")
    if col is not None:
        stmt = stmt.order_by(col.desc().nullslast() if desc else col.asc().nullslast(), Candidate.id)
    elif f.job_id:
        stmt = stmt.order_by(SearchJobResult.position.asc())
    else:
        stmt = stmt.order_by(Candidate.updated_at.desc(), Candidate.id.desc())
    rows = list(db.scalars(stmt.offset((page - 1) * size).limit(size)).unique())
    return rows, total


def all_ids(db: Session, f: CandidateFilter, limit: int = 100_000) -> list[int]:
    return list(db.scalars(apply_filter(select(Candidate.id), f).limit(limit)))


def stats(db: Session, f: CandidateFilter) -> dict:
    sub = apply_filter(select(Candidate.id), f.without_contact_flags()).subquery()
    def n(cond):
        return func.coalesce(func.sum(case((cond, 1), else_=0)), 0)

    row = db.execute(
        select(
            func.count(Candidate.id),
            n(Candidate.has_email.is_(True)),
            n(Candidate.has_phone.is_(True)),
            n(Candidate.has_resume.is_(True)),
            n(Candidate.has_linkedin.is_(True)),
            n(Candidate.has_portfolio.is_(True)),
            n(and_(Candidate.has_email.is_(True), Candidate.has_phone.is_(True), Candidate.has_resume.is_(True))),
        ).where(Candidate.id.in_(select(sub.c.id)))
    ).one()
    total, email, phone, resume, linkedin, portfolio, complete = (int(x or 0) for x in row)
    # qualification counts for the same scope, whatever qualification filter is selected
    scope = apply_filter(select(Candidate.id), replace(f.without_contact_flags(), qualification=None)).subquery()
    by_status = dict(db.execute(
        select(Candidate.qualification_status, func.count()).where(Candidate.id.in_(select(scope.c.id)))
        .group_by(Candidate.qualification_status)
    ).all())  # fmt: skip
    return {"total": total, "email": email, "phone": phone, "resume": resume, "linkedin": linkedin,
            "portfolio": portfolio, "complete": complete,
            "qualified": by_status.get("qualified", 0), "review": by_status.get("review", 0),
            "all": sum(by_status.values())}  # fmt: skip


def get(db: Session, candidate_id: int) -> Candidate | None:
    return db.scalar(
        select(Candidate)
        .where(Candidate.id == candidate_id)
        .options(
            selectinload(Candidate.contacts),
            selectinload(Candidate.resumes),
            selectinload(Candidate.repositories),
            selectinload(Candidate.recruitment),
            selectinload(Candidate.events),
        )
    )


def get_by_github_ids(db: Session, github_ids: list[int]) -> dict[int, Candidate]:
    if not github_ids:
        return {}
    rows = db.scalars(
        select(Candidate)
        .where(Candidate.github_id.in_(github_ids))
        .options(selectinload(Candidate.contacts), selectinload(Candidate.repositories))
    )
    return {c.github_id: c for c in rows}


def ensure_recruitment(db: Session, c: Candidate) -> RecruitmentRecord:
    if c.recruitment is None:
        c.recruitment = RecruitmentRecord(candidate_id=c.id, status="New", tags=[])
        db.flush()
    return c.recruitment


def upsert_profile(db: Session, p: ProfileData) -> int:
    """Insert or update one GitHub profile and its GitHub-sourced children. Returns candidate id."""
    now = utcnow()
    country, region = normalize_location(p.location)
    values = dict(
        github_id=p.github_id, node_id=p.node_id, login=p.login, name=p.name, avatar_url=p.avatar_url,
        html_url=p.html_url, bio=p.bio, company=p.company, location=p.location, country_code=country,
        region=region, website_url=p.website_url, twitter_username=p.twitter_username,
        is_hireable=p.is_hireable, followers=p.followers, public_repos=p.public_repos,
        languages=p.languages, skills=p.skills, recent_contributions=p.recent_contributions,
        last_active_at=p.last_active_at, github_created_at=p.created_at, last_fetched_at=now,
        updated_at=now, portfolio_url=p.portfolio_url, has_portfolio=bool(p.portfolio_url),
        portfolio={"source": p.portfolio_source, "projects": p.portfolio_projects},
    )  # fmt: skip
    stmt = sqlite_insert(Candidate).values(created_at=now, **values)
    update_cols = {k: stmt.excluded[k] for k in values if k != "github_id"}
    stmt = stmt.on_conflict_do_update(index_elements=["github_id"], set_=update_cols).returning(Candidate.id)
    candidate_id = int(db.execute(stmt).scalar_one())

    # GitHub-sourced contacts: add new ones, drop ones no longer on the profile (unless user-verified)
    new_keys = {(c.kind, c.value) for c in p.contacts}
    for c in p.contacts:
        db.execute(
            sqlite_insert(CandidateContact)
            .values(candidate_id=candidate_id, kind=c.kind, value=c.value, source=c.source,
                    source_detail=c.source_detail, verification=c.verification, permission="unknown",
                    created_at=now, updated_at=now)  # fmt: skip
            .on_conflict_do_nothing(index_elements=["candidate_id", "kind", "value"])
        )
    # README links are only complete when this fetch read the README; otherwise keep the ones found before
    synced = GITHUB_SOURCES if p.readme_checked else tuple(s for s in GITHUB_SOURCES if s != "github_readme")
    existing = db.scalars(
        select(CandidateContact).where(
            CandidateContact.candidate_id == candidate_id, CandidateContact.source.in_(synced)
        )
    )
    for ct in existing:
        if (ct.kind, ct.value) not in new_keys and ct.verification != "verified":
            db.delete(ct)

    db.execute(delete(CandidateRepository).where(CandidateRepository.candidate_id == candidate_id))
    for r in p.repositories:
        if not r.name:
            continue
        db.add(CandidateRepository(
            candidate_id=candidate_id, name=r.name, url=r.url, description=r.description,
            primary_language=r.primary_language, languages=r.languages, topics=r.topics,
            stars=r.stars, pushed_at=r.pushed_at,
        ))  # fmt: skip
    db.flush()
    cand = db.get(Candidate, candidate_id, populate_existing=True)
    if cand is not None:
        db.refresh(cand, attribute_names=["contacts", "resumes"])
        sync_summary(cand)
    return candidate_id


def contactable_phones(db: Session, github_ids: list[int]) -> dict[int, str]:
    """Phone numbers you recorded for these GitHub accounts (candidates not marked do-not-contact)."""
    if not github_ids:
        return {}
    rows = db.execute(
        select(Candidate.github_id, Candidate.primary_phone)
        .outerjoin(RecruitmentRecord, RecruitmentRecord.candidate_id == Candidate.id)
        .where(Candidate.github_id.in_(github_ids), Candidate.primary_phone.is_not(None),
               or_(RecruitmentRecord.do_not_contact.is_(None), RecruitmentRecord.do_not_contact.is_(False)))
    ).all()  # fmt: skip
    return dict(rows)


def existing_github_ids(db: Session, github_ids: list[int]) -> set[int]:
    if not github_ids:
        return set()
    return set(db.scalars(select(Candidate.github_id).where(Candidate.github_id.in_(github_ids))))


def set_qualification(db: Session, candidate_id: int, qualification: dict) -> None:
    """Store a search's evaluation on the candidate. A manual review decision is never overwritten
    by a later automatic evaluation; the new criteria are kept next to it for reference."""
    c = db.get(Candidate, candidate_id)
    if c is None:
        return
    manual = (c.qualification or {}).get("manual")
    if manual:
        c.qualification = {**qualification, "manual": manual}
        return
    c.qualification_status = qualification.get("outcome")
    c.qualification = qualification


def _pick(contacts: list[CandidateContact], kind: str) -> CandidateContact | None:
    usable = [c for c in contacts if c.kind == kind and c.is_usable]
    if not usable:
        return None
    usable.sort(
        key=lambda c: (not c.is_primary, c.verification != "verified", SOURCE_PRIORITY.get(c.source, 9), c.id or 0)
    )
    return usable[0]


def sync_summary(c: Candidate) -> None:
    """Recompute denormalized contact columns from contacts/resumes."""
    email = _pick(c.contacts, "email")
    phone = _pick(c.contacts, "phone")
    linkedin = _pick(c.contacts, "linkedin")
    resume_link = _pick(c.contacts, "resume_link")
    c.primary_email = email.value if email else None
    c.primary_phone = phone.value if phone else None
    c.linkedin_url = linkedin.value if linkedin else None
    c.has_email = email is not None
    c.has_phone = phone is not None
    c.has_linkedin = linkedin is not None
    c.has_resume = bool(c.resumes) or resume_link is not None


def duplicates(db: Session) -> list[dict]:
    """Different GitHub accounts sharing an email or LinkedIn URL."""
    groups: list[dict] = []
    for col, label in ((Candidate.primary_email, "email"), (Candidate.linkedin_url, "linkedin")):
        dupe_vals = db.scalars(
            select(col).where(col.is_not(None)).group_by(func.lower(col)).having(func.count() > 1)
        ).all()
        for val in dupe_vals:
            members = db.scalars(select(Candidate).where(func.lower(col) == val.lower())).all()
            groups.append({
                "field": label, "value": val,
                "candidates": [{"id": m.id, "name": m.display_name, "login": m.login} for m in members],
            })  # fmt: skip
    return groups
