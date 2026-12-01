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


def max_created_for(min_account_years: int | None, today: date | None = None) -> str | None:
    """Latest account creation date for a minimum account age (the `created:` qualifier), or None."""
    if not min_account_years:
        return None
    return ((today or date.today()) - timedelta(days=365 * int(min_account_years))).isoformat()


def narrowing_filters(params: dict, location_label: str | None) -> list[tuple[str, str]]:
    """The GitHub search filters in use that a person can loosen, as (key, label), tightest kinds first."""
    out: list[tuple[str, str]] = []
    name = (params.get("name") or "").strip()
    if name:
        out.append(("name", f'Name "{name}"'))
    if params.get("min_followers"):
        out.append(("min_followers", f"Min followers {int(params['min_followers'])}"))
    if params.get("min_repos"):
        out.append(("min_repos", f"Min public repos {int(params['min_repos'])}"))
    if params.get("min_account_years"):
        out.append(("min_account_years", f"Account at least {int(params['min_account_years'])} years old"))
    language = params.get("language")
    if language and language.lower() != "any":
        out.append(("language", f"Language {language}"))
    if (params.get("region") or "").strip():
        out.append(("region", f"Location {params['region'].strip()}"))
    elif location_label:
        out.append(("country", f"Location {location_label}"))
    return out


def empty_search_message(counts: list[tuple[str, int]], location_label: str | None) -> str:
    """Why a search found nobody, from how many people GitHub finds with each filter left out."""
    if not counts:
        where = f" in {location_label}" if location_label else ""
        return f"GitHub found no users{where}. Check the spelling of the city or state, or choose another location."
    best_label, best = max(counts, key=lambda c: c[1])
    if best == 0:
        names = ", ".join(label for label, _ in counts)
        return (f"No GitHub user matches these filters, even with any one of them left out ({names}). "
                "Loosen several of them and search again.")  # fmt: skip
    detail = "; ".join(f"without {label}: {n:,}" for label, n in sorted(counts, key=lambda c: -c[1]) if n)
    return f"No GitHub user matches all your filters. Loosen {best_label} first (people found {detail})."
