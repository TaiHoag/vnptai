"""Stage 6: Deterministic post-audit (schema, LibreOffice recalc, SHA-256) + bounded repair loop."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from harbor.environments.base import BaseEnvironment

from ..control_plane.container_io import exec_safe
from ..control_plane.dispatcher import ModelDispatcher
from ..control_plane.governor import BudgetAndTimeGovernor
from ..control_plane.trajectory import TrajectoryLogger

_FORBIDDEN_REPAIR_RE = re.compile(
    r"(gui_driver\.py\s+act|/mail/send|-X\s*(POST|PUT|DELETE|PATCH)|urllib\.request\.Request\([^)]*method=['\"](POST|PUT|DELETE|PATCH)|/app/files/|/app/du_lieu_cu/)",
    flags=re.I,
)


@dataclass
class AuditReport:
    passed: bool
    input_intact_ok: bool
    issues: list[str] = field(default_factory=list)
    output_files: list[dict[str, Any]] = field(default_factory=list)


async def run_post_audit(env: BaseEnvironment) -> AuditReport:
    """Execute /tmp/work/post_audit.py deterministically (zero LLM judgment)."""
    res = await env.exec("python3 /tmp/work/post_audit.py", timeout_sec=60)
    raw = (res.stdout or "").strip()
    data: dict[str, Any] = {}
    for line in reversed(raw.splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                data = json.loads(line)
                break
            except json.JSONDecodeError:
                continue
    if not data:
        return AuditReport(
            passed=False,
            input_intact_ok=True,
            issues=[f"POST_AUDIT_EXEC_FAILED: rc={res.return_code} stderr={(res.stderr or '')[:300]}"],
        )
    return AuditReport(
        passed=bool(data.get("passed", False)),
        input_intact_ok=bool(data.get("input_intact_ok", True)),
        issues=list(data.get("issues", [])),
        output_files=list(data.get("output_files", [])),
    )


_REPAIR_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "patch_output_shell",
            "description": (
                "Run a shell/Python command strictly to inspect /tmp/work/ and fix files under /app/output/. "
                "FORBIDDEN: external POST/PUT/DELETE, /mail/send, gui_driver.py act, or modifying /app/files or /app/du_lieu_cu."
            ),
            "parameters": {
                "type": "object",
                "properties": {"command": {"type": "string"}},
                "required": ["command"],
            },
        },
    }
]


async def run_bounded_repair(
    *,
    env: BaseEnvironment,
    instruction: str,
    report: AuditReport,
    dispatcher: ModelDispatcher,
    governor: BudgetAndTimeGovernor,
    trajectory: TrajectoryLogger,
) -> AuditReport:
    """Attempt up to `max_repair_retries` deterministic-checked repairs of /app/output/* only."""
    cur_report = report
    while not cur_report.passed and governor.can_retry_repair():
        governor.consume_repair_retry()
        system_prompt = (
            "You are a focused output-repair engineer. Fix ONLY the deterministic audit issues below "
            "by patching files under /app/output/ using cached data in /tmp/work/. "
            "STRICT IDEMPOTENCY: NEVER re-send emails, NEVER POST to web APIs, NEVER click GUI buttons, "
            "and NEVER edit /app/files/ or /app/du_lieu_cu/."
        )
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": (
                    f"Task instruction:\n{instruction}\n\n"
                    f"Deterministic Post-Audit FAILURES (attempt {governor.repair_retries}/{governor.max_repair_retries}):\n"
                    + "\n".join(f"- {iss}" for iss in cur_report.issues)
                    + f"\n\nCurrent output files: {json.dumps(cur_report.output_files)}"
                ),
            },
        ]

        # Small bounded inner loop (<=3 tool steps) per repair attempt.
        for _ in range(3):
            if governor.remaining_sec() < 25.0:
                break
            res = await dispatcher.complete(
                tier="v-pro",
                messages=messages,
                tools=_REPAIR_TOOLS,
                reasoning_effort="low",
                max_tokens=8192,
            )
            messages.append(res.raw_message_dict)
            if not res.tool_calls:
                trajectory.add_agent_step(
                    message=res.content,
                    model_name=res.model,
                    response_id=res.response_id,
                    stage="post_audit_repair",
                    reasoning_content=res.reasoning_content,
                    reasoning_effort=res.reasoning_effort,
                    prompt_tokens=res.prompt_tokens,
                    completion_tokens=res.completion_tokens,
                    cached_tokens=res.cached_tokens,
                )
                break

            obs_list: list[tuple[str | None, str]] = []
            for tc in res.tool_calls:
                cmd = str(tc["arguments"].get("command", ""))
                if _FORBIDDEN_REPAIR_RE.search(cmd):
                    out = "BLOCKED: Repair loop is forbidden from re-firing commits or touching input files."
                else:
                    er = await exec_safe(env, cmd, timeout_sec=30)
                    out = f"EXIT={er.return_code}\nSTDOUT:\n{(er.stdout or '')[:3000]}\nSTDERR:\n{(er.stderr or '')[:1000]}"
                obs_list.append((tc["id"], out))
                messages.append({"role": "tool", "tool_call_id": tc["id"], "content": out})

            trajectory.add_agent_step(
                message=res.content,
                model_name=res.model,
                response_id=res.response_id,
                stage="post_audit_repair",
                reasoning_content=res.reasoning_content,
                reasoning_effort=res.reasoning_effort,
                tool_calls=res.tool_calls,
                observations=obs_list,
                prompt_tokens=res.prompt_tokens,
                completion_tokens=res.completion_tokens,
                cached_tokens=res.cached_tokens,
            )

        cur_report = await run_post_audit(env)
    return cur_report
