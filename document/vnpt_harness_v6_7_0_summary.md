# `vnpt_harness` v6.7.0 — Human-Readable Change Summary

- **Branch / Base Release:** `context_memory_management` (`v6.6.0` → **`v6.7.0`**, code commit `0b286fd`)
- **Automated Verification:** `107/107` unit tests passing (`0` failures), `preflight_docker.sh` healthy, non-GUI tool schema `1,493` BPE tokens (`< 1,520`), `router.py` untouched.
- **Why this release exists:** After merging `v6.6.0` (which fixed deep Stage-0 probing, AIMD pacing, and `v-pro:medium` routing), our 18-trial `v6.1.0` benchmark (`examples_v6_1_run1..3`) and 100-task `b0001` postmortem exposed **7 concrete bottlenecks** (late-clock Gate skips, `429` bursts, `d4` vision overspending, a 510s Docker exec hang, zero-cache context re-billing, Exp 7 calibration drift, and a false-positive `guard_blocks` counter). `v6.7.0` closes all 7 with surgical, verified fixes.

---

## Quick Overview (Before vs. After)

| # | Area | Before (`v6.1` / `v6.6`) | Now (`v6.7.0`) | Proof Basis |
| :- | :--- | :--- | :--- | :--- |
| **1** | **Wall-Clock Fences & Pre-Commit Gate** | `FINALIZE=540s`; file-only plans skipped Gate `<40s`; `v-swift` `<55s` | `CONVERGE=390s`, `FINALIZE=510s` (`90s` left); `>=40s` `v-pro`, `25–40s` `v-swift`, `<25s` fastpath | Empirical (`R2 d1` + `b0001`) |
| **2** | **`v-pro` Concurrency & `429` Telemetry** | `v-pro` sem=`2`, parallel `_pre_inspect`, silent `429` headers | `v-pro` sem=`1`, `v-swift`-only `_pre_inspect`, cross-process AIMD + allowlisted `429` header log | **Chiu & Jain (1989)** + Empirical |
| **3** | **`d4` Vision Guardrail** | `box=` forced `medium`; empty `escalation_reason` allowed `14` `v-pro` calls | `box=` stays `low`; empty `escalation_reason` → `v-swift` first; optional JSON `arithmetic_check`; total cap | Empirical (`R1/R2 d4`) |
| **4** | **Container Exec Hang Watchdog** | Unbounded `env.exec` hung `510s` in Harbor `docker.py:949` | Outer `asyncio.wait_for(t+15s)` + `8s` `true` probe + fail-fast after 2 hangs + `preflight_docker.sh` | Empirical (`R2 d3`, `R3 d6`) |
| **5** | **Short-Term Context Masking (`S1`)** | `S1` triggered at `16K` / `4K` reclaim (tuned for KV cache reuse) | `S1` tightened to `12K` / `2.5K` reclaim (`keep_recent_turns = 4`) | **JetBrains (2025)** + **Anthropic (2025)** |
| **6** | **Exp 7 Calibration & `eval_report.py`** | `write_file` cut at `2K`; mock `portal_map`; subcalls mixed; `guard_blocks=21` bug | `write_file` preserved `16K`; live `portal_map` saved; subcalls separated; dict-truthiness bug fixed | Empirical (`examples_v6_1`) |
| **7** | **Model Routing (`router.py`)** | `v-pro:medium` in `v6.6.0` | **Kept 100% untouched** | Empirical (`2,566` `b0001` calls) |

---

## Detailed Explanation & Illustrations

### 1. Earlier Wall-Clock Fences & Tightened Gate Ladder (`budget.py`, `verifier_gate.py`)
- **Why we changed it (Empirical — no paper needed):**
  - On `v6.1.0` `R2 d1`, the agent entered `submit_action_plan` late (`<20s` left), skipped the `v-pro` Pre-Commit Gate, missed a closing-day refund rule (`515.4M` vs `512.3M`), and scored `0.375`.
  - Conversely, on the 100-task `b0001` run, running a slow `v-pro` Gate (`21.5s–61.5s` latency) with `<40s` left caused timeouts before `/app/output/` was promoted (`44/100` missing outputs).
  - Moving `FINALIZE` from `540s` → **`510s`** gives the agent **`90s` of runway** so it normally hits the full `v-pro` Gate (`>=40s`), while shrinking the blind fastpath window from `<40s` down to `<25s`.

