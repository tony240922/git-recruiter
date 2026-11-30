"""Candidate JSON API used by the Tabulator tables."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.integrations.github.client import GitHubError
from app.repositories import candidates as repo
from app.repositories import lists as lists_repo
from app.repositories.candidates import CandidateFilter
from app.schemas import BulkAction, CandidatePatch, ReviewDecision
from app.services import candidate_service as svc
from app.services import resume_service
from app.services.search_service import manager

router = APIRouter(prefix="/api/candidates", tags=["candidates"])


def _get_or_404(db: Session, candidate_id: int):
    c = repo.get(db, candidate_id)
    if c is None:
        raise HTTPException(404, "Candidate not found")
    return c


@router.get("")
def list_candidates(request: Request, db: Session = Depends(get_db)):
    qp = request.query_params
    f = CandidateFilter.from_mapping(qp)
    try:
        page, size = int(qp.get("page", 1)), int(qp.get("size", 50))
    except ValueError:
        page, size = 1, 50
    rows, total = repo.list_candidates(db, f, page, size, qp.get("sort"), qp.get("dir") == "desc")
    last_page = max(1, -(-total // max(1, size)))
    return {"last_page": last_page, "last_row": total, "data": [svc.to_row(c) for c in rows]}


@router.get("/stats")
def stats(request: Request, db: Session = Depends(get_db)):
    return repo.stats(db, CandidateFilter.from_mapping(request.query_params))


@router.get("/ids")
def ids(request: Request, db: Session = Depends(get_db)):
    """All ids matching the filter ('Select all filtered results')."""
    return {"ids": repo.all_ids(db, CandidateFilter.from_mapping(request.query_params))}


@router.get("/duplicates")
def duplicates(db: Session = Depends(get_db)):
    return repo.duplicates(db)


@router.get("/{candidate_id}")
def detail(candidate_id: int, db: Session = Depends(get_db)):
    return svc.to_row(_get_or_404(db, candidate_id))


@router.patch("/{candidate_id}")
def patch(candidate_id: int, body: CandidatePatch, db: Session = Depends(get_db)):
    c = _get_or_404(db, candidate_id)
    try:
        svc.update_recruitment(db, c, status=body.status, notes=body.notes, tags=body.tags)
        if body.is_saved is not None:
            svc.set_saved(db, c, body.is_saved)
    except svc.ValidationError as exc:
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    return svc.to_row(c)


@router.post("/{candidate_id}/review")
def review(candidate_id: int, body: ReviewDecision, db: Session = Depends(get_db)):
    """Manual review decision (the review queue): qualified, rejected, or clear (back to the automatic result)."""
    c = _get_or_404(db, candidate_id)
    try:
        svc.review_decision(c, body.decision)
    except svc.ValidationError as exc:
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    return svc.to_row(c)


@router.delete("/{candidate_id}")
def delete(candidate_id: int, db: Session = Depends(get_db)):
    svc.delete_candidate(db, _get_or_404(db, candidate_id))
    db.commit()
    return {"ok": True}


@router.post("/bulk")
def bulk(body: BulkAction, db: Session = Depends(get_db)):
    ids = body.ids
    if body.filter is not None:
        ids = repo.all_ids(db, CandidateFilter.from_mapping(body.filter))
    if not ids:
        raise HTTPException(422, "No candidates selected")
    n = len(ids)
    if body.action in ("save", "unsave"):
        for cid in ids:
            c = repo.get(db, cid)
            if c:
                svc.set_saved(db, c, body.action == "save")
    elif body.action == "status":
        try:
            svc.bulk_status(db, ids, body.status or "")
        except svc.ValidationError as exc:
            raise HTTPException(422, str(exc)) from exc
    elif body.action == "add_to_list":
        list_id = body.list_id
        if not list_id and body.list_name:
            list_id = lists_repo.create_list(db, body.list_name).id
        if not list_id:
            raise HTTPException(422, "Choose a list")
        lists_repo.add_members(db, list_id, ids)
    elif body.action == "remove_from_list":
        if not body.list_id:
            raise HTTPException(422, "Choose a list")
        lists_repo.remove_members(db, body.list_id, ids)
    elif body.action == "delete":
        for cid in ids:
            c = repo.get(db, cid)
            if c:
                svc.delete_candidate(db, c)
    else:
        raise HTTPException(422, "Unknown action")
    db.commit()
    return {"ok": True, "count": n}


@router.post("/{candidate_id}/refresh")
async def refresh(candidate_id: int):
    try:
        await manager.refresh_candidate(candidate_id)
    except GitHubError as exc:
        raise HTTPException(502, str(exc)) from exc
    return {"ok": True}


@router.get("/{candidate_id}/resume")
def view_resume(candidate_id: int, db: Session = Depends(get_db)):
    """Open the best available resume: uploaded file inline, otherwise the public link."""
    c = _get_or_404(db, candidate_id)
    best = resume_service.best_resume(c)
    if best is None:
        raise HTTPException(404, "No resume available")
    if best["kind"] == "link":
        return RedirectResponse(best["url"], status_code=302)
    return _file(best["resume"], inline=True)


@router.get("/{candidate_id}/resumes/{resume_id}/file")
def resume_file(candidate_id: int, resume_id: int, download: bool = False, db: Session = Depends(get_db)):
    c = _get_or_404(db, candidate_id)
    r = next((x for x in c.resumes if x.id == resume_id and x.kind == "upload"), None)
    if r is None:
        raise HTTPException(404, "Resume not found")
    return _file(r, inline=not download)


def _file(r, inline: bool):
    try:
        path = resume_service.resolve(r.file_path)
    except resume_service.ResumeError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not path.exists():
        raise HTTPException(404, "Resume file is missing on disk")
    return FileResponse(
        path,
        media_type=r.content_type or "application/octet-stream",
        filename=r.original_filename or path.name,
        content_disposition_type="inline" if inline else "attachment",
    )
