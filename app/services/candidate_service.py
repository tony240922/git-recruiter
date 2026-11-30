"""Candidate business logic shared by JSON API and HTMX drawer routes."""

from __future__ import annotations

import re

from sqlalchemy.orm import Session

from app.models import (
    CONTACT_KINDS,
    CONTACT_SOURCES,
    PERMISSION_STATUSES,
    RECRUITMENT_STATUSES,
    VERIFICATION_STATUSES,
    Candidate,
    CandidateContact,
    ContactEvent,
    utcnow,
)
from app.repositories import candidates as repo
from app.services import resume_service
from app.services.matching import CRITERION_LABELS

REVIEW_DECISIONS = ("qualified", "rejected", "clear")
EMAIL_FULL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,24}$")
PHONE_RE = re.compile(r"^\+?[0-9 ()\-.]{7,25}$")


class ValidationError(ValueError):
    pass


def _contact_meta(c: Candidate, kind: str, value: str | None) -> dict | None:
    if not value:
        return None
    for ct in c.contacts:
        if ct.kind == kind and ct.value == value:
            return {"source": ct.source, "verification": ct.verification, "permission": ct.permission}
    return None


def to_row(c: Candidate) -> dict:
    """Table row. Missing values stay null; the UI renders them as 'Not available'."""
    dnc = c.do_not_contact
    website = next((ct.value for ct in c.contacts if ct.kind == "website" and ct.is_usable), c.website_url)
    return {
        "id": c.id,
        "name": c.display_name,
        "login": c.login,
        "avatar_url": c.avatar_url,
        "html_url": c.html_url,
        "primary_email": c.primary_email,
        "email_meta": _contact_meta(c, "email", c.primary_email),
        "primary_phone": c.primary_phone,
        "phone_meta": _contact_meta(c, "phone", c.primary_phone),
        "has_resume": c.has_resume,
        "linkedin_url": c.linkedin_url,
        "website_url": website,
        "portfolio_url": c.portfolio_url,
        "portfolio_projects": len((c.portfolio or {}).get("projects") or []),
        "portfolio_source": (c.portfolio or {}).get("source"),
        "location": c.location,
        "company": c.company,
        "skills": (list(c.languages or [])[:4] + list(c.skills or [])[:6])[:8],
        "last_active_at": c.last_active_at.isoformat() if c.last_active_at else None,
        "recent_contributions": c.recent_contributions,
        "status": c.status,
        "is_saved": c.is_saved,
        "do_not_contact": dnc,
        "tags": list(c.recruitment.tags or []) if c.recruitment else [],
        **qualification_summary(c),
    }


def qualification_summary(c: Candidate) -> dict:
    """Qualification status plus the criteria that failed / could not be checked (labels, for tooltips)."""
    q = c.qualification or {}
    criteria = q.get("criteria") or {}
    return {
        "qualification": c.qualification_status,
        "score": (q.get("evidence") or {}).get("score"),
        "qualification_manual": bool(q.get("manual")),
        "qualification_unknown": [CRITERION_LABELS.get(k, k) for k, v in criteria.items() if v == "unknown"],
        "qualification_failed": [CRITERION_LABELS.get(k, k) for k, v in criteria.items() if v == "fail"],
    }


def review_decision(c: Candidate, decision: str) -> None:
    """Manual review: confirm or reject a candidate, or clear the decision (back to the automatic result)."""
    if decision not in REVIEW_DECISIONS:
        raise ValidationError(f"Unknown review decision {decision!r}")
    q = dict(c.qualification or {})
    if decision == "clear":
        q.pop("manual", None)
        c.qualification, c.qualification_status = q, q.get("outcome")
        return
    q["manual"] = {"decision": decision, "at": utcnow().isoformat(timespec="seconds")}
    c.qualification, c.qualification_status = q, decision


def update_recruitment(
    db: Session,
    c: Candidate,
    *,
    status: str | None = None,
    notes: str | None = None,
    tags: list[str] | None = None,
) -> None:
    rec = repo.ensure_recruitment(db, c)
    if status is not None:
        if status not in RECRUITMENT_STATUSES:
            raise ValidationError(f"Unknown status {status!r}")
        rec.status = status
        if status == "Do not contact":
            set_do_not_contact(db, c, True)
        elif rec.do_not_contact:
            # leaving DNC requires an explicit toggle; keep the flag
            rec.status = "Do not contact"
    if notes is not None:
        rec.notes = notes[:20000]
    if tags is not None:
        clean = sorted({t.strip()[:40] for t in tags if t and t.strip()})
        rec.tags = clean[:30]


