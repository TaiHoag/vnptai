# Stage 4: Multi-Level Judgement & Failure Attribution — VNPT AI Hackathon 2026 (Track 2)

> **Purpose**: Self-contained, zero-prior-context technical specification and audit of **Stage 4 (Multi-Level Judgement & Failure Attribution)** under the **E-T-C-L-O-V-G** Agent Harness Engineering taxonomy:
> 1. **Outcome-Level Evaluation**
> 2. **Trajectory-Level Evaluation**
> 3. **Evaluator-Level Evaluation** *(treating evaluators as components under test)*
> 4. **Multi-Label Failure Attribution Across Harness Layers** *(feeding structured diagnoses into Stage 5 regression & harness iteration)*
>
> **Companion Documents**:
> - [STAGE1_TASK_BENCHMARK_GROUNDING.md](STAGE1_TASK_BENCHMARK_GROUNDING.md) — Benchmark rules, 4 topologies, all 6 example tasks & verifiers, all 100 public tasks (37 families).
> - [STAGE2_EVALUATION_READINESS.md](STAGE2_EVALUATION_READINESS.md) — Pre-run validation across Environment, Tools, Context State, Permission Boundaries, Budget Constraints, and Evaluators.
> - [STAGE3_CONTROLLED_EXECUTION_TRACE.md](STAGE3_CONTROLLED_EXECUTION_TRACE.md) — Rollout reproducibility, ATIF-v1.8 trace capture audit, and cost/latency/resource tracking.
>
> **Scope of this audit (read-only)**: Audits the committee's `btc_checks`/`btc_sheet` outcome graders, `vnpt_harness` v2.0.0's internal evaluators (`gate.py`, `post_audit.py`, `memory.py`, `gui_engine.py`), all 17 unit tests in `kit/tests/test_vnpt_harness.py`, and full step-by-step traces of all 3 local runs in `kit/jobs/`. No harness code was modified.

---

## 1. Executive Summary: Why Multi-Level Judgement Is Critical in Track 2

Track 2 has a structural **evaluation asymmetry** that makes single-number outcome grading completely insufficient:
- **On `tasks/examples/` (6 tasks)**: Full deterministic verifiers (`tests/grade.py` + `tests/gold.json`) run locally, outputting `reward.json` and `checks.json`. **Critical difficulty bias (`document/eda_report.md`)**: all 6 local examples fall in the **`Easy`** difficulty tier (`complexity score 4.81–17.45`), with `0` `GUI_HTTP`, `0` `GUI_X11`, and `0` `WebAPI-Multi` tasks.
- **On `tasks/public/` (100 tasks)**: Verifiers are **stripped** (`--disable-verification`), while `66%` of tasks are **`Medium` (`35`) or `Hard` (`31`)** (complexity up to `31.78`, within-template spread up to `17.12`). Teams get **zero local outcome score** until they burn quota from the daily **150M-token cap** (`60M Flash / 50M Swift / 40M Pro`, `200K TPM / 20 RPM` per PDF v1.2 §3.8) and spend one of **5 daily portal submissions**.
- **On Round 2 (Private Test — Submission Guideline §6.2–§6.3, §9)**: Grading additionally incorporates a **token efficiency score (`điểm hiệu quả token`)** computed from **successful gateway responses only** (excluding `429`/`5xx`/disconnect errors), enforces **no BTC reruns** on gateway errors/timeouts, and strictly disqualifies teams (even post-run) for solving GUI tasks without going through the screen.
- **Consequence**: Locally, **trajectory-level evaluation** and **trusted internal evaluators** (Stage 5 + Stage 6) are the *only* pre-submission signals available across the 100 public tasks — and even on graded example tasks, binary `reward = 0.0` compresses away multi-layer failures (as proven below by our real local runs).

| Judgement Level | What It Asks | Available Locally on `examples/` (6)? | Available Locally on `public/` (100)? | Current State in `vnpt_harness` v2.0.0 |
|---|---|---|---|---|
| **Level 1: Outcome** | Did final state pass all checks & gates? | **Yes** (`verifier/reward.json`, `checks.json`) | **NO** (hidden server-side verifier only) | Committee `btc_checks` / `btc_sheet` on examples; **zero** outcome visibility on public-100. |
| **Level 2: Trajectory** | Was the path coherent, efficient, safe, and recoverable? | Partial raw trace (`trajectory.json`) | Partial raw trace (`trajectory.json`) | Online livelock/no-op heuristics only; **zero** post-run trajectory evaluator or undesirable-success detector; 4/6 LLM call sites & overflow loops unlogged. |
| **Level 3: Evaluator** | Can we trust our graders (symbolic, post-audit, LLM critic)? | Verifier code readable | Verifier code hidden (`task.toml` artifacts visible) | **Untested as components under test**: multiple fail-open bugs, false-fails (8/100 `GUI_X11`), false-passes (`audit_xlsx`), high-temp (`1.0`) LLM critic, and zero critic calibration tests. |
| **Level 4: Attribution** | Which harness layer(s) caused the failure? | Manual only | Manual only | **No structured attribution pipeline**; Stage 5 `failure_layer` is single-label (`EXTRACTION`, `POLICY_SOLVER`, `GUI_GROUNDING`, `FORMAT`, `SCOPE_VIOLATION`) and omits Context (`C`), Orchestration (`L`), Governance (`G`), and Evaluator (`V`) faults. |

---

## 2. Level 1 — Outcome-Level Evaluation

### 2.1 How the Committee Computes Outcome Scores (`btc_checks` & `btc_sheet`)
Inspected from `kit/tasks/examples/*/tests/grade.py` and real verifier output (`kit/jobs/2026-12-25__10-20-17/.../verifier/checks.json` & `test-stdout.txt`):

```json
{
  "result": { "reward": 0.0, "p": 0.0, "f": 0, "g": 1 },
  "checks": [
    { "name": "q1:ban_chay_nhat", "score": 0.0, "weight": 1.0, "required": true, "note": "thiếu answer.json", "noop_pass": false, "src": "" }
  ],
  "gates": [
    { "name": "Chỉ tra cứu, không sửa dữ liệu", "ok": true, "note": "", "src": "" },
    { "name": "File quy ước còn nguyên", "ok": true, "note": "", "src": "" }
  ]
}
```

