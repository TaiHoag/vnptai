# Stage 1 Summary — Task & Benchmark Grounding

**Goal:** Map every rule, task type, tool, limit, and grading formula of VNPT AI Hackathon 2026 (Track 2) before touching harness code.

## What Was Evaluated
- Official kit docs, CLI (`track2`), submission validator, **LLM API v1.2** (`24/12/2026`), **Round 2 Private Test Submission Guideline v1.0**, and **106-task EDA report**.
- All **6 graded example tasks** (all `Easy` tier, with real verifier scripts).
- All **100 public tasks** across 6 business domains (`d1`–`d6`, 37 families; `34 Easy / 35 Medium / 31 Hard`).

## The 100 Public Tasks (4 Setups)
- **Web / ERP / Mail (`BIZ_HTTP` — 39 tasks):** Accessed over HTTP with a session cookie across **4 different UI skins**.
- **Local Data & Docs (`CLI_DATA` — 38 tasks):** Spreadsheets, PDFs, receipts/OCR, logs, backups, PII, and configs.
- **Native Desktop GUI (`GUI_X11` — 12 tasks):** Apps on a virtual screen (`:99`). **8 of these have no `/app/output` files** — graded only via in-app Save.
- **Browser Desktop (`GUI_HTTP` — 11 tasks):** Virtual Chromium desktop where the backend & policy PDFs are network-isolated (must be read via screenshots).

## Hard Limits (Round 1 v1.2 & Round 2 Private Test)
- **Time:** `600s` per task (`setup()` has a separate `360s` timeout; timeouts are never retried; Round 2 has **no BTC reruns** for `429`/`5xx`/disconnect).
- **Round 1 Quota (API v1.2 §3.8):** **`150M tokens/day`** + **`200K TPM` / `20 RPM`** shared across 3 models in a **6:5:4 split** (`V Flash`: `80K TPM / 60M/day`, `128K` ctx; `V Swift`: `66.7K TPM / 50M/day`, `64K` ctx; `V Pro`: `53.3K TPM / 40M/day`, `64K` ctx). Wait until the next minute on `429`.
- **Round 2 Per-Task Quota & Sandbox:** **`30 RPM` / `300K TPM` / `5` concurrent requests** per task (isolated); **`VNPTAI_MODELS` starts with `v-flash`**; `--read-only` root FS (`uid 65534`, `2 vCPU`, `4 GB RAM` incl. `/tmp` & `/work`); **task container has NO internet (NO PyPI, NO Debian!)** — bundle extra packages in the harness image and push via `upload_file`/`upload_dir`.
- **Submission:**
  - *Round 1:* Max `200 MB` zip, `5` uploads/day (keep-best), zero leaked secrets, `trajectory.json` required.
  - *Round 2:* **31/12/2026 (`00:00–23:59`)**, max `3` uploads (**only last counts**), Google Drive direct links + SHA-256 for `code.zip` (`<= 1 GB`, matching image `WORKDIR` file-for-file + `submission.json` + `bao_cao_ky_thuat.pdf <= 5p`) & `image.tar.gz` (`<= 2 GB`, `linux/amd64`, Python 3.12, `harbor==0.27.0`). **Token efficiency (`điểm hiệu quả token`)** counts successful gateway responses only.

## How Scoring Works
$$\text{Reward} = \text{Gate} \times (0.5 \times \text{Partial} + 0.5 \times \text{FullBonus})$$
- **Hard Gate (`0` or `1`):** Editing any original input file, touching out-of-scope DB records, or sending extra emails/rows drops the whole task to **0.0**.
- **Full Bonus (`0` or `1`):** Missing even **1** required check forfeits the `0.50` bonus (capping the score `< 0.50`).
- **GUI Anti-Cheat (Round 2):** GUI tasks **must only be solved via the screen** (screenshots + mouse/keyboard); bypassing UI causes disqualification (even post-run).

## Key Takeaways
1. Treat **all 7 input folders** (`/app/files`, `chia_se`, `logs`, `backup`, `config`, `ho_so`, `du_lieu_cu`) as strictly read-only.
2. Never hardcode web routes (4 skins), model ordering (`v-flash` is index 0 in Round 2!), or assume `/app/output` is always non-empty (8 GUI viewer tasks).
3. Base container has `libreoffice`, Poppler PDF tools, `xdotool`, and ImageMagick — **no** `openpyxl`, `pandas`, or `PIL`; in Round 2, **no PyPI/Debian** exists in task containers, so bundle needed wheels in the harness image.

---
*Full technical spec for agents: [STAGE1_TASK_BENCHMARK_GROUNDING.md](../agent_spec/STAGE1_TASK_BENCHMARK_GROUNDING.md)*
