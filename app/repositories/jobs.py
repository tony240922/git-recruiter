"""Search job persistence: jobs, results and per-job traversal state."""

from __future__ import annotations

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.models import JOB_ACTIVE, SearchJob, SearchJobProfile, SearchJobResult, utcnow


def create(db: Session, params: dict) -> SearchJob:
    job = SearchJob(status="queued", params=params, checkpoint={}, error_log=[], mode=params.get("mode", "direct"))
    db.add(job)
    db.flush()
    return job


def get(db: Session, job_id: int) -> SearchJob | None:
    return db.get(SearchJob, job_id)


def list_jobs(db: Session, limit: int = 200) -> list[SearchJob]:
    return list(db.scalars(select(SearchJob).order_by(SearchJob.created_at.desc()).limit(limit)))


def latest(db: Session) -> SearchJob | None:
    return db.scalar(select(SearchJob).order_by(SearchJob.created_at.desc()).limit(1))


def mark_interrupted(db: Session) -> int:
    """On startup: anything left running/paused by a previous process becomes resumable."""
    n = 0
    for job in db.scalars(select(SearchJob).where(SearchJob.status.in_(JOB_ACTIVE))):
        job.status = "interrupted"
        job.message = "Interrupted when DevSource stopped. Resume to continue from the last checkpoint."
        n += 1
    return n


def add_result(db: Session, job_id: int, candidate_id: int, **details) -> bool:
    """Record a result (outcome, qualification, provenance); False if already recorded for this job."""
    pos = (db.scalar(select(func.max(SearchJobResult.position)).where(SearchJobResult.job_id == job_id)) or 0) + 1
    res = db.execute(
        sqlite_insert(SearchJobResult)
        .values(job_id=job_id, candidate_id=candidate_id, position=pos, found_at=utcnow(), **details)
        .on_conflict_do_nothing(index_elements=["job_id", "candidate_id"])
    )
    return (res.rowcount or 0) > 0


def count_results(db: Session, job_id: int, outcome: str) -> int:
    return db.scalar(
        select(func.count()).where(SearchJobResult.job_id == job_id, SearchJobResult.outcome == outcome)
    ) or 0


def latest_result_for(db: Session, candidate_id: int) -> SearchJobResult | None:
    """How a candidate was most recently found (for the drawer)."""
    return db.scalar(
        select(SearchJobResult).where(SearchJobResult.candidate_id == candidate_id)
        .order_by(SearchJobResult.found_at.desc()).limit(1)
    )  # fmt: skip


def delete_job(db: Session, job: SearchJob) -> None:
    db.delete(job)


# ------------------------------------------------------------------ traversal state (search_job_profiles)
def register_profiles(db: Session, job_id: int, found: list[dict]) -> list[dict]:
    """Remember profiles this job has not seen before; return only those, in order (dedupe by GitHub id)."""
    ids = [f["github_id"] for f in found]
    seen = set(db.scalars(
        select(SearchJobProfile.github_id).where(SearchJobProfile.job_id == job_id, SearchJobProfile.github_id.in_(ids))
    ))  # fmt: skip
    seq = db.scalar(select(func.max(SearchJobProfile.seq)).where(SearchJobProfile.job_id == job_id)) or 0
    new: list[dict] = []
    for f in found:
        if f["github_id"] in seen:
            continue
        seen.add(f["github_id"])
        seq += 1
        db.add(SearchJobProfile(job_id=job_id, seq=seq, status="pending", expanded=False, **f))
        new.append(f)
    db.flush()
    return new


def set_profile_statuses(db: Session, job_id: int, statuses: dict[int, str]) -> None:
    for status in set(statuses.values()):
        ids = [gid for gid, s in statuses.items() if s == status]
        db.execute(
            update(SearchJobProfile)
            .where(SearchJobProfile.job_id == job_id, SearchJobProfile.github_id.in_(ids))
            .values(status=status)
        )


def pending_profiles(db: Session, job_id: int, limit: int = 100) -> list[SearchJobProfile]:
    """Profiles registered but not evaluated yet (the job stopped in between)."""
    return list(db.scalars(
        select(SearchJobProfile).where(SearchJobProfile.job_id == job_id, SearchJobProfile.status == "pending")
        .order_by(SearchJobProfile.seq).limit(limit)
    ))  # fmt: skip


def _frontier(job_id: int, max_depth: int):
    """Profiles whose followers / following should still be explored: seeds always,
    network-found developers only when they qualified themselves. Breadth-first order."""
    return (
        select(SearchJobProfile)
        .where(
            SearchJobProfile.job_id == job_id,
            SearchJobProfile.expanded.is_(False),
            SearchJobProfile.depth < max_depth,
            SearchJobProfile.login.is_not(None),
            or_(
                SearchJobProfile.source == "seed",
                and_(SearchJobProfile.source == "network", SearchJobProfile.status == "qualified"),
            ),
        )
        .order_by(SearchJobProfile.depth, SearchJobProfile.seq)
    )


def next_frontier(db: Session, job_id: int, max_depth: int) -> SearchJobProfile | None:
    return db.scalar(_frontier(job_id, max_depth).limit(1))


def frontier_count(db: Session, job_id: int, max_depth: int) -> int:
    return db.scalar(select(func.count()).select_from(_frontier(job_id, max_depth).subquery())) or 0


def mark_expanded(db: Session, job_id: int, github_id: int) -> None:
    db.execute(
        update(SearchJobProfile)
        .where(SearchJobProfile.job_id == job_id, SearchJobProfile.github_id == github_id)
        .values(expanded=True)
    )


def promote_seeds(db: Session, job_id: int, github_ids: list[int]) -> None:
    if github_ids:
        db.execute(
            update(SearchJobProfile)
            .where(SearchJobProfile.job_id == job_id, SearchJobProfile.github_id.in_(github_ids))
            .values(source="seed", depth=0)
        )


def top_direct_qualified(db: Session, job_id: int, limit: int) -> list[int]:
    """The first qualified direct-search results: hybrid search uses them as extra seeds."""
    return list(db.scalars(
        select(SearchJobProfile.github_id)
        .where(SearchJobProfile.job_id == job_id, SearchJobProfile.source == "direct",
               SearchJobProfile.status == "qualified")
        .order_by(SearchJobProfile.seq).limit(limit)
    ))  # fmt: skip


def seed_count(db: Session, job_id: int) -> int:
    return db.scalar(
        select(func.count()).where(SearchJobProfile.job_id == job_id, SearchJobProfile.source == "seed")
    ) or 0


def clear_profiles(db: Session, job_id: int) -> None:
    """A finished job no longer needs its traversal state (incl. rejected profiles): delete it."""
    db.execute(delete(SearchJobProfile).where(SearchJobProfile.job_id == job_id))