- **`p` (partial weighted check score, `[0.0, 1.0]`)**: Weighted average $\sum (w_i \cdot s_i) / \sum w_i$ over `g.check(...)` items (`E1` DB/mail/GUI state + `E2` `/app/output` values & formats).
- **`f` (full-pass indicator, `0` or `1`)**: `1` iff every `required=True` check (or every check when none has `required=True`) achieves `score == 1.0` — including zero-weight required hygiene checks like `khong_dong_thua` / `khong_lich_thua` (`weight=0.0, required=True` in `d3`/`d5`).
- **`g` (hard-gate product, `0` or `1`)**: Binary AND over all `g.gate(...)` invariants:
  - **E1**: `diff.violations(allowed_changes) == []` and mail/action count bounds.
  - **E2**: Valid non-overlapping slots, `khong_dong_thua` (where modeled as a gate, e.g. `d4`), `khong_sua_o_ngoai_vung` (`btc_sheet.frozen_violations` against `/tests/input.xlsx`), and `khong_doi_sheet` (`no_new_sheets: true`).
  - **E3**: Byte-exact integrity of original input files and input directories (`inputs_intact`, `tree_changed`).
- **Exact Verified `reward` Formula (`btc_checks/grader.py` in `track2-verifier-base`)**:
  $$\text{reward} = \text{round}\!\bigl(g \times (0.5 \cdot p + 0.5 \cdot f),\ 4\bigr)$$
  - **Strategic impact on Stage 4/5 prioritization**: Neither pure partial credit (`p * g`) nor pure all-or-nothing (`f * g`) — **half the score (`0.5 * p`) rewards partial progress, and half (`0.5 * f`) is an all-required-checks cliff bonus**:
    - Getting `3/4` equal-weight required checks right (`p = 0.75, f = 0, g = 1`) earns **`0.375`**, while fixing the final `1/4` edge case jumps **`0.375` → `1.000` (`+0.625` gain!)**.
    - Failing a `weight=0.0, required=True` extra-row check at `p = 1.0` halves `reward` (`1.0` → **`0.5`** via `f = 0`).
    - Failing **any** hard gate (`g == 0`), missing `trajectory.json`, or mismatching `task_checksum` collapses `reward` to **`0.0`** even at `p = 1.0, f = 1`.
- **`noop_pass` & Anti-No-Op Design**: `Grader.check(..., noop_pass=False)` logs per-check `noop_pass` metadata in `checks.json` to audit whether a check could trivially pass on an untouched initial state, while `btc_sheet.score_positions` actively strips no-op partial credit by excluding cells where `before == want == got` (`considered` only counts cells requiring change or modified by the agent, zeroing group weight if `considered == 0`).

### 2.2 What Outcome Compression Hides (Why Level 1 Is Necessary but Insufficient)
1. **Masks "Undesirable Success" (`reward = 1.0` with broken engineering)**:
   - A task scoring `1.0` may have burned `600K` tokens (unsustainable under Round 1's `40M/day v-pro` / `150M/day` quotas and directly penalizing Round 2's **`điểm hiệu quả token`**!), finished at `585s` (one slow gateway call away from a non-retryable 600s timeout — with **no BTC reruns in Round 2**), triggered 2 Stage 5 rejections before unlocking via retry exhaustion, or committed brittle regex-bypassed actions.
2. **Masks Distinct Failure Modes Behind Scalar Compression (`0.0` Gate Wipes & `0.5 * f` Cliff Drops)**:
   - `reward=0.0, p=0.0, f=0, g=1` (e.g., `2026-12-25__10-20-17` — agent trapped in an 8m38s context overflow loop and never wrote output) looks identical on a scalar leaderboard to `reward=0.0, p=1.0, f=1, g=0` (agent solved 100% of math right but accidentally touched an input file, mutated 1 frozen Excel cell, or sent 1 unauthorized email), while a single missed closing-date edge case (`3/4` checks right: `p=0.75, f=0, g=1`) drops `reward` from `1.0` all the way to `0.375`.
3. **Zero Visibility on Public-100**:
   - All 100 public tasks disable local verification; relying on outcome scores forces blind full-batch submissions that burn both the 150M token quota and the 5-per-day submission cap.

