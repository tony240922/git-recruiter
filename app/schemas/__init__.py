"""Request bodies for the JSON API."""

from __future__ import annotations

from pydantic import BaseModel, Field


class SearchStart(BaseModel):
    country: str = "US"
    region: str = ""
    language: str = "Python"
    role: str = "All"
    activity_days: int = 90
    keywords: str = ""
    company: str = ""
    name: str = ""  # a person's name to look for (matched against GitHub's full-name field)
    max_results: int = 200
    min_followers: int = 0
    min_repos: int = 0
    min_account_years: int = 0
    hireable_only: bool = False
    require_email: bool = False
    require_any_contact: bool = False
    ignore_cache: bool = False
    review_unknown: bool = True  # keep profiles with missing information for manual review
    new_only: bool = False  # skip people who are already candidates
    request_budget: int = 1000
    # direct | network | hybrid
    mode: str = "direct"
    seeds: list[str] | str = Field(default_factory=list)  # GitHub usernames (network / hybrid)
    max_depth: int = 2
    neighbors_limit: int = 100  # followers and following fetched per explored profile (each)
    auto_seeds: int = 5  # hybrid: first qualified direct results used as extra seeds


class ReviewDecision(BaseModel):
    decision: str  # qualified | rejected | clear


class CandidatePatch(BaseModel):
    status: str | None = None
    notes: str | None = None
    tags: list[str] | None = None
    is_saved: bool | None = None


class BulkAction(BaseModel):
    ids: list[int] = Field(default_factory=list)
    filter: dict | None = None  # "select all filtered" sends the table filter instead of ids
    action: str  # save | unsave | status | add_to_list | remove_from_list | delete
    status: str | None = None
    list_id: int | None = None
    list_name: str | None = None


class ListCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=300)


class PresetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    params: dict


class ExportRequest(BaseModel):
    format: str = "xlsx"
    scope: str = "filtered"  # selected | filtered | list
    ids: list[int] = Field(default_factory=list)
    filter: dict = Field(default_factory=dict)
    list_id: int | None = None
    columns: list[str] | None = None
    only_authorized_contacts: bool = False
    only_with_resume: bool = False


class TokenUpdate(BaseModel):
    token: str = Field(default="", max_length=255)


class RuntimeSettings(BaseModel):
    concurrency: int = Field(default=4, ge=1, le=8)
    profile_cache_days: int = Field(default=7, ge=0, le=90)
    retention_days: int = Field(default=0, ge=0, le=3650)
    export_folder: str | None = None
