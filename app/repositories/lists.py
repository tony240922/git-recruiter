"""Saved candidate lists and search presets."""

from __future__ import annotations

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.models import Candidate, CandidateList, CandidateListMember, SearchPreset, utcnow


def all_lists(db: Session) -> list[dict]:
    counts = dict(
        db.execute(
            select(CandidateListMember.list_id, func.count()).group_by(CandidateListMember.list_id)
        ).all()
    )
    return [
        {"id": li.id, "name": li.name, "description": li.description, "count": int(counts.get(li.id, 0))}
        for li in db.scalars(select(CandidateList).order_by(func.lower(CandidateList.name)))
    ]


def create_list(db: Session, name: str, description: str | None = None) -> CandidateList:
    existing = db.scalar(select(CandidateList).where(func.lower(CandidateList.name) == name.strip().lower()))
    if existing:
        return existing
    li = CandidateList(name=name.strip(), description=description)
    db.add(li)
    db.flush()
    return li


def rename_list(db: Session, list_id: int, name: str) -> None:
    li = db.get(CandidateList, list_id)
    if li:
        li.name = name.strip()


def delete_list(db: Session, list_id: int) -> None:
    li = db.get(CandidateList, list_id)
    if li:
        db.delete(li)


def add_members(db: Session, list_id: int, candidate_ids: list[int]) -> int:
    added = 0
    for cid in candidate_ids:
        res = db.execute(
            sqlite_insert(CandidateListMember)
            .values(list_id=list_id, candidate_id=cid, added_at=utcnow())
            .on_conflict_do_nothing()
        )
        added += res.rowcount or 0
    if candidate_ids:
        for c in db.scalars(select(Candidate).where(Candidate.id.in_(candidate_ids))):
            c.is_saved = True
    return added


def remove_members(db: Session, list_id: int, candidate_ids: list[int]) -> None:
    db.execute(
        delete(CandidateListMember).where(
            CandidateListMember.list_id == list_id, CandidateListMember.candidate_id.in_(candidate_ids)
        )
    )


def lists_for(db: Session, candidate_id: int) -> set[int]:
    return set(
        db.scalars(select(CandidateListMember.list_id).where(CandidateListMember.candidate_id == candidate_id))
    )


def all_presets(db: Session) -> list[SearchPreset]:
    return list(db.scalars(select(SearchPreset).order_by(func.lower(SearchPreset.name))))


def save_preset(db: Session, name: str, params: dict) -> SearchPreset:
    p = db.scalar(select(SearchPreset).where(func.lower(SearchPreset.name) == name.strip().lower()))
    if p:
        p.params = params
    else:
        p = SearchPreset(name=name.strip(), params=params)
        db.add(p)
    db.flush()
    return p


def delete_preset(db: Session, preset_id: int) -> None:
    p = db.get(SearchPreset, preset_id)
    if p:
        db.delete(p)
