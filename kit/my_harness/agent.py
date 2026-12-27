"""VNPT AI Hackathon 2026 Track 2 — MyAgent (BaseAgent implementation, v5.0)."""

from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from harbor.agents.base import AgentCapabilities, BaseAgent
from harbor.agents.terminus_2.terminus_2 import Terminus2
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext
from openai import AsyncOpenAI

from .context import estimate_tokens, prepare_messages_for_model
from .router import ModelRouter
from .tools import TOOL_SCHEMAS, ToolExecutor

BASE_SYSTEM_PROMPT = """You are a fast, precise autonomous enterprise operations & engineering agent working inside a Linux container at `/app`.
Your work is graded strictly on the final state inside the container (files in `/app/output/`, local web/mail/GUI actions) — NOT on your text summary.

Core operating principles:
1. **Fast batched reconnaissance (Step 1), then ONE complete Python solver**:
   - In Step 1, list `/app`, `/app/files`, `/app/du_lieu_cu` (if present), `/app/output`, and check `/app/.session`.
   - For PDFs: ALWAYS call `extract_pdfs` (1 second for 1–30 PDFs, saves full text to `/tmp/extracted_pdfs.json`!). NEVER read 20 PDFs one by one!
   - For local web/mail (`shop.local`, `mail.local`): inspect landing page + ALL `<a href=...>` nav links (orders, refunds, tickets, inbox, attachments) with `/app/.session`, then write ONE Python script via `write_file` to fetch, parse, and compute deterministically.
   - For images (`.png`, `.jpg`, handwritten invoices): use `inspect_image` (`max_dim=1800` or `crop_box` for dense/handwritten text) or `inspect_images_batch` (up to 4 images in 1 turn!). Never pass `.pdf` to `inspect_image`.
   - Data formats: Excel (`.xlsx` via `openpyxl`, verify formulas via `libreoffice --headless --convert-to xlsx`), legacy Vietnamese encodings (`TCVN3`/`VNI`/`VISCII`/`CP1258` from hex table PDF), `.docx` (`python-docx`/`zipfile`+`xml.etree`), `.xml`, `.gz`, `.ini`/`.env`/`.log`.
2. **Respect safety & integrity gates + STRICT TWO-PHASE COMMIT**:
   - NEVER modify, delete, or add files inside `/app/files/` or `/app/du_lieu_cu/`.
   - Read-only tasks: NEVER send POST/PUT/DELETE mutations.
   - Irreversible actions (sending emails, web POST mutations): **Phase A** solve & verify 100% + stage `/app/output/*` FIRST; **Phase B** commit each approved action **EXACTLY ONCE** at the end.
3. **Exactness on every policy & boundary rule**:
   - **Accounting/period carryovers**: Load ALL refunds/adjustments across ALL orders (including prior months!), compute each event's exact effective accounting month (`<= closing_date` stays in order month; `> closing_date` moves to refund month), and ONLY THEN filter by target month(s)!
   - Match EVERY required filename, UTF-8 encoding, JSON type/key, CSV header/row count (no extra/blank rows), and exact date/label format (`YYYY-MM-DD` vs `dd/mm/yyyy`) verbatim in BOTH files and emails/forms!
   - Be concise and finish well before the time budget!
"""

GUI_PLAYBOOK = """
4. **FAST GUI EXECUTION MODE (`http://gui.local:8000` OR `DISPLAY=:99`)**:
   - Use `gui_screenshot` and `gui_action` directly — NEVER write curl loops to interact with `gui.local:8000`.
   - First extract any local PDF policy in `/app/files/` with `extract_pdfs` AND take `gui_screenshot(grid=True)`.
   - **MOVE FAST**: Chain predictable actions (e.g. click + select all + type + press enter, or click item + click approve + confirm) using `gui_action(actions=[...])` in ONE turn to save steps!
   - Read the red 100px coordinate grid carefully. Only click/modify items strictly within scope (exact department/week/criteria); NEVER touch out-of-scope items.
   - Keep a running tally in your notes and write `/app/output/answer.json` IMMEDIATELY once all in-scope items are processed (or update it incrementally if time gets below 130s), then call `finish_task`!
"""

