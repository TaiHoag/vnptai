"""Stage 5: Fail-closed Pre-Commit Gate (symbolic checks + grounded v-pro batch/GUI critics)."""

from __future__ import annotations

import json
import shlex
from dataclasses import dataclass
from typing import Any

from harbor.environments.base import BaseEnvironment

from ..control_plane.budget import BudgetAndTimeGovernor
from ..control_plane.dispatcher import ModelDispatcher
from ._json_utils import extract_first_json_object, extract_last_json_object
from .solver_compiler import load_policy_docs


@dataclass
class GateVerdict:
    verdict: str  # "APPROVE" | "REJECT"
    failure_layer: str = "NONE"
    defect: str = ""
    fix_hint: str = ""
    corrected_box_id: int | None = None
    corrected_xy: list[int] | None = None

    def model_dump(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "failure_layer": self.failure_layer,
            "defect": self.defect,
            "fix_hint": self.fix_hint,
            "corrected_box_id": self.corrected_box_id,
            "corrected_xy": self.corrected_xy,
        }


def _parse_verdict(text: str) -> GateVerdict:
    """Non-greedy JSONDecoder scan extracting the first valid verdict object (fail-closed on unparseable)."""
    s = (text or "").strip()
    if not s:
        return GateVerdict(
            verdict="REJECT",
            failure_layer="FORMAT",
            defect="Critic returned empty response.",
            fix_hint="Re-run gate verification.",
        )
    parsed = extract_first_json_object(
        s,
        predicate=lambda obj: "verdict" in obj or "failure_layer" in obj,
    )

    if parsed is None:
        return GateVerdict(
            verdict="REJECT",
            failure_layer="FORMAT",
            defect=f"Critic returned invalid JSON: {s[:200]}",
            fix_hint="Ensure gate critic emits strict JSON verdict object.",
        )

    v = str(parsed.get("verdict", "REJECT")).strip().upper()
    if v not in ("APPROVE", "REJECT"):
        v = "REJECT"
    corr_box = parsed.get("corrected_box_id")
    if not isinstance(corr_box, int):
        corr_box = None
    corr_xy = parsed.get("corrected_xy")
    if isinstance(corr_xy, list) and len(corr_xy) == 2 and all(isinstance(x, (int, float)) for x in corr_xy):
        corr_xy = [int(corr_xy[0]), int(corr_xy[1])]
    else:
        corr_xy = None
    return GateVerdict(
        verdict=v,
        failure_layer=str(parsed.get("failure_layer", "NONE" if v == "APPROVE" else "POLICY_SOLVER")),
        defect=str(parsed.get("defect", "")),
        fix_hint=str(parsed.get("fix_hint", "")),
        corrected_box_id=corr_box,
        corrected_xy=corr_xy,
    )


def _check_duplicate_external_mutations(external_mutations: list[Any]) -> str | None:
    """Detect exact duplicate email sends or identical mutation entries without forbidding fresh emails."""
    seen_emails: set[tuple[str, str, str]] = set()
    seen_replies: set[tuple[str, str]] = set()
    for item in external_mutations:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or item.get("type") or item.get("method") or "").lower()
        endpoint = str(item.get("url") or item.get("endpoint") or item.get("path") or "").lower()
        is_mail = ("mail" in endpoint or "email" in kind or "to" in item) and ("send" in endpoint or "reply" in kind or "to" in item)
        if not is_mail:
            continue
        to = str(item.get("to") or item.get("recipient") or "").strip().lower()
        in_reply_to = str(item.get("in_reply_to") or "").strip()
        subject = str(item.get("subject") or "").strip()
        body = str(item.get("body") or item.get("content") or "").strip()
        if to and in_reply_to:
            key_r = (to, in_reply_to)
            if key_r in seen_replies:
                return f"Duplicate reply detected to {to!r} for in_reply_to={in_reply_to!r}."
            seen_replies.add(key_r)
        if to and (subject or body):
            key_e = (to, subject, body[:200])
            if key_e in seen_emails:
                return f"Exact duplicate email detected to {to!r} subject={subject!r}."
            seen_emails.add(key_e)
    return None


