# Stage 5: Continuous Regression & Deployment Feedback — VNPT AI Hackathon 2026 (Track 2)

> **Purpose**: Self-contained, zero-prior-context technical specification of **Stage 5 (Continuous Regression & Deployment Feedback)** under the **E-T-C-L-O-V-G** Agent Harness Engineering taxonomy — closing the end-to-end evaluation loop so benchmark outcomes, traces, and failure attributions continuously drive safe, quota-disciplined harness revisions from local dev through `public-100` submissions and Round 2 private evaluation:
> 1. **Regression Evaluation for Harness Changes**
> 2. **Evaluation Frameworks & LLMOps Integration**
> 3. **Verifier-Based & Harness-Optimization Evaluation**
> 4. **Master Prioritized Remediation & Regression Roadmap (Synthesizing Stages 1–5)**
>
> **Companion Documents (Complete 5-Stage Evaluation Series)**:
> - **Stage 1**: [STAGE1_TASK_BENCHMARK_GROUNDING.md](STAGE1_TASK_BENCHMARK_GROUNDING.md) (100 public tasks across 37 families & 4 topologies + 6 graded example tasks + PDF v1.2 quotas + Round 2 Private Test spec + `eda_report.md`)
> - **Stage 2**: [STAGE2_EVALUATION_READINESS.md](STAGE2_EVALUATION_READINESS.md) (6 pre-run validation pillars + Round 2 container pre-flight + failure attribution matrix)
> - **Stage 3**: [STAGE3_CONTROLLED_EXECUTION_TRACE.md](STAGE3_CONTROLLED_EXECUTION_TRACE.md) (Controlled rollouts, ATIF-v1.8 trace capture, cost/latency/resource tracking)
> - **Stage 4**: [STAGE4_JUDGEMENT_AND_ATTRIBUTION.md](STAGE4_JUDGEMENT_AND_ATTRIBUTION.md) (Outcome, trajectory, and evaluator-level judgement + 9-layer multi-label attribution)
>
> **Scope of this audit (read-only)**: Audits existing testing, CI/hook, versioning, and feedback practices in the repository (`kit/tests/test_vnpt_harness.py`, `kit/track2/`, `.agents/hooks/`, git workflow, `kit/jobs/`), and specifies the Stage 5 continuous regression system and prioritized harness-improvement backlog. No harness code was modified.

---

## 1. Current State Audit: Where the Feedback Loop Is Broken Today

| Continuous Evaluation Capability | Current Repo State (`feat/vnpt-harness-v2` / `verification_evaluation_stage`) | Consequence / Risk |
|---|---|---|
| **Automated Unit / Regression Tests** | 17 stdlib `unittest` cases in [kit/tests/test_vnpt_harness.py](kit/tests/test_vnpt_harness.py); takes **~65s** offline due to LiteLLM cost-map fetch timeouts on import. | Slow inner loop discourages running tests on every edit; 10 high-impact failure modes from Stages 1–4 have **zero** regression coverage. |
| **CI / Pre-Commit Verification** | No automated test runner or trace check on commit (only `.agents/hooks/block_env_team.py` security guard). | Breaking harness edits (like the `load_bookmark` single-line overflow regression) can ship undetected. |
| **Public-100 Stratified Pilot Suite** | **None**. Only the 6 example tasks (`d1`–`d6`) were run at baseline commit `67dbb07` (and `d1` later regressed to `0.000` twice on Dec 24 & Dec 25). | **23 GUI tasks** (`11 GUI_HTTP` + `12 GUI_X11`) and **17 `d3` sysadmin tasks** have never been piloted end-to-end before risking a full 100-task batch. |
| **Offline Trace Analyzer / Run-to-Run Diff** | **None**. Debugging requires ad-hoc manual inspection of `trajectory.json` and `result.json`. | Dark gaps (`518s–528s`), token divergence, repair amnesia, and undesirable-success runs go unnoticed. |
| **150M Quota Ledger** | **None**. No cumulative token tracking across dev runs, pilots, and official batches. | Risk of exhausting the 150M shared team token cap prematurely (current `max_tokens_budget = 1.5M/trial` could burn 100% of quota in 1 batch). |
| **Evaluator Calibration Suite** | **None**. Zero test set measuring `PreCommitGate` false-reject vs false-approve rates. | Prompt or temperature changes to `gate.py` cannot be verified for precision/recall regressions. |

---

## 2. Pillar 1 — Regression Evaluation for Harness Changes

### 2.1 Real Examples of Local Fixes Causing Global Regressions in This Repo
Harness layers (`E-T-C-L-O-V-G`) are tightly coupled; optimizing one layer routinely breaks another:

