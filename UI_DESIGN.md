# UI_DESIGN.md — DevSource interface

## 1. Navigation structure
Collapsible left sidebar (state remembered) with exactly five sections. No separate dashboard.

| Section | Route | Purpose |
|---|---|---|
| **Candidate Finder** (default) | `/` | Search configuration + live progress + results on one page |
| Saved Candidates | `/saved` | Permanent workspace: lists, tags, statuses, notes, duplicates |
| Search History | `/history` | Past searches, reopen results, resume interrupted, re-run |
| Exports | `/exports` | Export history, download, open folder, new export |
| Settings | `/settings` | GitHub token, engine, export folder, retention, privacy, theme |

Deep links: `/?job=12` opens a search's results; `/?rerun=12` loads its filters.

## 2. Page layouts
```
┌────────┬─────────────────────────────────────────────────────────┬──────────────────┐
│Sidebar │ Top bar: page title · token warning · theme toggle      │                  │
│ 196px  ├─────────────────────────────────────────────────────────┤  Candidate       │
│ (52px  │ Main content (scrolls)                                  │  drawer 540px    │
│ when   │                                                         │  (pushes content │
│ coll.) │                                                         │   left, table    │
│        │                                                         │   stays usable)  │
├────────┴─────────────────────────────────────────────────────────┴──────────────────┤
│ Status bar: job state · #id · processed · matched · errors · elapsed · message ·     │
│             rate-limit wait · search/graphql/core remaining · server connection     │
└──────────────────────────────────────────────────────────────────────────────────────┘
```

### Candidate Finder
```
[Direct search | Network search | Hybrid]  one-line explanation of the selected mode
(network / hybrid row: seed usernames · exploration depth 1–3 · connections per profile · hybrid: seeds from direct results)
[Country][State/city][Language][Role][Activity][Keywords][Company][Max]      ← one row on ≥1280px
Advanced ▾  Presets ▾  ↺                       [Start Search][Pause][Resume][Cancel][Refresh]
(advanced row: min followers · min repos · min account age · API request budget ·
               hireable · has email · has contact · keep incomplete profiles for review · ignore cache)
─ progress strip: status · #id · qualified/max · need review · rejected · processed · discovered · duplicates · errors ·
                  cached · API calls/budget · (network: depth · seeds · to explore) · elapsed · wait
─ stats bar: [Total][Email %][Phone %][Resume %][LinkedIn %][Complete %]  ← each click filters the table
─ toolbar: search box · this-search/all toggle · qualification filter · status filter · live-results · refresh · density · columns · Export
─ bulk bar (when selected): n selected · select all N filtered · Save · Add to list · Set status · Export · Delete
─ table (fills remaining height, sticky header, footer pagination)
```
### Saved Candidates
Left panel 230px (All saved · custom lists with counts, rename/delete · new list · tag filter · Find duplicates), right: same workspace as the finder.
### History / Exports
Dense server-rendered tables with row actions. Settings: card grid.

## 3. Component hierarchy
```
base.html
├── Sidebar (nav, collapse)                      Alpine $store.app
├── Topbar
├── <main> page block
│   ├── finder.html  x-data=finder()             finder.js
│   │   ├── search form, presets, controls
│   │   ├── progress strip                       fed by $store.job (SSE)
│   │   └── partials/workspace.html  x-data=candidateWorkspace()   candidate_table.js
│   │       ├── stats bar
│   │       ├── toolbar + column chooser + density
│   │       ├── bulk action bar
│   │       └── Tabulator (remote paging/sort)
│   ├── saved.html  x-data=savedPage() + workspace
│   ├── history.html x-data=historyPage()
│   ├── exports.html
│   └── settings.html x-data=settingsPage()
├── Drawer shell (prev/next/refresh/close)        $store.drawer
│   └── #drawer-body ← HTMX partials/candidate_drawer.html
├── Status bar                                    $store.job
├── partials/export_dialog.html x-data=exportDialog()   export.js
└── Toasts
```
Global stores (app.js): `app` (prefs, theme, sidebar, debounced preference saving), `job` (one EventSource to `/api/search/events`), `drawer` (current id, tab, source workspace, next/prev).

## 4. Candidate table design
Columns in required order: ☐ select · **Full name** (avatar, frozen) · Professional email · Phone number · Resume · LinkedIn · GitHub · Location · Company · Technical skills · Recent activity · Qualification · Recruitment status · Actions.

- Qualification: green "Qualified", amber "Needs review" (nothing failed, something unknown), grey "Not qualified" (your review decision),
  "Not checked" for candidates found before qualification existed. Tooltip lists failed / unknown criteria; a person icon marks your own decision.

- Availability: green circular icon = present (tooltip: source · verification · permission), ✓ badge = verified,
  red ban icon = do-not-contact, grey hollow dot + "Not available" = missing. Values are never invented.
