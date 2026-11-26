"""Search job control + live progress (Server-Sent Events)."""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import JOB_ACTIVE
from app.repositories import jobs as job_repo
from app.repositories import lists as lists_repo
from app.schemas import PresetCreate, SearchStart
from app.services.search_service import SearchConflict, SearchParamsError, manager, normalize_params

router = APIRouter(prefix="/api/search", tags=["search"])


@router.post("/start")
async def start(body: SearchStart):
    try:
        job_id = await manager.start(body.model_dump())
    except SearchConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except SearchParamsError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"job_id": job_id}


@router.post("/{job_id}/pause")
def pause(job_id: int):
    manager.pause(job_id)
    return manager.snapshot()


@router.post("/{job_id}/resume")
async def resume(job_id: int):
    try:
        await manager.resume(job_id)
    except SearchConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    return manager.snapshot()


@router.post("/{job_id}/cancel")
def cancel(job_id: int, db: Session = Depends(get_db)):
    if manager.active and manager.progress.job_id == job_id:
        manager.cancel(job_id)
    else:
        job = job_repo.get(db, job_id)
        if job and job.status in JOB_ACTIVE | {"interrupted"}:
            job.status = "cancelled"
            job.message = "Cancelled"
            db.commit()
    return manager.snapshot()


@router.delete("/{job_id}")
def delete_job(job_id: int, db: Session = Depends(get_db)):
    if manager.active and manager.progress.job_id == job_id:
        raise HTTPException(409, "Cancel the running search first")
    job = job_repo.get(db, job_id)
    if job:
        job_repo.delete_job(db, job)
        db.commit()
    return {"ok": True}


@router.get("/status")
def status():
    return manager.snapshot()


def _server_stopping(request: Request) -> bool:
    """True once uvicorn is shutting down (stop.bat, Ctrl+C). scripts/server.py puts the server on app.state."""
    server = getattr(request.app.state, "server", None)
    return bool(server is not None and server.should_exit)


@router.get("/events")
async def events(request: Request):
    """Streams the current job snapshot once a second (also feeds the status bar when idle).

    The stream ends by itself when the server shuts down: uvicorn waits for open responses to
    finish, and an open browser tab would otherwise keep this one (and the server) alive forever.
    """

    async def gen():
        last = None
        idle_ticks = 0
        yield "retry: 3000\n\n"
        while True:
            if _server_stopping(request) or await request.is_disconnected():
                break
            snap = json.dumps(manager.snapshot(), default=str)
            if snap != last:
                yield f"data: {snap}\n\n"
                last = snap
                idle_ticks = 0
            else:
                idle_ticks += 1
                if idle_ticks >= 15:
                    yield ": keep-alive\n\n"
                    idle_ticks = 0
            await asyncio.sleep(1.0)

    return StreamingResponse(
        gen(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
    )


# ----------------------------------------------------------------- presets
@router.get("/presets")
def presets(db: Session = Depends(get_db)):
    return [{"id": p.id, "name": p.name, "params": p.params} for p in lists_repo.all_presets(db)]


@router.post("/presets")
def save_preset(body: PresetCreate, db: Session = Depends(get_db)):
    try:
        params = normalize_params(body.params)
    except SearchParamsError as exc:
        raise HTTPException(422, str(exc)) from exc
    p = lists_repo.save_preset(db, body.name, params)
    db.commit()
    return {"id": p.id, "name": p.name, "params": p.params}


@router.delete("/presets/{preset_id}")
def delete_preset(preset_id: int, db: Session = Depends(get_db)):
    lists_repo.delete_preset(db, preset_id)
    db.commit()
    return {"ok": True}
