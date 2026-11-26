"""Full-page routes (server-rendered shells; data is loaded via the JSON API)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models import JOB_RESUMABLE
from app.repositories import exports as export_repo
from app.repositories import jobs as job_repo
from app.repositories import lists as lists_repo
from app.repositories import preferences as prefs_repo
from app.services.export_service import export_folder
from app.templating import templates

router = APIRouter(include_in_schema=False)


def _ctx(request: Request, db: Session, page: str, **extra) -> dict:
    prefs = prefs_repo.get_all(db)
    return {
        "request": request,
        "page": page,
        "prefs": prefs,
        "lists": lists_repo.all_lists(db),
        "has_token": get_settings().has_token,
        "viewer_url": get_settings().viewer_url,
        **extra,
    }


def _job_summary(job) -> dict:
    """What the progress strip shows for a search that is not running right now."""
    p = job.params or {}
    return {
        "id": job.id, "status": job.status, "message": job.message, "mode": job.mode,
        "matched": job.matched, "review": job.review, "rejected": job.rejected, "processed": job.processed,
        "discovered": job.discovered, "duplicates": job.duplicates, "errors": job.errors,
        "cache_hits": job.cache_hits, "api_requests": job.api_requests, "elapsed": job.duration_seconds,
        "max_results": p.get("max_results", 0), "request_budget": p.get("request_budget", 0),
    }  # fmt: skip


@router.get("/", response_class=HTMLResponse)
def finder(request: Request, job: int | None = None, rerun: int | None = None, db: Session = Depends(get_db)):
    params = None
    if rerun:
        j = job_repo.get(db, rerun)
        params = dict(j.params) if j else None
    current = job_repo.get(db, job) if job else job_repo.latest(db)
    ctx = _ctx(
        request, db, "finder",
        initial_params=params,
        current_job=_job_summary(current) if current else None,
    )  # fmt: skip
    return templates.TemplateResponse(request, "pages/finder.html", ctx)


@router.get("/saved", response_class=HTMLResponse)
def saved(request: Request, db: Session = Depends(get_db)):
    return templates.TemplateResponse(request, "pages/saved.html", _ctx(request, db, "saved"))


@router.get("/history", response_class=HTMLResponse)
def history(request: Request, db: Session = Depends(get_db)):
    ctx = _ctx(request, db, "history", jobs=job_repo.list_jobs(db), resumable=JOB_RESUMABLE)
    return templates.TemplateResponse(request, "pages/history.html", ctx)


@router.get("/exports", response_class=HTMLResponse)
def exports(request: Request, db: Session = Depends(get_db)):
    ctx = _ctx(request, db, "exports", exports=export_repo.list_all(db), folder=str(export_folder(db)))
    return templates.TemplateResponse(request, "pages/exports.html", ctx)


@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, db: Session = Depends(get_db)):
    s = get_settings()
    ctx = _ctx(request, db, "settings", folder=str(export_folder(db)), data_dir=str(s.data_dir),
               resume_max_mb=s.resume_max_bytes // (1024 * 1024))  # fmt: skip
    return templates.TemplateResponse(request, "pages/settings.html", ctx)
