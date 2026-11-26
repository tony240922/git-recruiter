"""Data retention: remove stale, untouched, unsaved candidates and old cache entries."""

from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import selectinload

from app.database import session_scope
from app.models import Candidate, CandidateListMember, RecruitmentRecord, utcnow
from app.repositories import preferences as prefs_repo
from app.services.search_service import purge_profile_cache

log = logging.getLogger("devsource.retention")


def apply_retention() -> dict:
    with session_scope() as db:
        runtime = prefs_repo.get(db, "runtime") or {}
    days = int(runtime.get("retention_days") or 0)
    cache_days = int(runtime.get("profile_cache_days") or 7)
    removed_cache = purge_profile_cache(max(cache_days, 1))
    removed = 0
    if days > 0:
        cutoff = utcnow() - timedelta(days=days)
        with session_scope() as db:
            in_list = select(CandidateListMember.candidate_id)
            stmt = (
                select(Candidate)
                .outerjoin(RecruitmentRecord, RecruitmentRecord.candidate_id == Candidate.id)
                .where(
                    Candidate.is_saved.is_(False),
                    Candidate.updated_at < cutoff,
                    Candidate.id.not_in(in_list),
                    or_(RecruitmentRecord.candidate_id.is_(None), RecruitmentRecord.status == "New"),
                    or_(RecruitmentRecord.notes.is_(None), RecruitmentRecord.notes == ""),
                    Candidate.has_phone.is_(False),
                )
                .options(selectinload(Candidate.resumes))
            )
            for c in db.scalars(stmt).all():
                if c.resumes:
                    continue  # never auto-delete someone with a stored resume
                db.delete(c)
                removed += 1
    log.info("Retention: removed %s candidates, %s cache entries", removed, removed_cache)
    return {"candidates_removed": removed, "cache_removed": removed_cache}
