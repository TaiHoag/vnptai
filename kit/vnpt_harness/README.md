# VNPT Track 2 Harness v6.0 (`feat/vnpt-harness-v6`)

Pro-First, accuracy- and consistency-centered autonomous agent harness for **VNPT AI Hackathon 2026 Track 2**, built as a Harbor `BaseAgent` (`VNPTTrack2Agent`, ATIF-v1.8, 100% stdlib inside containers).

## Validation Summary (`v6.0.0`)

| Benchmark | Result | Gate (`G`) | Avg Tokens / Trial | 100-Task Quota Proj | ATIF / Parity |
|---|---|---:|---:|---:|---:|
| Graded Examples `k=3` (`examples_v6_5_run1..3`) | **6/6 (1.000), 6/6 (1.000), 5/6 (0.878)** -> **17/18 (94.4%)**, **`pass^3 = 5/6 (83.3%)`**, **0.9593 mean reward** | **18/18 (100%)** | ~260K | ~25.3M (16.9% of 150M) | 18/18 OK |
| Public GUI Pilot (`gui_pilot_v6` / `r2`, 4 `GUI_HTTP`+`GUI_X11` tasks) | 0 agent crashes; verified real `gui_act_commit` flows, Tk `clear_first`, `GUI_HTTP` isolation | E3 100% | ~350K | ~31–39M | 8/8 OK |
| Public Hard Pilot (`public_pilot_v6` / `r2`, 8 Hard non-GUI tasks) | 0 agent crashes across all 7 task types & 4 topologies | E3 100% | ~287–359K | ~30.8M | 13/13 OK |
| Tier-0 Unit & Replay Tests (`kit/tests/`) | **76/76 OK** (0 LLM tokens) | — | 0 | — | — |

## Architecture (`v6.0.0`)

v6.0 replaces the v5 split-brain (`v-swift` main loop + `v-pro` compiler + `v-flash` commit) with a **4-stage Pro-First architecture**:

```mermaid
flowchart TD
    S1["Stage 1: Zero-LLM Prober (E3 hashes, portal map, chronological policies, XLSX JSON)"] --> S2
    subgraph S2["Stage 2: Unified v-pro Main Loop (read-only sandbox)"]
        E["Batched extraction, parallel inspect_image, bounded batch_inspect_documents"]
        E --> W["Write & run unified /tmp/work/solver.py -> /tmp/work/staged_output/"]
        W --> P["submit_action_plan (outputs, policy_checklist, external_mutations / commit_script)"]
    end
    P --> G{"Stage 2 Pre-Commit Gate (Layer A deterministic + Layer B v-pro Policy Auditor)"}
    G -- "REJECT (medium -> xhigh)" --> W
    G -- "APPROVE" --> S3["Stage 3: Transactional Idempotent commit_exec.py (commit_ledger.json) + auto-relock"]
    S3 --> S4["Stage 4: Post-Audit + HTTP Readback + Bounded v-pro Repair"]
```

### Core Engineering Invariants
1. **Pro-First Main Loop ([control_plane/router.py](control_plane/router.py)):** `v-pro` is always the main-loop brain with latency-aware `reasoning_effort` (`medium` on Turn 0, errors/recovery, visual synthesis, GUI visual turns, active mutations, and periodic checkpoints; `low` on rapid sequential shell/nav turns; `xhigh` on 2nd-retry hard policy recovery). `v-flash` is strictly banned from the main loop and commits, reserved only for stateless read-only leaf tools (`batch_inspect_documents`, `summarize_large_doc`).
2. **Zero Truncations & Key-Wide RPM Pacing ([control_plane/dispatcher.py](control_plane/dispatcher.py)):** Accuracy-first `v-pro` `max_tokens` floors (`low>=12288`, `medium>=16384`, `xhigh>=20480`), auto-retry on truncated empty `write_file`/`run_shell` JSON, key-wide shared `idg_00000429` cooldown across all tiers, and `AI Guard` HTTP 400 fallback to `v-swift`.
3. **Transactional Idempotent Commit ([container_pkg/commit_exec.py](container_pkg/commit_exec.py)):** On Gate `APPROVE`, the harness automatically promotes approved deliverables to `/app/output/` and executes HTTP/mail mutations or `commit_script` **at most once** keyed in `/tmp/work/commit_ledger.json` (treating HTTP 301/302/303 as committed without re-POSTing), then immediately relocks `commit_mode = "readonly"`.
4. **2-Layer Pre-Commit Gate ([stages/verifier_gate.py](stages/verifier_gate.py)):** Layer A checks E3 input SHA-256 integrity, read-only contracts, duplicate idempotency keys, expected `/app/output/*` paths, staged sanity warnings, LibreOffice XLSX formula recalculation, and GUI `gui_scope_manifest` completion. Layer B runs an independent `v-pro` Policy Auditor against verbatim `policy_docs`, `solver_code`, and `solver_output` (including bidirectional closing-day / period-shift auditing).
5. **Rebuilt Visual-Action GUI Engine ([container_pkg/gui_driver.py](container_pkg/gui_driver.py), [stages/gui_engine.py](stages/gui_engine.py)):** Crisp 50/100px ruler frames without occluding SoM blobs, direct `(x, y)` crosshair-verified `gui_act_commit`, universal Tk/GTK/Chromium `clear_first`, non-hanging `xclip` UTF-8 typing, `gui_scope_manifest` tracking, and `GUI_HTTP` isolation guidance.
6. **Crash-Proof Container I/O & Wall-Clock Resilience ([control_plane/container_io.py](control_plane/container_io.py), [control_plane/budget.py](control_plane/budget.py)):** Timeout-guarded `upload_text` (15s fallback to chunked base64) and `exec_safe` (`rc=124`), `window_turns=12` memory with 54K pre-call guard, 3-turn `FINALIZE` wrap-up (`540s`–`575s`), safe late-trial timeout preservation, and bounded cumulative `batch_inspect_documents`.

## Usage

From `kit/` (WSL):

```bash
# Run 0-token unit & invariant test suite (76 tests)
.venv/bin/python -m unittest discover -s tests -v

# Run graded examples
.venv/bin/track2 run -p tasks/examples --agent-import-path vnpt_harness.agent:VNPTTrack2Agent -n 3 --job-name examples_v6

# Generate telemetry & failure attribution report
.venv/bin/python scripts/eval_report.py jobs/examples_v6

# Official single-use public 100-task batch run (run only when ready)
.venv/bin/track2 batch run --batch-id b0001 --agent-import-path vnpt_harness.agent:VNPTTrack2Agent -n 3
```
