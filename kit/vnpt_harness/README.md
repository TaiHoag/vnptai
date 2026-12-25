# VNPT Track 2 Harness — branch `feat/vnpt-harness-v2`

Status as of 2026-12-24. This file describes what the branch does compared to `main`.

## Summary

| Item | State |
|---|---|
| Commit `67dbb07` "baseline improved harness pipeline, 6/6 1.0" | Pushed to `origin/feat/vnpt-harness-v2` |
| Result reported in the commit | 1.0 on all 6 tasks in `tasks/examples/` (d1–d6) |
| Size | 20 new files, about 4,900 lines (harness, skills, tests) |
| Not yet committed (staged) | `AGENTS.md`, `GEMINI.md`, `.agents/hooks.json`, `.agents/hooks/block_env_team.py`: AI-agent rules and a PreToolUse hook that blocks any read of the team API-key file |

Run it with:

```bash
track2 run -p tasks/examples/<task> --agent-import-path vnpt_harness.agent:VNPTTrack2Agent
```

## Architecture

`VNPTTrack2Agent` ([agent.py](agent.py)) is a Harbor `BaseAgent` (`MODEL_CONNECTION = Terminus2.MODEL_CONNECTION`, `capabilities = AgentCapabilities(base_url=True, atif=True)`). It runs a 6-stage pipeline. A shared control plane handles budget, model routing, memory and logging across all stages.

```mermaid
flowchart TD
    S1["Stage 1: Zero-LLM prober + choose up to 2 skills"] --> L
    subgraph L["Stages 2-4: tool loop (max 60 steps)"]
        R["Read-only phase: extract to /tmp/work, update_state, compile_and_test_policy"]
        R --> P["submit_action_plan"]
    end
    P --> G{"Stage 5: Pre-Commit Gate"}
    G -- REJECT --> R
    G -- APPROVE --> C["Commit phase: run_shell_commit writes /app/output, applies approved mutations"]
    C --> F["finish_task"]
    F --> A["Stage 6: deterministic post-audit + up to 2 repair attempts"]
```

### Control plane (`control_plane/`)

| Module | What it does |
|---|---|
| [governor.py](control_plane/governor.py) | Phases based on a 600 s wall clock: NORMAL, CONVERGE at 420 s, FINALIZE at 510 s, EMERGENCY_FLUSH at 570 s. Retry budgets: 2 gate, 2 grounding, 2 repair. Per-trial cap of 1.5M tokens. Usage is tracked per model and synced to `AgentContext`. |
| [dispatcher.py](control_plane/dispatcher.py) | `AsyncOpenAI` dispatcher for the gateway, with 3 tiers (`v-flash`, `v-swift`, `v-pro`) mapped from `VNPTAI_MODELS`. Always sends `stream: false`. `v-pro` accepts `reasoning_effort` (low, medium or xhigh). The other tiers enable thinking through `chat_template_kwargs`. Detects context overflow and parameter errors and maps them to typed errors. |
| [memory.py](control_plane/memory.py) | Builds 3-zone context: system prompt, a pinned task/manifest block, and a sliding window of 8 turns that shrinks on overflow. Old images are evicted. Observations longer than 4.5K chars become bookmarks under `/tmp/work/bookmarks`, readable with `load_bookmark`. Delta state is kept in `/tmp/work/state.json`. A livelock monitor flags identical repeated reads, 3 calls in a row with less than 5% new output, and repeated GUI actions on an unchanged screen. |
| [trajectory.py](control_plane/trajectory.py) | Writes ATIF-v1.8 `trajectory.json` after every step. Base64 images and secrets are scrubbed. Step 1 is written right away so the file exists even if the trial fails early. |
| [container_io.py](control_plane/container_io.py) | Chunked base64 upload and `exec_safe`, to avoid `E2BIG`/`ARG_MAX` errors on large payloads. |

### Stages (`stages/`)

