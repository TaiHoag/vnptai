# Consolidated Evaluation Report — All 5 Stages (Layer V: Verification & Evaluation)

> **Project**: VNPT AI Hackathon 2026 — Track 2 ("The Builder", Release `public-100`, `harbor==0.27.0`)  
> **Harness**: `vnpt_harness` v2.0.0 (`vnpt_harness.agent:VNPTTrack2Agent`, branch `feat/vnpt-harness-v2`)  
> **Generated**: 2026-12-25 (empirical baselines from persisted trial logs in `kit/jobs/` — zero re-runs)  
> **Synced with Official Documents**: **2026-12-26** — updated for `VNPT-AI-Hackathon-2026_LLM-API-Integration_v1.2.pdf` (v1.2, 24/12/2026), `Tài_liệu_mô_tả_phương_thức_nộp_bài_Track_2_The_Builder_Vòng_2.pdf` (Round 2 Private Test Submission Guideline v1.0), and `document/eda_report.md` (106-task operational EDA).

---

## Document Sync Delta (2026-12-26 — What Changed in `document/`)

| Source Document | Key New / Updated Ground Truth | Direct Impact Across Stages 1–5 |
|---|---|---|
| **`VNPT-AI-Hackathon-2026_LLM-API-Integration_v1.2.pdf`** *(replaces v1.0)* | Added **§3.8 Hạn mức sử dụng** & updated §3.2/§3.7: Round 1 API key cap is **`200,000 TPM` + `20 RPM`** (shared across all 3 models & parallel `-n` workers) and **`150M tokens/day`** split **6:5:4**: **V Flash `80K TPM / 60M/day`**, **V Swift `66.7K TPM / 50M/day`**, **V Pro `53.3K TPM / 40M/day`**. On `429`, catch `RateLimitError` and **wait until the next minute** (OpenAI SDK's short retry lands in the same exhausted minute). | **`v-pro` (`53.3K TPM / 40M/day`) is the tightest Round 1 bottleneck** on Pro-heavy harnesses; keep dev/batch `-n` disciplined (`2`–`3`) and add next-minute `429` backoff in `dispatcher.py`. |
| **`Tài_liệu_mô_tả_phương_thức_nộp_bài_Track_2_The_Builder_Vòng_2.pdf`** *(NEW — Round 2 Private Test)* | **Window:** `31/12/2026 00:00–23:59`, max `3` submissions, **only last counts** (`code.zip <= 1 GB` + `image.tar.gz <= 2 GB` on Google Drive + SHA-256; `submission.json`, file-for-file source parity, `Dockerfile`, `requirements.txt`/`pyproject.toml` with `harbor==0.27.0`, `README.md`, `bao_cao_ky_thuat.pdf <= 5p`, zero secrets).<br>**Harness Container (§5–§6.1):** `linux/amd64`, Python 3.12, `--network none`, `--read-only` root FS (writable ONLY `/tmp` `1 GB`, `/work` `1 GB` `HOME`, `self.logs_dir`), `uid 65534`, `2 vCPU / 4 GB RAM` (incl. `/tmp`+`/work`), gateway accepts ONLY `POST /v1/chat/completions` & `GET /v1/models`, **`VNPTAI_MODELS` order starts with `v-flash`** (`model_connection.model_id == v-flash`!).<br>**Task Container (§6.2):** **NO external network at all (NO PyPI, NO Debian!)** — bundle extra tools in harness image & push via `upload_file`/`upload_dir`. **GUI tasks MUST ONLY be solved via screen** (violation = disqualification even post-run).<br>**Per-Task Quotas & Scoring (§6.3):** Isolated **`30 RPM`, `300K TPM`, `5 concurrent requests`** per task; **NO BTC reruns** on `429`/`5xx`/disconnect/timeout; **token efficiency score (`điểm hiệu quả token`)** counts **successful gateway responses only**. | Adds mandatory **Round 2 Container & Packaging Pre-Flight** (§7 hardened `uid 65534` `--read-only` self-check), offline helper bundling (`R2-1`), `<= 5` concurrency semaphore, robust in-process `429`/`5xx` retries, `v-flash`-first `VNPTAI_MODELS` test, and strict GUI screen-only compliance audit. |
| **`document/eda_report.md`** *(NEW — 106-task EDA)* | Classifies all `100` public + `6` example tasks across **7 operational types × 3 difficulty tiers** (`34 Easy / 35 Medium / 31 Hard`, `37` templates, `396` PDFs, `136` images, `60` policy PDFs, `51` state-mutating, `24` addendum/override, `19` email reply, `18` visual stamp/handwriting). **All 6 graded examples are `Easy` (`4.81–17.45`)**, while public-100 spans up to `31.78` with within-template difficulty spreads up to **`17.12`** (`d5.don-hang-b2b`, `d5.tra-cuu-bao-hanh`). | Confirms why `6/6` on examples only validates the `Easy` tier and anchors Tier 2 pilot stratification across `Medium`/`Hard` public instances. |

---

## Executive Summary

All **5 stages** of the Layer V (**Verification & Evaluation**) lifecycle are specified, cross-stage audited, and backed by live empirical baselines plus **Phase 1 (`P0-0` → `P0-6`)** implementation and verification:

- **Stage 2 Zero-Token Infrastructure Baseline:** `track2 doctor` **PASS**, **6/6 oracle runs = `1.000`** (`p=1.0, f=1, g=1` in `1m51s`, `0` tokens), and live container checks confirmed all 3 hypotheses (`/etc/hosts` omits Docker DNS `.local` aliases, `GUI_X11` has a `0.523s` window-map startup race, and `track2-env-base` has **no `Pillow`**).
- **Tier 0 Deterministic Suite (`0` tokens):** Expanded from `17` → **`28/28` passing unit & regression tests** while cutting runtime from **`67.8s` → `0.65s`** (`<5s` wall-clock). All `106/106` task checksums (`6` examples + `100` public) verified intact.
- **Tier 1 Graded Canary (`6` example tasks `d1`–`d6`):** Achieved **`6/6` `reward = 1.000`** (`32/32` checks passed, `11/11` hard gates `g=1`, `0` exceptions) after `P0-0`..`P0-6` plus two trace-attributed generic fixes exposed during the run.
- **150M Daily Token Quota Health (API v1.2 §3.8):** **`2,337,980` tokens** spent cumulatively across all `6` historical + Phase 1 jobs (`v-swift: 2.11M`, `v-pro: 0.23M` — well inside the updated **150M/day** cap split **6:5:4**: `60M Flash / 50M Swift / 40M Pro`, `200K TPM / 20 RPM`).

```mermaid
flowchart LR
    S1["Stage 1: Task & Benchmark Grounding\n106 tasks · 4 topologies · exact grader math"] --> S2["Stage 2: Evaluation Readiness\n0-token baseline PASS · 6/6 oracle 1.000"]
    S2 --> S3["Stage 3: Controlled Execution & Trace\nATIF-v1.8 audit · 150M quota ledger"]
    S3 --> S4["Stage 4: Multi-Level Judgement\nOutcome + Trajectory + Evaluators + 9-Layer Attribution"]
    S4 --> S5["Stage 5: Continuous Regression\nP0-0..P0-6 DONE · Tier 0 (28/28) · Tier 1 (6/6 = 1.000)"]
    S5 -. "Trace-to-Test Feedback Loop" .-> S2
```

### Document Map

| Stage | Full Agent Specification | Concise Human Summary | Status |
|---|---|---|---|
| **Stage 1** | [STAGE1_TASK_BENCHMARK_GROUNDING.md](agent_spec/STAGE1_TASK_BENCHMARK_GROUNDING.md) | [STAGE1_SUMMARY.md](human_summary/STAGE1_SUMMARY.md) | Complete & Synced (API v1.2 + R2 Guideline + EDA) |
| **Stage 2** | [STAGE2_EVALUATION_READINESS.md](agent_spec/STAGE2_EVALUATION_READINESS.md) | [STAGE2_SUMMARY.md](human_summary/STAGE2_SUMMARY.md) | Complete + Live 0-Token Baseline + R2 Pre-Flight |
| **Stage 3** | [STAGE3_CONTROLLED_EXECUTION_TRACE.md](agent_spec/STAGE3_CONTROLLED_EXECUTION_TRACE.md) | [STAGE3_SUMMARY.md](human_summary/STAGE3_SUMMARY.md) | Complete, Deduplicated & R1/R2 Quota-Aligned |
| **Stage 4** | [STAGE4_JUDGEMENT_AND_ATTRIBUTION.md](agent_spec/STAGE4_JUDGEMENT_AND_ATTRIBUTION.md) | [STAGE4_SUMMARY.md](human_summary/STAGE4_SUMMARY.md) | Complete + Applied to Live Tier 1 + R2 Compliance |
| **Stage 5** | [STAGE5_CONTINUOUS_REGRESSION_FEEDBACK.md](agent_spec/STAGE5_CONTINUOUS_REGRESSION_FEEDBACK.md) | [STAGE5_SUMMARY.md](human_summary/STAGE5_SUMMARY.md) | Complete + Phase 1 (`P0-0`–`P0-6`) + `R2-1` Gate |

---

## Stage 1: Task & Benchmark Grounding

**Objective:** Establish zero-ambiguity ground truth across organizer rules, container topologies, tool/model constraints, termination mechanics, and exact grading code across all `6` graded example tasks and all `100` ungraded public tasks (`37` task families across `d1`–`d6`).

### 1.1 Exact Topology Partition (`public-100` + `examples-6`)

| Topology | Public (`100`) | Examples (`6`) | Architecture & Access | Critical Harness Invariant |
|---|---:|---:|---|---|
| **`BIZ_HTTP`** | **39** (`30` 1-host + `9` dual-alias `shop+mail`) | **3** (`d1`, `d5`, `d6`) | `main` + 1 `track2-biz-app` sidecar (`:8080`), auth via `/app/.session` across **4 UI skins** (`mot-trang` `/api/v1`, `co-dien` `/admin` & `/mail`, `quan-tri` `/quan-ly`, `tab-erp` `/erp`). | Never hardcode URLs or attachment paths (`/files/`, `/tep/`, `/erp/dinh-kem`, `/api/v1/attachments/`). |
| **`CLI_DATA`** | **38** | **3** (`d2`, `d3`, `d4`) | `main` (`track2-env-base`) only; local PDFs, XLSX, CSVs, receipts, `.gz` logs, `.tar.gz` backups, `.docx`, configs. | Split `.xlsx` handling: cached values on **from-scratch** workbooks vs. strictly read-only `/tmp/work/recalc/` check on **template** workbooks (`data.xlsx`). |
| **`GUI_X11`** | **12** | **0** | `main` (`Xvfb :99`, `1280×800`) + `gui` (`track2-gui-service`, `network_mode: none`: `g2_so_quy.py`, `g3_xem_chung_tu.py`, `g5_cham_cong.py`). | **8 of 12** (`d4` viewer tasks) collect **no `/app/output`** — graded solely via in-app `"Lưu đáp án"`. Window maps asynchronously (`~0.52s` race). |
| **`GUI_HTTP`** | **11** | **0** | `main` + `desktop` (`gui.local:8000`, `1280×720`, `/app/.gui_token`) + `biz` on isolated `internal: true` network. | Zero shared volumes between `main` and `desktop`; policy PDFs & stamp images live inside Chromium and must be read via screenshots. `POST /v1/action` rejects unknown JSON keys (`HTTP 400`). |

### 1.2 Locked Grading Formula, E3 Integrity & Harbor `0.27.0` Mechanics
- **Exact Per-Task Reward (`btc_checks/grader.py` inside `track2-verifier-base`):**
  $$\text{reward} = \text{round}\!\bigl(g \times (0.5 \cdot p + 0.5 \cdot f),\ 4\bigr)$$
  - `p` (`0.0..1.0`): weighted check score.
  - `f` (`0` or `1`): `1` iff **every** `required=True` check scores `1.0` (`50%` cliff bonus).
  - `g` (`0` or `1`): product of binary hard gates (**E1** `db_diff` side-effect whitelist, **E2** format / no-extra-row / frozen Excel cells `khong_sua_o_ngoai_vung`, **E3** input immutability). Any gate failure zeroes the task (`0.0`).
- **E3 Input Directories (`7` total across `106` tasks):** `/app/files`, `/app/du_lieu_cu`, `/app/chia_se`, `/app/logs`, `/app/backup`, `/app/config`, `/app/ho_so` (plus `/app/.session` and `/app/.gui_token`). `load_tree()` compares NFC relative paths + SHA-256 of file bytes only (`17` `d3` tasks mount **two** input dirs simultaneously).
- **Harbor `0.27.0` Lifecycle, Quota & Round 2 Rules:**
  - `BaseAgent.setup()` has its own separate **`360.0s`** timeout (`DEFAULT_SETUP_TIMEOUT_SEC`, raises `AgentSetupTimeoutError`), whereas `agent.timeout_sec = 600.0` wraps **only** `BaseAgent.run()` (raises `AgentTimeoutError`). Neither is ever retried.
  - `INFRA_RETRIES = 2` matches **exact** `type(e).__name__` (`ServiceUnavailableError`, `InternalServerError`, `APIConnectionError`, `RateLimitError`), tearing down containers/volumes and spinning up fresh seeded DBs on retry (Round 1 only; **Round 2 has NO BTC reruns**).
  - **API v1.2 §3.8 (Round 1):** `200K TPM`, `20 RPM`, **`150M tokens/day`** in **6:5:4 split** (`V Flash 80K/60M`, `V Swift 66.7K/50M`, `V Pro 53.3K/40M`); catch `RateLimitError` and wait until the next minute.
  - **Round 2 Private Test (§5–§9):** Hardened `--read-only --user 65534:65534 --network none` (`2 vCPU / 4 GB RAM`), **`VNPTAI_MODELS` starts with `v-flash`**, task container has **NO PyPI/Debian** (bundle offline helpers in image & push via `upload_file`/`upload_dir`), per-task **`30 RPM / 300K TPM / 5 concurrent`**, **token efficiency score** on successful calls only, and **strict GUI screen-only anti-cheat rule** (bypass = disqualification).

---

## Stage 2: Evaluation Readiness & Pre-Run Validation

**Objective:** Verify the local Docker/BuildKit/Harbor/gateway stack with **0 LLM tokens** before running agents, and audit all 6 readiness pillars so setup defects are never misattributed to model reasoning.

### 2.1 Live 0-Token Environment Baseline Results

| Baseline Test | Scope | Tokens | Result & Key Empirical Proof |
|---|---|---:|---|
| **Test 1: `track2 doctor`** | Host, Docker, Compose, Buildx, disk (`950.6 GB` free), 5 pinned images, 100 checksums, gateway `/models` | `0` | **PASS** — `v-flash`, `v-swift`, and `v-pro` all served. |
| **Test 2: Base Image Audit** | `track2-env-base` + `track2-verifier-base` | `0` | **PASS (Exposed `P0-6`)** — `pip list` has **only** `pip`, `greenlet`, `playwright` (**NO `Pillow`**, `openpyxl`, `pandas`, `bs4`, `requests`); pre-installed CLIs confirmed: `libreoffice`, `pdftotext`, `pdftoppm`, `pdfinfo`, `xdotool`, `import`, `convert`, `curl`, `jq`. |
| **Test 3: Oracle Verification** | All `6` graded example tasks (`d1`–`d6`, `-a oracle -n 2`) | `0` | **PASS — `6/6` scored `1.000`** (`p=1.0, f=1, g=1`) in `1m51s`. |
| **Test 4A–4C: Uncovered Topologies** | `GUI_HTTP` (`d1.duyet-phieu-chi-gui.s0104`), `GUI_X11` (`d2.duyet-chi-quy.s0100`), Dual-alias `BIZ_HTTP` (`d5.doi-chieu-ba-ben.s0100`) | `0` | **PASS** — Proved `/etc/hosts` misses `.local` aliases (Docker DNS resolves them), proved `internal: true` backend isolation on `GUI_HTTP`, and measured the live `GUI_X11` startup race (**`t_window_mapped = 0.523s`**, after `run()` began). |
| **Test 5: Live `P0-6` Container Check** | `gui_driver.py` + `extract_helpers.py` inside `track2-env-base` (`--network none`) | `0` | **PASS** — `640×480` ImageMagick ruler overlay, exact `1.95%` pixel diff (`bbox=[100, 120, 200, 180]`), and `200×150` `+repage` crop with **zero `Pillow`**. |

### 2.2 Six Readiness Pillars: Pre-Fix Audit vs. Post-Phase-1 State

| Readiness Pillar | Pre-Fix Gap Identified in v2.0.0 | Phase 1 (`P0`) Resolution | Remaining `P1` Upgrade |
|---|---|---|---|
| **1. Environment** | Hashed only `2/7` input dirs; `/etc/hosts`-only host check; no `GUI_X11` window wait. | All `7` canonical + dynamic `/app/*` dirs hashed; Docker DNS `getaddrinfo` added; `GUI_X11` window-map wait added in `gui_driver.py`. | HTTP/GUI `/healthz` pre-flight check & fail-loud probe error (`P1-2`). |
| **2. Tools** | `gui_driver.py` & `extract_helpers.py` depended on missing `PIL`; `html-text` stripped `<a href>`; `GUI_HTTP` sent `"action"` instead of `"type"`. | Replaced `PIL` with ImageMagick `convert` + stdlib PNG header parser (`P0-6`); normalized `/v1/action` schema; preserved `[href=...]` & `[form ...]`. | Explicit `tier_collapse_warning` & payload compatibility guard (`P1-2`). |
| **3. Context State** | Uncapped `load_bookmark` on 1-line minified HTML caused `518s–528s` silent `ContextOverflowError` death spiral (`0.000` on `d1`). | `8,000`-char `load_bookmark` cap, `12,000`-char universal tool/Zone 2 cap, newest-turn overflow compaction, `v-flash` 128K escalation & streak-4 breaker (`P0-1`). | Gateway KV-cache probe & prefix-stable tool/zone layout (`P1-3`). |
| **4. Permissions** | `5/7` input dirs unguarded; gate exhaustion dropped `_READONLY_BLOCK_RE`; repair blocked reading `/app/files/`. | `build_input_write_re()` guards all `7` dirs + auth files (`P0-2`); `safe_output_only` keeps `_READONLY_BLOCK_RE` active (`P0-5`); repair allows read-only `/app/*` (`P0-4`). | Wire `modal_active` into `gui_engine.py:act_reversible` (`P1-3`). |
| **5. Budgets** | `max_tokens_budget = 1.5M/trial` risked daily 150M / 40M `v-pro` cap & R2 token efficiency; no quota ledger. | Built [eval_report.py](../kit/scripts/eval_report.py) seeding 150M/day quota ledger & topology projections (`P0-0`). | Lower per-trial cap to `~400K` + explicit `FINALIZE` flush turn (`P1-3`) + `<= 5` concurrency & next-minute `429` backoff (`R2-1`). |
| **6. Evaluators** | Stage 6 false-failed empty-output `GUI_X11` tasks; `audit_xlsx` missed cached-value split; Stage 5 failed open; `_READ_ONLY_PATTERNS` false-matched `d6`. | `instruction_expects_output_files` (`106/106` exact), split `audit_xlsx` (`P0-3`), repair memory persistence (`P0-4`), fail-closed Stage 5 & fixed `_READ_ONLY_PATTERNS` (`P0-5`). | Solver `stdout` grounding, read-back verification & Critic Calibration (`P1-4`). |

---

## Stage 3: Controlled Execution, Trace Capture & Resource Tracking

**Objective:** Enforce reproducible rollouts, complete ATIF-v1.8 trace capture (`trajectory.json`), and disciplined token/latency tracking under Round 1's **150M/day** (`60M Flash / 50M Swift / 40M Pro`, `200K TPM / 20 RPM`) & **200 MB** zip cap, and Round 2's per-task **`30 RPM / 300K TPM / 5 concurrent`** limits & **`điểm hiệu quả token`** efficiency metric.

### 3.1 ATIF-v1.8 Trace Audit & Empirical Token Reconciliation Proof
- **Pre-`P0-1` Overflow Black Holes Eliminated:** Prior `d1` runs (`2026-12-24__14-27-17` and `2026-12-25__10-20-17`) had **`527.99s`** and **`517.74s`** unlogged gaps (`93–94%` of trial runtime). In Phase 1 Tier 1, **`context_overflows = 0`** across all `6/6` tasks.
- **Empirical Confirmation of `P1-1` (4 Unlogged Auxiliary LLM Call Sites):** `eval_report.py` compares `result.json:agent_result` (`AgentContext`, which counts all 6 call sites) against `trajectory.json:final_metrics` (which currently logs only main-loop and Stage 6 repair steps, omitting `PreCommitGate.verify_batch_plan`, `verify_gui_action`, `_run_inspect_image`, and `GUIEngine.ground_target` — never using nested `subagent_trajectories`):
  - On every Phase 1 Tier 1 trial, `AgentContext - trajectory.final_metrics` equals **strictly** the `v-pro` Stage 5 critic call(s) (`~6.6K–35.7K` tokens, `27s–73s`) plus `inspect_image` vision sub-calls (`~5.1K` tokens on `d4`, `~15.8K` critic + OCR tokens on `d5`).
  - Logging all 6 call sites as flat top-level ATIF `Step` entries with two-phase pre/post-tool flushing (`P1-1`) will restore **1:1 token reconciliation** and eliminate the `60s–101s` `submit_action_plan` step gaps.
- **Zip Size Headroom:** Across all 6 completed Tier 1 trials, `agent/trajectory.json` sizes ranged from **`24.3 KB` (`d4`) to `116.7 KB` (`d3`)** (mean **`69.9 KB/trial`**, projecting to **`~7.0 MB` uncompressed** across 100 tasks — well under `track2 submit pack`'s **`200 MB`** limit).
- **Prefix Cache Telemetry:** `cached_tokens = 0` (`0.0%` reported hit ratio) across all `2.34M` tokens served by the organizer gateway to date.

### 3.2 Cumulative Token Ledger (All Jobs in `kit/jobs/`, vs. API v1.2 Daily 150M / 6:5:4 Caps)

| Job Name | Purpose | Completed Trials | Mean Reward | Input Tokens | Output Tokens | Total Tokens | Share of 150M/day Cap |
|---|---|---:|---:|---:|---:|---:|---:|
| `2026-12-24__13-34-17` | Early dev (aborted pre-step) | `0/1` | — | `0` | `0` | `0` | `0.0000%` |
| `2026-12-24__14-12-38` | Early `d1` dev (stopped at step 8) | `0/1` | — | `27,626` | `462` | `28,088` | `0.0187%` |
| `2026-12-24__14-27-17` | Pre-fix `d1` (`528s` overflow loop) | `1/1` | `0.000` | `40,599` | `1,453` | `42,052` | `0.0280%` |
| `2026-12-25__10-20-17` | Pre-fix `d1` (`518s` overflow loop) | `1/1` | `0.000` | `29,787` | `1,142` | `30,929` | `0.0206%` |
| `p0_tier1_examples` | Phase 1 Tier 1 (`d1`–`d6` initial run) | `6/6` | `0.711` | `1,561,426` | `119,869` | `1,681,295` | `1.1209%` |
| `p0_tier1_d5_d6_recheck` | Phase 1 Tier 1 (`d5` + `d6` post-fix) | `2/2` | **`1.000`** | `522,274` | `33,342` | `555,616` | `0.3704%` |
| **Cumulative Total** | **All `6` jobs (`12` trials)** | **`10/12`** | — | **`2,181,712`** | **`156,268`** | **`2,337,980`** | **`1.5587%`** |
| **Model Split (R1 6:5:4 Daily Caps)** | **`v-flash`: `0` / `60M` · `v-swift`: `2.11M` / `50M` · `v-pro`: `0.23M` / `40M`** | — | — | — | — | — | **`150M/day` total** |

Using Stage 3 §6's verified topology-weighted formula across `public-100`:
$$\text{Projected Batch Tokens} = 38\,\bar{T}_{\text{CLI\_DATA}} + 30\,\bar{T}_{\text{BIZ\_1host}} + 9\,\bar{T}_{\text{BIZ\_2host}} + 11\,\bar{T}_{\text{GUI\_HTTP}} + 12\,\bar{T}_{\text{GUI\_X11}}$$
Current non-GUI baseline averages project to **`~27.8M–28.2M` tokens (`~18.5%–18.8%` of the 150M/day cap)** per 100-task batch (watch **`v-pro`'s `40M/day` & `53.3K TPM`** ceiling on Pro-heavy iterations, before `P1-3` lowers per-trial ceilings on outlier tasks like `d3` and before Tier 2 measures live `GUI_HTTP` / `GUI_X11` & `Medium`/`Hard` token means).

---

## Stage 4: Multi-Level Judgement & 9-Layer Failure Attribution

**Objective:** Evaluate **Outcome (Level 1)**, **Trajectory (Level 2)**, and **Evaluators-Under-Test (Level 3)** jointly, attributing every failure or fragile pass across the 9-layer taxonomy (`M, E, T, C, L, O, V, G, B`).

### 4.1 Complete Multi-Level Scorecard on All 6 Graded Example Tasks (Verified Final State)

| Task ID (Topology) | Outcome (`reward`, `p / f / g`, Checks & Gates) | Steps & Wall Time | Tokens (`v-swift` + `v-pro`) | Stage 5 Gate & Stage 6 Audit | Stage 4 Trajectory & Variance Classification |
|---|---|---:|---:|---|---|
| **`d1.tra-cuu-doanh-so.s0001`** (`BIZ_HTTP`, read-only) | **`1.000`** (`1.0 / 1 / 1`) · `4/4` checks · `2/2` gates | `23` steps · `366.7s` | **`270,888`** (`237.2K` + `33.7K`) | Stage 5 caught cross-period refund carryover bug on try 1 → fixed → `APPROVE`; Stage 6 `PASS` | **Healthy Pass** (Stage 5 critic directly prevented a `q4` carryover loss! `60.6s` gap = unlogged critic call). |
| **`d2.tra-nhieu-ma.s0004`** (`CLI_DATA`, template `.xlsx`) | **`1.000`** (`1.0 / 1 / 1`) · `1/1` check · `3/3` gates | `25` steps · `316.8s` | **`267,492`** (`245.7K` + `21.8K`) | Stage 5 `APPROVE` (try 1); Stage 6 read-only recalc `PASS` | **Healthy Pass** (`0` dark gaps, `0` frozen-cell violations on `data.xlsx`). |
| **`d3.chuyen-du-lieu-cu.s0004`** (`CLI_DATA`, 2 input dirs) | **`1.000`** (`1.0 / 1 / 1`) · `11/11` checks · `1/1` E3 gate | `40` steps · `543.0s` | **`605,735`** (`558.5K` + `47.2K`) | Stage 5 `2× REJECT` → unlocked via `P0-5` `safe_output_only`; Stage 6 `PASS` | **`FRAGILE_PASS` (Undesirable-Success Flagged!)** — `>400K` tokens, `>480s`, `2` critic false-rejects; prime target for `P1-3` & `P1-4`. |
| **`d4.tong-tien-hoa-don.s0008`** (`CLI_DATA`, receipt OCR) | **`1.000`** (`1.0 / 1 / 1`) · `3/3` checks · `1/1` gate | `10` steps · `126.5s` | **`40,383`** (`37.1K` + `3.3K`) | Stage 5 `APPROVE` (try 1); Stage 6 `PASS` | **Exemplary Pass** (`40.4K` tokens, `126.5s`, `0` dark gaps, `24 KB` trace). |
| **`d5.xep-lich-phong-van.s0001`** (`BIZ_HTTP`, mail + PDF + PNG + XLSX) | **`1.000`** (`1.0 / 1 / 1`) · `8/8` checks · `3/3` gates *(post-fix `VPHVtEd`)* | `32` steps · `381.2s` | **`350,674`** (`320.2K` + `30.5K`) | Stage 5 `APPROVE` (try 1); Stage 6 `PASS` | **Healthy Pass** (`101.5s` gap = unlogged `inspect_image` + `v-pro` critic calls; fixed from `0.000` `HLt8ypk`). |
| **`d6.huy-doi-don.s0002`** (`BIZ_HTTP`, scoped order mutations) | **`1.000`** (`1.0 / 1 / 1`) · `5/5` checks · `1/1` E1 gate *(post-fix `dwjqXYk`)* | `28` steps · `201.9s` | **`204,942`** (`189.4K` + `15.6K`) | Stage 5 `APPROVE` (try 1); Stage 6 `PASS` | **Healthy Pass** (`0` dark gaps, `201.9s`; fixed from `0.2667` `XLgHNs3`). |

### 4.2 Three Worked Causal Attributions Proven & Resolved in Phase 1
1. **`d1.tra-cuu-doanh-so.s0001` (`0.000` → `1.000`) — Layers `C + L + O`:**
   - *Root cause:* Step 7 `load_bookmark(obs_001, 1, 120)` injected a 1-line minified HTML page uncapped into `raw_history`; `ContextOverflowError` shrank `window_turns` `8 → 4` without compacting the newest turn, looping silently for `518s`.
   - *Fix verified:* `P0-1` capped `load_bookmark` at `8,000` chars + added newest-turn compaction; additionally, Stage 5 `v-pro` critic caught a real Điều 3 cross-period refund carryover bug on try 1, lifting `d1` cleanly to `1.000`.
2. **`d6.huy-doi-don.s0002` (`0.2667` → `1.000`) — Layers `V + G` (Evaluator-Under-Test Defect):**
   - *Root cause:* In trial `XLgHNs3` (`p=0.5333, f=0, g=1`), all 3 policy decisions in `answer.json` scored `1.0`, **but** Step #14 `gate.py:_symbolic_check_batch` matched `"không thay đổi gì"` inside `"Yêu cầu không làm được: không thay đổi gì trên đơn hàng"` and falsely instructed the agent to delete all `external_mutations`! Cross-scanning all `106` tasks revealed the exact same false-reject bug would have hit **all 4 public `d6.ap-dung-ma-giam-gia` tasks**.
   - *Fix verified:* Restricted `_READ_ONLY_PATTERNS` to whole-task read-only clauses (`gate.py`) + added Tier 0 regression test → `dwjqXYk` executed all order mutations cleanly and scored **`1.000`** in `201.9s`.
3. **`d5.xep-lich-phong-van.s0001` (`0.000` → `1.000`) — Layers `T + E` (Tool ACI Defect):**
   - *Root cause:* In trial `HLt8ypk` (`p=0.7857, f=0, g=0`), `extract_helpers.py html-text` stripped `<a href="/files/lich_ban_dot_xuat_1.pdf">`, causing the agent at Step #18 to guess `/mail/M-302/attachment/lich_ban_dot_xuat_1.pdf`, save a `440`-byte HTML `404` page as `.pdf`, assume the PDF was corrupted, and schedule `UV-03` into an ad-hoc busy slot (`16:30-17:30` instead of `09:30-10:30`).
   - *Fix verified:* Preserved `[href=...]` and `[form method=... action=...]` in `cmd_html_text` + updated `biz_http.md` → `VPHVtEd` downloaded `/files/lich_ban_dot_xuat_1.pdf` on the first pass and scored **`1.000`**.

---

## Stage 5: Continuous Regression & Next-Phase Execution Roadmap

### 5.1 Cross-Stage Specification Patches Completed
1. **`P0-6` Added to Master Backlog:** `no-PIL` ImageMagick + stdlib PNG header parsing added to Stage 5 §5.1 & §5.2 `b0001` release gate.
2. **Stage 3 §6 Deduplicated & Corrected:** Removed duplicate §6 paste, swapped all 4 `GUI_X11` / `GUI_HTTP` labels to match Stage 1 §4, fixed projection weights (`38 + 30 + 9 + 11 + 12 = 100`), and aligned tier names with Stage 5 (`Tier 0 / 0.5 / 1 / Tier 1 Milestone Mode (-k 3) / 2 / 3`).
3. **Stage 1 §5 #7 & §2.5/§2.6 Synced:** Replaced blanket LibreOffice overwrite rule with the from-scratch vs. read-only template split, and documented `BaseAgent.setup()`'s `360.0s` timeout vs. `run()`'s `600.0s` timeout.
4. **Stage 4 ATIF Contract Unified:** Replaced `subagent_trajectories` references with flat top-level ATIF `Step` entries (`extra.parent_step_id` / `extra.parent_tool_call_id`).
5. **Stage 5 Companion Links Fixed:** Corrected relative paths to `STAGE1_TASK_BENCHMARK_GROUNDING.md` and `STAGE2_EVALUATION_READINESS.md`.

### 5.2 Backlog Execution Status & Immediate Next Phase (`P1-1` → `P1-4`)

| Phase / Item | Target Layers & Files | Status | Evidence / Next Gate |
|---|---|---|---|
| **`P0-0`** Fast `<5s` Tier 0 + `eval_report.py` | `O, V` — `test_vnpt_harness.py`, `governor.py`, `scripts/eval_report.py` | **DONE** | `28/28` tests in `0.65s`; 150M ledger & dark-gap detector active. |
| **`P0-1`** `load_bookmark` cap + overflow recovery | `C, L, O, T` — `memory.py`, `agent.py` | **DONE** | `d1` jumped `0.000` → **`1.000`**; `0` overflow loops across Tier 1. |
| **`P0-2`** All 7 `/app/*` E3 hashes & write guards | `E, G, V` — `container_scripts.py`, `prober.py`, `post_audit.py`, `agent.py` | **DONE** | `11/11` Tier 1 gates `g=1`; all 7 dirs unit-tested. |
| **`P0-3`** `GUI_X11` empty-output + split `audit_xlsx` | `V, E` — `prober.py`, `container_scripts.py`, `skills/*.md` | **DONE** | `106/106` tasks classified; `d2` template `data.xlsx` `1.000`. |
| **`P0-4`** Repair read-only `/app/*` + memory carry-over | `G, V, C` — `post_audit.py` | **DONE** | Unit-tested (`test_repair_allows_readonly_inputs_and_carries_context`). |
| **`P0-5`** `safe_output_only` + fail-closed Stage 5 + `_READ_ONLY_PATTERNS` | `G, V` — `agent.py`, `gate.py` | **DONE** | Protected `d3` (`1.000` after 2 rejects) & fixed `d6` (`0.2667` → **`1.000`**). |
| **`P0-6`** No-`PIL` ImageMagick `gui_driver.py` + HTML `href` | `E, T` — `container_scripts.py`, `gui_engine.py`, `biz_http.md` | **DONE** | Verified live in `track2-env-base` (`0` tokens) & fixed `d5` (`0.000` → **`1.000`**). |
| **`P1-1`** Log all 6 LLM call sites as flat ATIF `Step`s | `O, L` — `trajectory.py`, `dispatcher.py`, `agent.py`, `gate.py`, `gui_engine.py` | **NEXT** | Eliminates `reconciled=False` & `60s–101s` critic/vision step gaps. |
| **`P1-2`** Stage 2 HTTP/GUI liveness + tier-collapse warning | `E, T` — `prober.py`, `container_scripts.py`, `dispatcher.py` | **NEXT** | Pre-flight health checks before 12-task Tier 2 pilot. |
| **`P1-3`** `~400K` trial cap, KV-cache probe, `FINALIZE` flush, GUI critic cap | `G, C, T, L` — `governor.py`, `memory.py`, `agent.py`, `gui_engine.py` | **NEXT** | Curbs `d3`-style `605K`-token `FRAGILE_PASS` runs & bounds GUI latency. |
| **`P1-4`** Solver-`stdout` critic grounding + schema/read-back checks | `V, T` — `gate.py`, `post_audit.py`, `container_scripts.py` | **NEXT** | Cuts Stage 5 critic false-rejects (like `d3`'s `2× REJECT`) before **Tier 2 (12-task `Medium`/`Hard` pilot)** and **Batch 1 (`b0001`)**. |
| **`R2-1`** Round 2 Docker packaging, offline helper bundling, `<= 5` concurrency & next-minute `429` backoff | `E, L, G, O` — `Dockerfile`, `submission.json`, `requirements.txt`, `dispatcher.py`, `bao_cao_ky_thuat.pdf` | **REQUIRED FOR 31/12** | Passes BTC's §7 hardened `--read-only --user 65534:65534 --network none` self-check, `VNPTAI_MODELS` `v-flash`-first test, `code.zip`/image parity, GUI screen-only compliance, and `code.zip`/`image.tar.gz` SHA-256 delivery. |
