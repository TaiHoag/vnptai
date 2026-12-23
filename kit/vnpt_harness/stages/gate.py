"""Stage 5: Pre-Commit Gate (early SHA-256 + symbolic guards + fresh-context v-pro critic)."""

from __future__ import annotations

import json
import re
from typing import Any, Literal

from harbor.environments.base import BaseEnvironment
from pydantic import BaseModel, Field

from ..control_plane.dispatcher import ModelDispatcher

FailureLayer = Literal[
    "NONE",
    "EXTRACTION",
    "POLICY_SOLVER",
    "GUI_GROUNDING",
    "FORMAT",
    "SCOPE_VIOLATION",
]

_READ_ONLY_PATTERNS = (
    "không tạo, sửa, hủy hay xóa",
    "chỉ tra cứu",
    "read-only",
    "do not modify",
    "không thay đổi gì",
)


class GateVerdict(BaseModel):
    verdict: Literal["APPROVE", "REJECT"]
    failure_layer: FailureLayer = "NONE"
    defect: str = ""
    fix_hint: str = ""


def _parse_verdict(raw_text: str) -> GateVerdict:
    txt = (raw_text or "").strip()
    m = re.search(r"\{.*\}", txt, flags=re.S)
    if m:
        txt = m.group(0)
    try:
        data = json.loads(txt)
        v = str(data.get("verdict", "REJECT")).upper()
        fl = str(data.get("failure_layer", "NONE")).upper()
        allowed_fl = ("NONE", "EXTRACTION", "POLICY_SOLVER", "GUI_GROUNDING", "FORMAT", "SCOPE_VIOLATION")
        if fl not in allowed_fl:
            fl = "POLICY_SOLVER" if v == "REJECT" else "NONE"
        return GateVerdict(
            verdict="APPROVE" if v == "APPROVE" else "REJECT",
            failure_layer=fl,  # type: ignore[arg-type]
            defect=str(data.get("defect", "")),
            fix_hint=str(data.get("fix_hint", "")),
        )
    except Exception:
        return GateVerdict(
            verdict="REJECT",
            failure_layer="FORMAT",
            defect=f"Critic returned unparseable verdict: {raw_text[:200]}",
            fix_hint="Re-check action plan JSON clarity and resubmit.",
        )


def _instruction_is_read_only(instruction: str) -> bool:
    low = instruction.lower()
    return any(p in low for p in _READ_ONLY_PATTERNS)


def _symbolic_check_batch(instruction: str, plan: dict[str, Any]) -> GateVerdict | None:
    mutations = plan.get("external_mutations") or []
    if not isinstance(mutations, list):
        return GateVerdict(
            verdict="REJECT",
            failure_layer="FORMAT",
            defect="external_mutations must be a JSON list.",
            fix_hint="Set external_mutations to [] or a list of mutation objects.",
        )
    if _instruction_is_read_only(instruction) and len(mutations) > 0:
        return GateVerdict(
            verdict="REJECT",
            failure_layer="SCOPE_VIOLATION",
            defect="Task is read-only but action_plan contains external_mutations.",
            fix_hint="Remove all external_mutations; perform zero POST/PUT/DELETE/PATCH.",
        )

    # Check email reply invariants: <= 1 reply per recipient and valid in_reply_to.
    seen_recipients: set[str] = set()
    for mut in mutations:
        if not isinstance(mut, dict):
            continue
        kind = str(mut.get("type", "")).lower()
        if "mail" in kind or "email" in kind or "reply" in kind:
            to_addr = str(mut.get("to", "")).strip().lower()
            in_reply_to = str(mut.get("in_reply_to", "")).strip()
            if not in_reply_to:
                return GateVerdict(
                    verdict="REJECT",
                    failure_layer="FORMAT",
                    defect=f"Email mutation to {to_addr!r} is missing required in_reply_to.",
                    fix_hint="Set in_reply_to to the candidate's latest message ID.",
                )
            if to_addr and to_addr in seen_recipients:
                return GateVerdict(
                    verdict="REJECT",
                    failure_layer="SCOPE_VIOLATION",
                    defect=f"Duplicate email reply planned for recipient {to_addr!r}.",
                    fix_hint="Send at most 1 reply per recipient.",
                )
            if to_addr:
                seen_recipients.add(to_addr)

    # Check output paths stay under /app/output/
    outputs = plan.get("outputs") or []
    if isinstance(outputs, list):
        for out in outputs:
            path = str(out.get("path", "") if isinstance(out, dict) else out).strip()
            if path and not path.startswith("/app/output/"):
                return GateVerdict(
                    verdict="REJECT",
                    failure_layer="SCOPE_VIOLATION",
                    defect=f"Output path {path!r} is outside /app/output/.",
                    fix_hint="Write all final deliverables under /app/output/.",
                )
    return None


