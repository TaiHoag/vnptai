# VNPT Track 2 harness v7.4

A Harbor `BaseAgent` (`vnpt_harness.agent:VNPTTrack2Agent`) that solves each task in four stages.

| Stage | What happens | Model use |
|---|---|---|
| 1. Probe | Inventory and hash inputs, extract documents, pre-fetch web lists, detail pages, mail and attachments into one digest | none |
| 2. Solve | One model writes `/tmp/work/solver.py` and stages files; GUI tasks read and commit items one by one | V-Pro (V-Flash for bulk OCR) |
| 3. Gate and commit | Deterministic checks, then a model review if time allows; each change is sent exactly once | V-Pro |
| 4. Finish | Save files, audit them, and record what was actually changed (`completion`) | V-Pro only to repair |

## Rules the code relies on

- **Quota** (`control_plane/rate_limiter.py`): one limiter for all models counts requests, tokens and open calls. The `team` profile (18 requests, 180K tokens per minute, shared across trials) is used when running from the kit folder. Anywhere else the `private` profile applies (27 requests, 270K tokens per minute, 4 open calls per task). Override with `VNPT_RATE_PROFILE`.
- **Gateway errors** are retried until 15 seconds before the deadline. Only the `team` profile may raise afterwards, and only when nothing would be lost, because the public round re-runs such trials.
- **GUI commits** count only after a check of the screen. Plain confirmation dialogs are completed automatically; missing reasons are handed back to the model.
- **`completion`** values: `change_recorded`, `change_recorded_output_incomplete`, `no_change_declared`, `no_change_made`, `output_only`, `incomplete`.

## Commands (WSL, from `kit/`)

```bash
bash scripts/run_pipeline.sh            # tests, doctor, 6 examples, 14 stratified tasks, reports
bash scripts/run_pipeline.sh examples   # stop after the graded examples
.venv/bin/python scripts/eval_report.py jobs/<job>
```
