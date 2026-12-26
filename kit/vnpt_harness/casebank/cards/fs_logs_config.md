# Modality: Filesystem Ops, Logs, Archives & Config Patching

- **Read-only sources**: Treat every discovered `/app/*` input directory (outside `/app/output`) as strictly read-only. Never edit, rename, delete, `chmod`, or `touch` source files.
- **Built-in extraction helpers** (prefer over ad-hoc parsers):
  - `.docx`: `python3 /tmp/work/extract.py docx-text <path>` (preserves tables, `✓`/`✗`, and flags `[STRIKETHROUGH: ...]`).
  - `.gz` / rotated logs (`.log`, `.1`, `.2`): `python3 /tmp/work/extract.py gz-read <path>` or stdlib `gzip.open` inside one Python batch script.
  - `.pdf` / `.xlsx` / `.xml`: use `extract.py` subcommands (`pdf-pages`, `xlsx-dump`, `xml-dump`, `introspect-schemas`).
- **Nested output structure**: Copy or write deliverables under `/app/output/<exact_relative_subdir>/` matching the requested directory layout and filenames. Preserve untouched config keys/comments when patching `.conf`/`.ini`/`.env`/`.service` files.
- **Chronological addendum & override precedence**: Check document dates and keywords (addendum, amendment, revision, cancellation, effective date). Sort directives chronologically and apply later authorized overrides over earlier rules; verify authority matrix or approval status before applying changes.
- **Scale & privacy**: For large file sets (`>= 10` files), write one Python script to process everything, assert `processed_count == discovered_count`, deduplicate by SHA-256 content hash when required, and never leak raw sensitive personal identifiers (ID/phone/passport) into summary JSON outputs unless explicitly requested.
