# Stage 5 Summary — Continuous Regression & Deployment Feedback

**Goal:** Close the engineering loop so every harness change is regression-tested, quota-disciplined under the **150M token cap**, and verified before official portal submissions and Round 2.

## Why the Loop Is Broken Today
- Unit tests take ~65s offline (LiteLLM fetch) and miss 10 proven failure modes.
- No offline trace analyzer, no 150M quota ledger, no critic calibration set, and no pilot runs on the 23 GUI or 17 `d3` sysadmin tasks.
- Local fixes already caused regressions (e.g., `load_bookmark` broke `d1` from `1.0` → `0.0`; repair regex blocked reading `/app/files/`).

## Quota-Safe 4-Tier Testing Pyramid (API v1.2 Daily 150M / 6:5:4 + Round 2)
- **Round 1 Daily Quota (v1.2 §3.8):** **`150M tokens/day`** split `6:5:4` (`60M Flash / 50M Swift / 40M Pro`) + **`200K TPM` / `20 RPM`** shared across `-n` workers (**`v-pro` `40M/day` & `53.3K TPM` is the tightest cap!**).
- **Tier 0 — Unit & Replay (`0` tokens, `<5s`):** 30+ fast deterministic tests (incl. Round 2 `v-flash`-first `VNPTAI_MODELS` & `<= 5` concurrency); must pass 100% before any live call.
- **Tier 0.5 — Component Micro-Fixtures (`~5K–200K`):** Test GUI grounding, OCR, and `PreCommitGate` critic precision/recall offline.
- **Tier 1 — 6 Graded Examples (`~0.5M–1.2M`):** All 6 are **`Easy`** (`eda_report.md`); must hit **6/6 `1.0`** with zero undesirable-success flags.
- **Tier 2 — 12-Task Stratified Public Pilot (`~1.5M–3.0M`):** Covers all 4 topologies, all 4 web skins, all input dirs, and **`Medium`/`Hard`** instances up to score `28.70` (plus **7 unseen hold-out tasks** to prevent overfitting).
- **Tier 3 — Official Public-100 Batches (`~15M–30M` each):** Daily budget caps: **90M** for batches (keeping `v-pro <= 15M–20M`/batch), **30M** dev pilots, **10M** calibration/A-B, **20M** reserve.

## Staged Release Plan (Round 1 "Keep-Best" → Round 2 "Last-Counts")
1. **Batch 1 (`b0001` — Anchor):** Fix `P0` crashes/guards/Excel/repair/`no-PIL` + `P1` full trace logging, env readiness & 400K token cap → submit early to lock a real score and inspect 100 public traces.
2. **Batch 2 (`b0002` — Upgrade):** Add read-back/schema checks, critic calibration, `.docx`/HTML helpers, `d3` skill, and fixes from `b0001` traces.
3. **Batches 3–4 (`b0003`–`b0004` — Final Polish):** Prune unnecessary LLM scaffolding, optimize token efficiency (`điểm hiệu quả token`), and harden for Round 2.
4. **Round 2 Private Test (`R2-1`, 31/12/2026 `00:00–23:59`, max 3 uploads, LAST counts):** Deliver `code.zip` (`<= 1 GB`, `submission.json`, exact source parity, `bao_cao_ky_thuat.pdf <= 5p`) + `image.tar.gz` (`<= 2 GB`, `linux/amd64`, Python 3.12, `harbor==0.27.0`, offline wheels bundled, zero secrets) passing BTC's §7 hardened `--read-only --user 65534:65534 --network none` self-check, with `<= 5` concurrent calls, next-minute `429` backoff, and strict GUI screen-only compliance.

---
*Full backlog, pilot list & LLMOps spec for agents: [STAGE5_CONTINUOUS_REGRESSION_FEEDBACK.md](../agent_spec/STAGE5_CONTINUOUS_REGRESSION_FEEDBACK.md)*
