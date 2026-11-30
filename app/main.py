"""DevSource FastAPI application."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.config import APP_NAME, APP_VERSION, BASE_DIR, allowed_hosts, get_settings, public_url
from app.logging_setup import configure_logging

log = logging.getLogger("devsource")

STATIC_DIR = Path(__file__).resolve().parent / "static"
MUTATING = {"POST", "PUT", "PATCH", "DELETE"}

CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline' 'unsafe-eval' https://cdn.jsdelivr.net https://unpkg.com; "
    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://unpkg.com; "
    "img-src 'self' data: https://avatars.githubusercontent.com; "
    "font-src 'self' data: https://cdn.jsdelivr.net; "
    "connect-src 'self'; frame-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'"
)


def alembic_config():
    from alembic.config import Config

    cfg = Config(str(BASE_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BASE_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", get_settings().database_url)
    return cfg


def run_migrations() -> None:
    from alembic import command

    cfg = alembic_config()
    backup_before_upgrade(cfg)
    command.upgrade(cfg, "head")


def backup_before_upgrade(cfg) -> None:
    """Copy the database before a schema upgrade changes it (never on a brand-new database)."""
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory
    from sqlalchemy import create_engine

    from app.services.backup_service import create_backup

    if not get_settings().database_path.exists():
        return
    engine = create_engine(get_settings().database_url)
    try:
        with engine.connect() as conn:
            current = MigrationContext.configure(conn).get_current_revision()
    finally:
        engine.dispose()
    if current and current != ScriptDirectory.from_config(cfg).get_current_head():
        try:
            create_backup("upgrade")
        except Exception:  # a failed backup is logged; it must not stop the app from starting
            log.exception("Backup before the database upgrade failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    settings.ensure_dirs()
    configure_logging()
    run_migrations()

    from app.database import session_scope
    from app.repositories import jobs as job_repo
    from app.services.backup_service import auto_backup
    from app.services.retention_service import apply_retention

    with session_scope() as db:
        n = job_repo.mark_interrupted(db)
    if n:
        log.info("Marked %s unfinished search job(s) as interrupted", n)
    try:
        auto_backup()  # before retention, which may delete old candidates
    except Exception:
        log.exception("Automatic backup failed")
    try:
        apply_retention()
    except Exception:  # retention must never block startup
        log.exception("Retention failed")
    log.info("%s %s started on http://%s:%s", APP_NAME, APP_VERSION, settings.host, settings.port)
    yield
    from app.services.search_service import manager

    await manager.shutdown()
    log.info("%s stopped", APP_NAME)


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title=APP_NAME, version=APP_VERSION, lifespan=lifespan, docs_url=None, redoc_url=None)

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts(settings.port))

    allowed_origins = {
        f"http://127.0.0.1:{settings.port}",
        f"http://localhost:{settings.port}",
        "http://testserver",
        public_url(settings.port),  # the forwarded https address inside GitHub Codespaces
    }

    @app.middleware("http")
    async def security(request: Request, call_next):
        # CSRF protection for a localhost app: mutating requests must carry our custom header
        # (cross-site pages cannot set it without a CORS preflight, which we never allow)
        if request.method in MUTATING:
            origin = request.headers.get("origin")
            if request.headers.get("x-devsource") != "1" or (origin and origin not in allowed_origins):
                return JSONResponse({"detail": "Request blocked (missing DevSource header)"}, status_code=403)
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Content-Security-Policy", CSP)
        if request.url.path.startswith("/api/") or request.url.path.startswith("/partials/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        log.exception("Unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse({"detail": "Internal error - see data/logs/devsource.log"}, status_code=500)

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    from app.routers import candidates, exports, lists, pages, partials, search, system

    for r in (pages, partials, search, candidates, lists, exports, system):
        app.include_router(r.router)
    return app


app = create_app()
