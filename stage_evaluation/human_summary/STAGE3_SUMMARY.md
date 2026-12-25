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

## Target Contract (Next Iteration)
- **1 HTTP 200 LLM call = 1 flat top-level step** in `trajectory.json` (with two-phase flush before/after tools so 600s timeouts never drop the last call).
- Log every overflow, retry, truncation, guard block, and wall-clock override explicitly, plus a trial-end cost/latency/counter summary.
- Track a **3-tier dev rollout protocol** (Tier 0 fast check → Tier A `6 × k=3` stability → Tier B uncovered topologies) with topology-weighted 100-task quota projection (`<= 15–20%` of 150M per batch).

---
*Full technical audit for agents: [STAGE3_CONTROLLED_EXECUTION_TRACE.md](../agent_spec/STAGE3_CONTROLLED_EXECUTION_TRACE.md)*
