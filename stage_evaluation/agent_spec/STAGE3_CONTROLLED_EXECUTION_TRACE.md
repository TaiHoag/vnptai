# Stage 3: Controlled Execution & Trace Capture — VNPT AI Hackathon 2026 (Track 2)

> **Purpose**: Self-contained, zero-prior-context technical audit of **Stage 3 (Controlled Execution & Trace Capture)** under the **E-T-C-L-O-V-G** Agent Harness Engineering taxonomy (Survey §8.4):
> - **§8.4.1 Controlled Rollouts & Reproducible Execution**
> - **§8.4.2 Trace-Native Evaluation**
> - **§8.4.3 Cost, Latency, and Resource Tracking**
>
> **Companion Documents**:
> - [STAGE1_TASK_BENCHMARK_GROUNDING.md](STAGE1_TASK_BENCHMARK_GROUNDING.md) — Benchmark rules, 4 topologies, all 6 example tasks & verifiers, all 100 public tasks (37 families).
> - [STAGE2_EVALUATION_READINESS.md](STAGE2_EVALUATION_READINESS.md) — Pre-run validation across Environment, Tools, Context State, Permission Boundaries, Budget Constraints, and Evaluators.
>
> **Scope of this audit (read-only)**: Audits Harbor 0.27.0's rollout/ATIF-v1.8 contract, `kit/track2/` reproducibility controls, every LLM/tool/retry call site in `kit/vnpt_harness/` v2.0.0, and empirical trace telemetry from real local runs (`kit/jobs/2026-12-24__14-27-17` and `kit/jobs/2026-12-25__10-20-17`). No harness code was modified.

---

## 1. Executive Summary: Stage 3 Trace & Execution Scorecard

| Sub-Stage (§8.4) | Organizer / Harbor 0.27.0 Layer | Current Harness (`vnpt_harness` v2.0.0) | Key Gaps Blocking Causal Diagnosis & Reproducibility |
|---|---|---|---|
| **8.4.1 Controlled Rollouts & Reproducibility** | Strong: pinned image digests (`IMAGES.txt`), task SHA-256 dirhash (`CHECKSUMS.json`), BuildKit `mtime` pinning (`mtime.py`), repeated rollouts (`track2 run -k N`), batch `manifest.json` with git `harness_version`. | **Partial**: atomic step flush, deterministic Stage 1 script upload, bounded step/time/retry loops. | Unclipped/unlogged sampling params (`top_p` omitted on `temperature=1.0` thinking calls; effective sampling params unlogged per step); wall-clock-driven phase branching (`420s/510s/570s`); unrecorded harness config (`context.metadata = None`); fixed GUI sleeps (`0.15s/0.35s`); all `/tmp/work/*` state/solvers/action_plans lost when container stops (never exported to `/logs/artifacts`). |
| **8.4.2 Trace-Native Evaluation** | Strong: ATIF-v1.8 schema natively supports `steps`, `tool_calls`, `observation`, `metrics`, `subagent_trajectories`, `extra`, plus `verifier/checks.json` & `artifacts/manifest.json`. | **Incomplete (Critical Blind Spots)**: logs main-loop & Stage 6 repair steps with base64/secret scrubbing and `response_id`. | **4 of 6 LLM call sites are UNLOGGED** (`inspect_image`, `verify_batch_plan`, `verify_gui_action`, `ground_target`) → missing `response_id`s & token divergence vs `AgentContext`; **`ContextOverflowError` loops silently unlogged** (proven **518s–528s** dark gaps in real trials!); `finish_reason`, retries, truncation recoveries, Delta State snapshots, and guard blocks are unlogged as structured fields. |
| **8.4.3 Cost, Latency & Resource Tracking** | Good coarse metrics: `result.json` records `model_usage` per model + 4 coarse lifecycle timestamps (`environment_setup`, `agent_setup`, `agent_execution`, `verifier`). | **Minimal**: tracks per-model token totals in `governor` and syncs to `AgentContext`. | **Zero** LLM vs tool-exec vs retry-sleep latency split; `governor.status_dict()` is dead code (never exported!); zero retry/overflow/livelock/guard/tool-error counters; zero per-stage token attribution (`probe` vs `extract` vs `gate` vs `gui` vs `repair`); zero `cached_tokens` hit-rate diagnostics (`0` cache hits observed in real runs). |

---

## 2. §8.4.1 Controlled Rollouts & Reproducible Execution

### 2.1 Rollout Unit Anatomy (What Harbor + `track2` Fixes & Captures)
A single rollout (Harbor **Trial**) runs inside `<jobs_dir>/<job_name>/<task_id>__<short_id>/` and produces:

| Artifact | Producer | Contents |
|---|---|---|
| `config.json` & `lock.json` | Harbor | Trial config (`job_id`, `n_attempts`, `timeout_multiplier`, `retry` policy with `include_exceptions` = `INFRA_ERRORS` and 30 `exclude_exceptions`). |
| `result.json` | Harbor | `task_checksum` (SHA-256 `dirhash`), `agent_info` (`name`, `version`, `model_info`), `agent_result` (`n_input_tokens`, `n_output_tokens`, `n_cache_tokens`, `model_usage`, `metadata`), `verifier_result`, `exception_info`, and 4 phase timestamps (`environment_setup`, `agent_setup`, `agent_execution`, `verifier`). |
| `agent/trajectory.json` | Harness (`BaseAgent`) | ATIF-v1.8 multi-step execution trace written into `self.logs_dir`. Mandatory for trial validity. |
| `artifacts/` + `artifacts/manifest.json` | Harbor | Collected files from `task.toml` `artifacts` (`/app/output`, E3 input dirs, sidecar `/out/db_diff.jsonl`, `/out/gui_diff.jsonl`, `/out/action_log.jsonl`) **plus** `/logs/artifacts` from `main`! |
| `verifier/{checks.json, reward.json, test-stdout.txt}` | Verifier (examples / server) | Per-check weighted scores (`p`, `f`) and per-gate booleans (`g`) from `btc_checks.Grader`. |
| `trial.log` | Harbor | Lifecycle log (`Stopping main service`, sidecar `verifier.collect` hook execution, OS validation notes). |

