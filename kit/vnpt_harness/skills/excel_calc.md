# Skill: Excel Workbooks & LibreOffice Recalculation (`d2`)

- Inspect `/app/files/*.xlsx` using `openpyxl` (both `data_only=False` for formulas and `data_only=True` for cached values). If `openpyxl` is NOT installed, inspect the workbook directly using stdlib `zipfile` + `xml.etree.ElementTree` (`xl/workbook.xml`, `xl/sharedStrings.xml`, `xl/worksheets/sheet*.xml`) — **NEVER** round-trip via `libreoffice --convert-to xlsx output.csv` because LibreOffice renames the sheet to `output` and breaks sheet-name checks!
- When writing `/app/output/*.xlsx`, modify a copy of the original workbook in `/tmp/work/` (via `openpyxl`, or via stdlib `zipfile`+`xml.etree` patch of target cells while preserving all other XML files verbatim) and modify **only** the requested target cells.
- **If converting a CSV to XLSX via LibreOffice is unavoidable**, name the CSV file after the exact target sheet name (e.g. `Sheet1.csv` → `Sheet1`) — never `output.csv`.
- **Do NOT** change any untouched cell, alter formatting unnecessarily, rename sheets, or add extra sheets unless explicitly instructed.
- The grader recalculates formulas using **LibreOffice** before reading cell values. Both Excel formulas and computed values are accepted — prefer verified Python values when complex formulas might break in LibreOffice (e.g., avoid newer Excel-only functions like `XLOOKUP`/`TEXTJOIN` unless confirmed working).
- After saving `/app/output/*.xlsx`, Stage 6 automatically checks sheet names (via stdlib XML even without `openpyxl`) and recalculates formulas with `libreoffice --headless --convert-to xlsx`, failing on ANY `#REF!`, `#NAME?`, `#VALUE!`, `#N/A`, `#DIV/0!`, or `Err:`.
- Handle edge cases explicitly: trailing delimiters (`PRD1;`), empty lookups, duplicate codes, leading/trailing whitespace, date serialization (`datetime` vs string).
- Never modify the original workbook under `/app/files/` (copy FROM `/app/files/` TO `/tmp/work/` first).
