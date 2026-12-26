# Stage 3 Summary — Controlled Execution & Trace Capture

**Goal:** Ensure every rollout is reproducible, every LLM/tool/control event is recorded in `trajectory.json`, and token/latency costs are accurately tracked.

## What Was Evaluated
- **Controlled Rollouts:** Reproducibility across Docker images, sampling settings, GUI timing, and saved trial artifacts.
- **Trace Capture (ATIF-v1.8):** Audited all 6 LLM call sites in `vnpt_harness` v2.0.0 and real local trial traces (`kit/jobs/`).
- **Cost & Latency Tracking:** Token reconciliation, quota burn projections, and latency splits.

## Key Gaps Found
1. **4 of 6 LLM Calls Are Invisible:** `inspect_image`, GUI grounding, and Stage 5 batch/GUI critics are **not** logged as steps in `trajectory.json` — missing `response_id`s and causing token totals to disagree with `result.json`.
2. **93–94% Dark Time Gaps:** Unlogged `ContextOverflowError` loops hid **518s–528s** of execution time in real trials, making a harness bug look like a normal 30K-token run.
3. **No Latency or Retry Breakdown:** No split between LLM time, tool execution time, and retry sleep; retry/overflow/guard counters in `governor` are never exported.
4. **Reproducibility Leaks:** Unlogged sampling params (`top_p` omitted), wall-clock-driven phase cuts, fixed GUI sleeps (`0.35s`), and ephemeral `/tmp/work/*` artifacts lost on container stop.

## Target Contract (Next Iteration — Aligned with API v1.2 & Round 2)
- **1 HTTP 200 LLM call = 1 flat top-level step** in `trajectory.json` (with two-phase flush before/after tools so 600s timeouts never drop the last call).
- Log every overflow, retry, truncation, guard block, and wall-clock override explicitly, plus a trial-end summary covering **per-model daily burn** (`60M Flash / 50M Swift / 40M Pro`, `200K TPM / 20 RPM` in R1), **successful-only token efficiency** (Round 2 `điểm hiệu quả token`, excluding `429`/`5xx`/disconnects), **peak concurrency (`<= 5` R2)**, and `/tmp`+`/work` memory headroom (`4 GB RAM` R2).
- Track a **tier-aligned dev rollout protocol** (`Tier 0` → `Tier 1` / `Tier 1 Milestone (-k 3)` → `Tier 2` uncovered topologies & `Medium`/`Hard` tasks) with corrected topology-weighted 100-task quota projection (`38 CLI_DATA + 30 BIZ_1host + 9 BIZ_2host + 11 GUI_HTTP + 12 GUI_X11`).

---
*Full technical audit for agents: [STAGE3_CONTROLLED_EXECUTION_TRACE.md](../agent_spec/STAGE3_CONTROLLED_EXECUTION_TRACE.md)*
