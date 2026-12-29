# Modality: Scanned Documents, Images & Visual Verification

- **Several scans or images (`>= 3`)**: pass ALL paths to one `batch_inspect_documents` call (PDFs are rendered for you). It returns verbatim transcripts and saves every page in `/tmp/work/extracted/ocr_all.txt`. Parse that file in Python; never send the same file twice. Use `inspect_image` only for pages marked FAILED or values marked `[?]`.
- **Single-page or targeted checks**: Call `inspect_image` with explicit page number for scanned/image-only PDFs or standalone images.
- **High-DPI crop-zoom**: Whenever handwriting, red stamps/seals, faint digits (`3`/`8`, `0`/`6`, `1`/`7`, `.` vs `,`), strikethroughs, signatures, or **`✓` vs `✗` checkboxes** appear — or whenever any checksum disagrees — crop-zoom the exact region (`box="x1,y1,x2,y2"`) at higher resolution with escalation enabled.
- **Digits-vs-words double-check**: For financial/legal documents, cross-check numeric totals against written-in-words amounts, tax/discount formulas, `sum(qty) == total_qty`, and `qty * unit_price == line_total` in Python. Flag cancelled/void stamps and crossed-out rows explicitly.
- **Normalization**: Follow requested currency/date formats exactly (e.g., plain integers for currency amounts without thousands separators unless requested). Do not guess unreadable digits without zooming first.
