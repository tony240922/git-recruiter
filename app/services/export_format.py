"""CSV / XLSX writers with spreadsheet formula-injection protection (pure, no DB)."""

from __future__ import annotations

import csv
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

# key -> header label. Order here is the default export order.
EXPORT_COLUMNS: dict[str, str] = {
    "name": "Full name",
    "primary_email": "Professional email",
    "email_source": "Email source",
    "email_verification": "Email verification",
    "primary_phone": "Phone number",
    "phone_source": "Phone source",
    "resume": "Resume",
    "linkedin_url": "LinkedIn",
    "html_url": "GitHub",
    "portfolio_url": "Portfolio",
    "portfolio_projects": "Portfolio projects",
    "website_url": "Website",
    "location": "Location",
    "company": "Company",
    "languages": "Programming languages",
    "skills": "Technical skills",
    "recent_contributions": "Recent contributions",
    "last_active_at": "Last active",
    "status": "Recruitment status",
    "tags": "Tags",
    "notes": "Notes",
    "do_not_contact": "Do not contact",
    "login": "GitHub username",
}
DEFAULT_COLUMNS = [
    "name", "primary_email", "primary_phone", "resume", "linkedin_url", "portfolio_url", "html_url", "location",
    "company", "skills", "last_active_at", "status",
]  # fmt: skip

DANGEROUS_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n", "|", "%")


def sanitize_cell(value) -> str | int | float | None:
    """Neutralize values a spreadsheet would interpret as a formula / DDE payload."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, int | float):
        return value
    if isinstance(value, list | tuple | set):
        value = ", ".join(str(v) for v in value)
    s = str(value).replace("\x00", "")
    if s.startswith(DANGEROUS_PREFIXES):
        # phone numbers like +1 555... are legitimate; prefixing with ' keeps them as text
        return "'" + s
    return s


def normalize_columns(columns: list[str] | None) -> list[str]:
    cols = [c for c in (columns or []) if c in EXPORT_COLUMNS]
    return cols or list(DEFAULT_COLUMNS)


def write_csv(path: Path, rows: list[dict], columns: list[str]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow([EXPORT_COLUMNS[c] for c in columns])
        for row in rows:
            w.writerow([sanitize_cell(row.get(c)) for c in columns])


def write_xlsx(
    path: Path, rows: list[dict], columns: list[str], headers: dict[str, str] | None = None, title: str = "Candidates"
) -> None:
    headers = headers or EXPORT_COLUMNS
    wb = Workbook()
    ws = wb.active
    ws.title = title
    ws.append([headers[c] for c in columns])
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F2937")
    for row in rows:
        values = [sanitize_cell(row.get(c)) for c in columns]
        ws.append(values)
    # Force every data cell to be stored as a literal (never a formula)
    for r in ws.iter_rows(min_row=2):
        for cell in r:
            if isinstance(cell.value, str):
                cell.data_type = "s"
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for i, c in enumerate(columns, start=1):
        sample = [len(str(sanitize_cell(r.get(c)))) for r in rows[:500]]
        width = max([len(headers[c]), *sample])
        ws.column_dimensions[get_column_letter(i)].width = max(10, min(60, width + 2))
    wb.save(path)
