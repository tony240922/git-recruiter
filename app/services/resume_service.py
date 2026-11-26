"""Resume storage: validated PDF/DOCX uploads under data/resumes, plus public links."""

from __future__ import annotations

import logging
import uuid
import zipfile
from io import BytesIO
from pathlib import Path

from app.config import get_settings

log = logging.getLogger("devsource.resumes")

ALLOWED = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


class ResumeError(ValueError):
    pass


def validate_upload(filename: str, data: bytes) -> tuple[str, str]:
    """Return (extension, content_type) or raise ResumeError."""
    settings = get_settings()
    ext = Path(filename or "").suffix.lower()
    if ext not in ALLOWED:
        raise ResumeError("Only PDF and DOCX resumes are accepted")
    if not data:
        raise ResumeError("The file is empty")
    if len(data) > settings.resume_max_bytes:
        raise ResumeError(f"File exceeds {settings.resume_max_bytes // (1024 * 1024)} MB limit")
    if ext == ".pdf" and not data[:1024].lstrip().startswith(b"%PDF-"):
        raise ResumeError("File content is not a PDF")
    if ext == ".docx":
        try:
            with zipfile.ZipFile(BytesIO(data)) as z:
                if "word/document.xml" not in z.namelist():
                    raise ResumeError("File content is not a Word document")
        except zipfile.BadZipFile as exc:
            raise ResumeError("File content is not a Word document") from exc
    return ext, ALLOWED[ext]


def store(candidate_id: int, ext: str, data: bytes) -> str:
    """Write file with a random name; returns path relative to resume_dir."""
    rel = Path(str(candidate_id)) / f"{uuid.uuid4().hex}{ext}"
    path = get_settings().resume_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return rel.as_posix()


def resolve(rel_path: str) -> Path:
    """Resolve a stored relative path, refusing anything outside resume_dir."""
    base = get_settings().resume_dir.resolve()
    path = (base / rel_path).resolve()
    if base not in path.parents:
        raise ResumeError("Invalid resume path")
    return path


def delete_file(rel_path: str | None) -> None:
    if not rel_path:
        return
    try:
        resolve(rel_path).unlink(missing_ok=True)
    except (OSError, ResumeError) as exc:
        log.warning("Could not delete resume file: %s", exc)


def delete_all_files(candidate) -> None:
    for r in candidate.resumes:
        if r.kind == "upload":
            delete_file(r.file_path)


def save_upload(db, candidate, filename: str, data: bytes, source: str = "candidate_provided"):
    """Validate and store an upload, replacing any previous uploaded resume."""
    from app.models import CandidateResume
    from app.repositories.candidates import sync_summary

    ext, ctype = validate_upload(filename, data)
    for old in [r for r in candidate.resumes if r.kind == "upload"]:
        delete_file(old.file_path)
        candidate.resumes.remove(old)
    rel = store(candidate.id, ext, data)
    safe_name = Path(filename).name[:200]
    candidate.resumes.append(
        CandidateResume(kind="upload", file_path=rel, original_filename=safe_name, content_type=ctype,
                        size_bytes=len(data), source=source)  # fmt: skip
    )
    db.flush()
    sync_summary(candidate)


def add_link(db, candidate, url: str, source: str = "manual"):
    from app.models import CandidateResume
    from app.repositories.candidates import sync_summary
    from app.services.candidate_service import validate_contact

    url = validate_contact("resume_link", url)
    candidate.resumes.append(CandidateResume(kind="link", url=url, source=source))
    db.flush()
    sync_summary(candidate)


def remove(db, candidate, resume_id: int) -> None:
    from app.repositories.candidates import sync_summary

    r = next((x for x in candidate.resumes if x.id == resume_id), None)
    if r is None:
        return
    if r.kind == "upload":
        delete_file(r.file_path)
    candidate.resumes.remove(r)
    db.flush()
    sync_summary(candidate)


def best_resume(candidate) -> dict | None:
    """What the 'View resume' action opens: upload first, then a stored link, then a public link."""
    uploads = [r for r in candidate.resumes if r.kind == "upload"]
    if uploads:
        return {"kind": "upload", "resume": uploads[-1]}
    links = [r for r in candidate.resumes if r.kind == "link"]
    if links:
        return {"kind": "link", "url": links[-1].url}
    for ct in candidate.contacts:
        if ct.kind == "resume_link" and ct.is_usable:
            return {"kind": "link", "url": ct.value}
    return None
