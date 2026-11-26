"""Create/upgrade the SQLite database to the latest schema (run by setup.bat)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings  # noqa: E402
from app.main import run_migrations  # noqa: E402

if __name__ == "__main__":
    s = get_settings()
    s.ensure_dirs()
    run_migrations()
    print(f"  database ready: {s.database_path}")