_SANITY_SENTINELS = frozenset(
    {
        "N/A",
        "UNKNOWN",
        "NULL",
        "KHONG_DU_DU_LIEU",
        "KHÔNG ĐỦ DỮ LIỆU",
        "KHONG DU DU LIEU",
        "ERROR",
    }
)
_MAX_SANITY_WARNINGS = 25


def _scan_json_sanity(
    obj: Any,
    *,
    rel: str,
    extracted_bytes: int,
    warnings: list[str],
    prefix: str = "",
    depth: int = 0,
) -> None:
    """Recursively flag suspicious zero/empty/null/sentinel values in a parsed JSON deliverable."""
    if len(warnings) >= _MAX_SANITY_WARNINGS:
        return
    if isinstance(obj, dict):
        if not obj:
            key_label = prefix or "<root>"
            warnings.append(
                f"{rel}: '{key_label}' is {{}} (empty object) while /tmp/work/extracted/ has {extracted_bytes}B"
            )
            return
        for k, v in obj.items():
            if len(warnings) >= _MAX_SANITY_WARNINGS:
                return
            key_path = f"{prefix}.{k}" if prefix else str(k)
            if v is None:
                warnings.append(
                    f"{rel}: '{key_path}' is null while /tmp/work/extracted/ has {extracted_bytes}B"
                )
            elif isinstance(v, bool):
                continue
            elif isinstance(v, (int, float)) and v == 0:
                warnings.append(
                    f"{rel}: '{key_path}' is {v} (zero) while /tmp/work/extracted/ has {extracted_bytes}B"
                )
            elif isinstance(v, str):
                stripped = v.strip()
                if stripped == "":
                    warnings.append(
                        f"{rel}: '{key_path}' is \"\" (empty string) while /tmp/work/extracted/ has {extracted_bytes}B"
                    )
                elif stripped.upper() in _SANITY_SENTINELS:
                    warnings.append(
                        f"{rel}: '{key_path}' is {v!r} (sentinel/placeholder) while /tmp/work/extracted/ has {extracted_bytes}B"
                    )
            elif isinstance(v, list):
                if not v:
                    warnings.append(
                        f"{rel}: '{key_path}' is [] (empty list) while /tmp/work/extracted/ has {extracted_bytes}B"
                    )
                elif depth < 3:
                    for idx, item in enumerate(v[:5]):
                        if isinstance(item, dict):
                            _scan_json_sanity(
                                item,
                                rel=rel,
                                extracted_bytes=extracted_bytes,
                                warnings=warnings,
                                prefix=f"{key_path}[{idx}]",
                                depth=depth + 1,
                            )
            elif isinstance(v, dict):
                if not v:
                    warnings.append(
                        f"{rel}: '{key_path}' is {{}} (empty object) while /tmp/work/extracted/ has {extracted_bytes}B"
                    )
                elif depth < 4:
                    _scan_json_sanity(
                        v,
                        rel=rel,
                        extracted_bytes=extracted_bytes,
                        warnings=warnings,
                        prefix=key_path,
                        depth=depth + 1,
                    )
    elif isinstance(obj, list):
        if not obj:
            key_label = prefix or "<root>"
            warnings.append(
                f"{rel}: '{key_label}' is [] (empty array) while /tmp/work/extracted/ has {extracted_bytes}B"
            )
            return
        if depth < 3:
            for idx, item in enumerate(obj[:5]):
                if isinstance(item, dict):
                    _scan_json_sanity(
                        item,
                        rel=rel,
                        extracted_bytes=extracted_bytes,
                        warnings=warnings,
                        prefix=f"{prefix}[{idx}]" if prefix else f"[{idx}]",
                        depth=depth + 1,
                    )


