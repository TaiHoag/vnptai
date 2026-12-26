# Stage 4 Summary — Multi-Level Judgement & Failure Attribution

**Goal:** Move beyond a single pass/fail score by judging **outcomes, trajectories, and evaluators** separately — then pinpointing which exact harness layer(s) caused each failure.

## Why One Score Isn't Enough
- **Public-100 has no local verifier & examples are all `Easy`:** Per `eda_report.md`, all 6 local examples are `Easy` (`<= 17.45`), while public-100 is `66%` `Medium`/`Hard` (up to `31.78`, within-template spread `17.12`). Trajectory quality and internal checks are our only local signals before spending daily quota (`150M/day`, `40M/day v-pro`) and portal uploads.
- **Hidden cliffs & Round 2 rules:** `Reward = Gate × (0.5 × Partial + 0.5 × FullBonus)` — 1 gate error zeroes the task, and 1 missed required check cuts the score in half. Round 2 adds **token efficiency (`điểm hiệu quả token`)** (successful responses only), **no BTC reruns**, and **disqualification for non-screen GUI bypasses**.
- **Fragile passes:** A `1.0` run that burned 600K tokens or finished at 585s will fail or lose efficiency score on public-100 and Round 2.

## The 4 Judgement Levels
1. **Outcome (`btc_checks`):** Track `reward`, `p`, `f`, `g`, and **`pass^3`** (all 3 runs pass) vs `pass@3` to separate deterministic bugs (`0/3`) from random variance (`1/3`, `2/3`).
2. **Trajectory (8-Dimension Rubric):** Score stage completion, efficiency (incl. `điểm hiệu quả token`), tool hygiene, context stability, safety & Round 2 GUI screen-only / read-only FS compliance, livelock recovery, undesirable-success flags, and public-100 / Round 2 readiness.
3. **Evaluators Under Test:** Audit our own checks — found Stage 6 false-fails on 8 `GUI_X11` viewer tasks, fail-open grounding in Stage 5, high-variance (`temp=1.0`) LLM critic, **repair amnesia** (Attempt 2 forgets Attempt 1), and zero critic calibration tests.
4. **9-Layer Multi-Label Attribution:** Classify root-cause vs. cascade steps across `M` (Model), `E` (Env — incl. R2 `EROFS`/`uid 65534`/offline PyPI), `T` (Tools), `C` (Context), `L` (Orchestration — incl. R2 `v-flash`-first order & `>5` concurrency), `O` (Observability), `V` (Verifiers), `G` (Governance — incl. R2 GUI anti-cheat), and `B` (Benchmark).

## Real-Failure Takeaway (`d1` `0.000` Runs)
Multi-level attribution proved the `d1` failure was **not** a model or environment fault — primary root cause was **`C + L`** (`load_bookmark` overflow loop at Step 7), amplified by **`O`** (518s unlogged gap) and **`G + V + C`** (Stage 6 false-blocking `/app/files/` reads + repair amnesia).

---
*Full technical spec & attribution schema for agents: [STAGE4_JUDGEMENT_AND_ATTRIBUTION.md](../agent_spec/STAGE4_JUDGEMENT_AND_ATTRIBUTION.md)*
