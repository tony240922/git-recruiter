# DevSource

Personal developer sourcing tool. Finds software engineers through the official GitHub API and keeps their
**authorized** professional contact information, resumes and recruitment status in a local database.
Runs on your computer (http://127.0.0.1:8765; the database site is http://127.0.0.1:8766), or in GitHub Codespaces.

## Install (once)
1. Install **Python 3.12+** from https://www.python.org/downloads/ — tick **"Add python.exe to PATH"**.
2. Get the code: `git clone https://github.com/tony240922/git-recruiter.git C:\DevSource`
   (or put this folder somewhere permanent).
3. Double-click **`setup.bat`**. It creates `.venv`, installs dependencies, downloads the UI libraries for offline use,
   creates `.env` and the database.

## Daily use
- **Start:** double-click `start.bat` — the server starts in the background and your browser opens DevSource.
  Running it again just reopens the browser (no second server).
- **Stop:** double-click `stop.bat`. A running search is saved and can be resumed later.
- **Update:** `git pull` in the folder, then `stop.bat` and `start.bat` (the database is upgraded on start).

## Run in GitHub Codespaces (in the browser, nothing to install)
1. On https://github.com/tony240922/git-recruiter click **Code → Codespaces → Create codespace on main**.
2. Wait for the setup (first time: a few minutes). DevSource starts by itself and opens in a new browser tab.
   If it doesn't, open the **Ports** tab and click the globe icon next to **DevSource** (8765) or
   **DevSource database** (8766).
3. Keep both ports **Private** (the default): only your GitHub account can open them. Never make them public.

Good to know: candidate data lives inside that codespace (not in the repository, and not on your PC). It is kept
while the codespace exists and deleted with it; download Excel exports you want to keep. GitHub stops an idle
codespace after a while and includes a monthly amount of free usage; if DevSource isn't running after a restart,
run `python scripts/manage.py start --no-browser` in its terminal. The token Codespaces sets up for git is
**not** used for searches; add your own in Settings if you want faster searches.

## GitHub token (optional)
DevSource works without a token (about 30 profiles per hour). For faster searches create a token at GitHub →
Settings → Developer settings → Personal access tokens (fine-grained, *public repositories read-only* is enough; no
extra permissions). Paste it in **DevSource → Settings → GitHub access** and press *Test connection*.
The token is stored only in `.env` in this folder.

## Using it
1. **Candidate Finder** (home): pick a search mode, choose country/state/city, language, role, recent activity, keywords,
   company, max results → **Start Search**. Progress streams live; results appear in the table while the search runs.
   Pause / Resume / Cancel any time.
   - **Direct search** — GitHub user search by location and language.
   - **Network search** — enter 1–10 seed GitHub usernames (developers you already like). DevSource reads their public
     followers and following lists, closest connections first, and checks every person on their own profile. Only people who
     qualify are explored further. *Exploration depth* (1–3) and *connections per profile* keep it bounded.
   - **Hybrid** — a direct search for half the target, then the networks of its first qualified results (plus any seeds), then
     direct search again if needed.
   - *Advanced filters → API request budget* stops a search after that many GitHub API calls.
2. **Qualification**: every profile is checked against your criteria — each one passes, fails, or is *unknown* (the profile
   doesn't say, e.g. no location). Any fail → not stored. Only unknowns → **Needs review**: open the drawer and press
   *Mark qualified* or *Not qualified* (your decision is kept even if a later search sees the profile again).
   Use the *qualification* filter above the table to work through the review queue.
3. Click **Professional email / Phone / Resume / LinkedIn / Complete** above the table to filter instantly.
4. Click a row to open the **details drawer** (↑/↓ or Alt+↑/↓ to move between candidates, Esc to close).
   It shows why someone qualified and how the search found them. Add candidate-provided phone numbers or emails, upload
   resumes, set status, notes, tags, log contacts, mark do-not-contact.
5. **Save** with the bookmark icon or organise into lists (Python Developers, AI Engineers, India Candidates...).
6. Select rows → **Export** → CSV or Excel. Exports contain authorized contact data only.

## What data you can expect
GitHub rarely provides phone numbers or resumes, and only some developers publish an email. DevSource **never guesses
emails, never reads commit-history emails and never scrapes phone numbers** — missing values show as "Not available".
Phone numbers and most resumes come from candidates themselves (add them in the drawer).

## Files
- `data\devsource.db` — database · `data\resumes\` — uploaded resumes · `data\exports\` — exports (default) · `data\logs\` — logs.
  These contain personal data: keep the drive encrypted (BitLocker) and don't share or commit the folder.

## Troubleshooting
| Problem | Fix |
|---|---|
| `start.bat` says the port is in use | Another program uses 8765. Set `DEVSOURCE_PORT=8766` in `.env`. |
| App does not open | See `data\logs\server-console.log` and `data\logs\devsource.log`. |
| "No GitHub token configured" | Settings → paste token. |
| Search says "waiting for rate limit" | Normal: GitHub allows 30 searches/min; DevSource waits automatically. |
| UI looks unstyled | Re-run `setup.bat` (re-downloads UI libraries) or check internet for the CDN fallback. |

## Development
```
.venv\Scripts\python -m pytest -q
.venv\Scripts\ruff check .
```
See CLAUDE.md for conventions and PROJECT_MASTER.md / UI_DESIGN.md for architecture.
