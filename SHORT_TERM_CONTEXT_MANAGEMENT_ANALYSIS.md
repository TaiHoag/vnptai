# Deep Inspection & Empirical Analysis of Short-Term Context Management (`vnpt_harness` v6.0)

> **Scope**: Section 5.3 — *Short-Term: Managing the Active Context Window* (First tier of the Three-Tier Agent Memory Hierarchy)  
> **Target Architecture**: `vnpt_harness` v6.0.0 — *Pro-First Transactional Harness* (`branch: context_memory_management`, commit `2b3cded`, compared against `v5.4` baseline `37fd880`)  
> **API Spec Ground Truth**: [`VNPT-AI-Hackathon-2026_LLM-API-Integration_v1.2.pdf`](document/VNPT-AI-Hackathon-2026_LLM-API-Integration_v1.2.pdf) (§3.1 `64K`/`128K` context windows; §3.8 per-model **TPD/TPM quotas**)  
> **Empirical Corpus**: All **106 Track 2 tasks** (`6` examples + `100` public) + **12 persisted gateway trajectories** + `v6.0` `EVAL_LEDGER.md` runs (`k=3` canary + GUI & Hard public pilots)  
> **Reproducible Experiment Suite**: [`kit/scripts/experiment_short_term_context.py`](kit/scripts/experiment_short_term_context.py)

---

## Update: All `v6.1` Production Fixes Landed & Calibrated Benchmarks (86/86 Tests Passing)

All six `v6.0` P0 defects, the `v6.1` policy-read deadlock, all **8 experiment/simulator flaws**, and the consensus hardening upgrades have been implemented in `kit/vnpt_harness/` and [`kit/scripts/experiment_short_term_context.py`](kit/scripts/experiment_short_term_context.py) (verified by **86 passing unit tests** in `kit/tests/`):

- **Canonical policy schema + Option A/B + silent bookmarking**: [`probe.py`](kit/vnpt_harness/container_pkg/probe.py) sorts override/newest policy docs *before* allocating previews (`24K` total / `12K` per doc; `0` truncated docs across 106 tasks). [`context_builder.py`](kit/vnpt_harness/control_plane/context_builder.py) & [`verifier_gate.py`](kit/vnpt_harness/stages/verifier_gate.py) read `detected_dates` and `text_preview`/`text`. Policy reads (`read_file`, `run_shell`, policy `load_bookmark`) are exempt up to **`16,000` chars unchopped** (Option B) AND silently persisted to `/tmp/work/bookmarks/obs_NNN.txt` so S1 masking 4 turns later always emits both `source=<paths>` and `load_bookmark('obs_NNN')`.
- **Compact valid Excel schema cards + Turn-1 static trim**: [`probe.py`](kit/vnpt_harness/container_pkg/probe.py) & [`context_builder.py`](kit/vnpt_harness/control_plane/context_builder.py) emit strictly valid JSON schema cards (`row_count`, `header_row`, `headers`, `sample_rows[:2]`), dropping broken XLSX fences from **`15 → 0`**; removed non-GUI `helper_cheatsheet` and `summarize_large_doc` from GUI tasks and compressed `submit_action_plan` (`511 → 394` tok), lowering 106-task Turn-1 mean to **`5,750.3`** (`v6.1`: **`5,216.6`**).
- **Exact offline BPE + S1 `16K/4K` / S2 `32K` / S3 `54K` ladder + zero `user -> user`**: [`memory.py`](kit/vnpt_harness/control_plane/memory.py) replaces `chars / 2.7` (`-24.1%` error on VN JSON) with `deepseek_tokenizer.json` BPE (`0.0%` error) + PNG IHDR resolution-aware image tokens, triggers S1 batched observation masking at `input >= 16K` & `reclaimable >= 4K` (preserving errors & last 4 turns), embeds S2 `<epoch_checkpoint>` at the end of `messages[1]`, skips orphaned leading `user`/`tool` frames on GUI compaction to guarantee **zero `user -> user` adjacency**, and uses non-destructive S3 turn-local `max_tokens`/`window_turns_override`.
- **Leaf `v-swift` vision + safe GUI Gate**: [`tools.py`](kit/vnpt_harness/control_plane/tools.py) & [`agent.py`](kit/vnpt_harness/agent.py) keep the main loop pure `v-pro` and `gui_crop_zoom` on `v-pro` (`use_pro=True`), while defaulting `inspect_image` to `v-swift` (`use_pro=False`) with automatic `v-pro` (`medium`) escalation whenever `v-swift` flags `needs_pro_escalation: true`. [`verifier_gate.py`](kit/vnpt_harness/stages/verifier_gate.py) moves mutable `gui_notes` to `<gui_commit_request>`, distills `> 6,000`-char policy docs once via **`v-pro` (`medium`)** into a frozen `gui_commit_rubric` (`<= 6,000` chars kept verbatim), downsamples `context_b64` to `640×360` (`~300` tok vs `~1,500` tok) via pure-stdlib PNG box-downsampling whenever 1:1 `crop_b64` is attached (`-28.8K` tok / 24 commits), and allows `low` effort only on strictly routine repeat approvals (`commit_idx >= 3`, zero prior rejections, verified decision, no exception/reason_code/ambiguity).
- **TPM pacer, effort stability, Probe A, & tool hygiene**: [`dispatcher.py`](kit/vnpt_harness/control_plane/dispatcher.py) adds a rolling-60s per-tier TPM soft pacer (`v-pro: 48K`, concurrency `2`; hard non-GUI tasks should run at `-n 1` until actual tokens/trial drop under `~220K`); [`router.py`](kit/vnpt_harness/control_plane/router.py) removes `step % 5` & GUI `gui_act_reversible` effort flips; [`kit/scripts/probe_prefix_cache.py`](kit/scripts/probe_prefix_cache.py) provides a read-only 4-call live TTFT + `cached_tokens` probe (env-only, never reads credential files).

