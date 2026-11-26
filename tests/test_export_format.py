import csv

from openpyxl import load_workbook

from app.services.export_format import EXPORT_COLUMNS, normalize_columns, sanitize_cell, write_csv, write_xlsx

ROWS = [
    {"name": "=HYPERLINK(\"http://evil\")", "primary_email": "a@b.com", "primary_phone": "+1 555 0100",
     "skills": ["python", "fastapi"], "do_not_contact": False, "recent_contributions": 4},
    {"name": "@SUM(1)", "primary_email": None, "primary_phone": None, "skills": [], "do_not_contact": True},
]


def test_sanitize_formula_injection():
    for bad in ("=1+1", "+cmd", "-2+3", "@SUM(A1)", "\tx", "\rx", "|calc"):
        assert sanitize_cell(bad).startswith("'")
    assert sanitize_cell("Ada") == "Ada"
    assert sanitize_cell(None) == ""
    assert sanitize_cell(True) == "Yes"
    assert sanitize_cell(5) == 5
    assert sanitize_cell(["a", "b"]) == "a, b"


def test_normalize_columns():
    assert normalize_columns(["name", "bogus"]) == ["name"]
    assert normalize_columns([])[0] == "name"


def test_csv(tmp_path):
    p = tmp_path / "x.csv"
    cols = ["name", "primary_email", "primary_phone", "skills"]
    write_csv(p, ROWS, cols)
    rows = list(csv.reader(p.open(encoding="utf-8-sig")))
    assert rows[0] == [EXPORT_COLUMNS[c] for c in cols]
    assert rows[1][0].startswith("'=") and rows[1][2] == "'+1 555 0100" and rows[1][3] == "python, fastapi"
    assert rows[2][1] == ""


def test_xlsx_never_contains_formulas(tmp_path):
    p = tmp_path / "x.xlsx"
    write_xlsx(p, ROWS, ["name", "primary_email", "recent_contributions", "do_not_contact"])
    ws = load_workbook(p).active
    assert ws["A2"].data_type == "s" and ws["A2"].value.startswith("'=")
    assert ws["A3"].value.startswith("'@")
    assert ws["C2"].value == 4
    assert ws["D3"].value == "Yes"
    for row in ws.iter_rows():
        for cell in row:
            assert cell.data_type != "f"
