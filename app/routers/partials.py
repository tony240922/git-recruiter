"""HTMX partials: the candidate details drawer and its inline forms.

Every action re-renders the drawer body, and sets HX-Trigger so the table refreshes.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.repositories import candidates as repo
from app.repositories import jobs as job_repo
from app.repositories import lists as lists_repo
from app.services import candidate_service as svc
from app.services import resume_service
from app.services.matching import CRITERION_LABELS
from app.templating import templates

router = APIRouter(prefix="/partials", include_in_schema=False)


def _drawer(request: Request, db: Session, candidate_id: int, tab: str = "overview",
            error: str | None = None, notice: str | None = None, changed: bool = False,
            add: str = "") -> HTMLResponse:  # fmt: skip
    c = repo.get(db, candidate_id)
    if c is None:
        return HTMLResponse('<div class="p-4 text-muted">Candidate not found (it may have been deleted).</div>')
    ctx = {
        "request": request,
        "c": c,
        "tab": tab,
        "add_kind": add if add in svc.CONTACT_KINDS else "",  # open the add-contact form ready for this kind
        "error": error,
        "notice": notice,
        "lists": lists_repo.all_lists(db),
        "member_of": lists_repo.lists_for(db, c.id),
        "best_resume": resume_service.best_resume(c),
        "resume_max_mb": get_settings().resume_max_bytes // (1024 * 1024),
        "found": job_repo.latest_result_for(db, c.id),
        "criterion_labels": CRITERION_LABELS,
    }
    resp = templates.TemplateResponse(request, "partials/candidate_drawer.html", ctx)
    if changed:
        resp.headers["HX-Trigger"] = json.dumps({"candidate-changed": {"id": c.id}})
    return resp


def _cand(db: Session, candidate_id: int):
    c = repo.get(db, candidate_id)
    if c is None:
        raise HTTPException(404, "Candidate not found")
    return c


@router.get("/candidates/{candidate_id}/drawer", response_class=HTMLResponse)
def drawer(request: Request, candidate_id: int, tab: str = "overview", add: str = "", db: Session = Depends(get_db)):
    return _drawer(request, db, candidate_id, tab, add=add)


def _action(request, db, candidate_id, tab, fn, notice="Saved"):
    c = _cand(db, candidate_id)
    try:
        fn(c)
        db.commit()
    except (svc.ValidationError, resume_service.ResumeError) as exc:
        db.rollback()
        return _drawer(request, db, candidate_id, tab, error=str(exc))
    return _drawer(request, db, candidate_id, tab, notice=notice, changed=True)


@router.post("/candidates/{candidate_id}/recruitment", response_class=HTMLResponse)
def recruitment(
    request: Request,
    candidate_id: int,
    status: str = Form(...),
    notes: str = Form(""),
    tags: str = Form(""),
    db: Session = Depends(get_db),
):
    tag_list = [t for t in tags.split(",")]
    return _action(request, db, candidate_id, "recruitment",
                   lambda c: svc.update_recruitment(db, c, status=status, notes=notes, tags=tag_list))  # fmt: skip


@router.post("/candidates/{candidate_id}/dnc", response_class=HTMLResponse)
def dnc(request: Request, candidate_id: int, value: str = Form(...), opt_out: str = Form(""),
        db: Session = Depends(get_db)):  # fmt: skip
    on = value == "1"
    return _action(request, db, candidate_id, "recruitment",
                   lambda c: svc.set_do_not_contact(db, c, on, opt_out=opt_out == "1"),
                   "Marked do-not-contact" if on else "Do-not-contact removed")  # fmt: skip


@router.post("/candidates/{candidate_id}/events", response_class=HTMLResponse)
def add_event(request: Request, candidate_id: int, channel: str = Form("email"), direction: str = Form("outbound"),
              summary: str = Form(""), db: Session = Depends(get_db)):  # fmt: skip
    return _action(request, db, candidate_id, "recruitment",
                   lambda c: svc.add_event(db, c, channel, direction, summary), "Contact logged")  # fmt: skip


@router.post("/candidates/{candidate_id}/contacts", response_class=HTMLResponse)
def add_contact(
    request: Request,
    candidate_id: int,
    kind: str = Form(...),
    value: str = Form(...),
    source: str = Form("manual"),
    verification: str = Form("unverified"),
    permission: str = Form("unknown"),
    is_primary: str = Form(""),
    db: Session = Depends(get_db),
):
    return _action(request, db, candidate_id, "contact", lambda c: svc.add_contact(
        db, c, kind=kind, value=value, source=source, verification=verification,
        permission=permission, is_primary=is_primary == "1"), "Contact added")  # fmt: skip


@router.post("/candidates/{candidate_id}/contacts/{contact_id}", response_class=HTMLResponse)
def update_contact(
    request: Request,
    candidate_id: int,
    contact_id: int,
    verification: str = Form(None),
    permission: str = Form(None),
    is_primary: str = Form(""),
    db: Session = Depends(get_db),
):
    fields = {k: v for k, v in {"verification": verification, "permission": permission}.items() if v}
    if is_primary == "1":
        fields["is_primary"] = True
    return _action(request, db, candidate_id, "contact",
                   lambda c: svc.update_contact(db, c, contact_id, **fields), "Contact updated")  # fmt: skip


@router.post("/candidates/{candidate_id}/contacts/{contact_id}/delete", response_class=HTMLResponse)
def delete_contact(request: Request, candidate_id: int, contact_id: int, db: Session = Depends(get_db)):
    return _action(request, db, candidate_id, "contact",
                   lambda c: svc.delete_contact(db, c, contact_id), "Contact removed")  # fmt: skip


@router.post("/candidates/{candidate_id}/resume", response_class=HTMLResponse)
async def upload_resume(request: Request, candidate_id: int, file: UploadFile = File(...),
                        db: Session = Depends(get_db)):  # fmt: skip
    limit = get_settings().resume_max_bytes
    data = await file.read(limit + 1)
    name = file.filename or "resume"
    return _action(request, db, candidate_id, "resume",
                   lambda c: resume_service.save_upload(db, c, name, data), "Resume uploaded")  # fmt: skip


@router.post("/candidates/{candidate_id}/resume-link", response_class=HTMLResponse)
def add_resume_link(request: Request, candidate_id: int, url: str = Form(...), db: Session = Depends(get_db)):
    return _action(request, db, candidate_id, "resume",
                   lambda c: resume_service.add_link(db, c, url), "Resume link added")  # fmt: skip


@router.post("/candidates/{candidate_id}/resumes/{resume_id}/delete", response_class=HTMLResponse)
def delete_resume(request: Request, candidate_id: int, resume_id: int, db: Session = Depends(get_db)):
    return _action(request, db, candidate_id, "resume",
                   lambda c: resume_service.remove(db, c, resume_id), "Resume removed")  # fmt: skip


@router.post("/candidates/{candidate_id}/review", response_class=HTMLResponse)
def review(request: Request, candidate_id: int, decision: str = Form(...), db: Session = Depends(get_db)):
    notice = {"qualified": "Marked as qualified", "rejected": "Marked as not qualified",
              "clear": "Review decision cleared"}.get(decision, "Saved")  # fmt: skip
    return _action(request, db, candidate_id, "overview", lambda c: svc.review_decision(c, decision), notice)


@router.post("/candidates/{candidate_id}/save", response_class=HTMLResponse)
def toggle_save(request: Request, candidate_id: int, value: str = Form("1"), db: Session = Depends(get_db)):
    notice = "Saved" if value == "1" else "Removed from saved"
    return _action(request, db, candidate_id, "overview", lambda c: svc.set_saved(db, c, value == "1"), notice)


@router.post("/candidates/{candidate_id}/lists", response_class=HTMLResponse)
async def set_lists(request: Request, candidate_id: int, db: Session = Depends(get_db)):
    form = await request.form()
    wanted = {int(v) for v in form.getlist("list_ids") if str(v).isdigit()}
    new_name = str(form.get("new_list") or "").strip()

    def fn(c):
        if new_name:
            wanted.add(lists_repo.create_list(db, new_name).id)
        current = lists_repo.lists_for(db, c.id)
        for lid in wanted - current:
            lists_repo.add_members(db, lid, [c.id])
        for lid in current - wanted:
            lists_repo.remove_members(db, lid, [c.id])
        if wanted:
            c.is_saved = True

    return _action(request, db, candidate_id, "overview", fn, "Lists updated")