def set_do_not_contact(db: Session, c: Candidate, value: bool, opt_out: bool = False) -> None:
    rec = repo.ensure_recruitment(db, c)
    rec.do_not_contact = value
    if value:
        rec.status = "Do not contact"
        if opt_out:
            rec.opted_out_at = utcnow()
            for ct in c.contacts:
                ct.permission = "revoked"
    else:
        if rec.status == "Do not contact":
            rec.status = "Under review"
        rec.opted_out_at = None
    repo.sync_summary(c)


def set_saved(db: Session, c: Candidate, saved: bool) -> None:
    c.is_saved = saved
    repo.ensure_recruitment(db, c)


def validate_contact(kind: str, value: str) -> str:
    value = (value or "").strip()
    if kind not in CONTACT_KINDS:
        raise ValidationError("Unknown contact type")
    if not value:
        raise ValidationError("Value is required")
    if kind == "email":
        value = value.lower()
        if not EMAIL_FULL_RE.match(value):
            raise ValidationError("Not a valid email address")
    elif kind == "phone":
        if not PHONE_RE.match(value):
            raise ValidationError("Not a valid phone number")
    elif kind in {"linkedin", "website", "resume_link"}:
        if not re.match(r"^https?://", value, re.IGNORECASE):
            value = "https://" + value
        if " " in value or len(value) > 500:
            raise ValidationError("Not a valid URL")
    return value


def add_contact(
    db: Session,
    c: Candidate,
    *,
    kind: str,
    value: str,
    source: str,
    verification: str = "unverified",
    permission: str = "unknown",
    label: str | None = None,
    is_primary: bool = False,
) -> CandidateContact:
    value = validate_contact(kind, value)
    if source not in CONTACT_SOURCES:
        raise ValidationError("Unknown source")
    if verification not in VERIFICATION_STATUSES or permission not in PERMISSION_STATUSES:
        raise ValidationError("Unknown verification or permission status")
    for ct in c.contacts:
        if ct.kind == kind and ct.value.lower() == value.lower():
            raise ValidationError("This contact already exists for the candidate")
    if is_primary:
        for ct in c.contacts:
            if ct.kind == kind:
                ct.is_primary = False
    ct = CandidateContact(
        kind=kind, value=value, source=source, verification=verification,
        permission="revoked" if c.do_not_contact and c.recruitment and c.recruitment.opted_out_at else permission,
        label=label, is_primary=is_primary,
    )  # fmt: skip
    c.contacts.append(ct)
    db.flush()
    repo.sync_summary(c)
    return ct


def update_contact(db: Session, c: Candidate, contact_id: int, **fields) -> None:
    ct = next((x for x in c.contacts if x.id == contact_id), None)
    if ct is None:
        raise ValidationError("Contact not found")
    if "verification" in fields and fields["verification"] in VERIFICATION_STATUSES:
        ct.verification = fields["verification"]
    if "permission" in fields and fields["permission"] in PERMISSION_STATUSES:
        ct.permission = fields["permission"]
    if fields.get("is_primary"):
        for x in c.contacts:
            if x.kind == ct.kind:
                x.is_primary = x.id == ct.id
    if fields.get("value"):
        ct.value = validate_contact(ct.kind, fields["value"])
    db.flush()
    repo.sync_summary(c)


def delete_contact(db: Session, c: Candidate, contact_id: int) -> None:
    ct = next((x for x in c.contacts if x.id == contact_id), None)
    if ct is not None:
        c.contacts.remove(ct)
        db.flush()
        repo.sync_summary(c)


def add_event(db: Session, c: Candidate, channel: str, direction: str, summary: str) -> None:
    summary = (summary or "").strip()
    if not summary:
        raise ValidationError("Summary is required")
    c.events.append(ContactEvent(channel=channel[:20], direction=direction[:10], summary=summary[:5000]))
    rec = repo.ensure_recruitment(db, c)
    if direction == "outbound" and rec.status in ("New", "Under review", "Shortlisted"):
        rec.status = "Contacted"
    elif direction == "inbound" and rec.status in ("New", "Under review", "Shortlisted", "Contacted"):
        rec.status = "Replied"
    db.flush()


def delete_candidate(db: Session, c: Candidate) -> None:
    resume_service.delete_all_files(c)
    db.delete(c)
    db.flush()


def bulk_status(db: Session, ids: list[int], status: str) -> int:
    n = 0
    for cid in ids:
        c = repo.get(db, cid)
        if c:
            update_recruitment(db, c, status=status)
            n += 1
    return n
