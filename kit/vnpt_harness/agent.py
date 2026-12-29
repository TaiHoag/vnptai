"""VNPTTrack2Agent: single-solver, idempotent-commit, ATIF-v1.8 multi-modal harness."""

from __future__ import annotations

import asyncio
import json
import os
import posixpath
import re
import shlex
import time
from dataclasses import dataclass, field
from typing import Any

import openai
from harbor.agents.agent_auth_resolution import ModelConnectionSpec, ProviderAccess
from harbor.agents.base import AgentCapabilities, BaseAgent
from harbor.agents.options import AgentOptions
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext
from harbor.models.model_api_format import ModelApiFormat
from pydantic import Field

from . import __version__, code_fingerprint
from .casebank.retriever import CasebankRetriever
from .control_plane.budget import BudgetAndTimeGovernor
from .control_plane.container_io import download_text_or_bytes, exec_safe, upload_text
from .control_plane.context_builder import build_system_prompt, format_manifest_block
from .control_plane.dispatcher import (
    BudgetExceededError,
    ContextOverflowError,
    ModelDispatcher,
    ServiceUnavailableError,
)
from .control_plane.guards import (
    CommitMode,
    READONLY_BLOCK_RE,
    build_input_write_re,
    check_file_patch,
    check_file_write,
    check_manual_xlsx_xml_hack,
    check_offscreen_access,
    check_shell_command,
    extract_expected_output_dirs,
    extract_expected_output_paths,
    instruction_is_read_only,
)
from .control_plane.memory import (
    MemoryAndLivelockPlane,
    estimate_prompt_tokens,
    truncate_newest_turn,
)
from .control_plane.rate_limiter import detect_profile
from .control_plane.router import DecisionRouter, RecoveryDecision, RouteDecision
from .control_plane.tools import (
    build_base_tools,
    estimate_prompt_chars,
    suppress_binary_stdout,
)
from .control_plane.trajectory import TrajectoryLogger
from .stages._json_utils import extract_last_json_object
from .stages.gui_engine import GUIEngine
from .stages.post_audit import (
    promote_staged_outputs_if_needed,
    run_bounded_repair,
    run_post_audit,
    verify_post_commit_readback,
)
from .stages.prober import EnvManifest, run_prober
from .stages.grounding import leaf_strings, new_changes, normalise, unseen_values
from .stages.recheck import START_MIN_SEC, independent_recheck
from .stages.verifier_gate import PreCommitGate, hash_staged_dir
from .stages.vision_batch import parse_pages, run_batch_inspect_documents

_INFRA_PASSTHROUGH = (
    ServiceUnavailableError,
    openai.InternalServerError,
    openai.APIConnectionError,
    openai.RateLimitError,
)

__all__ = ["VNPTAgentOptions", "VNPTTrack2Agent"]

_NON_CACHEABLE_CMD_RE = re.compile(
    r"(>>?|\btee\b|\bmkdir\b|\bcp\b|\bmv\b|\brm\b|\btouch\b|\bchmod\b|\btruncate\b|\bsed\s+-i\b|"
    r"python3\s+/tmp/work/(?!extract\.py\b)|"
    r"python3?\s+(?:-\w+\s+)*(?!\S*extract\.py\b)[^\s'\"]+\.py\b|"
    r"open\([^)]*['\"][wa+x]|write_(?:text|bytes)|\.save\()",
    flags=re.I,
)

_MAX_OVERFLOW_RETRIES_PER_TURN = 2

_ZERO_PROCESSED_RE = re.compile(
    r"("
    r"\bcorrections\s+applied\s*:\s*0\b"
    r"|\blookup\s+entries\s*\(\s*0\s*\)"
    r"|\btotal\s+(?:candidates|orders|rows|records|items|tickets|refunds)\s*:\s*0\b"
    r"|\bonly\s+0\s+(?:candidates|orders|rows|records|items|tickets|refunds|entries)\b"
    r"|\bparsed\s+0\s*(?:rows|records|orders|candidates|items|tickets|entries)?\b"
    r"|\b0\s+rows\s+(?:parsed|loaded|matched|processed)\b"
    r"|\bfound\s+0\s+(?:refunds|orders|candidates|items|tickets|rows|records)\b"
    r"|\b(?:rows|records|candidates|items|tickets)\s+(?:parsed|loaded|matched|processed)\s*:\s*0\b"
    r")",
    flags=re.I,
)


def _work_script_path(cmd: str) -> str:
    """Absolute path of the /tmp/work script a command runs, also for `cd /tmp/work && python3 solver.py`; '' if none."""
    m = re.search(r"\bpython3?\s+(?:-\w+\s+)*([^\s;|&'\"]+\.py)\b", cmd or "")
    if not m:
        return ""
    folders = re.findall(r"\bcd\s+([^\s;|&'\"]+)", cmd[: m.start()])
    path = posixpath.normpath(posixpath.join(folders[-1] if folders else "", m.group(1)))
    return path if path.startswith("/tmp/work/") else ""


def _is_cacheable_readonly_cmd(cmd: str) -> bool:
    stripped = (cmd or "").strip()
    return bool(stripped and not _NON_CACHEABLE_CMD_RE.search(stripped))


class VNPTAgentOptions(AgentOptions):
    """User-facing Harbor options for VNPTTrack2Agent."""

    debug_artifacts: bool = Field(
        default=False,
        description="Export sanitized /tmp/work/ artifacts to logs_dir/debug/ at end of trial.",
    )


_NOT_FOUND_RE = re.compile(r"(?<![\w.])404(?![\w.])")


@dataclass
class _LoopState:
    """Mutable per-trial loop state (v6.0)."""

    instruction: str
    manifest: EnvManifest
    route: RouteDecision
    input_write_re: re.Pattern[str]
    case_verify_checks: list[str]
    commit_mode: CommitMode = "readonly"
    gate_approved: bool = False
    finished_by_agent: bool = False
    finalize_grace_used: bool = False
    finalize_grace_turns: int = 0
    approved_external_mutations: list[dict[str, Any]] = field(default_factory=list)
    approved_outputs: list[Any] = field(default_factory=list)
    approved_readback_urls: list[str] = field(default_factory=list)
    mutation_batch_ran: bool = False
    single_mutation_calls: int = 0
    finish_warned: bool = False
    no_change_warned: bool = False
    values_warned: bool = False
    seen_text: list[str] = field(default_factory=list)
    sent_changes: list[dict[str, Any]] = field(default_factory=list)
    recheck_task: asyncio.Task[str] | None = None
    last_crash: str = ""
    crash_repeats: int = 0
    active_recovery: RecoveryDecision | None = None
    recovery_turns_left: int = 0
    last_solver_path: str = "/tmp/work/solver.py"
    last_solver_output: str = ""
    rejected_staged_hashes: dict[str, str] = field(default_factory=dict)
    correction_trace: list[dict[str, Any]] = field(default_factory=list)
    committed_changes: int = 0
    plan_had_mutations: bool = False
    solver_started: bool = False
    plan_submitted: bool = False
    milestones_sent: set[str] = field(default_factory=set)
    step_idx: int = 0
    current_parent_step_id: int | None = None
    current_tool_call_id: str | None = None

    missing_page_hits: int = 0

    def note_missing_pages(self, stdout: str) -> str:
        """Say so when addresses are being guessed: one run spent five minutes on about a hundred that do not exist."""
        hits = len(_NOT_FOUND_RE.findall(stdout))
        self.missing_page_hits += hits
        if hits < 3 or self.missing_page_hits < 8:
            return ""
        return (
            f"\n[GUESSED ADDRESSES: {self.missing_page_hits} requests so far answered 404. This site has only the pages its menu and pages link to. "
            "Stop guessing. If a rule needs a fact that no linked page or attachment holds, take it from the fields of the records "
            "you already have, write the solver now, and name the assumption in `verification_summary`.]"
        )

    @property
    def commit_unlocked(self) -> bool:
        return self.commit_mode == "full_commit"

    def pending_mutations(self) -> bool:
        return bool(self.approved_external_mutations) and not (
            self.mutation_batch_ran or self.single_mutation_calls >= len(self.approved_external_mutations)
        )

    def change_missing(self) -> bool:
        """The task asks for a change in a live system and none has been recorded yet."""
        return (
            self.committed_changes == 0
            and self.manifest.topology in ("BIZ_HTTP", "GUI_HTTP", "GUI_X11")
            and not instruction_is_read_only(self.instruction)
        )

    def note_crash(self, output: str) -> str:
        """After the same kind of script crash twice in a row, ask for one complete repair instead of another small one."""
        m = re.search(r"^(\w+(?:Error|Exception))\b", output, flags=re.M)
        kind = m.group(1) if m else ""
        self.crash_repeats = self.crash_repeats + 1 if kind and kind == self.last_crash else (1 if kind else 0)
        self.last_crash = kind
        if self.crash_repeats < 2:
            return ""
        return (
            f"\n[REPEATED CRASH: {kind} x{self.crash_repeats}. Stop fixing one line per turn. `grep -n` every use of the value involved, "
            "or rewrite the script with `write_file`, fix all places in one edit, and run it with `then_run`.]"
        )


@dataclass
class _ToolOutcome:
    obs: str
    is_mutation: bool = False
    had_error: bool = False
    had_semantic_error: bool = False
    guard_blocked: bool = False
    exit_code: int | None = None
    screen_hash: str | None = None
    gui_frame: tuple[str, str] | None = None
    gui_frames: list[tuple[str, str]] = field(default_factory=list)