### Calibrated Post-Fix Benchmark Summary (`experiment_results_v6.json`)

| Experiment (Calibrated, Real VN Text, S1 `16K/4K`, Zero `user -> user`) | `v6.0` Baseline | **`v6.1` Fixed** | Verified Delta |
|---|---:|---:|---|
| **Exp 1 (106 tasks):** Broken XLSX fences / Broken date sorts / Starved policies | `15` / `14` / `18` | **`0` / `0` / `0`** | All 3 data-corruption bugs eliminated |
| **Exp 2 (Real VN JSON 19K):** Token counter error (`chars/2.7` vs `deepseek_tokenizer.json`) | `-24.1%` (`7,037` vs `9,275`) | **`0.0%`** (`9,275` exact) | Eliminates silent Vietnamese/JSON overflow |
| **Exp 3 (`BIZ_HTTP_26T`, effort flips, fair Zone 2):** Raw / Uncached (`KV Hit %`) | `429,491` / `214,915` (`50.0%`) | **`374,824` / `76,472` (`79.6%`)** | **`-12.7%` raw TPD, `-64.4%` uncached** (`5` S1 masks) |
| **Exp 3 (`CLI_D3_30T`, effort flips, fair Zone 2):** Raw / Uncached (`KV Hit %`) | `637,292` / `263,228` (`58.7%`) | **`576,209` / `97,905` (`83.0%`)** | **`-9.6%` raw TPD, `-62.8%` uncached** (`6` S1 masks) |
| **Exp 3 (`GUI_HTTP_24T`, effort flips, fair Zone 2):** Raw / Uncached (`KV Hit %`) | `218,066` / `108,482` (`50.3%`) | **`194,108` / `47,964` (`75.3%`)** | **`-11.0%` raw TPD, `-55.8%` uncached** |
| **Exp 4 (GUI Critic, 24 commits, mutating `gui_notes`, 300/1500 img):** Raw `v-pro` / Uncached | `320,976` / `312,512` (`2.6%`) | **`100,296` / `53,192`** *(+ `~8K` 1-time `v-pro` rubric)* | **`~-66%` raw `v-pro` TPD, `-83.0%` uncached** |

---

## Executive Summary: What `v6.0` Fixed, What Remains Broken, and New `v6.0` Crises

Commit `2b3cded` (`v6.0.0` Pro-First Transactional Harness) delivered a major accuracy jump on graded examples (**`17/18 = 94.4%`**, `0.9593` mean reward on `k=3`) by eliminating the `v5.4` split-brain (`v-swift` main loop $\leftrightarrow$ `v-pro` `solver_compiler.py`) and introducing idempotent transactional commits ([`commit_exec.py`](kit/vnpt_harness/container_pkg/commit_exec.py)).

However, auditing `v6.0` strictly against **Section 5.3 (Managing the Active Context Window)** and the updated **API `v1.2` per-model quotas** reveals that **short-term context management was largely untouched in `memory.py` (`±31` lines) while context pressure on `v-pro` became dramatically tighter**:

### `v5.4` $\to$ `v6.0` Short-Term Context Audit Scorecard

