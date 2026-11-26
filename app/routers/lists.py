"""Saved candidate lists."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.repositories import lists as lists_repo
from app.schemas import ListCreate

router = APIRouter(prefix="/api/lists", tags=["lists"])


@router.get("")
def all_lists(db: Session = Depends(get_db)):
    return lists_repo.all_lists(db)


@router.post("")
def create(body: ListCreate, db: Session = Depends(get_db)):
    li = lists_repo.create_list(db, body.name, body.description)
    db.commit()
    return {"id": li.id, "name": li.name}


@router.patch("/{list_id}")
def rename(list_id: int, body: ListCreate, db: Session = Depends(get_db)):
    try:
        lists_repo.rename_list(db, list_id, body.name)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "A list with that name already exists") from exc
    return {"ok": True}


@router.delete("/{list_id}")
def delete(list_id: int, db: Session = Depends(get_db)):
    lists_repo.delete_list(db, list_id)
    db.commit()
    return {"ok": True}
