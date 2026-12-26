# Modality: Scanned Documents, Images & Visual Verification

- **Parallel triage (`>= 3` scans/images)**: First render multi-page PDFs with `python3 /tmp/work/extract.py pdf-pages <path> --pages 1-N`, then call `batch_inspect_documents` to transcribe batches in parallel (low-cost triage pass first, escalating only ambiguous or discrepant items).
- **Single-page or targeted checks**: Call `inspect_image` with explicit page number for scanned/image-only PDFs or standalone images.
- **High-DPI crop-zoom**: Whenever handwriting, red stamps/seals, faint digits (`3`/`8`, `0`/`6`, `1`/`7`, `.` vs `,`), strikethroughs, signatures, or **`✓` vs `✗` checkboxes** appear — or whenever any checksum disagrees — crop-zoom the exact region (`box="x1,y1,x2,y2"`) at higher resolution with escalation enabled.
- **Digits-vs-words double-check**: For financial/legal documents, cross-check numeric totals against written-in-words amounts, tax/discount formulas, `sum(qty) == total_qty`, and `qty * unit_price == line_total` in Python. Flag cancelled/void stamps and crossed-out rows explicitly.
- **Normalization**: Follow requested currency/date formats exactly (e.g., plain integers for currency amounts without thousands separators unless requested). Do not guess unreadable digits without zooming first.