```text
600s Trial Timeline (v6.7.0)
0s───────────────390s──────────510s──────────560s────575s────600s
|     NORMAL      |  CONVERGE   |  FINALIZE   |               |
                                 └─ 90s left ─┴─ 40s ─┴─ 25s ─┘
Gate tier by remaining time:
  >= 40s remaining  ──► Full v-pro (medium, 8192 tok)  [high-precision audit]
  25s–40s remaining ──► Fast v-swift (2048 tok)        [catches defects before timeout]
  < 25s remaining   ──► Symbolic fastpath (only if staged files clean & 0 sentinels)
```

---

### 2. `v-pro` Serialization, AIMD Pacing & `429` Header Logging (`dispatcher.py`, `agent.py`)
- **Reference Proof:**
  - **Chiu, D.-M. & Jain, R. (1989), *Analysis of the Increase and Decrease Algorithms for Congestion Avoidance in Computer Networks* (*Computer Networks and ISDN Systems*, 17(1), 1–14):** Additive-Increase / Multiplicative-Decrease (AIMD) converges to fair, oscillation-bounded throughput across competing senders without building unbounded delay queues.
- **Why we changed it (Illustrated):**
  - Our old `v6.1` fixed 48K TPM sleep queue self-inflicted **`150–180s` of idle sleep** on `R1 d1` and `R2 d5` (turning passing runs into near-600s timeouts). Meanwhile, allowing `2` concurrent `v-pro` calls let `_pre_inspect` fire parallel `v-pro` vision bursts straight into VNPT Gateway's `idg_00000429` RPM limiter.
  - `v6.7.0` keeps `v6.6.0`'s cross-process file-locked AIMD pacer (`/tmp/vnpt_ai_rpm_pacer.json`) + `:00` clock-minute backoff (zero TPM sleep queue), sets **`_TIER_CONCURRENCY_LIMITS["v-pro"] = 1`**, restricts parallel `_pre_inspect` to `v-swift` only, and logs allowlisted `429` headers (`retry-after`, `x-ratelimit-*`, `x-request-id`, `date` — never auth headers) so future rate limits are observable.

---

### 3. `d4` Vision Guardrail & Optional Structured JSON OCR (`agent.py`, `tools.py`)
- **Why we changed it (Empirical — no paper needed):**
  - On `d4.tong-tien-hoa-don`, `v-swift` already extracted the entire printed invoice accurately on Step 4 (`1,706` tokens). Yet `v-pro` then cropped `8` new files via `convert` (`/tmp/work/band1.png..strip_2.png`) and made **`14` manual `use_pro=True` vision calls**, burning quota and triggering `429`s.
  - Additionally, `needs_deep_vision = bool(box) or ...` automatically inflated any `box=` crop to `reasoning_effort="medium"`.

```mermaid
flowchart LR
    A["inspect_image call"] --> B{"use_pro=true AND<br/>non-empty escalation_reason?"}
    B -- "No (default or empty reason)" --> C["Run v-swift first<br/>(compact JSON; line_items &<br/>arithmetic_check = null if non-invoice)"]
    C --> D{"needs_pro_escalation=true<br/>OR arithmetic_check.match=false?"}
    D -- "No" --> E["Return verified v-swift result<br/>(0 v-pro vision calls)"]
    D -- "Yes" --> F["Auto-escalate once<br/>v-pro (medium)"]
    B -- "Yes" --> G["Run v-pro<br/>(low unless handwriting/stamp;<br/>box= no longer inflates effort)"]
    F --> H["Increment pro_vision_calls<br/>(soft notice if > max(3, 2*N_visual))"]
    G --> H
```

- Making `line_items` and `arithmetic_check` explicitly **`null`** on non-invoices protects `d5` (interview schedules), PDF forms, and GUI screenshots from false escalations.

---

### 4. Host-Side Container Watchdog & Pre-Batch Docker Check (`container_io.py`, `agent.py`, `preflight_docker.sh`)
- **Why we changed it (Empirical — no paper needed):**
  - On `v6.1.0` `R2 d3`, Step 6 hung for **`510s`** (total trial timeout `600s`) inside Harbor's `docker.py:949` (`await process.wait()` after `SIGKILL`), because `exec_safe` had no outer host timeout. And on `R3 d6`, a stale Docker daemon failed before the container even started.