- Copy buttons inline on email/phone (hidden for do-not-contact).
- Status column is an inline dropdown editor (PATCH on change, reverts on error).
- Actions (icon buttons with tooltips, disabled when data is missing): GitHub · LinkedIn · Website · Copy email · Copy phone · View resume · Save/unsave · Notes & status.
- Tabulator remote mode: server-side pagination (25/50/100/200), sorting, text search (debounced 250 ms), contact filters; sticky header; resizable, reorderable, show/hide columns; horizontal scroll with frozen select+name; compact (30 px) / comfortable (44 px) density.
- Selection persists across pages; "Select all N filtered" switches bulk actions/export to the server-side filter.
- Remembered (server-side preferences): column order, widths, visibility, sort, page size, density, per table (finder vs saved).
- Live results: while a search runs, the table re-requests the current page as matches arrive (found order → rows don't jump). Toggle with the radio icon.
- Row click opens the drawer; clicks on links/buttons/checkbox/status don't.

## 5. Candidate details drawer
Right-side panel (540 px) that pushes the content; table stays interactive. Header: ↑/↓ previous/next (Alt+↑/↓; crosses pages), position "3 of 50 on this page", refresh-from-GitHub, close (Esc).
Body (HTMX, re-rendered after each action; table refreshes via `HX-Trigger: candidate-changed`):
- Hero: avatar, name, status badge, DNC badge, Save toggle.
- **Overview**: qualification box (status badge; pass ✓ / fail ✗ / unknown ? per criterion; professional experience always "unknown - not
  inferable from GitHub"; evidence: relevant repos, public contributions, account age; how the search found them: direct search, seed,
  or "follows / followed by @login (network depth n)"; manual review: Mark qualified · Not qualified · Undo), then name, location
  (+normalized region/country), company, bio, links (GitHub/LinkedIn/website), GitHub stats, last checked, list membership + new list.
- **Contact** (tab shows green dots for email/phone/LinkedIn): table of every contact with source, verification and permission dropdowns, make-primary, remove, copy; add-contact form (type, value, source, verification, permission).
- **Resume**: uploaded file (download, open, delete), inline PDF preview, DOCX notice, resume links with source, upload/replace (PDF/DOCX ≤10 MB), add link.
- **Technical**: languages, skills, activity, recent repositories with language, stars, last push, topics.
- **Recruitment**: status, tags, notes; log contact (channel, direction, summary → auto-advances status); contact history; do-not-contact / opt-out (revokes all permissions); delete candidate.

## 6. User workflows
1. **First run**: double-click `setup.bat` → `start.bat` → browser opens on Finder → Settings → paste token → Test connection.
2. **Search**: adjust filters (last values pre-filled) → Start Search → progress streams; table fills live; review/drawer while it runs → Pause/Resume/Cancel any time.
3. **Focus on reachable people**: click "Professional email" (or Phone/Resume/LinkedIn/Complete) in the stats bar → table filters instantly.
4. **Review**: click a row → drawer → ↓ through candidates → set status/notes, copy email, open LinkedIn, upload resume.
5. **Save**: bookmark icon in the row, Save in the drawer, or bulk Save / Add to list.
6. **Export**: select rows (or "select all filtered") → Export → choose scope/columns/format → Download or Open folder.
7. **Recover**: closing the app or a crash marks the search *interrupted* → Finder/History → Resume continues from the last page.
8. **Reuse**: save filters as a preset; or History → re-run.

## 7. Frontend architecture
- Server-rendered Jinja2 shells; data via JSON API (Tabulator) and HTML partials (HTMX drawer). No build step.
- Alpine.js for page state; Bootstrap 5 for layout/components; Lucide icons auto-rendered via a MutationObserver.
- Server-Sent Events (`/api/search/events`) stream the job snapshot every second (also feeds the status bar when idle).
- All mutating calls send `X-DevSource: 1` (`ds.api()`, HTMX `configRequest`).
- Light/dark via Bootstrap `data-bs-theme`, stored server-side (+ localStorage to avoid a flash).
- Vendor assets local in `app/static/vendor` (fetched by setup); CDN fallback only if missing.
- Files: `static/js/app.js` (helpers + stores), `candidate_table.js`, `finder.js`, `export.js`; `static/css/app.css`.

## 8. UI acceptance criteria
| # | Criterion | How it is met |
|---|---|---|
| 1 | Launch by double-clicking start.bat | `start.bat` → `manage.py start` (background server, health wait, opens browser; single instance) |
| 2 | Start a search from the landing page | Finder is `/`, form + Start Search at top |
| 3 | Live search progress | SSE progress strip + status bar |
| 4 | Filter by email/phone/resume in one click | Clickable stats bar |
| 5 | Review details without leaving the table | Push-aside drawer with next/prev |
| 6 | Copy authorized contact in one click | Inline copy buttons (hidden for DNC/revoked) |
| 7 | Save without navigating | Row bookmark, drawer Save, bulk Save/Add to list |
| 8 | Export selected in a few clicks | Select → Export → Export |
| 9 | Preferences persist after restart | `app_preferences` table (theme, last search, presets, table layout, page size, density, export prefs/folder) |
| 10 | Interrupted searches recoverable | Checkpoint per page; startup marks *interrupted*; Resume |
| 11 | Missing vs verified clearly distinguished | Green/grey/red indicators, verification badge, tooltips |
| 12 | API errors don't crash | Client retries/backoff; job-level error capture; global exception handler; toasts |