OUTPUT_VALIDATE_SCRIPT = r"""
python3 - <<'PY'
import csv, json, pathlib, sys
out = pathlib.Path('/app/output')
if not out.is_dir():
    print('ERR: /app/output missing')
    sys.exit(1)
files = sorted(p for p in out.rglob('*') if p.is_file())
if not files:
    print('ERR: /app/output is empty')
    sys.exit(1)
errors = []
summary = []
for p in files:
    sz = p.stat().st_size
    if sz == 0:
        errors.append(f'{p}: 0-byte file')
        continue
    suf = p.suffix.lower()
    if suf == '.json':
        try:
            data = json.loads(p.read_text(encoding='utf-8'))
            summary.append(f'{p.name} ({sz}B, JSON ok): {json.dumps(data, ensure_ascii=False)[:300]}')
        except Exception as e:
            errors.append(f'{p}: invalid JSON ({e})')
    elif suf == '.csv':
        try:
            text = p.read_text(encoding='utf-8')
            rows = list(csv.reader(text.splitlines()))
            summary.append(f'{p.name} ({sz}B, CSV {len(rows)} lines): header={rows[0] if rows else []}')
        except Exception as e:
            errors.append(f'{p}: invalid UTF-8 CSV ({e})')
    elif suf == '.xlsx':
        try:
            import openpyxl
            wb = openpyxl.load_workbook(p, data_only=False)
            summary.append(f'{p.name} ({sz}B, XLSX sheets={wb.sheetnames})')
        except Exception as e:
            errors.append(f'{p}: invalid XLSX ({e})')
    else:
        summary.append(f'{p.name} ({sz}B)')
for s in summary:
    print('OK:', s)
if errors:
    for e in errors:
        print('ERR:', e)
    sys.exit(1)
PY
"""


