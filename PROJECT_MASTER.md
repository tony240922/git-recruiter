# PROJECT_MASTER.md — DevSource requirements & approved architecture

## 1. Business objective
Personal tool for a startup recruiter to discover software engineers on GitHub and manage their
professional contact information and resumes, on one Windows PC.

Priorities shown throughout the UI:
1. **Contact** — full name, professional email, candidate-provided phone, resume
2. **Professional** — GitHub, LinkedIn, website, location, company, bio
3. **Technical** — languages, skills (repo topics), public repositories, recent contribution activity

Defaults: United States (India secondary), Python, all roles, all experience levels, active in the last 3 months.

Design philosophy: fast discovery, minimal clicks, high information density, desktop monitor, simple install, reliable local operation.

## 2. Architecture
```
Browser (Jinja2 pages + HTMX partials + Alpine + Tabulator)
   │  JSON API / HTML partials / SSE  (127.0.0.1 only, X-DevSource CSRF header)
FastAPI routers ── pages · partials · search · candidates · lists · exports · system
   │
Services ── search_service (job manager, asyncio task) · candidate_service · resume_service
            export_service · matching · location · retention_service
   │
Repositories ── candidates · jobs · lists/presets · preferences · exports      Integrations ── GitHubClient (REST + GraphQL)
   │                                                                                            parsing · search_query · queries
SQLite (WAL) + data/resumes + data/exports + data/logs
```

