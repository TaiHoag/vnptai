# Modality: Authenticated HTTP Portals & Multi-Service Workflows

- **Start from the site digest**: Stage 1 already saved every list page, linked detail page, mail message and attachment in `/tmp/work/extracted/site_digest.txt` (see SITE DIGEST above). Read that first and fetch only what is missing. Directories and session auth are ready.
- **Built-in `extract.py` HTTP helpers** (pure stdlib, auto-normalized session cookie):
  - `python3 /tmp/work/extract.py html-fetch <url...>` — fetch 1+ HTML pages as structured JSON (`tables`, `links`, `forms`, `attachments`, `text`).
  - `python3 /tmp/work/extract.py fetch-file <url> --out <path>` — authenticated binary download with HTML/login-page rejection and magic-byte validation.
  - `python3 /tmp/work/extract.py fetch-pages --urls-json '<json_array>' --parse-html --out-dir /tmp/work/extracted/` — concurrent multi-page batch fetch.
- **Extraction & auth hygiene**: In custom Python scripts, use `_http_client.py` or stdlib `urllib.request` + `html.parser` (do not assume `requests`/`bs4`). Normalize `/app/.session` (`Cookie: session=<value>` — never double-prefix `session=session=` or pass `curl -c`/`--cookie-jar`). Assert `parsed_rows > 0` and cross-check line-item sums against list totals.
- **Multi-service & redirects**: Batch-fetch all threads and attachments across discovered services before planning mutations; track sender authenticity and latest `in_reply_to` ID. Treat HTTP `302`/`303` redirect-to-GET after POST as a **succeeded mutation** (never resend).
- **Mutations**: read-only tasks perform zero POST/PUT/DELETE/PATCH calls. Otherwise never send changes yourself: let the solver write them to `/tmp/work/mutations.json` and pass that path as `mutations_file` to `submit_action_plan` (or use one `commit_script`). The harness sends each one exactly once after approval. Take each form's action URL and field names from the fetched page (`forms`), then verify with a GET.
