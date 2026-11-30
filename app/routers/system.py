"""Health, preferences, settings, GitHub connectivity, data management, shutdown."""

from __future__ import annotations

import hmac
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.config import APP_VERSION, get_settings, reload_settings, write_env_value
from app.database import get_db
from app.integrations.github.client import GitHubAuthError, GitHubClient, GitHubError
from app.models import Candidate, ProfileCache, SearchJob
from app.repositories import preferences as prefs_repo
from app.schemas import RuntimeSettings, TokenUpdate
from app.services import backup_service, resume_service
from app.services.retention_service import apply_retention
from app.services.search_service import manager

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/health")
def health():
    return {"ok": True, "app": "DevSource", "version": APP_VERSION}


@router.get("/preferences")
def get_prefs(db: Session = Depends(get_db)):
    return prefs_repo.get_all(db)


@router.put("/preferences")
def put_prefs(values: dict, db: Session = Depends(get_db)):
    out = prefs_repo.set_many(db, values)
    db.commit()
    return out


@router.put("/settings/token")
def set_token(body: TokenUpdate):
    token = body.token.strip()
    if token and (len(token) < 20 or any(ch.isspace() for ch in token)):
        raise HTTPException(422, "That does not look like a GitHub token")
    write_env_value("GITHUB_TOKEN", token)
    s = reload_settings()
    return {"configured": s.has_token}  # never echo the token


@router.put("/settings/runtime")
def set_runtime(body: RuntimeSettings, db: Session = Depends(get_db)):
    values: dict = {"runtime": body.model_dump(exclude={"export_folder"})}
    if body.export_folder is not None:
        folder = body.export_folder.strip()
        if folder:
            p = Path(folder).expanduser()
            try:
                p.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise HTTPException(422, f"Cannot use that folder: {exc}") from exc
            values["export"] = {"folder": str(p)}
        else:
            values["export"] = {"folder": None}
    out = prefs_repo.set_many(db, values)
    db.commit()
    return out


def _token() -> str | None:
    s = get_settings()
    return s.github_token.get_secret_value() if s.has_token else None


@router.get("/github/check")
async def github_check():
    token = _token()
    try:
        async with GitHubClient(token, max_retries=1) as gh:
            login = (await gh.viewer()).get("login") if token else None  # GraphQL needs a token
            rate = await gh.rate_limit()
            manager.last_rate = rate
        return {"ok": True, "login": login, "authenticated": bool(token), "rate": rate}
    except GitHubAuthError:
        return {"ok": False, "token_rejected": True,
                "message": "GitHub rejected the saved token (deleted or expired). Searches still work without it "
                           "(about 30 profiles per hour): paste a new token, or remove this one."}  # fmt: skip
    except GitHubError as exc:
        return {"ok": False, "message": f"Could not reach GitHub: {exc}"}


@router.get("/github/rate-limit")
async def rate_limit():
    if manager.active:
        return manager.last_rate
    for token in dict.fromkeys([_token(), None]):  # the saved token, then (if rejected) the public limits
        try:
            async with GitHubClient(token, max_retries=1) as gh:
                manager.last_rate = await gh.rate_limit()  # /rate_limit does not count against limits
            break
        except GitHubAuthError:
            continue
        except GitHubError:
            break
    return manager.last_rate


@router.post("/data/retention")
def run_retention():
    return apply_retention()


@router.post("/data/delete-all")
def delete_all(request: Request, confirm: str = "", db: Session = Depends(get_db)):
    if confirm != "DELETE":
        raise HTTPException(422, "Type DELETE to confirm")
    if manager.active:
        raise HTTPException(409, "Cancel the running search first")
    try:
        backup_service.create_backup("beforedelete")  # "Delete all" can be undone from this copy
    except Exception as exc:
        raise HTTPException(500, f"Nothing was deleted: the backup before deleting failed ({exc})") from exc
    for c in db.query(Candidate).all():
        resume_service.delete_all_files(c)
    db.execute(delete(Candidate))
    db.execute(delete(SearchJob))
    db.execute(delete(ProfileCache))
    db.commit()
    return {"ok": True}


@router.get("/backups")
def backups():
    return {"backups": backup_service.list_backups(), "folder": str(backup_service.backup_dir()),
            "keep": backup_service.KEEP}  # fmt: skip


@router.post("/backups")
def backup_now():
    try:
        path = backup_service.create_backup("manual")
    except Exception as exc:
        raise HTTPException(500, f"Backup failed: {exc}") from exc
    return {"ok": True, "name": path.name}


@router.get("/backups/{name}")
def download_backup(name: str):
    path = backup_service.resolve(name)
    if path is None:
        raise HTTPException(404, "Backup not found")
    return FileResponse(path, media_type="application/octet-stream", filename=name)


@router.post("/system/shutdown")
async def shutdown(request: Request):
    key = getattr(request.app.state, "shutdown_key", None)
    given = request.headers.get("x-shutdown-key", "")
    if not key or not hmac.compare_digest(key, given):
        raise HTTPException(403, "Forbidden")
    server = getattr(request.app.state, "server", None)
    await manager.shutdown()
    if server is not None:
        server.should_exit = True
    return {"ok": True}