### Key decisions
| Decision | Why | Trade-off |
|---|---|---|
| One asyncio background task for searches (no Celery/Redis) | Single user, single process, zero infrastructure | One search at a time; job stops with the server (but resumes from checkpoint) |
| REST `/search/users` for discovery, GraphQL `nodes(ids:)` for profiles | Search is the only way to filter by location/language; GraphQL fetches ~20 full profiles (contacts, social accounts, repos, contributions) per request | Search API: 30 req/min and 1,000 results per query → queries are sharded by location term and split by account-creation date |
| Post-fetch qualification (location, language, activity, role, keywords, company, thresholds) with a **pass / fail / unknown** verdict per criterion | GitHub search cannot filter on most of these, and network-found profiles are not filtered at all. Nothing is assumed from a developer's connections | Any fail → rejected (not stored). Only unknowns (e.g. no location set) → **Needs review** candidate, confirmed or rejected by hand. Experience is always "unknown" (no GitHub signal) and never blocks |
| Three search modes: **direct** (user search), **network** (BFS over seeds' public followers/following via REST), **hybrid** (direct for 50 % of the target → networks of the first qualified results + seeds → direct again) | Network search reaches developers who never set a searchable location/language; hybrid seeds it automatically | Expansion is bounded: depth 1–3, connections per profile (10–500 per list), API request budget, max candidates. Only seeds and developers who *qualified themselves* are expanded, so the walk never spreads through unrelated accounts |
| `search_job_profiles` (per-job traversal state keyed by GitHub id) | One mechanism for dedupe across shards, cycle prevention in the follow graph, BFS frontier and resume | Rows (incl. rejected profiles: id, login, status only) are deleted when the job completes or is cancelled |
| `profile_cache` table (raw payload, TTL = 7 days default) | Satisfies response caching + "avoid repeating requests for recently checked profiles" while only **matching** profiles become candidates | Public data for non-matching profiles is held up to the TTL, then purged |
| Denormalized contact summary columns on `candidates` | Instant stats, filter and sort on email/phone/resume/LinkedIn without joins | Must be kept in sync (`repositories.candidates.sync_summary`) |
| Preferences in a key/value table, not browser storage | Survive browser cache clears and restarts | Small extra API call (debounced) |
| Custom header CSRF + TrustedHost + CSP | A local web app can be attacked from other sites in the same browser | Every mutating request goes through `ds.api()`/HTMX |
| Vendor assets downloaded once by `setup.bat` | Offline operation, no Node build | CDN fallback only if the download failed |

## 3. Database (Alembic `0001_initial`, `0002_network_discovery`)
| Table | Purpose / key constraints |
|---|---|
| `candidates` | One row per GitHub user. `github_id` UNIQUE (stable id → dedupe, UPSERT). Profile, normalized `country_code`/`region`, languages/skills JSON, activity, denormalized contact flags, `is_saved`, `qualification_status` (qualified / review / rejected-by-review) + `qualification` JSON (criteria verdicts, evidence, manual decision) |
| `candidate_contacts` | kind (email/phone/linkedin/website/resume_link/other), value, **source**, source_detail, **verification**, **permission**, is_primary. UNIQUE(candidate_id, kind, value) |
| `candidate_resumes` | upload (relative file path, original name, type, size) or link |
| `candidate_repositories` | top 10 recent owned non-fork public repos; UNIQUE(candidate_id, name) |
| `recruitment_records` | 1:1 status, notes, tags JSON, do_not_contact, opted_out_at |
| `contact_events` | manual contact history (channel, direction, summary) |
| `candidate_lists`, `candidate_list_members` | custom lists (UNIQUE name; composite PK) |
| `search_jobs` | params (incl. mode, seeds, depth, limits, budget), checkpoint (phase, direct shards/index/page, network node/relation/page), counters (discovered, processed, qualified, review, rejected, duplicates, errors, API requests), error log, status, duration |
| `search_job_results` | (job, candidate) PK + position → reopen past results in found order; outcome (qualified / review), qualification snapshot, provenance (source direct/seed/network, depth, via_login, relation) |
| `search_job_profiles` | (job, github_id) PK: every account a job has seen → dedupe, BFS frontier (`expanded`, `depth`, `seq`), resume of unevaluated (`pending`) profiles. Cleared when the job finishes |
| `search_presets` | named search configurations |
| `exports` | export history |
| `app_preferences` | key → JSON (theme, last search, table layout, export prefs, runtime settings) |
| `profile_cache` | node_id → raw GraphQL payload, fetched_at (TTL purge) |

All child tables `ON DELETE CASCADE`; SQLite `foreign_keys=ON`.

## 4. API surface
- Pages: `/`, `/saved`, `/history`, `/exports`, `/settings`
- HTMX partials: `/partials/candidates/{id}/drawer` + POST actions (recruitment, dnc, events, contacts, resume, resume-link, save, lists, review)
- Search: `POST /api/search/start` (mode direct|network|hybrid, seeds, max_depth, neighbors_limit, auto_seeds, request_budget, review_unknown; invalid → 422), `POST /api/search/{id}/pause|resume|cancel`, `DELETE /api/search/{id}`, `GET /api/search/status`, `GET /api/search/events` (SSE), presets CRUD
- Candidates: `GET /api/candidates` (paging/sort/filter for Tabulator, incl. `qualification=qualified|review|rejected`), `/stats`, `/ids`, `/duplicates`, `GET|PATCH|DELETE /{id}`, `POST /bulk`, `POST /{id}/review`, `POST /{id}/refresh`, `GET /{id}/resume`, `GET /{id}/resumes/{rid}/file`
- Lists: `GET|POST /api/lists`, `PATCH|DELETE /api/lists/{id}`
- Exports: `POST /api/exports`, `GET /api/exports`, `/columns`, `/{id}/download`, `POST /open-folder`
- System: `/api/health`, `GET|PUT /api/preferences`, `PUT /api/settings/token|runtime`, `/api/github/check|rate-limit`, `POST /api/data/retention|delete-all`, `POST /api/system/shutdown` (one-time key)

## 5. Expected data availability (realistic)
Based on how GitHub profiles are typically filled in; actual rates vary by search:
| Field | Typical availability | Source |
|---|---|---|
| Name, location, GitHub URL, languages, activity | High (location only for users who set it — searches require it) | Profile / repos |
| Company, bio | Moderate | Profile |
| Professional email | Low–moderate (only if the user made their email public or wrote it in the bio) | Profile / bio |
| LinkedIn | Low–moderate | GitHub social accounts, website, bio |
| Website | Moderate | Profile |
| Resume | Low (rarely linked) | Public resume/CV links (website, bio, resume/cv repository, profile README); otherwise candidate-provided uploads |
| Phone | Effectively none from GitHub — by design | Candidate-provided / manual only |

The UI is built around this reality: availability stats and one-click filters make it fast to focus on reachable candidates.

## 6. Security & data handling
Token only in `.env` (never in templates, responses, logs, exports). Loopback bind, TrustedHost, CSRF header, CSP, `nosniff`, `no-referrer`.
Resumes: extension + magic-byte validation, 10 MB cap, random file names, path-traversal-safe resolution, served only on localhost.
Formula-injection-safe CSV/XLSX. Source tracking, verification, permission/opt-out, do-not-contact enforcement, retention policy,
per-candidate deletion and delete-all. Data at rest: keep `data\` on a BitLocker-encrypted drive (documented; app-level encryption deliberately not added — see review).

## 7. Complexity review (what was simplified)
- **Dropped a separate dashboard page** — stats live above the table on the landing page (spec §3/§5).
- **No task queue** — one in-process asyncio job; checkpointing gives crash recovery without Celery.
- **No app-level encryption** — SQLite encryption needs SQLCipher builds (painful on Windows); OS disk encryption gives better protection for less risk. Revisit only if required.
- **No ORM-per-file sprawl** — models in one module, repositories grouped by aggregate.
- **No "authorized provider" integrations yet** — the contact model supports a `provider` source and manual entry; real providers need contracts/API keys you choose. Add as an integration module later.
- **Tags as JSON on the recruitment record** rather than a tags table — enough for a single user; filter via JSON text match.
- **Experience level** is not inferable from GitHub; offered only as "min account age" proxy in advanced filters.
- **Kept**: Alembic (cheap, protects your data across upgrades), SSE (simpler than WebSockets), Tabulator remote mode (scales to large candidate sets).

## 8. Known limitations
- GitHub user search returns at most 1,000 results per query; very broad searches are sharded but some long-tail users are unreachable.
- Role/keyword matching is heuristic (bio, company, repo names/descriptions/topics).
- Location is free text; normalization is best-effort. No location, or an unrecognized one ("Remote", "Earth") → *unknown* → Needs review. A named other country, Canadian province (or code like "ON") or major foreign city → fail. US detection runs first, so a foreign place spelled like a US state or code ("Tbilisi, Georgia", "Berlin, DE") counts as US; names common in both (Cambridge, Victoria) stay unknown.
- Network search reads the first N entries of each followers/following list in GitHub's order (not ranked); hubs with huge follower counts are sampled, not exhausted.
- Resume links are rare on GitHub (about 1-2% of candidates): only public links clearly labelled resume / CV are recorded (website, bio, a repository named resume / cv, the profile README); the documents are never downloaded.
- A request budget stop ends the job as completed; raise the budget and start a new search to go further.
- One search at a time.