async def _detect_sanity_warnings(staged_info: dict[str, Any], env: BaseEnvironment) -> list[str]:
    """Deterministic sanity detector flagging zero/empty/null/sentinel JSON fields when extracted data exists."""
    files = list((staged_info or {}).get("files") or [])
    json_files = [
        f
        for f in files
        if isinstance(f, dict)
        and (
            str(f.get("ext") or "").lower() == ".json"
            or str(f.get("rel") or f.get("path") or "").lower().endswith(".json")
        )
    ]
    if not json_files:
        return []

    extracted_bytes = 0
    try:
        res = await env.exec(
            "python3 -c \"import json, pathlib; d = pathlib.Path('/tmp/work/extracted'); "
            "fs = [p for p in d.rglob('*') if p.is_file()] if d.is_dir() else []; "
            "print(json.dumps({'files': len(fs), 'bytes': sum(p.stat().st_size for p in fs)}))\"",
            timeout_sec=10,
        )
        raw = (res.stdout or "").strip()
        if raw:
            if raw.startswith("{"):
                info = json.loads(raw)
                extracted_bytes = int(info.get("bytes") or info.get("total_bytes") or 0)
            elif raw.split()[0].isdigit():
                extracted_bytes = int(raw.split()[0])
    except Exception:
        return []

    if extracted_bytes <= 0:
        return []

    warnings: list[str] = []
    for finfo in json_files:
        if len(warnings) >= _MAX_SANITY_WARNINGS:
            break
        rel = str(finfo.get("rel") or finfo.get("path") or "output.json")
        raw_json: str | None = None
        preview = finfo.get("preview")
        if isinstance(preview, str) and preview.strip() and not finfo.get("preview_truncated"):
            raw_json = preview
        elif finfo.get("path") and int(finfo.get("size") or 0) <= 200_000:
            try:
                r_file = await env.exec(
                    f"head -c 200000 {shlex.quote(str(finfo['path']))}",
                    timeout_sec=10,
                )
                if r_file.return_code == 0 and (r_file.stdout or "").strip():
                    raw_json = r_file.stdout
            except Exception:
                raw_json = None
        elif isinstance(preview, str) and preview.strip():
            raw_json = preview

        if not raw_json:
            continue
        try:
            parsed = json.loads(raw_json)
        except Exception:
            continue
        _scan_json_sanity(
            parsed,
            rel=rel,
            extracted_bytes=extracted_bytes,
            warnings=warnings,
        )
    return warnings


def staged_hashes_from_info(staged_info: dict[str, Any] | None) -> dict[str, str]:
    """Extract `{rel_path: sha256}` from an `extract.py staged-inspect` payload."""
    hashes: dict[str, str] = {}
    for finfo in (staged_info or {}).get("files") or []:
        if not isinstance(finfo, dict):
            continue
        rel = str(finfo.get("rel") or "").strip().replace("\\", "/")
        sha = str(finfo.get("sha256") or "").strip()
        if rel and sha:
            hashes[rel] = sha
    return hashes


async def hash_staged_dir(
    env: BaseEnvironment,
    staged_dir: str = "/tmp/work/staged_output",
) -> dict[str, str]:
    """Return `{rel_path: sha256}` for all files currently under `staged_dir`."""
    try:
        res = await env.exec(
            f"python3 /tmp/work/extract.py staged-inspect --dir {shlex.quote(staged_dir)}",
            timeout_sec=20,
        )
        data = extract_last_json_object(res.stdout or "")
        if isinstance(data, dict) and isinstance(data.get("files"), list):
            files = data["files"]
            hashes = staged_hashes_from_info(data)
            if len(hashes) == len(files):
                return hashes
    except Exception:
        pass

    py_hash = (
        "import hashlib, json, pathlib; "
        f"root = pathlib.Path({staged_dir!r}); "
        "out = {}; "
        "root.is_dir() and [out.__setitem__(str(p.relative_to(root)).replace('\\\\', '/'), "
        "hashlib.sha256(p.read_bytes()).hexdigest()) for p in sorted(root.rglob('*')) if p.is_file()]; "
        "print(json.dumps(out, ensure_ascii=False))"
    )
    try:
        res2 = await env.exec(f"python3 -c {shlex.quote(py_hash)}", timeout_sec=15)
        parsed = extract_last_json_object(res2.stdout or "")
        if isinstance(parsed, dict):
            return {str(k): str(v) for k, v in parsed.items() if k and v}
    except Exception:
        pass
    return {}