| Finding / Mechanism | `v5.4` State | `v6.0` State (`2b3cded`) | Verdict |
|---|---|---|---|
| **1. Split-Brain Compiler & Cross-Model Main-Loop Thrashing** | `v-flash` T0 $\to$ `v-swift` $\to$ `v-pro` `solver_compiler` (Call #2 dropped `instruction` + `policy_docs`!) | Unified `v-pro` main loop; `solver_compiler.py` deleted; added `summarize_large_doc` (`128K` `v-flash`) | **FIXED** (eliminated blind compiler repair & cross-model cache cold-starts) |
| **2. `24K` Premature Shrink Ratchet** | Shrank `window_turns` `14 -> 4` at `29.4%` of 64K window | Raised pre-call guard to `54,000` est. tokens (with `turn_max_tokens` `12K–20K`), **but** still uses inaccurate `chars/2.7` and ratchets permanently down to **`window_turns = 2`** on spikes! | **PARTIALLY FIXED** (normal runs safe, spike floor worsened `4 -> 2`) |
| **3. `v-pro` Per-Model Quota Wall (`v1.2.pdf` §3.8)** | `v-swift` bore ~88% of tokens (`50M` TPD / `66.7K` TPM) | **NEW CRISIS:** `v-pro` has ONLY **`40M` TPD & `53,300` TPM** (`73.3%` of team quota in `v-swift`/`v-flash` sits unused!). `v6.0` pilots project **`36.7M–39.0M` (`91.7%–97.4%` of `v-pro` 40M TPD)** & `4.17×` TPM overload at `-n 3` (`575s–581s` near-timeouts!) | **CRITICAL NEW REGRESSION** |
| **4. Upfront Prefill & System Prompt Bloat** | Turn-1 mean `6,329.9` tok; `1,364` / `1,997` tool tok; `12K` policy cap; `4K` broken XLSX JSON | **WORSENED:** Turn-1 mean rose **`+9.7%` $\to$ `6,946.2` tok** (max `12,885`); tools rose to `1,537` / `2,312` tok (`submit_action_plan` = `515` tok); `context_builder` raised policy cap to `24K` & XLSX to `5K`, still producing **`15/24` broken JSON fences** & **`325` duplicate visual paths** | **WORSENED** |
| **5. `probe.py` vs. `context_builder` / `verifier_gate` Key Mismatches** | Hidden (`probe.py` wrote `detected_dates` & `text_preview`) | **NEW SILENT CORRUPTION:** `context_builder.py:249` reads `doc.get("dates")` (always `[]` $\to$ chronological sort broken on `14` tasks!); `verifier_gate.py:67,80` reads `val.get("dates")` & `v.get("text")` (always `""` $\to$ skips per-doc truncation and **drops entire policy docs wholesale** when `>56K`!); `probe.py:972` still caps previews at `4K`/doc (`18` docs truncated despite `24K` cap!) | **CRITICAL NEW BUG** |
| **6. Zone-2 `gui_scope_manifest` JSON Corruption (`memory.py:260`)** | No `gui_scope_manifest` field | **NEW SILENT CORRUPTION:** Added `gui_scope_manifest` to `memory.state` without Step-3 trimming; when `>4,000` chars, `json.dumps` quote-escaping expands `wrapped` past `4,000` chars and `wrapped[:4000]` slices **mid-string into invalid JSON (`JSONDecodeError`)**, wiping `items_status` & `confirmed_rules`! | **CRITICAL NEW BUG** |
| **7. Main-Loop KV-Cache Append-Only Violations (`memory.py`)** | 4 retroactive mutations (`_age_decay`, `_collapse_args`, GUI image eviction, front shift + chronological inversion) | **UNFIXED / WORSENED:** Tightened `RECENT_FULL_WF_TURNS` `6 -> 4` & `RUN_SHELL_COLLAPSE_CHARS` `3,000 -> 2,400` (mutates history **2 turns earlier**!); GUI keeps `2` images in `raw_history` & still mutates Turn $t-2$ every turn; `router.py` flips `reasoning_effort` `low`/`medium` every 5 turns. Main-loop KV hit rate stays **`41.6%–65.2%`** | **UNFIXED / WORSENED** |
| **8. Subcall KV-Cache Ordering (`verifier_gate.py`)** | Batch critic retry `0.73%` hit; GUI 12x critic `0.38%` hit | **WORSENED:** Batch critic retry **`1.35%` hit**; GUI critic `max_gui_critic_calls` **DOUBLED `12 -> 24`** & upgraded to `medium` effort while still placing `crop_b64` FIRST $\to$ **`0.45%` hit (`402,656` uncached `v-pro` tokens / 24 commits!)** | **WORSENED** |
| **9. Stale Tool Name & Schema-Handler Bugs** | `pages="3-5"` rendered `1-3`; duplicate livelock alert; missing `readback_urls`; PDF double-render card | `readback_urls` **FIXED**; `inspect_image(box=...)` crop **FIXED**. **STILL BROKEN:** `pages="3-5"` renders `1-3`; duplicate livelock alert; `doc_vision_ocr.md` double-render; **NEW BUG:** `memory.py:766,800` livelock alerts instruct `v-pro` to call **deleted tool `compile_policy_solver`**! | **PARTIALLY FIXED + 1 NEW BUG** |

---

## 1. The New Constraint Landscape: `v-pro` `40M` TPD / `53.3K` TPM Quota Wall (Experiment 2)

[`VNPT-AI-Hackathon-2026_LLM-API-Integration_v1.2.pdf`](document/VNPT-AI-Hackathon-2026_LLM-API-Integration_v1.2.pdf) (§3.8, p. 10) introduced explicit **per-model rate and daily quotas** (`6:5:4` split of the `200K` TPM / `150M` TPD team budget, plus `20 RPM` total):

| Model Tier | Context Window | Tokens / Minute (TPM) | Tokens / Day (TPD) | Share of Total Team Quota | Current `v6.0` Utilization |
|---|---:|---:|---:|---:|---|
| **`v-flash`** | `128K` | `80,000` | `60,000,000` (`60M`) | `40.0%` | Minimal (only `batch_inspect_documents` triage & `summarize_large_doc`) |
| **`v-swift`** | `64K` | `66,700` | `50,000,000` (`50M`) | `33.3%` | **~0%** (AI-Guard HTTP 400 fallback only!) |
| **`v-pro`** | `64K` | **`53,300`** | **`40,000,000` (`40M`)** | **`26.7%`** | **~95%+ of all `v6.0` trial tokens!** |
| **Total Team Key** | — | `200,000` (`20 RPM`) | `150,000,000` (`150M`) | `100.0%` | **Severe single-tier bottleneck on `v-pro`** |

### Quantitative Impact on `v6.0` Live Pilots (`EVAL_LEDGER.md`)

| `v6.0` Benchmark Run (`EVAL_LEDGER.md`) | Mean Wall Time (vs. 600s) | Mean Tokens / Trial | 100-Task Projection | **% of `v-pro` `40M` Daily Cap** | Root Cause of `near_timeout` & Quota Pressure |
|---|---:|---:|---:|---:|---|
| `examples_v6_5` (`k=3`, 6 easy/med tasks) | `393.4s` | `260,329` | `25.29M` | **`63.2%`** | Safe on easy examples, already tight for 2 runs/day |
| `public_pilot_v6_r2` (5 hard public tasks) | **`575.2s`** | `359,371` | `36.67M` | **`91.7%`** | **Dangerously close to `40M` `v-pro` cap** + 429 pacing stalls |
| `gui_pilot_v6_r2` (4 GUI public tasks) | **`580.7s`** | `388,751` | `38.97M` | **`97.4%`** | **2-image `raw_history` + `24×` uncached `v-pro` GUI critics!** |

- **TPM Concurrency Math at `-n 3` (`README.md` recommended batch flag):** At an average `v-pro` call size of `~18,500` tokens (`~15K` prompt + `~3.5K` reasoning/completion), `v-pro`'s **`53,300` TPM cap allows only `2.88` `v-pro` calls/minute across ALL parallel workers combined!** Three concurrent workers issuing 1 call every 15s demand **`222,000` TPM (`4.17×` over `v-pro`'s TPM cap!)**, directly causing HTTP `429` cooldown loops and `575s–581s` trial wall times.
- **Implication for Short-Term Context Engineering:** Every `1,000` unnecessary tokens shaved from `v-pro`'s active prompt across a 25-turn trial saves `25,000` `v-pro` tokens/trial (`2.5M` tokens/100 tasks = **`6.25%` of `v-pro`'s entire daily quota**) AND directly reduces `v-pro` TPM saturation & 429 stalls!

