# PROGRESS.md

## 2026-11-30 — "It doesn't fetch data": empty searches now say why

- Searches #29 and #30 found 0 profiles and ended "Search complete" with no explanation. Nothing was broken: the
  filters (name "henry", United States, Python, min followers 100, min public repos 100) match nobody on GitHub
  (verified with the same queries: 0 in the US, 3 worldwide).
- A search that finds nobody now asks GitHub how many people match with each filter left out (one search request
  per filter, on the country-wide location) and ends with e.g. *No GitHub user matches all your filters. Loosen
  Name "henry" first (people found without Name "henry": 49; without Location United States: 3; ...)*. With no
  filters to loosen it suggests checking the location's spelling. Pure helpers: `search_query.narrowing_filters`,
  `empty_search_message`, `max_created_for`.
- A search that checked profiles but kept nobody ends with the criteria they failed most often
  (`matching.no_match_message`, from per-run `Progress.fail_counts`), or says everyone who qualified is already a
  candidate when "only new people" is on.
- The progress strip's message wraps instead of being cut off.
- Live: search #31 (search #30's exact settings) shows the explanation; search #32 (a small normal search) fetched 36
  profiles, 10 qualified, 0 errors, 9 requests. Note: starting a search saves its settings as the Finder form, so the
  form was restored to search #30's settings after these test runs.
- Tests: 125 pass.

## 2026-11-30 — Backups, review queue, resume links, resumed-search counters

- **Backups** (`services/backup_service.py`): consistent copies of the database through SQLite's backup API (a file
  copy while the app writes can be broken) in `data/backups`, newest 7 kept. Made automatically at startup when the
  newest copy is over a day old (before retention runs), before an Alembic upgrade changes the schema, and before
  "Delete all data" (which deletes nothing if that backup fails). Settings → Backups: "Back up now", list, download,
  restore steps. API: `GET/POST /api/backups`, `GET /api/backups/{name}` (names validated, nothing outside the folder).
- **Review queue**: "Review one by one" next to "Needs review" filters to review candidates and opens the drawer in
  review mode: Qualified (Q), Not a match (X), Skip (S / →), back (←), "N left to review"; each decision moves to the
  next person. New JSON route `POST /api/candidates/{id}/review` (same rules as the drawer's buttons: a manual
  decision is never overwritten by a later search).
- **Resume links** (still links only, never downloaded): besides a website / bio link labelled resume, DevSource now
  recognises the person's own repositories named "resume" / "cv" / "<login>-cv" or described "My resume ..." (link =
  the repo's website if it has one), and links labelled Resume / CV (text, image alt or shields.io badge) or pointing
  to a resume file in their public profile README (`<login>/<login>`). Labels must say only resume / CV apart from
  filler words and their own name, so "Resume Parser", `cv-llm-goat` or `fruit_ninja_cv` are not resumes. The README
  is read only for qualified / review candidates with no resume link yet: one GraphQL request per 10 people (one REST
  request each without a token); the result is kept with the cached profile (`_readmeResumes`) so it is read once.
  New contact sources `github_repo` and `github_readme`; README links are kept when a later fetch did not read the README.
  The drawer's refresh reads the README too.
- **Counters**: a resumed job re-reads the page it stopped on; that page is no longer counted again as discovered and
  duplicates (`_count_page` marks the counted page in the checkpoint).
- **Data**: the 99 candidates from search #2 (before scoring existed) were scored from saved data: all 99 qualified.
  Resume lookup over the 636 existing candidates (63 GraphQL requests): 630 READMEs checked, 149 exist, only 5 mention a
  resume / CV at all; 9 candidates now have a resume link (6 from repositories, 3 from READMEs). Resumes are rare on GitHub.
- Tests: 120 pass (backups, review route, resume detection and lookup with and without a token, resumed-page counters).
  Live: review queue (keys, skip, decide, count), resume tab, Back up now checked in the browser.

## 2026-11-30 — Search #25 crash; incomplete GitHub answers

