"""Excel export of the fetched-profiles store, and the automatic archive when it grows past the limit.

When the store holds more than Settings.profile_archive_limit profiles, every profile is written to an
.xlsx file in the export folder (listed on the Exports page), then the store is cleared. Candidates,
their notes, statuses, resumes and lists are separate and are never touched.
"""

from __future__ import annotations

import logging
from pathlib import Path

from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import session_scope
from app.models import Profile, utcnow
from app.repositories import exports as export_repo
from app.repositories import profiles as repo
from app.repositories.profiles import ProfileFilter
from app.services.export_format import write_xlsx
from app.services.export_service import export_folder
from app.services.matching import CRITERION_LABELS

log = logging.getLogger("devsource.archive")

PROFILE_COLUMNS: dict[str, str] = {
    "login": "GitHub username",
    "name": "Name",
    "outcome": "Qualification",
    "not_met": "Does not meet",
    "unknown": "Unknown",
    "location": "Location",
    "country_code": "Country",
    "company": "Company",
    "email": "Public email",
    "linkedin_url": "LinkedIn",
    "portfolio_url": "Portfolio",
    "website_url": "Website",
    "twitter_username": "X / Twitter",
    "is_hireable": "Available for hire",
    "languages": "Languages",
    "skills": "Skills",
    "followers": "Followers",
    "public_repos": "Public repos",
    "recent_contributions": "Recent contributions",
    "last_active_at": "Last active",
    "html_url": "GitHub",
    "source": "Found by",
    "via_login": "Found via",
    "first_seen_at": "First seen",
    "last_seen_at": "Last seen",
}


def profile_row(p: Profile) -> dict:
    criteria = (p.qualification or {}).get("criteria") or {}
    label = {"direct": "search", "seed": "seed", "network": "network"}

    def names(verdict: str) -> list[str]:
        return [CRITERION_LABELS.get(k, k) for k, v in criteria.items() if v == verdict]

    return {
        **{k: getattr(p, k) for k in PROFILE_COLUMNS if hasattr(p, k)},
        "not_met": names("fail"),
        "unknown": names("unknown"),
        "languages": p.languages or [],
        "skills": p.skills or [],
        "source": label.get(p.source or "", p.source),
        "via_login": f"@{p.via_login}" if p.via_login else None,
        "last_active_at": p.last_active_at.strftime("%Y-%m-%d") if p.last_active_at else None,
        "first_seen_at": p.first_seen_at.strftime("%Y-%m-%d %H:%M") if p.first_seen_at else None,
        "last_seen_at": p.last_seen_at.strftime("%Y-%m-%d %H:%M") if p.last_seen_at else None,
    }


def write_profiles(db: Session, path: Path, f: ProfileFilter | None = None, limit: int = 100_000) -> int:
    rows = [profile_row(p) for p in repo.matching(db, f or ProfileFilter(), limit)]
    write_xlsx(path, rows, list(PROFILE_COLUMNS), headers=PROFILE_COLUMNS, title="Profiles")
    return len(rows)


def archive_if_over_limit() -> dict | None:
    """Save every fetched profile to Excel and clear the store, once it holds more than the limit."""
    limit = get_settings().profile_archive_limit
    with session_scope() as db:
        total = repo.count(db)
        if total <= limit:
            return None
        path = export_folder(db) / f"devsource-profiles-{utcnow():%Y%m%d-%H%M%S}.xlsx"
        rows = write_profiles(db, path)  # the file is written before anything is deleted
        export_repo.add(db, format="xlsx", scope=f"Profile archive ({rows} profiles)", row_count=rows,
                        columns=list(PROFILE_COLUMNS), file_path=str(path), file_name=path.name)  # fmt: skip
        repo.clear(db)
    log.info("Profile store passed %s: %s profiles saved to %s and cleared", limit, rows, path)
    return {"rows": rows, "file": str(path)}