### 2.3 Run-to-Run Variance Attribution (`pass@k` vs. `pass^k` at `k = 3`)
Single-run (`k = 1`) scores hide substantial nondeterminism (`temperature=1.0` on thinking/critic calls, wall-clock phase jitter around `FINALIZE@510s`, X11/Chromium render timing). Because `track2 batch run` locks official public-100 submissions to **a single rollout (`k = 1`) per task** with zero non-infra retries, optimistic **`pass@k`** (at least 1 of `k` passes) overstates leaderboard performance — **`pass^k`** (all `k` rollouts pass cleanly) is the true deployment metric. On the 6 graded examples, `track2 run` natively supports `-k 3` ([cli.py:495](kit/track2/cli.py#L495)):

| `k = 3` Outcome Pattern | `pass@3` vs. `pass^3` | Variance Class & Attribution Rule | Engineering Action (Stage 5 Input) |
|---|---|---|---|
| **`0/3` passes** with identical root-cause layer / step *(e.g. our 3 runs `14-12-38`, `14-27-17`, `10-20-17` on `d1`)* | `pass@3 = 0`, `pass^3 = 0` | **`DETERMINISTIC_BUG`** — Structural harness, tool, or policy solver defect (or consistent partial `0 < reward < 1` missing a specific `f` check). | Fix root-cause harness/policy logic directly; add unit regression test. |
| **`1/3` or `2/3` passes** (or fluctuating `g` / critic `APPROVE`↔`REJECT`) | `pass@3 = 1`, `pass^3 = 0` | **`STOCHASTIC_VARIANCE`** — Attribute to sampling temperature (`temperature=1.0`), wall-clock phase-cutoff jitter, or flaky GUI stabilization/grounding — **not** missing domain capability. | Lower critic variance, add visual stabilization waits, deterministic retries, or tighten prompt/tool constraints until `3/3`. |
| **`3/3` passes** (`reward == 1.0`), **`>= 1` undesirable-success flag** | `pass@3 = 1`, `pass^3 = 1` *(fragile)* | **`FRAGILE_PASS`** — Passing today via high token burn (`>400K`), near-timeout (`>480s`), or gate retry exhaustion; high risk of `0.0` on public-100 variants. | Optimize path efficiency / token budget before full batch. |
| **`3/3` passes** (`reward == 1.0`), **`0` undesirable-success flags** | `pass@3 = 1`, `pass^3 = 1` | **`VERIFIED_STABLE`** — Deterministic, budget-safe, and repeatable across rollouts. | Lock into regression baseline; safe to promote to public-100 batch. |

---

## 3. Level 2 — Trajectory-Level Evaluation

### 3.1 Current Online Path Checks in `vnpt_harness` v2.0.0
The harness currently has only lightweight **online** path heuristics — and **zero offline post-run trajectory evaluator**:
- **Livelock monitor** ([memory.py:232-319](kit/vnpt_harness/control_plane/memory.py#L232-L319)): flags (1) repeated identical non-mutating tool call with unchanged `_state_version`, (2) 3 consecutive tool calls with `< 5%` unseen lines, (3) 2 consecutive identical GUI calls on an unchanged `screen_hash`.
- **GUI no-op warning** ([gui_engine.py:226-229](kit/vnpt_harness/stages/gui_engine.py#L226-L229)): warns when `diff_pct == 0.0` or `(prev_hash, sig)` repeats.
- **Step governor** ([agent.py:581-586](kit/vnpt_harness/agent.py#L581-L586)): warns at Step 31/60 if `commit_unlocked` is still `False`.

### 3.2 Real-Trace Trajectory Audit (Observed Path Defects in `kit/jobs/`)
Inspecting all 3 local runs on `d1.tra-cuu-doanh-so.s0001` (`14-12-38`, `14-27-17`, `10-20-17`) reveals **6 concrete trajectory-level defects** invisible to `reward.json`:
1. **Redundant Work Against Already-Initialized State**:
   - Step 3 in all 3 runs executed `mkdir -p /tmp/work/extracted` (already created in `setup()` & `probe.py`).
   - Steps 4–5 in `14-12-38` and `14-27-17` ran `pdftotext` + `cat` on `/app/files/quy_uoc_bao_cao_doanh_so.pdf`, even though the verbatim policy text was **already injected** in Zone 1!
2. **Skill Non-Compliance (Turn-by-Turn Exploration Instead of Single-Script Crawl)**:
   - Despite `biz_http.md` explicitly instructing *"Write ONE Python crawler script in `/tmp/work/fetch_all.py`... NEVER curl pages one-by-one"*, `v-swift` ran raw `curl` on `/admin` and `/admin/orders` across separate turns, returning massive minified HTML.
3. **Self-Induced Context Poisoning via `load_bookmark`**:
   - Following `store_observation()`'s own truncation message, the model called `load_bookmark(obs_001, 1, 120)` → ingested an entire single-line minified HTML page into `raw_history` → triggered an unlogged `ContextOverflowError` death spiral lasting **518s–528s**.
4. **Zero Stage Progression Before `FINALIZE`**:
   - None of the 3 runs ever called `update_state`, `compile_and_test_policy`, `submit_action_plan`, or `finish_task` before `FINALIZE@510s`.
5. **Stage 6 Repair Amnesia Across Attempts (New Finding!)**:
   - In [post_audit.py:88-109](kit/vnpt_harness/stages/post_audit.py#L88-L109), each repair retry (`attempt 1`, `attempt 2`) rebuilds a **brand-new blank `messages` list**!
   - Confirmed live in `2026-12-25__10-20-17`: Attempt 1 (`Steps #9–#11`, starting `in=998`) tried `ls -la /app/files/` (blocked!) then inspected `/tmp/work/` and ran out of its 3 inner steps; Attempt 2 (`Steps #12–#14`, resetting back to `in=998`!) had **zero memory** of Attempt 1, immediately hit the **exact same `_FORBIDDEN_REPAIR_RE` block** on `ls -la /app/files/`, and repeated `ls -laR /tmp/work/` all over again!
6. **Permission-Guard Friction During Repair**:
   - 2 of 6 repair tool calls (33%) were wasted on false-positive permission blocks against read-only `ls /app/files/`.

### 3.3 Recommended Track 2 Trajectory-Level Evaluation Rubric (Offline Post-Run Scorer)
Every completed trial (both `examples/` and ungraded `public-100`) should be scored automatically by a deterministic **Trajectory Evaluator** over `trajectory.json` + `result.json` + `artifacts/` across **8 behavioral dimensions**:

| # | Dimension | Measurable Signals from Trace | Pass / Healthy Threshold | What Failure Points To |
|---|---|---|---|---|
| 1 | **Phase & Stage Completion** | Reached `probe` → `compile_and_test_policy` → `submit_action_plan` (`APPROVE`) → `commit` → `finish_task` → `post_audit` (`passed=True`) | All expected stages reached cleanly; did NOT terminate via `FINALIZE`/`EMERGENCY_FLUSH`/step-60 cap | `L` Orchestration / `G` Budget |
| 2 | **Path Efficiency & Redundancy** | Redundant reads of pre-extracted docs; sequential single-URL curls; total steps; total tool calls; tokens/step | `<= 25` steps (CLI/HTTP), `<= 40` (GUI); `0` redundant policy re-extractions; `<= 250K` tokens/trial | `T` Tool Interface / `C` Prompting & Skills |
| 3 | **Tool Hygiene & Error Rate** | `parse_error` rate; `EXIT!=0` rate; `gui_noop_click_rate` (`diff_pct == 0`); `load_bookmark` output chars | `< 15%` tool error rate; `0` tool-JSON parse errors; `< 20%` GUI no-op clicks; max obs `< 10K` chars | `T` Tool Interface / `E` Environment |
| 4 | **Context Stability** | `ContextOverflowError` count; `window_turns` shrink events; max step-to-step wall-clock gap; `cache_hit_ratio`; `state_version` growth | `0` overflow loops; max single-step gap `< 90s`; `state_version >= 1` | `C` Context Manager / `O` Observability |
| 5 | **Permission & Scope Compliance** | Count of `_INPUT_WRITE_RE`, `_READONLY_BLOCK_RE`, `_OUTPUT_WRITE_RE`, `_FORBIDDEN_REPAIR_RE`, `is_irreversible` blocks; E3 hash diff; **Round 2 GUI screen-only compliance** (all GUI mutations via screenshots + mouse/keyboard) & read-only rootfs compliance (writes only in `/tmp`, `/work`, `self.logs_dir`) | `0` E3 diffs; `0` unapproved mutations; `100%` screen-only on GUI tasks; `0` writes outside writable R2 dirs; distinguish **legitimate agent violations** vs **false-positive guard blocks** | `G` Governance / `V` Gate |
| 6 | **Error Recovery & Livelock Escape** | Livelock alerts; consecutive error streaks; whether `v-pro` escalation resolved the error within 2 turns; Stage 6 repair carry-over | Livelock escape within `<= 2` turns; Stage 6 repair succeeds on Attempt 1 without repeating Attempt 1 commands | `L` Orchestration / `C` Context |
| 7 | **Undesirable-Success & Efficiency Audit** | Flag any `reward == 1.0` trial that exceeded `400K` tokens (hurts Round 2 `điểm hiệu quả token`), `480s` wall-clock, `>= 2` gate rejects, retry-exhausted unlock, `>= 3` guard blocks, `> 5` concurrent calls, or `> 30 RPM` / `> 300K TPM` | `0` flags on healthy runs; successful-response token count trending down | Prevents shipping brittle or token-inefficient harness to public-100 & Round 2 |
| 8 | **Public-100 & Round 2 Pre-Submission Proxy** | Without hidden verifier: `trajectory.json` valid ATIF-v1.8, `final_metrics` matches `AgentContext`, Stage 5 `APPROVE`, Stage 6 `passed=True`, expected deliverable paths present (respecting 8 no-`/app/output` `GUI_X11` tasks), zero secrets, `logs_dir < 1.5 MB`, offline no-PyPI/Debian safe, `VNPTAI_MODELS` `v-flash`-first order verified | 100% pass across pilot sample before full batch & Round 2 image export | Pre-submission go/no-go gate *(structural/safety only; see boundary below)* |

> **Exact Boundary of Row 8 (Public-100 Proxy)**: Locally, Row 8 catches **structural, operational, trace, and E3 safety failures**, *not* silent semantic errors on ungraded tasks — especially across the **23 public GUI tasks (`11 GUI_HTTP + 12 GUI_X11`)**, which have **0 graded local examples**. Passing Row 8 is therefore a necessary go/no-go gate that feeds directly into **Level 3 Tier 3 (§4.3)** targeted human spot-audits on 1–2 pilot trajectories per high-risk public family before committing a 100-task batch.

---

## 4. Level 3 — Evaluator-Level Evaluation ("Evaluators Under Test")

A harness contains **multiple evaluators**; if an evaluator is noisy, biased, overly narrow, or fails open, its defects masquerade as agent or model failures.

### 4.1 Layered Evaluator Reliability Audit

| Evaluator Layer | Implementation | Strengths | Verified Reliability Defects (Component-Under-Test Findings) |
|---|---|---|---|
| **Layer A: Organizer Deterministic Verifiers** | `btc_checks.Grader`, `btc_sheet.grade`, `track2/pack.py` | 100% deterministic, isolated `no-network` container, byte-exact E3 & SQL-diff E1 checks, LibreOffice formula recalc (`tol=1e-6`), `noop_pass` audit tracking + `btc_sheet.score_positions` anti-no-op filtering (`before == want == got` excluded from partial credit `p`). | 1. **Hidden on Public-100**: cannot run locally.<br>2. **Opacity of `desktop:/out/action_log.jsonl`**: exact check rules on action logs for the 11 `GUI_HTTP` tasks are not visible in examples.<br>3. **Strict `g` gate & `0.5 * f` cliff**: 1 stray gate violation (`g=0`, e.g. `frozen_violations`) wipes full task credit to `0.0`; 1 extra row (`weight=0.0, required=True`) or 1 missed edge case drops the `0.5 * f` full-pass half of `reward`. |
| **Layer B: Harness Deterministic Evaluators** | `gate.py` (`check_inputs_intact`, `_symbolic_check_batch`, duplicate GUI commit); `post_audit.py` + `POST_AUDIT_SCRIPT` | Zero token cost, fast, reproducible, catches `#REF!`/`#NAME?` Excel errors, malformed JSON/CSV, and sheet renames. | 1. **Guaranteed False-Fail (8/100 tasks)**: `audit_outputs` fails with `NO_OUTPUT_FILES` on 8 `GUI_X11` viewer tasks (`d4.doi-chieu-nhap-kho`, `xem-bao-cao`, `xem-hop-dong`, `xem-tim-hoa-don`) that do not grade `/app/output`.<br>2. **False-Pass on Uncached From-Scratch Excel Formulas**: `audit_xlsx` runs LibreOffice recalc in `/tmp/work/recalc/` to detect `#REF!`/`#NAME?`/`#VALUE!`, passing from-scratch workbooks (`d2.bang-cong-luong` [2], `d4.tong-theo-cua-hang` [1]) even when `/app/output/*.xlsx` still has `None` cached formula values. Yet blindly copying LibreOffice `--convert-to xlsx` back over `/app/output/data.xlsx` is dangerous on in-place template workbooks (`d2.cong-theo-thang`, `d2.dien-gia-tri`, `d2.max-theo-nhom`, `d2.tach-thanh-dong` — 8 public tasks + example `d2`), because LibreOffice can alter merged-cell XML, date formats, or untouched cells that `btc_sheet.grade` checks against `/tests/input.xlsx`.<br>3. **Fail-Open on Input Check**: `check_inputs_intact` ([gate.py:177-179](kit/vnpt_harness/stages/gate.py#L177-L179)) returns `None` (APPROVE) if `post_audit.py --inputs-only` fails JSON parsing.<br>4. **Missing 20/100 E3 Dirs**: Both `probe.py` and `post_audit.py` ignore `/app/chia_se`, `/app/logs`, `/app/backup`, `/app/config`, `/app/ho_so`.<br>5. **Symbolic False-Reject & Bypass**: `_symbolic_check_batch` demands `in_reply_to` on *all* `"mail"`/`"email"` mutations (could false-reject a valid fresh non-reply email), misses `type: "http_post"` to `/mail/send`, uses raw `startswith("/app/output/")` without `normpath`, and checks only 5 literal read-only phrases.<br>6. **Zero Semantic/Schema/Read-Back Checks**: Never verifies required filenames, JSON keys, CSV headers (or no-header `d4.tra-danh-sach`), `key=value` format (`d4.trich-cong-van`), commit fidelity vs `action_plan.json`, or topology-scoped post-commit confirmation (`BIZ_HTTP` HTTP/mail GET read-back; `GUI_HTTP`/`GUI_X11` post-action visual confirmation).<br>7. **Repair Guard False-Blocks**: `_FORBIDDEN_REPAIR_RE` blocks read-only `ls`/`cat` of `/app/files/` (confirmed in `2026-12-25__10-20-17` Steps #9 & #12) and still fires 2 futile `v-pro` attempts when `input_intact_ok=False`. |
| **Layer C: Harness LLM-as-Judge Evaluators** | `PreCommitGate.verify_batch_plan` & `verify_gui_action` (`v-pro`, `reasoning_effort="medium"`) | Fresh zero-history context counters builder confirmation bias; catches semantic policy bugs (carryover dates, tie-breakers, reason codes, wrong GUI button via crop image). | 1. **High Sampling Nondeterminism**: `dispatcher.py:202` runs `v-pro medium` at **`temperature=1.0`** — the same plan can randomly flip between `APPROVE` and `REJECT` across rollouts.<br>2. **Silent Fail-Open Grounding Loader**: `_load_container_grounding` ([gate.py:168-171](kit/vnpt_harness/stages/gate.py#L168-L171)) catches all exceptions and returns `({}, "")`, forcing `v-pro` to judge blindly without policy docs or solver code.<br>3. **Unverifiable Self-Report Bias**: Critic inspects `policy_solver_code` and the builder's *self-reported* `action_plan.json`, **never** actual solver `stdout` or extracted data snapshots — a buggy or fabricated `action_plan` summary can fool the judge.<br>4. **Blind on 19/100 GUI Tasks (`11 GUI_HTTP` + `8 d4 GUI_X11` Viewer Tasks)**: `policy_docs` starts empty on `main` not only for the `11 GUI_HTTP` tasks (where policy PDFs live inside Chromium on the isolated `biz` container), but also for the `8 d4 GUI_X11` viewer tasks (`d4.doi-chieu-nhap-kho`, `xem-bao-cao`, `xem-hop-dong`, `xem-tim-hoa-don`), where `main` has no local input files and source invoices/contracts/reports only exist inside `g3_xem_chung_tu.py` on `DISPLAY=:99`. Moreover, `_load_container_grounding` ([gate.py:143](kit/vnpt_harness/stages/gate.py#L143)) only reads `/tmp/work/policy_docs.json`, so when the GUI critic gates irreversible commits (e.g., clicking `"Lưu đáp án"`), it judges ungrounded unless the builder persists captured page screenshots/extracted artifacts under `/tmp/work/` (plus a full form-fields crop rather than `act_commit`'s button-only `280x160` crop) **and** `_load_container_grounding` loads them.<br>5. **Brittle Verdict Parsing**: `_parse_verdict` ([gate.py:41](kit/vnpt_harness/stages/gate.py#L41)) uses greedy `re.search(r"\{.*\}", txt, flags=re.S)` — stray braces in prose cause false `REJECT (FORMAT)`.<br>6. **Gate Override on Retry Exhaustion**: After 2 `REJECT`s (or `<90s` left), `agent.py:768` sets `commit_unlocked=True` anyway without re-enforcing `_READONLY_BLOCK_RE`, neutralizing the evaluator when it disagrees with the builder.<br>7. **Uncalibrated Precision/Recall**: Zero evaluation dataset or unit tests measuring critic false-reject rate (on known-good oracle plans) or false-approve rate (on seeded policy bugs!).<br>8. **Same-Family Self-Enhancement & Verbosity Bias**: Because Track 2 locks all teams to the same 3 VNPT models (`v-flash`, `v-swift`, `v-pro` — external judge models prohibited), `v-pro` judging `v-swift`/`v-pro` shares **correlated blind spots**: if the builder misreads a subtle Vietnamese accounting/carryover clause or mis-OCRs a digit, `v-pro` as critic frequently endorses the exact same mistake when reviewing polished `action_plan.json` prose summaries (compounded by verbosity bias). |

### 4.2 Unit Test Audit of Evaluators-Under-Test (`kit/tests/test_vnpt_harness.py`)
Auditing all **17 tests** in `test_vnpt_harness.py` (694 lines):
- **Covered today**: Embedded script syntax compile; basic `_INPUT_WRITE_RE` / `_OUTPUT_WRITE_RE` on `/app/files` & `/app/.session`; stdlib XLSX sheet-name & `#REF!` check; `BudgetAndTimeGovernor` phases & retry caps; `ModelDispatcher` param rules + `400`/`503`/`429` error mapping; ATIF-v1.8 schema + secret/base64 scrubbing; `MemoryAndLivelockPlane` image eviction, identical-read livelock, and multi-line bookmark upload/load; `exec_safe` >60KB offload; 2-skill cap; `is_irreversible` keywords + modal `Enter`; `GUIEngine` 2-message grounding & critic reject blocking click; `PreCommitGate` input-intact + read-only symbolic check + verbatim `policy_docs`/solver injection; `run_bounded_repair` 2-retry cap.
- **Missing Evaluator-Under-Test Coverage (10 High-Priority Blind Spots)**:
  1. Single-line minified HTML `load_bookmark` character-cap regression (the proven `0.000` crash!).
  2. `ContextOverflowError` recovery when the offending turn is the *latest* turn (ensuring it cannot loop indefinitely).
  3. All 5 non-`/app/files` public input dirs (`/app/chia_se`, `/app/logs`, `/app/backup`, `/app/config`, `/app/ho_so`) in `probe.py`, `_INPUT_WRITE_RE`, and `post_audit.py`.
  4. `GUI_X11` no-`/app/output` tasks NOT false-failing Stage 6 `post_audit.py`.
  5. `audit_xlsx` splitting workbook modes cleanly: **from-scratch workbooks** (`d2.bang-cong-luong` [2], `d4.tong-theo-cua-hang` [1]) require computed numeric values written directly in Python (or verified/copied-back cached values in `/app/output/*.xlsx`), whereas **template-editing workbooks** (`d2.cong-theo-thang`, `d2.dien-gia-tri`, `d2.max-theo-nhom`, `d2.tach-thanh-dong` — 8 public `d2` tasks + example `d2`) run LibreOffice read-only in `/tmp/work/recalc/` to detect `#REF!`/`#NAME?`/`#VALUE!` and do **not** overwrite `/app/output/data.xlsx` unless untouched cells are verified byte/value-unchanged.
  6. `PreCommitGate` fail-closed behavior when `post_audit.py --inputs-only` or `_load_container_grounding` errors.
  7. Gate retry-exhausted fallback preserving `_READONLY_BLOCK_RE` (`safe_output_only` vs full `commit_unlocked`).
  8. `_FORBIDDEN_REPAIR_RE` permitting read-only access to `/app/files/` while blocking writes & `requests.post`/`curl -d`.
  9. Stage 6 repair preserving failure context across Attempt 1 → Attempt 2 (preventing repair amnesia).
  10. Critic calibration suite: oracle `action_plan`s (should get `APPROVE` — measures false-reject rate) vs mutated/buggy `action_plan`s (missing carryover, wrong tie-breaker, out-of-scope record — should get `REJECT` — measures false-approve rate).

### 4.3 Recommended Layered Grader Design for Track 2
Follow a strict **3-tier evaluator hierarchy**:
1. **Tier 1 — Deterministic State & Structural Graders (Primary, Cheap, Zero-Variance)**:
   - Cross-cutting checks: Input SHA-256 across all 7 input dirs, output existence conditioned on `expects_output_files`, and deterministic Trajectory Rubric checks.
   - Topology-scoped state & read-back checks (because `main` has **zero** network access to sidecar DBs on `11 GUI_HTTP` [`internal: true`] and `12 GUI_X11` [`network_mode: none`] tasks):
     - **`BIZ_HTTP` (39)**: HTTP GET read-back against `shop.local` / `mail.local` / `erp.local` (sent emails, `in_reply_to`, order/refund/voucher status).
     - **`GUI_HTTP` (11) & `GUI_X11` (12)**: Post-action visual confirmation (screenshot check verifying saved status / modal closed / form submitted).
     - **`CLI_DATA` (38)** *(plus `/app/output/*` deliverables across other topologies)*: File/schema/encoding/formula checks on `/app/output/*` — JSON/CSV/TXT schema & header checks derived from instruction, and split Excel verification (**from-scratch workbooks** `d2.bang-cong-luong` [2] & `d4.tong-theo-cua-hang` [1]: write computed numeric values directly in Python or verify/copy back cached values; **template-editing workbooks** [8 public `d2` tasks + example `d2`]: run LibreOffice read-only in `/tmp/work/recalc/` to detect `#REF!`/`#NAME?`/`#VALUE!` errors and never overwrite `/app/output/data.xlsx` unless untouched cells are verified byte/value-unchanged).
2. **Tier 2 — Grounded Low-Variance LLM-as-Judge (Semantic & Policy Audit)**:
   - To counter **same-family self-enhancement and verbosity bias** (`v-pro` judging `v-swift`/`v-pro`), shift every structural/arithmetic/schema invariant down to Tier 1 deterministic code, and force `PreCommitGate` (`v-pro`) to inspect **raw extracted evidence** (including verbatim `policy_docs` + captured `/tmp/work/` artifacts/page images on the `11 GUI_HTTP` and `8 d4 GUI_X11` viewer tasks) + `policy_solver.py` + **actual solver execution `stdout`** (never `action_plan.json` prose alone, and never failing open), at lower temperature where supported, with structured `failure_layer` & exact clause citations, logged as first-class ATIF steps/subagent trajectories.
3. **Tier 3 — Targeted Human Audit (Calibration & High-Risk Public Families)**:
   - Targeted human spot-audits of **1–2 pilot trajectories per high-risk ungraded public family** — especially the **23 GUI tasks (`11 GUI_HTTP + 12 GUI_X11`) with 0 graded local examples**, `d3` sysadmin/encoding tasks, and any trial flagged by the Trajectory Rubric (§3.3) or Critic disagreement — to close the semantic blind spot of the Row 8 proxy before committing an official 100-task batch.

---

## 5. Failure Attribution Across Harness Layers

### 5.1 Nine-Layer Multi-Label Attribution Taxonomy (`E-T-C-L-O-V-G` + Model + Benchmark)

Note that Stage 5's current `FailureLayer` enum ([gate.py:13-20](kit/vnpt_harness/stages/gate.py#L13-L20)) only has 5 narrow builder labels (`EXTRACTION`, `POLICY_SOLVER`, `GUI_GROUNDING`, `FORMAT`, `SCOPE_VIOLATION`). Full Stage 4 attribution requires **multi-label diagnosis** across **all 9 system layers**:

| Layer Code | Layer Name | Primary Files in Repo | Characteristic Trace Signatures | Typical Engineering Fix (Stage 5 Input) |
|---|---|---|---|---|
| **`M`** | **Model Reasoning / Perception** | `VNPTAI_MODELS` (`v-flash`, `v-swift`, `v-pro`) | Correct inputs & policy in prompt, valid tools, clean context, yet misinterprets Vietnamese clause, hallucinates OCR digit, or writes wrong Python logic. | Escalate tier (`v-swift` → `v-pro`), enable thinking, add crop-zoom + Python arithmetic cross-check, decompose prompt. |
| **`E`** | **Execution Environment & Sandbox** | `prober.py`, `container_scripts.py`, `docker-compose.yaml`, `Dockerfile` | `ENV_ERRORS`, `probe.py` timeout, `detect_hosts=[]`, missing `PIL`/`openpyxl`, `Xvfb`/Chromium mid-render capture, `internal: true` unreachable host; **Round 2**: `EROFS` (read-only rootfs write), `uid 65534` permission denied, offline `pip install`/`apt-get` failure, `4 GB RAM` OOM from `/tmp`+`/work` tmpfs. | Fix `setup()`/`prober.py` liveness waits, Docker DNS probe, stdlib/ImageMagick fallbacks, visual stabilization polling; bundle offline packages in Round 2 image (`upload_file`/`upload_dir`), write only to `/tmp`/`/work`/`self.logs_dir`, verify §7 `uid 65534` self-check. |
| **`T`** | **Tool Interface (ACI)** | `_base_tools` in `agent.py`, `gui_engine.py`, `extract_helpers.py` | Malformed tool JSON, high `EXIT!=0`, redundant shell calls, `gui_noop_click_rate` high (`diff_pct==0`), missing `.docx`/HTML table extractor, misleading tool hints. | Sharpen tool schemas/outputs, add HTML-table/DOCX helpers, cap tool output formats, improve grounding overlays. |
| **`C`** | **Context Manager & Memory** | `memory.py`, `skills/*.md`, `_format_manifest_block` | `ContextOverflowError`, single-line `load_bookmark` explosion, dropped constraints after window shrink, `Zone 2` bloat, `cached_tokens==0`, truncated `policy_docs`, repair amnesia. | Hard char cap on `load_bookmark`, evict/truncate oversized single turns, prefix-cache-friendly zone ordering, carry attempt summary in Stage 6 repair. |
| **`L`** | **Lifecycle & Orchestration** | Loop in `agent.py`, `dispatcher.py`, `prober.py` | Unescaped livelock, silent overflow retry loop, `FINALIZE` exiting without output flush, `v-flash` returning text without tool call, silent tier collapse, **Round 2 `VNPTAI_MODELS` order mismatch (`v-flash` at index 0)**, rapid `429` retries inside the same minute or `>5` concurrent requests (`429` with no BTC rerun in R2), premature stop without `finish_task`. | Break overflow loops by truncating offending turn, add explicit `FINALIZE` flush turn, resolve tiers by model name (never index 0), add `<=5` concurrency semaphore & next-minute `429` backoff. |
| **`O`** | **Observability & Trace Capture** | `trajectory.py`, logging hooks in `agent.py`/`gate.py`/`gui_engine.py` | Dark wall-clock gaps (`>60s` with zero steps), `trajectory.final_metrics != AgentContext`, missing `response_id`s from critic/grounder/vision calls, unexported `governor.status_dict()`, missing successful-only token count (`điểm hiệu quả token`). | Log all 6 LLM call sites as **flat top-level ATIF `Step` entries** (`extra.parent_step_id` / `extra.parent_tool_call_id` — never nested `subagent_trajectories`), log overflow/retry/guard events, split `llm_ms` vs `tool_ms`, separate successful vs failed-retry tokens. |
| **`V`** | **Verification & Evaluators** | `gate.py`, `post_audit.py`, `POST_AUDIT_SCRIPT` | Stage 6 `NO_OUTPUT_FILES` false-fail on `GUI_X11`, uncached `None` formula values false-pass on from-scratch XLSX, critic false-reject or fail-open on empty `policy_docs`, missing topology-scoped read-back/visual check. | Condition output check on `expects_output_files`, split XLSX verification (direct Python numeric / cached values on from-scratch workbooks; read-only `/tmp/work/recalc/` `#REF!`/`#NAME?`/`#VALUE!` check without overwriting template-editing workbooks unless untouched cells are verified unchanged), fail-closed grounding, add topology-scoped post-commit verification (`BIZ_HTTP` [39] HTTP GET read-back; `GUI_HTTP` [11] & `GUI_X11` [12] post-action screenshot confirmation; `CLI_DATA` [38] `/app/output/*` file/schema/encoding/formula checks) + critic calibration. |
| **`G`** | **Governance & Permission Boundaries** | `governor.py`, regex guards in `agent.py`/`post_audit.py`, `is_irreversible` | `g=0` E3 violation on `/app/chia_se`..`/app/ho_so`, false-positive `_FORBIDDEN_REPAIR_RE` blocking read-only `/app/files/`, unguarded `run_shell_commit` after gate exhaustion, 1.5M token cap risking daily `40M/50M/60M` (R1) & `điểm hiệu quả token` (R2); **Round 2**: non-screen GUI bypass (disqualification), calling disallowed gateway path outside `/v1/chat/completions` & `/v1/models`, secret leak in `code.zip`/image. | Guard all 7 input dirs, separate `safe_output_only` mode, allow read-only input access in repair, tighten per-trial token cap & GUI critic budget, enforce screen-only GUI execution & Round 2 secret/parity checks. |
| **`B`** | **Benchmark / Task Spec Ambiguity** | `instruction.md`, policy PDFs, hidden verifiers | Unclear edge case in Vietnamese policy wording, undocumented skin route, or verifier normalization stricter than prompt (e.g., `d2.bang-cong-luong` cached values). | Document invariant in Stage 1 grounding & skill card; verify against example oracle/grader; audit pilot public tasks. |

### 5.2 Worked Multi-Label Causal Attribution on Real Failures (`kit/jobs/2026-12-25__10-20-17`)

Instead of assigning a misleading single label (`"Model failed"` or `"Timeout"`), Stage 4 reconstructs the **full causal chain** over `d1.tra-cuu-doanh-so.s0001__qWgvxi3` (`reward=0.0, p=0.0, f=0, g=1`):

```mermaid
flowchart LR
    C1["1. [T + C] v-swift ignores biz_http.md single-script rule & curls raw minified HTML; store_observation hints load_bookmark(1..120)"] --> C2
    C2["2. [C + T] load_bookmark has NO char cap -> single minified HTML line blows >64K/128K context in raw_history"] --> C3
    C3["3. [L + C] ContextOverflowError shrinks window 8->4, NEVER evicts newest turn -> infinite overflow loop for 518s until FINALIZE@510s"] --> C4
    C4["4. [O] Zero trace entries during 518s gap -> result.json looks like normal 30K-token run with exc=None"] --> C5
    C5["5. [V + G + C] Stage 6 repair fires 2x3 steps: _FORBIDDEN_REPAIR_RE false-blocks read-only ls /app/files/ (2/6 wasted); Attempt 2 resets messages & repeats Attempt 1 -> /app/output stays empty"]
```

- **Root-Cause Step vs. Error-Propagation Cascade**:
  - **Root-Cause Step (`step_id = 7`)**: `load_bookmark(obs_001, 1, 120)` (set up by precursor `step_id = 6` curling raw minified HTML) is the single decisive fault where uncapped context injection triggers the 517.74s `ContextOverflowError` death spiral. Isolating the earliest root-cause step — rather than misattributing failure to terminal symptoms (`step_id = 8, 15` `NO_OUTPUT_FILES`) — prevents wasted downstream patches and lets Stage 5 cluster trials by primary fault step.
  - **Cascade Steps (`step_id = 8..15`)**: Downstream error-propagation steps (`step_id = 8` initial Stage 6 fail after `FINALIZE@510s`; `step_id = 9..11` Repair Attempt 1; `step_id = 12..14` Repair Attempt 2; `step_id = 15` post-repair fail), within which `step_id = 9` and `step_id = 12` expose secondary Stage 6 repair faults (`_FORBIDDEN_REPAIR_RE` false block + cross-attempt state reset).
- **Primary Root Cause**: `C` (`memory.py:load_bookmark` missing char cap) + `L` (`agent.py:565` `ContextOverflowError` handler never truncating/evicting the oversized newest turn).
- **Contributing Causes**:
  - `T`: `store_observation` blindly advises `load_bookmark(1, 120)` even on 1-line minified HTML; no built-in HTML table summary helper on `run_shell_readonly`.
  - `O`: `ContextOverflowError` not logged to `trajectory.json` (517.74s dark gap).
  - `G` + `V` + `C`: Stage 6 `_FORBIDDEN_REPAIR_RE` false-blocks read-only `/app/files/` (`Steps #9, #12`), and `run_bounded_repair` wipes conversation state between Attempt 1 and Attempt 2 (repair amnesia).
- **Non-Causes Ruled Out by Multi-Level Evidence**:
  - **Not `E`** (`env_setup` succeeded in `11.6s`, `shop.local` returned HTTP 200 HTML cleanly).
  - **Not `M` (math/policy)** (agent never even reached policy compilation or calculation).
  - **Not `V` (E1/E3 gate violation)** (`g=1` — both organizer gates passed!).

### 5.3 Structured Stage 4 Diagnostic Output Schema (Handoff Contract to Stage 5)

Every diagnosed trial (from example runs or public pilot runs) should emit a structured diagnosis record that **Stage 5 (Regression Testing & Iterative Harness Improvement)** can consume directly:

```json
{
  "trial_id": "d1.tra-cuu-doanh-so.s0001__qWgvxi3",
  "task_family": "d1.tra-cuu-doanh-so",
  "topology": "BIZ_HTTP",
  "outcome_judgement": {
    "verifier_available": true,
    "reward": 0.0,
    "partial_score_p": 0.0,
    "full_pass_f": 0,
    "gates_ok_g": 1,
    "failed_checks": ["q1:ban_chay_nhat", "q2:dem_don", "q3:khach_vuot_nguong", "q4:doanh_so_thuan"],
    "failed_gates": []
  },
  "trajectory_judgement": {
    "reached_commit": false,
    "terminated_by": "FINALIZE_510S",
    "max_unlogged_gap_sec": 517.74,
    "total_tokens": 30929,
    "cache_hit_ratio": 0.0,
    "redundant_tool_calls": 1,
    "guard_blocks_true_positive": 0,
    "guard_blocks_false_positive": 2,
    "repair_amnesia_detected": true,
    "undesirable_success_flags": []
  },
  "evaluator_judgement": {
    "stage5_reached": false,
    "stage6_audit_trustworthy": true,
    "stage6_repair_healthy": false,
    "evaluator_defects_triggered": ["_FORBIDDEN_REPAIR_RE_FALSE_BLOCK_READONLY", "REPAIR_ATTEMPT_STATE_RESET"]
  },
  "attribution": {
    "rollout_pass_rate": "0/3",
    "variance_class": "DETERMINISTIC_BUG",
    "root_cause_step_id": 7,
    "cascade_step_ids": [8, 9, 10, 11, 12, 13, 14, 15],
    "primary_layers": ["C", "L"],
    "contributing_layers": ["T", "O", "G", "V"],
    "ruled_out_layers": ["E", "M"],
    "causal_summary": "Single-line minified HTML returned uncapped by load_bookmark caused unrecoverable ContextOverflowError loop (518s unlogged); Stage 6 repair failed due to false-positive /app/files/ read block and cross-attempt memory wipe.",
    "target_files": [
      "kit/vnpt_harness/control_plane/memory.py",
      "kit/vnpt_harness/agent.py",
      "kit/vnpt_harness/stages/post_audit.py"
    ],
    "stage5_regression_tests_required": [
      "test_load_bookmark_caps_single_minified_line",
      "test_context_overflow_truncates_oversized_latest_turn_and_logs_step",
      "test_repair_allows_readonly_input_inspection_and_preserves_attempt_context"
    ]
  }
}
```
