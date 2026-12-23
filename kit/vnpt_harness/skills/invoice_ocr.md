# Skill: Invoice / Document Vision OCR & Arithmetic Cross-Check (`d4`)

- Use `inspect_image` (with optional `box="x1,y1,x2,y2"` crop-zoom) to read receipts, invoices, notices, and handwritten documents.
- **First pass (`v-swift`)**: transcribe EVERY row in the item table (`stt, name, qty, unit_price, line_total`) plus header fields (`date`, `invoice_id`, `printed_total`, `tax`, `discount`).
- **Mandatory Python arithmetic cross-check** in `/tmp/work/check_invoice.py`:
  - Verify `sum(qty) == tong_so_luong`.
  - Verify `qty * unit_price == line_total` for each row and `sum(line_total) [- discount + tax] == tong_tien`.
- If ANY sum disagrees, **crop-zoom** the discrepant row(s) and total region at native 1:1 resolution and call `inspect_image` with `use_pro=True` to resolve misread digits (`3`/`8`, `0`/`6`, `1`/`7`, `.` vs `,` thousands separators).
- Format VND amounts as plain integers (e.g., `"1.250.000"` or `"1,250,000"` → `1250000`).
- Format dates exactly as requested (e.g., `dd/mm/yyyy` dropping any timestamp vs `YYYY-MM-DD`).
- Verify CSV row counts and headers strictly (no extra blank lines, duplicate rows, or trailing commentary).
