"""VNPTTrack2Agent (v5.4): General, read-only guarded, ATIF-v1.8 compliant multi-modal harness."""

from __future__ import annotations

import inspect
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

from . import __version__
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
from .control_plane import guards as _guards
from .control_plane.guards import (
    CommitMode,
    READONLY_BLOCK_RE,
    build_input_write_re,
    check_file_patch,
    check_file_write,
    check_manual_xlsx_xml_hack,
    check_python_writes_to_prefix,
    check_shell_command,
)
from .control_plane.memory import (
    MemoryAndLivelockPlane,
    estimate_prompt_tokens,
    truncate_newest_turn,
)
from .control_plane.router import (
    DecisionRouter,
    MAX_MAIN_LOOP_PRO_RESCUES,
    PRO_RESCUE_MAX_TOKENS,
    RecoveryDecision,
    RouteDecision,
)
from .control_plane.tools import (
    build_base_tools,
    estimate_prompt_chars,
    suppress_binary_stdout,
)
from .control_plane.trajectory import TrajectoryLogger
from .stages.gui_engine import GUIEngine
from .stages.post_audit import (
    promote_staged_outputs_if_needed,
    run_bounded_repair,
    run_post_audit,
    verify_post_commit_readback,
)
from .stages.prober import EnvManifest, run_prober
from .stages.solver_compiler import PolicySolverCompiler
from .stages.verifier_gate import PreCommitGate, hash_staged_dir
from .stages.vision_batch import run_batch_inspect_documents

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
    r"open\([^)]*['\"][wa+x]|write_(?:text|bytes)|\.save\()",
    flags=re.I,
)

_MAX_OVERFLOW_RETRIES_PER_TURN = 2

_STAGED_SHELL_WRITE_RE = re.compile(
    r"("
    r">>?\s*['\"]?/tmp/work/(?:staged_output/[^\s;|&'\"]+|[^\s;|&'\"]*policy_solver[^\s;|&'\"]*\.py)"
    r"|\btee\b[^|;&\n]*/tmp/work/(?:staged_output/[^\s;|&'\"]+|[^\s;|&'\"]*policy_solver[^\s;|&'\"]*\.py)"
    r"|\b(?:cp|mv|install|rsync)\b[^|;&\n]+\s+['\"]?/tmp/work/staged_output(?:/|['\"\s]|$)"
    r")",
    flags=re.I,
)

_STAGE4_SOLVER_REDIRECT_MSG = (
    "REDIRECT (STAGE 4 POLICY SOLVER): On policy-governed tasks, staged deliverable generation under "
    "`/tmp/work/staged_output/` (or writing `*policy_solver*.py`) must run through "
    "`compile_policy_solver(task_summary=..., extracted_data_paths=[...])` first so `v-pro` enforces "
    "all policy rules and overrides. Finish saving raw structured JSON under `/tmp/work/extracted/`, "
    "then call `compile_policy_solver`."
)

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


def _is_cacheable_readonly_cmd(cmd: str) -> bool:
    stripped = (cmd or "").strip()
    return bool(stripped and not _NON_CACHEABLE_CMD_RE.search(stripped))


def _is_staged_output_solver_write(path: str, content: str) -> bool:
    fn = getattr(_guards, "is_staged_output_solver_write", None)
    if callable(fn):
        return bool(fn(path, content))
    norm = posixpath.normpath((path or "").strip())
    if norm == "/tmp/work/staged_output" or norm.startswith("/tmp/work/staged_output/"):
        return True
    base = posixpath.basename(norm).lower()
    if base.endswith(".py") and "policy_solver" in base:
        return True
    if base.endswith(".py") and "/tmp/work/staged_output" in (content or ""):
        hit = check_python_writes_to_prefix(content, "/tmp/work/staged_output")
        if hit and not any(tok in hit for tok in ("mkdir", "makedirs")):
            return True
    return False


def _is_staged_output_shell_write(cmd: str) -> bool:
    s = (cmd or "").strip()
    if not s:
        return False
    if _STAGED_SHELL_WRITE_RE.search(s):
        return True
    if "/tmp/work/staged_output" in s and re.search(r"\bpython3?\s+-c\b", s):
        try:
            tokens = shlex.split(s)
            for i, tok in enumerate(tokens[:-2]):
                if posixpath.basename(tok) in ("python", "python3") and tokens[i + 1] == "-c":
                    hit = check_python_writes_to_prefix(tokens[i + 2], "/tmp/work/staged_output")
                    if hit and not any(tok_m in hit for tok_m in ("mkdir", "makedirs")):
                        return True
        except ValueError:
            pass
    return False


class VNPTAgentOptions(AgentOptions):
    """User-facing Harbor options for VNPTTrack2Agent."""

    debug_artifacts: bool = Field(
        default=False,
        description="Export sanitized /tmp/work/ artifacts to logs_dir/debug/ at end of trial.",
    )


