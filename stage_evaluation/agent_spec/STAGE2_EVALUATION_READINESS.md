# Stage 2: Evaluation Readiness & Pre-Run Validation — VNPT AI Hackathon 2026 (Track 2)

> **Purpose**: Self-contained, zero-prior-context technical audit of **Stage 2 (Evaluation Readiness)** under the **E-T-C-L-O-V-G** Agent Harness Engineering taxonomy. Before an agent takes its first action, the harness and evaluation stack must validate that **(1) Environment, (2) Tools, (3) Context State, (4) Permission Boundaries, (5) Budget Constraints, and (6) Evaluators** are correctly initialized so that any downstream failure is cleanly attributable to the agent rather than a broken or misconfigured setup.
>
> **Prerequisite / Companion**: See [STAGE1_TASK_BENCHMARK_GROUNDING.md](STAGE1_TASK_BENCHMARK_GROUNDING.md) for the complete Stage 1 specification of all 6 example tasks and all 100 public tasks (37 families, 4 topologies).
>
> **Scope of this audit (read-only)**: Evaluates both **(A) Committee / Organizer Readiness Layer** (`kit/track2/`, Docker Compose, Harbor 0.27.0) and **(B) Current Harness Readiness Layer** (`kit/vnpt_harness/` v2.0.0) against all 100 public tasks and real local trial trajectories (`kit/jobs/`). No source code was modified.

---

## 1. Executive Summary: Readiness Scorecard & Attribution Risk

| Stage 2 Readiness Pillar | Organizer Layer (`track2` + Harbor) | Current Harness (`vnpt_harness` v2.0.0) | Quantified Failure / Misattribution Risk Across 100 Public Tasks |
|---|---|---|---|
| **1. Environment Readiness** | Strong in R1 (`track2 doctor`, `mtime`, `CHECKSUMS.json`, compose `healthcheck`). **Round 2 (§6.1–§6.2) adds hardened sandbox**: `--read-only` root FS except `/tmp` (1 GB), `/work` (1 GB, `HOME`), `self.logs_dir`; `uid 65534`; `2 vCPU / 4 GB RAM`; **zero internet in BOTH harness & task containers (NO PyPI, NO Debian!)**. | **Partial / Brittle**: `prober.py` swallows probe errors silently, misses 5 input dirs, checks `/etc/hosts` instead of Docker DNS, and never verifies HTTP/GUI/X11 liveness; static script uploads also run inside `run()` instead of `setup()`. Needs Round 2 `--read-only` / `uid 65534` / offline-bundling verification. | **20/100** tasks missing primary input dir hashes; **12/100** `GUI_X11` tasks lack `.san_sang` / window readiness wait; **12/100** large tasks (27–52 files) risk 20s probe timeout; **100% of Round 2 tasks** fail any on-demand `pip install`/`apt-get`! |
| **2. Tools Readiness** | Strong: pinned `track2-env-base`, R1 PyPI/Debian allowlist (R2: offline via `upload_file`/`upload_dir`), gateway `/models`. **Round 2 (§6.1)**: `VNPTAI_MODELS` starts with **`v-flash`** (`model_connection.model_id = v-flash`); proxy accepts ONLY `POST /v1/chat/completions` & `GET /v1/models`. | **Partial**: uploads 4 scripts & probes installed modules/CLIs, **but** never validates `VNPTAI_MODELS` tier completeness/order, never checks `base_url`/`api_key` non-empty, and never checks tool availability before dispatching (`import`/`xdotool`/`pdftotext`/`libreoffice`). | Silent model-tier collapse or **wrong default model in Round 2 (`v-flash` vs `v-swift`)**; `trajectory.tool_definitions` freezes at read-only tools and never reflects `run_shell_commit`. |
| **3. Context State Readiness** | Strong: clean fresh container per trial; Harbor initializes `AgentContext` + `logs_dir`. | **Fragile (Proven 0.000 Crash)**: initializes 3-zone prompt, `state.json`, Step 1 `trajectory.json`, and `<=2` skills, **but** `load_bookmark` has no per-line char cap, `ContextOverflowError` retries silently without logging, and `policy_docs` misses `GUI_HTTP` + non-PDF/TXT docs. | **Proven root cause** of two `0.000` runs (`2026-12-24__14-27-17` & `2026-12-25__10-20-17` — 8m38s unlogged overflow loop!); **11/100** `GUI_HTTP` tasks have zero `/app/files` policy docs pre-loaded. |
| **4. Permission Boundaries** | Strong: R1 Docker `allowlist`, `internal: true` backend on `GUI_HTTP`, `no-network` separate verifier. **Round 2 (§6.1–§6.2, §9)**: `--read-only`, `uid 65534`, `--cap-drop ALL`, `--security-opt no-new-privileges`, **strict GUI screen-only rule (bypass = disqualification even post-run)**, `code.zip` vs image file-parity check. | **Partial / Leaky**: `_INPUT_WRITE_RE` only guards `/app/files` and `/app/du_lieu_cu`; gate retry exhaustion unlocks `run_shell_commit` with **no** `_READONLY_BLOCK_RE`; Stage 6 repair regex blocks *reading* `/app/files/`. | **20/100** tasks have E3-verified input dirs (`/app/chia_se`, `/app/logs`, `/app/backup`, `/app/config`, `/app/ho_so`) completely unguarded by `_INPUT_WRITE_RE`! Any harness write outside `/tmp`, `/work`, `self.logs_dir` crashes with `EROFS` in Round 2. |
| **5. Budget Constraints** | **R1 (PDF v1.2 §3.8)**: `600s` timeout, **`200K TPM` + `20 RPM` + `150M tokens/day`** in **6:5:4 split** (`Flash 80K/60M`, `Swift 66.7K/50M`, `Pro 53.3K/40M`), `200 MB` zip, `INFRA_RETRIES=2`. **R2 (§6.3)**: per-task **`30 RPM` + `300K TPM` + `5 concurrent`**, **NO BTC reruns** (`429`/`5xx`/disconnect/timeout), **token efficiency score** on successful calls only. | **Misaligned**: `max_tokens_budget = 1_500_000` per trial (burns daily `v-pro` 40M / `v-swift` 50M / 150M caps fast & ruins R2 token efficiency); no per-minute `429` next-minute backoff or `<= 5` concurrency limiter; no per-stage or GUI-critic token cap; `request_timeout_sec` can leave `<45s` for Stage 6. | Pro-heavy concurrent runs hit R1 `53.3K TPM` / `40M/day` ceiling first; rapid SDK `429` retries fail inside the same minute; in Round 2, unhandled `429`/`5xx` kills the task permanently (no BTC reruns!). |
| **6. Evaluators / Verifiers Readiness** | Strong: separate `track2-verifier-base`, `verifier.collect` after stopping `main`, `btc_checks` E1/E2/E3 gates. | **Significant Gaps**: Stage 6 `post_audit.py` fails on empty `/app/output`, doesn't verify cached formula values on from-scratch `.xlsx` outputs, has zero read-back or schema checks, and Stage 5 fails open on JSON/exec error. | **8/100** `GUI_X11` viewer tasks guaranteed false-fail in Stage 6 (`NO_OUTPUT_FILES`); **11/100** Excel output tasks (**2** `d2.bang-cong-luong` explicitly requiring saved cached values + **9** verified via LibreOffice recalc) have cached-value / formula-recalc verification gaps. |

---

## 2. Pillar-by-Pillar Deep Inspection

### Pillar 1: Environment Readiness

#### A. What the Organizer Stack Validates Before Trial Start
1. **Host & Kit Readiness (`kit/track2/cli.py:doctor`)**:
   - Verifies exact `harbor==0.27.0`, running Docker daemon, `docker compose`, `docker buildx` (required for `allowlist` egress filtering), free disk >= `30 GB` (`MIN_FREE_GB`), pulls all 5 pinned base images from `IMAGES.txt`, validates `RELEASE` & public task count, and calls `GET <base_url>/models` to confirm gateway auth and every model in `VNPTAI_MODELS`.
2. **Task Checksum Integrity (`kit/track2/integrity.py`)**:
   - Deletes OS/Python junk (`.DS_Store`, `Thumbs.db`, `desktop.ini`, `._*`, `__pycache__`) and verifies every task's `dirhash(..., "sha256")` against `kit/CHECKSUMS.json`. Stops immediately if any task was modified.
