# Skill: Legacy Vietnamese Encodings & Data Migration (`d3`)

- Legacy exports in `/app/du_lieu_cu/` may use `TCVN3`, `VNI-Windows`, `VISCII`, or `CP1258`.
- **Always** extract the exact hex-to-Unicode mapping tables from `/app/files/bang_ma_chuyen_doi.pdf` (using `pdftotext -layout` or `pdfplumber` in Python) and implement decoding purely in Python. Never guess or hand-rewrite Vietnamese diacritics.
- Inspect raw bytes (`data[:200].hex()`) of every source file to detect encoding signatures accurately before decoding.
- Read `/app/files/huong_dan_chuyen_doi.txt` and `/app/files/quy_che_chot_so.pdf` completely for row-rejection rules, reason codes, deduplication priority, and cutoff-date adjustment rules (`phieu_hieu_chinh.csv` + `so_duyet.csv`).
- Track original 1-based line numbers (header = line 1) per source file for `dong_loai` in `/app/output/answer.json`. Adjustments (`phieu_hieu_chinh`) are NOT listed in `dong_loai`.
- Verify `/app/output/data_import.csv` is UTF-8, matches exact header columns of `/app/files/mau_nhap.csv`, uses `YYYY-MM-DD` dates, and contains zero duplicate keys or rejected rows.
- Do **not** create, edit, or delete any file in `/app/du_lieu_cu/` or `/app/files/`.