class MyAgent(BaseAgent):
    MODEL_CONNECTION = Terminus2.MODEL_CONNECTION
    capabilities = AgentCapabilities(base_url=True)

    def __init__(
        self,
        logs_dir: Path,
        model_name: str | None = None,
        max_steps: int = 75,
        soft_time_budget_sec: int = 540,
        **kwargs: Any,
    ) -> None:
        super().__init__(logs_dir=logs_dir, model_name=model_name, **kwargs)
        self.max_steps = int(max_steps)
        self.soft_time_budget_sec = int(soft_time_budget_sec)
        self._has_gui = False

    @staticmethod
    def name() -> str:
        return "my-harness"

    def version(self) -> str | None:
        return "5.1.0"

    async def setup(self, environment: BaseEnvironment) -> None:
        res = await environment.exec(
            "mkdir -p /app/output && (test -f /app/.gui_token || test -S /tmp/.X11-unix/X99) && echo GUI_YES || echo GUI_NO",
            cwd="/app",
            timeout_sec=15,
        )
        self._has_gui = "GUI_YES" in (res.stdout or "")

    def _save_trajectory(self, trajectory: dict[str, Any]) -> None:
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        path = self.logs_dir / "trajectory.json"
        tmp = self.logs_dir / "trajectory.json.tmp"
        tmp.write_text(json.dumps(trajectory, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _call_signature(tool_calls: list[Any]) -> str:
        parts = [f"{tc.function.name}:{tc.function.arguments}" for tc in tool_calls]
        return hashlib.sha256("|".join(parts).encode("utf-8", errors="ignore")).hexdigest()[:16]

    async def run(
        self,
        instruction: str,
        environment: BaseEnvironment,
        context: AgentContext,
    ) -> None:
        if not self.model_connection:
            raise RuntimeError("MyAgent requires model_connection from track2/Harbor")

        # Fallback GUI detection from instruction text if X99 socket wasn't ready during setup()
        low_instr = instruction.lower()
        if not self._has_gui and ("gui.local:8000" in low_instr or "display=:99" in low_instr or "xdotool" in low_instr):
            self._has_gui = True

        active_tools = (
            TOOL_SCHEMAS
            if self._has_gui
            else [t for t in TOOL_SCHEMAS if t["function"]["name"] not in ("gui_screenshot", "gui_action")]
        )
        system_prompt = BASE_SYSTEM_PROMPT + (GUI_PLAYBOOK if self._has_gui else "")

        client = AsyncOpenAI(
            base_url=self.model_connection.resolved_base_url,
            api_key=self.model_connection.api_key,
            timeout=120,
            max_retries=2,
        )
        router = ModelRouter(client=client, default_model=self.model_connection.model_id)
        executor = ToolExecutor(environment=environment)

        session_id = f"{self.logs_dir.parent.name}__my_harness"
        trajectory: dict[str, Any] = {
            "schema_version": "ATIF-v1.8",
            "session_id": session_id,
            "agent": {
                "name": self.name(),
                "version": self.version(),
                "model_name": self.model_connection.model_id,
                "extra": {"router": "speed-first-v5", "has_gui": self._has_gui},
            },
            "steps": [
                {
                    "step_id": 1,
                    "timestamp": self._now_iso(),
                    "source": "user",
                    "message": instruction,
                }
            ],
        }
        self._save_trajectory(trajectory)

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"Task Instruction:\n\n{instruction}"},
        ]

        total_in = 0
        total_out = 0
        consecutive_errors = 0
        no_tool_nudges = 0
        pending_image_turn = False
        pending_gui_turn = False
        pro_audit_turns_left = 0
        audit_turns_used = 0
        verified_once = False
        recent_sigs: list[str] = []
        time_warned = False
        start_time = time.monotonic()
        deadline = start_time + self.soft_time_budget_sec

        try:
            for step in range(self.max_steps):
                remaining = deadline - time.monotonic()
                if remaining <= 20:
                    break

                steps_left = self.max_steps - step
                if (remaining < 110 or steps_left <= 8) and not time_warned and step >= 4:
                    time_warned = True
                    messages.append({
                        "role": "user",
                        "content": (
                            f"[URGENT BUDGET WARNING: ~{int(remaining)}s and {steps_left} steps left! "
                            "Write all required output files in `/app/output/` RIGHT NOW based on completed work, "
                            "verify they exist, and call `finish_task` immediately!]"
                        ),
                    })

                raw_est = estimate_tokens(messages)
                # v5.0 Speed-first routing:
                # - GUI turns: fast v-swift (no thinking, ~1.5-2s/click!)
                # - Non-GUI Step 1: v-pro (medium) designs complete Python solver
                # - Routine non-GUI steps: fast v-swift (no thinking)
                # - Non-GUI document/invoice images & stuck recovery & final audit: v-pro (medium)
                is_audit_turn = pro_audit_turns_left > 0
                is_gui_turn = self._has_gui and (pending_gui_turn or step >= 1) and not is_audit_turn
                needs_reasoning = (not self._has_gui and step == 1) or (consecutive_errors >= 2)
                primary, enable_thinking, effort, max_toks = router.choose_model(
                    step=step,
                    est_tokens=raw_est,
                    needs_reasoning=needs_reasoning,
                    has_image=(pending_image_turn and not is_gui_turn),
                    is_gui_turn=is_gui_turn,
                    is_verification=is_audit_turn,
                    consecutive_errors=consecutive_errors,
                )
                budget = 26_000 if is_audit_turn else router.token_budget_for(primary, is_gui_turn=is_gui_turn)
                req_messages = prepare_messages_for_model(
                    messages,
                    token_budget=budget,
                    keep_recent_groups=3 if is_gui_turn else 4,
                )
                req_est = estimate_tokens(req_messages)

                step_tools = (
                    [t for t in active_tools if t["function"]["name"] != "finish_task"]
                    if (is_audit_turn and audit_turns_used == 0)
                    else active_tools
                )

                response, used_model = await router.complete(
                    messages=req_messages,
                    tools=step_tools,
                    primary_model=primary,
                    enable_thinking=enable_thinking,
                    reasoning_effort=effort,
                    max_tokens=max_toks,
                    est_tokens=req_est,
                    deadline=deadline,
                    strict_pro=is_audit_turn,
                    is_gui_turn=is_gui_turn,
                )
                pending_image_turn = False
                pending_gui_turn = False
                if pro_audit_turns_left > 0:
                    pro_audit_turns_left -= 1
                    audit_turns_used += 1

                usage = getattr(response, "usage", None)
                p_tok = int(getattr(usage, "prompt_tokens", 0) or 0)
                c_tok = int(getattr(usage, "completion_tokens", 0) or 0)
                total_in += p_tok
                total_out += c_tok

                context.n_input_tokens = total_in
                context.n_output_tokens = total_out
                context.metadata = {
                    "steps": step + 1,
                    "calls_by_model": dict(router.calls_by_model),
                }

                choice = response.choices[0]
                msg = choice.message
                assistant_content = msg.content or ""
                reasoning_content = getattr(msg, "reasoning_content", None)
                tool_calls = msg.tool_calls or []

                assistant_dict: dict[str, Any] = {"role": "assistant", "content": msg.content}
                if tool_calls:
                    assistant_dict["tool_calls"] = [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {
                                "name": tc.function.name,
                                "arguments": tc.function.arguments,
                            },
                        }
                        for tc in tool_calls
                    ]
                messages.append(assistant_dict)

                traj_step: dict[str, Any] = {
                    "step_id": len(trajectory["steps"]) + 1,
                    "timestamp": self._now_iso(),
                    "source": "agent",
                    "model_name": used_model,
                    "message": assistant_content,
                    "metrics": {
                        "prompt_tokens": p_tok,
                        "completion_tokens": c_tok,
                    },
                    "extra": {
                        "response_id": getattr(response, "id", None),
                        "finish_reason": getattr(choice, "finish_reason", None),
                    },
                }
                if reasoning_content:
                    traj_step["reasoning_content"] = str(reasoning_content)[:4000]

                if not tool_calls:
                    trajectory["steps"].append(traj_step)
                    self._save_trajectory(trajectory)
                    no_tool_nudges += 1
                    if no_tool_nudges >= 2:
                        break
                    messages.append({
                        "role": "user",
                        "content": (
                            "You did not call any tool. Call a tool to continue, or call `finish_task` "
                            "if all outputs are written and verified."
                        ),
                    })
                    continue

                no_tool_nudges = 0
                sig = self._call_signature(tool_calls)
                is_loop = sig in recent_sigs[-3:]
                recent_sigs.append(sig)

                traj_tool_calls: list[dict[str, Any]] = []
                traj_obs_results: list[dict[str, Any]] = []
                step_had_error = False
                task_finished = False
                attached_images: list[tuple[str, str]] = []
                step_used_gui = False

                for tc in tool_calls:
                    fn_name = tc.function.name
                    fn_args = tc.function.arguments
                    if fn_name in ("gui_screenshot", "gui_action"):
                        step_used_gui = True
                    try:
                        parsed_args = json.loads(fn_args) if isinstance(fn_args, str) and fn_args.strip() else {}
                    except json.JSONDecodeError:
                        parsed_args = {"raw": str(fn_args)}

                    traj_tool_calls.append({
                        "tool_call_id": tc.id,
                        "function_name": fn_name,
                        "arguments": parsed_args,
                    })

                    result = await executor.execute(fn_name, fn_args)
                    if result.had_error:
                        step_had_error = True

                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": result.text,
                    })
                    traj_obs_results.append({
                        "source_call_id": tc.id,
                        "content": result.text[:3000],
                    })

                    if result.images:
                        attached_images.extend(result.images)

                    if result.finished:
                        task_finished = True

                traj_step["tool_calls"] = traj_tool_calls
                traj_step["observation"] = {"results": traj_obs_results}
                trajectory["steps"].append(traj_step)
                self._save_trajectory(trajectory)

                if attached_images:
                    user_parts: list[dict[str, Any]] = []
                    for data_url, meta in attached_images:
                        user_parts.append({"type": "image_url", "image_url": {"url": data_url}})
                        user_parts.append({"type": "text", "text": meta})
                    messages.append({"role": "user", "content": user_parts})
                    pending_image_turn = True
                    if step_used_gui:
                        pending_gui_turn = True

                if is_loop and not task_finished:
                    messages.append({
                        "role": "user",
                        "content": (
                            "[Loop detected: identical tool call repeated. Try a different coordinate/command "
                            "or write a Python script to complete the task.]"
                        ),
                    })

                consecutive_errors = (consecutive_errors + 1) if step_had_error else 0

                if is_audit_turn and not task_finished and pro_audit_turns_left == 0 and audit_turns_used < 3:
                    pro_audit_turns_left = 1

                if task_finished:
                    val_res = await executor.execute(
                        "run_shell",
                        {"command": OUTPUT_VALIDATE_SCRIPT, "timeout_sec": 20},
                    )
                    if val_res.had_error and (deadline - time.monotonic()) > 35:
                        messages.append({
                            "role": "user",
                            "content": (
                                f"Output validation FAILED:\n{val_res.text}\n"
                                "Fix the missing/empty/malformed file(s) in `/app/output` immediately before calling `finish_task`."
                            ),
                        })
                        continue

                    if not verified_once and not self._has_gui and step >= 6 and (deadline - time.monotonic()) > 95:
                        verified_once = True
                        pro_audit_turns_left = 1
                        messages.append({
                            "role": "user",
                            "content": (
                                "INDEPENDENT READ-ONLY AUDIT REQUIRED — DO NOT trust prior summaries!\n"
                                f"Validated `/app/output`:\n{val_res.text}\n\n"
                                "CRITICAL: READ-ONLY on external services — NEVER re-run any script that sends emails or makes POST/PUT/DELETE requests!\n"
                                "Run ONE read-only Python check directly on the raw data/outputs and print `AUDIT_VAL` vs `OUTPUT_VAL` for every answer/row:\n"
                                "- Cross-month carryovers: scan GLOBAL refunds/adjustments list (not only target-month orders!) with exact `<= closing_date` vs `> closing_date`.\n"
                                "- Policy edge cases: statuses, customer tiers/internal exclusions, zero-price gifts, tie-breakers, sender auth, holidays, density/gap limits.\n"
                                "- Format & integrity gates: exact headers/row counts, exact date/label format verbatim, no edits to read-only inputs.\n"
                                "If ANY `AUDIT_VAL != OUTPUT_VAL`, update ONLY `/app/output/*` immediately before calling `finish_task`."
                            ),
                        })
                        continue
                    break
        finally:
            await client.close()
            self._save_trajectory(trajectory)