class PreCommitGate:
    """Enforces input integrity, symbolic scope invariants, and grounded fresh-context v-pro critique."""

    def __init__(self, dispatcher: ModelDispatcher) -> None:
        self.dispatcher = dispatcher

    async def _load_container_grounding(
        self,
        env: BaseEnvironment,
        *,
        solver_path: str = "/tmp/work/policy_solver.py",
    ) -> tuple[dict[str, Any], str]:
        """Load verbatim policy_docs.json, active solver script, and largest recent solver if different."""
        cmd = (
            "python3 -c \"import json, pathlib; "
            "pd = pathlib.Path('/tmp/work/policy_docs.json'); "
            f"ps = pathlib.Path({solver_path!r}); "
            "docs = json.loads(pd.read_text(encoding='utf-8')) if pd.is_file() else {}; "
            "trimmed = {}; total = 0;\n"
            "for k, v in docs.items():\n"
            "    rem = max(0, 24000 - total)\n"
            "    txt = str(v.get('text_preview', ''))[:rem]\n"
            "    total += len(txt)\n"
            "    trimmed[k] = {'saved_path': v.get('saved_path'), 'total_chars': v.get('total_chars'), 'text': txt}\n"
            "solver = ps.read_text(encoding='utf-8', errors='replace') if ps.is_file() else '';\n"
            "sdir = pathlib.Path('/tmp/work/solvers');\n"
            "alt = '';\n"
            "if sdir.is_dir():\n"
            "    cands = sorted(sdir.glob('*.py'), key=lambda p: (p.stat().st_size, p.name), reverse=True)\n"
            "    for c in cands:\n"
            "        ctxt = c.read_text(encoding='utf-8', errors='replace')\n"
            "        if len(ctxt) > len(solver) + 80 and ctxt.strip() != solver.strip():\n"
            "            alt = f'\\n\\n# === LARGEST SAVED SOLVER ({c}) ===\\n' + ctxt\n"
            "            break\n"
            "combined = (solver + alt)[:14000];\n"
            "print(json.dumps({'policy_docs': trimmed, 'policy_solver_code': combined}, ensure_ascii=False))\""
        )
        try:
            res = await env.exec(cmd, timeout_sec=15)
            raw = (res.stdout or "").strip()
            if raw:
                for line in reversed(raw.splitlines()):
                    line = line.strip()
                    if line.startswith("{") and line.endswith("}"):
                        data = json.loads(line)
                        return dict(data.get("policy_docs") or {}), str(data.get("policy_solver_code") or "")
        except Exception:
            pass
        return {}, ""

    async def check_inputs_intact(self, env: BaseEnvironment) -> GateVerdict | None:
        res = await env.exec("python3 /tmp/work/post_audit.py --inputs-only", timeout_sec=20)
        raw = (res.stdout or "").strip()
        try:
            data = json.loads(raw.splitlines()[-1])
        except Exception:
            return None
        if not data.get("input_intact_ok", True):
            return GateVerdict(
                verdict="REJECT",
                failure_layer="SCOPE_VIOLATION",
                defect=f"Input files were modified: {data.get('issues')}",
                fix_hint="Do not touch /app/files/ or /app/du_lieu_cu/; restore originals if modified.",
            )
        return None

    async def verify_batch_plan(
        self,
        *,
        env: BaseEnvironment,
        instruction: str,
        state: dict[str, Any],
        action_plan: dict[str, Any],
    ) -> tuple[GateVerdict, str]:
        """Validate batch action_plan.json before executing commits. Returns (verdict, response_id)."""
        intact_err = await self.check_inputs_intact(env)
        if intact_err is not None:
            return intact_err, "symbolic-input-intact"

        sym_err = _symbolic_check_batch(instruction, action_plan)
        if sym_err is not None:
            return sym_err, "symbolic-guard"

        solver_path = str(action_plan.get("solver_path") or "/tmp/work/policy_solver.py")
        policy_docs, solver_code = await self._load_container_grounding(env, solver_path=solver_path)

        critic_system = (
            "You are an independent, strict pre-commit verifier for an autonomous business agent. "
            "You have NO prior bias toward the agent's choices. Hunt specifically for:\n"
            "1. SCOPE_VIOLATION: touching records/files outside requested scope, extra writes on read-only tasks, duplicate emails.\n"
            "2. POLICY_SOLVER: wrong rule logic, tie-breakers, cutoff dates, missing-data handling, wrong reason_code, or unverified math.\n"
            "3. EXTRACTION: suspicious OCR numbers, skipped pages, missing rows, or unverified assumptions.\n"
            "4. FORMAT: wrong output file path, wrong JSON keys/types (string vs int VND), wrong date format.\n\n"
            "GROUNDING RULE: You MUST verify every objection directly against the verbatim text in `policy_docs` "
            "and `instruction`. NEVER invent, assume, or broaden a rule's scope beyond what is literally written "
            "in `policy_docs` (for example, do not apply a customer-list rule to total revenue unless the text "
            "explicitly says so). Quote the exact clause when rejecting.\n"
            "SOLVER AUDIT (MANDATORY CLAUSE-BY-CLAUSE CHECK): For EVERY numbered article/rule in `policy_docs`, "
            "locate the exact line(s) in `policy_solver_code` implementing it — especially:\n"
            "  - Cross-period / closing-date / carryover rules in BOTH directions: (a) late items from the target period "
            "deferred out to a later period, AND (b) late items from PRIOR periods whose filing/effective date lands "
            "IN the target period. If the solver loops ONLY over target-period orders (`for o in target_orders`) and "
            "ignores ALL refunds/adjustments from previous periods, REJECT immediately!\n"
            "  - Required external actions (e.g., sending emails with `in_reply_to`, updating admin records) must appear "
            "in `external_mutations`.\n"
            "  - Tie-breakers, boundary dates (<= vs <), filtering predicates, and missing-data handling.\n\n"
            "Return ONLY a JSON object matching:\n"
            '{"verdict": "APPROVE" | "REJECT", '
            '"failure_layer": "NONE" | "EXTRACTION" | "POLICY_SOLVER" | "GUI_GROUNDING" | "FORMAT" | "SCOPE_VIOLATION", '
            '"defect": "concise defect citing exact clause or empty string", '
            '"fix_hint": "exact targeted fix or empty string"}'
        )
        user_payload = {
            "instruction": instruction,
            "policy_docs": policy_docs,
            "policy_solver_code": solver_code,
            "confirmed_rules": state.get("confirmed_rules", []),
            "ruled_out": state.get("ruled_out", []),
            "action_plan": action_plan,
        }
        messages = [
            {"role": "system", "content": critic_system},
            {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False, indent=2)},
        ]
        result = await self.dispatcher.complete(
            tier="v-pro",
            messages=messages,
            reasoning_effort="medium",
            max_tokens=8192,
            response_format={"type": "json_object"},
        )
        return _parse_verdict(result.content), result.response_id

    async def verify_gui_action(
        self,
        *,
        env: BaseEnvironment,
        instruction: str,
        state: dict[str, Any],
        gui_intent: dict[str, Any],
        crop_b64: str | None = None,
    ) -> tuple[GateVerdict, str]:
        """Inline pre-dispatch interceptor for irreversible GUI actions (Duyet/Tu choi/Submit/Save)."""
        intact_err = await self.check_inputs_intact(env)
        if intact_err is not None:
            return intact_err, "symbolic-input-intact"

        item_id = str(gui_intent.get("item_id", "")).strip()
        if item_id and state.get("items_status", {}).get(item_id) == "COMMITTED":
            return (
                GateVerdict(
                    verdict="REJECT",
                    failure_layer="SCOPE_VIOLATION",
                    defect=f"Item {item_id!r} was already committed; refusing duplicate click.",
                    fix_hint="Skip already-committed item and move to the next pending item.",
                ),
                "symbolic-duplicate-commit",
            )

        policy_docs, _ = await self._load_container_grounding(env)

        critic_system = (
            "You are an independent pre-commit gate intercepting an IRREVERSIBLE GUI click/action. "
            "Check that:\n"
            "1. item_id is strictly inside the task's requested scope (e.g., correct department, week, status).\n"
            "2. The intended action (Approve/Reject/Submit + reason_code) matches the verbatim policy text in `policy_docs`.\n"
            "3. target_xy / matched_label matches the intended button (if a crop image is attached).\n"
            "GROUNDING RULE: Never invent or broaden a rule beyond what is literally written in `policy_docs` or `instruction`. "
            "Quote the exact clause when rejecting.\n"
            "Return ONLY a JSON object:\n"
            '{"verdict": "APPROVE" | "REJECT", '
            '"failure_layer": "NONE" | "EXTRACTION" | "POLICY_SOLVER" | "GUI_GROUNDING" | "FORMAT" | "SCOPE_VIOLATION", '
            '"defect": "...", "fix_hint": "..."}'
        )
        content_parts: list[dict[str, Any]] = [
            {
                "type": "text",
                "text": json.dumps(
                    {
                        "instruction": instruction,
                        "policy_docs": policy_docs,
                        "confirmed_rules": state.get("confirmed_rules", []),
                        "already_committed_count": len(state.get("commits", [])),
                        "gui_intent": gui_intent,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
            }
        ]
        if crop_b64:
            content_parts.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{crop_b64}"},
                }
            )
        result = await self.dispatcher.complete(
            tier="v-pro",
            messages=[
                {"role": "system", "content": critic_system},
                {"role": "user", "content": content_parts},
            ],
            reasoning_effort="medium",
            max_tokens=8192,
            response_format={"type": "json_object"},
        )
        return _parse_verdict(result.content), result.response_id
