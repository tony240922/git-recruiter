# IMPLEMENTATION_PLAN.md — phases and acceptance criteria

Status legend: ✅ implemented · 🔎 implemented, needs verification on the target Windows PC · ⏳ not started

> All phases were implemented in one pass at the product owner's request (2026-11-25).
> The build sandbox had no network, so FastAPI/SQLAlchemy/HTTPX could not be installed there:
> pure-logic tests ran and passed; API, database and search-job tests were written but must be run on Windows
> after `setup.bat`. See PROGRESS.md.

## Phase 1 — Foundation 🔎
- Project structure, `requirements.txt`, `pyproject.toml` (ruff, pytest) ✅
- Config from `.env`, token as SecretStr, loopback-only binding ✅
- SQLite (WAL, FK on) + Alembic `0001_initial` ✅ (runs automatically on startup and in setup)
- GitHub auth + connectivity check (`/api/github/check`: viewer + rate limits) ✅
- Windows scripts: `setup.bat`, `start.bat`, `stop.bat`, single-instance guard ✅
- Structured JSON logs with token redaction ✅

**Acceptance**: `setup.bat` completes on a clean PC; `start.bat` opens the app; Settings → Test connection shows your login and limits; a second `start.bat` doesn't start a second server; `stop.bat` stops it.

## Phase 2 — GitHub search engine 🔎
- REST user search with location × language query, sharding by location terms, date-split when >1,000 ✅
- GraphQL batched profile retrieval (20/request), controlled concurrency (1–8) ✅
- Location normalization (US states/cities, India states/cities) ✅ tested
- Recent-activity verification via `contributionsCollection(from:)` + last push ✅ tested
- Rate limits: header tracking per bucket, wait-until-reset, Retry-After, exponential backoff + jitter ✅
- Profile cache with TTL; ignore-cache option ✅
- Pause / resume / cancel; per-page checkpoint; startup marks interrupted jobs; resume from checkpoint ✅

**Acceptance**: a default search (US, Python, 3 months, 200) completes without manual intervention; rate-limit waits show in the status bar; stopping mid-search and resuming continues; re-running the same search reports cache hits and uses far fewer API calls.

## Phase 3 — Candidate management 🔎
- UPSERT by GitHub id; GitHub-sourced contacts refreshed without touching manual ones ✅
- Contacts with source / verification / permission; primary selection; validation ✅
- Resumes: PDF/DOCX upload (magic bytes, size cap, random names), links, preview ✅
- Statuses (10), notes, tags, contact history, do-not-contact + opt-out ✅
- Lists, saved flag, duplicates (shared email/LinkedIn), deletion (incl. files), retention ✅

**Acceptance**: no duplicate candidates after repeated searches; manual phone survives a GitHub refresh; opt-out removes the person from contact exports.

## Phase 4 — Interface 🔎
See UI_DESIGN.md §8 (12 criteria). Finder, Saved, History, Exports, Settings; drawer; stats; Tabulator with persisted layout; SSE; light/dark.

## Phase 5 — Export & QA 🔎
- CSV + XLSX, choose columns, selected / filtered / list scope, authorized-only rows, resumes-only rows ✅
- Formula-injection protection ✅ tested
- Export history, download, open folder, remembered preferences ✅
- Tests: location, query builder, parsing/contact policy, matching, export format (✅ passing);
  GitHub client (mocked), search job end-to-end (mocked), API/partials (temp DB) — ✅ passing on Windows (2026-11-25)
- Security review: CSRF header, TrustedHost, CSP, token never echoed, path traversal, upload validation ✅

## Phase 6 — Hybrid graph-based discovery ✅ (2026-11-25)
- Search modes: **direct** (existing user search), **network** (seed usernames → BFS over public followers / following via REST
  `/users/{login}/followers|following`), **hybrid** (direct to 50 % of the target → networks of the first N qualified results + seeds →
  direct again) ✅
- Limits: exploration depth 1–3, connections per profile 10–500 (each list, paginated 100/page), API request budget, max qualified ✅
- Only seeds and developers who qualified themselves are expanded; per-job seen-set by GitHub id prevents cycles and duplicate
  processing; duplicates counted ✅
- Qualification per criterion **pass / fail / unknown**; unknown-only → "Needs review" candidate (option); experience always unknown;
  manual review (confirm / reject / undo) never overwritten by later searches ✅
- Provenance per result (direct / seed / network, depth, via @login, follower / following); traversal state deleted on finish ✅
- Live progress: qualified, review, rejected, duplicates, discovered, API calls / budget, depth, seeds, frontier ✅
- Tests: 9 network/hybrid job tests (BFS order, depth, cycles, pagination, budget, unknown seeds, resume), qualification + location
  verdict tests, client and API tests ✅. Live run verified (see PROGRESS.md).

**Acceptance**: a network search from one seed finds and qualifies the seed's connections without exploring rejected or
review-only profiles; stopping the app mid-search and resuming completes with the same results and no repeated expansions;
History shows mode, seeds and counters; the drawer explains every qualification and how the person was found.

## Verification checklist for the first Windows run
1. `setup.bat` → note any errors.
2. `.venv\Scripts\python -m pytest -q` → expect all tests to pass (report failures to fix).
3. `.venv\Scripts\ruff check .`
4. `start.bat`, add token, Test connection.
5. Run a small search (max 20) → watch progress → open drawer → copy email → export selected.
6. `stop.bat` during a search → `start.bat` → History → Resume.
7. Restart and confirm theme, columns, page size, density, last search persisted.

## Next candidates for work (not started) ⏳
- Authorized data-provider integration module (needs your provider choice + API key).
- Optional desktop shortcut creation in setup.bat.
- Keyboard shortcuts help overlay.
