# Skill: Authenticated Biz HTTP & Mail (`shop.local`, `mail.local`, `erp.local`)

- Session cookie lives in `/app/.session` (format `session=...`). Send it via `-H "Cookie: $(cat /app/.session)"` on every HTTP request. **NEVER** pass `-c /app/.session` or `--cookie-jar /app/.session` to `curl` (it overwrites the session cookie with an empty Netscape jar!).
- Never assume fixed URLs or HTML column names: the web app uses 4 polymorphic skins:
  1. `mot-trang`: JSON REST API (`/api/v1/orders`, `/api/v1/refunds`, paginated with `offset`/`limit`/`nextOffset`).
  2. `co-dien`: HTML tables under `/admin/orders`, `/admin/orders/<ID>`, `/admin/refunds`.
  3. `quan-tri`: Paginated HTML under `/quan-ly/don-ban?trang=N`, `/quan-ly/don-ban/xem?ma=<ID>`, `/quan-ly/hoan-tien?trang=N`.
  4. `tab-erp`: Paginated HTML under `/erp?m=ban-hang&trang=N`, `/erp?m=ban-hang&id=<ID>`, `/erp?m=tra-hang&trang=N`.
- Always probe the landing page / HTML links first with `GET` (strictly read-only during extraction).
- Write **ONE** Python crawler script in `/tmp/work/fetch_all.py` to fetch ALL pages/emails (plus any linked PDF attachments), strip HTML cleanly (`python3 /tmp/work/extract_helpers.py html-text <file>` or `html.parser`), and dump ONE consolidated JSON under `/tmp/work/extracted/all_data.json`. **NEVER** curl emails/pages one-by-one across dozens of turns!
- Parse dates cleanly (`YYYY-MM-DD`, `DD/MM/YYYY`, `DD.MM.YYYY`) and strip non-digits for VND integers.
- For policy-gated rules (status filtering, refund timing, tie-breakers, closing dates, internal customers, gift items), compile rules from the PDF into `/tmp/work/policy_solver.py` with `assert` checks — never calculate in prose. When applying closing-date/carryover rules to refunds or adjustments, iterate over **ALL** refunds/adjustments (not only target-period orders) so prior-period late adjustments landing in the target period are included and target-period late adjustments are deferred!
- Read-only tasks: perform **zero** POST/PUT/DELETE/PATCH mutations. Missing metric → exact string `"KHONG_DU_DU_LIEU"`.
- Mail tasks (`mail.local:8080/mail`): read ALL threads, check sender authenticity rules, send **exact 1 reply** per candidate with `in_reply_to` set to the candidate's **latest** message ID.
- Never edit or delete any file under `/app/files/` or `/app/du_lieu_cu/`.
