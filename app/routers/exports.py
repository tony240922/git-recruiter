"""Export API: create CSV/XLSX, history, download, open folder."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.repositories import exports as export_repo
from app.repositories import preferences as prefs_repo
from app.repositories.candidates import CandidateFilter
from app.schemas import ExportRequest
from app.services.export_format import DEFAULT_COLUMNS, EXPORT_COLUMNS
from app.services.export_service import ExportError, export_folder, run_export

router = APIRouter(prefix="/api/exports", tags=["exports"])


@router.get("/columns")
def columns():
    return {"columns": EXPORT_COLUMNS, "default": DEFAULT_COLUMNS}


@router.post("")
def create(body: ExportRequest, db: Session = Depends(get_db)):
    if body.scope == "selected":
        if not body.ids:
            raise HTTPException(422, "No candidates selected")
        f = CandidateFilter(ids=body.ids)
        scope = f"selected-{len(body.ids)}"
    elif body.scope == "list":
        if not body.list_id:
            raise HTTPException(422, "Choose a list")
        f = CandidateFilter(list_id=body.list_id)
        scope = f"list-{body.list_id}"
    else:
        f = CandidateFilter.from_mapping(body.filter)
        scope = "filtered"
    try:
        result = run_export(
            db,
            fmt=body.format,
            scope=scope,
            candidate_filter=f,
            columns=body.columns,
            only_authorized_contacts=body.only_authorized_contacts,
            only_with_resume=body.only_with_resume,
        )
    except ExportError as exc:
        raise HTTPException(422, str(exc)) from exc
    prefs_repo.set_many(db, {"export": {
        "format": body.format, "columns": body.columns,
        "only_authorized_contacts": body.only_authorized_contacts, "only_with_resume": body.only_with_resume,
    }})  # fmt: skip
    db.commit()
    return result


@router.get("")
def history(db: Session = Depends(get_db)):
    return [
        {"id": e.id, "created_at": e.created_at.isoformat(), "format": e.format, "scope": e.scope,
         "row_count": e.row_count, "file_name": e.file_name, "exists": Path(e.file_path).exists()}
        for e in export_repo.list_all(db)
    ]  # fmt: skip


@router.get("/{export_id}/download")
def download(export_id: int, db: Session = Depends(get_db)):
    e = export_repo.get(db, export_id)
    if e is None or not Path(e.file_path).exists():
        raise HTTPException(404, "Export file not found")
    return FileResponse(e.file_path, filename=e.file_name)


def _open_in_file_manager(path: Path) -> None:
    if sys.platform.startswith("win"):
        os.startfile(str(path))  # type: ignore[attr-defined]  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


@router.post("/open-folder")
def open_folder(db: Session = Depends(get_db)):
    folder = export_folder(db)
    try:
        _open_in_file_manager(folder)
    except OSError as exc:
        raise HTTPException(500, f"Could not open folder: {exc}") from exc
    return {"ok": True, "folder": str(folder)}
