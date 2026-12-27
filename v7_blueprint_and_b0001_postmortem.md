# Forensic Postmortem (`b0001` = 48.2/100), Cross-Version Audit, Literature Synthesis & v7.0 Harness Blueprint

> [!IMPORTANT]
> **Executive Diagnosis:** The `48.2/100` score on `b0001` is **NOT** primarily a model-intelligence failure — when `v6.0` actually finishes a task, its accuracy is high (evidenced by **17/18 = 94.4%** on graded examples and a `48.2` score against only **42/100** structurally complete public trials). Rather, `b0001` suffered a **systemic wall-clock & execution-infrastructure collapse**: **74/100 trials hit `>=540s`**, only **29/100** reached `finish_task`, **44/100** missed required output files, and **44/100** left `db_diff n = 0` on state-mutating/email tasks — driven by 7 concrete, fixable engineering defects.

---

## Part 1: Deep Forensic Analysis of Batch `b0001` (All 100 Public Trials)

All figures below were extracted programmatically from the 100 trial directories in [kit/jobs/b0001](file:///e:/Code/AI/VNPTAI/vnptai/kit/jobs/b0001), cross-referenced against [document/eda_report.md](file:///e:/Code/AI/VNPTAI/vnptai/document/eda_report.md) and [kit/scripts/eval_report.py](file:///e:/Code/AI/VNPTAI/vnptai/kit/scripts/eval_report.py).

### 1.1. The Real Completion Health Matrix (Why 48.2/100 Happened)

| EDA Task Type | N | Avg Sec | `>=540s` | Main Turns | Subcalls | Retry Sleep (Avg) | Plan Submitted | Gate Approved | Output OK | DB/Mut OK (`n>0`) | **Structurally Complete (Both)** |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `CLI-Tabular` | 13 | 472.3s | 6 | 17.0 | 0.8 | 52.8s | 11 | 10 | 10/13 | 13/13 | **10/13 (77%)** |
| `CLI-Ops-Files` | 17 | 533.2s | 14 | 12.2 | 24.4 | 156.4s | 9 | 9 | 11/17 | 17/17 | **11/17 (65%)** |
| `CLI-Vision-Doc` | 8 | 466.7s | 5 | 14.5 | 16.0 | 78.8s | 5 | 5 | 6/8 | 8/8 | **6/8 (75%)** |
| `GUI-X11` | 12 | 463.6s | 5 | 21.0 | 7.2 | 45.3s | 4 | 1 | 10/12 | 11/12 | **9/12 (75%)** |
| **`WebAPI-Single`** | **30** | **550.0s** | **24** | **18.0** | **4.8** | **124.4s** | **11** | **9** | **15/30** | **5/30** | **5/30 (17%)** |
| **`WebAPI-Multi`** | **9** | **578.5s** | **9** | **13.7** | **3.3** | **169.1s** | **1** | **1** | **2/9** | **1/9** | **1/9 (11%)** |
| **`GUI-Desktop`** | **11** | **568.7s** | **11** | **23.6** | **3.0** | **121.8s** | **0** | **0** | **2/11** | **1/11** | **0/11 (0%)** |
| **TOTAL** | **100** | **524.6s** | **74** | **17.6** | **8.1** | **111.1s** | **41** | **35** | **56/100** | **56/100** | **42/100 (42%)** |

> [!CAUTION]
> **Look at the bottom three rows (`WebAPI-Single`, `WebAPI-Multi`, `GUI-Desktop`):**
> Together they represent **50% of the entire benchmark (50/100 tasks)**, yet only **6/50 (12%)** completed both required outputs and required DB/UI mutations!
> Meanwhile, on the other 50 tasks (`CLI-*` + `GUI-X11`), **36/50 (72%)** completed cleanly despite suffering 50–156s of 429 retry sleep.
>
> This mathematically explains the `48.2/100` score: ~38–40 points came from the 42 structurally complete tasks (~90%+ conditional accuracy!), plus ~8–10 partial-credit points from the ~15 `WebAPI-Single`/`GUI-Desktop` tasks whose `answer.json` was salvaged by Stage 4 auto-promote even though `db_diff n = 0` forfeited the `0.5` FullBonus and DB checks!

### 1.2. Time & Termination Forensics (Where 600 Seconds Disappeared)

| Metric | Value Across `b0001` (100 Trials) | % of 600s Budget |
|---|---:|---:|
| Average elapsed wall-clock | **524.6s** | 87.4% |
| Average LLM inference time | **308.2s** | 58.8% of elapsed |
| Average **429 Retry Sleep** (`1,548` retries = `11,102.6s`) | **111.1s** (up to **235.9s**!) | **21.2% of elapsed** |
| Average subcall / overhead time | **91.9s** | 17.5% of elapsed |
| Average container tool execution time | **13.3s** | 2.5% of elapsed |
| Gateway KV-cache hit rate | **0.00%** | — |

**Termination Reasons:**
- `46 / 100`: `late_trial_timeout_finalize` (aborted mid-flight at 555s–598s, overwhelmingly by `RateLimitError: 429`!)
- `29 / 100`: `finish_task` (clean completion!)
- `20 / 100`: `EMERGENCY_FLUSH_after_grace` (hit 575s grace wall!)
- `4 / 100`: `completed` (including hard 600s `AgentTimeoutError` cuts — 8 total `AgentTimeoutError` exceptions!)
- `1 / 100`: `FINALIZE_after_grace`

### 1.3. The 7 Proven Root Causes (Ordered by Point Impact)

#### Root Cause 1: The 429 Rate-Limit Death Spiral + Finalize Suicide Bug (~20–25 pts lost)
- **What happened:** `b0001` ran with `n_concurrent_trials = 4` ([jobs/b0001/config.json](file:///e:/Code/AI/VNPTAI/vnptai/kit/jobs/b0001/config.json)), while `v6.0` fired `v-pro` on **every turn**, plus parallel `inspect_image` (up to 3/trial), plus `batch_inspect_documents` (`487` `v-flash` calls), plus `gate_batch_critic` and `gui_crop_zoom`.
- **Why pacing failed:** [dispatcher.py](file:///e:/Code/AI/VNPTAI/vnptai/kit/vnpt_harness/control_plane/dispatcher.py#L28-L38) enforces `_GLOBAL_MIN_GAP_SEC = 0.45s` (~133 RPM!) and `_TIER_MIN_GAP_SEC["v-pro"] = 1.5s` (~40 RPM) — far above the team key's true RPM ceiling — with **no adaptive backoff (AIMD)** and **no cross-process coordination**. Result: **`1,548` HTTP 429 retries**, wasting **`111.1s/trial`** on average (and **160–236s/trial** on `d3` and `d5`!).
- **The Finalize Suicide Bug ([dispatcher.py](file:///e:/Code/AI/VNPTAI/vnptai/kit/vnpt_harness/control_plane/dispatcher.py#L497) + [agent.py](file:///e:/Code/AI/VNPTAI/vnptai/kit/vnpt_harness/agent.py#L1135)):**
  - At `remaining_sec <= 45.0` (i.e. `elapsed >= 555s`), `dispatcher.py` **refuses to retry a single 429** and raises `RateLimitError`.
  - Immediately, `agent.py:1135` **catches and swallows `RateLimitError`** as `late_trial_timeout_finalize` — **killing the FINALIZE grace window right before `submit_action_plan` AND preventing Harbor's built-in 2× `RateLimitError` retry from rescuing empty/uncommitted trials!**
  - Concrete proof: `d6.ap-dung-ma-giam-gia.s0107` staged `answer.json` at Turn 16, hit ONE 429 at `570s`, immediately aborted before `submit_action_plan`, and exited with `db_diff n = 0`!

#### Root Cause 2: Blind Stage 1 Prober on 4-Skin Web Apps & Multi-Service Mail (`WebAPI-Single` 5/30, `WebAPI-Multi` 1/9; ~22–28 pts lost)
- **What happened:** The 39 `BIZ_HTTP` tasks span 4 distinct web skins (`co-dien`, `tab-erp`, `quan-tri`, and **`mot-trang` SPA**) plus dual-service `shop.local` + `mail.local`.
- **Concrete trace proof:**
  - On `d1.cap-nhat-gia-hang-loat.s0101` (`BIZ_SKIN=mot-trang`), [probe.py](file:///e:/Code/AI/VNPTAI/vnptai/kit/vnpt_harness/container_pkg/probe.py#L251-L286) only fetched `/` (returning an empty SPA shell). The agent then burned **24 slow `v-pro` turns (~550s)** downloading `app.js`, grepping routes, writing 4 throwaway fetch scripts (`fetch_all.py`, `fetch_products.py`, `fetch_meta.py`, `fetch_detail.py`), and testing pagination — writing `solver.py` at `570s` and never executing it!
  - On `d5.don-hang-b2b.s0104` (an *Easy*, 2-file, 19KB task!), the agent burned **9 turns** brute-forcing `M-100..M-1001` URLs across `shop.local/mail` and `mail.local/mail` because `probe.py` didn't crawl the mail inbox or follow nav links.
  - Because `submit_action_plan` was never reached before `555s`, **33/39 `BIZ_HTTP` tasks finished with `db_diff n = 0`!**

#### Root Cause 3: `GUI-Desktop` (`GUI_HTTP`) Architectural Mismatch (`0/11` Completed; ~10–11 pts lost)
- **What happened:** All 11 `GUI_HTTP` tasks timed out (`>=556s`), **0/11** called `finish_task`, **10/11** had `db_diff n = 0`, and **9/11** had missing `/app/output/` files.
- **Why:**
  1. **PDF-in-Chromium trap:** On `d6.duyet-nghi-phep.s0100`, the agent spent **13 turns (~350s!)** clicking scroll/zoom/rotate inside Chromium's PDF viewer + 3 `gui_crop_zoom` calls just to read a 1-page policy PDF, leaving time to open only *one* leave request before dying at `563s`.
  2. **25–35s per single click:** Using `v-pro` (`13.5s`) + 429 sleeps (`12s`) for every trivial scroll/tab click + an extra `v-pro` `gate_gui_critic` (`14.4s`) on every `gui_act_commit` makes a 15–25 interaction workflow mathematically impossible inside 600s!
  3. **Stage 4 GUI output bug ([agent.py](file:///e:/Code/AI/VNPTAI/vnptai/kit/vnpt_harness/agent.py#L1452)):** `unrejected_timeout_rescue` explicitly checks `(not manifest.is_gui)`, so even when `d6.duyet-nghi-phep.s0100` staged `/tmp/work/staged_output/answer.json`, Stage 4 refused to promote it to `/app/output/answer.json`!

#### Root Cause 4: `v-pro:low` Latency Illusion & Zero `v-swift` Utilization
- **Empirical measurement across 2,566 `b0001` calls:**
  - `v-pro:low:main` (1,057 calls): **mean 13.8s** (`p50=9.7s, p90=31.1s, max=99.1s`, avg 1,157 out tokens)
  - `v-pro:medium:main` (664 calls): **mean 12.6s** (`p50=8.2s, p90=28.0s, max=102.1s`, avg 1,064 out tokens)
  - `v-flash:none:sub` (487 calls): **mean 5.7s** (`p50=2.4s`, avg 238 out tokens)
  - `v-swift` (from `v5.4` logs): **mean 2.5s–3.7s** (**5× faster than `v-pro`!**) — yet `v6.0` used `v-swift` **0 times**!
- **Key insight:** `v6.0`'s router assumed `v-pro:low` was "fast (`4–7s`)" ([router.py](file:///e:/Code/AI/VNPTAI/vnptai/kit/vnpt_harness/control_plane/router.py#L227)). In reality, `v-pro:low` averages **13.8s** — slower than `v-pro:medium` because `v6.0` routed giant `write_file(solver.py)` turns onto `low` while still thinking >1,000 tokens! Using `v-pro` for mechanical `ls`/`cat`/GUI-scroll turns burns ~150–250s per trial for zero cognitive benefit.

#### Root Cause 5: Self-Inflicted OOXML Guard Block on From-Scratch XLSX (`d2.bang-cong-luong`: `0/2`; ~2 pts lost)
- Containers do NOT have `openpyxl` or `pandas`. [container_pkg/_ooxml.py](file:///e:/Code/AI/VNPTAI/vnptai/kit/vnpt_harness/container_pkg/_ooxml.py) only implements `patch_xlsx` (editing an existing template), **not** creating a new multi-sheet `.xlsx` from scratch.
- When `d2.bang-cong-luong.s0100` needed a brand-new `/app/output/bang_luong.xlsx`, the agent wrote a clean stdlib builder in `solver.py`, and [guards.py](file:///e:/Code/AI/VNPTAI/vnptai/kit/vnpt_harness/control_plane/guards.py#L97-L104) **blocked it** (`BLOCKED (OOXML GUARD)`), sending the agent into a 585s timeout spiral.

#### Root Cause 6: `batch_inspect_documents` Storm + No Early-Convergence Discipline on Hard `CLI-Ops-Files` (~4–6 pts lost)
- Hard `d3` tasks (`30–52` files, `17–29` PDFs, `4–12` images) triggered up to 36–50 `v-flash` calls via `batch_inspect_documents`, spiking RPM and causing **160–208s** of 429 retry sleep, leaving no time to finish `solver.py` + `submit_action_plan`.
- Furthermore, `CONVERGE` only triggers at **420s** ([budget.py](file:///e:/Code/AI/VNPTAI/vnptai/kit/vnpt_harness/control_plane/budget.py#L94)), leaving barely 120s before `FINALIZE` (540s) — too late when a single `v-pro` + Gate + retry cycle takes 60–100s!

#### Root Cause 7: The "Easy Examples Illusion" (Calibration & Evaluation Gap)
- All 6 graded tasks in `tasks/examples/` are classified **`easy`** in [eda_report.md](file:///e:/Code/AI/VNPTAI/vnptai/document/eda_report.md#L59-L68): **0** `WebAPI-Multi`, **0** `GUI-Desktop`, **0** `GUI-X11`, **0** `mot-trang` SPA skins, **0** from-scratch XLSX tasks.
- Thus `v6.0` scored **17/18 (94.4%)** on examples while already averaging **373–430s** on *easy* tasks — masking the wall-clock cliff that exploded on Medium/Hard Public-100 tasks!

---

## Part 2: Cross-Version Comparative Analysis (`v2` → `v4` → `v5` → `v6`)

We audited all branches (`origin/feat/vnpt-harness-v2` `67dbb07`, `feat/vnpt-harness-v5` `37fd880`, `feat/vnpt-harness-v6` `2b3cded`, `origin/verification_evaluation_stage` `d41adfc`) and 50+ historical jobs in `kit/jobs/`.

| Dimension | `v2` (`67dbb07`) | `v4` (`fix3`) | `v5.4` (`37fd880`) | `v6.0` (`2b3cded`) | **What to Keep vs. Discard for `v7.0`** |
|---|---|---|---|---|---|
| **Main Loop Brain** | `v-swift` + `v-pro` rescue | Mixed + `v-pro` | `v-swift` main (`2.5s`) + `v-pro` compiler + `v-flash` commit | **100% `v-pro`** (`13.5s`) | **Hybrid Asymmetric:** `v-pro` owns *all* planning, policy logic, solver code, & auditing; `v-swift` executes *only* fast stateless mechanical/nav/GUI-scroll steps (`2.5s`). **Keep `v-flash` banned from main loop & commits.** |
| **Graded Examples** | 4/6 (0.777) | 5/6 (0.854) | 3/6–4/6 (0.50–0.77) | **17/18 (94.4%, `0.959` mean, `pass^3=5/6`)** | **Keep `v6.0`'s Pro-owned unified solver & Layer B Policy Auditor** — that is what jumped accuracy from 0.55 → 0.96! |
| **Avg Wall-Clock (Examples)** | 291–327s | 350–446s | **169–233s** | 373–430s (**524.6s** on `b0001`!) | **Recover `v5.4`'s speed (<220s avg)** via Zero-LLM Stage 1 Deep Compiler + AIMD RPM Pacer + `v-swift` mechanical execution! |
| **Commit Boundary** | Manual shell commit | Manual shell commit | `v-flash` commit (buggy!) | **Transactional `commit_exec.py` + `commit_ledger.json`** | **Keep `v6.0`'s transactional idempotent `commit_exec.py`** (0 duplicate-send bugs, 302-safe, auto-relock!) + add `--dry-run` & semantic readback! |
| **Pre-Commit Gate** | Basic `v-pro` gate | `v-pro` gate | 2-layer gate | **Layer A deterministic + Layer B `v-pro` Policy Auditor** | **Upgrade:** Add **counterfactual edge-case tracing**, **portal-form schema validation**, and **correction trace memory** across retries! |
| **OOXML / Container SDK** | Ad-hoc scripts | Basic `_ooxml.py` | `patch_xlsx` only | `patch_xlsx` + strict OOXML guard | **Extend `_ooxml.py`** with first-class `create_xlsx()` + `clone_and_add_sheet()` + LibreOffice recalc! |
| **GUI Engine** | Weak (`0–1/2` synth) | SoM neon boxes | SoM boxes + `v-pro` | Ruler-only + `gui_act_commit` crosshair | **Keep crisp rulers + crosshair**, add **multi-page sweep macros** (`gui_capture_sweep`), **single-frame visual eviction**, and **batch-level manifest verification**! |
| **Stage 4 Eval Insights** (`verification_evaluation_stage`) | — | — | 9-layer attribution + `eval_report.py` | Used for `EVAL_LEDGER.md` | **Keep** `eval_report.py` + 9-layer attribution; fix **repair amnesia**, **critic variance**, and enforce **Tier-2 14-task Public Pilot Gate** before `b0002`! |

---

## Part 3: Scientific Literature Synthesis (Harness Engineering Frontier)

> [!NOTE]
> **API Terms & Licensing Notice (Required by Scientific Literature Skills):**
> This research utilized the `literature-search-arxiv` and `literature-search-openalex` skills. Please review the arXiv API Terms of Use at https://info.arxiv.org/help/api/index.html and the OpenAlex Terms at https://help.openalex.org/, and always verify individual paper licenses before reuse. License records have been saved under `.licenses/`.

Integrating [research.md](file:///e:/Code/AI/VNPTAI/vnptai/research.md) with 2024–2026 peer-reviewed & arXiv research reveals **7 evidence-backed principles** that directly govern our `v7.0` architecture:

1. **Code as Agent Harness — Absorb Predictable Work into Deterministic Infrastructure:**
   - *Code as Agent Harness* ([arXiv:2605.18747](https://arxiv.org/pdf/2605.18747v1)), *SWE-agent* ([arXiv:2405.15793](https://arxiv.org/pdf/2405.15793v3)), and *Agentless* ([arXiv:2407.01489](https://arxiv.org/pdf/2407.01489v2)) establish that **hybrid neuro-symbolic harnesses** ([research.md](file:///e:/Code/AI/VNPTAI/vnptai/research.md#L3)) outperform pure ReAct loops by shifting deterministic discovery, parsing, state machines, and verification into code — reserving LLM reasoning for policy semantics and edge cases.
   - *Don't Blame the Large Language Model* ([arXiv:2607.03691](https://arxiv.org/pdf/2607.03691v2)) and *What Makes a Harness a Harness* ([arXiv:2606.10106](https://arxiv.org/pdf/2606.10106v1)) confirm that harness middleware swings benchmark scores by **10–30+ points** on identical model weights.
2. **Avoid Multi-Agent Split-Brain; Use Strictly Typed Generalist–Specialist Composition:**
   - *Why Do Multi-Agent LLM Systems Fail?* (MAST, [arXiv:2503.13657](https://arxiv.org/pdf/2503.13657v3), 1,731 citations) proves unconstrained multi-agent handoffs fail from specification drift and verification gaps (exactly what happened in `v5`).
   - *Agent S2* ([arXiv:2504.00906](https://arxiv.org/pdf/2504.00906v1)) shows compositional delegation succeeds when **cognitive planning (`v-pro`)** is cleanly decoupled from **stateless grounding/navigation execution (`v-swift`)** via a typed plan contract.
3. **Eliminate Visual History Contamination ("Clicking the Past"):**
   - *Clicking the Past: When Screen History Misdirects Computer-Use Agents* ([arXiv:2612.33907](https://arxiv.org/pdf/2612.33907v1), Dec 2026) demonstrates across 3B–397B VLMs that retaining older screenshots in prefill pulls click coordinates toward **stale previous locations**! Grounding/action calls MUST see **only the single current frame** plus compact textual state.
4. **Simple Observation Masking + Append-Only Context Beats Complex Summarization:**
   - *The Complexity Trap* ([arXiv:2508.21433](https://arxiv.org/pdf/2508.21433v3)) proves deterministic **observation masking** (keeping action/reasoning traces while masking aged verbose tool outputs to disk bookmarks) matches or outperforms LLM summarization with zero distortion. Combined with **append-only prefix stability** (`sort_keys=True`, moving dynamic state deltas/notices to the tail of the latest turn), it preserves KV-cache prefix hits and eliminates context rot.
5. **Early Incremental & Contrastive Test-Time Verification + Correction Traces:**
   - *interwhen* ([arXiv:2602.11202](https://arxiv.org/pdf/2602.11202v4)), *Reflective MCTS (R-MCTS)* & *CorrectionPlanner* ([research.md](file:///e:/Code/AI/VNPTAI/vnptai/research.md#L9-L24)) show that end-only single-pass verification catches errors too late and suffers from blindspots. Combining **in-flight execution assertions** + **adversarial counterfactual policy auditing** + retaining explicit **self-correction traces** (so retries are explicitly conditioned on the prior failure mode) dramatically improves recovery and prevents "repair amnesia".
6. **Procedural Workflow Memory (AWM) — Generalized Routines, Zero Overfitting:**
   - *Agent Workflow Memory (AWM)* ([arXiv:2409.07429](https://arxiv.org/pdf/2409.07429v1), ICML 2025; +51.1% relative gain on WebArena) and *EMHO* ([arXiv:2610.08432](https://arxiv.org/pdf/2610.08432v2)) distill reusable, parameterized procedural workflows (e.g., *SPA API discovery*, *multi-host mail+ERP reconciliation*, *in-browser PDF sweep*) that slash step count and variance on unseen tasks.
7. **Optimize for Consistency (`pass^k`) & Trajectory Health, Not Lucky `pass@1`:**
   - *$\tau$-bench* ([arXiv:2406.12045](https://arxiv.org/pdf/2406.12045v1)) and *AgentLens* ([arXiv:2605.12925](https://arxiv.org/pdf/2605.12925v5)) prove that binary pass/fail on easy tasks hides "lucky passes" (e.g. passing at 580s). Measuring **$pass^k$** and **end-state database/output invariants** across a stratified hard pilot is mandatory before any full batch run.

---

## Part 4: The Full `v7.0` Blueprint — "Neuro-Symbolic Deterministic-Core Harness"

**Design North Star:** Maximize **accuracy**, **consistency ($pass^k$)**, and **100% structural completion** across all 4 topologies (`CLI_DATA`, `BIZ_HTTP`, `GUI_HTTP`, `GUI_X11`) and unseen Round 2 tasks — targeting **avg runtime `<220s`** (leaving `>380s` safety headroom!), **`<5s` retry sleep**, and **`80–90+ / 100`** on `b0002`+.

```mermaid
flowchart TD
    subgraph S0["Stage 0: Cross-Process AIMD Rate Governor & Telemetry Bus"]
        RPM["File-Locked Token Bucket + AIMD Pacer (Zero 429 Storms, Retry Down to rem=10s)"]
    end

    subgraph S1["Stage 1: Zero-LLM Deep Environment Compiler (<=5s, 0 Tokens)"]
        P1["E3 SHA-256 Snapshot + 7-Dir Inventory + Capabilities"]
        P2["4-Skin Web & Mail Auto-Crawler (SPA app.js AST/Regex + SSR Nav/Forms + Mail Inbox)"]
        P3["Document & Schema Compiler (pdftotext -layout, XLSX JSON, XML, DOCX, Chronological Policy Index)"]
        P4["Deploy Container SDK (/tmp/work/sdk.py: paginate, create_xlsx, patch_xlsx, gui_sweep)"]
    end

    S1 --> ROUTER{"Deterministic Topology & Difficulty Router + AWM Procedural Playbooks"}

    ROUTER -- "CLI_DATA / BIZ_HTTP" --> S2A
    ROUTER -- "GUI_HTTP / GUI_X11" --> S2B

    subgraph S2A["Stage 2A: Non-GUI Plan-Compile-Verify Loop"]
        A1["v-pro (medium): Policy Spec Extraction (policy_spec.json) + Single Unified Extraction/Crawl"]
        A2["v-pro (medium): Author /tmp/work/solver.py + Self-Verifying Assertions + Dry-Run Commit Plan"]
        A3["v-swift (2.5s): Fast Mechanical Runs / Detail Fetches / Syntax Tweaks (Optional)"]
        A1 --> A2 --> A3
    end

    subgraph S2B["Stage 2B: GUI Plan-Sweep-Commit Engine"]
        G1["gui_capture_sweep: Multi-Page PDF / Table Scroll Sweep in 1 Tool Call (Auto-Orient)"]
        G2["v-pro (medium): Build Complete gui_scope_manifest + Policy Verification (Single-Frame Context)"]
        G3["v-swift (2.5s): Fast Macro Navigation / Form Fill -> Crosshair-Verified gui_act_commit"]
        G1 --> G2 --> G3
    end

    S2A --> GATE
    S2B --> GATE

    subgraph GATE["Stage 3: Dual-Layer Adversarial Pre-Commit Gate (Fail-Closed)"]
        L1["Layer A (Deterministic 0-Token): E3 SHA-256, Expected Paths, Schema/OOXML Recalc, Mutation URL/Form Check, Idempotency"]
        L2["Layer B (Fresh-Context v-pro Red-Team Auditor): Policy Clause Matrix + 2-Record Counterfactual Hand-Trace"]
        L1 --> L2
    end

    GATE -- "REJECT + Correction Trace (v-pro medium -> xhigh)" --> S2A
    GATE -- "APPROVE" --> COMMIT

    subgraph COMMIT["Stage 4: Transactional Idempotent Executor + Semantic Readback"]
        C1["commit_exec.py --dry-run -> execute (commit_ledger.json, 302-safe, auto-relock)"]
        C2["Semantic Readback (Verify Actual Mutated Field Values via GET / Output Hashes / GUI Final Frame)"]
        C3["Conditioned Bounded Repair (With Correction Trace, Works for ALL Topologies incl. GUI Outputs)"]
        C1 --> C2 --> C3
    end

    S0 -. "Governs all LLM calls" .-> S2A
    S0 -. "Governs all LLM calls" .-> S2B
    S0 -. "Governs all LLM calls" .-> GATE
```

---

### Layer-by-Layer Engineering Specification

#### Layer 0: Cross-Process Adaptive AIMD Rate Governor & Smart Infra Resilience (`control_plane/dispatcher.py`, `control_plane/budget.py`, `agent.py`)
1. **Cross-Process Shared File-Locked AIMD Pacer:**
   - Replace in-process `_GLOBAL_MIN_GAP_SEC = 0.45` with a cross-process file-locked state (`/tmp/vnpt_ai_pacer.json` + `fcntl.flock` on Linux/WSL, fallback to `asyncio.Lock` on Windows) tracking a global inter-request gap `gap_sec` (initialized at `1.8s` ≈ 33 RPM across the whole team key).
   - **AIMD Rule:** On any HTTP 429 (`idg_00000429`), multiplicatively increase `gap_sec = min(6.0, gap_sec * 1.45)` and broadcast `cooldown_until = now + retry_after`. On 8 consecutive non-429 calls, additively tighten `gap_sec = max(1.0, gap_sec - 0.12)`.
   - **Subcall Concurrency Caps:** Bound `batch_inspect_documents` to `concurrency=2` and parallel `inspect_image` to `Semaphore(2)`. Run official `track2 batch run` at **`-n 2`** (or `-n 3` once Tier-2 pilot confirms `<5s` retry sleep!).
2. **Fix the Finalize Suicide Bug:**
   - Lower the 429 retry cutoff in `dispatcher.py` from `remaining_sec > 45.0` to **`remaining_sec > 10.0`** (capping each sleep at `min(wait_s, max(1.0, remaining_sec - 8.0))`).
   - In `agent.py`, only swallow `_INFRA_PASSTHROUGH` (`RateLimitError`, `APIConnectionError`, `ServiceUnavailableError`) into `late_trial_timeout_finalize` **IF** the trial already has committed mutations (`commit_ledger` / `gui_commits > 0`) or staged deliverables! If **zero work is staged/committed**, **re-raise** so Harbor's free 2× infra retry re-runs the trial cleanly instead of locking in `0.0`!
3. **Earlier Wall-Clock Phase Discipline (`budget.py`):**
   - `0–330s`: `NORMAL` (Extraction, Solving, Dry-Run)
   - `330–480s`: `CONVERGE` (Mandatory transition to `submit_action_plan` / GUI commit sweep — **90s earlier** than v6's 420s!)
   - `480–565s`: `FINALIZE` (Up to 4 wrap-up turns with full 429 retry protection; never abort mid-commit!)
   - `565–595s`: `EMERGENCY_FLUSH` -> Stage 4 Promotion + Post-Audit.

---

#### Layer 1: Zero-LLM Deep Environment Compiler (`container_pkg/probe.py`, `container_pkg/_http_client.py`, `container_pkg/_ooxml.py`, `container_pkg/sdk.py`)
Goal: Eliminate 70–85% of exploratory LLM turns before Turn 0 even starts (in `<=5s`, `0` LLM tokens).

1. **Universal 4-Skin `BIZ_HTTP` Auto-Introspector:**
   - **SPA Detection (`mot-trang` & any JS-rendered portal):** Detect `<script src="*.js">` when visible HTML text is minimal (`<500` chars) or SPA markers exist. Download the JS bundle(s) to `/tmp/work/extracted/js/`, statically extract:
     - All API paths (`/api/...`) grouped by HTTP method (`GET` vs `POST`/`PUT`/`PATCH`/`DELETE`),
     - Payload field names & form dialog specs near each mutating route,
     - Automatically `GET` `/api/v1/me` (or config endpoint) + first page (and pagination metadata `total`, `offset`, `nextOffset`, `limit`) of every discovered GET collection into `/tmp/work/extracted/api_catalog.json`!
   - **SSR Multi-Page Auto-Crawler (`co-dien`, `tab-erp`, `quan-tri`):** Across ALL resolved `.local` hosts (`shop.local`, `mail.local`, `erp.local`, etc.), crawl landing pages + up to 20 depth-1 nav links concurrently (8 threads, 3s timeout/req). Extract structured HTML tables (headers, row counts, sample rows, detail-link templates, pagination params) and **every `<form>`'s exact `method`, `action`, and `<input>`/`<select>` names** into `/tmp/work/portal_map.json`!
   - **Auto Mail Inbox Dumper:** Whenever any host exposes `/mail` or `/inbox`, automatically parse the inbox table and fetch all visible message bodies + attachment URLs (up to 30 messages) into `/tmp/work/extracted/mail_inbox.json`!
2. **Complete Pure-Stdlib OOXML Engine (`_ooxml.py` + `extract.py`):**
   - Add **`create_xlsx(dst_path, sheets_spec, recalc=True)`** and **`clone_and_add_sheet(src, dst, ...)`** to `_ooxml.py` — supporting clean multi-sheet creation with inline strings, numbers, Excel formulas, basic formatting, and automatic LibreOffice `--headless --convert-to xlsx` recalculation + `#REF!/#NAME?/#VALUE!/#DIV/0!` audit!
   - Expose `extract.py xlsx-create --spec <json> --out <dst.xlsx>` and importable `from _ooxml import create_xlsx, patch_xlsx, dump_xlsx`.
3. **Chronological Policy & Document Compiler:**
   - Run `pdftotext -layout` (preserving column alignment in tables!) on all non-scanned PDFs.
   - Build a clean **`/tmp/work/policy_index.json`** sorting base policies vs. addenda/overrides/errata chronologically by extracted effective dates, flagging scanned PDFs & images cleanly so `v-pro` knows *on Turn 0* exactly which files require vision.
4. **Pre-Deployed Container SDK (`/tmp/work/sdk.py`):**
   - Provides 1-line authenticated helpers: `sdk.get_json(url)`, `sdk.get_all_paginated(url)` (handles `offset`/`nextOffset`/`page` automatically!), `sdk.fetch_html_tables(url)`, `sdk.load_xlsx(path)`, `sdk.create_xlsx(...)`, `sdk.patch_xlsx(...)`, `sdk.write_staged_json(rel, obj)`. Zero boilerplate debugging!

---

#### Layer 2: Role-Separated Asymmetric Model Routing & Context Architecture (`control_plane/router.py`, `control_plane/memory.py`, `control_plane/context_builder.py`)

| Role | Model & Effort | Latency | Exact Scope (Zero Overlap / Zero Split-Brain) |
|---|---|---|---|
| **Strategic Planner, Policy Compiler & Solver Author** | `v-pro` (`medium`, escalate `xhigh` on hard gate retry) | ~12s | Turn 0 plan, `policy_spec.json`, authoring/patching `/tmp/work/solver.py` + `commit_plan`, complex visual synthesis (stamps/handwriting/tables), GUI decision manifest (`gui_scope_manifest`), and Gate recovery. |
| **Independent Adversarial Pre-Commit Auditor** | `v-pro` (`medium`, fresh zero-history context) | ~12–15s | Clause-by-clause policy audit + 2-record counterfactual trace + mutation scope verification. |
| **Fast Mechanical & GUI Navigation Worker** | **`v-swift`** (no thinking) | **~2.5s** | Routine `run_shell` readback/inspection, deterministic `solver.py` execution & trivial path/syntax fixes, GUI reversible navigation (`scroll`, `open row`, `fill form` from `v-pro`'s approved `gui_plan.json`), and fast crosshair-sanity check on GUI commits. **NEVER authors policy logic or approves batch commits.** |
| **Bulk Leaf OCR / Oversized Text Extractor** | `v-flash` (`128K`, capped `concurrency=2`) | ~2–3s | Stateless `batch_inspect_documents` (only for `>=4` scanned PDFs/images) and `summarize_large_doc` (`>35K` chars), with **mandatory `v-pro` high-DPI escalation** for any handwriting, red stamp, strikethrough, checkmark, or total conflict. |

**Append-Only Context + Deterministic Observation Masking (`memory.py`):**
- Keep `[system_prompt, pinned_manifest, tool_definitions]` **100% byte-identical** across every turn (`sort_keys=True`, zero volatile timestamps/counters in the prefix) to maximize KV-cache hits.
- Inject dynamic `state_delta`, `phase`, and `correction_trace` ONLY as a compact footer appended to the latest `tool`/`user` message.
- Apply **Simple Observation Masking** ([arXiv:2508.21433](https://arxiv.org/pdf/2508.21433v3)): preserve the full sequence of `assistant` tool calls & reasoning decisions, while masking raw tool outputs older than `K=6` turns into 1-line disk bookmark pointers (`[masked 4.2KB -> bookmark obs_004]`), keeping prompt length flat and preventing both context overflow and window amnesia!

---

#### Layer 3: Rebuilt Visual-Action GUI Engine (`container_pkg/gui_driver.py`, `stages/gui_engine.py`)
Designed to lift `GUI-Desktop` (`GUI_HTTP`) from **`0/11` → `85%+`** and `GUI-X11` from **`9/12` → `95%+`**:

1. **Multi-Page Capture Sweep Macro (`gui_capture_sweep` — 1 Tool Call Replaces 10–15 Turns!):**
   - For Chromium PDF viewers and scrollable item lists/tables: executes a single container-side sweep (`reset zoom Ctrl+0` optional -> capture frame 1 -> `Page_Down` / `scroll` -> wait settle -> capture frame 2 ... up to `N` frames, stopping automatically when `diff_pct < 0.1%`!).
   - **Auto-Orientation Check:** If a PDF page renders sideways/upside-down, supports lossless 90°/180°/270° local PNG rotation in `gui_driver.py` (pure stdlib RGB buffer transform — zero browser-UI rotate-button fighting!).
   - Returns up to 4 crisp frames to a **single `v-pro` call**, reading an entire policy PDF or entire leave/voucher table in **15 seconds instead of 350 seconds**!
2. **Strict Single-Frame Visual Context ("Anti-Clicking-the-Past", [arXiv:2612.33907](https://arxiv.org/pdf/2612.33907v1)):**
   - Every visual grounding or GUI action turn sees **ONLY the single latest screenshot** (all prior frames evicted to 1-line text notes), completely eliminating stale-coordinate prefill contamination.
3. **Batch-Verified `gui_scope_manifest` + Fast Execution Loop:**
   - **Phase 1 (Read & Decide — `v-pro`):** Capture policy PDF + full list sweep -> inspect each candidate item's detail/attachments -> write complete `/tmp/work/gui_plan.json` (`{item_id: {in_scope, decision, reason_code, evidence}}`).
   - **Phase 2 (Single Batch Policy Audit — `v-pro`):** Run ONE fresh-context `v-pro` audit over the ENTIRE `gui_plan.json` vs extracted policy & scope (verifying zero out-of-scope touches and exact reason codes).
   - **Phase 3 (Fast Verified Execution — `v-swift` + Crosshair):** Execute navigation/form fills via `v-swift` (`2.5s/turn`) with batched `gui_act_reversible` macros (`click + clear_first + type + select`). On each `gui_act_commit`, verify the magenta crosshair crop using fast `v-swift` (`2.5s`) — escalating to `v-pro` ONLY if confidence `< 0.85` or `diff_pct == 0`!
4. **Fix GUI Deliverable Promotion (`agent.py` + `post_audit.py`):**
   - Remove the `not manifest.is_gui` exclusion when `manifest.requires_output_files == True`: any GUI task that requires `/app/output/answer.json` gets the exact same Stage 4 promotion & expected-path verification as CLI/BIZ tasks!

---

#### Layer 4: Neuro-Symbolic Verification, Counterfactual Auditing & Correction Traces (`stages/verifier_gate.py`, `stages/post_audit.py`, `container_pkg/commit_exec.py`)

1. **Mandatory Policy-Spec Compilation & Embedded Solver Assertions:**
   - `solver.py` must load inputs programmatically, enforce every clause from `policy_spec.json`, and run **executable invariants** before exiting 0:
     - Non-zero parsed records (`assert total_parsed > 0`),
     - Exhaustive partition check (`in_scope + out_of_scope == total_candidates`),
     - Bidirectional boundary date trace (explicitly logging events shifted OUT and prior-period events shifted INTO target period),
     - Exact JSON schema & type check (`int` vs `str`, no `NaN`/`None`/sentinels unless policy-mandated).
2. **Layer A Deterministic Gate Enhancements (0 Tokens):**
   - **Portal Mutation Schema Validator:** Cross-checks every URL, HTTP method, and form/JSON field in `external_mutations` against Stage 1's discovered `<form>` / `app.js` API catalog (catches wrong endpoint paths, missing required form fields, and wrong HTTP verbs *before* sending a single POST!).
   - **`commit_exec.py --dry-run`:** Validates every staged output path, every mutation URL/method/idempotency key, and `commit_script` syntax/AST safety before Gate approves.
3. **Layer B Adversarial Counterfactual `v-pro` Auditor:**
   - Fresh context containing verbatim `instruction`, chronological `policy_docs`, `solver.py`, `solver_output`, `staged_deliverables`, and `external_mutations`/`commit_script`.
   - **Active Falsification Prompt:** Instead of passive approval, the auditor MUST select **2 concrete edge-case records** (e.g., closing-day boundary, addendum override, highest/lowest threshold, out-of-scope decoy) and **hand-trace them line-by-line** against `policy_docs` and `solver.py` before emitting its JSON verdict!
   - **Low-Variance Calibration:** Log critic calibration metrics (precision/recall on known buggy vs. clean traces in Tier 0.5) so we eliminate both false-approves and false-rejects.
4. **Self-Correction Trace Memory (`CorrectionPlanner`, No Repair Amnesia):**
   - Whenever Gate rejects or Post-Audit fails, persist `/tmp/work/correction_trace.json` recording `[attempt_k, defect, quoted_clause, solver_hash, what_was_tried]` and inject it into the next `v-pro` retry (`medium` on Retry 1, `xhigh` on Retry 2) and into Stage 4 Bounded Repair so the agent NEVER repeats a failed patch!
5. **Real Semantic Post-Commit Readback (`post_audit.py`):**
   - After `commit_exec.py` runs and auto-relocks `commit_mode = "readonly"`, Stage 4 does not merely check HTTP 200 — it fetches the mutated entity URLs and checks that expected status/price/quantity/reply strings actually appear in the readback HTML/JSON!

---

## Part 5: Execution Roadmap & Promotion Gate (Before `b0002`)

Do **NOT** run `b0002` until every tier below passes cleanly (preserving the ~123M remaining token quota for high-value official batches):

| Phase | Scope | Exact Exit Gate |
|---|---|---|
| **Phase 1 — P0 Infrastructure & Speed Fixes** | Cross-process AIMD RPM pacer; fix `remaining_sec > 10s` 429 retry + infra re-raise on empty trials; move `CONVERGE` to `330s`; add `_ooxml.create_xlsx()`; fix Stage 4 GUI output promotion. | **Tier 0 (`0` tokens):** 100% pass on expanded unit/replay suite (`90+` tests). |
| **Phase 2 — Stage 1 Deep Compiler & Hybrid Routing** | 4-skin `BIZ_HTTP` auto-crawler (SPA `app.js` introspector + SSR nav/forms + mail inbox dumper); `/tmp/work/sdk.py`; `v-pro` planner + `v-swift` mechanical router; append-only + observation masking. | **Tier 1 (`6` Examples × `k=2`):** **12/12 (100% pass)**, `pass^2 = 6/6`, avg runtime **`<200s`**, avg retry sleep **`<5s`**. |
| **Phase 3 — GUI Sweep Engine & Counterfactual Gate** | `gui_capture_sweep` macro + local auto-rotate; single-frame visual context; batch `gui_scope_manifest` audit + fast `v-swift` crosshair commit; Layer B 2-record counterfactual trace + `correction_trace.json`. | **Tier 2 (`14`-Task Stratified Hard Public Pilot at `-n 2`):** **14/14 (100%)** structural completion (`db_diff > 0` on all mutating tasks, all expected outputs pass post-audit), **0/14 timeouts**, avg **`<280s`**, avg retry sleep **`<8s`**. |
| **Phase 4 — Official `b0002` Run** | Run `track2 batch run --batch-id b0002 -n 2` (or `-n 3` if Tier-2 proves zero 429s). | Target: **>=95/100 structurally complete**, **80–90+/100 leaderboard score**, ~25–30M tokens! |

### Stratified 14-Task Tier-2 Public Pilot Checklist (Directly Targeting Every `b0001` Failure)
1. `GUI-Desktop` (2): `d6.duyet-nghi-phep.s0100`, `d1.duyet-phieu-chi-gui.s0104`
2. `WebAPI-Multi` (2): `d5.don-hang-b2b.s0104`, `d5.doi-chieu-ba-ben.s0100`
3. `WebAPI-Single` (3 across skins): `d1.cap-nhat-gia-hang-loat.s0101` (`mot-trang`), `d6.ap-dung-ma-giam-gia.s0107`, `d6.cong-tac-phi.s0100`
4. `CLI-Tabular` (2): `d2.bang-cong-luong.s0100`, `d2.dien-gia-tri.s0100`
5. `CLI-Ops-Files` Hard (2): `d3.khoi-phuc-sao-luu.s0100`, `d3.ra-soat-du-lieu-ca-nhan.s0100`
6. `CLI-Vision-Doc` Hard (1): `d4.tong-theo-cua-hang.s0104`
7. `GUI-X11` (2): `d2.duyet-chi-quy.s0100`, `d4.xem-bao-cao.s0100`

---

## Part 6: Cited Literature & Sources

**Retrieved via `literature-search-arxiv`:**
1. *Code as Agent Harness* (2026) — https://arxiv.org/pdf/2605.18747v1
2. *Natural-Language Agent Harnesses* (2026) — https://arxiv.org/pdf/2603.25723v2
3. *Recursive Agent Harnesses* (2026) — https://arxiv.org/pdf/2606.13643v1
4. *Don't Blame the Large Language Model: How Agent Harness Evolution Shapes Coding Agent Quality* (2026) — https://arxiv.org/pdf/2607.03691v2
5. *What makes a harness a harness: necessary and sufficient conditions for an agent harness* (2026) — https://arxiv.org/pdf/2606.10106v1
6. *EMHO: EMbodied Agent Harness Optimization via Experience Traces* (2026) — https://arxiv.org/pdf/2610.08432v2
7. *interwhen: A Generalizable Framework for Steering Reasoning Models with Test-time Verification* (2026) — https://arxiv.org/pdf/2602.11202v4
8. *Clicking the Past: When Screen History Misdirects Computer-Use Agents* (2026) — https://arxiv.org/pdf/2612.33907v1
9. *AgentLens: Revealing The Lucky Pass Problem in SWE-Agent Evaluation* (2026) — https://arxiv.org/pdf/2605.12925v5
10. *The Complexity Trap: Simple Observation Masking Is as Efficient as LLM Summarization for Agent Context Management* (2025) — https://arxiv.org/pdf/2508.21433v3
11. *Agent S2: A Compositional Generalist-Specialist Framework for Computer Use Agents* (2025) — https://arxiv.org/pdf/2504.00906v1
12. *Why Do Multi-Agent LLM Systems Fail?* (2025) — https://arxiv.org/pdf/2503.13657v3
13. *Agent Workflow Memory (AWM)* (2024/ICML 2025) — https://arxiv.org/pdf/2409.07429v1
14. *$\tau$-bench: A Benchmark for Tool-Agent-User Interaction in Real-World Domains* (2024) — https://arxiv.org/pdf/2406.12045v1
15. *Agentless: Demystifying LLM-based Software Engineering Agents* (2024) — https://arxiv.org/pdf/2407.01489v2
16. *SWE-agent: Agent-Computer Interfaces Enable Automated Software Engineering* (2024) — https://arxiv.org/pdf/2405.15793v3

**Retrieved via `literature-search-openalex`:**
17. *Why Do Multi-Agent LLM Systems Fail?* (2025, 1,731 citations) — https://doi.org/10.52202/085713-4082
18. *UI-TARS: Pioneering Automated GUI Interaction with Native Agents* (2025, 1,054 citations) — https://doi.org/10.48550/arxiv.2501.12326
19. *TheAgentCompany: Benchmarking LLM Agents on Consequential Real World Tasks* (2025, 654 citations) — https://doi.org/10.52202/085713-0315
20. *AI Agents vs. Agentic AI: A Conceptual taxonomy, applications and challenges* (2025, 1,101 citations) — https://doi.org/10.1016/j.inffus.2025.103599

**Local Reference:** [research.md](file:///e:/Code/AI/VNPTAI/vnptai/research.md) (Hybrid Neuro-Symbolic Architecture, R-MCTS, CorrectionPlanner, AWM, $pass^k$ Reliability, Adversarial/Memory Hygiene).
