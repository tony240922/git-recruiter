# CLAUDE.md — DevSource engineering instructions

Read this file, `PROJECT_MASTER.md`, `IMPLEMENTATION_PLAN.md`, `UI_DESIGN.md` and `PROGRESS.md` at the start of every session.
Update `PROGRESS.md` after every completed phase or significant change.

## Product
DevSource (temporary name) is a **single-user, local** developer sourcing tool for Windows. It discovers
developers through the official GitHub APIs and manages *authorized* professional contact information,
resumes and recruitment status. It is not an ATS and does no automated outreach.

## Stack (do not add infrastructure)
Python 3.12 · FastAPI · Uvicorn · HTTPX · Pydantic v2 · SQLAlchemy 2.x · Alembic · SQLite (WAL) ·
Jinja2 · Bootstrap 5 · HTMX · Alpine.js · Tabulator 6 · Lucide · OpenPyXL · Pytest · Ruff · python-dotenv.
No Redis, Celery, React, Node build steps, Docker or cloud services. Background work = one asyncio task in the server process.

## Layout
```
app/
  main.py            app factory, middleware (CSRF header, CSP, trusted hosts), lifespan (migrations, recovery, retention)
  config.py          settings from .env (token = SecretStr, loopback-only host)
  database.py        engine/session; SQLite pragmas
  models/            ORM models (single module)
  schemas/           Pydantic request bodies
  repositories/      all SQL: candidates, jobs, lists+presets, preferences, exports
  services/          business logic: search_service (job manager), candidate_service, resume_service,
                     export_service/export_format, matching, location, retention_service
  integrations/github/ client.py (REST+GraphQL, rate limits, backoff), queries.py, parsing.py, search_query.py
  routers/           pages (HTML shells), partials (HTMX drawer), JSON APIs: search, candidates, lists, exports, system
  templates/         base.html, pages/*, partials/*
  static/            css/app.css, js/*.js, vendor/ (downloaded by setup.bat, git-ignored)
migrations/          Alembic (0001_initial)
scripts/             server.py, manage.py (start/stop/status), fetch_assets.py, init_db.py
tests/               pure-logic tests + API / search-job tests with mocked GitHub
data/                SQLite DB, resumes, exports, logs (git-ignored, contains personal data)
```

## Rules
- Inspect files before modifying; reuse existing components; never overwrite unrelated code.
- Type hints everywhere. Keep modules small; pure logic (parsing, matching, location, query building, export format) stays free of I/O so it is unit-testable.
- SQL lives in `repositories/`. Routers stay thin and call services/repositories.
- Never hardcode or log secrets. The token is only in `.env`; `logging_setup.redact()` scrubs token patterns.
- Never commit `.env`, `data/`, or candidate records.
- Validate all external input (Pydantic bodies, `normalize_params`, contact validators, upload magic-byte checks).
- Mutating requests must carry `X-DevSource: 1` (set automatically by `ds.api()` and HTMX config). Do not remove this check.
- Bind to 127.0.0.1 only (`Settings._loopback_only`).
- Mock GitHub in tests (`httpx.MockTransport`); tests use a temp data dir and temp env file (see `tests/conftest.py`).
- Do not fabricate test results; do not claim completion until verified.
- Windows-compatible paths/commands. `.bat` files use CRLF.

## Data & contact policy (non-negotiable)
- Email: only the GitHub profile's public email field or an address the user wrote in their public bio. Never commit-history emails, never guessed patterns.
- Phone: never extracted automatically. Only candidate-provided or manually entered from an authorized source.
- Resume: uploads (PDF/DOCX, ≤10 MB, magic-byte validated, random filenames) or public links clearly labelled resume/CV.
- Missing data stays NULL and is shown as "Not available". Never fabricate.
- Every contact stores source, verification status and permission status. Revoked/invalid contacts and do-not-contact candidates are excluded from copy and export.
- Respect GitHub rate limits; never bypass restrictions.

## Commands (Windows, from project folder)
```
setup.bat                                  first-time install
start.bat / stop.bat                       run / stop (single instance)
.venv\Scripts\python -m pytest             tests
.venv\Scripts\ruff check .                 lint
.venv\Scripts\alembic revision -m "msg"    new migration (write it by hand; render_as_batch is on)
```