@dataclass
class _LoopState:
    """Mutable per-trial loop state."""

    instruction: str
    manifest: EnvManifest
    route: RouteDecision
    input_write_re: re.Pattern[str]
    case_verify_checks: list[str]
    commit_mode: CommitMode = "readonly"
    finished_by_agent: bool = False
    finalize_grace_used: bool = False
    approved_external_mutations: list[dict[str, Any]] = field(default_factory=list)
    approved_outputs: list[Any] = field(default_factory=list)
    mutation_batch_ran: bool = False
    single_mutation_calls: int = 0
    finish_mutation_warned: bool = False
    active_recovery: RecoveryDecision | None = None
    recovery_turns_left: int = 0
    next_compiler_effort: str | None = None
    solver_compiled: bool = False
    stage4_redirected: bool = False
    last_solver_path: str = "/tmp/work/policy_solver.py"
    last_solver_output: str = ""
    rejected_staged_hashes: dict[str, str] = field(default_factory=dict)
    step_idx: int = 0
    current_parent_step_id: int | None = None
    current_tool_call_id: str | None = None

    @property
    def commit_unlocked(self) -> bool:
        return self.commit_mode == "full_commit"

    def pending_mutations(self) -> bool:
        return bool(self.approved_external_mutations) and not (
            self.mutation_batch_ran or self.single_mutation_calls >= len(self.approved_external_mutations)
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


class VNPTTrack2Agent(BaseAgent):
    """VNPT Track 2 Harness v5.4."""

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

    async def _fast_e3_check(self, env: BaseEnvironment, governor: BudgetAndTimeGovernor) -> str | None:
        """Fast size+mtime_ns E3 check after mutating shell/file steps."""
        try:
            res = await env.exec("python3 /tmp/work/extract.py fast-e3-stat", timeout_sec=12)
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
        for name in ("manifest.json", "action_plan.json", "state.json", "ocr_index.json"):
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
                f"--dpi 180 --pages {pnum}-{pnum}"
            )
            r_pdf = await env.exec(cmd, timeout_sec=35)
            if r_pdf.return_code != 0 or not r_pdf.stdout:
                return f"ERROR: Failed to render PDF page {page} of {path}", "render-err"
            pages = list(json.loads(r_pdf.stdout.strip()).get("pages") or [])
            if not pages:
                return f"ERROR: No rendered PNG returned for {path} page {page}", "render-err"
            img_path = str(pages[0].get("path") or "")
        else:
            img_path = path

        r_img = await env.exec(f"python3 /tmp/work/extract.py image {shlex.quote(img_path)}", timeout_sec=20)
        if r_img.return_code != 0 or not r_img.stdout:
            return f"ERROR: Could not read image {img_path}", "img-err"
        img_data = json.loads(r_img.stdout.strip())
        img_b64 = str(img_data.get("b64") or "")
        if not img_b64:
            return f"ERROR: Empty base64 image for {img_path}", "img-err"

        # If box requested and image is a GUI frame or PNG crop is supported, call gui_driver crop when available.
        tier = "v-pro" if use_pro else ("v-flash" if not box and "handwrit" not in question.lower() else "v-swift")
        res = await dispatcher.complete(
            tier=tier,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a precise visual document analyst. Read visible text, numbers, dates, stamps, signatures, "
                        "strikethroughs, and checkmarks literally. Report uncertainty explicitly. "
                        "Return concise structured extraction (exact numbers, dates, stamps, totals in compact bullets or JSON)."
                    ),
                },
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img_b64}"}},
                        {"type": "text", "text": f"File: {path} (page={page}, box={box or 'full'})\nQuestion: {question}"},
                    ],
                },
            ],
            reasoning_effort="low" if tier == "v-pro" else None,
            max_tokens=2048 if tier == "v-pro" else 1024,
            log_subcall_stage="vision_inspect",
            parent_step_id=parent_step_id,
            parent_tool_call_id=parent_tool_call_id,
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

    async def _exec_shell_tool(
        self,
        *,
        env: BaseEnvironment,
        memory: MemoryAndLivelockPlane,
        governor: BudgetAndTimeGovernor,
        ls: _LoopState,
        cmd: str,
    ) -> _ToolOutcome:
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

        if (
            ls.commit_mode == "readonly"
            and ls.route.needs_upfront_policy
            and not ls.solver_compiled
            and not ls.stage4_redirected
            and not ls.manifest.is_gui
            and not ls.finalize_grace_used
            and _is_staged_output_shell_write(cmd)
        ):
            ls.stage4_redirected = True
            governor.guard_block_count += 1
            return _ToolOutcome(obs=_STAGE4_SOLVER_REDIRECT_MSG, had_error=True, guard_blocked=True)

        cacheable = (ls.commit_mode == "readonly") and _is_cacheable_readonly_cmd(cmd)
        if cacheable:
            cached = memory.lookup_read_cache("run_shell", cmd.strip(), current_turn=ls.step_idx)
            if cached is not None:
                c_step, c_out, c_bm = cached
                bm_note = f", bookmark={c_bm}" if c_bm else ""
                obs_text = f"[READ CACHE HIT from step {c_step}{bm_note}]\n{c_out}"
                return _ToolOutcome(obs=obs_text, exit_code=0)

        t0 = time.monotonic()
        er = await exec_safe(env, cmd, timeout_sec=60)
        governor.total_tool_ms += int((time.monotonic() - t0) * 1000)

        clean_stdout = suppress_binary_stdout(er.stdout or "")
        clean_stderr = suppress_binary_stdout(er.stderr or "")
        raw_out = (
            f"EXIT={er.return_code}\n"
            f"STDOUT:\n{clean_stdout}\n"
            f"STDERR:\n{clean_stderr}"
        )

        # Record solver path & output whenever a /tmp/work/*.py script or read-only python3 deliverable command runs,
        # so Stage 5 Critic always sees real code and stdout even when compile_policy_solver wasn't called.
        m_work_py = re.search(r"\bpython3?\s+(/tmp/work/[^\s;|&'\"]+\.py)\b", cmd)
        ran_user_work_py = bool(
            m_work_py
            and not m_work_py.group(1).endswith(("/extract.py", "/probe.py", "/audit.py", "/gui_driver.py", "/_bootstrap.py"))
        )
        if ls.commit_mode == "readonly":
            if ran_user_work_py and m_work_py is not None:
                sp = m_work_py.group(1)
                if er.return_code == 0 or not ls.last_solver_output:
                    ls.last_solver_path = sp
                    ls.last_solver_output = raw_out[:6000]
            elif re.search(r"\bpython3?\b", cmd):
                stdout_low = clean_stdout.lower()
                mentions_deliverable = (
                    ("staged_output" in cmd and bool(re.search(r"\bpython3?\s+-c\b", cmd)))
                    or "staged_output" in stdout_low
                    or "answer.json" in stdout_low
                    or "result" in stdout_low
                )
                if mentions_deliverable and (er.return_code == 0 or not ls.last_solver_output):
                    ls.last_solver_output = raw_out[:6000]

        semantic_zero_warn = False
        if ran_user_work_py and er.return_code == 0 and _ZERO_PROCESSED_RE.search(clean_stdout):
            semantic_zero_warn = True
            raw_out = (
                f"{raw_out}\n"
                "[SEMANTIC WARNING: script exited 0 but reported 0 processed items — verify input file schema/paths before proceeding]"
            )

        # Accurate external mutation tracking (never false-marks file-copy python scripts!).
        if ls.commit_mode == "full_commit" and er.return_code == 0 and READONLY_BLOCK_RE.search(cmd):
            memory.invalidate_read_cache(None, input_dirs=ls.manifest.input_dirs)
            if re.search(r"\bpython3\b|\bfor\b", cmd):
                ls.mutation_batch_ran = True
            else:
                ls.single_mutation_calls += 1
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
            if (
                ls.commit_mode == "readonly"
                and ls.route.needs_upfront_policy
                and not ls.solver_compiled
                and not ls.stage4_redirected
                and not ls.manifest.is_gui
                and not ls.finalize_grace_used
                and _is_staged_output_solver_write(target_p, content)
            ):
                ls.stage4_redirected = True
                governor.guard_block_count += 1
                return _ToolOutcome(obs=_STAGE4_SOLVER_REDIRECT_MSG, had_error=True, guard_blocked=True)
            await upload_text(env, target_p, content)
            memory.invalidate_read_cache(target_p, input_dirs=ls.manifest.input_dirs)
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
            "if cnt == 0: print('ERROR: old_str not found'); sys.exit(1)\n"
            "p.write_text(txt.replace(old, new, 1), encoding='utf-8')\n"
            "print(f'Patched {p} (replaced 1 of {cnt} occurrence(s))')\n"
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

    async def _exec_compile_tool(
        self,
        *,
        env: BaseEnvironment,
        compiler: PolicySolverCompiler,
        governor: BudgetAndTimeGovernor,
        memory: MemoryAndLivelockPlane,
        ls: _LoopState,
        args: dict[str, Any],
    ) -> _ToolOutcome:
        t0 = time.monotonic()
        tpath = str(args.get("target_script_path") or "/tmp/work/policy_solver.py")
        try:
            script_p, run_out, rc, resp_id = await compiler.compile_policy_solver(
                env=env,
                instruction=ls.instruction,
                task_summary=str(args.get("task_summary", "")),
                extracted_data_paths=list(args.get("extracted_data_paths") or []),
                data_sample=str(args.get("data_sample", "")),
                target_script_path=tpath,
                input_dirs=ls.manifest.input_dirs,
                input_write_re=ls.input_write_re,
                case_verify_checks=ls.case_verify_checks,
                compiler_effort=ls.next_compiler_effort or ls.route.compiler_effort,
                capabilities=ls.manifest.capabilities,
                parent_step_id=ls.current_parent_step_id,
                parent_tool_call_id=ls.current_tool_call_id,
            )
        except ContextOverflowError as exc:
            script_p, run_out, rc, resp_id = (
                tpath,
                f"ERROR: Context overflow during compile_policy_solver ({str(exc)[:200]}). Reduce data_sample/paths.",
                1,
                "overflow",
            )
        governor.record_stage_latency("policy_compile", time.monotonic() - t0)
        memory.invalidate_read_cache(None, input_dirs=ls.manifest.input_dirs)
        ls.last_solver_path = script_p
        ls.last_solver_output = run_out
        ls.next_compiler_effort = None
        if resp_id != "preflight-error":
            ls.solver_compiled = True
        obs = await memory.store_observation(env, f"[v-pro compiled={script_p}, resp={resp_id}]\n{run_out}", label="policy_compile")
        return _ToolOutcome(obs=obs, is_mutation=True, had_error=(rc != 0), had_semantic_error=(rc != 0), exit_code=rc)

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
        if ls.commit_mode == "full_commit":
            return _ToolOutcome(
                obs="ERROR: Stage 5 already APPROVED (full_commit). Execute remaining approved mutations and call finish_task.",
                had_error=True,
            )
        plan = {
            "outputs": args.get("outputs", []),
            "external_mutations": args.get("external_mutations", []),
            "processed_item_ids": args.get("processed_item_ids", []),
            "verification_summary": str(args.get("verification_summary", "")),
            "solver_path": str(args.get("solver_path") or ls.last_solver_path),
            "readback_urls": list(args.get("readback_urls") or []),
        }
        await upload_text(env, "/tmp/work/action_plan.json", json.dumps(plan, ensure_ascii=False, indent=2))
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
            parent_step_id=ls.current_parent_step_id,
            parent_tool_call_id=ls.current_tool_call_id,
        )
        governor.record_stage_latency("gate", time.monotonic() - t0)
        if verdict.verdict == "APPROVE":
            ls.commit_mode = "full_commit"
            ls.approved_external_mutations = list(plan.get("external_mutations") or [])
            ls.approved_outputs = list(plan.get("outputs") or [])
            ls.rejected_staged_hashes.clear()
            ls.mutation_batch_ran = False
            ls.single_mutation_calls = 0
            return _ToolOutcome(
                obs=(
                    f"STAGE 5 GATE: APPROVE (critic={critic_id}). commit_mode=full_commit unlocked. "
                    "Promote staged deliverables to /app/output/, execute approved external_mutations once in a single script, then call finish_task."
                ),
                is_mutation=True,
                exit_code=0,
            )

        # Snapshot current staged deliverable hashes so Stage 6 refuses stale auto-promotion if unfixed.
        rejected_snap = getattr(gate, "last_staged_hashes", None) or {}
        if not rejected_snap:
            rejected_snap = await hash_staged_dir(env)
        if rejected_snap:
            ls.rejected_staged_hashes.update(rejected_snap)

        can_retry = governor.can_retry_gate()
        if can_retry:
            governor.consume_gate_retry()
        rec = router.decide_gate_recovery(verdict, manifest=ls.manifest, can_retry=can_retry, critic_id=critic_id)
        governor.record_decision(
            "gate_recovery",
            {"action": rec.action, "target_tier": rec.target_tier, "failure_layer": verdict.failure_layer, "critic": critic_id},
        )
        if can_retry:
            ls.active_recovery = rec
            ls.recovery_turns_left = 1 if rec.target_tier == "v-pro" else (2 if rec.action == "REPLAN_POLICY" else 1)
            if ls.commit_mode == "readonly" and rec.action == "REPLAN_POLICY":
                ls.next_compiler_effort = "low"
            obs = rec.notice or f"STAGE 5 GATE: REJECT ({verdict.failure_layer}, critic={critic_id}): {verdict.defect}"
        else:
            # Stage 2 safety rule: on gate retry exhaustion, enter safe_output_only (NEVER full_commit!).
            ls.commit_mode = "safe_output_only"
            obs = (
                f"STAGE 5 GATE EXHAUSTED (critic={critic_id}). Defect: {verdict.defect}. "
                "Entering commit_mode=safe_output_only: you may write verified /app/output/ files ONLY; "
                "outbound HTTP/POST/mail mutations remain BLOCKED. Summarize honestly and call finish_task."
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
        if fn_name == "gui_observe":
            t0 = time.monotonic()
            data = await gui_engine.capture(env)
            governor.record_stage_latency("gui", time.monotonic() - t0)
            b64 = data.pop("annotated_b64", None)
            frame = (f"GUI frame {data.get('frame_id', '')} (hash={data.get('screen_hash', '')}).", b64) if b64 else None
            return _ToolOutcome(obs=json.dumps(data, ensure_ascii=False), screen_hash=data.get("screen_hash"), gui_frame=frame)

        if fn_name == "gui_crop_zoom":
            t0 = time.monotonic()
            box = str(args.get("box", ""))
            crp = await gui_engine.crop_zoom(env, box)
            crop_b64 = crp.get("crop_b64")
            if not crop_b64:
                return _ToolOutcome(obs=json.dumps(crp, ensure_ascii=False), had_error=True)
            cache_key = (f"gui_crop:{gui_engine.last_screen_hash}", 1, box.strip(), bool(args.get("use_pro", False)), str(args.get("question", "")).strip())
            cached = memory.lookup_vision_cache(cache_key)
            if cached is not None:
                governor.record_stage_latency("gui", time.monotonic() - t0)
                return _ToolOutcome(obs=cached)
            tier = "v-pro" if args.get("use_pro") else "v-swift"
            res = await dispatcher.complete(
                tier=tier,
                messages=[
                    {"role": "system", "content": "Inspect the 1:1 GUI crop accurately (digits, stamps, checkmarks, labels)."},
                    {
                        "role": "user",
                        "content": [
                            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{crop_b64}"}},
                            {"type": "text", "text": str(args.get("question", "Describe details in this crop."))},
                        ],
                    },
                ],
                reasoning_effort="low" if tier == "v-pro" else None,
                max_tokens=2048,
                log_subcall_stage="gui_crop_zoom",
                parent_step_id=ls.current_parent_step_id,
                parent_tool_call_id=ls.current_tool_call_id,
            )
            out = f"[{res.model} resp={res.response_id}]\n{res.content}"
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
            extra_ops_after_click=args.get("extra_ops_after_click"),
            parent_step_id=ls.current_parent_step_id,
            parent_tool_call_id=ls.current_tool_call_id,
        )
        governor.record_stage_latency("gui", time.monotonic() - t0)
        ok = bool(res_commit.get("ok", False))
        frame = (
            (f"Updated GUI frame after COMMIT on {item_id_arg} (diff_pct={res_commit.get('diff_pct')}).", gui_engine.last_annotated_b64)
            if ok and gui_engine.last_annotated_b64
            else None
        )
        return _ToolOutcome(
            obs=f"[critic={critic_id}]\n" + json.dumps(res_commit, ensure_ascii=False),
            is_mutation=ok,
            had_error=not ok,
            had_semantic_error=(not ok and gv.failure_layer not in ("GUI_GROUNDING", "FORMAT")),
            screen_hash=res_commit.get("screen_hash"),
            gui_frame=frame,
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

        memory = MemoryAndLivelockPlane(window_turns=14)
        retriever = CasebankRetriever()
        router = DecisionRouter(governor=governor, retriever=retriever)
        compiler = PolicySolverCompiler(dispatcher, governor)
        gate = PreCommitGate(dispatcher, governor)
        gui_engine = GUIEngine(dispatcher=dispatcher, governor=governor, memory=memory, gate=gate)

        trajectory.add_message_step(source="user", message=instruction)

        pending_notice: str | None = None
        prev_livelock_alert: str | None = None
        consecutive_errors = 0
        consecutive_semantic_errors = 0
        overflow_retries_this_turn = 0
        raw_history: list[dict[str, Any]] = []
        max_steps = 60

        try:
            # Stage 1/2: Single-bundle Prober + Live Readiness
            _t0 = time.monotonic()
            manifest = await run_prober(environment, instruction)
            memory.is_gui = manifest.is_gui
            governor.record_stage_latency("probe", time.monotonic() - _t0)
            input_write_re = build_input_write_re(manifest.input_dirs)
            await memory.sync_state_to_container(environment)

            # Stage 1B: Deterministic Route + Generalized Casebank Retrieval
            _tr0 = time.monotonic()
            route, case_cards = router.route_initial(instruction, manifest)
            governor.record_stage_latency("decision_route", time.monotonic() - _tr0)
            governor.rollout_config = {
                "version": self.version(),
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

            # Static tool definitions from Step 1 (never mutated mid-run!).
            static_tools = build_base_tools(manifest.is_gui)
            trajectory.tool_definitions = static_tools

            trajectory.add_message_step(
                source="system",
                message=(
                    f"Stage 1 Probe & Route: topology={manifest.topology}, readiness_ok={manifest.readiness_ok}, "
                    f"task_type={route.task_type}, difficulty={route.difficulty}, input_dirs={manifest.input_dirs}, "
                    f"inputs={manifest.input_hash_count}, scanned_pdfs={len(manifest.scanned_pdfs)}, "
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

            while True:
                pending_mutations = ls.pending_mutations()
                step_cap = max_steps + 6 if (ls.commit_unlocked and pending_mutations and governor.remaining_sec() > 25.0) else max_steps
                if ls.step_idx >= step_cap:
                    governor.termination_reason = "max_steps"
                    break

                hard_livelock_turn = bool(prev_livelock_alert) and not str(prev_livelock_alert).startswith("BATCHING NUDGE")
                active_livelock_count = governor.livelock_count if hard_livelock_turn else 0

                phase = governor.phase()
                # 1-turn FINALIZE grace on wall-clock FINALIZE/EMERGENCY_FLUSH or token budget exhaustion.
                force_finalize_signal = phase in ("FINALIZE", "EMERGENCY_FLUSH") or governor.token_budget_exceeded()
                if force_finalize_signal:
                    governor.record_wall_clock_event(
                        "FINALIZE_SIGNAL",
                        f"phase={phase}, tokens={governor.total_tokens()}/{governor.max_tokens_budget}",
                    )
                    if ls.finalize_grace_used:
                        governor.termination_reason = f"{phase}_after_grace"
                        break
                    ls.finalize_grace_used = True
                    if ls.commit_mode == "readonly" and manifest.requires_output_files:
                        ls.commit_mode = "safe_output_only"
                    pending_notice = (
                        f"FINALIZE GRACE TURN (last turn before Stage 6; commit_mode={ls.commit_mode}): "
                        "Immediately flush/copy any ready staged deliverables to /app/output/ "
                        "(outbound HTTP/POST/mail/GUI mutations remain blocked unless full_commit) and call finish_task."
                    )
                else:
                    dlr_params = inspect.signature(router.decide_loop_recovery).parameters
                    dlr_kwargs: dict[str, Any] = {
                        "phase": phase,
                        "livelock_alert": prev_livelock_alert,
                        "consecutive_errors": consecutive_errors,
                        "consecutive_semantic_errors": consecutive_semantic_errors,
                        "commit_unlocked": ls.commit_unlocked,
                        "step_idx": ls.step_idx,
                        "max_steps": max_steps,
                        "manifest": manifest,
                        "pending_external_mutations": pending_mutations,
                        "route": route,
                        "solver_compiled": ls.solver_compiled,
                    }
                    if "livelock_count" in dlr_params:
                        dlr_kwargs["livelock_count"] = active_livelock_count
                    loop_recovery = router.decide_loop_recovery(**dlr_kwargs)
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
                            if loop_recovery.action == "ESCALATE_TIER":
                                if loop_recovery.target_tier != "v-pro":
                                    governor.consume_loop_escalation()
                                if ls.active_recovery is None:
                                    ls.active_recovery = loop_recovery
                                    ls.recovery_turns_left = 1
                            if loop_recovery.notice:
                                if not pending_notice:
                                    pending_notice = loop_recovery.notice
                                elif loop_recovery.notice not in pending_notice:
                                    pending_notice = f"{pending_notice}\n\n{loop_recovery.notice}"

                messages = memory.build_messages(
                    system_prompt=system_prompt,
                    pinned_task_block=pinned_task_block,
                    raw_history=raw_history,
                    extra_notice=pending_notice,
                )
                est_tokens = estimate_prompt_tokens(messages, tools=static_tools, max_tokens=6144)
                if est_tokens >= 24_000 and memory.window_turns > 4:
                    memory.shrink_window()
                    messages = memory.build_messages(
                        system_prompt=system_prompt,
                        pinned_task_block=pinned_task_block,
                        raw_history=raw_history,
                        extra_notice=pending_notice,
                    )
                approx_chars = estimate_prompt_chars(messages)
                pending_notice = None

                sel_params = inspect.signature(router.select_turn_tier).parameters
                tier_kwargs: dict[str, Any] = {
                    "route": route,
                    "step_idx": ls.step_idx,
                    "consecutive_errors": consecutive_errors,
                    "consecutive_semantic_errors": consecutive_semantic_errors,
                    "livelock_alert": prev_livelock_alert,
                    "approx_prompt_chars": approx_chars,
                    "recovery_override": ls.active_recovery,
                }
                if "allow_pro_escalation" in sel_params:
                    tier_kwargs["allow_pro_escalation"] = router.can_pro_rescue()
                if "commit_mode" in sel_params:
                    tier_kwargs["commit_mode"] = ls.commit_mode
                if "has_pending_mutations" in sel_params:
                    tier_kwargs["has_pending_mutations"] = pending_mutations
                elif "pending_external_mutations" in sel_params:
                    tier_kwargs["pending_external_mutations"] = pending_mutations
                if "livelock_count" in sel_params:
                    tier_kwargs["livelock_count"] = active_livelock_count
                if "pro_rescue_turns" in sel_params:
                    tier_kwargs["pro_rescue_turns"] = router.pro_rescue_turns
                if "max_pro_rescues" in sel_params:
                    tier_kwargs["max_pro_rescues"] = MAX_MAIN_LOOP_PRO_RESCUES
                tier, enable_thinking, effort = router.select_turn_tier(**tier_kwargs)
                if tier == "v-pro":
                    router.consume_pro_rescue()
                turn_max_tokens = PRO_RESCUE_MAX_TOKENS if tier == "v-pro" else 6144
                turn_temperature = (
                    0.35 if (hard_livelock_turn and tier != "v-pro" and not enable_thinking) else None
                )
                prev_livelock_alert = None
                if ls.recovery_turns_left > 1:
                    ls.recovery_turns_left -= 1
                else:
                    ls.recovery_turns_left = 0
                    ls.active_recovery = None

                ls.step_idx += 1
                try:
                    complete_kwargs: dict[str, Any] = {
                        "tier": tier,
                        "messages": messages,
                        "tools": static_tools,
                        "require_tool": (tier == "v-flash"),
                        "enable_thinking": enable_thinking,
                        "reasoning_effort": effort,
                        "max_tokens": turn_max_tokens,
                    }
                    if turn_temperature is not None:
                        complete_kwargs["temperature"] = turn_temperature
                    res = await dispatcher.complete(**complete_kwargs)
                    overflow_retries_this_turn = 0
                except ContextOverflowError as exc:
                    governor.overflow_count += 1
                    overflow_retries_this_turn += 1
                    new_w = memory.shrink_window()
                    truncated = truncate_newest_turn(raw_history, max_chars=4000) if overflow_retries_this_turn >= 1 else False
                    trajectory.add_message_step(
                        source="system",
                        message=f"CONTEXT_OVERFLOW retry={overflow_retries_this_turn}/{_MAX_OVERFLOW_RETRIES_PER_TURN}: window={new_w}, truncated_newest={truncated}, err={str(exc)[:180]}",
                        extra={"stage": "context_overflow"},
                    )
                    if overflow_retries_this_turn > _MAX_OVERFLOW_RETRIES_PER_TURN:
                        governor.termination_reason = "context_overflow_breaker"
                        break
                    pending_notice = f"Context overflow recovered (window={new_w}, truncated_newest={truncated}). Proceed concisely."
                    consecutive_errors += 1
                    continue

                clean_raw_msg = {k: v for k, v in res.raw_message_dict.items() if k != "reasoning_content"}
                raw_history.append(clean_raw_msg)
                stage_label = ls.commit_mode if ls.commit_mode != "readonly" else "extract_plan"

                # Two-Phase In-Place Step Flush: write Step N BEFORE tools run!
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
                    if not ls.commit_unlocked and governor.remaining_sec() > 90.0:
                        pending_notice = (
                            "No tool called. Continue extracting, call compile_policy_solver / submit_action_plan, "
                            "deliver outputs (if required), and call finish_task."
                        )
                        raw_history.append({"role": "user", "content": pending_notice})
                        continue
                    governor.termination_reason = "no_tool_stop"
                    break

                pending_gui_frame: tuple[str, str] | None = None
                step_had_error = False
                step_had_semantic_error = False
                livelock_hit: str | None = None

                for tc in res.tool_calls:
                    call_id = tc["id"]
                    fn_name = tc["name"]
                    args = tc["arguments"]
                    ls.current_parent_step_id = parent_step_id
                    ls.current_tool_call_id = call_id
                    t_tool = time.monotonic()

                    if tc.get("parse_error"):
                        outcome = _ToolOutcome(obs=f"ERROR: {tc['parse_error']}", had_error=True)
                    elif fn_name == "run_shell":
                        outcome = await self._exec_shell_tool(
                            env=environment, memory=memory, governor=governor, ls=ls, cmd=str(args.get("command", ""))
                        )
                    elif fn_name in ("write_file", "patch_file"):
                        outcome = await self._exec_file_tool(
                            env=environment, memory=memory, governor=governor, ls=ls, fn_name=fn_name, args=args
                        )
                    elif fn_name == "compile_policy_solver":
                        outcome = await self._exec_compile_tool(
                            env=environment, compiler=compiler, governor=governor, memory=memory, ls=ls, args=args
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
                                use_pro=bool(args.get("use_pro", False)),
                                memory=memory,
                                parent_step_id=parent_step_id,
                                parent_tool_call_id=call_id,
                            )
                            outcome = _ToolOutcome(obs=vobs)
                        except ContextOverflowError as exc:
                            outcome = _ToolOutcome(obs=f"ERROR: Context overflow in inspect_image ({str(exc)[:180]})", had_error=True)
                    elif fn_name == "batch_inspect_documents":
                        try:
                            max_pp = int(args.get("max_pages_per_pdf", 8) or 8)
                            pages_arg = str(args.get("pages") or "").strip()
                            if pages_arg and "-" in pages_arg:
                                parts = pages_arg.split("-", 1)
                                if parts[0].strip().isdigit() and parts[1].strip().isdigit():
                                    max_pp = max(1, int(parts[1].strip()) - int(parts[0].strip()) + 1)
                            elif pages_arg.isdigit():
                                max_pp = max(1, int(pages_arg))
                            bres = await run_batch_inspect_documents(
                                env=environment,
                                dispatcher=dispatcher,
                                governor=governor,
                                memory=memory,
                                paths=list(args.get("paths") or []),
                                extraction_prompt=str(args.get("question") or args.get("extraction_prompt") or "Extract key fields, dates, IDs, and totals."),
                                max_pages_per_pdf=max_pp,
                                escalate_patterns=args.get("escalate_patterns"),
                                escalate_pro=bool(args.get("escalate_pro", True)),
                                parent_step_id=parent_step_id,
                                parent_tool_call_id=call_id,
                            )
                            outcome = _ToolOutcome(obs=str(bres.get("summary") or json.dumps(bres, ensure_ascii=False)), had_error=not bool(bres.get("ok")))
                        except Exception as exc:
                            outcome = _ToolOutcome(obs=f"ERROR: batch_inspect_documents failed: {type(exc).__name__}: {exc}", had_error=True)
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
                    elif manifest.is_gui and fn_name in ("gui_observe", "gui_crop_zoom", "gui_act_reversible", "gui_act_commit"):
                        outcome = await self._exec_gui_tool(
                            env=environment, dispatcher=dispatcher, gui_engine=gui_engine, governor=governor, memory=memory, ls=ls, fn_name=fn_name, args=args
                        )
                    elif fn_name == "finish_task":
                        if ls.pending_mutations() and not ls.finish_mutation_warned:
                            ls.finish_mutation_warned = True
                            outcome = _ToolOutcome(
                                obs=(
                                    f"BLOCKED: Approved action_plan has {len(ls.approved_external_mutations)} external_mutations "
                                    f"(single_calls={ls.single_mutation_calls}, batch_ran={ls.mutation_batch_ran}). "
                                    "Execute remaining approved mutations in ONE script via run_shell, then call finish_task."
                                ),
                                had_error=True,
                                guard_blocked=True,
                            )
                        else:
                            ls.finished_by_agent = True
                            governor.termination_reason = "finish_task"
                            outcome = _ToolOutcome(obs=f"Finishing task. Summary: {args.get('summary', '')}", is_mutation=True, exit_code=0)
                    else:
                        outcome = _ToolOutcome(obs=f"ERROR: Unknown tool '{fn_name}'.", had_error=True)

                    tool_ms = int((time.monotonic() - t_tool) * 1000)
                    obs = outcome.obs
                    if outcome.had_error:
                        step_had_error = True
                        governor.tool_error_count += 1
                    if outcome.had_semantic_error:
                        step_had_semantic_error = True
                    if outcome.gui_frame is not None:
                        pending_gui_frame = outcome.gui_frame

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

                if pending_gui_frame is not None and not ls.finished_by_agent:
                    caption, frame_b64 = pending_gui_frame
                    raw_history.append(
                        {
                            "role": "user",
                            "content": [
                                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{frame_b64}"}},
                                {"type": "text", "text": caption},
                            ],
                        }
                    )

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

            # Stage 6: Recursive staged promotion + Post-Audit + Read-Back + 1-shot bounded repair
            allowed_names = [
                p
                for p in (
                    str(item.get("path", "") if isinstance(item, dict) else item).strip()
                    for item in ls.approved_outputs
                )
                if p
            ]
            promoted = await promote_staged_outputs_if_needed(
                environment,
                allow_auto_promote=(not manifest.is_gui and not ls.approved_external_mutations and manifest.requires_output_files),
                allowed_paths=allowed_names or None,
                rejected_hashes=ls.rejected_staged_hashes or None,
            )
            if promoted:
                trajectory.add_message_step(
                    source="system",
                    message=f"Stage 6 Auto-Promote: copied {len(promoted)} staged file(s) recursively to /app/output/.",
                    extra={"stage": "auto_promote", "promoted_count": len(promoted)},
                )

            allow_empty = not manifest.requires_output_files
            _ta = time.monotonic()
            audit_report = await run_post_audit(environment, allow_empty_output=allow_empty)
            readback_urls: list[str] = []
            if ls.approved_outputs or manifest.topology == "BIZ_HTTP":
                readback_urls = list(manifest.instruction_urls[:4])
            audit_report = await verify_post_commit_readback(
                environment,
                topology=manifest.topology,
                audit_report=audit_report,
                readback_urls=readback_urls if manifest.topology == "BIZ_HTTP" else None,
            )
            if not audit_report.passed and audit_report.input_intact_ok is True and governor.remaining_sec() >= 45.0:
                repaired_ok, audit_report, repair_note = await run_bounded_repair(
                    env=environment,
                    dispatcher=dispatcher,
                    governor=governor,
                    instruction=instruction,
                    audit_report=audit_report,
                    input_dirs=manifest.input_dirs,
                    input_write_re=input_write_re,
                    allow_empty_output=allow_empty,
                    capabilities=manifest.capabilities,
                )
                trajectory.add_message_step(
                    source="system",
                    message=f"Stage 6 Bounded Repair: passed={repaired_ok}, note={repair_note}",
                    extra={"stage": "post_audit_repair", "passed": repaired_ok},
                )
            governor.record_stage_latency("post_audit", time.monotonic() - _ta)

            trajectory.add_message_step(
                source="system",
                message=(
                    f"Stage 6 Post-Audit: passed={audit_report.passed}, input_intact={audit_report.input_intact_ok}, "
                    f"readback_ok={audit_report.readback_ok}, issues={audit_report.issues}, outputs={len(audit_report.output_files)}"
                ),
                extra={"stage": "post_audit", **audit_report.to_dict()},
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
            await dispatcher.close()