- **Crash**: search #25 stopped at 80/100 with `'NoneType' object has no attribute 'get'`: GitHub returned a `null`
  entry in a profile's social accounts. `extract_contacts` now skips null entries, and every profile is parsed and
  qualified in isolation: one unreadable profile is recorded as a job error and skipped, never stops the search.
- **Incomplete answers**: under load (the same run had a 502 on most 20-profile batches) GitHub returned profiles whose
  repositories were all `null`. They were accepted and cached, so languages / skills / activity were empty and many
  people landed in "Needs review" (language unknown). Now `parsing.is_incomplete` detects them: they are fetched again
  in batches of 5, never cached, and incomplete cache entries are ignored.
- GraphQL batch size 20 → 10 (fewer 502s); GitHub's 499 status is retried like a 5xx.
- **Repair**: 127 affected candidates re-fetched (26 requests) and re-qualified with their search's criteria: 94 now
  qualified, 16 review, 17 not a match; manual decisions kept. Search #25's 180 results now show 147 qualified /
  27 review (was 82 / 98); its own progress counter still says 80 / 100 until it is resumed.
- Tests: 105 pass (null entries, incomplete answers re-fetched and not cached, unreadable profile skipped, 499 retried).

## 2026-11-30 — Phone numbers, match score, repository seeds, only new people