```mermaid
sequenceDiagram
    participant Agent as agent.py
    participant IO as exec_safe (container_io.py)
    participant Docker as Harbor env.exec

    Agent->>IO: exec_safe(cmd, timeout=T)
    IO->>Docker: asyncio.wait_for(env.exec, timeout=T+15s)
    Note over Docker: Hung inside docker.py:949
    IO--xDocker: Watchdog cancels after T+15s
    IO->>Docker: Liveness probe: env.exec("true") [8s cap]
    alt Probe returns rc=0 (1st hang)
        IO-->>Agent: Recoverable ExecResult(rc=124)
    else Probe times out OR 2nd consecutive hang
        IO-->>Agent: Raise ServiceUnavailableError
        Agent->>Agent: finally: flush ATIF (0 parity delta) & propagate to Harbor retry
    end
```

- Before launching any batch, [preflight_docker.sh](file:///home/khanhteo1604/VNPTHackarathon/vnptai/kit/scripts/preflight_docker.sh) runs `timeout 15 docker info` + `timeout 20 docker run --rm --entrypoint "" "$IMG" true` to catch wedged Docker daemons before burning trial quota.

---

### 5. Zero-Cache Short-Term Context Masking (`memory.py`)
- **Reference Proofs:**
  1. **Lindenbauer et al., JetBrains Research (2025), *The Complexity Trap: Simple Observation Masking Is as Efficient as LLM Summarization for Agent Context Management* (`arXiv:2508.21433`):** Deterministic observation masking (replacing older verbose tool outputs with compact restorable placeholders while keeping recent turns intact) reduces agent token cost by ~50% while matching or outperforming LLM summarization on SWE-bench Verified — with zero extra LLM calls.
  2. **Anthropic Engineering (2025), *Effective Context Engineering for AI Agents* & Context Editing (`clear_tool_uses`):** High `clear_at_least` hysteresis thresholds exist primarily to amortize prompt-cache (KV prefix) invalidation.
- **Why we changed it (Applied to VNPT Gateway):**
  - Live gateway telemetry confirmed **`cached_tokens == 0.0%`** across all 18 `v6.1.0` trials (zero KV prefix billing discount). Keeping `S1` high at `16K / 4K` paid a re-billing tax on medium-height `BIZ_HTTP` trials (`d5`, `d6`) that plateaued at `12K–15.5K` tokens and triggered `0` S1 masks.
  - Lowering `S1` to **`12,000` trigger / `2,500` minimum reclaim** (while keeping `keep_recent_turns = 4`, Stage-0 manifest pinned, Zone-2 state intact, and `reasoning_content` already stripped at `keep = 0`) reclaims stale tool outputs earlier (`-4.9%` on live BPE replay) without premature context loss.

---

### 6. Honest Exp 7 Calibration & `eval_report.py` Fix (`trajectory.py`, `agent.py`, `experiment_short_term_context.py`, `eval_report.py`)
- **Why we changed it (Empirical — no paper needed):**
  - Four measurement bugs distorted our offline reports:
    1. `trajectory.py` truncated `write_file` arguments to `2,000` chars (chopping 13KB `solver.py` writes and causing `-8.2%` calibration drift on `d2`) → raised to **`16,000` chars** (still secret-scrubbed).
    2. `experiment_short_term_context.py` used a synthetic mock `portal_map` (`+18%` Turn-1 error on `d1`/`d6`) → `probe_and_route` now persists compact live `portal_map`/`spa_api_catalog`/`nav_pages`/`mail_inbox`, and `begin_agent_step` records `extra_notice`.
    3. Exp 7 replayed `extra["subcall"] == True` steps as full main-loop turns → subcalls are now passed through separately for honest `±3%` self-calibration on `v6.7.0` runs.
    4. `eval_report.py` evaluated `bool({"call_1": False}) == True`, reporting `guard_blocks=21` on healthy trials → fixed to `any(bool(v) for v in gb_raw.values())`.

---

### 7. Why `router.py` (`v-pro:medium`) Was Intentionally Left Untouched
- **Why we kept it (Empirical — no paper needed):**
  - Across **2,566 live `b0001` calls**, `v-pro:medium` averaged **`12.6s`** latency and `1,064` output tokens, outperforming `v-pro:low` (`13.8s`, `1,157` output tokens).
  - On `v6.6.0`'s `examples_v6_1_r2`, `router.py` achieved **`6/6 = 1.000`** in `424.6s` mean wall time and `203.6K` mean tokens. Downgrading routine turns to `low` would hurt both speed and accuracy.
