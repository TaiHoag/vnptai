# Modality: Tabular Workbooks, CSV & Encoding Hygiene

- **Inspect before editing (`xlsx-dump` schema)**: Run `python3 /tmp/work/extract.py xlsx-dump <path>` (pure stdlib; pre-extracted JSON is in `/tmp/work/extracted/*.xlsx.json`). Each row exposes BOTH **`row["cols"]["A"]`** (column-letter keyed — prefer this!) and `row["cells"]["A2"]`.
- **Mandatory OOXML editing via `xlsx-patch` / `xlsx-create`** (NEVER hand-edit `.xlsx` with `zipfile` + `xml.etree`/`sharedStrings` or round-trip via CSV):
  - **Template-preserve (default)**: Save edits as `{"D5": val, ...}` or `{"Sheet1": {"D5": val, ...}}` to `/tmp/work/updates.json` and run:
    `python3 /tmp/work/extract.py xlsx-patch <src.xlsx> <dst.xlsx> --updates-json @/tmp/work/updates.json`
    (preserves styles, formulas, and untouched sheets; never overwrite `<dst>` with LibreOffice `--convert-to xlsx`).
  - **From-scratch multi-sheet workbook**: Save `{"Sheet1": [[...], ...], ...}` (or `[{"name": "...", "rows": [...], "col_widths": {"A": 20}}]`) to `/tmp/work/spec.json` and run:
    `python3 /tmp/work/extract.py xlsx-create <dst.xlsx> --spec-file /tmp/work/spec.json`
    (or import `from _ooxml import create_xlsx` directly inside `/tmp/work/solver.py`; LibreOffice automatically recalculates cached formula values).
- **Formula & format checks**: Verify zero `#REF!`, `#NAME?`, `#VALUE!`, `#DIV/0!`, `#N/A`, `#NUM!`, or `Err:` errors. Check numeric vs string types, plain integer currency formatting when specified, duplicate keys, and `YYYY-MM-DD` dates.
- **Encoding normalization**: For legacy non-UTF-8 inputs (BOMs, mojibake `\ufffd`/C1 chars), inspect raw bytes via `python3 /tmp/work/extract.py hex-dump <path>` and decode via explicit lookup/codec tables in Python (never hand-rewrite diacritics). Output CSV/JSON as UTF-8 matching the exact required header order.