- **Phone** is a first-class item, within the contact policy (never taken from GitHub): a visible Phone column with
  "+ Add" on every row (opens the drawer's add form ready for a candidate-provided phone), a Phone line on the drawer
  Overview, the Phone filter always shown, and phones you recorded shown on the database site (never for
  do-not-contact candidates).
- **Match score 0–100** (`matching.match_score`, stored in the qualification evidence): activity 30, relevant repos 20,
  stars 15, followers 10, reachability 20 (email 10, LinkedIn 5, portfolio 5), open to work 5. Ranks only, never
  rejects. Sortable "Score" column in the table and on the database site. Back-filled for 306 candidates and 701 stored
  profiles from data already saved.
- **Repository seeds** for Deep search: `owner/repo` (or its GitHub URL) adds the repository's top 20 contributors
  (bots skipped) as seeds; provenance "contributor to owner/repo". Empty repos (204) are not retried.
- **Only new people** option: candidates you already have are saved and explored but not counted, so the target
  counts new people only; the progress details show "already known".
- Tests: 100 pass. Live: table / drawer phone flow and score sorting checked. The contributors call was not run live:
  this PC's public GitHub allowance (60/hour) was used up, which also means searches need a new token to be fast.

## 2026-11-30 — Rejected token no longer stops searches; search by name

- Searches #20–#22 failed at once with "GitHub rejected the token (401)": the token saved in `.env` was deleted or
  expired on GitHub. Since the token is optional, a search now checks it first (free `/rate_limit` call) and, if GitHub
  rejects it, continues without it (public limits) and records why in the job's error log. A token that stops working
  mid-search ends the search as resumable; resuming continues without it. The drawer's "refresh from GitHub" falls back
  the same way; Settings → Test connection explains a rejected token; the status bar shows the public limits instead.
- **Name** field in the finder (GitHub `"<name>" in:name`): searches #15–#18 had put a person's name ("Jack Doan") into
  "State or city", and first names into the seed field. The seed field is now labelled "Seed GitHub usernames".
- The saved form's API budget of 30 came from a test search of mine; reset to 1000.
- Tests: 94 pass. Live: search #23 (name "Jack Doan") completed with the rejected token still saved, found the 3
  "Jack Doan" accounts, 7 public requests.

## 2026-11-27 — GitHub Codespaces

- `.devcontainer/devcontainer.json`: Python 3.12 container; installs requirements + UI libraries once, starts DevSource
  on every start (`manage.py start --no-browser`), forwards 8765 (app, opens automatically) and 8766 (database site).
- Inside a codespace (`CODESPACES` / `CODESPACE_NAME` / forwarding domain set by GitHub) the app and the database site
  accept their forwarded `https://<name>-<port>.app.github.dev` address (host check + CSRF origin) and link to each
  other there (`config.public_url`). The server still binds to 127.0.0.1; ports stay private to the GitHub account.
- The `GITHUB_TOKEN` Codespaces injects for git is ignored; only a token added in Settings (`.env`) is used.
- Tests: `tests/test_codespaces.py` (5) simulate a codespace; 92 tests pass. On a normal PC nothing changes.
- **Not verified in a real codespace** (needs your GitHub account); the README has the steps.

## 2026-11-27 — Git, GitHub and CI

### Completed
- **Seed developers** field restored in the finder (shown for Deep search, optional, up to 10 usernames).
- **Git**: repository on `main`, first commit `de6f432`. Commits use `tony240922` with the GitHub private address.
  `.gitignore` keeps out `.env`, `data/` (database, backups, exports, logs), `.venv/` and downloaded vendor assets;
  `.gitattributes` keeps `.bat` files CRLF.
- **Git storage**: Git could not write its index or objects anywhere under `E:\Project` (even from a normal terminal;
  cause not found: NTFS, ACLs, Defender folder protection and renames all checked fine). The repository database is
  therefore at `C:\Users\AAA\git-repos\github-recruiter.git`; `E:\Project\github-recruiter\.git` is a pointer file.
  Do not delete that folder.
- **GitHub**: https://github.com/tony240922/git-recruiter (public). Pushes use SSH with the key
  `C:\Users\AAA\.ssh\id_ed25519_github` (set per repository via `core.sshCommand`); no token is needed.
  Git Credential Manager's browser / device / token prompts did not work on this PC.
- **GitHub Actions** (`.github/workflows/ci.yml`): ruff + pytest on `windows-latest` and `ubuntu-latest` for every push
  to `main`, every pull request, and on demand. First run #1 passed on both.

## 2026-11-25 — Save every fetched profile, 10,000 archive, Broad / Deep, database site

### Completed
- **Every fetched profile is saved** (qualified, needs review and rejected) in the new `profiles` table (migration **0004**):
  parsed fields + qualification + how it was found + the full GitHub response (`raw`). One row per GitHub account.
- **Archive at 10,000** (`services/profile_archive.py`): after each batch, if the table holds more than
  `DEVSOURCE_PROFILE_LIMIT` (default 10,000) profiles, all of them are written to `devsource-profiles-<time>.xlsx` in the
  export folder (listed on the Exports page), then the table is cleared. The file is written before anything is deleted.
  Candidates, notes, statuses, resumes and lists are not touched.
- **Broad / Deep** replace Direct / Network / Hybrid in the finder. Broad = GitHub search by filters (`direct`);
  Deep = the same, then the followers / following of the first 5 qualified matches, 2 levels, 50 per list (`hybrid`).
  The API also accepts `mode: "broad" | "deep"`.
- **Removed from the UI**: seed usernames, depth / connections / auto-seed settings, presets, min account age,
  "any contact link", "keep incomplete for review" (always on), "ignore cache".
- **Database site** (`app/viewer.py`, `templates/viewer/index.html`, `static/js/viewer.js`): a separate, read-only site on
  `DEVSOURCE_VIEWER_PORT` (default 8766), started and stopped with DevSource by `scripts/server.py` (skipped if the port
  is busy). Search (every word across name, username, location, company, bio, email, links, languages, skills), filters
  (qualification, country, language, email / LinkedIn / portfolio), sorting, paging, a detail panel and an Excel download
  of the current results (temporary file, deleted after sending). Only GET is accepted. Linked from the sidebar.
- The store was seeded with the 1,078 profiles already in the local cache (no API calls; outcome "Not checked" unless
  the person is a candidate). Backup before migration 0004: `data\devsource.db.bak-before-0004`.
- Tests: 87 pass (archive, database site search / read-only / download, every-profile saving, Broad / Deep). Ruff clean.
- Live: Broad search #9 (Boise, max 5) processed 100 profiles; the store grew 1,078 → 1,177 including the 65 rejected.
  Database site and finder checked in the browser.

### Not verified
- An actual archive run at 10,000 on real data (tested with a small limit only).
- Deep search live after the rename (it is the same engine path as the hybrid search verified earlier).

## 2026-11-25 — Portfolio, optional token, simpler UI

### Completed
- **Portfolio**: GraphQL now fetches pinned projects + repo homepages (`queries.py`); `parsing.extract_portfolio` picks the
  portfolio link (website field → personal bio link → `<login>.github.io`) and projects (pinned, else best-starred).
  Migration **0003** (`candidates.portfolio_url / portfolio / has_portfolio`). Portfolio column, filter chip, drawer
  section, export columns. Existing 278 candidates back-filled from the profile cache (165 have a site). Links are recorded,
  never fetched.
- **Token optional**: without a token, profiles come from the public REST API (`client.fetch_profile_rest`, 2 requests each,
  `parsing.rest_to_node`); about 30 profiles/hour, waits for the hourly limit automatically. No contribution counts → activity
  can be *unknown*; no pinned items or social accounts. Token still used if present (your `.env` still has one).
- **UI**: one search row (mode, seeds, location, language, active, max, Search) + "More options"; one-line progress strip
  with Details; All / Qualified / Needs review switch + Email / LinkedIn / Portfolio chips; 10 default columns (Phone,
  Resume, Company, GitHub in the column chooser); 3 row actions; simpler status bar; refreshed light/dark styling.
  Static files are versioned (`asset()`), so browsers never run stale JS.
- Tests: 82 pass, ruff clean. Live: pinned projects via GraphQL and token-less REST verified on a real profile; finder,
  drawer, dark mode and Settings checked in the browser.

### Not verified
- A full token-less search run (only single-profile REST fetches were tested live).
- Saved / History / Exports pages after the restyle (rendered by tests, not looked at).

## 2026-11-25 — Phase 6: hybrid graph-based discovery

### Completed
- Search modes **direct / network / hybrid** (`services/search_service.py`, rewritten around one pipeline:
  discover → register in the job's seen-set → fetch (cache first, batched GraphQL) → qualify → store).
  Network = BFS over seeds' public followers / following (REST, `client.user_connections`, `client.get_user`), bounded by depth,
  connections per profile, request budget and max qualified. Only seeds and self-qualified developers are expanded.
- **Qualification** with pass / fail / unknown per criterion (`services/matching.py: qualify`, `location.location_verdict`):
  unknown-only → "Needs review" candidate; explicit other countries fail; experience always unknown. Manual review in the drawer.
- Migration **0002**: `candidates.qualification(_status)`, `search_jobs.mode/review/rejected/duplicates`,
  `search_job_results` outcome + qualification + provenance, new `search_job_profiles` (traversal state, cleared on finish).
- UI: mode selector, seeds/depth/connections/auto-seeds, request budget, "keep incomplete profiles for review"; progress strip
  with qualified / review / rejected / duplicates / API budget / depth / seeds / frontier; Qualification column + filter;
  drawer qualification box with provenance and review buttons; History shows mode, seeds and counters.
- Bugs fixed on the way: "Any country" rejected every profile (`Criteria` received `"ANY"` as a country code);
  "Any time" activity (0) was silently turned into 90 days (`normalize_params.num` treated 0 as missing); profile cache is
  now looked up by GitHub id (node ids can change format between REST and GraphQL).
- Tests: 73 pass (13 new: 9 network / hybrid job tests, client endpoint tests, API validation + manual review; matching and
  location tests rewritten for verdicts). `ruff check .` clean.

### Verified live (real GitHub, this PC)
- Migration 0002 applied to the real DB (backup: `data\devsource.db.bak-before-0002`); 200 candidates and job 2 intact.
- Network search #3 from seed @gvanrossum (depth 1, 30 connections, max 10, budget 60): completed in 66 s with 11 API calls;
  35 discovered, 8 qualified, 3 need review (no usable location), 24 rejected, 0 errors. GitHub sent 502s; a 20-profile batch was
  split in two and both halves succeeded. Traversal rows were deleted on completion.
- Browser check: finder modes and fields, progress strip, Qualification column / filter, drawer box, Mark qualified → Undo
  round-trip, History page. No console errors.
- Found and fixed in the browser: the request-budget field (`min=20 step=50`) made the default 1000 invalid, so Start Search
  silently did nothing while Advanced filters were collapsed. Number fields no longer use `step`.

- Hybrid search #4 (Missoula, Python, max 40, 2 auto seeds, depth 2, 20 connections, budget 120): completed in 3 min with
  26 API calls, 0 errors. All three phases ran: direct gave 18 qualified + 2 review and ran out below its half-target (20);
  network explored @arthur-e and @glesica, then @typesend (qualified at depth 1) to depth 2; final direct phase had nothing
  left. 19 qualified, 9 review, 153 rejected, 16 duplicates skipped, no duplicate results. Two 502'd batches were split and
  recovered. Traversal rows deleted.

### Found in the live run, then fixed
- **Location detection missed many foreign places**: "Tallinn, Estonia", "Barrie, ON" (Canada) and "Rio de Janeiro" came out
  *unknown* → Needs review instead of rejected (3 of 8 network review profiles).
- Fix (`services/location.py`): full country list (incl. common native spellings and CJK names), Canadian provinces and
  upper-case province codes (ON, BC, QC...), ~180 major non-US cities, compiled into one regex. Names that are also common
  US places (Georgia, Jersey, Cambridge, Toledo, Alexandria, Victoria...) are left out, and US detection still runs first,
  so "Paris, TX" / "Athens, GA" / "Ontario, CA" stay US. 3 new location tests; 76 tests pass, ruff clean.
- Stored data: a one-off re-check of 'Needs review' candidates (no manual decision, location unknown) recomputed the location
  verdict with each one's search criteria. @tormi, @tsloughter and @emerleite moved to *Not qualified*; the other 9 stay in
  review (no usable location). Search history rows were not changed. Server restarted on the new code.
- Still ambiguous by design: a foreign place spelled like a US state or code ("Tbilisi, Georgia", "Berlin, DE") counts as US.

### Not verified
- Depth 3 against real GitHub (mocked tests only).
- Dark theme for the new badges (styles added, not looked at).

## 2026-11-25 — First Windows run + search-crash fix

### Verified on the Windows PC
- `setup.bat` had been run; the server starts and `/api/health` answers.
- Full `pytest`: **48 passed** before the fix (the 20 API / client / search-job tests run for the first time), **55 passed** after.
  `ruff check .` clean.
- Live searches: job 1 failed cleanly (no token yet). Job 2 (US, Python, 90 days, max 200) matched 51 of 200
  processed profiles, then **crashed on page 3**.

### Bug fixed: one bad GitHub response stopped the whole search
- Cause: after a burst of 502s on the 20-profile GraphQL query, GitHub answered with a body that was not JSON.
  `resp.json()` raised `JSONDecodeError`, which is not a `GitHubError`, so it escaped the per-batch handler and failed the job.
- `integrations/github/client.py`: `request()` is now `request_json()` and returns the parsed body. A body that is not a
  JSON object is retried with backoff like a 5xx. New `GitHubServerError` when GitHub keeps failing (5xx, not JSON,
  GraphQL "timeout" errors). Per-call `retries` budget; rate-limit waits now have their own counter, so they no longer
  use up the server-error retries.
- `services/search_service.py`: `_fetch_batch()` retries a profile batch of more than 5 only twice, then fetches it as two
  halves (20 → 10 → 5). A batch that still fails is recorded as a job error and the search continues.
- Tests: 5 client tests, 2 job tests (a heavy batch is split and nothing is lost; a body that is not JSON costs one 5-profile batch,
  not the job). Fixed `tests/test_search_job.py` failing when run on its own (it never created the temp data folder).

### Live check after the fix
- Restarted the server and resumed job 2 from its checkpoint (page 3): **completed**, 200/200 matched from 804 processed,
  63 API calls, 4 min total. GitHub sent two 502s and one 504 during the run; all recovered on retry, no batch had to be
  split, no new job errors. 200 candidates, no duplicate GitHub ids; 103 have an email, 29 a LinkedIn.
- The exact failure from the first run (a body that is not JSON) did not recur, so that path is covered by tests only.

### Bug fixed: stop.bat force-killed the server whenever a DevSource tab was open
- Cause (reproduced): the open `/api/search/events` SSE stream never ends, and uvicorn 0.54 waits for open responses
  with no timeout (`timeout_graceful_shutdown=None`). `manage.py stop` gave up after 20 s and ran `taskkill`, so the
  app's own shutdown (lifespan) never ran. Measured: 26.7 s, force-killed.
- `routers/search.py`: the event stream ends once `server.should_exit` is set (stop.bat or Ctrl+C).
  `scripts/server.py`: `timeout_graceful_shutdown=5` as a backstop for any other open connection.
- Test: `test_event_stream_ends_when_server_stops`. 56 tests pass, ruff clean.
- Live: with the stream held open, stop now takes 1.5 s, the stream is closed by the server, and "DevSource stopped" is logged.

### Pending
- Visual pass in a real browser (light + dark) and tuning column widths.
- If 502s stay frequent, consider lowering `graphql_batch_size` (config.py, currently 20).

## 2026-11-25 — Initial build (all phases)

### Completed
- Planning docs: CLAUDE.md, PROJECT_MASTER.md, IMPLEMENTATION_PLAN.md, UI_DESIGN.md, README.md.
- Backend: config, DB, 14-table schema + Alembic migration, GitHub REST/GraphQL client, sharded search engine with
  checkpoint/resume/pause/cancel, profile cache, matching, location normalization, candidate/contact/resume/list/preset/
  preferences/export/retention services, JSON + HTMX routers, SSE progress, security middleware, redacted JSON logging.
- Frontend: base shell (sidebar, top bar, drawer, status bar, export dialog), Finder, Saved, History, Exports, Settings;
  Tabulator workspace with persisted layout; light/dark.
- Windows: setup.bat, start.bat, stop.bat (single instance, graceful shutdown, background server, auto browser).
- Tests: 48 test functions across 8 modules (28 pure-logic, 20 integration with mocked GitHub + temp DB).

### Verification actually performed (build sandbox, no network)
- `ruff check .` — all checks passed.
- `python -m compileall` — all modules compile.
- `pytest` — **28 passed** (location, query builder, parsing/contact policy, matching, export format/injection).
  **3 modules skipped** (`test_api.py`, `test_github_client.py`, `test_search_job.py`; 20 tests) because FastAPI, SQLAlchemy and
  HTTPX could not be installed in the sandbox. They must be run on the Windows PC.
- All Jinja templates rendered with mock data under `StrictUndefined` (finder, saved, history, exports, settings, drawer in
  several states).
- All JS files pass `node --check`.
- **Not yet verified**: running server, migrations against real SQLite, live GitHub calls, browser rendering/visual layout,
  Tabulator/HTMX/Alpine behaviour, .bat scripts on Windows.

### Pending
- First Windows run + full pytest (see IMPLEMENTATION_PLAN.md checklist); fix anything it reveals.
- Visual pass in a real browser (light + dark) and tuning column widths.

### Known issues / risks
- A cached profile is re-used only for the same activity window; changing the window re-fetches.
- Experience level is approximated by account age (advanced filter); GitHub has no reliable signal.
- `Washington` (state) vs Washington DC is resolved by "DC" in the text only.

### Architectural decisions
- See PROJECT_MASTER.md §2 and §7 (complexity review).