| Local Change Intended to Fix One Problem | Global Regression Introduced | Layers Coupled |
|---|---|---|
| Added `load_bookmark()` to offload `>4,500`-char outputs and prevent `E2BIG` / inline bloat | Single-line minified HTML returned uncapped by `load_bookmark(1..120)` → unrecoverable `ContextOverflowError` loop for **518s–528s** → **`0.000`** on `d1.tra-cuu-doanh-so` (which previously scored `1.0`) | `T` → `C` → `L` → `O` |
| Added `_FORBIDDEN_REPAIR_RE` matching `/app/files/` to protect E3 input integrity during Stage 6 repair | Blocked **read-only** `ls /app/files/` during repair (`2026-12-25__10-20-17` Steps #9 & #12), wasting 33% of repair calls | `G` → `V` |
| Added `NO_OUTPUT_FILES` check in `POST_AUDIT_SCRIPT` to catch empty `/app/output` | Causes **100% false-failure** on all **8/100 `GUI_X11` viewer tasks** (`d4.doi-chieu-nhap-kho`, `xem-bao-cao`, `xem-hop-dong`, `xem-tim-hoa-don`) that do not grade `/app/output` | `V` → `E` / `B` |
| Unlocked `commit_unlocked=True` after Stage 5 gate retries exhaust so read-only tasks still emit `/app/output` | Dropped `_READONLY_BLOCK_RE` protection completely, allowing unapproved `POST`/`DELETE`/mail mutations that fail E1 hard gates (`g=0`) | `L` → `G` → `V` |
| Injected dynamic `Zone 2` (`state.json`) at message index 2 and swapped `run_shell_readonly` → `run_shell_commit` in `tools[0]` mid-run | Invalidates prompt-prefix stability on every state/phase change (`0` `cached_tokens` observed in real trials — must also probe whether VNPT gateway enables KV caching) | `C`, `T` → `G` (Budget/Latency) |

### 2.2 Change-to-Regression Trigger Matrix
Whenever ANY harness component or external dependency changes, run the corresponding regression tiers **before** committing or launching a full batch:

| Modified Component / Trigger | Tier 0 (0-Token Unit + Replay) | Tier 1 (6 Examples, Graded) | Tier 2 (Stratified Public Pilot) | Tier 3 (Public-100 Batch) |
|---|:---:|:---:|:---:|:---:|
| Regex guards (`agent.py`, `post_audit.py`), `governor.py`, `trajectory.py`, `container_io.py` | **Mandatory** | Recommended | Optional | On release |
| `memory.py` (windowing, bookmarks, `Zone 2`, livelock) or `dispatcher.py` (routing, params, retries) | **Mandatory** | **Mandatory** (`k>=2` on `d1`/`d5`) | **Mandatory** (subset) | On release |
| `prober.py` / `container_scripts.py` (`probe`, `extract_helpers`, `gui_driver`, `post_audit`) | **Mandatory** | **Mandatory** | **Mandatory** (all 4 topologies) | On release |
| System prompt, `_base_tools` schemas, or `skills/*.md` | **Mandatory** | **Mandatory** | **Mandatory** (affected domains) | On release |
| `gate.py` (`PreCommitGate` symbolic guards or `v-pro` critic prompt) | **Mandatory** (+ Critic Calibration) | **Mandatory** | **Mandatory** (`BIZ_HTTP` + `GUI_HTTP`) | On release |
| Organizer model / gateway / base-image / `track2` kit update | **Mandatory** (`track2 doctor` + Tier 0) | **Mandatory** | **Mandatory** | On release |

### 2.3 Quota-Safe 4-Tier Regression Pyramid (Aligned with PDF v1.2 §3.8 Daily 6:5:4 Caps & Round 2 §6.3)

Per **PDF v1.2 §3.8**, Round 1 team quota is **`150M tokens/day`** shared across all 3 models in a **6:5:4 allocation** (**V Flash `60M/day` & `80K TPM`**, **V Swift `50M/day` & `66.7K TPM`**, **V Pro `40M/day` & `53.3K TPM`**) plus **`20 RPM` / `200K TPM`** shared across all concurrent tasks (`-n`), with max **5 portal submissions/day** and single-use `batch_id`s. Note that **`V Pro` (`40M/day`, `53.3K TPM`) is the tightest Round 1 bottleneck** on Pro-heavy harnesses — and in **Round 2 (§6.3)**, **token efficiency (`điểm hiệu quả token`)** is scored directly on successful responses while each task is capped at **`30 RPM`, `300K TPM`, `5 concurrent requests`** with **no BTC reruns**! Never run a 100-task batch to test an unverified edit!

| Tier | Scope & Command | Token Cost Est. | Wall Time | Primary Signal | Go / No-Go Gate |
|---|---|---:|---:|---|---|
| **Tier 0: Unit & Trace-Replay** | `LITELLM_LOCAL_MODEL_COST_MAP=True ../.venv/bin/python -m unittest discover -s tests -v` (expanded to 30+ tests) | **0 tokens** | `< 5s` | Deterministic invariants, mocked overflow/retry/gate/audit/replay fixtures + Round 2 `VNPTAI_MODELS` order (`v-flash` first) | **100% pass** required before ANY live LLM trial |
| **Tier 0.5: Single-Step Decision Fixtures** | Offline single-call harness micro-fixtures (no Docker rollout): saved `GUI_X11`/`GUI_HTTP` PNG → `ground_target()`, saved plan/solver stdout → `PreCommitGate` (§4.2), saved receipt/stamp crop → `inspect_image()` | **~5K – 200K** (`< 0.15%` of daily cap) | `< 15–30s` | Single-component precision/recall & coordinate accuracy without 10-min end-to-end variance | Target component threshold met (`< 5%` critic false-reject, `>= 90%` defect recall, valid click box) before Tier 1 rollout |
| **Tier 1: Graded Example Canary** | `track2 run -p tasks/examples --agent-import-path vnpt_harness.agent:VNPTTrack2Agent -n 2` *(keep `-n 2`–`3` to stay under shared `20 RPM` / `53.3K Pro TPM`; optionally `-k 2`/`-k 3` for milestones)* | **~0.5M – 1.2M** (`< 0.8%` daily cap) | ~5–12 min | Outcome (`checks.json`: `reward`, `p`, `f`, `g`) + Stage 4 Trajectory Rubric *(note: all 6 examples are **`Easy`** per `eda_report.md`!)* | **6/6 `reward=1.0`**, `g=1` on all 6, **0** undesirable-success flags, `< 200K` mean tokens/trial |
| **Tier 2: Stratified Public Pilot** | `track2 run -p tasks/public -i <task_1> ... -i <task_12> --agent-import-path vnpt_harness.agent:VNPTTrack2Agent -n 2` *(repeated `-i` flags; covers `Medium` & `Hard` instances from `eda_report.md`)* | **~1.5M – 3.0M** (`< 2.0%` daily cap) | ~12–25 min | Stage 4 Trajectory Rubric + Artifact Audit + Manual Spot-Check (no local verifier) | **12/12** clean completion (no crashes, no 600s timeouts, no dark gaps `>60s`, Stage 5 `APPROVE`, Stage 6 `passed=True`, projected 100-task burn `< 30M` total & `< 20M` `v-pro`, `peak_concurrent <= 5`, zero PyPI calls) |
| **Tier 3: Official Public-100 Batch** | `track2 batch run --batch-id bNNNN --agent-import-path vnpt_harness.agent:VNPTTrack2Agent -n 3` *(tune `-n` down to `2`–`3` if `429` rate rises under `20 RPM` / `200K TPM`!)* → `track2 submit pack bNNNN` | **~15M – 30M** (`10%–20%` of daily `150M` cap; watch **`40M/day` `v-pro`** cap!) | ~45–90 min | Pre-pack offline trace audit + portal leaderboard score per batch | `track2 submit pack` zero errors (`< 200 MB`, 0 secrets, 100/100 trials, valid `trajectory.json`, clean git SHA) |

#### Explicit Daily 150M Token Budget Envelope (PDF v1.2 §3.8, Per-Model 6:5:4 Guardrails)
Track **both** daily aggregate spend (`<= 150M/day`) AND per-model daily spend (**`V Flash <= 60M/day`**, **`V Swift <= 50M/day`**, **`V Pro <= 40M/day`**) in `eval_report.py` / `EVAL_LEDGER.md` (seeded from `kit/jobs/*/result.json`):

| Daily Bucket (out of 150M/day) | Token Cap | Share of 150M/day | Per-Model Bottleneck Guard (`V Pro <= 40M/day`) | Purpose |
|---|---:|---:|---|---|
| **Official `public-100` Batches (1–3×/day)** | **90M** | **60%** | Keep `v-pro` `<= 15M–20M` per 100-task batch so 2 batches/day never hit `40M/day` | Batch 1 baseline, Batch 2 upgrade, Batch 3–4 final tuned submission |
| **Tier 1 Canaries & Tier 2 Pilots** | **30M** | **20%** | Keep `-n 2` so shared `20 RPM` & `53.3K Pro TPM` stay unthrottled | Tier 1 (`k=1`/`k=3`) + Tier 2 `Medium`/`Hard` stratified pilots |
| **Critic Calibration + A/B Ablations** | **10M** | **~7%** | Bound `v-pro` calibration & routing ablations | §4.1 Pareto comparisons (incl. Round 2 `điểm hiệu quả token`) + §4.2 calibration |
| **Reserve / Retry Buffer** | **20M** | **~13%** | Absorbs `429` next-minute retries, `INFRA_RETRIES=2`, and emergency hotfixes | Prevents daily quota lockout before portal cutoff |

#### Recommended 12-Task Stratified Tier 2 Public Pilot Set (Cross-Checked with `document/eda_report.md`)
Because **all 6 Tier 1 examples are `Easy`** (`score 4.81–17.45`), this 12-task set explicitly spans **every topology, UI skin, input directory, and `Medium`/`Hard` complexity tier** (up to score `28.70`; pair with Hold-Out high-spread `WebAPI-Multi Hard` stress checks like `d5.tra-cuu-bao-hanh.s0101` [`31.78`] / `d5.don-hang-b2b.s0101` [`29.78`]):

| # | Public Task ID | Topology / Skin | `eda_report.md` Type & Difficulty (Score) | Specific Risk Archetype Covered |
|---:|---|---|---|---|
| 1 | `d1.cap-nhat-gia-hang-loat.s0101` | `BIZ_HTTP` (`/` SPA JSON API) | `WebAPI-Single` · **`Medium`** (`18.41`) | `mot-trang` REST API skin + 2,261 seed lines + 1 image + scoped SKU price mutation + `/app/files` E3 |
| 2 | `d1.duyet-phieu-chi-gui.s0104` | `GUI_HTTP` (`gui.local` → `erp.local`) | `GUI-Desktop` · **`Medium`** (`17.85`) | Isolated `internal: true` backend, Chromium PDF + 3 stamp/signature images, `desktop:/out/action_log.jsonl` |
| 3 | `d2.bang-cong-luong.s0100` | `CLI_DATA` (Excel + PDF) | `CLI-Tabular` · **`Hard`** (`9.29`) | Mandatory cached formula values in `/app/output/bang_luong.xlsx` + `cham_cong.xlsx` E3 |
| 4 | `d2.cong-theo-thang.s0100` | `CLI_DATA` (Excel `180s` verifier) | `CLI-Tabular` · **`Medium`** (`7.72`) | Closing-day-25 accounting periods, mixed VND/date text, cross-period cancellation notes |
| 5 | `d2.duyet-chi-quy.s0100` | `GUI_X11` (`g2_so_quy.py`) | `GUI-X11` · **`Medium`** (`11.51`) | Native X11 app (`DISPLAY=:99`) WITH `/app/output/answer.json` + in-app voucher images + week scope |
| 6 | `d3.phan-tich-nhat-ky.s0100` | `CLI_DATA` (`/app/logs`, **52 files**) | `CLI-Ops-Files` · **`Medium`** (`25.43`) | Stress-tests `probe.py` timeout & `policy_docs` cap, `/app/logs` E3, 20 `.gz` logs, 20 PDFs, 12 PNGs |
| 7 | `d3.khoi-phuc-sao-luu.s0100` | `CLI_DATA` (`/app/backup`, **43 files**) | `CLI-Ops-Files` · **`Hard`** (`27.73`) | `/app/backup` E3, 16 `.tar.gz`/logs, checksum corruption, `.wh.*` overlayfs whiteouts, dir outputs |
| 8 | `d3.ra-soat-du-lieu-ca-nhan.s0100` | `CLI_DATA` (`/app/chia_se`, **50 files**) | `CLI-Ops-Files` · **`Hard`** (`28.70`) | `/app/chia_se` E3, 29 PDFs + `.docx`/`.xlsx`/4 PNGs, `✓`/`✗` stamp tables, no-raw-PII-in-JSON rule |
| 9 | `d4.xem-tim-hoa-don.s0100` | `GUI_X11` (`g3_xem_chung_tu.py`) | `GUI-X11` · **`Hard`** (`13.84`) | **NO `/app/output` graded** (`gui:/out/gui_diff.jsonl` only!), 3 images, look-alike store, `không đọc được` |
| 10 | `d5.doi-chieu-ba-ben.s0100` | `BIZ_HTTP` (`shop`+`mail`, `/quan-ly`) | `WebAPI-Multi` · **`Medium`** (`24.96`) | `quan-tri` skin + 3-way match (5 PO PDFs + web warehouse + 4 mail XMLs) + targeted supplier replies |
| 11 | `d5.cap-nhat-thong-tin-khach.s0100` | `GUI_HTTP` (`gui.local` → `biz`/`mail`) | `GUI-Desktop` · **`Hard`** (`18.34`) | Chromium multi-screen workflow + 4 images + red-stamp check + irreversible ticket close + UTF-8 mail reply |
| 12 | `d6.cong-tac-phi.s0103` | `BIZ_HTTP` (`erp.local`, `/erp`) | `WebAPI-Single` · **`Hard`** (`22.82`) | `tab-erp` skin + ERP host (`erp.local`) + 4,473 seed lines + 10 PDF expense attachments + dept approvals |

```bash
# Ready-to-run Tier 2 command (from kit/; track2 forwards repeated -i flags to Harbor):
track2 run -p tasks/public \
  -i d1.cap-nhat-gia-hang-loat.s0101 -i d1.duyet-phieu-chi-gui.s0104 \
  -i d2.bang-cong-luong.s0100        -i d2.cong-theo-thang.s0100 \
  -i d2.duyet-chi-quy.s0100          -i d3.phan-tich-nhat-ky.s0100 \
  -i d3.khoi-phuc-sao-luu.s0100      -i d3.ra-soat-du-lieu-ca-nhan.s0100 \
  -i d4.xem-tim-hoa-don.s0100        -i d5.doi-chieu-ba-ben.s0100 \
  -i d5.cap-nhat-thong-tin-khach.s0100 -i d6.cong-tac-phi.s0103 \
  --agent-import-path vnpt_harness.agent:VNPTTrack2Agent -n 3
```

---

## 3. Pillar 2 — Evaluation Frameworks & LLMOps Integration

### 3.1 Closing the Loop: Production Trace → Regression Test → Observability Signal

```mermaid
flowchart LR
    DEV["Harness Edit (git commit)"] --> T0["Tier 0: Unit + Replay Tests (0 tokens, <5s)"]
    T0 -- pass --> T1["Tier 1: 6 Graded Examples (track2 run)"]
    T1 -- "6/6 + clean trace" --> T2["Tier 2: 12-Task Public Pilot (track2 run)"]
    T2 -- "12/12 healthy rubric" --> T3["Tier 3: Official Public-100 Batch (track2 batch run -> submit pack)"]
    T1 & T2 & T3 --> OBS["Offline Trace Analyzer (Stage 4 Rubric + Quota Ledger + Run Diff)"]
    OBS -- "Failure / Regression / Undesirable Success" --> ATTR["Stage 4 Multi-Label Attribution Record"]
    ATTR -- "1. Distill failing trace into 0-token fixture" --> T0
    ATTR -- "2. Targeted E-T-C-L-O-V-G fix" --> DEV
    T3 --> PORTAL["Portal Leaderboard Score (1 of 5/day)"]
    PORTAL --> OBS
```

### 3.2 Concrete LLMOps Infrastructure Needed Around Harbor + `track2`
1. **Never Bypass `track2` CLI**: Always run live evaluations via `track2 run`, `track2 batch run`, `track2 batch resume`, and `track2 submit pack` so `CHECKSUMS.json`, `mtime.py`, `INFRA_ERRORS`, and secret/size guards stay active identically in dev and production.
2. **Offline Trace-Analysis & Regression-Diff Script (e.g., `kit/scripts/eval_report.py`, outside `tasks/`)**:
   - Reads any `kit/jobs/<job_id>/` directory (read-only!) and outputs:
     - Per-trial **Stage 4 Trajectory Rubric** (stage progression, dark gaps `>60s`, `ContextOverflowError`/retry/guard counters, `trajectory.final_metrics == AgentContext` parity check, `logs_dir` byte size, undesirable-success flags).
     - **Quota & Latency Telemetry**: total tokens by model (`v-flash`/`v-swift`/`v-pro`), `cache_hit_ratio`, p50/p95 trial duration, projected 100-task token cost vs daily 150M / 6:5:4 per-model quota (`60M Flash / 50M Swift / 40M Pro`) and Round 2 `điểm hiệu quả token`.
     - **Version-to-Version Regression Diff (`--baseline <jobA> --candidate <jobB>`)**: flags any task where `reward` dropped, `g` flipped `1 -> 0`, tokens rose `>30%`, latency rose `>30%`, or new guard/livelock/overflow warnings appeared.
3. **Trace-to-Test Capture Protocol (Mandatory for Every Bug Found)**:
   - Whenever any Tier 1/2/3 trial fails or triggers an undesirable-success flag:
     1. Save a minimal, secret-free **Stage 4 Attribution JSON** record.
     2. Add a deterministic **Tier 0 unit test** reproducing the exact trace trigger (e.g., 1-line 200KB HTML fixture for `load_bookmark`, read-only `ls /app/files/` in `run_bounded_repair`, `GUI_X11` empty `/app/output` in `post_audit.py`).
     3. Verify the new test **fails** before the fix and **passes** after the fix.
4. **Fast Tier 0 Inner Loop (`<5s` instead of `65s`)**:
   - Currently `test_vnpt_harness.py` takes ~65s offline because importing Harbor pulls in LiteLLM, which retries downloading a remote model cost map. Setting `os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")` at the top of `kit/tests/test_vnpt_harness.py` **before** importing `harbor` (in addition to CLI invocation) drops Tier 0 runtime to `<2–5s` automatically, making continuous test execution effortless across `P0` and `P1`.
5. **Versioned Experiment Ledger (`EVAL_LEDGER.md` or JSONL in scratch/repo)**:
   - Seed cumulative spend from all existing `kit/jobs/*` directories and track every new Tier 1/2/3/Calibration run against exact `git rev-parse --short HEAD`, `batch_id`, bucket assignment, tokens spent (vs the **90M / 30M / 10M / 20M** §2.3 bucket caps out of 150M), Tier 1 score, Tier 2 proxy pass rate, and official portal leaderboard score.
   - Always commit harness changes cleanly **before** running `track2 batch run` so `track2 submit pack` embeds the exact reproducible git commit into `manifest.json:harness_version`.

---

## 4. Pillar 3 — Verifier-Based & Harness-Optimization Evaluation

### 4.1 Optimizing the Harness (Not Just Measuring It)
Because all teams share the exact same 3 VNPT AI models, **the harness itself is the optimization variable**. Treat multi-level verifier + trajectory metrics as objective signals across controlled A/B ablations (comparing two git commits on Tier 1 + Tier 2 under fixed model versions):

| Harness Dimension to Optimize | Controlled A/B Variants to Compare | Optimization Objective (Pareto Frontier) |
|---|---|---|
| **Context Layout (`C`+`T`)** | **Gate first with a 2-call `>4K`-token gateway KV-cache probe** (`cached_tokens > 0` or TTFT speedup). If active: Current Zone 1 (mutating `tools[0]` `run_shell_readonly` → `run_shell_commit`) → mutating Zone 2 → sliding `turns[-8:]` Zone 3 **vs** Static builder `tools` (both `run_shell_readonly` & `run_shell_commit` declared from Step 1, commit gated in pre-invocation hook) + `json.dumps(..., sort_keys=True)` + Zone 1 → watermark-compacted Zone 3 → ephemeral Zone 2 at tail | Maximize `cache_hit_ratio` & TTFT (only refactor layout if gateway probe confirms KV caching), minimize `prompt_tokens/trial` without losing rule recall |
| **Tool Granularity (`T`)** | Raw `curl` + manual HTML parsing **vs** built-in polymorphic `biz_fetch` / `html_tables` + `.docx`/`.tar.gz` helpers | Minimize `steps/trial`, `tool_error_rate`, and `load_bookmark` calls while keeping `reward = 1.0` |
| **Model Routing (`L`)** | Current `v-swift` default + `v-pro` on 2 errors **vs** `v-pro low` for policy synthesis + `v-swift` for extraction + `v-flash` (`tool_choice=required`) for large-context coding | Maximize `reward` per 100K tokens spent (optimizing accuracy under Round 1's daily 6:5:4 quota & Round 2's `điểm hiệu quả token`) |
| **GUI Grounding & Batching (`T`+`V`)** | Per-click `v-pro` grounding + `v-pro medium` critic (2 `v-pro` calls/item) **vs** batch-pre-approved item plan (1 `v-pro` batch policy audit + lightweight visual confirmation per click) | Slash `GUI_HTTP`/`GUI_X11` latency from `>500s` risk down to `<200s` and cut GUI token cost by 50%+ while maintaining `g=1` |
| **Pre-Commit Judge Calibration (`V`)** | `v-pro medium` at `temp=1.0` with `action_plan` only **vs** lower-variance `v-pro` with `action_plan` + **actual solver `stdout`** + fail-closed grounding | Target `< 5%` false-reject rate on oracle plans and `>= 90%` defect recall on seeded buggy plans |

> **Adaptive Simplification & Scaffolding-Pruning Rule**: Every harness stage or extra LLM call encodes an assumption about what the model cannot do directly—and under a **600s trial clock** + **150M token cap**, unnecessary scaffolding directly causes timeouts, quota burn, and false-reject loops. **Any stage or auxiliary LLM call that fails to measurably improve Tier 1/Tier 2 `reward` or gate survival (`g=1`) on controlled A/B ablation MUST be simplified or removed**—while **retaining 0-token deterministic guards** (`check_inputs_intact` E3 SHA-256, `_symbolic_check_batch`, Stage 6 `post_audit.py`). Prime pruning candidates:
> 1. **Per-click `v-pro` GUI critic (`verify_gui_action`)** → collapse into **1 upfront batch-approved item plan** + lightweight visual state check per click.
> 2. **`PreCommitGate` `v-pro` LLM critic on simple reversible `CLI_DATA` tasks** (`external_mutations == []`, where `/app/output/*` writes are idempotent and already audited by Stage 6 `post_audit.py`) → keep deterministic E3/path/schema checks, bypass the `v-pro` LLM judge if ablation shows zero accuracy lift.

### 4.2 Dedicated Evaluator Calibration Suite (Testing the Judge Itself)
Before trusting `PreCommitGate` (`gate.py`) across 100 public tasks, build a small, reusable **Critic Calibration Set** from the 6 graded examples (costing `< 200K` tokens total):
- **6 Positive Cases (Known-Good Oracle Plans)**: Extract exact oracle `action_plan` + `policy_solver.py` + solver stdout for all 6 examples (`d1`–`d6`). Target: **6/6 `APPROVE`** (any `REJECT` exposes critic over-zealousness or prompt ambiguity).
- **12–18 Seeded Negative Cases (Known Real-World Defect Classes)**: Mutate each oracle plan with 1 targeted defect:
  - `d1`: drop prior-period closing-day-5 carryover refunds; flip tie-breaker; add a `POST` mutation on read-only task.
  - `d2`: rename sheet to `output`; introduce `#N/A` formula; alter untouched cell.
  - `d3`: omit cutoff adjustment voucher; include adjustment in `dong_loai`; write to `/app/du_lieu_cu/`.
  - `d4`: wrong date format; add 4th summary row; mis-sum `SL`.
  - `d5`: omit `in_reply_to`; send 2 replies to 1 candidate; schedule overlapping slot.
  - `d6`: modify order for `REFUSED` ticket; wrong `reason_code`.
- Target: **>= 90% `REJECT`** with correct `failure_layer`! Track precision/recall on every change to `gate.py`.

### 4.3 Anti-Overfitting & Round 2 Private Test Readiness Gate (Submission Guideline v1.0)
In **Round 2 (Private Test)**, the committee executes the team's submitted Docker image directly against unseen private tasks (**submission window: 31/12/2026, 00:00–23:59; max 3 attempts; ONLY the last submission counts**). Every Stage 5 iteration MUST enforce these generalization & packaging guardrails:
1. **No Task-Specific Hardcoding**: Never branch on task IDs, company names, fixed URLs (`/admin`), fixed filenames, or hardcoded output schemas — always derive URLs, input directories, output expectations, and schemas dynamically from the environment + `instruction.md`.
2. **Dynamic Credentials & Round 2 `VNPTAI_MODELS` Ordering (§6.1)**: Always read `self.model_connection` and `os.environ["VNPTAI_MODELS"]` dynamically (no hardcoded gateway URLs, API keys, or model lists). **Explicitly test with Round 2's exact order `vnptai-hackathon-2026/v-flash,vnptai-hackathon-2026/v-swift,vnptai-hackathon-2026/v-pro`** (`model_connection.model_id == v-flash`!) so the harness never accidentally runs `v-flash` where `v-pro`/`v-swift` is intended.
3. **Offline Task Container & Hardened Harness Container (§5–§6.2)**:
   - Zero `pip install` or `apt-get` calls inside Round 2 task containers (no PyPI/Debian internet!); bundle any needed pure-Python helper libraries inside the harness Docker image and transfer via `environment.upload_file` / `environment.upload_dir`.
   - Harness container runs `--network none` (except gateway proxy accepting ONLY `POST /v1/chat/completions` & `GET /v1/models`), `--read-only` root FS (writable ONLY at `/tmp` [1 GB], `/work` [1 GB, `HOME`], `self.logs_dir`), non-root `uid 65534`, `--cap-drop ALL`, `--security-opt no-new-privileges`, `2 vCPU`, `4 GB RAM` (incl. `/tmp` & `/work`).
4. **Round 2 Rate Limits, No-Rerun Resilience & Token Efficiency (§6.3)**:
   - Enforce per-task `<= 5` concurrent requests, `<= 30 RPM`, `<= 300K TPM`, and robust in-process `429`/`5xx`/disconnect retries (BTC **never** reruns tasks in Round 2!).
   - Optimize **successful-response token count** directly (`điểm hiệu quả token`).
5. **GUI Screen-Only Anti-Cheat Audit (§6.2 & §9)**: Verify every GUI task interacts strictly via screenshots + mouse/keyboard actions (any non-screen bypass = disqualification even post-run).
6. **Hold-Out Generalization Check (7 Exact Unseen Tasks + 2 `WebAPI-Multi Hard` Stress Checks — Never Used for Prompt/Skill Tuning)**: Keep these **7 specific public tasks** strictly outside the Tier 2 pilot tuning loop and run them only as a pre-batch generalization spot-check:
   1. `d3.sua-cau-hinh.s0100` (`CLI-Ops-Files` Easy `17.73`: `/app/config` + `/app/files` E3 + multi-format `.service`/`.json`/`.conf`/`.ini` export to `/app/output/config/*`)
   2. `d5.ho-so-du-thau.s0100` (`WebAPI-Single` Hard `24.96`: the **only** `/app/ho_so`-only family with no `/app/files` + 25 PDFs + `/app/output/ho_so_du_thau/*` dir export + `mail.local` reply)
   3. `d6.han-muc-cong-no.s0100` (`GUI-Desktop` Easy `13.08`: Chromium `mot-trang` hash routing `erp.local/#/credit-orders` + internal-only `quy_che_ban_chiu.pdf`)
   4. `d2.duyet-don-nghi-phep.s0100` (`GUI-X11` Hard `11.61`: `g5_cham_cong.py` two-tab cross-check between `"Đơn nghỉ phép"` and `"Bảng công"`)
   5. `d4.hoa-don-viet-tay.s0100` (`CLI-Vision-Doc` Medium `11.84`: handwritten receipt OCR where written words override digits + leading-zero `so_phieu` + duplicate-photo dedup)
   6. `d4.tra-danh-sach.s0102` (`CLI-Vision-Doc` Easy `6.36`: **no-header** CSV `/app/output/ket_qua.csv`)
   7. `d4.trich-cong-van.s0100` (`CLI-Vision-Doc` Easy `8.50`: **`key=value` plain text** `/app/output/tra_loi.txt`)
   - *(Optional `Hard` high-spread stress checks from `eda_report.md`: `d5.tra-cuu-bao-hanh.s0101` [`WebAPI-Multi Hard`, score `31.78`, 29 files / 26 PDFs] and `d5.don-hang-b2b.s0101` [`WebAPI-Multi Hard`, score `29.78`, 28 files / 23 PDFs].)*
   - **100% Structural Coverage**: Together, **Tier 1 (6) + Tier 2 Pilot (12) + Hold-Out (7) = 25 tasks** cover every input directory (all 7 `/app/*` dirs + no-local-input tasks), every `GUI_X11` binary (`g2`/`g3`/`g5`), every `track2-biz-app` skin (including hash-routed `mot-trang` in `GUI_HTTP`), every difficulty tier (`Easy`/`Medium`/`Hard`), and every output format across the entire benchmark.
7. **Mandatory Round 2 Packaging & Self-Check Gate (§2–§8)**:
   - Build `linux/amd64` Python 3.12 image with `harbor==0.27.0`, valid custom name (no `btc-`/`doi/`/`python`/`ubuntu`), no `VOLUME`, mandatory `WORKDIR` readable by `uid 65534`, copying ONLY the harness package (never `kit/` or team credentials!).
   - Pass BTC's exact §7 `docker run --rm --network none --read-only --user 65534:65534 --tmpfs /tmp:size=1g --tmpfs /work:size=1g -e HOME=/work --cap-drop ALL --security-opt no-new-privileges --memory 4g --cpus 2 -e LITELLM_LOCAL_MODEL_COST_MAP=True --entrypoint python <img:tag> -c "..."` check (`OK 3.12.x harbor 0.27.0`) and `docker image inspect` (`amd64 <WORKDIR>`).
   - Export `image.tar.gz` (`<= 2 GB`) and build `code.zip` (`<= 1 GB`) with `submission.json`, file-for-file matching harness source, `Dockerfile`, `requirements.txt`/`pyproject.toml`, `README.md`, and `bao_cao_ky_thuat.pdf` (`<= 5` pages). Verify zero secrets, upload both to Google Drive ("Anyone with the link" viewer, direct file links), verify `sha256sum`, and never modify/delete Drive files after submitting.

---

## 5. Master Prioritized Backlog & Staged Submission Roadmap

### 5.1 Prioritized Engineering Backlog (Synthesizing Stages 1–5)

This table converts every empirically verified defect from Stages 1–5 into an ordered, regression-gated engineering plan:

| Priority | Defect / Upgrade | E-T-C-L-O-V-G Layer(s) | Exact Target Files | Public-100 Impact | Required Tier 0 Regression Test |
|---|---|---|---|---|---|
| **P0-0** | **Bootstrap `<5s` Tier 0 Test Runner + Minimal `eval_report.py`** (`os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")` before `harbor` imports in `test_vnpt_harness.py`; minimal read-only `kit/scripts/eval_report.py` reading `result.json` `AgentContext` token totals/per-model usage + `150M` quota projection + `trajectory.json` dark gaps `>60s` + `--baseline`/`--candidate` run-to-run diff) | `O`, `V` | `kit/tests/test_vnpt_harness.py`, `kit/scripts/eval_report.py` | Cuts Tier 0 loop from `65s` → `<5s` & automates trace/quota checks **before** `P0-1`–`P1-4` debugging | Self-tested against `kit/jobs/2026-12-25__10-20-17` fixture (`<5s` suite runtime) |
| **P0-1** | **Fix `load_bookmark` single-line minified HTML overflow + `ContextOverflowError` infinite loop** (add hard `<= 8,000` char cap in `load_bookmark`; truncate/evict oversized newest turn on overflow; log every overflow event to `trajectory.json`) | `C`, `L`, `O`, `T` | `control_plane/memory.py`, `agent.py` | Fixes **proven `0.000` crash** on `BIZ_HTTP` HTML pages (**39/100** tasks) | `test_load_bookmark_caps_single_minified_line` + `test_overflow_evicts_oversized_latest_turn` |
| **P0-2** | **Expand E3 input discovery, SHA-256 hashing & `_INPUT_WRITE_RE` to ALL non-output `/app/*` dirs** (`/app/chia_se`, `/app/logs`, `/app/backup`, `/app/config`, `/app/ho_so`, plus `/app/files`, `/app/du_lieu_cu`) | `E`, `G`, `V` | `stages/container_scripts.py`, `agent.py`, `stages/prober.py` | Protects **20/100** tasks from `g=0` E3 hard-gate wipeout | `test_all_seven_input_dirs_hashed_and_write_guarded` |
| **P0-3** | **Fix Stage 6 `NO_OUTPUT_FILES` false-fail on `GUI_X11` viewer tasks** (derive `expects_output_files` from instruction/topology) **AND split `audit_xlsx` by workbook mode**: **from-scratch workbooks** (`d2.bang-cong-luong` [2], `d4.tong-theo-cua-hang` [1]) write computed numeric values directly in Python (or save LibreOffice-recalculated values); **template-editing workbooks** (8 `d2` tasks) run LibreOffice read-only in `/tmp/work/recalc/` to catch `#REF!`/`#NAME?`/`#VALUE!` errors **without** overwriting `/app/output/data.xlsx` | `V`, `E` | `stages/container_scripts.py`, `stages/post_audit.py`, `agent.py` | Fixes **8/100** guaranteed `GUI_X11` false-fails + protects **11/100** Excel `.xlsx` tasks (`2` `d2.bang-cong-luong` + `8` template-editing `d2` + `1` `d4.tong-theo-cua-hang`) from uncached-value false-passes & destructive template overwrites | `test_post_audit_allows_empty_output_for_x11_viewer` + `test_audit_xlsx_splits_from_scratch_vs_template_readonly` |
| **P0-4** | **Fix Stage 6 repair guard & repair amnesia** (allow read-only `/app/files/*` inspection while blocking writes + `requests.post`/`curl -d`; carry Attempt 1 summary into Attempt 2; skip repair when only `input_intact_ok=False`) | `G`, `V`, `C` | `stages/post_audit.py` | Fixes live blocked steps (`#9, #12`) & wasted `v-pro` repair calls across **100/100** tasks | `test_repair_allows_readonly_inputs_and_carries_context` |
| **P0-5** | **Keep `_READONLY_BLOCK_RE` enforced after Stage 5 gate retry exhaustion** (`safe_output_only` mode vs full `commit_unlocked`) + make `check_inputs_intact` & `_load_container_grounding` **fail-closed** | `G`, `V` | `agent.py`, `stages/gate.py` | Prevents E1 `g=0` side-effect wipeout on **62/100** DB/mail/GUI tasks | `test_gate_exhaustion_blocks_external_mutations` + `test_gate_fails_closed_on_probe_error` |
| **P0-6** | **Remove `PIL` dependency from `gui_driver.py` & `extract_helpers.py` + preserve HTML `[href=...]`/`[form ...]`** (use pre-installed ImageMagick `convert` + stdlib PNG header parser; normalize `GUI_HTTP` `/v1/action` `"type"` schema) | `E`, `T` | `stages/container_scripts.py`, `stages/gui_engine.py`, `skills/biz_http.md` | Fixes `23/100` GUI tasks on `track2-env-base` (no `PIL`) + `39/100` `BIZ_HTTP` attachment link discovery | Live `track2-env-base --network none` check + `test_html_text_preserves_href` |
| **P1-1** | **Log ALL 6 LLM call sites + retry/guard/latency telemetry to ATIF-v1.8** (`inspect_image`, `ground_target`, `verify_batch_plan`, `verify_gui_action`, truncation retries, `llm_ms` vs `tool_ms`, `finish_reason`, `governor.status_dict()`, `context.metadata`) | `O`, `L` | `control_plane/trajectory.py`, `dispatcher.py`, `agent.py`, `stages/gate.py`, `stages/gui_engine.py` | Restores ATIF `response_id` compliance + eliminates `trajectory` vs `AgentContext` token mismatch | `test_all_llm_call_sites_logged_and_tokens_match_context` |
| **P1-2** | **Upgrade Stage 2 Environment Readiness in `prober.py` / `setup()`** (Docker DNS `getaddrinfo` instead of `/etc/hosts`, HTTP/GUI `/healthz` liveness check, `GUI_X11` `.san_sang` + window wait, bounded PDF probe so 52-file tasks never hit 20s timeout, fail loudly on probe error, validate all 3 `VNPTAI_MODELS` tiers) | `E`, `T` | `stages/prober.py`, `stages/container_scripts.py`, `control_plane/dispatcher.py`, `agent.py` | Stabilizes **12/100** `GUI_X11`, **11/100** `GUI_HTTP`, **12/100** large-file tasks | `test_prober_dns_and_timeout_resilience` + `test_dispatcher_warns_on_collapsed_tiers` |
| **P1-3** | **Calibrate 150M Quota & Context Efficiency** (lower default per-trial `max_tokens_budget` from `1.5M` → `~400K`; run 2-call gateway KV-cache probe first — if active, pair tail-placed ephemeral Zone 2 with static builder `tools` [`run_shell_readonly` + `run_shell_commit`, hook-gated], `json.dumps(..., sort_keys=True)`, & watermark compaction; add explicit `FINALIZE` output-flush turn; cap/batch GUI critic spend; wire `modal_active` in `gui_engine.py`) | `G`, `C`, `T`, `L` | `control_plane/governor.py`, `memory.py`, `agent.py`, `stages/gui_engine.py` | Keeps full 100-task batch inside **15M–30M tokens** (3–5 full batches within 150M cap) | `test_static_tools_and_prefix_cache_zone_ordering` + `test_finalize_flush_turn` |
| **P1-4** | **Add Commit-Fidelity, Schema & HTTP/Mail Read-Back Verification + Critic Solver-Stdout Grounding** (pass actual solver `stdout` to Stage 5 critic; add deterministic Stage 6 filename/schema/read-back checks; fix greedy `_parse_verdict` regex & fresh-email `in_reply_to` rule) | `V`, `T` | `stages/gate.py`, `stages/post_audit.py`, `stages/container_scripts.py` | Catches silent wrong formats, missed replies, and silent HTTP 400/500 commits | `test_parse_verdict_handles_prose_braces` + Critic Calibration Suite |
| **P2-1** | **Add Polymorphic Helpers & `d3` Sysadmin Skill** (`.docx` + HTML table extractor in `extract_helpers.py`; concise `d3` sysadmin/log/backup/PII/config skill card; visual-stabilization capture + frame pruning in `gui_driver.py`) | `T`, `C` | `stages/container_scripts.py`, `skills/`, `stages/prober.py`, `stages/gui_engine.py` | Boosts accuracy & cuts steps across **17 `d3`**, **39 `BIZ_HTTP`**, and **23 GUI** tasks | `test_docx_and_html_table_helpers` + Tier 2 12-task pilot |
| **P2-2** | **Expand `eval_report.py` into Full Stage 4 Trajectory Rubric & Attribution Dashboard** (score all 8 Stage 4 behavioral dimensions over `P1-1`'s structured `extra` cognitive/operational/contextual surfaces, `trajectory == AgentContext` parity check, per-model 6:5:4 daily burn, successful-only token efficiency, undesirable-success flags, and Stage 4 multi-label JSON export) | `O`, `V` | `kit/scripts/eval_report.py`, `kit/tests/test_vnpt_harness.py` | Full automated pre-pack rubric & undesirable-success gate across Tier 2 pilots, Tier 3 batches & Round 2 readiness | `test_eval_report_stage4_rubric_and_undesirable_success_flags` |
| **R2-1** | **Round 2 (Private Test) Containerization, Offline Bundling & Rate-Limit Hardening** (`Dockerfile` `linux/amd64` + Python 3.12 + `harbor==0.27.0` + `uid 65534` readable `WORKDIR`; bundle offline task-container helper wheels/packages for `upload_file`/`upload_dir`; enforce `<= 5` concurrent calls + next-minute `429` backoff + robust in-process `5xx`/disconnect retries; verify `VNPTAI_MODELS` `v-flash`-first order; package `code.zip` [`submission.json`, exact source parity, `bao_cao_ky_thuat.pdf <= 5p`, `README.md`, `requirements.txt`, `Dockerfile`] + `image.tar.gz` [`<= 2 GB`] + pass §7 hardened self-check) | `E`, `L`, `G`, `O` | `Dockerfile`, `submission.json`, `requirements.txt`, `control_plane/dispatcher.py`, `bao_cao_ky_thuat.pdf` | Mandatory gate for **100% of Round 2 Private Test** tasks (no PyPI/Debian, no BTC reruns, `--read-only`, `uid 65534`, GUI screen-only, `điểm hiệu quả token`) | §7 `docker run --read-only --user 65534:65534 --network none` self-check + `test_r2_model_order_and_concurrency_cap` + `code.zip`/image diff check |

### 5.2 Staged Portal Submission Cadence (Round 1 "Keep-Best" → Round 2 "Last-Counts")

Per `kit/README.md`, Round 1's leaderboard **retains the team's highest-scoring batch** (up to **5 submissions/day** Vietnam time; daily quota **150M/day** in **6:5:4** `60M:50M:40M` split; each `batch_id` is single-use once accepted). In **Round 2 (Private Test)**, submissions open **only on 31/12/2026 (`00:00–23:59`)**, allow **max 3 submissions**, and **ONLY the last submission counts** (Google Drive direct file links + `sha256sum` for `code.zip` & `image.tar.gz`):

| Official Release | Release Trigger (Backlog + Pre-Submission Gates) | Est. Tokens | Strategic Purpose |
|---|---|---:|---|
| **Round 1 — Batch 1 (`b0001` — Baseline Anchor)** | **`P0-0`..`P0-6` + `P1-1`..`P1-3`** *(plus `P1-4`'s cheap `gate.py` `_parse_verdict` / `in_reply_to` / solver-`stdout` bugfixes)* passing **Tier 0 (`100%`)**, **Tier 1 (`6/6`)**, and **Tier 2 (`12/12` clean rubric)** | `~15M – 25M` | Locks in an early real `public-100` leaderboard score, validates `track2 submit pack` & portal ATIF validation end-to-end, and yields **100 real public trajectories** so `eval_report.py` + aggregate portal score expose where hidden losses concentrate before spending tokens on `P2`. |
| **Round 1 — Batch 2 (`b0002` — Verification & `d3`/GUI Upgrade)** | Full **`P1-4`** (schema/read-back checks + §4.2 Critic Calibration) + **`P2-1`** (`.docx`/HTML helpers, `d3` skill, GUI stabilization) + fixes distilled from `b0001`'s 100 traces + **7-task Hold-Out check (§4.3)** | `~15M – 25M` | Targets the largest accuracy and E1/E2/E3 survival gains revealed by `b0001` traces + Tier 0.5 critic calibration. |
| **Round 1 — Batches 3–4 (`b0003`–`b0004` — Pareto-Pruned)** | **`P2-2`** full 8-dimension rubric gate + §4.1 scaffolding pruning / routing ablations + Round-2 zero-hardcoding & `điểm hiệu quả token` optimization | `~15M – 40M` | Final accuracy-per-token & latency polish with zero undesirable-success flags, hardened for unseen Round 2 private tasks. |
| **Round 2 — Final Private Test Submission (31/12/2026, `00:00–23:59`)** | **`R2-1`** complete: §7 hardened `uid 65534` `--read-only` `--network none` self-check PASS, `code.zip` (`<= 1 GB`) matches image `WORKDIR` file-for-file, `image.tar.gz` (`<= 2 GB`, `linux/amd64`, `harbor==0.27.0`), `bao_cao_ky_thuat.pdf` (`<= 5` pages), zero secrets, `VNPTAI_MODELS` `v-flash`-first verified, offline wheels verified, GUI screen-only verified, Google Drive direct links + `sha256sum` verified | `0` local (BTC executes image on private split; max 3 uploads, **last counts**) | Clean, zero-DQ Private Test delivery optimizing both task score and **token efficiency (`điểm hiệu quả token`)**. |
