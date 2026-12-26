# Stage 1 Summary — Task & Benchmark Grounding

**Goal:** Map every rule, task type, tool, limit, and grading formula of VNPT AI Hackathon 2026 (Track 2) before touching harness code.

## What Was Evaluated
- Official kit docs, CLI (`track2`), and submission validator.
- All **6 graded example tasks** (including real verifier scripts).
- All **100 public tasks** across 6 business domains (`d1`–`d6`, 37 families).

## The 100 Public Tasks (4 Setups)
- **Web / ERP / Mail (`BIZ_HTTP` — 39 tasks):** Accessed over HTTP with a session cookie across **4 different UI skins**.
- **Local Data & Docs (`CLI_DATA` — 38 tasks):** Spreadsheets, PDFs, receipts/OCR, logs, backups, PII, and configs.
- **Native Desktop GUI (`GUI_X11` — 12 tasks):** Apps on a virtual screen (`:99`). **8 of these have no `/app/output` files** — graded only via in-app Save.
- **Browser Desktop (`GUI_HTTP` — 11 tasks):** Virtual Chromium desktop where the backend & policy PDFs are network-isolated (must be read via screenshots).

## Hard Limits
- **Time:** 600 seconds per task (timeouts are never retried).
- **Quota:** 150M total tokens shared across 3 models (`v-flash` 128K, `v-swift` 64K, `v-pro` 64K).
- **Submission:** Max 200 MB zip, 5 uploads/day, zero leaked secrets, `trajectory.json` required.

## How Scoring Works
$$\text{Reward} = \text{Gate} \times (0.5 \times \text{Partial} + 0.5 \times \text{FullBonus})$$
- **Hard Gate (`0` or `1`):** Editing any original input file, touching out-of-scope DB records, or sending extra emails/rows drops the whole task to **0.0**.
- **Full Bonus (`0` or `1`):** Missing even **1** required check forfeits the `0.50` bonus (capping the score `< 0.50`).

## Key Takeaways
1. Treat **all 7 input folders** (`/app/files`, `chia_se`, `logs`, `backup`, `config`, `ho_so`, `du_lieu_cu`) as strictly read-only.
2. Never hardcode web routes (4 skins) or assume `/app/output` is always non-empty (8 GUI viewer tasks).
3. Base container already has `libreoffice`, Poppler PDF tools, `xdotool`, and ImageMagick — but **no** `openpyxl`, `pandas`, or `PIL`.

---
*Full technical spec for agents: [STAGE1_TASK_BENCHMARK_GROUNDING.md](../agent_spec/STAGE1_TASK_BENCHMARK_GROUNDING.md)*