class VNPTTrack2Agent(BaseAgent):
    """VNPT Track 2 Harness v6.0 — Unified Pro-First + Deterministic Commit Boundary."""

    MODEL_CONNECTION = ModelConnectionSpec(
        base_url_destination_names={"default": None},
        agent_provider_access=ProviderAccess(
            api_key_candidate_names=["OPENAI_API_KEY"],
            base_url_candidate_names=["OPENAI_BASE_URL", "OPENAI_API_BASE"],
        ),
        supported_api_formats=[ModelApiFormat.OPENAI_CHAT_COMPLETIONS],
    )
    options_model = VNPTAgentOptions
    capabilities = AgentCapabilities(base_url=True, atif=True)

    @staticmethod
    def name() -> str:
        return "vnpt-track2-harness"

    def version(self) -> str:
        return __version__

    async def setup(self, environment: BaseEnvironment) -> None:
        """Strictly fault-tolerant, instruction-independent setup (preserves Harbor ENV_ERRORS retries)."""
        return

    async def _has_preservable_work(
        self,
        env: BaseEnvironment,
        memory: MemoryAndLivelockPlane,
        ls: _LoopState,
    ) -> bool:
        """Return True when the trial already committed work or staged non-empty deliverables."""
        if (
            ls.gate_approved
            or ls.mutation_batch_ran
            or ls.single_mutation_calls > 0
            or bool(memory.state.get("commits"))
        ):
            return True
        try:
            chk = await exec_safe(
                env,
                "python3 -c \"import pathlib; "
                "has = any(p.is_file() and p.stat().st_size > 0 for d in ('/tmp/work/staged_output', '/app/output') "
                "if pathlib.Path(d).is_dir() for p in pathlib.Path(d).rglob('*')); "
                "print('HAS_WORK' if has else 'EMPTY')\"",
                timeout_sec=10,
            )
            return "HAS_WORK" in (chk.stdout or "")
        except Exception:
            return False

    async def _fast_e3_check(self, env: BaseEnvironment, governor: BudgetAndTimeGovernor) -> str | None:
        """Fast size+mtime_ns E3 check after mutating shell/file steps."""
        try:
            res = await exec_safe(env, "python3 /tmp/work/extract.py fast-e3-stat", timeout_sec=12)
            raw = (res.stdout or "").strip()
            if not raw:
                return None
            data = json.loads(raw)
            if data.get("input_intact_ok") is False:
                governor.guard_block_count += 1
                return f"E3_DRIFT_WARNING: Protected inputs changed: {data.get('issues', [])[:5]}"
        except Exception:
            return None
        return None

    async def _export_debug_artifacts(self, env: BaseEnvironment) -> None:
        debug_dir = self.logs_dir / "debug"
        debug_dir.mkdir(parents=True, exist_ok=True)
        for name in ("manifest.json", "action_plan.json", "commit_ledger.json", "state.json", "ocr_index.json"):
            data = await download_text_or_bytes(env, f"/tmp/work/{name}", max_bytes=256_000)
            if data:
                (debug_dir / name).write_text(str(data), encoding="utf-8")

    async def _run_inspect_image(
        self,
        *,
        env: BaseEnvironment,
        dispatcher: ModelDispatcher,
        path: str,
        question: str,
        box: str,
        page: int,
        use_pro: bool,
        memory: MemoryAndLivelockPlane,
        parent_step_id: int | None = None,
        parent_tool_call_id: str | None = None,
    ) -> tuple[str, str]:
        pnum = int(page or 1)
        cache_key = (path.strip(), pnum, (box or "").strip(), bool(use_pro), question.strip())
        cached = memory.lookup_vision_cache(cache_key)
        if cached is not None:
            return cached, "vision-cache"

        if path.lower().endswith(".pdf"):
            cmd = (
                f"python3 /tmp/work/extract.py pdf-pages {shlex.quote(path)} "
                f"--dpi 200 --pages {pnum}-{pnum}"
            )
            r_pdf = await exec_safe(env, cmd, timeout_sec=35)
            if r_pdf.return_code != 0 or not r_pdf.stdout:
                return f"ERROR: Failed to render PDF page {page} of {path}", "render-err"
            pages = list(json.loads(r_pdf.stdout.strip()).get("pages") or [])
            if not pages:
                return f"ERROR: No rendered PNG returned for {path} page {page}", "render-err"
            img_path = str(pages[0].get("path") or "")
        else:
            img_path = path

        # Support optional 1:1 image crop using ImageMagick `convert` if box='x1,y1,x2,y2' is supplied.
        if box and "," in box:
            parts = [p.strip() for p in box.strip("[]() ").split(",")]
            if len(parts) == 4 and all(p.isdigit() for p in parts):
                x1, y1, x2, y2 = (int(p) for p in parts)
                if x2 > x1 and y2 > y1:
                    crop_dst = f"/tmp/work/ocr_pages/crop_{x1}_{y1}_{x2}_{y2}.png"
                    cw, ch = x2 - x1, y2 - y1
                    r_crp = await exec_safe(
                        env, f"convert {shlex.quote(img_path)} -crop {cw}x{ch}+{x1}+{y1} +repage {shlex.quote(crop_dst)}",
                        timeout_sec=15,
                    )
                    if r_crp.return_code == 0:
                        img_path = crop_dst

        r_img = await exec_safe(env, f"python3 /tmp/work/extract.py image {shlex.quote(img_path)}", timeout_sec=20)
        if r_img.return_code != 0 or not r_img.stdout:
            return f"ERROR: Could not read image {img_path}", "img-err"
        img_data = json.loads(r_img.stdout.strip())
        img_b64 = str(img_data.get("b64") or "")
        if not img_b64:
            return f"ERROR: Empty base64 image for {img_path}", "img-err"

        tier = "v-pro" if use_pro else "v-flash"
        q_low = (question or "").lower()
        needs_deep_vision = bool(box) or any(
            k in q_low for k in ("handwrit", "viết tay", "stamp", "dấu", "chữ ký", "signature", "gạch", "strikethrough", "tích", "chéo", "verify", "kiểm tra lại")
        )
        vis_effort = ("medium" if needs_deep_vision else "low") if tier == "v-pro" else None
        vis_messages = [
            {
                "role": "system",
                "content": (
                    "You are a precision visual document analyst. Read visible text, digits, written-in-words amounts, "
                    "dates, red stamps/seals, signatures, strikethroughs, and ✓/✗ checkmarks literally. "
                    "Verify arithmetic if line items and totals appear. Report uncertainty explicitly. "
                    "Return concise structured extraction (exact numbers, dates, stamps, totals in compact JSON or bullets)."
                ),
            },
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img_b64}"}},
                    {"type": "text", "text": f"File: {path} (page={page}, box={box or 'full'})\nQuestion: {question}"},
                ],
            },
        ]
        try:
            res = await dispatcher.complete(
                tier=tier,
                messages=vis_messages,
                reasoning_effort=vis_effort,
                max_tokens=8192 if vis_effort == "medium" else (4096 if tier == "v-pro" else 1536),
                log_subcall_stage="vision_inspect",
                parent_step_id=parent_step_id,
                parent_tool_call_id=parent_tool_call_id,
            )
        except openai.BadRequestError as exc:
            err_msg = str(exc)
            if tier == "v-pro":
                try:
                    res = await dispatcher.complete(
                        tier="v-swift",
                        messages=vis_messages,
                        reasoning_effort=None,
                        max_tokens=2048,
                        log_subcall_stage="vision_inspect_fallback",
                        parent_step_id=parent_step_id,
                        parent_tool_call_id=parent_tool_call_id,
                    )
                except Exception as exc2:
                    return (
                        f"ERROR: Vision API rejected image ({err_msg[:180]}; fallback={str(exc2)[:120]}). "
                        "Use text extraction (`pdftotext` / `/tmp/work/extracted/`) or inspect a cropped region instead.",
                        "vision-blocked",
                    )
            else:
                return (
                    f"ERROR: Vision API rejected image ({err_msg[:200]}). "
                    "Use text extraction (`pdftotext` / `/tmp/work/extracted/`) or inspect a cropped region instead.",
                    "vision-blocked",
                )
        raw_stem = posixpath.splitext(posixpath.basename(path.strip().replace("\\", "/")))[0]
        safe_stem = re.sub(r"[^A-Za-z0-9_-]+", "_", raw_stem).strip("_")[:60] or "image"
        saved_path = f"/tmp/work/extracted/vision_{safe_stem}_p{pnum}.txt"
        saved_note = ""
        try:
            await upload_text(env, saved_path, res.content or "")
            saved_note = f" saved={saved_path}"
        except Exception:
            saved_note = ""
        out = f"[{res.model} resp={res.response_id}{saved_note}]\n{res.content}"
        memory.store_vision_cache(cache_key, out)
        return out, res.response_id

    async def _run_summarize_large_doc(
        self,
        *,
        env: BaseEnvironment,
        dispatcher: ModelDispatcher,
        path: str,
        question: str,
        parent_step_id: int | None = None,
        parent_tool_call_id: str | None = None,
    ) -> _ToolOutcome:
        """Read-only 128K `v-flash` extractor for oversized single files (>35K chars)."""
        text = await download_text_or_bytes(env, path.strip(), max_bytes=220_000)
        if not text:
            return _ToolOutcome(obs=f"ERROR: Could not read file or file is empty: {path}", had_error=True)
        res = await dispatcher.complete(
            tier="v-flash",
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a literal, lossless document extractor. Extract ONLY exact factual records, clauses, "
                        "dates, IDs, and numbers requested by the user from the attached file. Never invent or approximate."
                    ),
                },
                {
                    "role": "user",
                    "content": f"File: {path}\nExtraction goal: {question}\n\n---\n{str(text)[:200_000]}",
                },
            ],
            max_tokens=4096,
            log_subcall_stage="flash_large_doc",
            parent_step_id=parent_step_id,
            parent_tool_call_id=parent_tool_call_id,
        )
        return _ToolOutcome(obs=f"[{res.model} resp={res.response_id}]\n{res.content}", exit_code=0)

    async def _exec_shell_tool(
        self,
        *,
        env: BaseEnvironment,
        memory: MemoryAndLivelockPlane,
        governor: BudgetAndTimeGovernor,
        ls: _LoopState,
        cmd: str,
        dispatcher: ModelDispatcher | None = None,
        timeout_sec: int = 90,
    ) -> _ToolOutcome:
        if ls.manifest.is_gui and (offscreen := check_offscreen_access(cmd)) is not None:
            governor.guard_block_count += 1
            return _ToolOutcome(obs=offscreen, had_error=True, guard_blocked=True)

        guard_err = check_shell_command(
            cmd,
            commit_mode=ls.commit_mode,
            input_dirs=ls.manifest.input_dirs,
            input_write_re=ls.input_write_re,
        )
        if guard_err is not None:
            governor.guard_block_count += 1
            return _ToolOutcome(obs=guard_err, had_error=True, guard_blocked=True)

        xlsx_hack_err = check_manual_xlsx_xml_hack(cmd)
        if xlsx_hack_err is not None:
            governor.guard_block_count += 1
            return _ToolOutcome(obs=xlsx_hack_err, had_error=True, guard_blocked=True)

        cacheable = (ls.commit_mode == "readonly") and _is_cacheable_readonly_cmd(cmd)
        if cacheable:
            cached = memory.lookup_read_cache("run_shell", cmd.strip(), current_turn=ls.step_idx)
            if cached is not None:
                c_step, c_out, c_bm = cached
                bm_note = f", bookmark={c_bm}" if c_bm else ""
                obs_text = f"[READ CACHE HIT from step {c_step}{bm_note}]\n{c_out}"
                return _ToolOutcome(obs=obs_text, exit_code=0)

        t0 = time.monotonic()
        # A command must not outlive the task: leave time for one more turn and the final audit.
        eff_to = max(10, min(180, int(timeout_sec or 90), int(governor.remaining_sec() - 25.0)))
        er = await exec_safe(env, cmd, timeout_sec=eff_to)
        governor.total_tool_ms += int((time.monotonic() - t0) * 1000)

        clean_stdout = suppress_binary_stdout(er.stdout or "")
        clean_stderr = suppress_binary_stdout(er.stderr or "")
        raw_out = f"EXIT={er.return_code}\nSTDOUT:\n{clean_stdout}\nSTDERR:\n{clean_stderr}"

        # Track the most recent user Python solver script & stdout for Stage 2 Policy Auditor.
        work_py = _work_script_path(cmd)
        ran_user_work_py = bool(
            work_py
            and not work_py.endswith(
                ("/extract.py", "/probe.py", "/audit.py", "/gui_driver.py", "/commit_exec.py", "/_bootstrap.py")
            )
        )
        if (
            ran_user_work_py
            and ls.commit_mode == "readonly"
            and "AssertionError" in raw_out
            and "solver" in posixpath.basename(work_py)
            and governor.remaining_sec() >= 40.0
        ):
            # A failed self-check hides every result and costs a slow turn to remove. Show the result next to the failed check.
            unchecked = await exec_safe(env, f"cd /tmp/work && python3 -O {shlex.quote(work_py)}", timeout_sec=60)
            shown = suppress_binary_stdout(f"{unchecked.stdout or ''}\n{unchecked.stderr or ''}")[-6_000:]
            raw_out += (
                "\n[A CHECK IN YOUR SCRIPT FAILED (see AssertionError above). The harness ran the script again without its checks, and "
                "its files are now staged. Decide whether the check or the data handling is wrong, fix that, and print a warning "
                f"instead of stopping. Result without checks, EXIT={unchecked.return_code}:]\n{shown}"
            )
        raw_out += ls.note_missing_pages(clean_stdout)
        if ls.commit_mode == "readonly":
            if ran_user_work_py:
                ls.solver_started = ls.solver_started or "solver" in posixpath.basename(work_py)
                sp = work_py
                if er.return_code == 0 or not ls.last_solver_output:
                    ls.last_solver_path = sp
                    ls.last_solver_output = raw_out[:8000]
            elif re.search(r"\bpython3?\b", cmd):
                stdout_low = clean_stdout.lower()
                if any(tok in stdout_low or tok in cmd for tok in ("staged_output", "answer.json", "result")):
                    if er.return_code == 0 or not ls.last_solver_output:
                        ls.last_solver_output = raw_out[:8000]

        if (
            ran_user_work_py
            and er.return_code == 0
            and "Traceback (most recent call last)" not in raw_out  # `| tail` hides the exit code
            and ls.recheck_task is None
            and dispatcher is not None
            and "solver" in posixpath.basename(ls.last_solver_path)
            and not ls.manifest.is_gui
            and not ls.gate_approved
            and ls.route.require_stage5_critic
            and ls.route.difficulty != "EASY"
            and governor.remaining_sec() >= START_MIN_SEC
        ):
            ls.recheck_task = asyncio.create_task(
                independent_recheck(
                    env=env, dispatcher=dispatcher, governor=governor, instruction=ls.instruction, input_dirs=ls.manifest.input_dirs
                )
            )
        if ran_user_work_py:
            raw_out += ls.note_crash(f"{clean_stdout}\n{clean_stderr}")

        semantic_zero_warn = False
        if ran_user_work_py and er.return_code == 0 and _ZERO_PROCESSED_RE.search(clean_stdout):
            semantic_zero_warn = True
            raw_out = (
                f"{raw_out}\n"
                "[SEMANTIC WARNING: script exited 0 but reported 0 processed items — verify input schemas/paths before proceeding]"
            )

        if ls.commit_mode == "full_commit" and er.return_code == 0 and READONLY_BLOCK_RE.search(cmd):
            memory.invalidate_read_cache(None, input_dirs=ls.manifest.input_dirs)
            if re.search(r"\bpython3\b|\bfor\b", cmd):
                ls.mutation_batch_ran = True
            else:
                ls.single_mutation_calls += 1
            ls.committed_changes += 1
            memory.record_commit(
                f"shell_s{ls.step_idx}",
                {"kind": "SHELL_MUTATION", "cmd": cmd[:120].replace("\n", " "), "rc": er.return_code},
            )
        elif not cacheable and er.return_code == 0:
            memory.invalidate_read_cache(None, input_dirs=ls.manifest.input_dirs)

        drift = await self._fast_e3_check(env, governor) if not cacheable else None
        if drift:
            raw_out = f"{raw_out}\n{drift}"

        dedup_obs = memory.check_active_dedup(raw_out, ls.step_idx)
        if dedup_obs is not None:
            obs = dedup_obs
        else:
            bm_before = memory._bookmark_seq
            obs = await memory.store_observation(env, raw_out, label="run_shell")
            bm_id = f"obs_{memory._bookmark_seq:03d}" if memory._bookmark_seq > bm_before else ""
            if bm_id:
                memory.register_obs_bookmark(raw_out, ls.step_idx, bm_id)
            if cacheable and er.return_code == 0:
                memory.store_read_cache("run_shell", cmd.strip(), ls.step_idx, raw_out, bm_id)

        return _ToolOutcome(
            obs=obs,
            is_mutation=(ls.commit_mode != "readonly"),
            had_error=(er.return_code != 0 or bool(drift)),
            had_semantic_error=semantic_zero_warn,
            exit_code=er.return_code,
        )

    async def _exec_file_tool(
        self,
        *,
        env: BaseEnvironment,
        memory: MemoryAndLivelockPlane,
        governor: BudgetAndTimeGovernor,
        ls: _LoopState,
        fn_name: str,
        args: dict[str, Any],
    ) -> _ToolOutcome:
        target_p = str(args.get("path", "")).strip()
        if ls.manifest.is_gui:
            offscreen = check_offscreen_access(str(args.get("content" if fn_name == "write_file" else "new_str", "")))
            if offscreen is not None:
                governor.guard_block_count += 1
                return _ToolOutcome(obs=offscreen, had_error=True, guard_blocked=True)
        if fn_name == "write_file":
            content = str(args.get("content", ""))
            guard_err = check_file_write(
                target_p,
                content,
                commit_mode=ls.commit_mode,
                input_dirs=ls.manifest.input_dirs,
                input_write_re=ls.input_write_re,
            )
            if guard_err is not None:
                if guard_err.startswith("BLOCKED"):
                    governor.guard_block_count += 1
                return _ToolOutcome(obs=guard_err, had_error=True, guard_blocked=guard_err.startswith("BLOCKED"))
            if target_p.endswith(".py"):
                xlsx_hack_err = check_manual_xlsx_xml_hack(content)
                if xlsx_hack_err is not None:
                    governor.guard_block_count += 1
                    return _ToolOutcome(obs=xlsx_hack_err, had_error=True, guard_blocked=True)
            await upload_text(env, target_p, content)
            memory.invalidate_read_cache(target_p, input_dirs=ls.manifest.input_dirs)
            if target_p.endswith(".py") and target_p.startswith("/tmp/work/") and "commit" not in posixpath.basename(target_p).lower():
                ls.last_solver_path = target_p
                ls.solver_started = ls.solver_started or "solver" in posixpath.basename(target_p)
            return _ToolOutcome(obs=f"Wrote {len(content.encode('utf-8'))} bytes to {target_p}", is_mutation=True, exit_code=0)

        old_s = str(args.get("old_str", ""))
        new_s = str(args.get("new_str", ""))
        guard_err = check_file_patch(
            target_p,
            old_s,
            new_s,
            commit_mode=ls.commit_mode,
            input_dirs=ls.manifest.input_dirs,
            input_write_re=ls.input_write_re,
        )
        if guard_err is not None:
            if guard_err.startswith("BLOCKED"):
                governor.guard_block_count += 1
            return _ToolOutcome(obs=guard_err, had_error=True, guard_blocked=guard_err.startswith("BLOCKED"))
        if target_p.endswith(".py"):
            xlsx_hack_err = check_manual_xlsx_xml_hack(new_s)
            if xlsx_hack_err is not None:
                governor.guard_block_count += 1
                return _ToolOutcome(obs=xlsx_hack_err, had_error=True, guard_blocked=True)

        patch_py = (
            "import pathlib, sys\n"
            f"p = pathlib.Path({target_p!r})\n"
            "if not p.is_file(): print('ERROR: file not found'); sys.exit(1)\n"
            "txt = p.read_text(encoding='utf-8')\n"
            f"old, new = {old_s!r}, {new_s!r}\n"
            "cnt = txt.count(old)\n"
            "if cnt == 0:\n"
            "    import difflib\n"
            "    L, k = txt.splitlines(), max(1, len(old.splitlines()))\n"
            "    first = next((x for x in old.splitlines() if x.strip()), '')\n"
            "    near = difflib.get_close_matches(first, L, n=1, cutoff=0.5)\n"
            "    at = L.index(near[0]) if near else 0\n"
            "    print('ERROR: old_str not found.' + (' Closest text in the file now:\\n' + '\\n'.join(L[at:at + k + 4])[:2500] if near else ''))\n"
            "    sys.exit(1)\n"
            f"n = cnt if {bool(args.get('replace_all'))} else 1\n"
            "p.write_text(txt.replace(old, new, n), encoding='utf-8')\n"
            "print(f'Patched {p} (replaced {n} of {cnt} occurrence(s))')\n"
        )
        er = await exec_safe(env, f"python3 -c {shlex.quote(patch_py)}", timeout_sec=15)
        ok = er.return_code == 0
        if ok:
            memory.invalidate_read_cache(target_p, input_dirs=ls.manifest.input_dirs)
        return _ToolOutcome(
            obs=(er.stdout or er.stderr or "").strip(),
            is_mutation=ok,
            had_error=not ok,
            exit_code=er.return_code,
        )

    async def _exec_submit_plan_tool(
        self,
        *,
        env: BaseEnvironment,
        gate: PreCommitGate,
        router: DecisionRouter,
        governor: BudgetAndTimeGovernor,
        memory: MemoryAndLivelockPlane,
        ls: _LoopState,
        args: dict[str, Any],
    ) -> _ToolOutcome:
        if ls.manifest.is_gui and (args.get("commit_script") or any(
            isinstance(m, dict) and (m.get("url") or m.get("endpoint")) for m in args.get("external_mutations") or []
        )):
            governor.guard_block_count += 1
            return _ToolOutcome(
                obs=(
                    "BLOCKED (GUI TASK, SCREEN ONLY): changes must be clicked on screen with `gui_act_commit`. "
                    "Submit only `outputs` here."
                ),
                had_error=True,
                guard_blocked=True,
            )
        follow_up = ls.gate_approved and not ls.pending_mutations()
        mutations = args.get("external_mutations") or []
        mutations_file = str(args.get("mutations_file") or "").strip()
        if mutations_file and not mutations:
            raw = await exec_safe(env, f"cat {shlex.quote(mutations_file)}", timeout_sec=10)
            try:
                mutations = json.loads(raw.stdout or "")
            except ValueError:
                mutations = None
            if not isinstance(mutations, list) or not all(isinstance(m, dict) for m in mutations):
                return _ToolOutcome(
                    obs=f"ERROR: `{mutations_file}` must be a JSON list of changes. Let the solver write it, then submit again. Nothing was sent.",
                    had_error=True,
                )
        if follow_up:
            # Some changes only become possible after an earlier one, such as the lines of an order that had to be created first.
            mutations = new_changes(mutations, ls.sent_changes)
            if not mutations or not ls.sent_changes:
                return _ToolOutcome(
                    obs=(
                        "Stage 2 already APPROVED and committed, and this plan holds no new change. Verify readback if needed and call "
                        "`finish_task`. If a record you created is still incomplete, submit only the missing changes in `external_mutations`."
                    ),
                    had_error=False,
                    exit_code=0,
                )
        unseen: list[str] = []
        if mutations and not ls.manifest.is_gui:
            unseen = await unseen_values(env, mutations, normalise("\n".join([ls.instruction, *ls.seen_text])), ls.manifest.input_dirs)
            if unseen and not ls.values_warned:
                ls.values_warned = True
                return _ToolOutcome(
                    obs=(
                        "NOT SENT. These values in your changes occur nowhere in the task's data, your scripts or their output: "
                        f"{json.dumps(unseen[:12], ensure_ascii=False)}. They were probably retyped from memory. Look each one up in the "
                        "source, let the solver write the changes to `/tmp/work/mutations.json`, and submit with `mutations_file`. "
                        "If you computed a value yourself, print the calculation first."
                    ),
                    had_error=True,
                )
        plan = {
            "outputs": args.get("outputs") or (ls.approved_outputs if follow_up else []),
            "external_mutations": mutations,
            "commit_script": "" if follow_up else str(args.get("commit_script") or "").strip(),
            "policy_checklist": args.get("policy_checklist", []),
            "processed_item_ids": args.get("processed_item_ids", []),
            "verification_summary": str(args.get("verification_summary", "")),
            "solver_path": str(args.get("solver_path") or ls.last_solver_path),
            "readback_urls": list(args.get("readback_urls") or []),
        }
        if follow_up:
            plan["already_sent"] = list(ls.sent_changes)
        ls.plan_submitted = True
        ls.plan_had_mutations = ls.plan_had_mutations or bool(plan["external_mutations"] or plan["commit_script"])
        await upload_text(env, "/tmp/work/action_plan.json", json.dumps(plan, ensure_ascii=False, indent=2))
        t0 = time.monotonic()
        recheck_output = await ls.recheck_task if ls.recheck_task is not None else ""  # ends by its own time limit
        governor.record_stage_latency("recheck_wait", time.monotonic() - t0)
        t0 = time.monotonic()
        verdict, critic_id = await gate.verify_batch_plan(
            env=env,
            instruction=ls.instruction,
            state=memory.state,
            action_plan=plan,
            is_gui=ls.manifest.is_gui,
            case_verify_checks=ls.case_verify_checks,
            is_biz_http=(ls.manifest.topology == "BIZ_HTTP"),
            solver_output=ls.last_solver_output,
            require_critic=ls.route.require_stage5_critic,
            input_dirs=ls.manifest.input_dirs,
            correction_trace=ls.correction_trace,
            recheck_output=recheck_output,
            unseen_values=unseen,
            parent_step_id=ls.current_parent_step_id,
            parent_tool_call_id=ls.current_tool_call_id,
        )
        governor.record_stage_latency("gate", time.monotonic() - t0)

        if verdict.verdict == "APPROVE":
            ls.gate_approved = True
            ls.approved_external_mutations = list(plan.get("external_mutations") or [])
            ls.approved_outputs = list(plan.get("outputs") or [])
            ls.approved_readback_urls = list(plan.get("readback_urls") or [])
            ls.rejected_staged_hashes.clear()

            # Stage 3: Transactional, idempotent commit execution via /tmp/work/commit_exec.py!
            t_exec = time.monotonic()
            er = await exec_safe(
                env,
                "python3 /tmp/work/commit_exec.py execute --plan /tmp/work/action_plan.json",
                timeout_sec=max(10, min(150, int(governor.remaining_sec() - 10.0))),
            )
            governor.record_stage_latency("commit_exec", time.monotonic() - t_exec)
            exec_data = extract_last_json_object(er.stdout or "") or {}
            ls.committed_changes = max(ls.committed_changes, int(exec_data.get("ledger_committed_count") or 0))

            has_executable_muts = any(
                isinstance(m, dict) and str(m.get("url") or m.get("endpoint") or "").strip().startswith(("http://", "https://"))
                for m in ls.approved_external_mutations
            )
            has_script = bool(plan.get("commit_script"))
            has_descriptive_only_muts = bool(ls.approved_external_mutations) and not has_executable_muts and not has_script

            if er.return_code == 0 and exec_data.get("ok") and not has_descriptive_only_muts:
                # Commit succeeded cleanly -> AUTO-RELOCK commit_mode to readonly so duplicate sends are IMPOSSIBLE!
                ls.mutation_batch_ran = True
                ls.sent_changes.extend(m for m in ls.approved_external_mutations if isinstance(m, dict))
                ls.commit_mode = "readonly"
                memory.invalidate_read_cache(None, input_dirs=ls.manifest.input_dirs)
                return _ToolOutcome(
                    obs=(
                        f"PRE-COMMIT GATE: APPROVE (critic={critic_id}).\n"
                        f"STAGE 3 TRANSACTIONAL COMMIT SUCCEEDED (commit_mode auto-relocked to readonly; DO NOT re-send them):\n"
                        f"{json.dumps(exec_data, ensure_ascii=False)[:3000]}\n"
                        "Verify mutated state via GET. If a record you created still lacks something the task asks for, such as its lines, submit ONLY "
                        "those further changes with `submit_action_plan`. Then call `finish_task`."
                    ),
                    is_mutation=True,
                    exit_code=0,
                )

            # Fallback: if descriptive-only mutations or commit_exec hit a partial error, unlock `full_commit` for `v-pro`.
            ls.commit_mode = "full_commit"
            ls.mutation_batch_ran = False
            ls.single_mutation_calls = 0
            return _ToolOutcome(
                obs=(
                    f"PRE-COMMIT GATE: APPROVE (critic={critic_id}). commit_mode=full_commit unlocked.\n"
                    f"commit_exec report (rc={er.return_code}): {json.dumps(exec_data, ensure_ascii=False)[:2500] or (er.stderr or er.stdout or '')[:1000]}\n"
                    "Inspect which items already committed in `/tmp/work/commit_ledger.json`, complete ONLY remaining un-executed "
                    "deliverables/mutations once, verify via GET, then call `finish_task`."
                ),
                is_mutation=True,
                had_error=(er.return_code != 0),
                exit_code=er.return_code,
            )

        if follow_up:
            # The first plan stands and its files stay valid; only this addition was refused.
            return _ToolOutcome(
                obs=(
                    f"FOLLOW-UP CHANGES NOT SENT (critic={critic_id}): {verdict.defect} {verdict.fix_hint}\n"
                    "Correct only these changes and submit them again, or call `finish_task` and say what is still missing."
                ),
                had_error=True,
            )

        # REJECTED: snapshot staged hashes so stale outputs are never promoted.
        rejected_snap = getattr(gate, "last_staged_hashes", None) or {}
        if not rejected_snap:
            rejected_snap = await hash_staged_dir(env)
        if rejected_snap:
            ls.rejected_staged_hashes.update(rejected_snap)

        can_retry = governor.can_retry_gate()
        if can_retry:
            governor.consume_gate_retry()
        ls.correction_trace.append({
            "attempt": governor.gate_retries,
            "failure_layer": verdict.failure_layer,
            "defect": verdict.defect[:500],
            "fix_hint": verdict.fix_hint[:400],
            "critic": critic_id,
        })
        try:
            await upload_text(
                env,
                "/tmp/work/correction_trace.json",
                json.dumps(ls.correction_trace, ensure_ascii=False, indent=2),
            )
        except Exception:
            pass
        rec = router.decide_gate_recovery(verdict, manifest=ls.manifest, can_retry=can_retry, critic_id=critic_id)
        governor.record_decision(
            "gate_recovery",
            {
                "action": rec.action,
                "target_tier": rec.target_tier,
                "effort": rec.reasoning_effort,
                "failure_layer": verdict.failure_layer,
                "critic": critic_id,
            },
        )
        if can_retry:
            ls.active_recovery = rec
            ls.recovery_turns_left = 2 if rec.action in ("REPLAN_POLICY", "RE_EXTRACT") else 1
            obs = rec.notice or f"PRE-COMMIT GATE: REJECT ({verdict.failure_layer}, critic={critic_id}): {verdict.defect}"
        else:
            ls.commit_mode = "safe_output_only"
            obs = (
                f"PRE-COMMIT GATE EXHAUSTED (critic={critic_id}). Defect: {verdict.defect}. "
                "Entering commit_mode=safe_output_only: you may write ONLY verified `/app/output/` files; "
                "outbound HTTP/POST/mail mutations remain BLOCKED. Summarize honestly and call `finish_task`."
            )
        return _ToolOutcome(
            obs=obs,
            is_mutation=True,
            had_error=True,
            had_semantic_error=(verdict.failure_layer in ("POLICY_SOLVER", "EXTRACTION")),
        )

    async def _exec_gui_tool(
        self,
        *,
        env: BaseEnvironment,
        dispatcher: ModelDispatcher,
        gui_engine: GUIEngine,
        governor: BudgetAndTimeGovernor,
        memory: MemoryAndLivelockPlane,
        ls: _LoopState,
        fn_name: str,
        args: dict[str, Any],
    ) -> _ToolOutcome:
        memory.add_screen_note(str(args.get("screen_notes") or ""))
        if fn_name == "gui_observe":
            t0 = time.monotonic()
            data = await gui_engine.capture(env)
            governor.record_stage_latency("gui", time.monotonic() - t0)
            b64 = data.pop("annotated_b64", None)
            frame = (f"GUI frame {data.get('frame_id', '')} ({data.get('width')}x{data.get('height')}, hash={data.get('screen_hash', '')}).", b64) if b64 else None
            return _ToolOutcome(obs=json.dumps(data, ensure_ascii=False), screen_hash=data.get("screen_hash"), gui_frame=frame)

        if fn_name == "gui_capture_sweep":
            t0 = time.monotonic()
            data = await gui_engine.capture_sweep(
                env,
                steps=int(args.get("steps", 4) or 4),
                key=str(args.get("key", "pagedown") or "pagedown"),
                scroll_dy=int(args.get("scroll_dy", 0) or 0),
                x=int(args["x"]) if args.get("x") is not None else None,
                y=int(args["y"]) if args.get("y") is not None else None,
                rotate_deg=int(args.get("rotate_deg", 0) or 0),
            )
            governor.record_stage_latency("gui", time.monotonic() - t0)
            raw_frames = list(data.get("frames") or [])
            summary_frames: list[dict[str, Any]] = []
            attached_frames: list[tuple[str, str]] = []
            for idx, fr in enumerate(raw_frames, start=1):
                if not isinstance(fr, dict):
                    continue
                b64 = fr.pop("annotated_b64", None)
                summary_frames.append({k: v for k, v in fr.items() if k != "annotated_b64"})
                if b64 and len(attached_frames) < 4:
                    attached_frames.append((
                        f"Sweep frame {idx}/{len(raw_frames)} ({fr.get('frame_id', '')}, {fr.get('width')}x{fr.get('height')}, diff_pct={fr.get('diff_pct')}, rot={data.get('rotate_deg', 0)}).",
                        str(b64),
                    ))
            out_meta = {k: v for k, v in data.items() if k != "frames"}
            out_meta["frames"] = summary_frames
            last_hash = summary_frames[-1].get("screen_hash") if summary_frames else None
            return _ToolOutcome(
                obs=json.dumps(out_meta, ensure_ascii=False),
                had_error=not bool(data.get("ok", False)),
                screen_hash=last_hash,
                gui_frames=attached_frames,
            )

        if fn_name == "gui_crop_zoom":
            t0 = time.monotonic()
            box = str(args.get("box", ""))
            crp = await gui_engine.crop_zoom(env, box)
            crop_b64 = crp.get("crop_b64")
            if not crop_b64:
                return _ToolOutcome(obs=json.dumps(crp, ensure_ascii=False), had_error=True)
            use_pro = bool(args.get("use_pro", True))
            cache_key = (f"gui_crop:{gui_engine.last_screen_hash}", 1, box.strip(), use_pro, str(args.get("question", "")).strip())
            cached = memory.lookup_vision_cache(cache_key)
            if cached is not None:
                governor.record_stage_latency("gui", time.monotonic() - t0)
                return _ToolOutcome(obs=cached)
            tier = "v-pro" if use_pro else "v-flash"
            crop_msgs = [
                {"role": "system", "content": "Inspect the 1:1 GUI crop accurately (digits, dates, stamps, signatures, checkmarks, button coordinates from absolute ruler)."},
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{crop_b64}"}},
                        {"type": "text", "text": str(args.get("question", "Describe details and exact control coordinates in this crop."))},
                    ],
                },
            ]
            try:
                res = await dispatcher.complete(
                    tier=tier,
                    messages=crop_msgs,
                    reasoning_effort="medium" if tier == "v-pro" else None,
                    max_tokens=4096 if tier == "v-pro" else 1536,
                    log_subcall_stage="gui_crop_zoom",
                    parent_step_id=ls.current_parent_step_id,
                    parent_tool_call_id=ls.current_tool_call_id,
                )
            except openai.BadRequestError as exc:
                if tier == "v-pro":
                    try:
                        res = await dispatcher.complete(
                            tier="v-swift",
                            messages=crop_msgs,
                            reasoning_effort=None,
                            max_tokens=1536,
                            log_subcall_stage="gui_crop_zoom_fallback",
                            parent_step_id=ls.current_parent_step_id,
                            parent_tool_call_id=ls.current_tool_call_id,
                        )
                    except Exception as exc2:
                        governor.record_stage_latency("gui", time.monotonic() - t0)
                        return _ToolOutcome(obs=f"ERROR: gui_crop_zoom blocked ({str(exc)[:160]}; fallback={str(exc2)[:100]})", had_error=True)
                else:
                    governor.record_stage_latency("gui", time.monotonic() - t0)
                    return _ToolOutcome(obs=f"ERROR: gui_crop_zoom blocked ({str(exc)[:180]})", had_error=True)
            out = f"[{res.model} resp={res.response_id} box={box}]\n{res.content}"
            memory.add_screen_note(f"zoom {box}: {res.content}")
            memory.store_vision_cache(cache_key, out)
            governor.record_stage_latency("gui", time.monotonic() - t0)
            return _ToolOutcome(obs=out)

        if fn_name == "gui_act_reversible":
            t0 = time.monotonic()
            res = await gui_engine.act_reversible(
                env=env,
                ops=list(args.get("ops") or []),
                intent_text=str(args.get("intent_text", "")),
                target_description=args.get("target_description"),
                clicks_on=args.get("clicks_on"),
                parent_step_id=ls.current_parent_step_id,
                parent_tool_call_id=ls.current_tool_call_id,
            )
            governor.record_stage_latency("gui", time.monotonic() - t0)
            frame = None
            if gui_engine.last_annotated_b64 and not res.get("blocked"):
                frame = (f"Updated GUI frame after reversible op (diff_pct={res.get('diff_pct')}).", gui_engine.last_annotated_b64)
            return _ToolOutcome(
                obs=json.dumps(res, ensure_ascii=False),
                had_error=not bool(res.get("ok", False)),
                guard_blocked=bool(res.get("blocked", False)),
                screen_hash=res.get("screen_hash"),
                gui_frame=frame,
            )

        t0 = time.monotonic()
        item_id_arg = str(args.get("item_id", ""))
        raw_x = args.get("x")
        raw_y = args.get("y")
        res_commit, gv, critic_id = await gui_engine.act_commit(
            env=env,
            instruction=ls.instruction,
            item_id=item_id_arg,
            target_description=str(args.get("target_description", "")),
            scope_attributes=dict(args.get("scope_attributes") or {}),
            evidence_summary=str(args.get("evidence_summary", "")),
            reason_code=args.get("reason_code"),
            crop_box=args.get("crop_box"),
            box_id=args.get("box_id"),
            x=int(raw_x) if raw_x is not None else None,
            y=int(raw_y) if raw_y is not None else None,
            extra_ops_after_click=args.get("extra_ops_after_click"),
            recommit=bool(args.get("recommit", False)),
            parent_step_id=ls.current_parent_step_id,
            parent_tool_call_id=ls.current_tool_call_id,
        )
        governor.record_stage_latency("gui", time.monotonic() - t0)
        ok = bool(res_commit.get("ok", False))
        if ok:
            ls.committed_changes += 1
        frame = (
            (f"Updated GUI frame after COMMIT on {item_id_arg} (diff_pct={res_commit.get('diff_pct')}).", gui_engine.last_annotated_b64)
            if "clicked_xy" in res_commit and gui_engine.last_annotated_b64
            else None
        )
        return _ToolOutcome(
            obs=f"[critic={critic_id}]\n" + json.dumps(res_commit, ensure_ascii=False),
            is_mutation=ok,
            had_error=not ok,
            had_semantic_error=(not ok and gv.verdict != "APPROVE" and gv.failure_layer not in ("GUI_GROUNDING", "FORMAT")),
            screen_hash=res_commit.get("screen_hash"),
            gui_frame=frame,
        )

    @staticmethod
    def _milestone_notice(ls: _LoopState, governor: BudgetAndTimeGovernor) -> str | None:
        """One-time pacing reminders. In batch b0001 the median first submission came at 441 s of 600 s."""
        if ls.gate_approved:
            return None
        scale = governor.timeout_sec / 600.0
        elapsed = governor.elapsed_sec()
        if ls.manifest.is_gui:
            if elapsed >= 200.0 * scale and ls.committed_changes == 0 and "gui_commit" not in ls.milestones_sent:
                ls.milestones_sent.add("gui_commit")
                return (
                    f"TIME CHECK ({elapsed:.0f}s used): no item is committed yet. Decide the items you have already read and "
                    "commit them now with `gui_act_commit`, one by one, before reading further items."
                )
            return None
        if elapsed >= 180.0 * scale and not ls.solver_started and "solver" not in ls.milestones_sent:
            ls.milestones_sent.add("solver")
            return (
                f"TIME CHECK ({elapsed:.0f}s used): `/tmp/work/solver.py` does not exist yet. Write it in this turn from what you "
                "have; read missing inputs inside the script instead of printing them first."
            )
        if 250.0 * scale <= elapsed < 290.0 * scale and not ls.solver_started and "solver_late" not in ls.milestones_sent:
            ls.milestones_sent.add("solver_late")
            return (
                f"TIME CHECK ({elapsed:.0f}s used): still no `/tmp/work/solver.py`. Stop inspecting inputs. A value that two readings "
                "agree on is settled. Write the solver in this turn."
            )
        if elapsed >= 290.0 * scale and not ls.plan_submitted and "submit" not in ls.milestones_sent:
            ls.milestones_sent.add("submit")
            return (
                f"TIME CHECK ({elapsed:.0f}s used): no plan has been submitted. Run the solver, fix only blocking defects, "
                "and call `submit_action_plan` within the next two turns."
            )
        if elapsed >= 420.0 * scale and ls.change_missing() and "unsent" not in ls.milestones_sent:
            ls.milestones_sent.add("unsent")
            return (
                f"TIME CHECK ({elapsed:.0f}s used): the emails/updates this task asks for have NOT been sent. If the solver already prints "
                "correct results, do not polish it: stage the files and call `submit_action_plan` with `external_mutations` now "
                "(several tool calls may go in one turn)."
            )
        return None

    @staticmethod
    def _completion_status(ls: _LoopState, *, audit_passed: bool) -> str:
        """What was actually done, as opposed to whether output files exist."""
        if ls.committed_changes > 0:
            return "change_recorded" if audit_passed else "change_recorded_output_incomplete"
        if ls.change_missing():
            return "no_change_declared" if (ls.gate_approved and not ls.plan_had_mutations) else "no_change_made"
        return "output_only" if audit_passed else "incomplete"

    async def _check_finish_allowed(
        self,
        *,
        env: BaseEnvironment,
        memory: MemoryAndLivelockPlane,
        governor: BudgetAndTimeGovernor,
        ls: _LoopState,
    ) -> str | None:
        """Hard completion gate preventing premature exits (e.g., 0 GUI clicks or pending mutations)."""
        if ls.change_missing() and not ls.manifest.is_gui and not ls.no_change_warned and governor.remaining_sec() >= 45.0:
            ls.no_change_warned = True
            return (
                "BLOCKED (NOTHING CHANGED YET): no email, update or approval has been recorded in the live system. Re-read the TASK "
                "INSTRUCTION. If it asks for any change, call `submit_action_plan` with `external_mutations` (or `commit_script`) now. "
                "If it truly asks for none, call `finish_task` again and say so in the summary."
            )
        if ls.finish_warned or governor.remaining_sec() < 35.0 or ls.finalize_grace_used:
            return None

        if ls.manifest.is_gui:
            committed = [k for k, v in (memory.state.get("items_status") or {}).items() if v == "COMMITTED"]
            scope_map = memory.state.get("gui_scope_manifest") or {}
            pending_in_scope = [
                str(k)
                for k, v in scope_map.items()
                if isinstance(v, dict)
                and v.get("in_scope") is True
                and str(v.get("status", "")).upper() not in ("COMMITTED", "COMMITTED_VERIFIED", "DONE")
                and str(k) not in committed
            ]
            if pending_in_scope:
                ls.finish_warned = True
                return (
                    f"BLOCKED (GUI COMPLETION GATE): In-scope item(s) still PENDING: {pending_in_scope}. "
                    "Execute `gui_act_commit` on every pending in-scope item and confirm on-screen change before calling `finish_task`."
                )
            if not committed and not instruction_is_read_only(ls.instruction):
                ls.finish_warned = True
                return (
                    "BLOCKED (GUI COMPLETION GATE): Zero `gui_act_commit` actions have succeeded on this interactive GUI task. "
                    "You MUST click the in-app Approve/Reject/Save/Submit controls on screen and confirm visual change before calling `finish_task`."
                )
            return None

        if ls.pending_mutations():
            ls.finish_warned = True
            return (
                f"BLOCKED: Approved action_plan still has unexecuted external_mutations "
                f"(single_calls={ls.single_mutation_calls}, batch_ran={ls.mutation_batch_ran}). "
                "Check `/tmp/work/commit_ledger.json`, finish ONLY remaining mutations once, then call `finish_task`."
            )

        if ls.manifest.requires_output_files and not ls.gate_approved:
            try:
                chk = await exec_safe(
                    env, "python3 -c \"import pathlib; p=pathlib.Path('/app/output'); print('NONEMPTY' if p.is_dir() and any(p.rglob('*')) else 'EMPTY')\"",
                    timeout_sec=10,
                )
                if (chk.stdout or "").strip() == "EMPTY":
                    ls.finish_warned = True
                    return (
                        "BLOCKED (OUTPUT GATE): `/app/output/` is empty and `submit_action_plan` has not been approved yet. "
                        "Stage deliverables in `/tmp/work/staged_output/` and call `submit_action_plan` first."
                    )
            except Exception:
                pass
        return None

    async def _run_stage4(
        self,
        *,
        environment: BaseEnvironment,
        instruction: str,
        ls: _LoopState,
        governor: BudgetAndTimeGovernor,
        trajectory: TrajectoryLogger,
        dispatcher: ModelDispatcher,
    ) -> None:
        """Promote verified files, audit them, repair once if time allows, and record the real outcome."""
        # Stage 4: Honest Post-Audit
        # - Always promote Gate-approved outputs.
        # - If wall-clock expired BEFORE Gate was ever called (ZERO Gate rejections), safely promote
        #   expected-path, sanity-verified staged deliverables to an empty /app/output/ (never promotes
        #   Gate-rejected hashes, scratch files, or sentinel/broken outputs, and never sends HTTP mutations).
        allowed_names = [
            p
            for p in (
                str(item.get("path", "") if isinstance(item, dict) else item).strip()
                for item in ls.approved_outputs
            )
            if p
        ]
        unrejected_timeout_rescue = (
            (not ls.gate_approved)
            and (not ls.rejected_staged_hashes)
            and ls.manifest.requires_output_files
        )
        if unrejected_timeout_rescue and not allowed_names:
            allowed_names = extract_expected_output_paths(instruction) + extract_expected_output_dirs(instruction)
        promoted = await promote_staged_outputs_if_needed(
            environment,
            allow_auto_promote=(
                (ls.gate_approved or unrejected_timeout_rescue)
                and ls.manifest.requires_output_files
            ),
            allowed_paths=allowed_names or None,
            rejected_hashes=ls.rejected_staged_hashes or None,
        )
        if not promoted and ls.rejected_staged_hashes and ls.manifest.requires_output_files:
            # Out of time with only reviewer-rejected files: a file that may be wrong can still earn partial
            # credit, an empty folder cannot. This writes files only and never sends a change.
            promoted = await promote_staged_outputs_if_needed(
                environment,
                allow_auto_promote=True,
                allowed_paths=allowed_names or extract_expected_output_paths(instruction) + extract_expected_output_dirs(instruction) or None,
            )
            if promoted:
                trajectory.add_message_step(
                    source="system",
                    message="Stage 4: saved files that the reviewer had rejected (UNVERIFIED, last resort).",
                    extra={"stage": "promote_unverified"},
                )
        if promoted:
            trajectory.add_message_step(
                source="system",
                message=f"Stage 4 Promote Approved Outputs: copied {len(promoted)} file(s) to /app/output/.",
                extra={"stage": "auto_promote", "promoted_count": len(promoted)},
            )

        allow_empty = not ls.manifest.requires_output_files
        _ta = time.monotonic()
        audit_report = await run_post_audit(
            environment,
            allow_empty_output=allow_empty,
            instruction=instruction,
        )
        readback_urls = list(ls.approved_readback_urls or ls.manifest.instruction_urls[:4])
        audit_report = await verify_post_commit_readback(
            environment,
            topology=ls.manifest.topology,
            audit_report=audit_report,
            readback_urls=readback_urls if ls.manifest.topology == "BIZ_HTTP" else None,
        )
        if not audit_report.passed and audit_report.input_intact_ok is True and governor.remaining_sec() >= 45.0:
            repaired_ok, audit_report, repair_note = await run_bounded_repair(
                env=environment,
                dispatcher=dispatcher,
                governor=governor,
                instruction=instruction,
                audit_report=audit_report,
                input_dirs=ls.manifest.input_dirs,
                input_write_re=ls.input_write_re,
                allow_empty_output=allow_empty,
                capabilities=ls.manifest.capabilities,
                correction_trace=ls.correction_trace,
            )
            trajectory.add_message_step(
                source="system",
                message=f"Stage 4 Bounded Repair: passed={repaired_ok}, note={repair_note}",
                extra={"stage": "post_audit_repair", "passed": repaired_ok},
            )
        governor.record_stage_latency("post_audit", time.monotonic() - _ta)

        governor.completion = self._completion_status(ls, audit_passed=audit_report.passed)
        trajectory.add_message_step(
            source="system",
            message=(
                f"Stage 4 Post-Audit: files_ok={audit_report.passed}, completion={governor.completion}, "
                f"changes={ls.committed_changes}, input_intact={audit_report.input_intact_ok}, "
                f"readback_ok={audit_report.readback_ok}, issues={audit_report.issues}, outputs={len(audit_report.output_files)}"
            ),
            extra={
                "stage": "post_audit",
                **audit_report.to_dict(),
                "completion": governor.completion,
                "committed_changes": ls.committed_changes,
            },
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
        profile = detect_profile()
        timeout_sec = float(os.environ.get("VNPT_TASK_TIMEOUT_SEC", "600.0") or 600.0)
        debug_artifacts = bool(getattr(self.options, "debug_artifacts", False))

        governor = BudgetAndTimeGovernor(timeout_sec=timeout_sec)
        trajectory = TrajectoryLogger(
            logs_dir=self.logs_dir,
            agent_name=self.name(),
            agent_version=self.version(),
            default_model=default_model,
            session_id=self.session_id,
            api_key=api_key,
        )
        dispatcher = ModelDispatcher(
            base_url=base_url,
            api_key=api_key,
            default_model_id=default_model,
            governor=governor,
            context=context,
            trajectory=trajectory,
        )
        if dispatcher.tier_collapse_warning:
            trajectory.add_message_step(
                source="system",
                message=f"TIER_COLLAPSE_WARNING: {dispatcher.tier_collapse_warning}",
                extra={"stage": "tier_warning"},
            )

        memory = MemoryAndLivelockPlane(window_turns=12)
        retriever = CasebankRetriever()
        router = DecisionRouter(governor=governor, retriever=retriever)
        gate = PreCommitGate(dispatcher, governor)
        gui_engine = GUIEngine(dispatcher=dispatcher, governor=governor, memory=memory, gate=gate)

        trajectory.add_message_step(source="user", message=instruction)

        pending_notice: str | None = None
        prev_livelock_alert: str | None = None
        consecutive_errors = 0
        consecutive_semantic_errors = 0
        overflow_retries_this_turn = 0
        last_tool_name = ""
        raw_history: list[dict[str, Any]] = []
        max_steps = 45

        try:
            _t0 = time.monotonic()
            manifest = await run_prober(environment, instruction)
            memory.is_gui = manifest.is_gui
            governor.record_stage_latency("probe", time.monotonic() - _t0)
            input_write_re = build_input_write_re(manifest.input_dirs)
            await memory.sync_state_to_container(environment)

            _tr0 = time.monotonic()
            route, case_cards = router.route_initial(instruction, manifest)
            governor.record_stage_latency("decision_route", time.monotonic() - _tr0)
            governor.rollout_config = {
                "version": self.version(),
                "code_sha": code_fingerprint(),
                "rate_profile": profile.name,
                "topology": manifest.topology,
                "task_type": route.task_type,
                "difficulty": route.difficulty,
                "max_tokens_budget": governor.max_tokens_budget,
                "case_cards": [c.id for c in case_cards],
                "models": dict(dispatcher.models),
            }
            governor.record_decision("initial_route", route.model_dump())

            ls = _LoopState(
                instruction=instruction,
                manifest=manifest,
                route=route,
                input_write_re=input_write_re,
                case_verify_checks=retriever.collect_verify_checks(case_cards),
            )

            system_prompt = build_system_prompt(case_cards, manifest, route=route)
            pinned_task_block = format_manifest_block(instruction, manifest)

            static_tools = build_base_tools(manifest.is_gui)
            trajectory.tool_definitions = static_tools

            trajectory.add_message_step(
                source="system",
                message=(
                    f"Stage 0 Probe & Route (v6 Pro-First): topology={manifest.topology}, readiness_ok={manifest.readiness_ok}, "
                    f"task_type={route.task_type}, difficulty={route.difficulty}, default_effort={route.default_effort}, "
                    f"input_dirs={manifest.input_dirs}, inputs={manifest.input_hash_count}, scanned_pdfs={len(manifest.scanned_pdfs)}, "
                    f"requires_output_files={manifest.requires_output_files}, case_cards={[c.id for c in case_cards]}"
                    + (f", probe_error={manifest.probe_error}" if manifest.probe_error else "")
                ),
                extra={
                    "stage": "probe_and_route",
                    "topology": manifest.topology,
                    "readiness_ok": manifest.readiness_ok,
                    "probe_error": manifest.probe_error,
                    "case_card_ids": [c.id for c in case_cards],
                },
            )

            rejected_requests = 0
            try:
                while True:
                    pending_mutations = ls.pending_mutations()
                    step_cap = max_steps + 5 if (ls.commit_unlocked and pending_mutations and governor.remaining_sec() > 25.0) else max_steps
                    if ls.step_idx >= step_cap:
                        governor.termination_reason = "max_steps"
                        break

                    hard_livelock_turn = bool(prev_livelock_alert) and not str(prev_livelock_alert).startswith("BATCHING NUDGE")
                    active_livelock_count = governor.livelock_count if hard_livelock_turn else 0

                    phase = governor.phase()
                    force_finalize_signal = phase in ("FINALIZE", "EMERGENCY_FLUSH") or governor.token_budget_exceeded()
                    if force_finalize_signal:
                        governor.record_wall_clock_event(
                            "FINALIZE_SIGNAL",
                            f"phase={phase}, tokens={governor.total_tokens()}/{governor.max_tokens_budget}",
                        )
                        max_grace = 0 if (phase == "EMERGENCY_FLUSH" or governor.token_budget_exceeded() or governor.remaining_sec() < 25.0) else 5
                        if ls.finalize_grace_turns >= max_grace:
                            if ls.finalize_grace_used or max_grace == 0:
                                governor.termination_reason = f"{phase}_after_grace"
                                break
                        ls.finalize_grace_used = True
                        ls.finalize_grace_turns += 1
                        if ls.commit_mode == "readonly" and manifest.requires_output_files:
                            ls.commit_mode = "safe_output_only"
                        pending_notice = (
                            f"FINALIZE WRAP-UP ({ls.finalize_grace_turns}/{max(1, max_grace)}, {governor.remaining_sec():.0f}s left, commit_mode={ls.commit_mode}): "
                            "DO NOT run exploratory `ls`/`cat` commands! "
                            "If `/tmp/work/staged_output/` is verified (or mutations need committing) and >=30s remain, call `submit_action_plan` RIGHT NOW; "
                            "otherwise copy ONLY verified deliverables to `/app/output/` and call `finish_task` IMMEDIATELY."
                        )
                        if ls.change_missing() and not manifest.is_gui and governor.remaining_sec() >= 30.0:
                            pending_notice = (
                                f"FINALIZE ({governor.remaining_sec():.0f}s left): the emails/updates this task asks for have NOT been sent, and files alone "
                                "do not complete it. In THIS ONE turn: write any missing staged file, then call `submit_action_plan` with "
                                "`outputs` and structured `external_mutations` for every change you have already verified. No other commands."
                            )
                    else:
                        loop_recovery = router.decide_loop_recovery(
                            phase=phase,
                            livelock_alert=prev_livelock_alert,
                            consecutive_errors=consecutive_errors,
                            consecutive_semantic_errors=consecutive_semantic_errors,
                            commit_unlocked=ls.commit_unlocked,
                            step_idx=ls.step_idx,
                            max_steps=max_steps,
                            manifest=manifest,
                            pending_external_mutations=pending_mutations,
                            route=route,
                            livelock_count=active_livelock_count,
                        )
                        if loop_recovery is not None:
                            if loop_recovery.action == "FORCE_FINALIZE":
                                if not ls.finalize_grace_used:
                                    ls.finalize_grace_used = True
                                    if ls.commit_mode == "readonly" and manifest.requires_output_files:
                                        ls.commit_mode = "safe_output_only"
                                    pending_notice = loop_recovery.notice or "FINALIZE: wrap up and call finish_task."
                                else:
                                    governor.termination_reason = loop_recovery.reason
                                    break
                            else:
                                if loop_recovery.action == "ESCALATE_TIER" and ls.active_recovery is None:
                                    ls.active_recovery = loop_recovery
                                    ls.recovery_turns_left = 1
                                if loop_recovery.notice:
                                    if not pending_notice:
                                        pending_notice = loop_recovery.notice
                                    elif loop_recovery.notice not in pending_notice:
                                        pending_notice = f"{pending_notice}\n\n{loop_recovery.notice}"

                    milestone = self._milestone_notice(ls, governor)
                    if milestone:
                        pending_notice = f"{pending_notice}\n\n{milestone}" if pending_notice else milestone

                    tier, enable_thinking, effort = router.select_turn_tier(
                        route=route,
                        step_idx=ls.step_idx,
                        consecutive_errors=consecutive_errors,
                        consecutive_semantic_errors=consecutive_semantic_errors,
                        livelock_alert=prev_livelock_alert,
                        recovery_override=ls.active_recovery,
                        commit_mode=ls.commit_mode,
                        has_pending_mutations=pending_mutations,
                        gate_approved=ls.gate_approved,
                        livelock_count=active_livelock_count,
                        last_tool_name=last_tool_name,
                    )
                    if force_finalize_signal and tier == "v-pro":
                        effort = "low"
                    turn_max_tokens = (
                        20480
                        if effort == "xhigh"
                        else (16384 if effort == "medium" else (12288 if tier == "v-pro" else 4096))
                    )

                    messages = memory.build_messages(
                        system_prompt=system_prompt,
                        pinned_task_block=pinned_task_block,
                        raw_history=raw_history,
                        extra_notice=pending_notice,
                    )
                    # Pre-call 64K context guard (prevents HTTP 400 overflow loops proactively!).
                    for _shrink_try in range(4):
                        est_tokens = estimate_prompt_tokens(messages, tools=static_tools, max_tokens=turn_max_tokens)
                        if est_tokens <= 54_000:
                            break
                        if memory.window_turns > 2:
                            memory.window_turns = max(2, memory.window_turns - 2)
                            memory._force_compact = True
                        else:
                            truncate_newest_turn(raw_history, max_chars=3500)
                        messages = memory.build_messages(
                            system_prompt=system_prompt,
                            pinned_task_block=pinned_task_block,
                            raw_history=raw_history,
                            extra_notice=pending_notice,
                        )
                    approx_chars = estimate_prompt_chars(messages)
                    pending_notice = None
                    prev_livelock_alert = None
                    if ls.recovery_turns_left > 1:
                        ls.recovery_turns_left -= 1
                    else:
                        ls.recovery_turns_left = 0
                        ls.active_recovery = None

                    ls.step_idx += 1
                    try:
                        res = await dispatcher.complete(
                            tier=tier,
                            messages=messages,
                            tools=static_tools,
                            require_tool=False,
                            enable_thinking=enable_thinking,
                            reasoning_effort=effort,
                            max_tokens=turn_max_tokens,
                        )
                        overflow_retries_this_turn = 0
                    except _INFRA_PASSTHROUGH as exc:
                        # The dispatcher has already retried until the deadline. Only the public round re-runs a
                        # failed trial, so raise there when nothing would be lost; otherwise keep what exists.
                        if profile.rerun_on_infra_error and not (
                            await self._has_preservable_work(environment, memory, ls)
                        ):
                            raise
                        governor.termination_reason = "gateway_deadline_finalize"
                        trajectory.add_message_step(
                            source="system",
                            message=f"GATEWAY_DEADLINE_FINALIZE ({governor.elapsed_sec():.0f}s): saving completed work ({type(exc).__name__}: {str(exc)[:160]}).",
                            extra={"stage": "late_timeout_finalize"},
                        )
                        break
                    except (openai.BadRequestError, ValueError) as exc:
                        # A rejected request (content filter, bad argument) must not end the task. Shrink once, then stop.
                        rejected_requests += 1
                        trajectory.add_message_step(
                            source="system",
                            message=f"REQUEST_REJECTED {rejected_requests}/2: {type(exc).__name__}: {str(exc)[:200]}",
                            extra={"stage": "request_rejected"},
                        )
                        if rejected_requests >= 2:
                            governor.termination_reason = "request_rejected"
                            break
                        memory.window_turns = max(2, memory.window_turns - 4)
                        memory._force_compact = True
                        truncate_newest_turn(raw_history, max_chars=3000)
                        pending_notice = "The gateway rejected the last request, so older output was trimmed. Continue."
                        continue
                    except ContextOverflowError as exc:
                        governor.overflow_count += 1
                        overflow_retries_this_turn += 1
                        memory.window_turns = max(2, memory.window_turns - 2)
                        memory._force_compact = True
                        truncated = truncate_newest_turn(raw_history, max_chars=3000)
                        trajectory.add_message_step(
                            source="system",
                            message=f"CONTEXT_OVERFLOW retry={overflow_retries_this_turn}/{_MAX_OVERFLOW_RETRIES_PER_TURN}: window={memory.window_turns}, truncated={truncated}, err={str(exc)[:180]}",
                            extra={"stage": "context_overflow"},
                        )
                        if overflow_retries_this_turn > _MAX_OVERFLOW_RETRIES_PER_TURN:
                            governor.termination_reason = "context_overflow_breaker"
                            break
                        pending_notice = f"Context overflow recovered (window={memory.window_turns}). Proceed concisely."
                        consecutive_errors += 1
                        continue

                    clean_raw_msg = {k: v for k, v in res.raw_message_dict.items() if k != "reasoning_content"}
                    raw_history.append(clean_raw_msg)
                    stage_label = "post_commit" if ls.gate_approved else (ls.commit_mode if ls.commit_mode != "readonly" else "extract_solve")

                    parent_step_id = trajectory.begin_agent_step(
                        message=res.content,
                        model_name=res.model,
                        response_id=res.response_id,
                        stage=stage_label,
                        reasoning_content=res.reasoning_content,
                        reasoning_effort=res.reasoning_effort,
                        tool_calls=res.tool_calls or None,
                        prompt_tokens=res.prompt_tokens,
                        completion_tokens=res.completion_tokens,
                        cached_tokens=res.cached_tokens,
                        cognitive={"phase": phase, "livelock": False, "discarded": False},
                        operational={
                            "finish_reason": res.finish_reason,
                            "sampling_params": res.sampling_params,
                            "llm_latency_ms": res.llm_latency_ms,
                            "retry_sleep_ms": res.retry_sleep_ms,
                            "wall_clock_triggered": force_finalize_signal,
                        },
                        contextual={
                            "approx_prompt_chars": approx_chars,
                            "window_turns": memory.window_turns,
                            "commit_mode": ls.commit_mode,
                        },
                    )
                    governor.record_stage_usage(stage_label, res.prompt_tokens, res.completion_tokens, res.cached_tokens)

                    if not res.tool_calls:
                        trajectory.finish_agent_step(parent_step_id, tool_status="completed")
                        if ls.finalize_grace_used:
                            governor.termination_reason = "finalize_no_tool"
                            break
                        if not ls.gate_approved and governor.remaining_sec() > 75.0:
                            pending_notice = (
                                "No tool called. Continue solving, submit verified deliverables via `submit_action_plan` "
                                "(or complete GUI commits), and call `finish_task`."
                            )
                            raw_history.append({"role": "user", "content": pending_notice})
                            continue
                        governor.termination_reason = "no_tool_stop"
                        break

                    pending_gui_frames: list[tuple[str, str]] = []
                    step_had_error = False
                    step_had_semantic_error = False
                    livelock_hit: str | None = None

                    # Pre-execute parallel inspect_image batches concurrently (up to 2 in flight to avoid 429 storms).
                    inspect_tcs = [
                        tc for tc in res.tool_calls
                        if tc.get("name") == "inspect_image" and not tc.get("parse_error")
                        and not gui_engine.is_attached_frame(str((tc.get("arguments") or {}).get("path", "")))
                    ]
                    if len(inspect_tcs) >= 2:
                        _vis_sem = asyncio.Semaphore(2)

                        async def _pre_inspect(tc_item: dict[str, Any]) -> None:
                            a_item = tc_item["arguments"]
                            async with _vis_sem:
                                try:
                                    await self._run_inspect_image(
                                        env=environment,
                                        dispatcher=dispatcher,
                                        path=str(a_item.get("path", "")),
                                        question=str(a_item.get("question", "Describe all visible text, numbers, dates, stamps, and totals.")),
                                        box=str(a_item.get("box", "")),
                                        page=int(a_item.get("page", 1)),
                                        use_pro=bool(a_item.get("use_pro", True)),
                                        memory=memory,
                                        parent_step_id=parent_step_id,
                                        parent_tool_call_id=tc_item["id"],
                                    )
                                except Exception:
                                    pass

                        await asyncio.gather(*(_pre_inspect(tc_i) for tc_i in inspect_tcs))

                    for tc in res.tool_calls:
                        call_id = tc["id"]
                        fn_name = tc["name"]
                        last_tool_name = fn_name
                        args = tc["arguments"]
                        ls.current_parent_step_id = parent_step_id
                        ls.current_tool_call_id = call_id
                        t_tool = time.monotonic()

                        if tc.get("parse_error"):
                            outcome = _ToolOutcome(obs=f"ERROR: {tc['parse_error']}", had_error=True)
                        elif fn_name == "run_shell":
                            outcome = await self._exec_shell_tool(
                                env=environment,
                                memory=memory,
                                governor=governor,
                                ls=ls,
                                dispatcher=dispatcher,
                                cmd=str(args.get("command", "")),
                                timeout_sec=int(args.get("timeout_sec", 90) or 90),
                            )
                        elif fn_name in ("write_file", "patch_file"):
                            outcome = await self._exec_file_tool(
                                env=environment, memory=memory, governor=governor, ls=ls, fn_name=fn_name, args=args
                            )
                            then_run = str(args.get("then_run") or "").strip()
                            if then_run and not outcome.had_error:
                                written = outcome.obs
                                outcome = await self._exec_shell_tool(
                                    env=environment, memory=memory, governor=governor, ls=ls, dispatcher=dispatcher, cmd=then_run, timeout_sec=120
                                )
                                outcome.obs = f"{written}\n$ {then_run}\n{outcome.obs}"
                        elif fn_name == "inspect_image" and gui_engine.is_attached_frame(str(args.get("path", ""))) and not args.get("box"):
                            outcome = _ToolOutcome(
                                obs=(
                                    "This frame is already attached to your conversation: read it directly. "
                                    "For small text use `gui_crop_zoom` on a tight box."
                                )
                            )
                        elif fn_name == "inspect_image":
                            try:
                                vobs, _ = await self._run_inspect_image(
                                    env=environment,
                                    dispatcher=dispatcher,
                                    path=str(args.get("path", "")),
                                    question=str(args.get("question", "")),
                                    box=str(args.get("box", "")),
                                    page=int(args.get("page", 1) or 1),
                                    use_pro=bool(args.get("use_pro", True)),
                                    memory=memory,
                                    parent_step_id=parent_step_id,
                                    parent_tool_call_id=call_id,
                                )
                                outcome = _ToolOutcome(obs=vobs)
                            except ContextOverflowError as exc:
                                outcome = _ToolOutcome(obs=f"ERROR: Context overflow in inspect_image ({str(exc)[:180]})", had_error=True)
                            except Exception as exc:
                                outcome = _ToolOutcome(obs=f"ERROR: inspect_image failed ({type(exc).__name__}: {str(exc)[:200]})", had_error=True)
                        elif fn_name == "batch_inspect_documents":
                            try:
                                first_pg, max_pp = parse_pages(args.get("pages"), int(args.get("max_pages_per_pdf", 8) or 8))
                                bres = await run_batch_inspect_documents(
                                    env=environment,
                                    dispatcher=dispatcher,
                                    governor=governor,
                                    memory=memory,
                                    paths=list(args.get("paths") or []),
                                    extraction_prompt=str(args.get("question") or args.get("extraction_prompt") or "Extract key fields, dates, IDs, stamps, and totals."),
                                    max_pages_per_pdf=max_pp,
                                    first_page=first_pg,
                                    escalate_patterns=args.get("escalate_patterns"),
                                    escalate_pro=bool(args.get("escalate_pro", True)),
                                    parent_step_id=parent_step_id,
                                    parent_tool_call_id=call_id,
                                )
                                outcome = _ToolOutcome(obs=str(bres.get("summary") or json.dumps(bres, ensure_ascii=False)), had_error=not bool(bres.get("ok")))
                            except Exception as exc:
                                outcome = _ToolOutcome(obs=f"ERROR: batch_inspect_documents failed: {type(exc).__name__}: {exc}", had_error=True)
                        elif fn_name == "summarize_large_doc":
                            try:
                                outcome = await self._run_summarize_large_doc(
                                    env=environment,
                                    dispatcher=dispatcher,
                                    path=str(args.get("path", "")),
                                    question=str(args.get("question", "")),
                                    parent_step_id=parent_step_id,
                                    parent_tool_call_id=call_id,
                                )
                            except Exception as exc:
                                outcome = _ToolOutcome(obs=f"ERROR: summarize_large_doc failed: {type(exc).__name__}: {exc}", had_error=True)
                        elif fn_name == "load_bookmark":
                            bobs = await memory.load_bookmark(
                                environment,
                                bookmark_id=str(args.get("bookmark_id", "")),
                                start_line=int(args.get("start_line", 1)),
                                end_line=int(args.get("end_line", 120)),
                            )
                            outcome = _ToolOutcome(obs=bobs)
                        elif fn_name == "update_state":
                            sobs = memory.apply_delta(args)
                            await memory.sync_state_to_container(environment)
                            outcome = _ToolOutcome(obs=sobs, is_mutation=True)
                        elif fn_name == "submit_action_plan":
                            outcome = await self._exec_submit_plan_tool(
                                env=environment, gate=gate, router=router, governor=governor, memory=memory, ls=ls, args=args
                            )
                        elif manifest.is_gui and fn_name in ("gui_observe", "gui_capture_sweep", "gui_crop_zoom", "gui_act_reversible", "gui_act_commit"):
                            outcome = await self._exec_gui_tool(
                                env=environment, dispatcher=dispatcher, gui_engine=gui_engine, governor=governor, memory=memory, ls=ls, fn_name=fn_name, args=args
                            )
                        elif fn_name == "finish_task":
                            block_msg = await self._check_finish_allowed(
                                env=environment, memory=memory, governor=governor, ls=ls
                            )
                            if block_msg is not None:
                                outcome = _ToolOutcome(obs=block_msg, had_error=True, guard_blocked=True)
                            else:
                                ls.finished_by_agent = True
                                governor.termination_reason = "finish_task"
                                outcome = _ToolOutcome(obs=f"Finishing task. Summary: {args.get('summary', '')}", is_mutation=True, exit_code=0)
                        elif fn_name == "read_file":
                            # Graceful alias when v-pro reflexively invokes read_file (avoids a wasted unknown-tool turn).
                            rpath = str(args.get("path") or args.get("file_path") or "").strip()
                            if not rpath:
                                outcome = _ToolOutcome(obs="ERROR: read_file requires 'path' (or use run_shell).", had_error=True)
                            else:
                                s_line = max(1, int(args.get("start_line") or 1))
                                e_line = int(args.get("end_line") or (s_line + 199))
                                cmd_rf = f"sed -n '{s_line},{e_line}p' {shlex.quote(rpath)}"
                                outcome = await self._exec_shell_tool(
                                    env=environment, memory=memory, governor=governor, ls=ls, dispatcher=dispatcher, cmd=cmd_rf, timeout_sec=15
                                )
                        else:
                            outcome = _ToolOutcome(obs=f"ERROR: Unknown tool '{fn_name}'.", had_error=True)

                        tool_ms = int((time.monotonic() - t_tool) * 1000)
                        obs = outcome.obs
                        if fn_name != "submit_action_plan":  # a plan must not serve as evidence for its own values
                            ls.seen_text += [*leaf_strings(args), obs]
                        if outcome.had_error:
                            step_had_error = True
                            governor.tool_error_count += 1
                        if outcome.had_semantic_error:
                            step_had_semantic_error = True
                        if outcome.gui_frames:
                            pending_gui_frames = list(outcome.gui_frames)
                        elif outcome.gui_frame is not None:
                            pending_gui_frames = [outcome.gui_frame]

                        if not ls.finished_by_agent:
                            alert = memory.record_and_check(
                                tool_name=fn_name,
                                args=args,
                                output_text=obs,
                                screen_hash=outcome.screen_hash,
                                is_mutation=outcome.is_mutation,
                            )
                            if alert:
                                livelock_hit = alert
                                if not str(alert).startswith("BATCHING NUDGE"):
                                    governor.livelock_count += 1
                                obs = f"{obs}\n\n{alert}"

                        trajectory.append_step_observation(
                            parent_step_id,
                            call_id,
                            obs,
                            tool_latency_ms=tool_ms,
                            exit_code=outcome.exit_code,
                            guard_blocked=outcome.guard_blocked,
                        )
                        raw_history.append({"role": "tool", "tool_call_id": call_id, "content": obs})

                    ls.current_parent_step_id = None
                    ls.current_tool_call_id = None

                    if pending_gui_frames and not ls.finished_by_agent:
                        user_parts: list[dict[str, Any]] = []
                        for caption, frame_b64 in pending_gui_frames:
                            user_parts.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{frame_b64}"}})
                            user_parts.append({"type": "text", "text": caption})
                        raw_history.append({"role": "user", "content": user_parts})

                    consecutive_errors = (consecutive_errors + 1) if step_had_error else 0
                    consecutive_semantic_errors = (consecutive_semantic_errors + 1) if step_had_semantic_error else 0
                    if livelock_hit:
                        if not pending_notice:
                            pending_notice = livelock_hit
                        elif livelock_hit not in pending_notice:
                            pending_notice = f"{pending_notice}\n\n{livelock_hit}"
                        prev_livelock_alert = livelock_hit

                    trajectory.finish_agent_step(
                        parent_step_id,
                        cognitive={"livelock": bool(livelock_hit)},
                        tool_status="error" if step_had_error else "completed",
                    )

                    if ls.finished_by_agent:
                        break
            except BudgetExceededError:
                raise
            except _INFRA_PASSTHROUGH as exc:
                # Raised inside a tool. Only the public round re-runs a failed trial; otherwise keep what exists.
                if profile.rerun_on_infra_error and not await self._has_preservable_work(environment, memory, ls):
                    raise
                governor.termination_reason = "infra_error_finalize"
                trajectory.add_message_step(
                    source="system",
                    message=f"INFRA_ERROR_FINALIZE ({governor.elapsed_sec():.0f}s): {type(exc).__name__}: {str(exc)[:200]}",
                    extra={"stage": "infra_error_finalize"},
                )
            except Exception as exc:  # A harness fault must still reach Stage 4 and save finished work.
                governor.termination_reason = "loop_exception"
                trajectory.add_message_step(
                    source="system",
                    message=f"LOOP_EXCEPTION ({governor.elapsed_sec():.0f}s): {type(exc).__name__}: {str(exc)[:300]}",
                    extra={"stage": "loop_exception"},
                )

            if ls.recheck_task is not None and not ls.recheck_task.done():
                ls.recheck_task.cancel()

            # Stage 4 must end before Harbor's cutoff, or the whole trial is recorded as a timeout.
            try:
                await asyncio.wait_for(
                    self._run_stage4(
                        environment=environment, instruction=instruction, ls=ls, governor=governor,
                        trajectory=trajectory, dispatcher=dispatcher,
                    ),
                    timeout=max(5.0, governor.remaining_sec() - 4.0),
                )
            except Exception as exc:
                governor.completion = governor.completion or self._completion_status(ls, audit_passed=False)
                trajectory.add_message_step(
                    source="system",
                    message=f"Stage 4 did not finish: {type(exc).__name__}: {str(exc)[:200]}; completion={governor.completion}",
                    extra={"stage": "stage4_error"},
                )
            if debug_artifacts:
                await self._export_debug_artifacts(environment)

        except BudgetExceededError as exc:
            governor.termination_reason = "budget_exceeded"
            trajectory.add_message_step(
                source="system",
                message=f"BUDGET_EXCEEDED (non-retryable): {exc}",
                extra={"stage": "budget_exceeded"},
            )
            raise
        except _INFRA_PASSTHROUGH:
            governor.termination_reason = "infra_error"
            trajectory.add_message_step(
                source="system",
                message="Trial interrupted by gateway infrastructure error; propagating for Harbor retry.",
                extra={"stage": "infra_error"},
            )
            raise
        finally:
            governor.cache_hits = memory.cache_hits
            governor.dedup_hits = memory.dedup_hits
            if not governor.termination_reason:
                governor.termination_reason = "completed"
            trajectory.extra_final_metrics = governor.status_dict()
            governor.sync_context(context)
            trajectory.flush()
