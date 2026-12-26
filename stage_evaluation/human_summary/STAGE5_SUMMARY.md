# Stage 5 Summary — Continuous Regression & Deployment Feedback

**Goal:** Close the engineering loop so every harness change is regression-tested, quota-disciplined under the **150M token cap**, and verified before official portal submissions and Round 2.

## Why the Loop Is Broken Today
- Unit tests take ~65s offline (LiteLLM fetch) and miss 10 proven failure modes.
- No offline trace analyzer, no 150M quota ledger, no critic calibration set, and no pilot runs on the 23 GUI or 17 `d3` sysadmin tasks.
- Local fixes already caused regressions (e.g., `load_bookmark` broke `d1` from `1.0` → `0.0`; repair regex blocked reading `/app/files/`).

## Quota-Safe 4-Tier Testing Pyramid (150M Budget)
- **Tier 0 — Unit & Replay (`0` tokens, `<5s`):** 30+ fast deterministic tests; must pass 100% before any live call.
- **Tier 0.5 — Component Micro-Fixtures (`~5K–200K`):** Test GUI grounding, OCR, and `PreCommitGate` critic precision/recall offline.
- **Tier 1 — 6 Graded Examples (`~0.5M–1.2M`):** Must hit **6/6 `1.0`** with zero undesirable-success flags.
- **Tier 2 — 12-Task Public Pilot (`~1.5M–3.0M`):** Covers all 4 topologies, all 4 web skins, all input dirs, and GUI/Excel traps (plus **7 unseen hold-out tasks** to prevent overfitting for Round 2).
- **Tier 3 — Official Public-100 Batches (`~15M–30M` each):** Hard budget caps: **90M** for 3–4 official batches, **30M** dev pilots, **10M** calibration/A-B, **20M** reserve.

## Staged Release Plan (Leveraging "Keep-Best" Leaderboard)
1. **Batch 1 (`b0001` — Anchor):** Fix `P0` crashes/guards/Excel/repair + `P1` full trace logging, env readiness & 400K token cap → submit early to lock a real score and inspect 100 public traces.
2. **Batch 2 (`b0002` — Upgrade):** Add read-back/schema checks, critic calibration, `.docx`/HTML helpers, `d3` skill, and fixes from `b0001` traces.
3. **Batches 3–4 (`b0003`–`b0004` — Final Polish):** Prune unnecessary LLM scaffolding that doesn't improve score, optimize token efficiency, and harden for unseen Round 2 tasks.

---
*Full backlog, pilot list & LLMOps spec for agents: [STAGE5_CONTINUOUS_REGRESSION_FEEDBACK.md](../agent_spec/STAGE5_CONTINUOUS_REGRESSION_FEEDBACK.md)*
