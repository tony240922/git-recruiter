"""Build export rows from the DB and write files + history."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.models import Candidate
from app.repositories import exports as export_repo
from app.repositories import preferences as prefs_repo
from app.repositories.candidates import CandidateFilter, all_ids
from app.services.export_format import normalize_columns, write_csv, write_xlsx

MAX_EXPORT_ROWS = 50_000


class ExportError(ValueError):
    pass


def export_folder(db: Session) -> Path:
    folder = (prefs_repo.get(db, "export") or {}).get("folder")
    path = Path(folder) if folder else get_settings().default_export_dir
    path.mkdir(parents=True, exist_ok=True)
    return path


def _usable(c: Candidate, kind: str, value: str | None):
    if not value or c.do_not_contact:
        return None
    for ct in c.contacts:
        if ct.kind == kind and ct.value == value and ct.is_usable:
            return ct
    return None


def candidate_export_row(c: Candidate) -> dict:
    """Only authorized contact data: revoked/invalid contacts and DNC candidates export blank contacts."""
    email = _usable(c, "email", c.primary_email)
    phone = _usable(c, "phone", c.primary_phone)
    linkedin = _usable(c, "linkedin", c.linkedin_url)
    resume = None
    if not c.do_not_contact:
        uploads = [r for r in c.resumes if r.kind == "upload"]
        links = [r.url for r in c.resumes if r.kind == "link"] + [
            ct.value for ct in c.contacts if ct.kind == "resume_link" and ct.is_usable
        ]
        resume = links[0] if links else (f"Uploaded: {uploads[-1].original_filename}" if uploads else None)
    rec = c.recruitment
    return {
        "name": c.display_name,
        "login": c.login,
        "primary_email": email.value if email else None,
        "email_source": email.source if email else None,
        "email_verification": email.verification if email else None,
        "primary_phone": phone.value if phone else None,
        "phone_source": phone.source if phone else None,
        "resume": resume,
        "linkedin_url": linkedin.value if linkedin else None,
        "html_url": c.html_url,
        "portfolio_url": c.portfolio_url,
        "portfolio_projects": [f"{p['name']} ({p.get('homepage') or p['url']})"
                               for p in ((c.portfolio or {}).get("projects") or [])],  # fmt: skip
        "website_url": c.website_url,
        "location": c.location,
        "company": c.company,
        "languages": c.languages or [],
        "skills": c.skills or [],
        "recent_contributions": c.recent_contributions,
        "last_active_at": c.last_active_at.strftime("%Y-%m-%d") if c.last_active_at else None,
        "status": c.status,
        "tags": (rec.tags if rec else []) or [],
        "notes": rec.notes if rec else None,
        "do_not_contact": c.do_not_contact,
        "_has_contact": bool(email or phone or linkedin),
        "_has_resume": bool(resume),
    }


def _safe_slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", s).strip("-")[:40] or "export"


def run_export(
    db: Session,
    *,
    fmt: str,
    scope: str,
    candidate_filter: CandidateFilter,
    columns: list[str] | None,
    only_authorized_contacts: bool,
    only_with_resume: bool,
) -> dict:
    if fmt not in ("csv", "xlsx"):
        raise ExportError("Format must be csv or xlsx")
    ids = all_ids(db, candidate_filter, limit=MAX_EXPORT_ROWS + 1)
    if len(ids) > MAX_EXPORT_ROWS:
        raise ExportError(f"Too many rows (limit {MAX_EXPORT_ROWS}). Narrow the filter.")
    rows: list[dict] = []
    for chunk_start in range(0, len(ids), 500):
        chunk = ids[chunk_start : chunk_start + 500]
        cands = db.scalars(
            select(Candidate)
            .where(Candidate.id.in_(chunk))
            .options(selectinload(Candidate.contacts), selectinload(Candidate.resumes),
                     selectinload(Candidate.recruitment))  # fmt: skip
        ).all()
        by_id = {c.id: c for c in cands}
        for cid in chunk:
            c = by_id.get(cid)
            if c is None:
                continue
            row = candidate_export_row(c)
            if only_authorized_contacts and not row["_has_contact"]:
                continue
            if only_with_resume and not row["_has_resume"]:
                continue
            rows.append(row)

    cols = normalize_columns(columns)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    file_name = f"devsource-{_safe_slug(scope)}-{stamp}.{fmt}"
    path = export_folder(db) / file_name
    (write_xlsx if fmt == "xlsx" else write_csv)(path, rows, cols)
    rec = export_repo.add(
        db, format=fmt, scope=scope[:100], row_count=len(rows), columns=cols, file_path=str(path), file_name=file_name
    )
    return {"id": rec.id, "file_name": file_name, "row_count": len(rows), "path": str(path)}