class PreCommitGate:
    """Stage 5 Gate: fail-closed symbolic verification + grounded v-pro critics."""

    def __init__(self, dispatcher: ModelDispatcher, governor: BudgetAndTimeGovernor | None = None) -> None:
        self.dispatcher = dispatcher
        self.governor = governor
        self.last_staged_hashes: dict[str, str] = {}
        self.last_sanity_warnings: list[str] = []

    async def check_inputs_intact(self, env: BaseEnvironment, *, fast: bool = False) -> GateVerdict | None:
        """Fail-closed E3 input integrity check against /tmp/work/.input_hashes.json."""
        flag = " --fast" if fast else ""
        try:
            res = await env.exec(f"python3 /tmp/work/audit.py --inputs-only{flag}", timeout_sec=25)
        except Exception as exc:
            return GateVerdict(
                verdict="REJECT",
                failure_layer="SCOPE_VIOLATION",
                defect=f"E3 input integrity check failed to execute: {type(exc).__name__}: {exc}",
                fix_hint="Do not proceed until input integrity is verified.",
            )
        raw = (res.stdout or "").strip()
        data = extract_last_json_object(raw) or {}
        if not data or res.return_code != 0:
            return GateVerdict(
                verdict="REJECT",
                failure_layer="SCOPE_VIOLATION",
                defect=f"E3 input integrity check invalid output (rc={res.return_code}): {raw[:200]}",
                fix_hint="Restore audit.py/hashes and re-check protected inputs.",
            )
        intact = data.get("input_intact_ok")
        if intact is not True:
            issues = data.get("issues") or []
            return GateVerdict(
                verdict="REJECT",
                failure_layer="SCOPE_VIOLATION",
                defect=f"E3 input integrity violated or unverifiable (input_intact_ok={intact}): {issues[:5]}",
                fix_hint="Never modify protected input directories or auth files.",
            )
        return None

    async def _inspect_staged_deliverables(self, env: BaseEnvironment) -> tuple[dict[str, Any], str | None]:
        """Recursively inspect /tmp/work/staged_output/** via extract.py staged-inspect (fail-closed)."""
        try:
            res = await env.exec("python3 /tmp/work/extract.py staged-inspect --dir /tmp/work/staged_output", timeout_sec=25)
            raw = (res.stdout or "").strip()
            if not raw:
                return {}, "staged-inspect returned empty stdout"
            data = json.loads(raw)
            if not isinstance(data, dict):
                return {}, "staged-inspect output is not a JSON object"
            return data, None
        except Exception as exc:
            return {}, f"staged-inspect failed: {type(exc).__name__}: {exc}"

    async def _load_solver_code(self, env: BaseEnvironment, solver_path: str) -> str:
        if not solver_path:
            return ""
        try:
            res = await env.exec(
                f"test -f {json.dumps(solver_path)} && head -c 8000 {json.dumps(solver_path)} || true",
                timeout_sec=10,
            )
            return (res.stdout or "").strip()
        except Exception:
            return ""

    async def _load_gui_notes(self, env: BaseEnvironment) -> str:
        """Load any extracted GUI notes/evidence saved in /tmp/work/gui_notes.md for no-/app/files GUI tasks."""
        try:
            res = await env.exec("test -f /tmp/work/gui_notes.md && head -c 6000 /tmp/work/gui_notes.md || true", timeout_sec=10)
            return (res.stdout or "").strip()
        except Exception:
            return ""

    async def verify_batch_plan(
        self,
        *,
        env: BaseEnvironment,
        instruction: str,
        state: dict[str, Any],
        action_plan: dict[str, Any],
        is_gui: bool = False,
        case_verify_checks: list[str] | None = None,
        is_biz_http: bool = False,
        solver_output: str = "",
        require_critic: bool = True,
        parent_step_id: int | None = None,
        parent_tool_call_id: str | None = None,
    ) -> tuple[GateVerdict, str]:
        """Run fail-closed symbolic checks + fresh-context v-pro batch critic grounded on solver_output."""
        self.last_staged_hashes = {}
        self.last_sanity_warnings = []

        intact_err = await self.check_inputs_intact(env)
        if intact_err is not None:
            return intact_err, "symbolic-input-intact"

        ext_muts = list(action_plan.get("external_mutations") or [])
        dup_err = _check_duplicate_external_mutations(ext_muts)
        if dup_err:
            return (
                GateVerdict(
                    verdict="REJECT",
                    failure_layer="SCOPE_VIOLATION",
                    defect=dup_err,
                    fix_hint="Deduplicate external_mutations so each intended action is sent exactly once.",
                ),
                "symbolic-dup-mutation",
            )

        staged_info, staged_err = await self._inspect_staged_deliverables(env)
        self.last_staged_hashes = staged_hashes_from_info(staged_info)
        if staged_err:
            # Missing staged_output directory on pure-GUI or empty-output tasks is non-fatal.
            if not is_gui and action_plan.get("outputs"):
                return (
                    GateVerdict(
                        verdict="REJECT",
                        failure_layer="FORMAT",
                        defect=f"Cannot inspect staged deliverables: {staged_err}",
                        fix_hint="Verify /tmp/work/staged_output/ exists and extract.py staged-inspect succeeds.",
                    ),
                    "symbolic-staged-error",
                )
        staged_issues = list(staged_info.get("issues") or [])
        critical_issues = [
            i for i in staged_issues if any(k in str(i).upper() for k in ("EMPTY", "INVALID_JSON", "INVALID_XML", "XLSX_ERROR", "MOJIBAKE", "REPLACEMENT_CHAR"))
        ]
        if critical_issues and not is_gui:
            return (
                GateVerdict(
                    verdict="REJECT",
                    failure_layer="FORMAT",
                    defect=f"Staged deliverable defects: {critical_issues[:6]}",
                    fix_hint="Fix formatting/encoding/empty-file errors in /tmp/work/staged_output/ before submitting.",
                ),
                "symbolic-staged-defects",
            )

        committed_item_ids = sorted(
            str(k) for k, v in (state.get("items_status") or {}).items() if v == "COMMITTED"
        )
        # Never fast-approve mutating BIZ_HTTP or tasks requiring critic review.
        is_mutating_biz = is_biz_http or bool(ext_muts)
        if is_gui and not require_critic and not is_mutating_biz:
            claimed = [str(x) for x in (action_plan.get("processed_item_ids") or [])]
            missing = [x for x in claimed if x not in committed_item_ids]
            if missing:
                return (
                    GateVerdict(
                        verdict="REJECT",
                        failure_layer="SCOPE_VIOLATION",
                        defect=f"Claimed processed GUI items not committed: {missing}",
                        fix_hint="Commit each missing item via gui_act_commit or remove it from processed_item_ids.",
                    ),
                    "symbolic-gui-completeness",
                )
            return GateVerdict(verdict="APPROVE", failure_layer="NONE"), "symbolic-gui-verified"

        policy_docs, policy_err = await load_policy_docs(env)
        if policy_err and not is_gui:
            return (
                GateVerdict(
                    verdict="REJECT",
                    failure_layer="EXTRACTION",
                    defect=f"Policy grounding failed to load: {policy_err}",
                    fix_hint="Ensure /tmp/work/policy_docs.json is valid JSON before submitting.",
                ),
                "symbolic-grounding-error",
            )

        solver_path = str(action_plan.get("solver_path") or "/tmp/work/policy_solver.py")
        solver_code = await self._load_solver_code(env, solver_path)
        sanity_warnings = await _detect_sanity_warnings(staged_info, env)
        self.last_sanity_warnings = list(sanity_warnings)

        critic_system = (
            "You are an independent Stage 5 Pre-Commit Critic. Audit `action_plan`, `solver_output`, and `staged_deliverables` "
            "strictly against verbatim `instruction` and `policy_docs`.\n"
            "CHECK:\n"
            "1. SCOPE: Every target item/output/mutation belongs strictly inside the requested scope; no out-of-scope touches or duplicates.\n"
            "2. POLICY: Every rule, exception, threshold, date boundary, and chronological override in `policy_docs` is enforced correctly.\n"
            "3. SOLVER_OUTPUT: Inspect `solver_output` directly for suspicious zero counts, double-counting, unhandled errors, or missing sections.\n"
            "4. FORMAT: Required output paths (including nested subdirectories), file types, schemas, encodings, and non-empty values match `instruction`.\n"
            "5. MUTATIONS: For state-mutating tasks, confirm required external actions are explicitly planned once in `external_mutations` "
            "(never assume they ran already). For read-only tasks, confirm `external_mutations` is empty.\n"
            "6. GUI: When `is_gui=true`, reject if any claimed processed item is absent from `committed_item_ids`.\n"
            "7. SANITY WARNINGS: If `sanity_warnings` is non-empty, you MUST verify in `solver_output` and `solver_code_preview` "
            "whether each zero/empty/placeholder value is genuinely required by policy or caused by an extraction/parsing bug; "
            "REJECT (`EXTRACTION` or `POLICY_SOLVER`) if an extraction bug is indicated.\n"
            "8. ZERO-PROCESSED CHECK: If `solver_output` reports 0 rows/entries/candidates/corrections processed "
            "(e.g. `Corrections applied: 0`, `Lookup entries (0)`, `Total candidates: 0`, `0 rows`) while non-empty input files exist "
            "(unless verified genuinely empty by policy), REJECT (`EXTRACTION` or `POLICY_SOLVER`).\n"
            "9. TRUNCATED-SOURCE CHECK: If all or most records were marked refused/unverified/incomplete because source table text "
            "was UI-truncated (`…` / `...`) without fetching the underlying detail pages or attachments, REJECT (`EXTRACTION`).\n\n"
            "GROUNDING RULE: Quote the exact clause from `instruction` or `policy_docs` when rejecting. "
            "Do NOT reject for cosmetic/style preferences when outputs and calculations are verified accurate. "
            "On simple tasks with NO `policy_docs` where `staged_deliverables` already contains complete, verified values matching `instruction`, "
            "do NOT reject solely because `policy_solver.py` or `solver_output` is absent.\n"
            "Keep internal reasoning ultra-concise (<600 tokens) and return ONLY the JSON verdict:\n"
            '{"verdict": "APPROVE" | "REJECT", '
            '"failure_layer": "NONE" | "EXTRACTION" | "POLICY_SOLVER" | "GUI_GROUNDING" | "FORMAT" | "SCOPE_VIOLATION", '
            '"defect": "concise defect citing exact evidence/clause or empty string", '
            '"fix_hint": "exact targeted fix or empty string"}'
        )

        # CRITICAL FIX (v5/v5.2): Put deterministic sanity_warnings at top + include actual solver_output!
        user_payload: dict[str, Any] = {
            "sanity_warnings": sanity_warnings,
            "instruction": instruction,
            "is_gui": is_gui,
            "committed_item_ids": committed_item_ids,
            "action_plan": action_plan,
            "solver_output": (solver_output or "")[:6_000],
            "solver_code_preview": solver_code[:6_000],
            "staged_deliverables": staged_info.get("files", []),
            "staged_issues": staged_issues[:20],
            "policy_docs": policy_docs,
        }
        if state.get("confirmed_rules") or state.get("items_status"):
            user_payload["state_summary"] = {
                "confirmed_rules": state.get("confirmed_rules", [])[:20],
                "items_status": state.get("items_status", {}),
            }
        if case_verify_checks:
            user_payload["verify_checks"] = list(case_verify_checks)
        if is_mutating_biz and not ext_muts:
            user_payload["warning"] = (
                "BIZ_HTTP task submitted empty external_mutations; confirm whether the task is strictly read-only or missing mutations."
            )

        res = await self.dispatcher.complete(
            tier="v-pro",
            messages=[
                {"role": "system", "content": critic_system},
                {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False, indent=2)},
            ],
            reasoning_effort="low",
            max_tokens=3584,
            response_format={"type": "json_object"},
            log_subcall_stage="gate_batch_critic",
            parent_step_id=parent_step_id,
            parent_tool_call_id=parent_tool_call_id,
        )
        return _parse_verdict(res.content), res.response_id

    async def verify_gui_action(
        self,
        *,
        env: BaseEnvironment,
        instruction: str,
        state: dict[str, Any],
        gui_intent: dict[str, Any],
        crop_b64: str | None = None,
        context_b64: str | None = None,
        parent_step_id: int | None = None,
        parent_tool_call_id: str | None = None,
    ) -> tuple[GateVerdict, str]:
        """Inline pre-commit gate for irreversible GUI actions across portals, webmail, and X11 apps."""
        intact_err = await self.check_inputs_intact(env, fast=True)
        if intact_err is not None:
            return intact_err, "symbolic-input-intact"

        item_id = str(gui_intent.get("item_id", "")).strip()
        if item_id and (state.get("items_status") or {}).get(item_id) == "COMMITTED":
            return (
                GateVerdict(
                    verdict="REJECT",
                    failure_layer="SCOPE_VIOLATION",
                    defect=f"Item {item_id!r} was already committed; refusing duplicate action.",
                    fix_hint="Skip already-committed item and proceed to remaining pending items.",
                ),
                "symbolic-duplicate-commit",
            )

        if self.governor is not None and not self.governor.can_call_gui_critic():
            return (
                GateVerdict(
                    verdict="REJECT",
                    failure_layer="SCOPE_VIOLATION",
                    defect="GUI critic call cap reached for this trial.",
                    fix_hint="Summarize completed items and call finish_task.",
                ),
                "budget-gui-critic-cap",
            )
        if self.governor is not None:
            self.governor.consume_gui_critic_call()

        # Ground on policy_docs.json AND extracted GUI notes/state (fixes blindness on 19 no-/app/files GUI tasks!).
        policy_docs, _ = await load_policy_docs(env)
        gui_notes = await self._load_gui_notes(env)

        critic_system = (
            "You are an independent pre-commit gate intercepting an IRREVERSIBLE GUI action (button click, form save, email send, approve/reject).\n"
            "A bright magenta/red crosshair marks the exact target pixel `target_xy` on the attached crop.\n"
            "Verify:\n"
            "1. SCOPE: `item_id` and `scope_attributes` match the task's requested scope in `instruction`.\n"
            "2. EVIDENCE & POLICY: The intended action and any reason/form fields match `policy_docs`, `gui_notes`, `confirmed_rules`, "
            "and visible text on screen (do NOT assume a fixed table layout — this may be a portal row, detail page, webmail compose form, or document viewer).\n"
            "3. TARGET PRECISION: The crosshair lands strictly inside the intended clickable action control described by `target_description` "
            "(NOT on an adjacent decoy item, wrong row, dropdown header, or static label).\n"
            "If rejecting due to pixel/target mismatch, set `failure_layer='GUI_GROUNDING'` and optionally provide `corrected_box_id` or `corrected_xy`: [x, y].\n"
            "Return ONLY a JSON object:\n"
            '{"verdict": "APPROVE" | "REJECT", '
            '"failure_layer": "NONE" | "EXTRACTION" | "POLICY_SOLVER" | "GUI_GROUNDING" | "FORMAT" | "SCOPE_VIOLATION", '
            '"defect": "...", "fix_hint": "...", "corrected_box_id": int | null, "corrected_xy": [int, int] | null}'
        )

        payload: dict[str, Any] = {
            "instruction": instruction,
            "gui_intent": gui_intent,
            "policy_docs": policy_docs,
            "gui_notes": gui_notes,
            "confirmed_rules": (state.get("confirmed_rules") or [])[:20],
            "items_status": state.get("items_status") or {},
        }
        content_parts: list[dict[str, Any]] = []
        if crop_b64:
            content_parts.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{crop_b64}"}})
        if context_b64 and context_b64 != crop_b64:
            content_parts.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{context_b64}"}})
        content_parts.append({"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)})

        res = await self.dispatcher.complete(
            tier="v-pro",
            messages=[
                {"role": "system", "content": critic_system},
                {"role": "user", "content": content_parts},
            ],
            reasoning_effort="low",
            max_tokens=3584,
            response_format={"type": "json_object"},
            log_subcall_stage="gate_gui_critic",
            parent_step_id=parent_step_id,
            parent_tool_call_id=parent_tool_call_id,
        )
        return _parse_verdict(res.content), res.response_id
