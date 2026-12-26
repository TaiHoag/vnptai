# Stage 2 Summary — Evaluation Readiness

**Goal:** Prove the host, Docker stack, tools, and verifiers work cleanly *before* running the agent, and audit the current harness (`vnpt_harness` v2.0.0) across all 6 readiness pillars so failures are cleanly attributed.

## Live Environment Baseline (0 LLM Tokens) — ALL PASSED
- **Host & Gateway (`track2 doctor`):** Docker, Buildx, Harbor `0.27.0`, 950 GB free disk, all 5 pinned images, 100 task checksums, and all 3 models ready.
- **Oracle Baseline:** **6/6** example tasks scored **1.000** end-to-end (including LibreOffice spreadsheet grading).
- **Uncovered Topologies:** `GUI_HTTP` (isolated backend verified), `GUI_X11` (live 0.52s window-startup delay measured), and dual-host `d5` (`shop.local` + `mail.local`) all started and authenticated cleanly.
- **Grader & Harbor Mechanics:** Confirmed exact byte-only input hashing, exact-name retry matching, fresh container teardown on retry, and separate `setup()` (360s) vs. `run()` (600s) timeouts.

## Top Harness Readiness Gaps Found (To Fix Next)
1. **Context Overflow Crash (Proven `0.000` Bug):** Uncapped tool output (`load_bookmark`) blew the 64K window and looped silently for 8m38s. Needs universal output caps, Vietnamese-aware token estimation, and an overflow circuit breaker.
2. **Unguarded Input Folders (20/100 Tasks):** Prober and regex guards only protect 2 of 7 input dirs. Needs dynamic protection + read-only HTTP helper + fast post-step E3 stat checks.
3. **Broken Host & GUI Startup Checks:** Prober checks `/etc/hosts` (misses Docker DNS) and doesn't wait for `GUI_X11` windows to paint before starting.
4. **Budget & Retry Misalignment:** `1.5M` tokens/trial cap can burn the entire 150M team quota in 1 batch; HTTP `429` doesn't separate brief rate limits from exhausted key quota.
5. **Self-Audit Blind Spots:** Stage 6 false-fails on the 8 empty-output GUI viewer tasks, skips cached-value checks on from-scratch `.xlsx` files, and lacks topology-scoped post-commit read-back.

## Status
**Stage 2 Complete.** The evaluation environment is verified and trusted; ready to patch the harness P0/P1 readiness fixes or audit Stage 3.

---
*Full technical audit & live test data for agents: [STAGE2_EVALUATION_READINESS.md](../agent_spec/STAGE2_EVALUATION_READINESS.md)*
