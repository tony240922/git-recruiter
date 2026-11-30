"""Jinja2 environment shared by all page/partial routes."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from fastapi.templating import Jinja2Templates

from app.config import APP_NAME, APP_VERSION
from app.models import (
    CONTACT_KINDS,
    CONTACT_SOURCES,
    PERMISSION_STATUSES,
    RECRUITMENT_STATUSES,
    VERIFICATION_STATUSES,
    utcnow,
)
from app.services.export_format import DEFAULT_COLUMNS, EXPORT_COLUMNS
from app.services.matching import ROLES

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATE_DIR))

SOURCE_LABELS = {
    "github_profile": "GitHub profile (public)",
    "github_bio": "GitHub bio (public)",
    "github_social": "GitHub social links",
    "github_repo": "GitHub repository (public)",
    "github_readme": "GitHub profile README (public)",
    "candidate_provided": "Candidate-provided",
    "manual": "Manual entry",
    "provider": "Authorized provider",
}


def _dt(value: datetime | None, fmt: str = "%Y-%m-%d %H:%M") -> str:
    return value.strftime(fmt) if value else ""


def _ago(value: datetime | None) -> str:
    if not value:
        return "Not available"
    days = (utcnow() - value).days
    if days <= 0:
        return "today"
    if days < 31:
        return f"{days}d ago"
    if days < 365:
        return f"{days // 30}mo ago"
    return f"{days // 365}y ago"


def _duration(seconds: float | None) -> str:
    s = int(seconds or 0)
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}h {m}m" if h else (f"{m}m {s}s" if m else f"{s}s")


STATIC_DIR = Path(__file__).resolve().parent / "static"


def _asset(path: str) -> str:
    """URL of an app CSS / JS file with its modification time, so browsers never run a stale copy after an update."""
    try:
        version = int((STATIC_DIR / path).stat().st_mtime)
    except OSError:
        version = 0
    return f"/static/{path}?v={version}"


def _host(url: str | None) -> str:
    """'https://www.jane.dev/work' -> 'jane.dev' (for compact link labels)."""
    return ((urlparse(url).hostname or url) if url else "").removeprefix("www.")


templates.env.filters.update(dt=_dt, ago=_ago, duration=_duration, host=_host, tojson_attr=lambda v: json.dumps(v))
templates.env.globals.update(
    asset=_asset,
    app_name=APP_NAME,
    app_version=APP_VERSION,
    statuses=RECRUITMENT_STATUSES,
    roles=ROLES,
    contact_kinds=CONTACT_KINDS,
    contact_sources=CONTACT_SOURCES,
    source_labels=SOURCE_LABELS,
    verification_statuses=VERIFICATION_STATUSES,
    permission_statuses=PERMISSION_STATUSES,
    export_columns=EXPORT_COLUMNS,
    default_export_columns=DEFAULT_COLUMNS,
)
