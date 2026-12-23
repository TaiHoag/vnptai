"""VNPTTrack2Agent (v2): Control-Plane + Intercepted Execution Harbor BaseAgent."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

import openai
from harbor.agents.base import AgentCapabilities, BaseAgent
from harbor.agents.terminus_2.terminus_2 import Terminus2
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext

from . import __version__
from .control_plane.container_io import exec_safe, upload_text
from .control_plane.dispatcher import (
    ContextOverflowError,
    ModelDispatcher,
    ServiceUnavailableError,
)
from .control_plane.governor import BudgetAndTimeGovernor
from .control_plane.memory import MemoryAndLivelockPlane
from .control_plane.trajectory import TrajectoryLogger
from .stages.gate import PreCommitGate
from .stages.gui_engine import GUIEngine
from .stages.post_audit import run_bounded_repair, run_post_audit
from .stages.prober import EnvManifest, run_prober

_INFRA_PASSTHROUGH = (
    ServiceUnavailableError,
    openai.InternalServerError,
    openai.APIConnectionError,
    openai.RateLimitError,
)

# Blocks mutating original input files or overwriting auth files (/app/.session, /app/.gui_token) in ALL modes.
_INPUT_WRITE_RE = re.compile(
    r"(>\s*['\"]?/app/(?:files|du_lieu_cu|\.session|\.gui_token)|"
    r"tee\s+[^|;]*/app/(?:files|du_lieu_cu|\.session|\.gui_token)|"
    r"\b(?:rm|sed\s+-i|touch|chmod|truncate)\b[^|;&\n]*/app/(?:files|du_lieu_cu|\.session|\.gui_token)|"
    r"(?:-c|--cookie-jar)\s+['\"]?/app/\.session|"
    r"\b(?:cp|mv)\b[^|;&\n]+\s+['\"]?/app/(?:files|du_lieu_cu|\.session|\.gui_token)(?:/|['\"\s]|$)|"
    r"open\(\s*['\"]/app/(?:files|du_lieu_cu|\.session|\.gui_token)[^'\"]*['\"]\s*,\s*['\"][^'\"]*[wa+x])",
    flags=re.I,
)

# Blocks output/external mutations while in read-only extraction/planning phase.
_READONLY_BLOCK_RE = re.compile(
    r"(curl\b[^|;&\n]*(-X\s*(POST|PUT|DELETE|PATCH)|--data|-d\s|-F\s|--upload-file)|"
    r"/mail/send|"
    r"method\s*=\s*['\"](POST|PUT|DELETE|PATCH)['\"]|"
    r"gui_driver\.py\s+act)",
    flags=re.I,
)

_OUTPUT_WRITE_RE = re.compile(
    r"(>\s*['\"]?/app/output|tee\s+[^|;]*/app/output|"
    r"\b(?:cp|mv)\b[^|;&\n]+\s+['\"]?/app/output(?:/|['\"\s]|$)|"
    r"open\(\s*['\"]/app/output[^'\"]*['\"]\s*,\s*['\"][^'\"]*[wa+x]|"
    r"save\(\s*['\"]/app/output)",
    flags=re.I,
)


def _base_tools(is_gui: bool, commit_unlocked: bool) -> list[dict[str, Any]]:
    tools: list[dict[str, Any]] = [
        {
            "type": "function",
            "function": {
                "name": "run_shell_readonly" if not commit_unlocked else "run_shell_commit",
                "description": (
                    "Run a bash/python command in the task container. "
                    + (
                        "READ-ONLY PHASE: Write scratch scripts/data under /tmp/work/ ONLY. "
                        "Do NOT modify /app/files/, /app/du_lieu_cu/, /app/output/, or send POST/PUT/DELETE/mail requests yet."
                        if not commit_unlocked
                        else "COMMIT PHASE (approved by Stage 5): Write final outputs under /app/output/ and execute approved mutations. "
                        "NEVER modify /app/files/ or /app/du_lieu_cu/."
                    )
                ),
                "parameters": {
                    "type": "object",
                    "properties": {"command": {"type": "string"}},
                    "required": ["command"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "inspect_image",
                "description": (
                    "Inspect an image file in the container (optionally crop-zoomed to box='x1,y1,x2,y2' at 1:1 resolution) "
                    "using the vision model. Set use_pro=true for hard handwriting, stamps, signatures, or arithmetic verification."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "question": {"type": "string"},
                        "box": {"type": "string", "description": "Optional crop box 'x1,y1,x2,y2'"},
                        "use_pro": {"type": "boolean"},
                    },
                    "required": ["path", "question"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "load_bookmark",
                "description": "Read verbatim lines from a truncated observation bookmark stored in /tmp/work/bookmarks/.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "bookmark_id": {"type": "string"},
                        "start_line": {"type": "integer"},
                        "end_line": {"type": "integer"},
                    },
                    "required": ["bookmark_id"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "update_state",
                "description": (
                    "Apply structured delta updates to /tmp/work/state.json. "
                    "Record confirmed_rules, ruled_out hypotheses, extracted_files paths, and items_status."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "confirmed_rules": {"type": "array", "items": {"type": "string"}},
                        "ruled_out": {"type": "array", "items": {"type": "string"}},
                        "extracted_files": {"type": "object"},
                        "items_status": {"type": "object"},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "compile_and_test_policy",
                "description": (
                    "Save and execute Python solver/verification code. Every call is versioned under /tmp/work/solvers/. "
                    "Set is_final_solver=false (or script_name='debug_check.py') for small diagnostic snippets so you "
                    "don't overwrite the authoritative /tmp/work/policy_solver.py audited by Stage 5!"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "python_code": {"type": "string"},
                        "script_name": {"type": "string", "description": "Optional filename, default 'policy_solver.py'"},
                        "is_final_solver": {"type": "boolean", "description": "Set false for quick debug/print checks"},
                    },
                    "required": ["python_code"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "submit_action_plan",
                "description": (
                    "Submit your staged action_plan.json to the independent Stage 5 Pre-Commit Gate "
                    "(fresh-context v-pro critic + early SHA-256 + symbolic guards). "
                    "On APPROVE, commit phase unlocks so you can write /app/output/* and execute approved mutations."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "outputs": {
                            "type": "array",
                            "description": "Planned deliverable files under /app/output/ with summary of values/schema.",
                            "items": {"type": "object"},
                        },
                        "external_mutations": {
                            "type": "array",
                            "description": "Planned HTTP POST/PUT/DELETE or email sends. Must be [] for read-only tasks.",
                            "items": {"type": "object"},
                        },
                        "verification_summary": {"type": "string"},
                        "solver_path": {"type": "string", "description": "Optional path to authoritative solver script (default /tmp/work/policy_solver.py)"},
                    },
                    "required": ["outputs", "external_mutations", "verification_summary"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "finish_task",
                "description": "Finish execution and run Stage 6 deterministic Post-Audit (schema, LibreOffice recalc, SHA-256 intact).",
                "parameters": {
                    "type": "object",
                    "properties": {"summary": {"type": "string"}},
                    "required": ["summary"],
                },
            },
        },
    ]

    if is_gui:
        tools.extend(
            [
                {
                    "type": "function",
                    "function": {
                        "name": "gui_observe",
                        "description": "Capture current screenshot (100px ruler grid + OCR boxes), pixel diff, and screen_hash.",
                        "parameters": {"type": "object", "properties": {}},
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "gui_crop_zoom",
                        "description": "Crop the latest GUI screenshot at 1:1 resolution (box='x1,y1,x2,y2') and read details with vision.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "box": {"type": "string"},
                                "question": {"type": "string"},
                                "use_pro": {"type": "boolean"},
                            },
                            "required": ["box", "question"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "gui_act_reversible",
                        "description": (
                            "Execute reversible GUI navigation/filtering ops (chunked ops list allowed, e.g. click search -> type -> enter). "
                            "Provide target_description to run decoupled current-frame grounding for a click lacking x/y."
                        ),
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "ops": {"type": "array", "items": {"type": "object"}},
                                "intent_text": {"type": "string"},
                                "target_description": {"type": "string"},
                            },
                            "required": ["ops"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "gui_act_commit",
                        "description": (
                            "Execute an IRREVERSIBLE GUI commit click (Duyệt, Từ chối, Xác nhận, Lưu, Gửi, Xóa, Approve, Reject, Submit, Save). "
                            "ALWAYS intercepted inline by Stage 5 Pre-Commit Gate before clicking."
                        ),
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "item_id": {"type": "string"},
                                "target_description": {"type": "string"},
                                "scope_attributes": {"type": "object"},
                                "evidence_summary": {"type": "string"},
                                "reason_code": {"type": "string"},
                                "crop_box": {"type": "string"},
                                "extra_ops_after_click": {"type": "array", "items": {"type": "object"}},
                            },
                            "required": [
                                "item_id",
                                "target_description",
                                "scope_attributes",
                                "evidence_summary",
                            ],
                        },
                    },
                },
            ]
        )
    return tools


def _build_system_prompt(skills: list[tuple[str, str]], manifest: EnvManifest) -> str:
    skill_block = "\n\n".join(f"---\n{content}" for _, content in skills) if skills else ""
    return (
        "You are an autonomous enterprise builder agent running inside a Docker container for VNPT AI Hackathon 2026 Track 2.\n"
        "Strict rules:\n"
        "1. NEVER modify, overwrite, or delete any file in /app/files/ or /app/du_lieu_cu/.\n"
        "2. Work in stages: (a) extract all inputs to /tmp/work/extracted/ using read-only commands & inspect_image, "
        "(b) record confirmed policy rules via update_state and compile/verify logic in Python via compile_and_test_policy, "
        "(c) submit your action_plan via submit_action_plan for Stage 5 Pre-Commit Gate review, "
        "(d) once approved, execute approved writes / save deliverables under /app/output/, "
        "(e) call finish_task to trigger Stage 6 deterministic post-audit.\n"
        "3. Never compute arithmetic, dates, legacy Vietnamese encodings, or constraint schedules in prose — always execute Python.\n"
        "4. On GUI tasks, NEVER guess coordinates or click irreversible buttons with gui_act_reversible; use gui_act_commit.\n"
        "5. Be concise and token-efficient. If a tool returns a bookmark pointer, read only the lines you need.\n"
        f"\nDetected topology: {manifest.topology}\n"
        + (f"\nLoaded modular skills ({len(skills)} <= 2):\n{skill_block}" if skill_block else "")
    )


def _format_manifest_block(instruction: str, manifest: EnvManifest) -> str:
    compact = {
        "topology": manifest.topology,
        "hosts": manifest.hosts,
        "has_session_cookie": manifest.has_session_cookie,
        "input_files": manifest.input_files[:40],
        "input_hash_count": manifest.input_hash_count,
        "existing_outputs": manifest.existing_outputs,
        "capabilities": manifest.capabilities,
    }
    block = (
        f"### TASK INSTRUCTION\n{instruction.strip()}\n\n"
        f"### STAGE 1 ENVIRONMENT MANIFEST\n```json\n{json.dumps(compact, ensure_ascii=False, indent=2)}\n```\n\n"
    )
    if manifest.policy_docs:
        doc_chunks: list[str] = []
        used = 0
        for doc in manifest.policy_docs:
            preview = str(doc.get("preview", ""))
            rem = max(0, 12_000 - used)
            snippet = preview[:rem]
            used += len(snippet)
            note = (
                f" (truncated; full text saved at {doc.get('saved_path')})"
                if doc.get("truncated") or len(snippet) < int(doc.get("total_chars", 0))
                else f" (full text, {doc.get('total_chars')} chars)"
            )
            doc_chunks.append(f"#### {doc.get('path')}{note}\n```\n{snippet}\n```")
            if used >= 12_000:
                break
        block += "### VERBATIM EXTRACTED POLICY / TEXT DOCS\n" + "\n\n".join(doc_chunks) + "\n\n"
    if manifest.xlsx_docs:
        xl_chunks: list[str] = []
        used_xl = 0
        for doc in manifest.xlsx_docs:
            preview = str(doc.get("preview", ""))
            rem = max(0, 4_000 - used_xl)
            snippet = preview[:rem]
            used_xl += len(snippet)
            note = (
                f" (sheets={doc.get('sheets')}; full JSON saved at {doc.get('saved_path')})"
            )
            xl_chunks.append(f"#### {doc.get('path')}{note}\n```json\n{snippet}\n```")
            if used_xl >= 4_000:
                break
        block += "### PRE-EXTRACTED EXCEL WORKBOOKS (STDLIB JSON)\n" + "\n\n".join(xl_chunks) + "\n\n"
    block += "Start by reading/extracting any remaining inputs (web/mail, images) into /tmp/work/extracted/."
    return block


class VNPTTrack2Agent(BaseAgent):
    """Refined v2 Harness: Control-Plane + Intercepted 6-Stage Execution."""

    MODEL_CONNECTION = Terminus2.MODEL_CONNECTION
    capabilities = AgentCapabilities(base_url=True, atif=True)

    @staticmethod
    def name() -> str:
        return "vnpt-track2-harness"

    def version(self) -> str:
        return __version__

    async def setup(self, environment: BaseEnvironment) -> None:
        await environment.exec(
            "mkdir -p /tmp/work/extracted /tmp/work/bookmarks /tmp/work/gui /tmp/work/recalc /tmp/work/solvers /app/output",
            timeout_sec=30,
        )

    def _select_loop_tier(
        self,
        *,
        consecutive_errors: int,
        livelock_alert: str | None,
        approx_prompt_chars: int,
    ) -> tuple[str, bool, str | None]:
        """Cross-cutting structural model routing (not a linear pipeline node)."""
        if livelock_alert or consecutive_errors >= 2:
            return "v-pro", False, "low"
        if approx_prompt_chars >= 110_000:
            # Exploit v-flash 128K context window when payload is large.
            return "v-flash", False, None
        return "v-swift", consecutive_errors >= 1, None

    async def _run_inspect_image(
        self,
        *,
        env: BaseEnvironment,
        dispatcher: ModelDispatcher,
        path: str,
        question: str,
        box: str = "",
        use_pro: bool = False,
    ) -> tuple[str, str]:
        import shlex

        cmd = f"python3 /tmp/work/extract_helpers.py image {shlex.quote(path)}"
        if box:
            cmd += f" --box {shlex.quote(box)}"
        res = await env.exec(cmd, timeout_sec=25)
        raw = (res.stdout or "").strip()
        try:
            payload = json.loads(raw.splitlines()[-1])
        except Exception:
            return f"ERROR reading image {path}: {raw[:300]} {(res.stderr or '')[:200]}", ""
        if "error" in payload:
            return f"ERROR: {payload['error']}", ""
        b64 = payload.get("b64", "")
        mime = payload.get("mime", "image/png")
        tier = "v-pro" if use_pro else "v-swift"
        # Clean, single-image call — keeps base64 out of main conversation history!
        vis_res = await dispatcher.complete(
            tier=tier,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Extract exact visual information requested. Be precise with digits, "
                        "dates, Vietnamese text, stamps, signatures, and tables. Do not guess illegible values."
                    ),
                },
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                        {
                            "type": "text",
                            "text": (
                                f"Image: {path} (orig={payload.get('orig_width')}x{payload.get('orig_height')}, "
                                f"cropped={payload.get('cropped')}, box={payload.get('box')}).\n"
                                f"Question: {question}"
                            ),
                        },
                    ],
                },
            ],
            reasoning_effort="medium" if tier == "v-pro" else None,
            max_tokens=8192 if tier == "v-pro" else 2048,
        )
        return (
            f"[Image inspected via {vis_res.model}, box={payload.get('box')}, resp={vis_res.response_id}]\n{vis_res.content}",
            vis_res.response_id,
        )

    async def run(
        self,
        instruction: str,
        environment: BaseEnvironment,
        context: AgentContext,
    ) -> None:
        conn = self.model_connection
        base_url = conn.resolved_base_url or os.environ.get("VNPTAI_BASE_URL", "")
        api_key = conn.api_key or os.environ.get("VNPTAI_API_KEY", "")
        default_model = conn.model_id

        governor = BudgetAndTimeGovernor(timeout_sec=600.0)
        dispatcher = ModelDispatcher(
            base_url=base_url,
            api_key=api_key,
            default_model_id=default_model,
            governor=governor,
            context=context,
        )
        memory = MemoryAndLivelockPlane(window_turns=8)
        gate = PreCommitGate(dispatcher)
        gui_engine = GUIEngine(
            dispatcher=dispatcher,
            governor=governor,
            memory=memory,
            gate=gate,
        )
        trajectory = TrajectoryLogger(
            logs_dir=self.logs_dir,
            agent_name=self.name(),
            agent_version=self.version(),
            default_model=default_model,
            session_id=self.session_id,
            api_key=api_key,
        )

        # Record Step 1 immediately so trajectory.json exists even on early failures.
        trajectory.add_message_step(source="user", message=instruction)

        commit_unlocked = False
        finished_by_agent = False
        pending_notice: str | None = None
        prev_livelock_alert: str | None = None
        consecutive_errors = 0
        solver_seq = 0
        last_solver_len = 0
        last_solver_path = "/tmp/work/policy_solver.py"
        raw_history: list[dict[str, Any]] = []
        max_steps = 60

        try:
            # Stage 1: Zero-LLM Environment Prober (<2s) + <=2 modular skills
            manifest, skills = await run_prober(environment, instruction)
            await memory.sync_state_to_container(environment)
            system_prompt = _build_system_prompt(skills, manifest)
            pinned_task_block = _format_manifest_block(instruction, manifest)

            trajectory.tool_definitions = _base_tools(manifest.is_gui, commit_unlocked=False)
            trajectory.add_message_step(
                source="system",
                message=(
                    f"Stage 1 Probe complete: topology={manifest.topology}, "
                    f"inputs={manifest.input_hash_count}, skills={[s[0] for s in skills]}"
                ),
                extra={"stage": "probe", "topology": manifest.topology},
            )

            # Stages 2-5: Dual-loop with cross-cutting Control Plane & inline intercept hooks
            for _step_idx in range(max_steps):
                phase = governor.phase()
                if phase in ("FINALIZE", "EMERGENCY_FLUSH") or governor.token_budget_exceeded():
                    pending_notice = f"Governor entered {phase}; moving to Stage 6 Post-Audit."
                    break

                if phase == "CONVERGE" and not pending_notice:
                    pending_notice = (
                        f"TIME GOVERNOR (CONVERGE, {governor.remaining_sec():.0f}s left): "
                        "Stop exploratory reading now. Compile final rules, submit_action_plan, "
                        "write /app/output/*, and call finish_task."
                    )
                elif not commit_unlocked and _step_idx >= 30 and not pending_notice:
                    pending_notice = (
                        f"STEP GOVERNOR (step {_step_idx + 1}/{max_steps}): "
                        "Stop re-fetching raw inputs. Consolidate data in /tmp/work/extracted/, "
                        "run your final policy_solver.py, and call submit_action_plan NOW."
                    )

                tools = _base_tools(manifest.is_gui, commit_unlocked=commit_unlocked)
                messages = memory.build_messages(
                    system_prompt=system_prompt,
                    pinned_task_block=pinned_task_block,
                    raw_history=raw_history,
                    extra_notice=pending_notice,
                )
                pending_notice = None

                approx_chars = sum(len(json.dumps(m, ensure_ascii=False)) for m in messages)
                tier, enable_thinking, effort = self._select_loop_tier(
                    consecutive_errors=consecutive_errors,
                    livelock_alert=prev_livelock_alert,
                    approx_prompt_chars=approx_chars,
                )
                prev_livelock_alert = None
                # Escalate first turn after convergence/rejection carefully.
                try:
                    res = await dispatcher.complete(
                        tier=tier,
                        messages=messages,
                        tools=tools,
                        require_tool=(tier == "v-flash"),
                        enable_thinking=enable_thinking,
                        reasoning_effort=effort,
                        max_tokens=8192 if (enable_thinking or effort) else 2500,
                    )
                except ContextOverflowError:
                    new_w = memory.shrink_window()
                    pending_notice = f"Context overflow detected; active window shrunk to {new_w} turns."
                    consecutive_errors += 1
                    continue

                raw_history.append(res.raw_message_dict)

                if not res.tool_calls:
                    trajectory.add_agent_step(
                        message=res.content,
                        model_name=res.model,
                        response_id=res.response_id,
                        stage="commit" if commit_unlocked else "extract_plan",
                        reasoning_content=res.reasoning_content,
                        reasoning_effort=res.reasoning_effort,
                        prompt_tokens=res.prompt_tokens,
                        completion_tokens=res.completion_tokens,
                        cached_tokens=res.cached_tokens,
                    )
                    # Check if agent mistakenly stopped without writing outputs or calling finish_task.
                    if not commit_unlocked and governor.remaining_sec() > 90.0:
                        pending_notice = (
                            "You responded without calling a tool. Continue extracting, call submit_action_plan "
                            "for Stage 5 review, write /app/output/*, and call finish_task."
                        )
                        raw_history.append({"role": "user", "content": pending_notice})
                        continue
                    break

                observations_for_traj: list[tuple[str | None, str]] = []
                step_had_error = False
                livelock_hit: str | None = None

                for tc in res.tool_calls:
                    call_id = tc["id"]
                    fn_name = tc["name"]
                    args = tc["arguments"]
                    screen_hash: str | None = None
                    is_mutation = False

                    if tc.get("parse_error"):
                        obs = f"ERROR: {tc['parse_error']}"
                        step_had_error = True
                    elif fn_name in ("run_shell_readonly", "run_shell_commit"):
                        cmd = str(args.get("command", ""))
                        if _INPUT_WRITE_RE.search(cmd):
                            obs = "BLOCKED: Writing/deleting files in /app/files/ or /app/du_lieu_cu/ is strictly forbidden."
                            step_had_error = True
                        elif fn_name == "run_shell_readonly" and (
                            _READONLY_BLOCK_RE.search(cmd) or _OUTPUT_WRITE_RE.search(cmd)
                        ):
                            obs = (
                                "BLOCKED (READ-ONLY PHASE): External mutations and writes to /app/output/ "
                                "require Stage 5 Pre-Commit Gate approval via submit_action_plan first. "
                                "Use /tmp/work/ for scratch files."
                            )
                            step_had_error = True
                        else:
                            is_mutation = fn_name == "run_shell_commit"
                            er = await exec_safe(environment, cmd, timeout_sec=60)
                            raw_out = (
                                f"EXIT={er.return_code}\n"
                                f"STDOUT:\n{er.stdout or ''}\n"
                                f"STDERR:\n{er.stderr or ''}"
                            )
                            obs = await memory.store_observation(environment, raw_out, label=fn_name)
                            if er.return_code != 0:
                                step_had_error = True
                    elif fn_name == "inspect_image":
                        obs, _ = await self._run_inspect_image(
                            env=environment,
                            dispatcher=dispatcher,
                            path=str(args.get("path", "")),
                            question=str(args.get("question", "")),
                            box=str(args.get("box", "")),
                            use_pro=bool(args.get("use_pro", False)),
                        )
                    elif fn_name == "load_bookmark":
                        obs = await memory.load_bookmark(
                            environment,
                            bookmark_id=str(args.get("bookmark_id", "")),
                            start_line=int(args.get("start_line", 1)),
                            end_line=int(args.get("end_line", 120)),
                        )
                    elif fn_name == "update_state":
                        obs = memory.apply_delta(args)
                        await memory.sync_state_to_container(environment)
                        is_mutation = True
                    elif fn_name == "compile_and_test_policy":
                        code = str(args.get("python_code", ""))
                        if not code.strip():
                            obs = "ERROR: Missing required argument 'python_code'. Provide complete Python source."
                            step_had_error = True
                        elif _INPUT_WRITE_RE.search(code):
                            obs = "BLOCKED: policy_solver.py must not modify /app/files/ or /app/du_lieu_cu/."
                            step_had_error = True
                        else:
                            solver_seq += 1
                            raw_name = str(args.get("script_name") or "policy_solver.py")
                            safe_name = re.sub(r"[^A-Za-z0-9_.\-]", "_", Path(raw_name).name)
                            if not safe_name.endswith(".py"):
                                safe_name += ".py"
                            versioned_path = f"/tmp/work/solvers/v{solver_seq:02d}_{safe_name}"
                            await upload_text(environment, versioned_path, code)

                            is_final_flag = args.get("is_final_solver")
                            promote_to_main = (
                                safe_name == "policy_solver.py"
                                and (
                                    is_final_flag is True
                                    or (is_final_flag is not False and (last_solver_len == 0 or len(code) >= int(0.6 * last_solver_len)))
                                )
                            )
                            run_path = versioned_path
                            if promote_to_main:
                                await upload_text(environment, "/tmp/work/policy_solver.py", code)
                                last_solver_len = len(code)
                                last_solver_path = "/tmp/work/policy_solver.py"
                                run_path = "/tmp/work/policy_solver.py"

                            er = await environment.exec(f"python3 {run_path}", timeout_sec=60)
                            note_hdr = (
                                f"[saved={versioned_path}, authoritative=/tmp/work/policy_solver.py]\n"
                                if promote_to_main
                                else f"[saved={versioned_path} (kept previous authoritative /tmp/work/policy_solver.py)]\n"
                            )
                            raw_out = (
                                f"{note_hdr}EXIT={er.return_code}\n"
                                f"STDOUT:\n{er.stdout or ''}\n"
                                f"STDERR:\n{er.stderr or ''}"
                            )
                            obs = await memory.store_observation(environment, raw_out, label="policy_solver")
                            is_mutation = True
                            if er.return_code != 0:
                                step_had_error = True
                    elif fn_name == "submit_action_plan":
                        plan = {
                            "outputs": args.get("outputs", []),
                            "external_mutations": args.get("external_mutations", []),
                            "verification_summary": str(args.get("verification_summary", "")),
                            "solver_path": str(args.get("solver_path") or last_solver_path),
                        }
                        await upload_text(
                            environment,
                            "/tmp/work/action_plan.json",
                            json.dumps(plan, ensure_ascii=False, indent=2),
                        )
                        verdict, critic_id = await gate.verify_batch_plan(
                            env=environment,
                            instruction=instruction,
                            state=memory.state,
                            action_plan=plan,
                        )
                        is_mutation = True
                        if verdict.verdict == "APPROVE":
                            commit_unlocked = True
                            obs = (
                                f"STAGE 5 GATE: APPROVE (critic={critic_id}). "
                                "Commit phase unlocked! You now have run_shell_commit to write /app/output/* "
                                "and execute approved mutations, then call finish_task."
                            )
                        else:
                            step_had_error = True
                            if governor.can_retry_gate():
                                governor.consume_gate_retry()
                                obs = (
                                    f"STAGE 5 GATE: REJECT (retry {governor.gate_retries}/{governor.max_gate_retries}, "
                                    f"failure_layer={verdict.failure_layer}, critic={critic_id}).\n"
                                    f"Defect: {verdict.defect}\n"
                                    f"Fix hint: {verdict.fix_hint}\n"
                                    f"ROUTE SURGICALLY: Reuse cached /tmp/work/extracted/ artifacts — fix ONLY {verdict.failure_layer}!"
                                )
                            else:
                                # Gate retries exhausted or low time: unlock non-destructive outputs only for read-only.
                                obs = (
                                    f"STAGE 5 GATE: REJECT (RETRY BUDGET EXHAUSTED, remaining={governor.remaining_sec():.0f}s).\n"
                                    f"Defect: {verdict.defect}\n"
                                    "Proceed to write safest valid /app/output/* without unapproved external mutations, then call finish_task."
                                )
                                commit_unlocked = True
                    elif fn_name == "gui_observe" and manifest.is_gui:
                        cap = await gui_engine.capture(environment)
                        screen_hash = cap.get("screen_hash")
                        compact_cap = {k: v for k, v in cap.items() if k != "annotated_b64"}
                        obs = json.dumps(compact_cap, ensure_ascii=False)
                        if not cap.get("error"):
                            # Give the planner a concise text summary from current frame via grounder/vision.
                            vis_obs, _ = await self._run_inspect_image(
                                env=environment,
                                dispatcher=dispatcher,
                                path=str(cap.get("annotated_path", "")),
                                question="Summarize visible screen state, active window/table rows, any dialogs/buttons, and current item IDs/statuses concisely.",
                                use_pro=False,
                            )
                            obs = f"{obs}\n{vis_obs}"
                    elif fn_name == "gui_crop_zoom" and manifest.is_gui:
                        crp = await gui_engine.crop_zoom(environment, str(args.get("box", "")))
                        if crp.get("crop_path"):
                            vis_obs, _ = await self._run_inspect_image(
                                env=environment,
                                dispatcher=dispatcher,
                                path=str(crp["crop_path"]),
                                question=str(args.get("question", "Read all text, numbers, stamps, signatures, and buttons.")),
                                use_pro=bool(args.get("use_pro", False)),
                            )
                            obs = f"box={crp.get('box')}\n{vis_obs}"
                        else:
                            obs = json.dumps(crp, ensure_ascii=False)
                    elif fn_name == "gui_act_reversible" and manifest.is_gui:
                        res_gui = await gui_engine.act_reversible(
                            env=environment,
                            ops=list(args.get("ops") or []),
                            intent_text=str(args.get("intent_text", "")),
                            target_description=args.get("target_description"),
                        )
                        screen_hash = res_gui.get("screen_hash")
                        obs = json.dumps(res_gui, ensure_ascii=False)
                        if not res_gui.get("ok", True):
                            step_had_error = True
                    elif fn_name == "gui_act_commit" and manifest.is_gui:
                        res_commit, gv, critic_id = await gui_engine.act_commit(
                            env=environment,
                            instruction=instruction,
                            item_id=str(args.get("item_id", "")),
                            target_description=str(args.get("target_description", "")),
                            scope_attributes=dict(args.get("scope_attributes") or {}),
                            evidence_summary=str(args.get("evidence_summary", "")),
                            reason_code=args.get("reason_code"),
                            crop_box=args.get("crop_box"),
                            extra_ops_after_click=args.get("extra_ops_after_click"),
                        )
                        screen_hash = res_commit.get("screen_hash")
                        is_mutation = res_commit.get("ok", False)
                        obs = f"[critic={critic_id}]\n" + json.dumps(res_commit, ensure_ascii=False)
                        if not res_commit.get("ok", False):
                            step_had_error = True
                    elif fn_name == "finish_task":
                        finished_by_agent = True
                        obs = f"Finishing task and triggering Stage 6 deterministic Post-Audit. Summary: {args.get('summary', '')}"
                        is_mutation = True
                    else:
                        obs = f"ERROR: Unknown tool '{fn_name}' in current phase."
                        step_had_error = True

                    # Livelock monitor check on every tool call.
                    if not finished_by_agent:
                        alert = memory.record_and_check(
                            tool_name=fn_name,
                            args=args,
                            output_text=obs,
                            screen_hash=screen_hash,
                            is_mutation=is_mutation,
                        )
                        if alert:
                            livelock_hit = alert
                            obs = f"{obs}\n\n{alert}"

                    observations_for_traj.append((call_id, obs))
                    raw_history.append({"role": "tool", "tool_call_id": call_id, "content": obs})

                consecutive_errors = (consecutive_errors + 1) if step_had_error else 0
                if livelock_hit:
                    pending_notice = livelock_hit
                    prev_livelock_alert = livelock_hit

                trajectory.add_agent_step(
                    message=res.content,
                    model_name=res.model,
                    response_id=res.response_id,
                    stage="commit" if commit_unlocked else "extract_plan",
                    reasoning_content=res.reasoning_content,
                    reasoning_effort=res.reasoning_effort,
                    tool_calls=res.tool_calls,
                    observations=observations_for_traj,
                    prompt_tokens=res.prompt_tokens,
                    completion_tokens=res.completion_tokens,
                    cached_tokens=res.cached_tokens,
                    extra={"phase": phase, "livelock": bool(livelock_hit)},
                )

                if finished_by_agent:
                    break

            # Stage 6: Deterministic Post-Audit + Bounded Output Repair Loop (<=2x)
            audit_report = await run_post_audit(environment)
            trajectory.add_message_step(
                source="system",
                message=(
                    f"Stage 6 Post-Audit: passed={audit_report.passed}, "
                    f"input_intact={audit_report.input_intact_ok}, "
                    f"issues={audit_report.issues}, outputs={audit_report.output_files}"
                ),
                extra={"stage": "post_audit", "passed": audit_report.passed},
            )
            if not audit_report.passed and governor.can_retry_repair():
                audit_report = await run_bounded_repair(
                    env=environment,
                    instruction=instruction,
                    report=audit_report,
                    dispatcher=dispatcher,
                    governor=governor,
                    trajectory=trajectory,
                )
                trajectory.add_message_step(
                    source="system",
                    message=(
                        f"Stage 6 Post-Audit (post-repair): passed={audit_report.passed}, "
                        f"issues={audit_report.issues}"
                    ),
                    extra={"stage": "post_audit_final", "passed": audit_report.passed},
                )

        except _INFRA_PASSTHROUGH:
            # Flush trajectory before re-raising exact exception name so Harbor retries!
            trajectory.add_message_step(
                source="system",
                message="Trial interrupted by gateway infrastructure error; propagating for Harbor retry.",
                extra={"stage": "infra_error"},
            )
            raise
        finally:
            governor.sync_context(context)
            trajectory.flush()
            await dispatcher.close()
