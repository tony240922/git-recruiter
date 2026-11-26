"""Download pinned frontend libraries into app/static/vendor (run by setup.bat).

The app then works fully offline. Re-run any time; existing files are kept unless --force.
"""

from __future__ import annotations

import sys
import urllib.request
from pathlib import Path

VENDOR = Path(__file__).resolve().parent.parent / "app" / "static" / "vendor"
CDN = "https://cdn.jsdelivr.net/npm"
ASSETS = {
    "bootstrap.min.css": f"{CDN}/bootstrap@5.3.3/dist/css/bootstrap.min.css",
    "bootstrap.bundle.min.js": f"{CDN}/bootstrap@5.3.3/dist/js/bootstrap.bundle.min.js",
    "htmx.min.js": f"{CDN}/htmx.org@2.0.4/dist/htmx.min.js",
    "alpine.min.js": f"{CDN}/alpinejs@3.14.8/dist/cdn.min.js",
    "tabulator.min.js": f"{CDN}/tabulator-tables@6.3.1/dist/js/tabulator.min.js",
    "tabulator_bootstrap5.min.css": f"{CDN}/tabulator-tables@6.3.1/dist/css/tabulator_bootstrap5.min.css",
    "lucide.min.js": f"{CDN}/lucide@0.469.0/dist/umd/lucide.min.js",
}


def main() -> int:
    force = "--force" in sys.argv
    VENDOR.mkdir(parents=True, exist_ok=True)
    failed = []
    for name, url in ASSETS.items():
        dest = VENDOR / name
        if dest.exists() and dest.stat().st_size > 0 and not force:
            print(f"  ok      {name}")
            continue
        try:
            with urllib.request.urlopen(url, timeout=60) as r:  # noqa: S310 - pinned https URLs
                data = r.read()
            if len(data) < 1000:
                raise ValueError("response too small")
            dest.write_bytes(data)
            print(f"  fetched {name} ({len(data) // 1024} KB)")
        except Exception as exc:  # noqa: BLE001
            failed.append(name)
            print(f"  FAILED  {name}: {exc}")
    if failed:
        print("Some assets could not be downloaded. DevSource will load them from the CDN instead.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