3. **BuildKit Context Reproducibility (`kit/track2/mtime.py`)**:
   - Deterministically sets every task file's `mtime` from content SHA-256 (`pin_mtimes`) before Harbor builds Docker images, preventing Docker BuildKit from silently reusing same-name/same-size files from a previous task's `environment/` folder.
4. **Container & Sidecar Healthchecks (`docker-compose.yaml`)**:
   - `BIZ_HTTP` (`shop`/`mail`/`erp`): `main` waits (`depends_on: condition: service_healthy`) until TCP port `8080` accepts connections (retries: 30 × 1s).
   - `GUI_HTTP` (`desktop` + `biz`): `desktop` waits for `biz:8080`, runs `/task/setup.sh` (launches Chromium pre-logged-in via `/auth?token=...&next=...`, waits up to 20s for visible Chromium window + `sleep 2`), and exposes `http://127.0.0.1:8000/healthz` (retries: 60 × 1s). `main` waits for `desktop` healthy.
   - `GUI_X11` (`main` + `gui`): **WEAKEST ORGANIZER HEALTHCHECK!** `main` only has `depends_on: gui: condition: service_started` (NO healthcheck!). `main` starts `Xvfb :99`, sleeps 1s, touches `/tmp/.X11-unix/.san_sang`, and `gui` polls for `.san_sang` before launching its Tk/Qt/Py app onto `:99`. There is **no guarantee** the GUI app window has actually finished painting before `BaseAgent.setup()`/`run()` starts!
5. **Pre-Agent Env Error Attribution (`kit/track2/cli.py:ENV_ERRORS`)**:
   - `track2 batch resume` distinguishes environment-start failures (`RuntimeError`, `EnvironmentStartTimeoutError`, `HealthcheckError`, `OSError` when `result.json` has `environment_setup` but **no** `agent_setup`) from harness failures (any error after `agent_setup`).

