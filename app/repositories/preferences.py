"""Key/value application preferences stored in SQLite."""

from __future__ import annotations

import copy

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AppPreference

DEFAULTS: dict = {
    "theme": "light",
    "last_search": {
        "country": "US",
        "region": "",
        "language": "Python",
        "role": "All",
        "activity_days": 90,
        "keywords": "",
        "company": "",
        "max_results": 200,
        "min_followers": 0,
        "min_repos": 0,
        "min_account_years": 0,
        "hireable_only": False,
        "require_email": False,
        "require_any_contact": False,
        "ignore_cache": False,
    },
    "table": {"columns": None, "page_size": 50, "density": "compact", "sort": None},
    "saved_table": {"columns": None, "page_size": 50, "density": "compact", "sort": None},
    "sidebar_collapsed": False,
    "advanced_open": False,
    "auto_refresh": True,
    "export": {
        "format": "xlsx",
        "columns": None,
        "only_authorized_contacts": True,
        "only_with_resume": False,
        "folder": None,
    },
    "runtime": {"concurrency": 4, "profile_cache_days": 7, "retention_days": 0},
}

ALLOWED_KEYS = set(DEFAULTS)


def _merge(base, override):
    if isinstance(base, dict) and isinstance(override, dict):
        out = dict(base)
        for k, v in override.items():
            out[k] = _merge(base.get(k), v) if k in base else v
        return out
    return override


def get_all(db: Session) -> dict:
    stored = {p.key: p.value for p in db.scalars(select(AppPreference))}
    out = copy.deepcopy(DEFAULTS)
    for k, v in stored.items():
        if k in out:
            out[k] = _merge(out[k], v)
    return out


def get(db: Session, key: str):
    return get_all(db).get(key)


def set_many(db: Session, values: dict) -> dict:
    current = get_all(db)
    for key, val in values.items():
        if key not in ALLOWED_KEYS:
            continue
        merged = _merge(current.get(key), val) if isinstance(val, dict) else val
        row = db.get(AppPreference, key)
        if row:
            row.value = merged
        else:
            db.add(AppPreference(key=key, value=merged))
        current[key] = merged
    db.flush()
    return current
