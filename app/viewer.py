"""DevSource database site: a separate, read-only web page on its own port (default 8766) to browse and
search every profile DevSource has fetched. Started and stopped together with DevSource (scripts/server.py).

Read-only by design: only GET requests are accepted, so other web pages cannot change anything through it.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.config import APP_NAME, allowed_hosts, get_settings
from app.database import session_scope
from app.models import Profile, utcnow
from app.repositories import candidates as cand_repo
from app.repositories import preferences as prefs_repo
from app.repositories import profiles as repo
from app.repositories.profiles import ProfileFilter
from app.services.matching import CRITERION_LABELS
from app.services.profile_archive import write_profiles
from app.templating import templates

STATIC_DIR = Path(__file__).resolve().parent / "static"
CSP = (
    "default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval' https://cdn.jsdelivr.net https://unpkg.com; "
    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://unpkg.com; "
    "img-src 'self' data: https://avatars.githubusercontent.com; font-src 'self' data: https://cdn.jsdelivr.net; "
    "connect-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'self'; form-action 'self'"
)
MAX_DOWNLOAD_ROWS = 50_000


def _labels(p: Profile, verdict: str) -> list[str]:
    criteria = (p.qualification or {}).get("criteria") or {}
    return [CRITERION_LABELS.get(k, k) for k, v in criteria.items() if v == verdict]


def to_row(p: Profile, phone: str | None = None) -> dict:
    return {
        "id": p.id, "login": p.login, "name": p.name or p.login, "avatar_url": p.avatar_url, "html_url": p.html_url,
        "location": p.location, "company": p.company, "email": p.email, "phone": phone,
        "score": ((p.qualification or {}).get("evidence") or {}).get("score"), "linkedin_url": p.linkedin_url,
        "portfolio_url": p.portfolio_url, "languages": (p.languages or [])[:4], "skills": (p.skills or [])[:5],
        "followers": p.followers, "public_repos": p.public_repos, "recent_contributions": p.recent_contributions,
        "last_active_at": p.last_active_at.isoformat() if p.last_active_at else None,
        "outcome": p.outcome, "failed": _labels(p, "fail"), "unknown": _labels(p, "unknown"),
        "source": p.source, "via_login": p.via_login,
        "last_seen_at": p.last_seen_at.isoformat() if p.last_seen_at else None,
    }  # fmt: skip


def _repos(raw: dict, key: str) -> list[dict]:
    out = []
    for r in ((raw.get(key) or {}).get("nodes") or [])[:10]:
        if r and r.get("name"):
            out.append({"name": r["name"], "url": r.get("url"), "description": r.get("description"),
                        "language": (r.get("primaryLanguage") or {}).get("name"),
                        "stars": r.get("stargazerCount") or 0, "pushed_at": r.get("pushedAt")})  # fmt: skip
    return out


def to_detail(p: Profile, phone: str | None = None) -> dict:
    raw = p.raw or {}
    return {
        **to_row(p, phone), "bio": p.bio, "website_url": p.website_url, "twitter_username": p.twitter_username,
        "is_hireable": p.is_hireable, "region": p.region, "country_code": p.country_code,
        "languages": p.languages or [], "skills": p.skills or [],
        "criteria": [{"label": CRITERION_LABELS.get(k, k), "verdict": v}
                     for k, v in ((p.qualification or {}).get("criteria") or {}).items()],
        "pinned": _repos(raw, "pinnedItems"), "repos": _repos(raw, "topRepos"),
        "github_created_at": p.github_created_at.isoformat() if p.github_created_at else None,
        "first_seen_at": p.first_seen_at.isoformat() if p.first_seen_at else None,
    }  # fmt: skip


def create_viewer() -> FastAPI:
    viewer = FastAPI(title=f"{APP_NAME} database", docs_url=None, redoc_url=None, openapi_url=None)
    viewer.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts(get_settings().viewer_port))

    @viewer.middleware("http")
    async def read_only(request: Request, call_next):
        if request.method not in ("GET", "HEAD"):
            return JSONResponse({"detail": "The database site is read-only"}, status_code=405)
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Content-Security-Policy", CSP)
        if not request.url.path.startswith("/static/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    viewer.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @viewer.get("/", response_class=HTMLResponse)
    def index(request: Request):
        s = get_settings()
        with session_scope() as db:
            prefs = prefs_repo.get_all(db)
        ctx = {"request": request, "prefs": prefs, "limit": s.profile_archive_limit, "app_url": s.app_url}
        return templates.TemplateResponse(request, "viewer/index.html", ctx)

    @viewer.get("/api/stats")
    def stats():
        with session_scope() as db:
            return {**repo.stats(db), "limit": get_settings().profile_archive_limit}

    @viewer.get("/api/profiles")
    def profiles(request: Request):
        qp = request.query_params
        try:
            page, size = int(qp.get("page", 1)), int(qp.get("size", 50))
        except ValueError:
            page, size = 1, 50
        with session_scope() as db:
            rows, total = repo.search(db, ProfileFilter.from_mapping(qp), page, size, qp.get("sort"),
                                      qp.get("dir") == "desc")  # fmt: skip
            phones = cand_repo.contactable_phones(db, [p.github_id for p in rows])  # phones you recorded
            data = [to_row(p, phones.get(p.github_id)) for p in rows]
        return {"last_page": max(1, -(-total // max(1, min(size, 500)))), "last_row": total, "data": data}

    @viewer.get("/api/profiles/{profile_id}")
    def profile(profile_id: int):
        with session_scope() as db:
            p = repo.get(db, profile_id)
            if p is None:
                raise HTTPException(404, "Profile not found (it may have been archived)")
            return to_detail(p, cand_repo.contactable_phones(db, [p.github_id]).get(p.github_id))

    @viewer.get("/download.xlsx")
    def download(request: Request):
        """The current search as an Excel file (a temporary file, deleted after it is sent)."""
        tmp_dir = get_settings().data_dir / "tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(suffix=".xlsx", dir=tmp_dir)
        path = Path(name)
        with open(fd, "wb"):
            pass
        with session_scope() as db:
            write_profiles(db, path, ProfileFilter.from_mapping(request.query_params), MAX_DOWNLOAD_ROWS)
        return FileResponse(
            path, filename=f"devsource-profiles-{utcnow():%Y%m%d-%H%M}.xlsx",
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            background=BackgroundTask(path.unlink, missing_ok=True),
        )  # fmt: skip

    return viewer