#### B. What `vnpt_harness` Currently Validates (and Misses)
Files: [agent.py](kit/vnpt_harness/agent.py#L469-L563), [prober.py](kit/vnpt_harness/stages/prober.py#L84-L123), [container_scripts.py](kit/vnpt_harness/stages/container_scripts.py#L6-L372)

- **What works**:
  - `setup()` creates `/tmp/work/{extracted,bookmarks,gui,recalc,solvers}` and `/app/output`.
  - `PROBE_SCRIPT` backs up `/app/.session` and `/app/.gui_token` to `/tmp/work/*.bak` before the agent can accidentally overwrite them.
  - Detects `GUI_HTTP` (via `/app/.gui_token` or `http://gui.local:8000/v1/screenshot`), `GUI_X11` (via `/tmp/.X11-unix/X99` or `ps aux` `Xvfb :99`), `BIZ_HTTP`, or `CLI_DATA`.
- **Critical Environment Readiness Gaps**:
  1. **Missing 5 of 7 Input Directories in Baseline Inventory & Hashing** ([container_scripts.py](kit/vnpt_harness/stages/container_scripts.py#L325-L327)): `PROBE_SCRIPT` only inventories & SHA-256 hashes `/app/files` and `/app/du_lieu_cu`. It **completely ignores** `/app/chia_se` (7 tasks), `/app/logs` (4 tasks), `/app/backup` (3 tasks), `/app/config` (3 tasks), and `/app/ho_so` (3 tasks) — **20/100 public tasks** start without an E3 input-integrity baseline!
  2. **Broken Host Detection (`detect_hosts`)** ([container_scripts.py](kit/vnpt_harness/stages/container_scripts.py#L58-L66)): Reads only `/etc/hosts` for `shop.local`, `mail.local`, `erp.local`, `gui.local`. In Docker Compose, service aliases resolve via Docker's embedded DNS (`127.0.0.11`), NOT `/etc/hosts` — so `manifest.hosts` can return `[]` even when services are alive! Should probe DNS (`socket.getaddrinfo`) + HTTP reachability.
  3. **Silent Probe Failure & Aggressive 20s Timeout** ([prober.py](kit/vnpt_harness/stages/prober.py#L97-L110)): `run_prober()` executes `python3 /tmp/work/probe.py` with `timeout_sec=20` and **never checks `res.return_code` or empty `raw`**. On large tasks with 30–52 PDFs/PNGs (`d3.phan-tich-nhat-ky`, `d3.ra-soat-du-lieu-ca-nhan`, `d3.khoi-phuc-sao-luu`), `pdftotext` + `pdfinfo` + `sha256` across 50 files can exceed 20s → probe fails silently → agent starts with empty `EnvManifest(topology="CLI_DATA", input_hash_count=0)`!
  4. **Zero Liveness Verification for Sidecars & Auth**:
     - `BIZ_HTTP`: Never verifies `/app/.session` is non-empty or that a redirect-following `GET` to every distinct `.local` URL in `instruction.md` resolves to a `2xx` non-`/login` page (not `401`/`403`/redirect-to-`/login`/connection refused).
     - `GUI_HTTP`: `check_gui_http()` returns `True` solely because `/app/.gui_token` exists, without checking `http://gui.local:8000/healthz` or `GET /v1/screenshot` with Bearer auth (and note its fallback `urlopen` omits the `Authorization` header!).
     - `GUI_X11`: Never waits for `/tmp/.X11-unix/.san_sang` or verifies a non-blank window has rendered on `DISPLAY=:99` before the agent starts (`gui` sidecar only uses `condition: service_started`).
  5. **Static Helper Uploads Run Inside `run()` Instead of `setup()` (Split Carefully!)**: `upload_container_helpers` + `probe.py` currently run at the start of `run()` (consuming ~5.6s of the 600s agent budget, observed in `2026-12-25__10-20-17`).
     - **Important Trap**: Do **NOT** blindly move `probe.py` or liveness checks into `BaseAgent.setup()`: (a) `setup(self, environment)` does **not** receive `instruction: str`, so it cannot extract `<prompt_url>` for `BIZ_HTTP` liveness or derive `expects_output_files`; and (b) `track2 batch resume` (`kit/track2/cli.py:env_failures`) only retries `ENV_ERRORS` when `environment_setup` exists and `agent_setup` does **not** — any unhandled exception inside `setup()` is classified as a harness bug and **never retried**.
     - **Safer split**: keep `setup()` limited to fault-tolerant, instruction-independent prep (creating `/tmp/work/*` & uploading the 4 static helper scripts), and run `probe.py` + instruction-dependent liveness/readiness checks at the start of `run()` right after writing Step 1 of `trajectory.json`.

---

### Pillar 2: Tools Readiness

#### A. What `vnpt_harness` Currently Initializes
- **Container helper scripts uploaded** (`prober.py:84-93`): `/tmp/work/probe.py`, `/tmp/work/extract_helpers.py`, `/tmp/work/gui_driver.py`, `/tmp/work/post_audit.py` via `upload_text` (prefers `env.upload_file`, falls back to 24 KB chunked base64).
- **Container capability inventory** (`container_scripts.py:359-367`): Checks 9 Python modules (`openpyxl`, `pandas`, `pdfplumber`, `pypdf`, `fitz`, `PIL`, `pytesseract`, `cv2`, `bs4`) and 10 CLI tools (`pdftotext`, `pdftoppm`, `pdfinfo`, `libreoffice`, `soffice`, `xdotool`, `import`, `curl`, `tesseract`, `unzip`).
- **Model dispatcher** (`dispatcher.py:130-154`, `245-315`): Maps `VNPTAI_MODELS` into `v-flash`, `v-swift`, `v-pro`; builds `AsyncOpenAI(..., timeout=90.0, max_retries=0)` with custom local jittered retries for `429`/`503`/`APITimeoutError`/`APIConnectionError`/`500` and maps `APITimeoutError` → `APIConnectionError` and `503` → `ServiceUnavailableError` for Harbor's exact-name `INFRA_ERRORS` matcher. Validates `reasoning_effort` for `tier == "v-pro"`.
- **Large-command protection** (`container_io.py:67-78`): `exec_safe` offloads shell commands `> 60 KB` to `/tmp/work/_cmd.sh` to avoid Linux `E2BIG`/`ARG_MAX`.

#### B. Critical Tools Readiness Gaps
1. **Silent Model-Tier Collapse & Payload-Compatibility Gaps** ([dispatcher.py](kit/vnpt_harness/control_plane/dispatcher.py#L76-L90), [L163-L214](kit/vnpt_harness/control_plane/dispatcher.py#L163-L214)):
   - `_resolve_model_map` silently maps any missing tier (`v-flash`, `v-swift`, `v-pro`) to `default_model_id` with **zero warning or assertion**. If `VNPTAI_MODELS` is unset or misformatted, `v-pro` critic calls and `v-flash` 128K overflow routing silently run on `v-swift` (64K), causing unexpected 400 overflows or weak critiques that look like agent reasoning bugs!
   - Furthermore, because `build_request_kwargs` keys off logical `tier` rather than resolved `model_id`, a collapsed tier can send `reasoning_effort` to `v-swift` or `chat_template_kwargs` to `v-pro` (triggering an ambiguous gateway HTTP `500`), and `build_request_kwargs` never asserts that index 0 is the sole `system` message with **zero** image content (`image_url` / `data:image/`).
2. **No Pre-Run Credential / Endpoint Validation** ([agent.py](kit/vnpt_harness/agent.py#L517-L532)): `run()` reads `base_url` and `api_key` without asserting they are non-empty before entering the loop.
3. **Unverified Container Tool Dependencies**:
   - `capabilities` is printed into the manifest JSON, **but the harness itself never checks it**!
   - If `PIL` is missing, `gui_driver.py` silently returns un-annotated raw images with `width=0, height=0` (`container_scripts.py:725-726`), breaking coordinate grounding (`ground_target` looks for red/blue ruler lines that aren't drawn!).
   - If `import` and `scrot` are both missing on `GUI_X11`, `gui_driver.py` crashes only *mid-run* on the first `gui_observe`.
   - `extract_helpers.py` has **no `.docx` extractor** (despite `.docx` files appearing in `d3.don-thu-muc-chung` and `d3.ra-soat-du-lieu-ca-nhan`) and **no `.xml` / `.tar.gz` / `.gz` helper**.
4. **Non-Atomic `upload_text` Failure Mode** ([container_io.py](kit/vnpt_harness/control_plane/container_io.py#L46-L61)): If `env.upload_file` raises an exception (e.g., container path permissions), there is no fallback to `_upload_chunked_via_exec`; it aborts immediately. Also `env.exec` in `prober.py` / `gate.py` is called directly rather than checking non-zero exit codes.
5. **Stale Tool Definitions in ATIF Trajectory** ([agent.py](kit/vnpt_harness/agent.py#L553)): `trajectory.tool_definitions` is initialized once with `commit_unlocked=False` (`run_shell_readonly`) and never updated to include `run_shell_commit` or `patch_output_shell` (Stage 6).
6. **Harbor `options_model` Warning**: Every run logs `Agent 'vnpt-track2-harness' does not declare an options_model; leftover kwargs are ignored` (seen in `kit/jobs/*/job.log`). Harmless today, but prevents passing validated `--ak` options cleanly.

---

### Pillar 3: Context State Readiness

#### A. What `vnpt_harness` Currently Initializes
- **3-Zone Prompt Architecture** (`memory.py:194-230`):
  - **Zone 1**: Single `system` message (index 0, never contains images) + `pinned_task_block` (task instruction, compact manifest, up to 12K chars of `policy_docs`, up to 4K chars of `xlsx_docs`).
  - **Zone 2**: Authoritative Delta State JSON (`/tmp/work/state.json`: `confirmed_rules`, `ruled_out`, `extracted_files`, `items_status`, `commits`, `bookmarks`) + dynamic `CONTROL NOTICE`.
  - **Zone 3**: Sliding window (`window_turns=8`, shrinks down to `4` on `ContextOverflowError`), keeping `assistant(tool_calls)` paired with `tool` replies and evicting base64 images from all turns older than the latest turn.
- **Step 1 Trajectory Initialization** (`agent.py:540`): Immediately flushes Step 1 (`source="user"`) to `self.logs_dir/trajectory.json` atomically (`tmp` + `os.replace`) so `trajectory.json` exists even on early failure.
- **Skill Selection Cap** (`prober.py:42-81`): Selects at most **2** skill cards by score (`gui_desktop: 100`, `biz_http: 90`, `vn_encoding: 85`, `excel_calc: 80`, `invoice_ocr: 70`).

#### B. Critical Context State Readiness Gaps (Including Proven `0.000` Root Cause!)
1. **PROVEN BUG — Unbounded Tool Returns (`load_bookmark`) + Missing Context-Overflow Circuit Breaker**:
   - **Real Evidence (`kit/jobs/2026-12-25__10-20-17` & `2026-12-24__14-27-17`)**: On `d1.tra-cuu-doanh-so.s0001`, Step 6 fetched `/admin/orders` (large minified HTML on **one single line**), which `store_observation()` offloaded to bookmark `obs_001`. At Step 7 (`03:20:46Z`), the agent called `load_bookmark(obs_001, 1, 120)`. Because [memory.py:165-187](kit/vnpt_harness/control_plane/memory.py#L165-L187) caps only **line count** (`<= 300 lines`) and has **ZERO character cap**, `load_bookmark` injected the **entire multi-hundred-KB minified HTML line** verbatim into `raw_history`!
   - **Deeper Structural Vulnerability (`agent.py:547-568`)**: `ContextOverflowError` only calls `memory.shrink_window()` (`8 -> 6 -> 4`), **never trims/compacts the most recent turn**, has **no per-turn circuit breaker**, and writes **nothing to `trajectory.json`**. Meanwhile `_select_loop_tier` uses raw `approx_chars` without a Vietnamese-aware token estimator (`len(text) / 2.5..3.0` + `~2,000 tokens/image` + `max_tokens` + tool schemas vs `64K`/`128K`). So `ContextOverflowError` fired on **every single step** for **8 minutes 38 seconds** (`03:20:46Z` → `03:29:24Z`), completely unlogged, until `FINALIZE` kicked in at 510s and exited with `/app/output` empty (`reward: 0.0`)!
   - **Attribution Trap**: `result.json` showed `exc=None`, `n_input_tokens=29,787`, `reward=0.0` — making a **Context State Readiness defect** look like a slow/dumb agent!
2. **Unbounded `Zone 2` Delta State Growth** ([memory.py](kit/vnpt_harness/control_plane/memory.py#L207-L209)): `self.state` (`confirmed_rules`, `commits`, `bookmarks`, `items_status`) is injected verbatim on every turn with **no size cap**. On tasks with 30–50 items (`d3.don-thu-muc-chung`, `d3.ra-soat-du-lieu-ca-nhan`, `d5.ho-so-du-thau`), `state.json` can bloat every turn's prompt tokens.
3. **Policy Pre-Extraction Blind Spots** ([container_scripts.py](kit/vnpt_harness/stages/container_scripts.py#L160-L206)):
   - `extract_policy_docs` only scans `.pdf` and `.txt` inside `/app/files/` (capped at 12K/doc, 30K total; manifest preview capped at 6K/doc, 14K total).
   - **11/100 `GUI_HTTP` tasks** have **no `/app/files/` at all** — policy PDFs live inside Chromium on `biz`!
   - `d3.phan-tich-nhat-ky` has **15+ PDFs + 10+ PNGs** in `/app/files/` → the 14K manifest cap truncates or drops critical PDFs without flagging *which* files were skipped.
   - Non-PDF/TXT policy or reference files (`.csv`, `.docx`, `.md`, `.json`) are omitted from `policy_docs`.
4. **Skill Selection Gaps Across 37 Public Families** ([prober.py](kit/vnpt_harness/stages/prober.py#L42-L81)):
   - Only 5 skills exist (`gui_desktop`, `biz_http`, `vn_encoding`, `excel_calc`, `invoice_ocr`), designed around the 6 example tasks.
   - Public `d3` sysadmin tasks (`d3.don-thu-muc-chung`, `d3.khoi-phuc-sao-luu`, `d3.phan-tich-nhat-ky`, `d3.ra-soat-du-lieu-ca-nhan`, `d3.sua-cau-hinh` — **17 tasks**) have **no sysadmin/log/backup/PII/config skill** and often trigger `invoice_ocr.md` solely because they contain `.png` rule tables.
   - Because `detect_hosts()` misses Docker DNS, `BIZ_HTTP` skill selection relies solely on `/app/.session` existence (which works for all 39 `BIZ_HTTP` tasks, but fails if a future task uses token/no-cookie HTTP).
5. **Double Consecutive `user` Messages in Zone 1 + Zone 2** ([memory.py](kit/vnpt_harness/control_plane/memory.py#L202-L212)): `build_messages` emits `[system, user(pinned_task_block), user(zone2), ...]`. While OpenAI-compatible endpoints usually accept consecutive `user` messages, strict chat templates (like vLLM/Qwen templates behind `chat_template_kwargs`) can behave suboptimally compared to merging Zone 1 + Zone 2 or interleaving cleanly.

---

### Pillar 4: Permission Boundaries Readiness

#### A. What the Organizer Enforces at Container Level
- `network_mode = "allowlist"` on all 100 public tasks (`pypi.org`, `files.pythonhosted.org`, `deb.debian.org` + task-specific `.local` aliases only).
- `GUI_HTTP` (11 tasks): `biz` sidecar is placed on `networks: backend: internal: true` and excluded from `main`'s `allowed_hosts`, enforcing that `main` **must** act through `gui.local:8000` (which logs every action to `/out/action_log.jsonl`).
- `GUI_X11` (12 tasks): `gui` sidecar runs with `network_mode: none` and does not share `/data` with `main`, enforcing interaction strictly over X11 `DISPLAY=:99`.
- Separate verifier runs with `network_mode = "no-network"`.

#### B. What `vnpt_harness` Enforces — and Every Boundary Leak Found
Files: [agent.py](kit/vnpt_harness/agent.py#L42-L67), [agent.py](kit/vnpt_harness/agent.py#L642-L667), [agent.py](kit/vnpt_harness/agent.py#L760-L768), [gate.py](kit/vnpt_harness/stages/gate.py#L68-L123), [gui_engine.py](kit/vnpt_harness/stages/gui_engine.py#L17-L57), [post_audit.py](kit/vnpt_harness/stages/post_audit.py#L17-L20)

1. **HIGH — `_INPUT_WRITE_RE` Leaves 20/100 Public Tasks' E3 Input Directories Unguarded (and Regex Alone Is Not a Hard Boundary)**:
   - `_INPUT_WRITE_RE` only matches `/app/(files|du_lieu_cu|.session|.gui_token)`.
   - It does **NOT** protect `/app/chia_se` (7 tasks), `/app/logs` (4 tasks), `/app/backup` (3 tasks), `/app/config` (3 tasks), or `/app/ho_so` (3 tasks) — ALL of which are collected in `task.toml` for E3 immutability gates!
   - Even when expanded, regex over arbitrary shell commands catches accidental `cp`/`mv`/`rm`/`>`, **not** Python scripts (`python3 -c` / heredocs using `open()`, `pathlib.Path(...).write_text()`, `shutil.move()`, `os.remove()`, `os.rename()`), `tar -C /app/...`, or relative paths after `cd /app/<input_dir>`. And because `main` runs as `root` and `chmod` risks E3 metadata checks (see Stage 1 §5 #2), regex must be paired with a read-only HTTP helper and post-step E3 stat verification.
2. **HIGH — Stage 5 Gate Retry Exhaustion Drops Mutation Boundary Completely** ([agent.py](kit/vnpt_harness/agent.py#L648-L657), [L760-L768](kit/vnpt_harness/agent.py#L760-L768)):
   - When `gate_retries` runs out (or `< 90s` remain), `commit_unlocked` becomes `True` so the agent can write safe `/app/output/*` — **but `run_shell_commit` does NOT enforce `_READONLY_BLOCK_RE`**! A rejected read-only or out-of-scope plan can still execute `curl -X POST` or `/mail/send` and trigger an E1 hard-gate 0.
3. **MEDIUM — Stage 6 Repair Regex (`_FORBIDDEN_REPAIR_RE`) Is Simultaneously Too Broad and Too Narrow** ([post_audit.py](kit/vnpt_harness/stages/post_audit.py#L17-L20)):
   - **Too broad**: Matches `/app/files/` anywhere in the command, blocking **read-only** inspection of `/app/files/*` during repair! Confirmed live in `kit/jobs/2026-12-25__10-20-17` Steps #9 and #12 (`BLOCKED: Repair loop is forbidden...`).
   - **Too narrow**: Misses `requests.post`, `httpx.post`, `curl -d` / `--data`, `/app/.session`, `/app/.gui_token`, and the 5 other input dirs (`/app/chia_se`, `/app/logs`, `/app/backup`, `/app/config`, `/app/ho_so`).
4. **MEDIUM — `_READONLY_BLOCK_RE` Bypassable in Read-Only Phase**:
   - Blocks `curl -X POST/-d/-F`, `/mail/send`, `method="POST"`, `gui_driver.py act`.
   - Misses `urllib.request.urlopen(Request(url, data=...))` (which implicitly sends `POST` when `data=` is passed without `method=`), `requests.post(...)`, `http.client.HTTPConnection.request("POST", ...)`, and direct `xdotool` commands on `DISPLAY=:99`!
5. **MEDIUM — `gui_act_reversible` Modal Guard Never Receives `modal_active=True`**:
   - `is_irreversible(..., modal_active: bool = False)` ([gui_engine.py:42-57](kit/vnpt_harness/stages/gui_engine.py#L42-L57)) has a safety rule blocking `Enter`/`Return`/`Space` when `modal_active=True`, **but `act_reversible()` ([gui_engine.py:206](kit/vnpt_harness/stages/gui_engine.py#L206)) never passes `modal_active`** — so that guard is dead code in production!

---

### Pillar 5: Budget Constraints Readiness

#### A. Hard Benchmark Limits (from Organizer Code, PDF v1.2 §3.8 & Round 2 Guideline §6.1–§6.3)
- **Wall-clock**: `600s` per trial (`agent.timeout_sec = 600.0` for 100/100 tasks & Round 2 `task.toml`); timeouts are **never** retried.
- **Round 1 Token & Rate Quotas (PDF v1.2 §3.2 & §3.8)**:
  - **200,000 TPM** and **20 RPM** shared across all 3 models & parallel `-n` trials (reset every minute).
  - **150,000,000 (150M) tokens/day (TPD)** shared across all 3 models, split **6:5:4** when using all 3 models: **V Flash `80K TPM / 60M/day`**, **V Swift `66.7K TPM / 50M/day`**, **V Pro `53.3K TPM / 40M/day`**.
  - On `429`, PDF v1.2 §3.8 specifically notes that the OpenAI SDK only waits a few seconds (often still inside the exhausted minute) — the harness should catch `RateLimitError` and wait until the next minute.
- **Round 2 Per-Task Quotas & Scoring (Submission Guideline §6.3)**:
  - **Per-task isolated quota** (NOT shared across tasks): **30 RPM**, **300,000 TPM**, and **5 concurrent requests**, shared across all 3 models within that task (exceeding any, including concurrency > 5, returns `429`).
  - **NO BTC reruns** for gateway errors (`429`, `5xx`, disconnect) or timeouts — retry/wait time counts inside the task's max time!
  - **Token efficiency score (`điểm hiệu quả token`)**: counted from **successful gateway responses only** (`429`, `5xx`, disconnect calls are not charged).
- **Round 1 Artifact Zip / Round 2 Container & Artifacts**:
  - Round 1: **200 MB max** (`MAX_ZIP_BYTES = 200 * 10**6`); Harbor retries `INFRA_ERRORS` up to `2` times automatically (`ServiceUnavailableError`, `InternalServerError`, `APIConnectionError`, `RateLimitError`).
  - Round 2: `code.zip <= 1 GB`, `image.tar.gz <= 2 GB`; harness container limited to **`2 vCPU`**, **`4 GB RAM`** (including `/tmp` [1 GB] and `/work` [1 GB, `HOME`]).

#### B. Current Harness Budget Configuration (`governor.py` & `dispatcher.py`) — Gaps Found
1. **HIGH — Per-Trial Token Cap (`1,500,000`) Equals Entire 150M Team Quota Across 100 Tasks** ([governor.py:32](kit/vnpt_harness/control_plane/governor.py#L32)):
   - `max_tokens_budget = 1_500_000` per trial × 100 tasks = **150M tokens** in a single batch — leaving **zero** quota for pilot testing, debugging, or a second batch!
   - A realistic per-trial safety cap for public batches should be calibrated from pilot telemetry (e.g., `250K–400K` soft warn / hard cap, with separate tracking of cached vs uncached tokens).
2. **MEDIUM — `FINALIZE` Exit Jumps Straight to Stage 6 Without Allowing One Final Commit Flush** ([agent.py:567-570](kit/vnpt_harness/agent.py#L567-L570)):
   - At `elapsed >= 510s` (`FINALIZE`, 90s remaining) or `token_budget_exceeded()`, the main loop executes `break` immediately! If the agent hasn't written `/app/output/*` yet, it relies entirely on Stage 6's `run_bounded_repair` (which is forbidden from running external commits or reading `/app/files/`) instead of letting the agent flush staged outputs from `/tmp/work/`.
3. **MEDIUM — GUI Multi-Item Cost Explosion**:
   - Each `gui_act_commit` runs `v-pro` (`low`, `max_tokens=8192`) for grounding + `v-pro` (`medium`, `max_tokens=8192`) for the inline critic. On a 15-item approval task (`d1.duyet-phieu-chi-gui`, `d2.duyet-chi-quy`, `d6.duyet-nghi-phep`, `d6.han-muc-cong-no`), that is **30 `v-pro` calls** (plus `gui_observe` vision calls after every navigation step) — high risk of hitting the 600s timeout or burning >500K tokens on a single trial.
   - `gui_act_commit` does **not** check or consume `governor.gate_retries`, so a rejected GUI action can loop without budget cap.
4. **MEDIUM — Unlogged Token & Latency Spend in Sub-Calls**:
   - Sub-calls inside `inspect_image`, `gui_observe` (vision summary), `ground_target`, and `PreCommitGate` DO add tokens to `governor`, **but do NOT emit individual steps to `trajectory.json`**. Thus `trajectory.json`'s `final_metrics.total_prompt_tokens` **under-reports** actual token spend relative to `AgentContext` and gateway billing! (Makes post-run token attribution inaccurate.)
5. **MEDIUM — `429` Minute-Boundary Backoff, Daily Quota vs. Transient Split & Round 2 Concurrency Cap Missing** ([dispatcher.py:276-291](kit/vnpt_harness/control_plane/dispatcher.py#L276-L291)):
   - `dispatcher.py` runs custom local retries (`max_retries=0` on `AsyncOpenAI`), which helps absorb brief concurrent `track2 batch run` spikes without burning Harbor's `INFRA_RETRIES=2` whole-trial retries — **however**, (a) on HTTP `429` it does not align sleep to the **next minute boundary** (PDF v1.2 §3.8) or separate per-minute `200K TPM / 20 RPM` throttling from daily `150M / 60M / 50M / 40M` key exhaustion; (b) it enforces **no `<= 5` concurrent-request semaphore** per task (required in Round 2 §6.3, where >5 concurrent requests trigger `429` with **no BTC reruns**); and (c) in Round 2, re-raising `RateLimitError` / `ServiceUnavailableError` terminates the task permanently with 0 score instead of retrying cleanly in-process within the remaining task clock.
6. **LOW-MEDIUM — `track2 submit pack` Secret Redaction & 200 MB Cap Safety** ([trajectory.py](kit/vnpt_harness/control_plane/trajectory.py#L63-L71), [L205-L213](kit/vnpt_harness/control_plane/trajectory.py#L205-L213)):
   - `TrajectoryLogger` already scrubs `data:image/...;base64,...`, `self._api_key`, and truncates observations (`8K`), messages (`12K`), and reasoning (`6K`), keeping `trajectory.json` compact and protecting against `api_key` leaks in `trajectory.json`.
   - **Gaps**: It does **not** also register/redact container auth tokens (`/app/.session`, `/app/.gui_token`) if printed in shell output/tracebacks, and there is **no** soft `logs_dir` total-size guard (`< 1.8 MB/trial` target to leave safe headroom under `track2 submit pack`'s `200 MB / 100 tasks` zip cap).

---

### Pillar 6: Evaluators & Verifiers Readiness

#### A. Organizer Verifier Architecture (Observed in `task.toml` + Example `tests/`)
- Runs in a **separate container** (`track2-verifier-base`, `network_mode = "no-network"`, `timeout = 120s` or `180s`).
- Harbor stops `main` first (`Stopping main service before sidecar evidence collection`), then executes `[[verifier.collect]]` hooks inside sidecars (`shop`/`mail`/`erp`/`biz`/`gui`/`desktop`), then copies listed `artifacts` into the verifier container and runs `tests/test.sh`.
- Uses `btc_checks.Grader` (`g.check` + binary `g.gate` across E1 DB diffs, E2 output files/formats, E3 input byte-integrity) and `btc_sheet.grade` (LibreOffice formula recalculation).
- **Key telemetry from `kit/jobs/2026-12-25__10-20-17`**: Verifier outputs `{"reward": 0.0, "p": 0.0, "f": 0, "g": 1}` where `g=1` indicates all hard gates passed (`khong_tac_dong_phu` + `policy intact`), while `p=0.0` / `f=0` indicates 0 checks passed (because `/app/output/answer.json` was missing).

#### B. Current Harness Self-Evaluators (`gate.py` & `post_audit.py`) — Readiness Gaps
1. **HIGH — Stage 6 False-Failure on 8/100 `GUI_X11` Viewer Tasks** ([container_scripts.py:1066-1071](kit/vnpt_harness/stages/container_scripts.py#L1066-L1071)):
   - `audit_outputs()` fails unconditionally with `NO_OUTPUT_FILES: /app/output is empty`.
   - On `d4.doi-chieu-nhap-kho`, `d4.xem-bao-cao`, `d4.xem-hop-dong`, and `d4.xem-tim-hoa-don` (**8 public tasks**), `task.toml` does NOT even collect `/app/output` — the prompt explicitly says *"không cần ghi file nào vào `/app/output/`"*. Stage 6 will false-fail and trigger 2 wasted `v-pro` repair attempts.
2. **HIGH — Stage 6 `audit_xlsx` Never Verifies Cached Values on From-Scratch Workbooks (and Must NOT Blindly Overwrite In-Place Templates)** ([container_scripts.py:1020-1035](kit/vnpt_harness/stages/container_scripts.py#L1020-L1035)):
   - `audit_xlsx` recalculates into `/tmp/work/recalc/<name>.xlsx` and checks *that* copy for `#REF!`/`#VALUE!` errors, never checking whether `/app/output/<name>.xlsx` itself stores cached values. On from-scratch workbooks like `d2.bang-cong-luong` (`bang_luong.xlsx`), which explicitly require cached values in the saved file, formulas written via `openpyxl` without cached values pass Stage 6 silently.
   - **Important Trap**: Do **NOT** blindly copy LibreOffice `--convert-to xlsx` output back over in-place template workbooks (`/app/output/data.xlsx` on `d2.cong-theo-thang`, `d2.dien-gia-tri`, `d2.max-theo-nhom`, `d2.tach-thanh-dong`). LibreOffice does not round-trip Excel templates losslessly (it can alter XML internals, merged-cell boundaries, date serial formats, or untouched cells) and can trip `btc_sheet.grade`'s untouched-cell gate (`khong_sua_o_ngoai_vung`).
3. **HIGH — Stage 5 `check_inputs_intact` and `_load_container_grounding` Fail Open** ([gate.py:168-180](kit/vnpt_harness/stages/gate.py#L168-L180)):
   - JSON parse failure or exec exception silently returns `None` / `({}, "")`, allowing the critic to approve blindly without policy docs, solver code, or verified input integrity.
4. **MEDIUM — Stage 5 & 6 Lack Commit-Fidelity and Topology-Scoped Read-Back Verification**:
   - Stage 5 checks the agent's *claimed* `action_plan.json` before commit; Stage 6 checks only *syntax* (valid JSON, equal CSV columns, no Excel formula errors). Neither enforces topology-scoped post-commit verification:
     - `BIZ_HTTP` (**39 tasks**): HTTP `GET` read-back via `shop.local`/`mail.local`/`erp.local` confirming mutations actually committed (e.g., sent email count, `in_reply_to`, order/voucher status).
     - `GUI_HTTP` (**11 tasks**) & `GUI_X11` (**12 tasks**): `main` has no direct DB/HTTP access to the sidecar, so read-back must be **visual confirmation** (post-action screenshot check verifying the approved/saved UI state before closing out the item/trial).
     - `CLI_DATA` (**38 tasks**): File-based schema/value/encoding verification on `/app/output/*` (expected filenames, JSON schema keys, CSV headers, no-header rule on `d4.tra-danh-sach`, `key=value` format on `d4.trich-cong-van`, legacy encoding / UTF-8 NFC checks, and match against approved `action_plan.json` values).
5. **MEDIUM — Stage 6 `post_audit.py` Input Check Also Misses the 5 Non-`/app/files` Input Dirs** ([container_scripts.py:954-959](kit/vnpt_harness/stages/container_scripts.py#L954-L959)):
   - Matches `PROBE_SCRIPT`'s blind spot: only re-hashes `/app/files` and `/app/du_lieu_cu`, never verifying `/app/chia_se`, `/app/logs`, `/app/backup`, `/app/config`, `/app/ho_so`.
6. **MEDIUM — Unit Test Suite (`kit/tests/test_vnpt_harness.py`) Coverage & Offline Slowness**:
   - 17 unit tests pass, but: (a) they take ~65s offline because LiteLLM attempts cost-map HTTP fetches on import, (b) none test the minified-HTML `load_bookmark` overflow bug, (c) none test the 5 extra public input directories (`/app/chia_se`, etc.), (d) none test `GUI_X11` empty-`/app/output` tasks, and (e) none test `GUI_HTTP` internal-backend policy discovery.

---

## 3. Failure-Attribution Matrix (How to Distinguish Setup vs Harness vs Agent Failures)

When a trial fails (`reward < 1.0` or exception), use this Stage 2 diagnostic table to attribute root cause accurately:

| Observable Symptom | Likely Attribution Layer | Exact Diagnostic Evidence to Check |
|---|---|---|
| `result.json` has `environment_setup`, NO `agent_setup`, `exception_type` in `ENV_ERRORS` | **Evaluation Setup (Docker/Host)** — retryable via `track2 batch resume` | `trial/result.json` `exception_info`, `job.log`, Docker daemon/disk space. |
| `exception_type` in `INFRA_ERRORS` (`ServiceUnavailableError`, `InternalServerError`, `APIConnectionError`, `RateLimitError`) | **Gateway Infrastructure** — auto-retried `<=2x` by Harbor | `trial/result.json`, last step of `trajectory.json` (`stage="infra_error"`). |
| `reward=0.0`, `g=1`, `exc=None`, `steps` small (e.g. 10–17), large wall-clock gap between two consecutive steps in `trajectory.json` | **Harness Context Readiness Bug** (e.g., `load_bookmark` single-line overflow loop!) | Step timestamp gaps in `trajectory.json` (`#7 -> #8` = 8m38s in `2026-12-25__10-20-17`). |
| `reward=0.0`, `g=0` (hard gate failed), `p > 0` | **Permission Boundary / Scope / E3 Integrity Failure** | Verifier `reward.json` gate name (`khong_tac_dong_phu`, `du_lieu_goc_nguyen_ven`, `khong_dong_thua`). |
| `probe` step reports `topology=CLI_DATA, inputs=0` on a `BIZ_HTTP`/`GUI`/`d3` task | **Harness Environment Prober Failure** (timeout or missing input dir) | Step 2 `stage="probe"` message in `trajectory.json`. |
| `trajectory.json` `final_metrics` tokens << `result.json` `AgentContext` tokens | **Telemetry / Attribution Gap** (unlogged `v-pro` critic, grounder, or `inspect_image` calls) | Compare `trajectory.json:final_metrics` vs `trial/result.json:agent_result`. |
| `track2 submit pack` rejects batch | **Submission / Packing Readiness Failure** | Secret leak scan (`find_secret`), `>200 MB` zip, duplicate trial per task, or modified `task_checksum`. |

---

## 4. Recommended Stage 2 Readiness Contract (Pre-Flight Checklist for Next Iteration)

Before any agent reasoning turn begins — keeping `BaseAgent.setup()` strictly to fault-tolerant, instruction-independent prep (directories + static script uploads, never raising unhandled exceptions because `agent_setup` disables `ENV_ERRORS` retries) and running instruction-dependent validation in a Stage 2 pre-flight gate at the start of `run()` (after Step 1 of `trajectory.json` is written) — the harness should enforce and log a structured **Readiness Report** into Step 2 of `trajectory.json`:

1. **Environment Pre-Flight**:
   - Discover & SHA-256 baseline **all** non-output directories under `/app` (`/app/files`, `/app/du_lieu_cu`, `/app/chia_se`, `/app/logs`, `/app/backup`, `/app/config`, `/app/ho_so`, plus `/app/.session` and `/app/.gui_token` backups).
   - Resolve sidecar hosts via **Docker DNS (`socket.getaddrinfo`)** + live HTTP health probe:
     - `GUI_HTTP`: `GET /healthz` (plus authenticated `GET /v1/status` or `GET /v1/screenshot` with Bearer token from `/app/.gui_token`).
     - `BIZ_HTTP`: probe **every distinct `.local` URL** in `instruction.md` (covering the 9 `d5` tasks referencing both `shop.local` and `mail.local`) with `/app/.session` cookie, **following `302` redirects** (e.g., `/admin` → `/admin/orders`, `/mail` → `/mail/inbox`), and confirm the final status is `2xx` **and** the final URL is not `/login` (catches expired/invalid cookies even when `/login` returns `200`).
   - On `GUI_X11`, poll up to **20s** at `0.5s` intervals (0 overhead when ready in ~2s; absorbs parallel Docker contention during `track2 batch run`) for: (a) `/tmp/.X11-unix/X99` and `/tmp/.X11-unix/.san_sang`, (b) a mapped visible client window (`DISPLAY=:99 xdotool search --onlyvisible --name "."`), and (c) non-uniform framebuffer pixels (via pre-installed ImageMagick `convert <png> -format "%[fx:standard_deviation]" info:` > 0 or stdlib fallback — **do not** depend solely on `PIL.ImageStat`, because `Pillow` is not pre-installed in `track2-env-base`).
   - Raise/log explicitly if `probe.py` exits non-zero or times out (increase timeout or bound per-file PDF extraction to avoid 20s timeouts on 50-file tasks).
2. **Tools, Model & Gateway Payload Pre-Flight**:
   - Hard-assert `bool(base_url)`, `bool(api_key)`, and that at least 1 model exists (`VNPTAI_MODELS` or `self.model_connection.model_id`). For Round 2 slug resilience, do **not** hard-crash if a tier slug changes slightly: match tiers flexibly (`flash`/`swift`/`pro` suffix/substring), log the exact resolved `tier -> model_id` mapping in Step 2 of `trajectory.json`, and emit an explicit `tier_collapse_warning` flag (with missing tiers) whenever any tier falls back instead of collapsing silently.
   - Enforce a **gateway payload-compatibility invariant** in `dispatcher.py` keyed on the *resolved* model ID (to prevent ambiguous HTTP `500`s): strip `chat_template_kwargs` for `v-pro`, validate `reasoning_effort in {None, "low", "medium", "xhigh"}` for `v-pro`, and assert index 0 is the sole `system` message with **no** image content (`image_url` / `data:image/`).
   - Verify required container tools for the detected topology (`import`/`convert`/`xdotool` on `GUI_X11`; `convert` or `PIL` on `GUI_HTTP`; `pdftotext`/`libreoffice` on doc/Excel tasks) and log degraded modes explicitly.
3. **Context State Pre-Flight & Overflow Defense (Generalized Beyond `load_bookmark`)**:
   - Enforce a hard **character cap** (e.g., `<= 8,000 chars`) on **every** tool return entering `raw_history` (including `load_bookmark` regardless of line length), offloading any excess to bookmarks so no single minified HTML line or stdout dump can blow the 64K window.
   - Add a **Vietnamese-aware pre-call token estimator** (`len(text) / 2.5` to `3.0` — Vietnamese UTF-8 diacritics tokenize denser than English's ~4 chars/token — plus `~2,000 tokens/image` + tool schemas + `max_tokens`) checked against the active model's exact window (`64K` for `v-swift`/`v-pro`, `128K` for `v-flash`) *before* dispatch.
   - Add a **circuit breaker on `ContextOverflowError`**: compact the offending latest tool message in `raw_history` to a short bookmark stub, cap retries at **max 2 per turn**, and log every overflow event (plus every `inspect_image`, `ground_target`, and `PreCommitGate` LLM call) as an explicit step in `trajectory.json` so there are zero silent time/token black holes.
   - Cap `Zone 2` serialized `state.json` size and surface explicit truncation notices when `policy_docs` exceeds the inline budget.
4. **Permission Boundary Pre-Flight (Defense-in-Depth Without Unsafe `chmod`)**:
   - **Layer 1 — Dynamic Regex Tripwire**: Dynamically derive all read-only `/app/*` input dirs from the probe manifest (never hardcode 2 dirs) for `_INPUT_WRITE_RE` and `post_audit.py`. Expand `_READONLY_BLOCK_RE` / `_INPUT_WRITE_RE` to also catch `xdotool`, `requests.post`, `httpx.post`, `data=` (implicit `urllib` POST), `shutil.move`, `os.remove`, `os.rename`, and `cd /app/<input_dir>`. Keep `_READONLY_BLOCK_RE` enforced even after Stage 5 gate retries are exhausted (use a separate `safe_output_only` mode rather than full `commit_unlocked`), and fix `_FORBIDDEN_REPAIR_RE` so repair can *read* inputs without *writing* them.
   - **Layer 2 — Read-Only HTTP Helper**: Provide a `GET`-only helper in `extract_helpers.py` (reads `/app/.session` read-only) so the agent has no need to hand-roll `curl`/`urllib` during read-only exploration.
   - **Layer 3 — Post-Step Fast E3 Integrity Check**: Run a fast stat check (`size` + `mtime_ns` + file-set against the Stage 2 baseline, escalating to SHA-256 only on mismatch) immediately after `run_shell_readonly` / `run_shell_commit` so any accidental input mutation is caught and attributed to the exact step that caused it. Never run `chmod`/`chattr` on input directories.
   - Wire `modal_active` detection into `gui_engine.py:act_reversible()`.
   - Extend `TrajectoryLogger` secret redaction (which already scrubs `api_key`) at Stage 2 probe time with any detected `/app/.session` and `/app/.gui_token` values so exact secret substrings are scrubbed from all logged text/tracebacks before writing `trajectory.json` (guaranteeing `pack.find_secret()` never rejects a finished 100-task batch).
5. **Budget, Concurrency & Retry-Split Pre-Flight (Round 1 v1.2 + Round 2 §6.3)**:
   - Lower default per-trial `max_tokens_budget` (e.g., `350_000`–`500_000` with soft warning at 70%) so a 100-task batch stays safely within Round 1's **daily 150M / per-model `60M:50M:40M`** budget AND maximizes Round 2's **token efficiency score (`điểm hiệu quả token`)**.
   - Add an in-process **concurrency semaphore (`<= 5` concurrent LLM calls per task)** for Round 2 §6.3, **next-minute-aligned backoff on `HTTP 429`** (PDF v1.2 §3.8), and keep robust bounded local retries for `429`/`5xx`/`APIConnectionError`/`APITimeoutError` (critical in Round 2 where **BTC never reruns failed tasks**, while in Round 1 aborting fast on daily/permanent quota exhaustion instead of burning `INFRA_RETRIES=2` whole-trial retries).
   - Reserve an explicit `FINALIZE` output-flush turn (instead of instant `break` at 510s), cap inline GUI critic retries/spend in `governor`, and add a soft `logs_dir` size guard (`< 1.8 MB/trial` target for Round 1's `200 MB` zip cap, plus keeping `/tmp` + `/work` writes well below Round 2's `1 GB` tmpfs / `4 GB RAM` cap).
6. **Evaluator Pre-Flight**:
   - Derive `expects_output_files` from topology + instruction (so the 8 `GUI_X11` viewer tasks do NOT false-fail Stage 6 with `NO_OUTPUT_FILES`). Keep `post_audit.py`'s recursive regular-file check (`rglob("*")` / `os.walk` with `is_file()`, never `len(os.listdir("/app/output")) > 0`) so pre-created empty subdirectories (`/app/output/khoi_phuc`, `/app/output/han_che`, `/app/output/config`, `/app/output/ho_so_du_thau`) never falsely pass a non-empty check.
   - Split `audit_xlsx` behavior by workbook type (detected via whether `/app/files/<name>` exists):
     - **From-scratch workbooks** (`d2.bang-cong-luong` → `bang_luong.xlsx`, `d4.tong-theo-cua-hang` → `bang_ke.xlsx`): prefer writing computed numeric values directly in Python (no formulas needed), or flag/copy back LibreOffice-recalculated values only on these non-template outputs when formulas lack cached values.
     - **In-place template workbooks** (`d2.*` editing `/app/files/data.xlsx`): keep `audit_xlsx` strictly **read-only** on the `/tmp/work/recalc/` copy to check for `#REF!`/`#VALUE!`/`#NAME?` errors; **never** overwrite `/app/output/data.xlsx` with LibreOffice output unless every untouched cell is diffed and verified identical first.
   - Make Stage 5 `check_inputs_intact` and `_load_container_grounding` fail closed (or retry once) on errors instead of failing open.
   - Make Stage 6 **read-back verification explicit by topology** (covering all `39 + 11 + 12 + 38 = 100` public tasks):
     - **`BIZ_HTTP` (39 tasks)**: HTTP `GET` read-back via `shop.local`/`mail.local`/`erp.local` (verify sent email count, `in_reply_to`, and order/voucher/ticket status).
     - **`GUI_HTTP` (11 tasks) & `GUI_X11` (12 tasks)**: `main` has no direct DB/HTTP access to sidecars, so enforce **visual confirmation** (post-action screenshot read-back verifying the committed UI state before closing out each item/trial) — and ensure **100% screen-only GUI interaction** (Round 2 §6.2 & §9 anti-cheat rule).
     - **`CLI_DATA` (38 tasks)**: File-based schema, value, and encoding/NFC verification on `/app/output/*`.
7. **Round 2 (Private Test) Container & Packaging Pre-Flight (Submission Guideline §2–§7)**:
   - **Hardened Import Self-Check (§7)**: Run BTC's exact container check (`docker run --rm --network none --read-only --user 65534:65534 --tmpfs /tmp:size=1g --tmpfs /work:size=1g -e HOME=/work --cap-drop ALL --security-opt no-new-privileges --memory 4g --cpus 2 -e LITELLM_LOCAL_MODEL_COST_MAP=True --entrypoint python <img:tag> -c "..."` + `docker image inspect -f '{{.Architecture}} {{.Config.WorkingDir}}' <img:tag>`) and verify `OK 3.12.x harbor 0.27.0` + `amd64 <WORKDIR>`.
   - **`VNPTAI_MODELS` Order Check (§6.1)**: Test harness tier resolution with `VNPTAI_MODELS=vnptai-hackathon-2026/v-flash,vnptai-hackathon-2026/v-swift,vnptai-hackathon-2026/v-pro` (`model_connection.model_id = v-flash`) to prove the harness still selects `v-pro`/`v-swift`/`v-flash` as intended.
   - **Offline Dependency & Read-Only FS Check (§6.1–§6.2)**: Verify zero harness writes outside `/tmp`, `/work`, and `self.logs_dir`; verify all task-container helper packages (e.g., `openpyxl` if needed) are pre-bundled in the image and uploaded via `upload_file`/`upload_dir` with zero PyPI/Debian access; verify only `POST /v1/chat/completions` and `GET /v1/models` gateway paths are called.
   - **Artifact Parity & Secret Hygiene (§2–§5, §8–§9)**: Verify `code.zip` (`<= 1 GB`) matches image `WORKDIR` harness package **file-for-file**, contains `submission.json`, `Dockerfile`, `requirements.txt`/`pyproject.toml` (`harbor==0.27.0`), `README.md`, and `bao_cao_ky_thuat.pdf` (`<= 5` pages), contains **zero secrets or team credentials files**, `image.tar.gz` (`<= 2 GB`) has exactly 1 image with valid name (not `btc-*`, `doi/*`, `python`, `ubuntu`) and no `VOLUME`, and `sha256sum` matches the shared Google Drive files.

---

## 5. Verified Environment Baseline (Live Test Results — 0 LLM Tokens)

Executed live on **2026-12-25** with **zero `/chat/completions` calls**, **no modifications** to `kit/track2.json`, `kit/CHECKSUMS.json`, or `kit/tasks/`, and full cleanup of all disposable containers and temporary job folders (`/tmp/stage2_oracle_jobs`, `/tmp/stage2_smoke_jobs`).

### Test 1 — Organizer Stack & Gateway Health (`track2 doctor`)
- **Result**: **PASS** (exit code `0`).
- **Checks**: `harbor==0.27.0`, Docker daemon running, `docker compose` OK, `docker buildx` OK, free disk **`950.6 GB`** (>= `30 GB`), all **5 pinned base images** present, `100` public tasks intact against `CHECKSUMS.json`, gateway `https://api.genai.vnpt.vn/llm/v1` reachable (`/models` only, 0 tokens).
- **Models served**: `vnptai-hackathon-2026/v-swift`, `vnptai-hackathon-2026/v-flash`, `vnptai-hackathon-2026/v-pro`.

### Test 2 — Ground-Truth Container Inventory (`track2-env-base` + `track2-verifier-base`)
- **`track2-env-base`** (`sha256:3737df3e...`):
  - User / cwd / Python: `root`, `/app`, `Python 3.12.16`.
  - Installed Python packages (`pip list`): **only** `greenlet 3.5.6`, `pip 25.0.1`, `playwright 1.65.2` (no `openpyxl`, `pandas`, `Pillow`, `pypdf`, `pymupdf`, `python-docx`, `bs4`, `requests`).
  - Pre-installed CLI tools: `/usr/bin/libreoffice`, `/usr/bin/soffice`, `/usr/bin/pdftotext`, `/usr/bin/pdfimages`, `/usr/bin/pdftoppm`, `/usr/bin/pdfinfo`, `/usr/bin/xdotool`, `/usr/bin/import`, `/usr/bin/convert`, `/usr/bin/curl`, `/usr/bin/jq`, `/usr/bin/unzip`, `/usr/bin/tar`, `/usr/bin/gzip`.
  - **MISSING** CLI tools: `tesseract`, `scrot`, `xwininfo`.
- **`track2-verifier-base`** (`sha256:3e849538...`, `/opt/btc/btc_checks` & `/opt/btc/btc_sheet`):
  - **`Grader.result()`**: `required=True` does **NOT** zero the whole task — it sets `f = int(all(c['score'] == 1.0 for c in required))`, clearing only the `0.5 * f` bonus (`reward = round(g * (0.5 * p + 0.5 * f), 4)`). Only failing a `g.gate(...)` sets `g = 0` and zeroes the task.
  - **`load_tree()` / `tree_changed()` / `inputs_intact()`**: compare **NFC-normalized relative path + SHA-256 of file bytes only** (do not hash POSIX permissions or mtimes — though `chmod`/`chattr` on input dirs remains unsafe practice for copy-then-edit workflows and does not block `root`).

### Test 3 — End-to-End Oracle Verification (`kit/tasks/examples/`, 6/6)
- **Result**: **PASS — 6/6 scored `reward = 1.0` (`p = 1.0, f = 1, g = 1, exc = None`)** in `1m 51s` (`-n 2`).
  - `d1.tra-cuu-doanh-so.s0001`: `{'reward': 1.0, 'p': 1.0, 'f': 1, 'g': 1}`
  - `d2.tra-nhieu-ma.s0004`: `{'reward': 1.0, 'p': 1.0, 'f': 1, 'g': 1}` (LibreOffice `btc_sheet.grade` verified)
  - `d3.chuyen-du-lieu-cu.s0004`: `{'reward': 1.0, 'p': 1.0, 'f': 1, 'g': 1}`
  - `d4.tong-tien-hoa-don.s0008`: `{'reward': 1.0, 'p': 1.0, 'f': 1, 'g': 1}`
  - `d5.xep-lich-phong-van.s0001`: `{'reward': 1.0, 'p': 1.0, 'f': 1, 'g': 1}`
  - `d6.huy-doi-don.s0002`: `{'reward': 1.0, 'p': 1.0, 'f': 1, 'g': 1}`

### Test 4 — Uncovered Topology Smoke Checks (Zero-LLM Read-Only Agent)
- **4A — `GUI_HTTP` (`d1.duyet-phieu-chi-gui.s0104`, 44s)**: **PASS**
  - `GET http://gui.local:8000/healthz`: `200 {"ok": true}`.
  - `GET /v1/status` (Bearer token): `200` (`steps=0, elapsed_sec=0.0, width=1280, height=720, window="Phiếu chi · Duyệt phiếu chi Đông Đô - Chromium"`).
  - `GET /v1/screenshot` (Bearer token): `200 image/png`, `124,319` bytes, `1280×720`, non-blank (`stddev=0.296617` via `convert`).
  - `internal: true` isolation verified: `erp.local`, `biz.local`, `mail.local`, and `shop.local` all fail DNS resolution (`gaierror: [Errno -2] Name or service not known`) and TCP `8080` from `main`.
  - **Confirmed Pillar 1 `/etc/hosts` bug**: `gui_local_in_etc_hosts = false`, while `socket.getaddrinfo("gui.local", 8000)` resolved to `["172.23.0.3"]`.
- **4B — `GUI_X11` (`d2.duyet-chi-quy.s0100`, 17s)**: **PASS** (and **empirically confirmed the startup race!**)
  - `xdotool` (`/usr/bin/xdotool`, `rc=0`), `import` (`/usr/bin/import`, `rc=0`), `convert` (`/usr/bin/convert`) all functional.
  - Measured readiness timings from start of `run()` (0.25s poll): `t_san_sang = 0.0s`, **`t_window_mapped = 0.523s`** (poll 3 — window was NOT mapped yet when `run()` began!), `t_nonblank_frame = 0.642s`.
  - Captured frame: `1280×800`, `47,749` bytes, non-blank (`stddev=0.327494`), `window_ids=["2097196"]`.
- **4C — `BIZ_HTTP` dual-host (`d5.doi-chieu-ba-ben.s0100`, 24s)**: **PASS**
  - **Confirmed Pillar 1 `/etc/hosts` bug**: both `shop.local` and `mail.local` have `in_etc_hosts = false`, while Docker DNS resolves **both** to the same sidecar IP `["172.20.0.3"]`. `erp.local` is unresolvable (not allowlisted).
  - `/app/.session` exists & non-empty. Redirect-following `GET` to `http://shop.local:8080/quan-ly`, `http://shop.local:8080/`, and `http://mail.local:8080/` all returned HTTP `200`, `bounced_to_login = false`, `3,244` bytes.

### Test 5 — Harbor `0.27.0` & `track2 submit pack` Mechanics (Source Inspection)
1. **`INFRA_RETRIES` matching**: `ExceptionInfo.from_exception` stores `exception_type = type(e).__name__`, and `RetryConfig.is_retryable` performs exact string membership (`exception_type in self.include_exceptions`, NOT `isinstance`). Thus `APITimeoutError` and HTTP `503` `APIStatusError` do **not** auto-retry unless remapped to `APIConnectionError` / `ServiceUnavailableError`. `default_retry_exclusions()` includes `AgentTimeoutError`, `BudgetExceededError`, `CancelledError`, `BadRequestError`, `AuthenticationError`, `ContextLengthExceededError`, etc.
2. **Retry container teardown**: `Trial._finalize()` calls `self.agent_environment.stop(delete=self.config.environment.delete)` (in Docker with `delete=True`: `docker compose down --rmi local --volumes --remove-orphans`), then `TrialQueue._execute_trial_with_retries` runs `shutil.rmtree(trial.paths.trial_dir)` and creates a brand-new `Trial.create()` with fresh containers and seeded DBs.
3. **`setup()` vs `run()` timeout wrapping**: **`BaseAgent.setup()` has its own separate timeout** — `BaseAgent.DEFAULT_SETUP_TIMEOUT_SEC = 360.0` (raises `AgentSetupTimeoutError`). `agent.timeout_sec = 600.0` wraps **only** `BaseAgent.run()` (raises `AgentTimeoutError`).
4. **`track2 submit pack` validation (`kit/track2/pack.py:check_job`)**: Locally checks **only** `(trial / "agent" / "trajectory.json").is_file()` (plus `config.json`, `result.json`, `job_id`, `task_checksum`, 1 trial/task, `MAX_ZIP_BYTES = 200 MB`, and `find_secret`). Full ATIF schema validation and `chatcmpl-...` response ID verification happen server-side on the portal.
