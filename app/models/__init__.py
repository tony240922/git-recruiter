"""ORM models. All timestamps are naive UTC."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


RECRUITMENT_STATUSES = [
    "New",
    "Under review",
    "Shortlisted",
    "Contacted",
    "Replied",
    "Interested",
    "Not interested",
    "Interview scheduled",
    "Rejected",
    "Do not contact",
]

CONTACT_KINDS = ["email", "phone", "linkedin", "website", "resume_link", "other"]
CONTACT_SOURCES = [
    "github_profile",  # public email field / website field on the GitHub profile
    "github_bio",  # explicitly written in the public GitHub bio
    "github_social",  # GitHub social accounts (LinkedIn etc.)
    "github_repo",  # their own public repository named resume / cv
    "github_readme",  # a link labelled resume / CV in their public GitHub profile README
    "candidate_provided",  # the candidate gave it to you
    "manual",  # you entered it from another authorized source
    "provider",  # an authorized recruitment data provider
]
VERIFICATION_STATUSES = ["unverified", "published", "verified", "invalid"]
PERMISSION_STATUSES = ["unknown", "permitted", "revoked"]

JOB_ACTIVE = {"queued", "running", "paused"}
JOB_RESUMABLE = {"paused", "interrupted", "failed"}


class Candidate(Base):
    __tablename__ = "candidates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    github_id: Mapped[int] = mapped_column(Integer, unique=True, nullable=False)
    node_id: Mapped[str | None] = mapped_column(String(64))
    login: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str | None] = mapped_column(String(200))
    avatar_url: Mapped[str | None] = mapped_column(String(500))
    html_url: Mapped[str] = mapped_column(String(300), nullable=False)
    bio: Mapped[str | None] = mapped_column(Text)
    company: Mapped[str | None] = mapped_column(String(200))
    location: Mapped[str | None] = mapped_column(String(200))
    country_code: Mapped[str | None] = mapped_column(String(2), index=True)
    region: Mapped[str | None] = mapped_column(String(100))
    website_url: Mapped[str | None] = mapped_column(String(500))
    twitter_username: Mapped[str | None] = mapped_column(String(100))
    is_hireable: Mapped[bool] = mapped_column(Boolean, default=False)
    followers: Mapped[int] = mapped_column(Integer, default=0)
    public_repos: Mapped[int] = mapped_column(Integer, default=0)
    languages: Mapped[list] = mapped_column(JSON, default=list)
    skills: Mapped[list] = mapped_column(JSON, default=list)
    recent_contributions: Mapped[int] = mapped_column(Integer, default=0)
    last_active_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    github_created_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_fetched_at: Mapped[datetime | None] = mapped_column(DateTime)

    # Denormalized contact summary for fast table filtering/sorting (kept in sync by service)
    primary_email: Mapped[str | None] = mapped_column(String(320))
    primary_phone: Mapped[str | None] = mapped_column(String(50))
    linkedin_url: Mapped[str | None] = mapped_column(String(500))
    has_email: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    has_phone: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    has_resume: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    has_linkedin: Mapped[bool] = mapped_column(Boolean, default=False, index=True)

    # Portfolio: personal site / GitHub Pages link + showcased projects (pinned, else best-starred repos)
    portfolio_url: Mapped[str | None] = mapped_column(String(500))
    portfolio: Mapped[dict | None] = mapped_column(JSON)
    has_portfolio: Mapped[bool] = mapped_column(Boolean, default=False, index=True)

    # Latest qualification against a search's criteria (see services/matching.py):
    # "qualified" | "review" (information missing) | "rejected" (only set by a manual review decision)
    qualification_status: Mapped[str | None] = mapped_column(String(10), index=True)
    qualification: Mapped[dict | None] = mapped_column(JSON)

    is_saved: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    contacts: Mapped[list[CandidateContact]] = relationship(
        back_populates="candidate", cascade="all, delete-orphan", order_by="CandidateContact.id"
    )
    resumes: Mapped[list[CandidateResume]] = relationship(
        back_populates="candidate", cascade="all, delete-orphan", order_by="CandidateResume.id"
    )
    repositories: Mapped[list[CandidateRepository]] = relationship(
        back_populates="candidate", cascade="all, delete-orphan", order_by="CandidateRepository.pushed_at.desc()"
    )
    recruitment: Mapped[RecruitmentRecord | None] = relationship(
        back_populates="candidate", cascade="all, delete-orphan", uselist=False
    )
    events: Mapped[list[ContactEvent]] = relationship(
        back_populates="candidate", cascade="all, delete-orphan", order_by="ContactEvent.occurred_at.desc()"
    )

    @property
    def display_name(self) -> str:
        return self.name or self.login

    @property
    def status(self) -> str:
        return self.recruitment.status if self.recruitment else "New"

    @property
    def do_not_contact(self) -> bool:
        return bool(self.recruitment and self.recruitment.do_not_contact)


class CandidateContact(Base):
    __tablename__ = "candidate_contacts"
    __table_args__ = (UniqueConstraint("candidate_id", "kind", "value", name="uq_contact_value"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    value: Mapped[str] = mapped_column(String(500), nullable=False)
    label: Mapped[str | None] = mapped_column(String(100))
    source: Mapped[str] = mapped_column(String(40), nullable=False)
    source_detail: Mapped[str | None] = mapped_column(String(300))
    verification: Mapped[str] = mapped_column(String(20), default="unverified")
    permission: Mapped[str] = mapped_column(String(20), default="unknown")
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    candidate: Mapped[Candidate] = relationship(back_populates="contacts")

    @property
    def is_usable(self) -> bool:
        """Authorized for display-as-contactable, copy and export."""
        return self.permission != "revoked" and self.verification != "invalid"


class CandidateResume(Base):
    __tablename__ = "candidate_resumes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)  # upload | link
    url: Mapped[str | None] = mapped_column(String(500))
    file_path: Mapped[str | None] = mapped_column(String(500))  # relative to resume_dir
    original_filename: Mapped[str | None] = mapped_column(String(255))
    content_type: Mapped[str | None] = mapped_column(String(100))
    size_bytes: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(40), default="manual")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    candidate: Mapped[Candidate] = relationship(back_populates="resumes")


class CandidateRepository(Base):
    __tablename__ = "candidate_repositories"
    __table_args__ = (UniqueConstraint("candidate_id", "name", name="uq_repo_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    url: Mapped[str] = mapped_column(String(400), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    primary_language: Mapped[str | None] = mapped_column(String(60))
    languages: Mapped[list] = mapped_column(JSON, default=list)
    topics: Mapped[list] = mapped_column(JSON, default=list)
    stars: Mapped[int] = mapped_column(Integer, default=0)
    pushed_at: Mapped[datetime | None] = mapped_column(DateTime)

    candidate: Mapped[Candidate] = relationship(back_populates="repositories")


class RecruitmentRecord(Base):
    __tablename__ = "recruitment_records"

    candidate_id: Mapped[int] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE"), primary_key=True
    )
    status: Mapped[str] = mapped_column(String(40), default="New", index=True)
    notes: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[list] = mapped_column(JSON, default=list)
    do_not_contact: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    opted_out_at: Mapped[datetime | None] = mapped_column(DateTime)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    candidate: Mapped[Candidate] = relationship(back_populates="recruitment")


class ContactEvent(Base):
    __tablename__ = "contact_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    channel: Mapped[str] = mapped_column(String(20), default="email")
    direction: Mapped[str] = mapped_column(String(10), default="outbound")
    summary: Mapped[str] = mapped_column(Text, nullable=False)

    candidate: Mapped[Candidate] = relationship(back_populates="events")


class CandidateList(Base):
    __tablename__ = "candidate_lists"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class CandidateListMember(Base):
    __tablename__ = "candidate_list_members"

    list_id: Mapped[int] = mapped_column(ForeignKey("candidate_lists.id", ondelete="CASCADE"), primary_key=True)
    candidate_id: Mapped[int] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    added_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class SearchJob(Base):
    __tablename__ = "search_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    checkpoint: Mapped[dict] = mapped_column(JSON, default=dict)
    discovered: Mapped[int] = mapped_column(Integer, default=0)
    processed: Mapped[int] = mapped_column(Integer, default=0)
    matched: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[int] = mapped_column(Integer, default=0)
    api_requests: Mapped[int] = mapped_column(Integer, default=0)
    cache_hits: Mapped[int] = mapped_column(Integer, default=0)
    mode: Mapped[str] = mapped_column(String(10), default="direct")  # direct | network | hybrid
    review: Mapped[int] = mapped_column(Integer, default=0)  # needs manual review (information missing)
    rejected: Mapped[int] = mapped_column(Integer, default=0)
    duplicates: Mapped[int] = mapped_column(Integer, default=0)  # seen again within this job (cycles, overlaps)
    error_log: Mapped[list] = mapped_column(JSON, default=list)
    message: Mapped[str | None] = mapped_column(String(500))
    duration_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)


class SearchJobResult(Base):
    __tablename__ = "search_job_results"

    job_id: Mapped[int] = mapped_column(ForeignKey("search_jobs.id", ondelete="CASCADE"), primary_key=True)
    candidate_id: Mapped[int] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    found_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    position: Mapped[int] = mapped_column(Integer, default=0)
    outcome: Mapped[str] = mapped_column(String(10), default="qualified")  # qualified | review
    qualification: Mapped[dict | None] = mapped_column(JSON)
    # How the job found this person: direct search, a seed you entered, or a seed's network
    source: Mapped[str | None] = mapped_column(String(10))  # direct | seed | network
    depth: Mapped[int | None] = mapped_column(Integer)  # 0 = seed / direct, 1 = a seed's connection, ...
    via_login: Mapped[str | None] = mapped_column(String(64))  # whose followers / following list
    relation: Mapped[str | None] = mapped_column(String(10))  # follower | following (of via_login)


class SearchJobProfile(Base):
    """Every GitHub account a job has seen: dedupe, BFS frontier and resume state.

    Deleted when the job finishes; only the results (qualified / review) are kept.
    """

    __tablename__ = "search_job_profiles"

    job_id: Mapped[int] = mapped_column(ForeignKey("search_jobs.id", ondelete="CASCADE"), primary_key=True)
    github_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[str | None] = mapped_column(String(64))
    login: Mapped[str | None] = mapped_column(String(64))
    seq: Mapped[int] = mapped_column(Integer, default=0)  # discovery order (BFS queue order within a depth)
    depth: Mapped[int] = mapped_column(Integer, default=0)
    source: Mapped[str] = mapped_column(String(10), default="direct")
    via_login: Mapped[str | None] = mapped_column(String(64))
    relation: Mapped[str | None] = mapped_column(String(10))
    # pending (not evaluated yet) | qualified | review | rejected | missing (no longer on GitHub) | skipped
    status: Mapped[str] = mapped_column(String(10), default="pending")
    expanded: Mapped[bool] = mapped_column(Boolean, default=False)  # followers / following already fetched


class SearchPreset(Base):
    __tablename__ = "search_presets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ExportRecord(Base):
    __tablename__ = "exports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    format: Mapped[str] = mapped_column(String(10), nullable=False)
    scope: Mapped[str] = mapped_column(String(100), nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    columns: Mapped[list] = mapped_column(JSON, default=list)
    file_path: Mapped[str] = mapped_column(String(1000), nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)


class AppPreference(Base):
    __tablename__ = "app_preferences"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[dict | list | str | int | float | bool | None] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Profile(Base):
    """Every GitHub profile a search fetched, whatever the outcome. Saved to Excel and cleared when it
    passes Settings.profile_archive_limit rows (candidates are separate and are not affected)."""

    __tablename__ = "profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    github_id: Mapped[int] = mapped_column(Integer, unique=True, nullable=False)
    login: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str | None] = mapped_column(String(200))
    avatar_url: Mapped[str | None] = mapped_column(String(500))
    html_url: Mapped[str | None] = mapped_column(String(300))
    location: Mapped[str | None] = mapped_column(String(200))
    country_code: Mapped[str | None] = mapped_column(String(2), index=True)
    region: Mapped[str | None] = mapped_column(String(100))
    company: Mapped[str | None] = mapped_column(String(200))
    bio: Mapped[str | None] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(String(320))
    linkedin_url: Mapped[str | None] = mapped_column(String(500))
    website_url: Mapped[str | None] = mapped_column(String(500))
    portfolio_url: Mapped[str | None] = mapped_column(String(500))
    twitter_username: Mapped[str | None] = mapped_column(String(100))
    is_hireable: Mapped[bool] = mapped_column(Boolean, default=False)
    followers: Mapped[int] = mapped_column(Integer, default=0)
    public_repos: Mapped[int] = mapped_column(Integer, default=0)
    languages: Mapped[list | None] = mapped_column(JSON)
    skills: Mapped[list | None] = mapped_column(JSON)
    recent_contributions: Mapped[int] = mapped_column(Integer, default=0)
    last_active_at: Mapped[datetime | None] = mapped_column(DateTime)
    github_created_at: Mapped[datetime | None] = mapped_column(DateTime)
    outcome: Mapped[str | None] = mapped_column(String(10), index=True)
    qualification: Mapped[dict | None] = mapped_column(JSON)
    source: Mapped[str | None] = mapped_column(String(10))
    via_login: Mapped[str | None] = mapped_column(String(64))
    job_id: Mapped[int | None] = mapped_column(Integer)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    raw: Mapped[dict | None] = mapped_column(JSON)


class ProfileCache(Base):
    """Short-lived cache of raw GitHub profile payloads (purged after the cache TTL).

    Lets repeat searches re-evaluate recently checked profiles without API calls,
    while only *matching* profiles are promoted into the candidates table.
    """

    __tablename__ = "profile_cache"

    node_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    github_id: Mapped[int] = mapped_column(Integer, index=True)
    activity_days: Mapped[int] = mapped_column(Integer, default=90)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


Index("ix_candidates_updated", Candidate.updated_at)
Index("ix_job_results_job_pos", SearchJobResult.job_id, SearchJobResult.position)
Index("ix_job_profiles_status", SearchJobProfile.job_id, SearchJobProfile.status)
Index("ix_job_profiles_frontier", SearchJobProfile.job_id, SearchJobProfile.expanded, SearchJobProfile.depth,
      SearchJobProfile.seq)