---

## 2. Full-Corpus Active Context Audit Across All 106 Tasks (Calibrated Experiment 1)

Running the fixed [`build_system_prompt()`](kit/vnpt_harness/control_plane/context_builder.py#L149), [`format_manifest_block()`](kit/vnpt_harness/control_plane/context_builder.py#L261), [`build_v61_progressive_manifest()`](kit/scripts/experiment_short_term_context.py#L365), and [`build_base_tools()`](kit/vnpt_harness/control_plane/tools.py#L55) across all **106 reconstructed task manifests** (Option A: policies `<= 12,000` chars verbatim at Turn 1, valid Excel schema cards with column headers, non-GUI cheatsheet stripped on GUI):

| Topology | Tasks ($N$) | Tools (tok) | Sys Prompt (Med / Max) | Pinned Block `v6.0`-fixed (Med / P90 / Max) | **`v6.0`-fixed Turn-1 Mean (P90 / Max)** | **`v6.1` Turn-1 Mean (P90 / Max)** |
|---|---:|---:|---:|---:|---:|---:|
| **`CLI_DATA`** | 41 | `1,686` | `1,464` / `1,625` | `2,692` / `6,417` / `8,481` | `6,002.5` (`9,609` / `11,673`) | **`5,276.1`** (`7,564` / `10,695`) |
| **`BIZ_HTTP`** | 42 | `1,686` | `1,339.5` / `1,694` | `2,945` / `3,687` / `3,944` | `6,113.4` (`6,947` / `7,209`) | **`5,626.9`** (`6,469` / `6,742`) |
| **`GUI_HTTP`** | 11 | `2,280` | `1,490` / `1,625` | `841` / `1,224` / `1,224` | `4,667.6` (`5,231` / `5,231`) | **`4,403.1`** (`4,965` / `4,965`) |
| **`GUI_X11`** | 12 | `2,280` | `1,008` / `1,008` | `1,083.5` / `1,859` / `1,869` | `4,610.7` (`5,249` / `5,259`) | **`4,323.2`** (`4,907` / `4,917`) |
| **All Tasks** | **106** | `1,686–2,280` | `1,304–1,490` | `2,692` / `6,417` / `8,481` | **`5,750.3`** (`7,148` / `11,673`) | **`5,216.6`** (`6,556` / `10,695`) |

- **Policy size reality (all 106 tasks):** `45` tasks have `0` text-policy chars, `36` have `1–4,500`, `25` have `4,501–10,933`, and `0` exceed `12,000`. Using **Option A (`<= 12,000` chars inline at Turn 1)** eliminates the `4,500`-char hide + `1,800`-char truncation deadlock (0 extra `v-pro` read turns!), while **Option B** exempts `> 12,000`-char policy reads up to `16,000` chars unchopped with silent bookmarking for later S1 reclamation.
- **Excel schema cards:** `0 / 24` broken JSON fences across the corpus (down from `15 / 24`), with every sheet's `row_count`, `headers`, and `sample_rows[:2]` visible on Turn 1.

---

## 3. Pre-Fix `v6.0` Baseline Diagnosis (By Section 5.3 Criteria)

### 3.1 Criterion 1: System Prompt Calibration & Verified Cross-Module Contradictions

#### Exact Token Footprint of All 11 `v6.0` System Prompts (Experiment 6)

| Prompt Site | Location | `v5.4` BPE Tok | **`v6.0` BPE Tok** | Delta | Calibration & Altitude Assessment |
|---|---|---:|---:|---:|---|
| **1a. Main Agent (`0` cards)** | [`context_builder.py:149`](kit/vnpt_harness/control_plane/context_builder.py#L149) | `280` | **`688`** | **`+145.7%`** | Bloated by `helper_cheatsheet` (`~180` tok) which duplicates commands already in Casebank cards, plus verbose prose rules without XML section tags. |
| **1b. Main Agent (`CLI_DATA`, 2 cards `d3`)** | [`context_builder.py:149`](kit/vnpt_harness/control_plane/context_builder.py#L149) | `1,360` | **`1,720`** | **`+26.5%`** | `43,000` tokens across 25 turns just for `messages[0]`! |
| **1c. Main Agent (`GUI_HTTP`, 1 card)** | [`context_builder.py:149`](kit/vnpt_harness/control_plane/context_builder.py#L149) | `1,261` | **`1,692`** | **`+34.2%`** | Good `GUI_HTTP` isolation warning (eliminated curl loops), **but** injects non-GUI `helper_cheatsheet` (`fetch-pages`, `xlsx-patch`, `xml-dump`, `hex-dump`) on GUI tasks! |
| **2. `gate_batch_critic`** | [`verifier_gate.py:567`](kit/vnpt_harness/stages/verifier_gate.py#L567) | `660` | **`547`** | **`-17.1%`** | **Improved!** Tighter 5-point rubric; still includes one hardcoded example string (`addr=`) and closing-day parenthetical. |
| **3. `gate_gui_critic`** | [`verifier_gate.py:815`](kit/vnpt_harness/stages/verifier_gate.py#L815) | `333` | **`307`** | `-7.8%` | Clean, well-calibrated. |
| **4. `post_audit_repair`** | [`post_audit.py`](kit/vnpt_harness/stages/post_audit.py) | `179` | **`164`** | `-8.4%` | Well-calibrated. |
| **5. `vision_batch_flash` / `pro`** | [`vision_batch.py:127,178`](kit/vnpt_harness/stages/vision_batch.py#L127) | `119` / `88` | **`119` / `88`** | `0%` | Well-calibrated. |
| **6. `gui_ground`** | [`gui_engine.py:259`](kit/vnpt_harness/stages/gui_engine.py#L259) | `110` | **`87`** | `-20.9%` | Cleaner without SoM blob instructions. |
| **7. `vision_inspect`** | [`agent.py:279`](kit/vnpt_harness/agent.py#L279) | `55` | **`77`** | `+40.0%` | Well-calibrated. |
| **8. `flash_large_doc` (NEW)** | [`agent.py:349`](kit/vnpt_harness/agent.py#L349) | — | **`39`** | NEW | Ultra-lean, textbook right-altitude prompt. |

#### Active Cross-Layer Prompt Contradictions in `v6.0`
1. **Ghost Deleted Tool in Livelock Alerts ([`memory.py:766,800`](kit/vnpt_harness/control_plane/memory.py#L766)):** `v6.0` deleted `compile_policy_solver`, yet `memory.py` still injects `"call compile_policy_solver instead of re-reading"` and `"proceed to compile_policy_solver / submit_action_plan"` into livelock alerts!
2. **Stale SoM `box_id` Guidance in `gui_workflow.md` vs. `v6.0` Direct `(x, y)` Engine:** `v6.0` removed noisy SoM boxes from `gui_driver.py` and `tools.py:gui_act_commit` (switching to crisp 50/100px rulers and exact `(x, y)`), **but** [`casebank/cards/gui_workflow.md`](kit/vnpt_harness/casebank/cards/gui_workflow.md#L7) was never updated and still instructs `v-pro`: *"Set-of-Marks `[id]` badges... Prefer `box_id` over raw coordinates."*!
3. **PDF Double-Rendering Contradiction ([`doc_vision_ocr.md:3`](kit/vnpt_harness/casebank/cards/doc_vision_ocr.md#L3)):** Still tells `v-pro` to manually run `extract.py pdf-pages` before calling `batch_inspect_documents`, even though `vision_batch.py` renders PDFs internally.
4. **Phantom `/tmp/work/state.json` on Non-GUI Tasks ([`memory.py:735`](kit/vnpt_harness/control_plane/memory.py#L735)):** Still tells `v-pro` `(authoritative, /tmp/work/state.json)` even though `sync_state_to_container` skips creating the file when `is_gui=False` and state starts empty.

---

### 3.2 Criterion 2: Token-Efficient Tool Design (`tools.py` & `agent.py`)

| Tool Name | Scope | `v5.4` Tok | **`v6.0` Tok** | Key `v6.0` Schema-Handler Audit Finding |
|---|---|---:|---:|---|
| **`submit_action_plan`** | All | `263` | **`515` (`+95.8%`)** | **33.5% of the entire non-GUI tool schema!** `readback_urls` fixed, `policy_checklist` & `commit_script` added, but verbose prose descriptions cost `12,875` tokens per 25-turn trial alone. Also includes GUI-only `processed_item_ids` on non-GUI tasks (and references non-existent tool name `` `gui_commit` `` instead of `` `gui_act_commit` `` at [`tools.py:217`](kit/vnpt_harness/control_plane/tools.py#L217)!). |
| `gui_act_commit` | GUI | `218` | **`257`** | Clean direct `(x, y)` upgrade. |
| `inspect_image` | All | `180` | **`196`** | `box` crop now actually implemented! **Warning:** defaults `use_pro=true`, pushing all OCR onto `v-pro`'s tight `53.3K` TPM cap! |
| `batch_inspect_documents` | All | `216` | **`195`** | **`pages="3-5"` STILL renders `1-3`** (`first_page` never passed in [`agent.py:1304-1310`](kit/vnpt_harness/agent.py#L1304-L1310)); `max_pages_per_pdf` & `escalate_patterns` still undocumented in `tools.py`. |
| `update_state` | GUI | `127` | **`177`** | Still excluded from all `83/106` non-GUI tasks; added `gui_scope_manifest` (which triggers the `memory.py:260` JSON corruption bug!). |
| `gui_act_reversible` | GUI | `123` | **`165`** | `ops` items still untyped `{"type": "object"}`. |
| `summarize_large_doc` | All | — | **`139`** | **Great new `v6.0` progressive-disclosure tool** (offloads `>35K`-char files to `128K` `v-flash`). |
| `run_shell` | All | `117` | **`135`** | Added `timeout_sec` (`10-180s`). |
| `gui_crop_zoom` | GUI | `103` | **`115`** | Defaults `use_pro=true` (`medium` effort!). |
| `load_bookmark` / `write_file` / `patch_file` / `finish_task` / `gui_observe` | — | `431` | **`404`** | Clean & concise. |
| **Non-GUI Total (`9` tools)** | `83` tasks | `1,364` | **`1,537` (`+12.7%`)** | **`38,425` `v-pro` tokens** per 25-turn trial! |
| **GUI Total (`14` tools)** | `23` tasks | `1,997` | **`2,312` (`+15.8%`)** | **`57,800` `v-pro` tokens** per 25-turn trial (`47%` of Turn-1)! |
| *(Shadow)* `read_file` | Runtime only | — | `0` (undoc) | [`agent.py:1357`](kit/vnpt_harness/agent.py#L1357) silently handles `read_file` when `v-pro` hallucinates it (`sed -n`). |

---

### 3.3 Criterion 3: Progressive Disclosure & Three Verified `v6.0` Silent Data-Corruption Bugs

#### Bug 1 — `probe.py` vs. `context_builder.py` & `verifier_gate.py` Schema Key Mismatch (Experiment 1 Proof)
[`probe.py:959,981`](kit/vnpt_harness/container_pkg/probe.py#L959) writes `"detected_dates"` and `"text_preview"` into `manifest.policy_docs` and `/tmp/work/policy_docs.json`. In `v6.0`, both [`context_builder.py:249`](kit/vnpt_harness/control_plane/context_builder.py#L249) and [`verifier_gate.py:67,80`](kit/vnpt_harness/stages/verifier_gate.py#L67) read the **wrong keys** (`"dates"` and `"text"`):
- **Broken Chronological Sort (`context_builder.py:249`, `14` benchmark tasks affected):** Passing `[{"path": "base_policy.pdf", "detected_dates": ["2026-01-01"]}, {"path": "z_newer_update.pdf", "detected_dates": ["2026-11-15"]}]` into `_sort_policy_docs_chronological()` returns **`base_policy.pdf` FIRST** because `doc.get("dates")` is always `[]`!
- **Silent Wholesale Policy Deletion (`verifier_gate.py:80`):** Passing `4 × 20,000`-char `probe.py` policy docs (`80,000` chars `> 56,000` cap) into `_truncate_docs_chronological()` yields `v.get("text", "") == ""` (`len == 0`), so per-document head/tail truncation **never executes** and `verifier_gate.py` **silently drops 2 entire policy documents (`doc_3.pdf`, `doc_4.pdf`) wholesale** from the Stage 2 Policy Auditor!
- **Dead Cap Mismatch (`probe.py:972` vs. `context_builder.py:39`):** `context_builder.py` raised `_INLINE_POLICY_CHAR_CAP` to `24,000` and XLSX cap to `5,000`, but `probe.py` was not updated — it still truncates every individual policy doc at **`4,000` chars** (`18` docs truncated across the corpus) and `xlsx_docs` at **`4,000` chars** (still producing **`15 / 24 = 62.5%` syntactically broken ```` ```json ```` fences**!), while `39` tasks still duplicate **`325` visual file paths**.

#### Bug 2 — Zone-2 `_serialize_bounded_state()` Produces Invalid JSON on GUI `gui_scope_manifest` Overflow (Experiment 2 Proof)
In `v6.0`, [`memory.py:328`](kit/vnpt_harness/control_plane/memory.py#L328) added `"gui_scope_manifest": {}` to `self.state`, but [`_serialize_bounded_state()`](kit/vnpt_harness/control_plane/memory.py#L224-L260) forgot to trim `"gui_scope_manifest"` in Step 3 (`for dict_key in ("extracted_files", "items_status"):`). When a 31-item GUI manifest exceeds `4,000` chars:
```python
# memory.py:259-260
wrapped = json.dumps({"_truncated": True, "_preview": payload[: max_chars - 64]}, ensure_ascii=False, sort_keys=True)
return wrapped[:max_chars]  # <-- Quote escaping expands wrapped > 4000, so [:4000] slices MID-STRING!
```
**Experiment 2 empirical verification:** `json.loads(_serialize_bounded_state(gui_state, 4000))` **crashes with `JSONDecodeError: Unterminated string`**, feeding corrupted JSON into `Zone 2` and erasing `items_status` and `confirmed_rules` right in the middle of a multi-item GUI workflow!

#### Bug 3 — `v6.0` `54K` Pre-Call Guard Still Permanently Ratchets `window_turns` Down to `2`
While raising the trigger from `24,000` (`v5.4`) to `54,000` (`v6.0`, [`agent.py:1132-1145`](kit/vnpt_harness/agent.py#L1132-L1145)) prevents premature shrinking on medium tasks, an `xhigh` recovery turn reserves `turn_max_tokens = 20,480` (leaving only `33,520` estimated input tokens before shrinking), still relies on `chars / 2.7` (underestimating dense Vietnamese/HTML by `12%–25%`), and permanently lowers `memory.window_turns` down to a floor of **`2` turns** with **zero recovery** on subsequent `low` turns!

---

### 3.4 Criterion 4: KV-Cache-Aware Context Design on `v6.0` (Experiments 3 & 4)

#### Why `v6.0` Actually Worsened Two KV-Cache Invariants
1. **Earlier Retroactive Arg Collapse (`memory.py:32-34`):** `v6.0` lowered `RECENT_FULL_WF_TURNS` from `6` $\to$ **`4`** and `RUN_SHELL_COLLAPSE_CHARS` from `3,000` $\to$ **`2,400`**, so `_collapse_write_file_args` now mutates Turn $t-4$ in-place on **every turn $t > 4$** (2 turns earlier than `v5.4`), still without `sort_keys=True`!
2. **Periodic `reasoning_effort` Flipping (`router.py:203-218`):** `v6.0` oscillates `v-pro` between `medium` and `low` (`step 0: medium` $\to$ `1..4: low` $\to$ `5: medium` $\to$ `6..9: low`; and every reversible GUI step flips `medium -> low -> medium`). On serving stacks where `reasoning_effort` injects a system/control prefix token, every flip invalidates the entire prefix cache!
3. **2-Image `raw_history` Mutation on GUI Tasks (`memory.py:689-692`):** Keeping the latest 2 screenshots inside `raw_history` still mutates Turn $t-2$ in-place on every GUI step (`_evict_images_from_content`), holding GUI KV-cache hit rate to **`41.6%–44.9%`** while adding `+2,000` raw `v-pro` tokens per turn!

#### Experiment 3 — Calibrated Fair KV-Cache Ablations (Real Manifests, Zone 2 on Both Arms, S1 `16K/4K`, Zero `user -> user`)

| Workload | Context Policy *(Symmetric Effort Modeling)* | Total Raw Prompt Tokens *(`v-pro` `40M` TPD)* | Prefix-Cached Tokens | **Uncached Prefill Tokens** *(TTFT)* | **KV-Cache Hit %** | S1 Masks |
|---|---|---:|---:|---:|---:|---:|
| **`BIZ_HTTP` (26T)** | `v6.0 Baseline` *(effort neutral)* | `429,205` | `234,160` | `195,045` | `54.56%` | 0 |
| | `v6.0 Baseline` *(effort flips prefix)* | `429,491` | `214,576` | `214,915` | `49.96%` | 0 |
| | **`v6.1` *(Option A + S1 `16K/4K` + Zone 2, effort neutral)*** | **`374,538` (`-12.7%`)** | `303,536` | **`71,002` (`-63.6%`)** | **`81.04%`** | **5** |
| | **`v6.1` *(effort flips prefix — steady router)*** | **`374,824` (`-12.7%`)** | `298,352` | **`76,472` (`-64.4%`)** | **`79.60%`** | **5** |
| **`CLI_D3` (30T)** | `v6.0 Baseline` *(effort neutral)* | `636,962` | `399,936` | `237,026` | `62.79%` | 0 |
| | `v6.0 Baseline` *(effort flips prefix)* | `637,292` | `374,064` | `263,228` | `58.70%` | 0 |
| | **`v6.1` *(effort neutral)*** | **`575,879` (`-9.6%`)** | `487,568` | **`88,311` (`-62.7%`)** | **`84.67%`** | **6** |
| | **`v6.1` *(effort flips prefix — steady router)*** | **`576,209` (`-9.6%`)** | `478,304` | **`97,905` (`-62.8%`)** | **`83.01%`** | **6** |
| **`GUI_HTTP` (24T)** | `v6.0 Baseline` *(effort neutral)* | `217,802` | `122,144` | `95,658` | `56.08%` | 0 |
| | `v6.0 Baseline` *(effort flips prefix)* | `218,066` | `109,584` | `108,482` | `50.25%` | 0 |
| | **`v6.1` *(Ephemeral Live Tail + Zone 2, effort neutral)*** | **`193,844` (`-11.0%`)** | `145,872` | **`47,972` (`-49.9%`)** | **`75.25%`** | 0 |
| | **`v6.1` *(effort flips prefix — steady `medium`)*** | **`194,108` (`-11.0%`)** | `146,144` | **`47,964` (`-55.8%`)** | **`75.29%`** | 0 |

#### Experiment 4 — Calibrated Stage 2 Critic Subcall Audit (Mutating `gui_notes`, `300`/`1500` Img Weights, & Frozen `v-pro` Rubric)

| Subcall & Arm (`24` GUI commits w/ mutating `gui_notes`, or Batch Retry #2) | Raw `v-pro` Tokens *(`40M` TPD)* | Cached Tokens | Uncached Tokens | **KV Hit %** | **Raw TPD Saved vs `v6.0`** |
|---|---:|---:|---:|---:|---:|
| **Batch Critic Retry #2** — Old dynamic-first (`sanity_warnings` before `policy_docs`) | `12,963` | `640` | `12,323` | `4.94%` | — |
| **Batch Critic Retry #2** — **Fixed static-first JSON key order** | `12,963` | **`11,488`** | **`1,475`** | **`88.62%`** | `0%` raw (`-88.0%` uncached) |
| **GUI Critic (`24` commits)** — `v6.0` images-first | `320,976` | `8,464` | `312,512` | `2.64%` | `0.0%` |
| **GUI Critic (`24` commits)** — `v6.1` buggy (`gui_notes` left in static prefix) | `319,680` | `15,440` | `304,240` | **`4.83%`** *(busted!)* | `0.4%` |
| **GUI Critic (`24` commits)** — `v6.1` raw policy static, `gui_notes` dynamic | `319,704` | `257,232` | `62,472` | **`80.46%`** | `0.4%` *(TTFT only)* |
| **GUI Critic (`24` commits)** — **`v6.1` frozen `v-pro` rubric (`>6K`) + `gui_notes` dynamic** | **`100,296`** *(+`~8K` 1-time distill)* | `47,104` | **`53,192`** | `46.96%` | **`~-66.3%` raw TPD** *(plus `-28.8K` from `640×360` `context_b64` downsampling!)* |

---

## 4. Experiment 7 — Gateway-Calibrated Trajectory Replay (`d1`–`d6`)

Note: live `v6.0` job directories (`examples_v6_5`, `public_pilot_v6_r2`, `gui_pilot_v6_r2`) are not on local disk in `kit/jobs/`, so [`experiment_short_term_context.py`](kit/scripts/experiment_short_term_context.py) auto-discovers `v6` jobs when present and currently falls back to the 6 archived local `v2.0.0` trajectories (`p0_tier1_*`). Because `sim_v60` uses `v6.0`'s larger prompt/tools on `v2.0.0` steps, the delta column is explicitly labeled `delta_vs_v2_recorded %` (harness prompt growth, not simulator error):

| Task (`v2.0.0` local fallback) | Steps | Recorded `v2` Prompt / Compl. | `sim_v60` Prompt (`delta_vs_v2 %`) | `v6.1` (S1 `16K/4K`) Prompt / Uncached (`KV Hit %`) | S1 Masks | **Raw Prompt Saved vs `v6.0`** |
|---|---:|---:|---:|---:|---:|---:|
| `d1.tra-cuu-doanh-so.s0001` | 20 | `237,056` / `17,415` | `247,045` (`+4.2%`) | **`229,811`** / `47,395` (`79.4%`) | 1 | **`-6.98%`** |
| `d2.tra-nhieu-ma.s0004` | 22 | `246,367` / `14,475` | `240,362` (`-2.4%`) | **`217,579`** / `46,651` (`78.6%`) | 1 | **`-9.48%`** |
| `d3.chuyen-du-lieu-cu.s0004` | 37 | `538,063` / `32,003` | `638,332` (`+18.6%`) | **`593,427`** / `92,035` (`84.5%`) | 2 | **`-7.03%`** |
| `d4.tong-tien-hoa-don.s0008` | 7 | `33,374` / `1,936` | `42,900` (`+28.5%`) | **`40,510`** / `7,118` (`82.4%`) | 0 | **`-5.57%`** |
| `d5.xep-lich-phong-van.s0001` | 29 | `317,229` / `17,671` | `323,980` (`+2.1%`) | **`311,851`** / `45,547` (`85.4%`) | 0 | **`-3.74%`** |
| `d6.huy-doi-don.s0002` | 25 | `191,691` / `6,549` | `271,569` (`+41.7%`) | **`263,190`** / `38,406` (`85.4%`) | 0 | **`-3.09%`** |

---

## 5. Final `v6.1` Architecture Status & Pre-100-Task Live Validation Protocol

### Implemented & Verified (`86/86` Unit Tests Passing)
1. **P0 Correctness & Data Integrity:** Canonical `detected_dates`/`text_preview` keys + `24K/12K` priority-first budgeting (`probe.py`, `context_builder.py`, `verifier_gate.py`); valid Excel schema cards (`0/24` broken fences); Zone-2 `gui_scope_manifest` clean compaction + valid-JSON binary search; `parse_pages("3-5") == (3, 3)`; deleted `compile_policy_solver` & duplicate livelock injection removed; `read_file` & `update_state` exposed; stale casebank cards fixed.
2. **Pro-First Short-Term Context Engine:** Exact `deepseek_tokenizer.json` BPE counter + PNG IHDR image tokens; Option A (`<=12K` policies verbatim) + Option B (`16K` exempt policy reads with silent bookmarking + path-preserving S1 reclamation); reversible S1 (`16K/4K`) / S2 (`32K`, `<epoch_checkpoint>` embedded in `messages[1]`) / S3 (`54K` non-destructive turn-local guard) with **zero `user -> user` adjacency**.
3. **`v-pro` `40M` TPD / `53.3K` TPM Protection:** Pure `v-pro` main loop (no `v-swift` split-brain); rolling-60s per-tier TPM soft pacer (`v-pro: 48K`, concurrency `2`); leaf `inspect_image` defaults to `v-swift` with automatic `v-pro` escalation on `needs_pro_escalation: true` (`gui_crop_zoom` stays on `v-pro`); GUI Gate moves `gui_notes` dynamic, distills `>6,000`-char policies once via `v-pro` (`medium`), downsamples `context_b64` to `640×360` when `crop_b64` is attached (`-28.8K` tok/24 commits), and gates `low` effort strictly to routine repeat approvals (`commit_idx >= 3`).

### Remaining Live Gateway Validation Before Full 100-Task Run
1. **Probe A (Live Prefix-Cache TTFT Check — `<30K` tokens):** Run [`kit/scripts/probe_prefix_cache.py`](kit/scripts/probe_prefix_cache.py) with `VNPTAI_BASE_URL` / `VNPTAI_API_KEY` exported in shell:
   - If warm `low -> low` TTFT drops `>= 25%` (or `cached_tokens > 0`): keep `S1_INPUT_THRESHOLD_TOK = 16_000` / `S1_MIN_RECLAIM_TOK = 4_000`.
   - If TTFT delta `< 15%` AND `cached_tokens == 0`: backend prefix caching is inactive — tighten S1 to `12_000 / 2_500`.
2. **Probe B (4-Task Canary + Concurrency Rule):** Run hard non-GUI tasks at **`-n 1`** until live `v6.1` canary trajectories confirm `v-pro` tokens/trial `< 220K` (since `2 × 345K / 48K = 863s > 600s` mathematically times out at `-n 2`), then replay those live `v6.1` `trajectory.json` files through Exp 7 to confirm `±3%` simulator calibration.