| Module | Stage |
|---|---|
| [prober.py](stages/prober.py) | **Stage 1.** Uploads helper scripts. Detects the topology (BIZ_HTTP, GUI over HTTP or X11, files), hosts, session cookie and available tools. Takes SHA-256 hashes of all inputs. Pre-extracts policy docs (PDF/text) and xlsx (stdlib JSON) into the prompt. Picks up to 2 skill cards by score. |
| [container_scripts.py](stages/container_scripts.py) | Self-contained scripts that run inside the container: `PROBE_SCRIPT`, `EXTRACT_HELPERS_SCRIPT` (image crop/encode, pdf-text, xlsx-dump, html-text), `GUI_DRIVER_SCRIPT` (capture with ruler grid, OCR boxes, diff %, crop, HTTP or xdotool actions), and `POST_AUDIT_SCRIPT`. |
| [gate.py](stages/gate.py) | **Stage 5.** Re-checks input SHA-256 hashes. Then runs symbolic guards: no mutations on read-only tasks, every email must have `in_reply_to`, at most 1 reply per recipient, and outputs only under `/app/output/`. Last, a fresh-context `v-pro` critic reviews the plan against the verbatim policy docs and the solver code. The critic returns APPROVE or REJECT with a `failure_layer` (SCOPE_VIOLATION, POLICY_SOLVER, EXTRACTION or FORMAT). |
| [gui_engine.py](stages/gui_engine.py) | **Stage 4B.** Grounds actions on the current frame only. `act_reversible` runs batched safe operations. `act_commit` handles irreversible buttons (Duyệt, Từ chối, Lưu, Gửi, Xóa, ...) and requires `item_id`, scope attributes, a reason code and evidence. It goes through the gate before clicking. |
| [post_audit.py](stages/post_audit.py) | **Stage 6.** Checks that outputs exist and match their schema, that inputs are unchanged, and that xlsx sheet names are intact. Recalculates xlsx in LibreOffice and fails on `#REF!`, `#NAME?`, `Err:` and similar errors. If the audit fails, runs a repair loop (at most 2 attempts) that cannot write to inputs. |

### Safety interception in `agent.py`

- `_INPUT_WRITE_RE` blocks, in every phase, any write or delete under `/app/files`, `/app/du_lieu_cu`, `/app/.session` or `/app/.gui_token`.
- In the read-only phase, `_READONLY_BLOCK_RE` and `_OUTPUT_WRITE_RE` block POST/PUT/DELETE/PATCH, mail sends, GUI actions and writes to `/app/output`. These are allowed only after the gate approves. If gate retries run out, only safe writes to `/app/output` are allowed.
- Every `compile_and_test_policy` call saves a versioned solver at `/tmp/work/solvers/vNN_*.py`. A new version becomes the main `policy_solver.py` only when marked final, or when it is not much shorter than the current one (at least 60% of its length). This prevents a short regression from replacing a good solver.
- Model routing: `v-swift` by default. `v-flash` when the prompt is over about 110K chars. `v-pro` (low effort) after a livelock alert or 2 errors in a row. Image questions go to the vision model in a separate call, so base64 data never enters the main history.
- Gateway infrastructure errors (`ServiceUnavailable`, 5xx, connection, rate limit) are passed through after the trajectory is flushed, so Harbor retries the trial.

### Skill cards (`skills/`)

`biz_http.md` (shop/mail/erp web apps), `excel_calc.md`, `gui_desktop.md`, `invoice_ocr.md` (vision OCR plus a Python arithmetic cross-check), `vn_encoding.md` (TCVN3/VNI/VISCII/CP1258 migration). They map to example domains d1–d6.

## Tests

[tests/test_vnpt_harness.py](../tests/test_vnpt_harness.py) has about 690 lines of unit tests for the dispatcher, governor, memory/livelock, gate guards, regex interception and trajectory. The tests use stdlib `unittest`, so `pytest` is not needed. From `kit/`:

```bash
../.venv/bin/python -m unittest discover -s tests -v
```

Last run (2026-12-24): 17/17 OK in about 65 s. Most of that time is LiteLLM retrying a cost-map download when there is no network. The warnings it prints are harmless.

## Open items / next steps

- Commit the staged agent-safety files (`AGENTS.md`, `GEMINI.md`, `.agents/`).
- Run the 100+ tasks in `tasks/public/` (they have no grader) to check for crashes, timeouts and token use. Then run the official batch.
