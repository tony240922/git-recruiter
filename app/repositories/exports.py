"""Export history."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ExportRecord


def add(db: Session, **kw) -> ExportRecord:
    rec = ExportRecord(**kw)
    db.add(rec)
    db.flush()
    return rec


def list_all(db: Session, limit: int = 200) -> list[ExportRecord]:
    return list(db.scalars(select(ExportRecord).order_by(ExportRecord.created_at.desc()).limit(limit)))


def get(db: Session, export_id: int) -> ExportRecord | None:
    return db.get(ExportRecord, export_id)
