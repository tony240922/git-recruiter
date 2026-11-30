"""Build GitHub REST user-search queries (pure, no I/O).

GitHub caps every search query at 1,000 results, so a broad search is split into
"shards": one query per location term, further split by account creation date
when a shard reports more than 1,000 matches.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, timedelta

SEARCH_RESULT_CAP = 1000
EARLIEST_ACCOUNT = date(2008, 1, 1)


@dataclass(frozen=True)
class Shard:
    location: str
    created_from: str | None = None  # ISO date, inclusive
    created_to: str | None = None  # ISO date, inclusive

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> Shard:
        return cls(d.get("location", ""), d.get("created_from"), d.get("created_to"))


def _quote(value: str) -> str:
    value = value.replace('"', "").strip()
    return f'"{value}"' if " " in value else value


def build_user_query(
    shard: Shard,
    language: str | None,
    min_followers: int | None = None,
    min_repos: int | None = None,
    max_created: str | None = None,
    name: str | None = None,
) -> str:
    parts = ["type:user"]
    if name and name.strip():
        # a person's name (or part of it), matched against the profile's full name by GitHub
        parts.append(f"{_quote(name)} in:name")
    if shard.location:
        parts.append(f"location:{_quote(shard.location)}")
    if language and language.lower() != "any":
        parts.append(f"language:{_quote(language)}")
    if min_followers:
        parts.append(f"followers:>={int(min_followers)}")
    if min_repos:
        parts.append(f"repos:>={int(min_repos)}")
    lo, hi = shard.created_from, shard.created_to
    if max_created and (hi is None or max_created < hi):
        hi = max_created
    if lo and hi:
        parts.append(f"created:{lo}..{hi}")
    elif hi:
        parts.append(f"created:<={hi}")
    elif lo:
        parts.append(f"created:>={lo}")
    return " ".join(parts)


def split_shard(shard: Shard, today: date | None = None) -> list[Shard]:
    """Split a shard in two by creation date range."""
    today = today or date.today()
    lo = date.fromisoformat(shard.created_from) if shard.created_from else EARLIEST_ACCOUNT
    hi = date.fromisoformat(shard.created_to) if shard.created_to else today
    if (hi - lo).days < 2:
        return [shard]  # cannot split further; accept the 1,000 cap
    mid = lo + (hi - lo) / 2
    return [
        Shard(shard.location, lo.isoformat(), mid.isoformat()),
        Shard(shard.location, (mid + timedelta(days=1)).isoformat(), hi.isoformat()),
    ]


def initial_shards(location_terms: list[str]) -> list[Shard]:
    seen: set[str] = set()
    shards = []
    for term in location_terms:
        key = term.lower()
        if key in seen:
            continue
        seen.add(key)
        shards.append(Shard(term))
    return shards