Reproducibility invariants enforced by `kit/track2/`:
- **Immutable Task Checksums** (`integrity.py`): Every task directory is hashed with `dirhash(..., "sha256")`; OS junk is stripped before hashing.
- **Deterministic Build Context** (`mtime.py`): File mtimes are derived from content SHA-256 (even-second DOS-zip-safe timestamps) before Docker builds so BuildKit never mixes files across tasks sharing the folder name `environment/`.
- **Pinned Base Images** (`IMAGES.txt`): All 5 base images are pinned by `@sha256:...` digest.
- **Variance Measurement (`-k`)**: Local dev runs support repeated rollouts via `track2 run -p <task> -k 3 ...` to expose variance across identical setups, while official public batches lock `n_attempts=1` (`track2 batch run`) and bind `harness_version` (git HEAD commit) into `manifest.json` (`pack.py`).

### 2.2 Sources of Accidental Variation & Replay Gaps in `vnpt_harness` v2.0.0

| Source | Exact Code Site | Impact on Reproducibility |
|---|---|---|
| **1. Unclipped & Unlogged Sampling Params** | [dispatcher.py:201-204](kit/vnpt_harness/control_plane/dispatcher.py#L201-L204) | `temperature = 1.0` when thinking/reasoning is active (`v-pro` critic, Stage 6 repair, error escalation, thinking `v-swift`) and `0.2` otherwise, matching VNPT's thinking-ON recommendation — **but** `top_p` (recommended `0.95` thinking-ON / `0.8` thinking-OFF) is omitted (leaving the low-probability tail unclipped if server default is `1.0`), and effective sampling params are never logged per step. *(Note: do not force `temperature <= 0.2` on thinking-ON calls or blindly pass `seed` — low temperature degrades reasoning / triggers `<think>` repetition loops into `finish_reason="length"` 16K-token cascades, and unsupported params return HTTP 500 on the VNPT gateway.)* |
| **2. Wall-Clock-Coupled Branching** | [governor.py:51-71](kit/vnpt_harness/control_plane/governor.py#L51-L71), [agent.py:522-594](kit/vnpt_harness/agent.py#L522-L594) | Phase transitions (`CONVERGE@420s`, `FINALIZE@510s`, `EMERGENCY_FLUSH@570s`), `no_tool_stop` guard (`remaining_sec > 90s`), and retry vetoes (`remaining_sec >= 90/60/45s`) depend on live gateway latency, not step counts — and none of them are tagged in the trace (`agent.py:523` even assigns `pending_notice` right before `break`, dropping it unlogged!). |
| **3. Randomized Retry Jitter & Shared-Key Concurrency** | [dispatcher.py:274,290,297,303,310](kit/vnpt_harness/control_plane/dispatcher.py#L274-L310) | `random.uniform(...)` backoff sleeps + concurrent trials (`-n 4`) competing for one gateway RPM limit alter request timing and retry outcomes across runs. |
| **4. Fixed GUI Render Sleeps** | [container_scripts.py:659,861,893,894](kit/vnpt_harness/stages/container_scripts.py#L890-L896) | `gui_driver.py` uses fixed `0.15s` inter-op and `0.35s` post-action sleeps (and `1.5s` after Xvfb restart) instead of waiting for visual stabilization — Chromium page loads or X11 dialogs can be captured mid-render. |
| **5. Ephemeral Working Artifacts Lost at Trial End** | [agent.py:471](kit/vnpt_harness/agent.py#L471), [container_scripts.py:13](kit/vnpt_harness/stages/container_scripts.py#L13) | All structured execution artifacts (`/tmp/work/env_manifest.json`, `state.json`, `policy_solver.py`, `solvers/v*.py`, `action_plan.json`, `bookmarks/`) live in `/tmp/work/` and vanish when `main` stops. Neither `/logs/artifacts/` nor `self.logs_dir/debug/` captures them. *(Note: any dev-artifact export must default to OFF on official batches so zip size stays well under 200 MB, and must be redacted host-side — never pass `api_key` into the container.)* |
| **6. Unrecorded Effective Harness Configuration** | [agent.py:521-540](kit/vnpt_harness/agent.py#L521-L540), [trajectory.py:182-199](kit/vnpt_harness/control_plane/trajectory.py#L182-L199) | `context.metadata`, `trajectory.agent.extra`, and `trajectory.extra` are all `None` in real runs. Effective `window_turns`, `max_steps`, `max_tokens_budget`, `timeout_sec`, resolved 3-tier model map, selected skill names, and git commit are not pinned inside the trial trace. |

---

## 3. §8.4.2 Trace-Native Evaluation (ATIF-v1.8 Audit)

### 3.1 ATIF-v1.8 Capabilities vs What `vnpt_harness` Actually Populates
Inspected directly from `harbor.models.trajectories` (Harbor 0.27.0):

| ATIF-v1.8 Field | Populated by `TrajectoryLogger`? | Notes / Missed Diagnostic Value |
|---|---|---|
| `Trajectory.schema_version` (`"ATIF-v1.8"`), `session_id`, `agent.{name,version,model_name}` | **Yes** | Validated & flushed atomically (`trajectory.json.tmp` → `os.replace`). |
| `Trajectory.agent.tool_definitions` | **Stale** | Set once at Stage 1 with `commit_unlocked=False` ([agent.py:508](kit/vnpt_harness/agent.py#L508)); never includes `run_shell_commit` or `patch_output_shell`. |
| `Trajectory.subagent_trajectories` / `ObservationResult.subagent_trajectory_ref` | **UNUSED (keep unused)** | Native ATIF-v1.8 mechanism for nested calls, **but intentionally avoid for portal safety**: unknown whether the competition portal's validator walks nested `subagent_trajectories` vs scanning top-level `steps`. Emit flat top-level `Step` entries linked via `extra.parent_step_id` / `extra.parent_tool_call_id` instead. |
| `Trajectory.extra` / `Agent.extra` / `FinalMetrics.extra` | **UNUSED** | All `None` — no rollout config, no retry/error/guard summary, no stage token breakdown. |
| `Step.{step_id, timestamp, source, model_name, reasoning_effort, message, reasoning_content, tool_calls, observation, metrics, llm_call_count}` | **Yes (main loop & repair only)** | Base64 URIs & secrets scrubbed; truncates `obs=8K`, `msg=12K`, `reasoning=6K`, tool arg strings `2K`. |
| `Step.extra` | **Partial** | Records `response_id`, `stage`, and (in main loop) `phase` & `livelock`. Missing `finish_reason`, `llm_latency_ms`, `tool_latency_ms`, `approx_prompt_chars`, `window_turns`, `state_version`, `retry_count`, `guard_blocked`, `exit_code`. |
| `Metrics.extra` / `ToolCall.extra` / `ObservationResult.extra` | **UNUSED** | Ideal structured slots for per-tool latency, exit code, bookmark ID, screen `diff_pct`, and gate verdict JSON. |

### 3.2 Complete Audit of All 6 LLM Call Sites (4 of 6 Are Invisible in `trajectory.json`!)

| # | Call Site | Purpose & Model Tier | Recorded in `governor` / `AgentContext`? | Recorded as `Step` in `trajectory.json`? | Trace Consequence |
|---|---|---|---:|---:|---|
| 1 | [agent.py:556](kit/vnpt_harness/agent.py#L556) | Main ReAct loop (`v-swift` / `v-flash` / `v-pro`) | Yes | **Yes** (`add_agent_step`) | Full trace — *except* `ContextOverflowError` retries and gateway/truncation retries are unlogged. |
| 2 | [stages/post_audit.py:113](kit/vnpt_harness/stages/post_audit.py#L113) | Stage 6 bounded repair (`v-pro low`) | Yes | **Yes** (`add_agent_step`) | Logged cleanly (`stage="post_audit_repair"`). |
| 3 | [agent.py:418](kit/vnpt_harness/agent.py#L418) | `_run_inspect_image` (used by `inspect_image`, `gui_observe`, `gui_crop_zoom`; `v-swift`/`v-pro`) | Yes | **NO** | Response `id` only echoed as text inside tool observation; prompt/completion tokens & reasoning **missing** from `trajectory.json`! |
| 4 | [stages/gate.py:253](kit/vnpt_harness/stages/gate.py#L253) | Stage 5 Batch Critic (`verify_batch_plan`, `v-pro medium`) | Yes | **NO** | Critic reasoning, prompt, raw verdict JSON, and token cost **missing** from `trajectory.json`! |
| 5 | [stages/gate.py:326](kit/vnpt_harness/stages/gate.py#L326) | Stage 5 Inline GUI Critic (`verify_gui_action`, `v-pro medium` + crop image) | Yes | **NO** | Same blind spot — invisible on every irreversible GUI click! |
| 6 | [stages/gui_engine.py:160](kit/vnpt_harness/stages/gui_engine.py#L160) | Stage 4B GUI Grounder (`ground_target`, `v-swift` + auto-zoom `v-pro low`) | Yes | **NO** | Recursive crop-zoom grounding calls & their `response_id`s completely vanish from `trajectory.json`! |

> **Contract Risk**: `kit/README.md` specifies: *"Ghi `trajectory.json` vào `self.logs_dir` sau mỗi bước (nội dung model trả lời và id response của call đó)"*. Whenever call sites #3–#6 execute (which happens on **every** batch gate, **every** image OCR task, and **every** GUI task), `trajectory.json` omits their model outputs, response IDs, and token counts — causing `trajectory.final_metrics` to disagree with `result.json`'s `agent_result.model_usage` and gateway billing logs!

### 3.3 Empirical Forensic Case Study: Real Local Rollout Traces (`kit/jobs/`)

Comparing the two completed local trials on `d1.tra-cuu-doanh-so.s0001`:

| Metric | `2026-12-24__14-27-17` (`z2rexEH`) | `2026-12-25__10-20-17` (`qWgvxi3`) |
|---|---|---|
| **Verifier Result** | `reward=0.0` (`p=0.0, f=0, g=1`) — both gates passed, all 4 checks failed (`thiếu answer.json`) | `reward=0.0` (`p=0.0, f=0, g=1`) — identical |
| **Harbor Phase Durations** | `env_setup`: `8.35s` · `agent_setup`: `0.14s` · `agent_exec`: **`567.40s`** · `verifier`: `19.40s` | `env_setup`: `11.64s` · `agent_setup`: `0.16s` · `agent_exec`: **`551.95s`** · `verifier`: `19.06s` |
| **Logged Steps** | 17 steps (7 `v-swift` extract + 6 `v-pro` repair + 4 sys/user) | 15 steps (5 `v-swift` extract + 6 `v-pro` repair + 4 sys/user) |
| **Logged Tokens (`trajectory` == `AgentContext`)** *(exact match only because both runs stalled in the `v-swift` `ContextOverflowError` loop until `FINALIZE@510s` — bypassing Stage 5 `verify_batch_plan` — and `d1.tra-cuu-doanh-so` never called `inspect_image`, GUI grounding, or truncation retries, so none of the invisible call sites #3–#6 fired)* | `40,599 in / 1,453 out / 0 cached` (`v-swift`: 32.5K, `v-pro`: 8.1K) | `29,787 in / 1,142 out / 0 cached` (`v-swift`: 21.4K, `v-pro`: 8.4K) |
| **Largest Unexplained Wall-Clock Gap** | **527.99 seconds** (`Step #9 → Step #10`: 93% of execution time completely dark!) | **517.74 seconds** (`Step #7 → Step #8`: 94% of execution time completely dark!) |
| **Root Cause Visible Only by Reading Step Before Gap** | `load_bookmark` dumped a single-line minified HTML page into `raw_history` → unlogged `ContextOverflowError` retry loop until `FINALIZE@510s`! | Exact same bug! Plus Stage 6 repair Steps #9 and #12 were blocked by `_FORBIDDEN_REPAIR_RE` rejecting read-only `/app/files/` access. |

**Why this matters for §8.4.2**: Without logging `ContextOverflowError` events, prompt char estimates, `window_turns` changes, and guard-block events into `trajectory.json`, **93–94% of trial wall-clock time vanished without a single trace entry**, making automated trace analysis impossible without manual forensic reconstruction.

### 3.4 Additional Trace Blind Spots
1. **Unlogged Internal Retries** ([dispatcher.py:265-351](kit/vnpt_harness/control_plane/dispatcher.py#L265-L351)):
   - Gateway retries (`InternalServerError`, `RateLimitError` + `Retry-After` sleep, `APITimeoutError`, `APIConnectionError`, HTTP `503`) leave zero record in `DispatchResult` or `trajectory.json`.
   - Thinking-truncation retries (`finish_reason == "length"` with empty content → retry at `max_tokens=16384` → retry with thinking disabled at `4096`) call `governor.record_usage()` for **each** discarded attempt, yet `TrajectoryLogger` only logs the *final* attempt's tokens — silently under-counting tokens in `trajectory.final_metrics`!
2. **Dropped `finish_reason` & Raw Parse Errors**:
   - `DispatchResult.finish_reason` is discarded and never written to `trajectory.json`.
   - When a model emits malformed tool JSON (`tc["parse_error"]`), `arguments` in `ToolCall` is `{}` and `raw_arguments` is dropped from the ATIF `ToolCall` object (only partially echoed in the observation text).
3. **Post-Tool-Only Flushing**:
   - `trajectory.add_agent_step()` ([agent.py:831](kit/vnpt_harness/agent.py#L831)) only flushes *after* all tool calls in the turn finish. If a container command hangs until the 600s Harbor timeout kills the agent, the LLM call that triggered the hanging tool is lost from `trajectory.json`!
4. **No Undesirable-Success Signals**:
   - Because guard blocks (`BLOCKED: ...`), livelock alerts, gate rejections (`failure_layer`), and tool error rates are buried as free text inside `observation.results[].content` instead of structured `extra` counters, a batch analyzer cannot easily flag trials that scored `1.0` only after 3 permission-guard violations, 2 gate rejections, or 40 wasted tool calls.
5. **No Structured Environment State Snapshots at Lifecycle Transitions**:
   - `POST_AUDIT_SCRIPT` ([container_scripts.py:1054-1111](kit/vnpt_harness/stages/container_scripts.py#L1054-L1111)) already computes `input_intact_ok` and `/app/output/` `[{path, size}]` (only missing `sha256`), yet [agent.py:854-878](kit/vnpt_harness/agent.py#L854-L878) dumps them as unstructured free text in `post_audit` (and drops them entirely in `post_audit_final`). Additionally, [post_audit.py:44-48](kit/vnpt_harness/stages/post_audit.py#L44-L48) defaults `input_intact_ok=True` when `post_audit.py` fails to execute (a false positive!).

---

## 4. §8.4.3 Cost, Latency, and Resource Tracking

### 4.1 What Is Currently Tracked vs Missing

| Dimension | Currently Captured | Missing / Broken |
|---|---|---|
| **Token Usage (Total & Per-Model)** | `governor.usage_by_model` → `AgentContext.model_usage` (`n_input_tokens`, `n_output_tokens`, `n_cache_tokens`) in `trial/result.json`. | `trajectory.final_metrics` under-reports tokens whenever call sites #3–#6 or truncation retries fire. No **per-stage token breakdown** (`extract_plan` vs `gate_critic` vs `gui_grounding` vs `inspect_image` vs `commit` vs `post_audit_repair`). |
| **Prefix Cache Efficiency** | `cached_tokens` read from `usage.prompt_tokens_details.cached_tokens`. | Observed **`0` cached tokens** across all 11–13 LLM calls in both local trials — **even on consecutive steps with 100% byte-identical 3.7K–4.7K token prefixes** (`d1` Steps 3–7 had static tools, unchanged `state.json`, no notices, no window eviction; Stage 6 `v-pro` Steps 11–13 & 14 had no Zone 2 at all). This strongly points to VNPT gateway behavior (prefix caching disabled, non-sticky replica routing, or `cached_tokens` not reported). No `cache_hit_ratio` or TTFT telemetry exists to confirm. |
| **Quota Burn Rate (150M Cap)** | `governor.total_tokens()` checked against `1,500,000` per trial. | No batch-level quota projection (`mean_tokens_per_trial * 100 / 150M`), no per-tier share (`v-pro` vs `v-swift` vs `v-flash`), and `max_tokens_budget = 1.5M` is far too high (1 batch could consume 100% of team quota). |
| **Wall-Clock Latency Breakdown** | Harbor `result.json` captures 4 coarse phases (`environment_setup`, `agent_setup`, `agent_execution`, `verifier`); `Step.timestamp` gives step-to-step wall time. | **Zero split** between `llm_call_ms`, `tool_exec_ms`, `retry_sleep_ms`, `prober_ms`, `gate_ms`, and `post_audit_ms`. Cannot separate slow VNPT gateway inference from slow container scripts or backoff sleeps. |
| **Retry & Escalation Counters** | `governor` tracks `gate_retries`, `ground_retries`, `repair_retries` in memory (`status_dict()`). | **`governor.status_dict()` is NEVER called or persisted!** `infra_retries`, `truncation_retries`, `context_overflows`, `livelock_alerts`, `model_escalations` (`v-swift -> v-pro`), and `guard_blocks` are not counted or exported at all. |
| **Tool-Call & Action Metrics** | Raw `tool_calls` arrays in `trajectory.json`. | No summary counts per tool name, tool error rate (`EXIT!=0` / `ok=False`), `exec_safe` offload count, bookmark count/bytes, or GUI `diff_pct < 0.05` no-op click rate. |
| **Resource & Zip Footprint** | `TrajectoryLogger` scrubs base64 & truncates fields (`~46–54 KB` per 15-step trial). `track2 submit pack` enforces `MAX_ZIP_BYTES = 200 MB` at the very end. | No per-trial `logs_dir` byte counter (`< 1.5 MB` budget target for 100 tasks). Inside the container, `gui_driver.py` accumulates unlimited `frame_NNN.png`, `annotated_NNN.png`, and `crop_*.png` in `/tmp/work/gui/` without pruning. |

### 4.2 Concrete Telemetry Numbers from Real Local Runs (Baseline Reference)
From `kit/jobs/2026-12-24__14-27-17` and `2026-12-25__10-20-17` (`d1.tra-cuu-doanh-so.s0001`):
- **Environment setup overhead**: `8.35s – 11.64s` (outside the 600s agent clock).
- **Agent `setup()`**: `0.14s – 0.16s` (just `mkdir -p`).
- **Stage 1 `run_prober()` (inside `run()`)**: `5.51s – 5.57s` (consumes 600s agent clock!).
- **Normal `v-swift` tool step**: `0.92s – 3.38s` wall-clock (~4K–5K prompt tokens/step, ~60–100 completion tokens/step).
- **Stage 6 `v-pro` (`low`) repair step**: `2.76s – 5.50s` wall-clock (~1.3K–1.5K prompt tokens/step, ~140–160 completion tokens/step).
- **Verifier execution**: `19.06s – 19.40s` (outside the 600s agent clock).
- **Trajectory file size**: `46 KB – 54 KB` for 15–17 steps (~5 MB projected for 100 similar tasks — well inside 200 MB, provided no raw screenshots leak into `self.logs_dir`).

---

## 5. Recommended Stage 3 Trace & Controlled-Execution Contract (For Next Iteration)

When upgrading `vnpt_harness` to be truly **trace-native and reproducible**, implement these concrete invariants:

1. **Log EVERY LLM Call as a Flat Top-Level `Step` (Zero Invisible Calls, Zero `subagent_trajectories` Risk)**:
   - Always emit **flat top-level `source="agent"` `Step` entries** (`llm_call_count=1`) for all 6 call sites (`extra.stage` = `"extract_plan"` | `"commit"` | `"inspect_image"` | `"gui_grounding"` | `"gate_batch_critic"` | `"gate_gui_critic"` | `"post_audit_repair"`) **and** for every completed-but-discarded truncation-retry HTTP response (`extra.discarded=True`, `extra.finish_reason="length"`). Do **not** hide calls inside `subagent_trajectories` (risks a flat portal validator missing `chatcmpl-...` `response_id`s).
   - Enforce **`1 gateway HTTP 200 completion == 1 top-level agent Step`**: this keeps every `response_id` top-level, avoids distorting per-step `prompt_tokens`, and guarantees `trajectory.final_metrics` reconciles **1:1** with `AgentContext.model_usage`.
   - Use **two-phase in-place updates on the same `step_id`** (apply to both the main loop and Stage 6 `post_audit.py`): (1) right after `dispatcher.complete()` returns, append `Step N` (`observation=None`, `extra.tool_status="in_progress"`, normalized `tool_call_id`s) and atomically flush (`trajectory.json.tmp` → `os.replace`) **before** executing tools — **verified live** against Harbor 0.27.0 ATIF-v1.8 (`validate_tool_call_references` skips `observation=None` and accepts subset `source_call_id` matches); (2) child call sites #3–#6 emit flat `Step N+1...` with `extra.parent_step_id=N` and `extra.parent_tool_call_id`; (3) append each `ObservationResult` incrementally onto `Step N` as each tool finishes (merging `extra.tool_latency_ms`, `extra.tool_exit_codes`, and `extra.tool_status="completed"` without overwriting Phase 1 `extra`) and atomically flush. That guarantees monotonic timestamps, `parent_step_id < child_step_id`, and exact mid-hang attribution even on multi-tool turns killed at 600s.
2. **Log Control-Plane Events Explicitly (Zero Silent Black Holes)**:
   - Record structured `source="system"` trace steps (keeping all diagnostics in `message` + `extra` — never setting `model_name`/`metrics`/`tool_calls`, which Harbor's ATIF-v1.8 `validate_agent_only_fields` rejects on non-agent steps) for every:
     - `ContextOverflowError` (with `approx_prompt_chars`, `old_window -> new_window`, triggering turn size)
     - Gateway retry (`error_type`, `attempt`, `sleep_ms`, `retry_after`)
     - Truncation recovery (`finish_reason="length"`, `max_tokens` bump / thinking fallback)
     - Safety guard block (`guard_name`, blocked command snippet)
     - Wall-clock safety override / governor cutoff (`wall_clock_triggered=True`, `trigger` = `"CONVERGE"` | `"FINALIZE"` | `"EMERGENCY_FLUSH"` | `"gate_retry_veto"` | `"ground_retry_veto"` | `"repair_retry_veto"` | `"no_tool_stop_90s"`, `elapsed_sec`, `remaining_sec`) — keeping normal progression step/milestone-driven and treating wall-clock thresholds strictly as tagged safety overrides
     - Stage 5 verdict (`verdict`, `failure_layer`, `defect`, `critic_response_id`)
     - **Compact Environment & Context State Snapshots** at key lifecycle transitions (Stage 1 `probe`, Stage 5 `commit_unlock`, Stage 6 `post_audit` & `post_audit_final`, plus trial-end summary in `final_metrics.extra` / `context.metadata`):
       - `output_inventory`: `[{path, size, sha256}]` for `/app/output/` (add `sha256_file(p)` to `audit_outputs()` in `POST_AUDIT_SCRIPT`; cap at 50 entries + `total_files` so runaway file creation cannot bloat `trajectory.json`).
       - `e3_intact`: `bool | None` (`None` — never `True` — if `post_audit.py` fails to execute!) + `intact_issues`.
       - `state_summary`: compact `memory.state` digest (`state_version`, `commits_count`, `items_status`, `bookmarks_count`) + `last_screen_hash` on GUI tasks — so Stage 4 can also diagnose non-file-deliverable topologies (`BIZ_HTTP`, `GUI_HTTP`, `GUI_X11`, and `d3` sysadmin mutations outside `/app/output/`).
3. **Structured Per-Step Timing & Resource Metadata (AgentTrace 3-Surface Alignment, §7.1)**:
   - Keep `response_id`, `stage`, `parent_step_id`, and `parent_tool_call_id` **top-level on `Step.extra`** (preserves backward compatibility and protects against flat portal checkers looking up `step.extra["response_id"]`), and group per-step diagnostics into AgentTrace's 3 nested surfaces (deep-merging `operational` on Phase 2 observation updates so Phase 1 fields are never overwritten):
     - `extra.cognitive`: `phase`, `livelock`, `gate_verdict`, `failure_layer`, `discarded` *(do not duplicate `Step.reasoning_effort`, which is already a first-class ATIF-v1.8 field on `Step`)*.
     - `extra.operational`: `finish_reason`, `sampling_params` (`temperature`, `top_p`, `max_tokens`, `reasoning_effort`, `enable_thinking` actually sent on the final attempt), `llm_latency_ms`, `tool_latency_ms`, `retry_sleep_ms`, `tool_status`, `tool_exit_codes`, `guard_blocked`, `wall_clock_triggered`.
     - `extra.contextual`: `approx_prompt_chars`, `window_turns`, `state_version`, plus `env_snapshot` at lifecycle transitions *(keep static trial-level fields like `active_skills` once in rollout config below rather than repeating them on every step)*.
   - At trial end, persist a consolidated summary into **both** `trajectory.final_metrics.extra` AND `context.metadata`:
     - Rollout config (`window_turns`, `max_steps`, `max_tokens_budget`, resolved 3-tier `models`, selected `skills`, `topology`, git commit)
     - Per-stage token table (`probe`, `extract_plan`, `inspect_image`, `gui_grounding`, `gate`, `commit`, `post_audit_repair`) + `cache_hit_ratio`
     - Complete retry & reliability counters (`infra_retries`, `truncation_retries`, `context_overflows`, `gate_retries`, `ground_retries`, `repair_retries`, `livelock_alerts`, `guard_blocks`, `tool_calls_by_name`, `tool_errors_by_name`, `gui_noop_clicks`)
     - Latency totals (`total_llm_ms`, `total_tool_ms`, `total_retry_sleep_ms`, `prober_ms`, `post_audit_ms`) + `logs_dir_bytes`
     - Termination & wall-clock attribution: `termination_reason` (`"completed"` | `"no_tool_stop"` | `"finalize_timeout"` | `"token_budget"` | `"max_steps"` | `"infra_error"` | `"agent_error"`), `wall_clock_triggered: bool`, and `wall_clock_events: list[str]` — paired with latency totals so Stage 4 cleanly separates gateway slowness/429s from harness loops or agent inability.
4. **Tighten Controlled Execution & Replayability**:
   - Keep sampling **mode-driven inside `dispatcher.py`** rather than forcing `0.0–0.2` on thinking-ON calls (which risks `<think>` repetition loops → `finish_reason="length"` → 16K-token truncation cascades): keep `temperature=1.0` + explicit `top_p=0.95` for thinking-ON calls (`v-pro` critic/repair/zoom-grounder, thinking `v-swift`) and `temperature=0.2` (+ `top_p=0.8`) for thinking-OFF calls — **probe `top_p` once against the gateway first** (never pass `seed`: HTTP 500 risk + still non-deterministic under `-n 4` batching). Ensure truncation fallback (`thinking_active: True -> False`) re-derives `temperature`/`top_p` for thinking-OFF instead of carrying `1.0` forward, and absorb residual variance structurally via symbolic guards in `gate.py`/`post_audit.py`.
   - Replace fixed `0.35s` GUI post-action sleeps with **settle-then-poll stabilization** on raw frame bytes only (never call `do_capture()`/OCR inside the poll loop): wait a minimum `0.25s` settle delay (avoiding premature exit on two pre-repaint frames), then poll raw `_capture_raw_bytes()` every `0.20s` until two consecutive poll frames have `inter_frame_diff_pct < 0.05%` (tolerating blinking carets/small clock ticks without hard-masking `y < 28`, which is real app UI in `gui.local:8000`), capped at `1.5s`; pass the final stabilized raw bytes to `do_capture()` once so action `diff_pct` is still computed against the **pre-action** `meta["last_raw"]` frame (and count `gui_noop_clicks` as `diff_pct < 0.05%`). Prune old PNGs in `/tmp/work/gui/` (keep last ~10 frames).
   - Optionally export compact text-only debug artifacts (`env_manifest.json`, `state.json`, `action_plan.json`, `policy_solver.py`, capped at `< 100 KB` total) **only when opted in** via `debug_artifacts: bool = False` declared on `VNPTTrack2Agent.options_model` (required in Harbor 0.27.0 so `--ak debug_artifacts=true` isn't silently dropped, while keeping official batches at zero extra bytes under the 200 MB zip cap). Export **host-side** into `self.logs_dir / "debug/"` (runs in `finally:` even if the container dies, avoids passing `api_key` into the container) and pass every file through `TrajectoryLogger.sanitize_text()` (scrubbing `api_key`, base64 URIs, and any cookie/token strings) so nothing can ever trip `pack.find_secret()` even if accidentally enabled.
   - Keep `trajectory.tool_definitions` complete from Step 1 (declare all phase tools including `run_shell_commit` and `patch_output_shell`), and rely on the two-phase in-place `Step N` flush in #1 so a 600s timeout during a hanging tool never drops the triggering LLM call or leaves an invalid trajectory.
   - **Verify gateway KV-cache & quota semantics BEFORE redesigning memory for cache hits**: Existing `d1` logs already show `cached_tokens=0` across byte-identical 3.7K–4.7K prefixes (Steps 3–7) and pure append-only `v-pro` calls (Steps 11–13), and OpenAI-style token quotas typically count total `prompt_tokens` (including cached tokens) anyway. Probe 2 identical >4K-token calls (check both `cached_tokens` and TTFT speedup). **Only if** the gateway actually caches prefixes (for latency or quota), apply full append-only cache hygiene together — since `Zone 2` is *already* right after `Zone 1`: (a) move dynamic `Zone 2` (`state.json` + live-countdown `extra_notice`) to the **tail** after `Zone 3`, (b) declare both `run_shell_readonly` and `run_shell_commit` statically from Step 1 (gating `run_shell_commit` in the pre-invocation hook rather than mutating the tool schema mid-run), (c) replace per-turn rolling `window_turns=8` eviction with periodic watermark compaction, and (d) add `sort_keys=True` to `state.json` serialization. (Real 150M-quota savings come primarily from fewer turns, smaller prompts, and eliminating overflow loops — not KV caching alone.)

---

## 6. Controlled Dev Rollout & Success–Cost–Latency Frontier Protocol (§8.4.1, §8.4.3, §12.3)

Single-run pass rates hide nondeterminism, while running `-k 3` on every edit burns our 150M quota too fast. Use a **3-tier rollout cadence** with fixed concurrency (`-n 2` for dev comparisons, matching `-n 4` only on pre-batch stress checks) so every comparison tracks the full **success–cost–latency frontier**:

| Tier | Scope & Cadence | Exact Tasks | Frontier Metrics Reported |
|---|---|---|---|
| **Tier 0 (Fast Inner Loop)** | Every harness edit (`-k 1`, ~`<= 0.5M` tokens) | Targeted failing task(s) or all 6 `tasks/examples/` (`-k 1`). | `reward`, `g` (gates), `termination_reason`, `wall_clock_triggered`, total tokens, `llm/tool/retry` latency split, 1:1 token reconciliation check (`trajectory == AgentContext`). |
| **Tier A (Graded Variance Gate)** | Milestone / pre-batch release candidate only (`6 × -k 3 = 18` trials, ~`1.5–2.5M` tokens) | All 6 graded tasks in `kit/tasks/examples/` (`d1`–`d6`) × `-k 3`. | Mean `reward` (`pass@1`), **`pass^3` stability** (all 3 trials `== 1.0`), gate pass rate (`g`), per-task mean & max wall-clock (plus pooled median/p95), mean tokens per task & per tier (`v-pro`/`v-swift`/`v-flash`), and **undesirable-success rate** (`reward == 1.0` despite `guard_blocks > 0`, `gate_retries > 0`, or `wall_clock_triggered`). |
| **Tier B (Uncovered Topology Smoke)** | Alongside Tier A before any official `batch run` (`6 × -k 1 = 6` trials, ~`0.5–1.0M` tokens) | Verified public-100 topologies **absent** from the 6 examples:<br>• `GUI_HTTP` viewer: `d4.xem-bao-cao.s0100`<br>• `GUI_HTTP` approver: `d2.duyet-chi-quy.s0100`<br>• `GUI_X11` single-host approver: `d1.duyet-phieu-chi-gui.s0104`<br>• `GUI_X11` + dual-host (`shop+mail`): `d5.cap-nhat-thong-tin-khach.s0100`<br>• `d3` heavy log analysis (`CLI_DATA`): `d3.phan-tich-nhat-ky.s0100`<br>• `d5` dual-host (`shop+mail`, `BIZ_HTTP`): `d5.doi-chieu-ba-ben.s0100` | Trace completeness (`0` unlogged calls, `trajectory == AgentContext`), `termination_reason == "completed"`, `e3_intact == True`, `wall_clock_triggered == False`, `output_inventory` / `state_summary` sanity, `gui_noop_clicks`, `logs_dir_bytes < 1.5 MB`, and per-topology token burn. |

### Topology-Weighted 100-Task Quota Projection (Do Not Extrapolate From Tier A Alone!)
Because Tier A has **0% GUI tasks** while `kit/tasks/public/` is **23% GUI** (`12 GUI_HTTP + 11 GUI_X11`), projecting `mean(Tier A) × 100` systematically underestimates real batch burn. Compute the official 100-task projection by weighting measured means across the exact public-100 topology counts:

$$\text{Projected Batch Tokens} = 38\,\bar{T}_{\text{CLI\_DATA}} + 27\,\bar{T}_{\text{BIZ\_1host}} + 12\,\bar{T}_{\text{BIZ\_2host}} + 12\,\bar{T}_{\text{GUI\_HTTP}} + 11\,\bar{T}_{\text{GUI\_X11}}$$

Track `Projected Batch Tokens / 150,000,000` (target **<= 15–20% of total quota per batch**, leaving headroom for up to 4–5 full public batches + dev runs).

---

## 6. Controlled Dev Rollout & Success–Cost–Latency Frontier Protocol (§8.4.1, §8.4.3, §12.3)

Single-run pass rates hide nondeterminism, while running `-k 3` on every edit burns our 150M quota too fast. Use a **3-tier rollout cadence** with fixed concurrency (`-n 2` for dev comparisons, matching `-n 4` only on pre-batch stress checks) so every comparison tracks the full **success–cost–latency frontier**:

| Tier | Scope & Cadence | Exact Tasks | Frontier Metrics Reported |
|---|---|---|---|
| **Tier 0 (Fast Inner Loop)** | Every harness edit (`-k 1`, ~`<= 0.5M` tokens) | Targeted failing task(s) or all 6 `tasks/examples/` (`-k 1`). | `reward`, `g` (gates), `termination_reason`, `wall_clock_triggered`, total tokens, `llm/tool/retry` latency split, 1:1 token reconciliation check (`trajectory == AgentContext`). |
| **Tier A (Graded Variance Gate)** | Milestone / pre-batch release candidate only (`6 × -k 3 = 18` trials, ~`1.5–2.5M` tokens) | All 6 graded tasks in `kit/tasks/examples/` (`d1`–`d6`) × `-k 3`. | Mean `reward` (`pass@1`), **`pass^3` stability** (all 3 trials `== 1.0`), gate pass rate (`g`), per-task mean & max wall-clock (plus pooled median/p95), mean tokens per task & per tier (`v-pro`/`v-swift`/`v-flash`), and **undesirable-success rate** (`reward == 1.0` despite `guard_blocks > 0`, `gate_retries > 0`, or `wall_clock_triggered`). |
| **Tier B (Uncovered Topology Smoke)** | Alongside Tier A before any official `batch run` (`6 × -k 1 = 6` trials, ~`0.5–1.0M` tokens) | Verified public-100 topologies **absent** from the 6 examples:<br>• `GUI_HTTP` viewer: `d4.xem-bao-cao.s0100`<br>• `GUI_HTTP` approver: `d2.duyet-chi-quy.s0100`<br>• `GUI_X11` single-host approver: `d1.duyet-phieu-chi-gui.s0104`<br>• `GUI_X11` + dual-host (`shop+mail`): `d5.cap-nhat-thong-tin-khach.s0100`<br>• `d3` heavy log analysis (`CLI_DATA`): `d3.phan-tich-nhat-ky.s0100`<br>• `d5` dual-host (`shop+mail`, `BIZ_HTTP`): `d5.doi-chieu-ba-ben.s0100` | Trace completeness (`0` unlogged calls, `trajectory == AgentContext`), `termination_reason == "completed"`, `e3_intact == True`, `wall_clock_triggered == False`, `output_inventory` / `state_summary` sanity, `gui_noop_clicks`, `logs_dir_bytes < 1.5 MB`, and per-topology token burn. |

### Topology-Weighted 100-Task Quota Projection (Do Not Extrapolate From Tier A Alone!)
Because Tier A has **0% GUI tasks** while `kit/tasks/public/` is **23% GUI** (`12 GUI_HTTP + 11 GUI_X11`), projecting `mean(Tier A) × 100` systematically underestimates real batch burn. Compute the official 100-task projection by weighting measured means across the exact public-100 topology counts:

$$\text{Projected Batch Tokens} = 38\,\bar{T}_{\text{CLI\_DATA}} + 27\,\bar{T}_{\text{BIZ\_1host}} + 12\,\bar{T}_{\text{BIZ\_2host}} + 12\,\bar{T}_{\text{GUI\_HTTP}} + 11\,\bar{T}_{\text{GUI\_X11}}$$

Track `Projected Batch Tokens / 150,000,000` (target **<= 15–20% of total quota per batch**, leaving headroom for up to 4–5 full public batches + dev runs).
