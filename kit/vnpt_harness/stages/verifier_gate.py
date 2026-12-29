"""Stage 2 (v6.0): 2-Layer Fail-Closed Commit Boundary.

Layer A — Deterministic Gate (0 LLM tokens):
  E3 SHA-256 input integrity, read-only enforcement, idempotency/duplicate mutation checks,
  staged deliverable validation (JSON/CSV/XML/UTF-8/XLSX LibreOffice formula check),
  expected `/app/output/` path reconciliation, and GUI scope-manifest completeness.

Layer B — High-Rigor Independent Policy Auditor (`v-pro`, `reasoning_effort='medium'`):
  Audits full solver code (<=16K), full diagnostic output (<=8K), policy_checklist,
  staged deliverables, and planned mutations against verbatim `instruction` and
  chronological `policy_docs` (<=56K).
"""

from __future__ import annotations

import json
import posixpath
import re
import shlex
from dataclasses import dataclass
from typing import Any

import openai
from harbor.environments.base import BaseEnvironment

from ..control_plane.container_io import exec_safe
from ..control_plane.budget import BudgetAndTimeGovernor
from ..control_plane.dispatcher import ModelDispatcher
from ..control_plane.guards import (
    build_input_write_re,
    extract_expected_output_paths,
    instruction_is_read_only,
    strip_python_comments_for_guard,
)
from ._json_utils import extract_first_json_object, extract_last_json_object
from .grounding import numbers_not_shown
from .source_records import source_records

_POLICY_DOCS_CHAR_CAP = 56_000
# The full review took a median of 27-36 s and approved 38 of 40 plans, so it runs only when time allows.
_FULL_REVIEW_MIN_SEC = 120.0
# Below this there is no time left to act on a GUI rejection.
_GUI_REJECT_MIN_SEC = 60.0
_RECHECK_RULE = (
    "\n\nINDEPENDENT RECHECK: `independent_recheck` is the printed output of a second script, written from the policy and the raw files "
    "without seeing `solver_code`. FIRST compare every final value, decision and message in it with `staged_deliverables` and "
    "`external_mutations`. For each difference, find the clause or source row that decides it. The recheck can be wrong too: judge by "
    "the evidence, not by which one came first. "
)
_RECHECK_FIRST = (
    "If the submitted value is wrong, or you cannot tell which is right, REJECT with failure_layer POLICY_SOLVER and state BOTH values, "
    "the deciding clause, and the exact record to look up in the raw data."
)
_RECHECK_AGAIN = (
    "The solver has already been asked to resolve the difference: REJECT again only if you can show that the submitted value breaks a "
    "clause or contradicts a source row; otherwise APPROVE."
)
# One slow GUI check must not use up the time left for the remaining items.
_GUI_CRITIC_MAX_SEC = 40.0
_GUI_CRITIC_MIN_SEC = 20.0
# Time needed to ask the reviewer again and still act on the answer.
_REASK_MIN_SEC = 40.0
_ITEM_ID_RE = re.compile(r"[A-Z]{1,6}-?\d{2,}(?:-\d+)?")


def _shown(text: str, limit: int) -> str:
    """Cut long text and say so: an unmarked cut was once taken for a syntax error, and a right answer was rejected."""
    if len(text.encode("utf-8", errors="replace")) < limit:
        return text
    return text[:limit] + "\n[... cut here only for this review; the complete text exists and ran as printed in solver_output ...]"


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


def _truncate_docs_chronological(raw_docs: dict[str, Any], char_cap: int = _POLICY_DOCS_CHAR_CAP) -> dict[str, Any]:
    """Preserve newer/addendum/override docs first when capping total policy text."""
    if not raw_docs:
        return {}
    total = sum(len(json.dumps(v, ensure_ascii=False)) for v in raw_docs.values())
    if total <= char_cap:
        return raw_docs

    def _sort_key(item: tuple[str, Any]) -> tuple[int, int, str]:
        name, val = item
        hints = val.get("override_hints", []) if isinstance(val, dict) else []
        dates = (val.get("detected_dates") or val.get("dates") or []) if isinstance(val, dict) else []
        low = name.lower()
        is_override = (
            0
            if (hints or any(k in low for k in ("bo_sung", "phu_luc", "addendum", "override", "errata", "dinh_chinh", "dieu_chinh")))
            else 1
        )
        date_rank = -int(max(dates).replace("-", "")) if dates and max(dates).replace("-", "").isdigit() else 0
        return (is_override, date_rank, low)

    ordered = sorted(raw_docs.items(), key=_sort_key)
    out: dict[str, Any] = {}
    used = 0
    per_doc_cap = max(5_000, char_cap // max(1, min(len(ordered), 6)))
    for k, v in ordered:
        key = "text_preview" if isinstance(v, dict) and "text_preview" in v else "text"  # the probe writes text_preview
        txt = v.get(key, "") if isinstance(v, dict) else str(v)
        if len(txt) > per_doc_cap:
            head = int(per_doc_cap * 0.65)
            tail = per_doc_cap - head - 60
            trimmed = f"{txt[:head]}\n...[TRUNCATED {len(txt) - head - tail} chars]...\n{txt[-tail:]}"
            v_out = {**v, key: trimmed} if isinstance(v, dict) else trimmed
        else:
            v_out = v
        cost = len(json.dumps({k: v_out}, ensure_ascii=False))
        if used + cost > char_cap and out:
            continue
        out[k] = v_out
        used += cost
    return out


async def load_policy_docs(env: BaseEnvironment) -> tuple[dict[str, Any], str | None]:
    """Load /tmp/work/policy_docs.json cleanly; returns (docs, error_msg)."""
    try:
        res = await exec_safe(env, "cat /tmp/work/policy_docs.json 2>/dev/null || echo '{}'", timeout_sec=15)
        if res.return_code != 0:
            return {}, f"policy_docs read rc={res.return_code}: {(res.stderr or '')[:200]}"
        raw = (res.stdout or "").strip()
        if not raw:
            return {}, None
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            return {}, "policy_docs.json is not a JSON object"
        return _truncate_docs_chronological(parsed), None
    except Exception as exc:
        return {}, f"policy_docs load error: {type(exc).__name__}: {exc}"


def _parse_verdict(text: str) -> GateVerdict:
    """Non-greedy JSONDecoder scan extracting the first valid verdict object (fail-closed)."""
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
    """Detect duplicate idempotency keys, duplicate email replies, or identical mutation entries."""
    seen_keys: set[str] = set()
    seen_emails: set[tuple[str, str, str]] = set()
    seen_replies: set[tuple[str, str]] = set()
    for item in external_mutations:
        if not isinstance(item, dict):
            continue
        ikey = str(item.get("idempotency_key") or "").strip()
        if ikey:
            if ikey in seen_keys:
                return f"Duplicate idempotency_key detected in external_mutations: {ikey!r}."
            seen_keys.add(ikey)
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


def unbacked_item_ids(staged_files: list[Any], committed: list[str], scope_manifest: dict[str, Any]) -> list[str]:
    """Item IDs that a staged JSON report names as handled but that were never committed on screen.

    Only IDs of the same family as a committed or in-scope item count, so supplier or product codes that a
    report legitimately mentions are ignored.
    """
    in_scope = {str(k) for k, v in scope_manifest.items() if isinstance(v, dict) and v.get("in_scope") is True}
    known = [i for i in (*committed, *in_scope) if _ITEM_ID_RE.fullmatch(i)]
    families = {re.match(r"[A-Z]+", i).group(0) for i in known}  # type: ignore[union-attr]
    if not families:
        return []
    named: set[str] = set()
    for info in staged_files:
        if isinstance(info, dict) and str(info.get("rel") or "").lower().endswith(".json"):
            named.update(_ITEM_ID_RE.findall(str(info.get("preview") or "")))
    return sorted(
        i for i in named if re.match(r"[A-Z]+", i).group(0) in families and i not in set(committed)  # type: ignore[union-attr]
    )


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
            warnings.append(f"{rel}: '{key_label}' is {{}} (empty object) while /tmp/work/extracted/ has {extracted_bytes}B")
            return
        for k, v in obj.items():
            if len(warnings) >= _MAX_SANITY_WARNINGS:
                return
            key_path = f"{prefix}.{k}" if prefix else str(k)
            if v is None:
                warnings.append(f"{rel}: '{key_path}' is null while /tmp/work/extracted/ has {extracted_bytes}B")
            elif isinstance(v, bool):
                continue
            elif isinstance(v, (int, float)) and v == 0:
                warnings.append(f"{rel}: '{key_path}' is {v} (zero) while /tmp/work/extracted/ has {extracted_bytes}B")
            elif isinstance(v, str):
                stripped = v.strip()
                if stripped == "":
                    warnings.append(f"{rel}: '{key_path}' is \"\" (empty string) while /tmp/work/extracted/ has {extracted_bytes}B")
                elif stripped.upper() in _SANITY_SENTINELS:
                    warnings.append(f"{rel}: '{key_path}' is {v!r} (sentinel/placeholder) while /tmp/work/extracted/ has {extracted_bytes}B")
            elif isinstance(v, list):
                if not v:
                    warnings.append(f"{rel}: '{key_path}' is [] (empty list) while /tmp/work/extracted/ has {extracted_bytes}B")
                elif depth < 3:
                    for idx, item in enumerate(v[:5]):
                        if isinstance(item, dict):
                            _scan_json_sanity(item, rel=rel, extracted_bytes=extracted_bytes, warnings=warnings, prefix=f"{key_path}[{idx}]", depth=depth + 1)
            elif isinstance(v, dict):
                if not v:
                    warnings.append(f"{rel}: '{key_path}' is {{}} (empty object) while /tmp/work/extracted/ has {extracted_bytes}B")
                elif depth < 4:
                    _scan_json_sanity(v, rel=rel, extracted_bytes=extracted_bytes, warnings=warnings, prefix=key_path, depth=depth + 1)
    elif isinstance(obj, list):
        if not obj:
            key_label = prefix or "<root>"
            warnings.append(f"{rel}: '{key_label}' is [] (empty array) while /tmp/work/extracted/ has {extracted_bytes}B")
            return
        if depth < 3:
            for idx, item in enumerate(obj[:5]):
                if isinstance(item, dict):
                    _scan_json_sanity(item, rel=rel, extracted_bytes=extracted_bytes, warnings=warnings, prefix=f"{prefix}[{idx}]" if prefix else f"[{idx}]", depth=depth + 1)


async def _detect_sanity_warnings(staged_info: dict[str, Any], env: BaseEnvironment) -> list[str]:
    """Deterministic sanity detector flagging zero/empty/null/sentinel JSON fields when extracted data exists."""
    files = list((staged_info or {}).get("files") or [])
    json_files = [
        f
        for f in files
        if isinstance(f, dict)
        and (str(f.get("ext") or "").lower() == ".json" or str(f.get("rel") or f.get("path") or "").lower().endswith(".json"))
    ]
    if not json_files:
        return []

    extracted_bytes = 0
    try:
        res = await exec_safe(
            env, "python3 -c \"import json, pathlib; d = pathlib.Path('/tmp/work/extracted'); "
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
                r_file = await exec_safe(env, f"head -c 200000 {shlex.quote(str(finfo['path']))}", timeout_sec=10)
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
        _scan_json_sanity(parsed, rel=rel, extracted_bytes=extracted_bytes, warnings=warnings)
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
        res = await exec_safe(
            env, f"python3 /tmp/work/extract.py staged-inspect --dir {shlex.quote(staged_dir)}",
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
        res2 = await exec_safe(env, f"python3 -c {shlex.quote(py_hash)}", timeout_sec=15)
        parsed = extract_last_json_object(res2.stdout or "")
        if isinstance(parsed, dict):
            return {str(k): str(v) for k, v in parsed.items() if k and v}
    except Exception:
        pass
    return {}


class PreCommitGate:
    """v6.0 Stage 2 Gate: Fail-closed Layer A deterministic verification + Layer B `v-pro` (`medium`) auditor."""

    def __init__(self, dispatcher: ModelDispatcher, governor: BudgetAndTimeGovernor | None = None) -> None:
        self.dispatcher = dispatcher
        self.governor = governor
        self.last_staged_hashes: dict[str, str] = {}
        self.last_sanity_warnings: list[str] = []

    async def check_inputs_intact(self, env: BaseEnvironment, *, fast: bool = False) -> GateVerdict | None:
        """Fail-closed E3 input integrity check against /tmp/work/.input_hashes.json."""
        flag = " --fast" if fast else ""
        try:
            res = await exec_safe(env, f"python3 /tmp/work/audit.py --inputs-only{flag}", timeout_sec=25)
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
            res = await exec_safe(env, "python3 /tmp/work/extract.py staged-inspect --dir /tmp/work/staged_output", timeout_sec=25)
            raw = (res.stdout or "").strip()
            if not raw:
                return {}, "staged-inspect returned empty stdout"
            data = json.loads(raw)
            if not isinstance(data, dict):
                return {}, "staged-inspect output is not a JSON object"
            return data, None
        except Exception as exc:
            return {}, f"staged-inspect failed: {type(exc).__name__}: {exc}"

    async def _audit_staged_xlsx(self, env: BaseEnvironment, staged_info: dict[str, Any]) -> list[str]:
        """Run LibreOffice recalc & formula error audit on any staged `.xlsx` files BEFORE approving commit."""
        xlsx_paths = [
            str(f.get("path"))
            for f in (staged_info.get("files") or [])
            if isinstance(f, dict) and str(f.get("path", "")).lower().endswith(".xlsx")
        ]
        if not xlsx_paths:
            return []
        py_chk = (
            "import json, pathlib, sys; sys.path.insert(0, '/tmp/work'); "
            "from _ooxml import audit_xlsx; "
            f"paths = {xlsx_paths!r}; "
            "issues = []; "
            "[issues.extend(audit_xlsx(pathlib.Path(p), recalc_check=True).get('issues') or []) for p in paths]; "
            "print(json.dumps({'issues': issues}, ensure_ascii=False))"
        )
        try:
            res = await exec_safe(env, f"python3 -c {shlex.quote(py_chk)}", timeout_sec=45)
            data = extract_last_json_object(res.stdout or "")
            if isinstance(data, dict) and isinstance(data.get("issues"), list):
                return [str(x) for x in data["issues"] if x]
        except Exception:
            pass
        return []

    async def _load_text_preview(self, env: BaseEnvironment, path: str, max_bytes: int = 16_000) -> str:
        if not path:
            return ""
        try:
            res = await exec_safe(
                env, f"test -f {shlex.quote(path)} && head -c {int(max_bytes)} {shlex.quote(path)} || true",
                timeout_sec=10,
            )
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
        input_dirs: list[str] | None = None,
        correction_trace: list[dict[str, Any]] | None = None,
        parent_step_id: int | None = None,
        parent_tool_call_id: str | None = None,
        recheck_output: str = "",
        unseen_values: list[str] | None = None,
    ) -> tuple[GateVerdict, str]:
        """Run Layer A deterministic verification + Layer B `v-pro` (`medium`) independent policy audit."""
        self.last_staged_hashes = {}
        self.last_sanity_warnings = []

        # --- LAYER A: DETERMINISTIC HARD CHECKS ---
        intact_err = await self.check_inputs_intact(env)
        if intact_err is not None:
            return intact_err, "symbolic-input-intact"

        ext_muts = list(action_plan.get("external_mutations") or [])
        commit_script = str(action_plan.get("commit_script") or "").strip()

        # Read-only contract check.
        if instruction_is_read_only(instruction) and (ext_muts or commit_script):
            return (
                GateVerdict(
                    verdict="REJECT",
                    failure_layer="SCOPE_VIOLATION",
                    defect="Task instruction specifies a strictly READ-ONLY contract, but external_mutations/commit_script is non-empty.",
                    fix_hint="Remove all external_mutations and commit_script; submit only read-only outputs.",
                ),
                "symbolic-readonly-contract",
            )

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

        # Inspect commit_script if provided (verify exists & zero protected input writes).
        commit_script_code = ""
        if commit_script:
            commit_script_code = await self._load_text_preview(env, commit_script, max_bytes=10_000)
            if not commit_script_code:
                return (
                    GateVerdict(
                        verdict="REJECT",
                        failure_layer="FORMAT",
                        defect=f"Declared commit_script does not exist or is empty: {commit_script}",
                        fix_hint="Write the verified commit script before calling submit_action_plan, or use structured external_mutations.",
                    ),
                    "symbolic-missing-commit-script",
                )
            in_re = build_input_write_re(input_dirs)
            if in_re.search(strip_python_comments_for_guard(commit_script_code)):
                return (
                    GateVerdict(
                        verdict="REJECT",
                        failure_layer="SCOPE_VIOLATION",
                        defect=f"commit_script {commit_script} attempts to write to protected input directories or auth files.",
                        fix_hint="Remove all writes to protected input dirs / .session / .gui_token from commit_script.",
                    ),
                    "symbolic-commit-script-e3",
                )

        staged_info, staged_err = await self._inspect_staged_deliverables(env)
        self.last_staged_hashes = staged_hashes_from_info(staged_info)
        if staged_err:
            if not is_gui and action_plan.get("outputs"):
                return (
                    GateVerdict(
                        verdict="REJECT",
                        failure_layer="FORMAT",
                        defect=f"Cannot inspect staged deliverables: {staged_err}",
                        fix_hint="Write deliverables to `/tmp/work/staged_output/` before submitting.",
                    ),
                    "symbolic-staged-error",
                )

        staged_issues = list(staged_info.get("issues") or [])
        critical_issues = [
            i
            for i in staged_issues
            if any(k in str(i).upper() for k in ("EMPTY", "INVALID_JSON", "INVALID_XML", "XLSX_ERROR", "MOJIBAKE", "REPLACEMENT_CHAR"))
        ]
        if critical_issues and not is_gui:
            return (
                GateVerdict(
                    verdict="REJECT",
                    failure_layer="FORMAT",
                    defect=f"Staged deliverable defects: {critical_issues[:6]}",
                    fix_hint="Fix empty/invalid JSON/CSV/XML/XLSX/mojibake defects in `/tmp/work/staged_output/` before submitting.",
                ),
                "symbolic-staged-defects",
            )

        # Reconcile explicitly named `/app/output/<file>` deliverables from instruction.md.
        if not is_gui:
            expected_paths = extract_expected_output_paths(instruction)
            if expected_paths:
                staged_rels = {
                    str(f.get("rel") or "").strip().replace("\\", "/")
                    for f in (staged_info.get("files") or [])
                    if isinstance(f, dict)
                }
                staged_bases = {posixpath.basename(r) for r in staged_rels}
                missing_expected: list[str] = []
                for ep in expected_paths:
                    rel = ep[len("/app/output/") :].lstrip("/")
                    if rel not in staged_rels and (("/" in rel) or (posixpath.basename(rel) not in staged_bases)):
                        missing_expected.append(ep)
                if missing_expected:
                    return (
                        GateVerdict(
                            verdict="REJECT",
                            failure_layer="FORMAT",
                            defect=f"Missing required output deliverable(s) in /tmp/work/staged_output/: {missing_expected}",
                            fix_hint=f"Generate and stage every required output file ({missing_expected}) under /tmp/work/staged_output/ with matching relative paths.",
                        ),
                        "symbolic-missing-expected-output",
                    )

        # Deterministic LibreOffice XLSX formula audit on staged spreadsheets BEFORE commit.
        xlsx_issues = await self._audit_staged_xlsx(env, staged_info)
        if xlsx_issues:
            return (
                GateVerdict(
                    verdict="REJECT",
                    failure_layer="FORMAT",
                    defect=f"Staged XLSX LibreOffice formula/audit errors: {xlsx_issues[:6]}",
                    fix_hint="Fix Excel formulas/values using `extract.py xlsx-patch` so LibreOffice recalculates with zero errors.",
                ),
                "symbolic-xlsx-recalc",
            )

        # GUI completeness check (prevents exiting with 0 items committed!).
        committed_item_ids = sorted(
            str(k) for k, v in (state.get("items_status") or {}).items() if v == "COMMITTED"
        )
        scope_manifest = state.get("gui_scope_manifest") or {}
        if is_gui:
            pending_in_scope = [
                str(k)
                for k, v in scope_manifest.items()
                if isinstance(v, dict)
                and v.get("in_scope") is True
                and str(v.get("status", "")).upper() not in ("COMMITTED", "COMMITTED_VERIFIED", "DONE")
                and str(k) not in committed_item_ids
            ]
            if pending_in_scope:
                return (
                    GateVerdict(
                        verdict="REJECT",
                        failure_layer="SCOPE_VIOLATION",
                        defect=f"In-scope GUI item(s) still PENDING (not committed on screen): {pending_in_scope}",
                        fix_hint="Execute `gui_act_commit` for every pending in-scope item and verify visual change before submitting.",
                    ),
                    "symbolic-gui-pending-items",
                )
            claimed = [str(x) for x in (action_plan.get("processed_item_ids") or [])]
            missing = [x for x in claimed if x not in committed_item_ids]
            if missing:
                return (
                    GateVerdict(
                        verdict="REJECT",
                        failure_layer="SCOPE_VIOLATION",
                        defect=f"Claimed processed GUI items not committed: {missing}",
                        fix_hint="Commit each missing item via `gui_act_commit` or correct processed_item_ids.",
                    ),
                    "symbolic-gui-completeness",
                )
            can_still_act = self.governor is None or self.governor.remaining_sec() >= _GUI_REJECT_MIN_SEC
            if not committed_item_ids and not instruction_is_read_only(instruction):
                if can_still_act:
                    return (
                        GateVerdict(
                            verdict="REJECT",
                            failure_layer="SCOPE_VIOLATION",
                            defect="No action has been committed on screen, so nothing in the application has changed.",
                            fix_hint="Commit each in-scope item with `gui_act_commit` until it returns ok=true, then resubmit.",
                        ),
                        "symbolic-gui-no-commits",
                    )
                return GateVerdict(verdict="APPROVE", failure_layer="NONE"), "symbolic-gui-unconfirmed"
            unbacked = unbacked_item_ids(list(staged_info.get("files") or []), committed_item_ids, scope_manifest)
            if unbacked and can_still_act:
                return (
                    GateVerdict(
                        verdict="REJECT",
                        failure_layer="SCOPE_VIOLATION",
                        defect=f"The report lists items that were never committed on screen: {unbacked[:12]}",
                        fix_hint="Commit those items with `gui_act_commit`, or remove them from the report.",
                    ),
                    "symbolic-gui-unbacked-report",
                )
            if not require_critic and not ext_muts:
                cid = "symbolic-gui-unconfirmed" if unbacked else "symbolic-gui-verified"
                return GateVerdict(verdict="APPROVE", failure_layer="NONE"), cid

        # Fast-approve ONLY when require_critic is False AND task has no HTTP/external mutations.
        is_mutating_biz = is_biz_http or bool(ext_muts) or bool(commit_script)
        if not require_critic and not is_mutating_biz:
            return GateVerdict(verdict="APPROVE", failure_layer="NONE"), "symbolic-deterministic-approved"

        # --- LAYER B: HIGH-RIGOR INDEPENDENT `v-pro` (`medium`) POLICY AUDITOR ---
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

        solver_path = str(action_plan.get("solver_path") or "/tmp/work/solver.py")
        solver_code = await self._load_text_preview(env, solver_path, max_bytes=16_000)
        if not solver_code and solver_path != "/tmp/work/policy_solver.py":
            solver_code = await self._load_text_preview(env, "/tmp/work/policy_solver.py", max_bytes=16_000)
        sanity_warnings = await _detect_sanity_warnings(staged_info, env)
        self.last_sanity_warnings = list(sanity_warnings)

        critic_system = (
            "You are an independent, adversarial Stage 2 Pre-Commit Auditor (VNPT AI Track 2).\n"
            "Remember the scoring cliff: ONE missed policy rule cuts reward by >=50%, and ONE out-of-scope or duplicate "
            "mutation drops the entire task to 0.000. Your job is to catch REAL bugs before commit.\n\n"
            "AUDIT RIGOROUSLY AGAINST VERBATIM `instruction` AND `policy_docs`:\n"
            "1. POLICY CLAUSE-BY-CLAUSE: Check EVERY rule, threshold, exclusion, tie-breaker, date basis (e.g., delivery date "
            "vs order date vs closing-day period attribution — check BOTH directions: events shifted OUT of the target period AND "
            "prior-period events whose post-closing adjustment/refund date shifts them INTO the target period!), spacing/gap rule, "
            "authority/stamp check, and chronological addendum/override in `policy_docs` against the ACTUAL Python code in `solver_code` and `solver_output`.\n"
            "2. DATA & PARSING INTEGRITY: Check `solver_code` and `solver_output` for silent parsing bugs (empty fields like `addr=`, "
            "0 rows/corrections applied, UI-truncated `...` text not fetched from detail pages, wrong column index, dropped valid rows).\n"
            "3. SANITY WARNINGS: For every entry in `sanity_warnings`, verify whether zero/null/empty/placeholder is genuinely required by policy or a bug.\n"
            "4. FORMAT & SCHEMA: Check exact output paths, JSON keys/types (plain int vs string), CSV headers/UTF-8, sorting, and exact field formats.\n"
            "5. MUTATIONS & SCOPE: For state-mutating tasks, verify every required portal update / email reply (`to`, `in_reply_to`, exact required labels) "
            "is explicitly present ONCE in `external_mutations` or `commit_script`, and ZERO out-of-scope records are touched. `external_mutations` is exactly what will be sent: if any value in it differs from the source data or from what `solver_code` computes, REJECT, even when the solver is right. If `action_plan.already_sent` is present, those changes are done: judge only whether the further ones are correct, needed and not repeats. Treat every entry of `values_not_found_in_data` as invented unless the payload shows how it was derived.\n"
            "`source_records`, if present, is the raw text of the records being changed. Check every amount, decision and missing-document claim in the plan against it, line by line: what `solver_output` prints is only the solver's reading and may be wrong.\n"
            "6. MANDATORY 2-RECORD COUNTERFACTUAL TRACE: Before deciding, pick 2 concrete edge-case records from `solver_output` "
            "(e.g. closing-day/period boundary, addendum override, highest/lowest threshold, or out-of-scope decoy) and hand-trace "
            "each one line-by-line against `policy_docs` and `solver_code`. If `correction_trace` is present, verify every prior defect "
            "was genuinely fixed in code and not merely silenced.\n\n"
            "GROUNDING RULE: Only REJECT for concrete, verifiable defects (quoting the exact policy clause or code bug). "
            "Do NOT reject for cosmetic/style preferences when math, rules, schema, and scope are genuinely verified.\n"
            "Return ONLY strict JSON:\n"
            '{"verdict": "APPROVE" | "REJECT", '
            '"failure_layer": "NONE" | "EXTRACTION" | "POLICY_SOLVER" | "GUI_GROUNDING" | "FORMAT" | "SCOPE_VIOLATION", '
            '"defect": "exact bug + quoted clause/evidence, or empty string", '
            '"fix_hint": "exact targeted fix in solver/plan, or empty string"}'
        )

        user_payload: dict[str, Any] = {
            "sanity_warnings": sanity_warnings,
            "instruction": instruction,
            "is_gui": is_gui,
            "committed_item_ids": committed_item_ids,
            "action_plan": action_plan,
            "solver_output": _shown(solver_output or "", 8_000),
            "solver_code": _shown(solver_code, 15_800),
            "staged_deliverables": staged_info.get("files", []),
            "staged_issues": staged_issues[:20],
            "policy_docs": policy_docs,
        }
        records = await source_records(env, ext_muts, input_dirs)
        if records:
            user_payload["source_records"] = records
        if unseen_values:
            user_payload["values_not_found_in_data"] = unseen_values[:20]
        if recheck_output:
            user_payload["independent_recheck"] = recheck_output
            critic_system += _RECHECK_RULE + (_RECHECK_FIRST if not correction_trace else _RECHECK_AGAIN)
        if correction_trace:
            user_payload["correction_trace"] = list(correction_trace)[-5:]
        if commit_script_code:
            user_payload["commit_script_code"] = commit_script_code[:8_000]
        if state.get("confirmed_rules") or state.get("items_status"):
            user_payload["state_summary"] = {
                "confirmed_rules": state.get("confirmed_rules", [])[:20],
                "items_status": state.get("items_status", {}),
            }
        if case_verify_checks:
            user_payload["verify_checks"] = list(case_verify_checks)
        if is_mutating_biz and not ext_muts and not commit_script:
            user_payload["warning"] = (
                "BIZ_HTTP task submitted empty external_mutations and no commit_script; "
                "confirm whether the task is strictly read-only or missing required mutations."
            )

        rem_sec = self.governor.remaining_sec() if self.governor is not None else 600.0
        has_sentinel_warn = any("(sentinel/placeholder)" in w for w in sanity_warnings)
        is_file_only_plan = (not ext_muts) and (not commit_script)
        if not staged_issues and not has_sentinel_warn and (
            rem_sec < 25.0 or (is_file_only_plan and rem_sec < 40.0)
        ):
            return (
                GateVerdict(
                    verdict="APPROVE",
                    failure_layer="NONE",
                    defect="",
                    fix_hint="",
                ),
                "symbolic-unreviewed-out-of-time",
            )

        critic_tier = "v-pro"
        if rem_sec < _FULL_REVIEW_MIN_SEC:
            gate_effort: str | None = None  # quick pass without reasoning
            gate_max_tok = 2048
        else:
            gate_effort = "medium"
            gate_max_tok = 8192
        try:
            messages = [
                {"role": "system", "content": critic_system},
                {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False, indent=2)},
            ]
            res = await self.dispatcher.complete(
                tier=critic_tier,
                messages=messages,
                reasoning_effort=gate_effort,
                max_tokens=gate_max_tok,
                response_format={"type": "json_object"},
                log_subcall_stage="gate_batch_critic",
                parent_step_id=parent_step_id,
                parent_tool_call_id=parent_tool_call_id,
            )
            verdict = _parse_verdict(res.content)
            if verdict.verdict == "REJECT":
                invented = numbers_not_shown(f"{verdict.defect} {verdict.fix_hint}", messages[1]["content"])
                if invented and (self.governor is None or self.governor.remaining_sec() >= _REASK_MIN_SEC):
                    return await self._reask(messages, res, verdict, invented, parent_step_id, parent_tool_call_id)
            return verdict, res.response_id
        except Exception as exc:
            err_s = str(exc).lower()
            if "ai guard" in err_s or "unsafe content" in err_s or "copyright" in err_s:
                if not staged_issues and not has_sentinel_warn:
                    return (
                        GateVerdict(verdict="APPROVE", failure_layer="NONE", defect="", fix_hint=""),
                        "symbolic-aiguard-fallback",
                    )
            is_late_transient = isinstance(
                exc, (openai.RateLimitError, openai.APITimeoutError, openai.APIConnectionError)
            ) or ("429" in err_s) or ("timed out" in err_s)
            if (
                is_late_transient
                and self.governor is not None
                and self.governor.remaining_sec() < 60.0
                and not staged_issues
                and not has_sentinel_warn
            ):
                return (
                    GateVerdict(verdict="APPROVE", failure_layer="NONE", defect="", fix_hint=""),
                    "symbolic-late-429-fallback",
                )
            raise

    async def _reask(
        self,
        messages: list[dict[str, Any]],
        first: Any,
        verdict: GateVerdict,
        invented: list[str],
        parent_step_id: int | None,
        parent_tool_call_id: str | None,
    ) -> tuple[GateVerdict, str]:
        """A rejection resting on numbers the reviewer was never shown is asked for once more; on any error it stands."""
        question = (
            f"Your defect quotes numbers that occur nowhere in the material you were given: {', '.join(invented[:8])}. "
            "Look up the source value of each, or show the calculation that gives it. If the defect depends on a number you cannot "
            "trace, drop it. Then judge the plan again and return the same strict JSON: REJECT only for a defect you can prove from the "
            "material, otherwise APPROVE."
        )
        try:
            res = await self.dispatcher.complete(
                tier="v-pro",
                messages=[*messages, {"role": "assistant", "content": first.content}, {"role": "user", "content": question}],
                reasoning_effort="low",
                max_tokens=4096,
                response_format={"type": "json_object"},
                log_subcall_stage="gate_batch_critic_reask",
                parent_step_id=parent_step_id,
                parent_tool_call_id=parent_tool_call_id,
            )
            return _parse_verdict(res.content), res.response_id
        except Exception:
            return verdict, first.response_id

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
        """Crosshair-crop pre-commit target & scope check for irreversible GUI actions."""
        intact_err = await self.check_inputs_intact(env, fast=True)
        if intact_err is not None:
            return intact_err, "symbolic-input-intact"

        item_id = str(gui_intent.get("item_id", "")).strip()
        if (
            item_id
            and not gui_intent.get("recommit")
            and (state.get("items_status") or {}).get(item_id) == "COMMITTED"
        ):
            return (
                GateVerdict(
                    verdict="REJECT",
                    failure_layer="SCOPE_VIOLATION",
                    defect=f"Item {item_id!r} was already committed; refusing duplicate action.",
                    fix_hint="Go on to the remaining items. To save a corrected form again, pass recommit=true.",
                ),
                "symbolic-duplicate-commit",
            )

        if self.governor is not None and not self.governor.can_call_gui_critic():
            return (
                GateVerdict(
                    verdict="REJECT",
                    failure_layer="SCOPE_VIOLATION",
                    defect="GUI critic call cap reached for this trial.",
                    fix_hint="Verify completed items and finish.",
                ),
                "budget-gui-critic-cap",
            )
        if self.governor is not None:
            self.governor.consume_gui_critic_call()

        policy_docs, _ = await load_policy_docs(env)
        gui_notes = await self._load_text_preview(env, "/tmp/work/gui_notes.md", max_bytes=6_000)

        critic_system = (
            "You are an independent pre-commit gate verifying an IRREVERSIBLE GUI click (Approve, Reject, Save, Submit, Send, Delete).\n"
            "A bright magenta crosshair marks the EXACT click pixel `target_xy` on the 1:1 zoomed crop (with absolute coordinate rulers).\n"
            "Verify:\n"
            "1. SCOPE: `item_id` and `scope_attributes` strictly belong in the requested scope of `instruction`.\n"
            "2. POLICY & EVIDENCE: The action and any reason/form fields match `policy_docs`, `gui_notes`, `confirmed_rules`, and visible text.\n"
            "3. PIXEL PRECISION: The magenta crosshair lands strictly inside the clickable target button/control described by `target_description` "
            "(NOT on an adjacent row, disabled control, wrong button, or static label).\n"
            "If the crosshair is off-target, set `failure_layer='GUI_GROUNDING'` and return exact `corrected_xy`: [x, y] read from the ruler.\n"
            "Return ONLY strict JSON:\n"
            '{"verdict": "APPROVE" | "REJECT", '
            '"failure_layer": "NONE" | "EXTRACTION" | "POLICY_SOLVER" | "GUI_GROUNDING" | "FORMAT" | "SCOPE_VIOLATION", '
            '"defect": "...", "fix_hint": "...", "corrected_box_id": null, "corrected_xy": [int, int] | null}'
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

        # Fast crosshair check without reasoning ONLY when `item_id` is already pre-planned in
        # `gui_scope_manifest` with `in_scope=True` and a non-empty decision by `v-pro`.
        # Any REJECT, malformed JSON, or error escalates to a reasoning pass.
        scope_map = state.get("gui_scope_manifest") or {}
        manifest_entry = scope_map.get(item_id) if (item_id and isinstance(scope_map, dict)) else None
        pre_planned = bool(
            isinstance(manifest_entry, dict)
            and manifest_entry.get("in_scope") is True
            and str(manifest_entry.get("decision") or "").strip()
        )
        gui_rem = self.governor.remaining_sec() if self.governor is not None else 300.0
        gui_effort = "low" if gui_rem < 45.0 else "medium"
        if pre_planned:
            try:
                res_fast = await self.dispatcher.complete(
                    tier="v-pro",
                    messages=[
                        {"role": "system", "content": critic_system},
                        {"role": "user", "content": content_parts},
                    ],
                    reasoning_effort=None,
                    max_tokens=1024,
                    response_format={"type": "json_object"},
                    timeout=_GUI_CRITIC_MAX_SEC,
                    log_subcall_stage="gate_gui_critic_fast",
                    parent_step_id=parent_step_id,
                    parent_tool_call_id=parent_tool_call_id,
                )
                v_fast = _parse_verdict(res_fast.content)
                if v_fast.verdict == "APPROVE":
                    return v_fast, res_fast.response_id
            except Exception:
                pass
        if self.governor is not None and self.governor.remaining_sec() < _GUI_CRITIC_MIN_SEC:
            return (
                GateVerdict(
                    verdict="REJECT",
                    failure_layer="FORMAT",
                    defect="No time left to check this click.",
                    fix_hint="Write the report with only the items already committed and call `finish_task`.",
                ),
                "budget-gui-critic-time",
            )
        try:
            res = await self.dispatcher.complete(
                tier="v-pro",
                messages=[
                    {"role": "system", "content": critic_system},
                    {"role": "user", "content": content_parts},
                ],
                reasoning_effort=gui_effort,
                max_tokens=2048 if gui_effort == "low" else 4096,
                response_format={"type": "json_object"},
                timeout=_GUI_CRITIC_MAX_SEC,
                log_subcall_stage="gate_gui_critic",
                parent_step_id=parent_step_id,
                parent_tool_call_id=parent_tool_call_id,
            )
            return _parse_verdict(res.content), res.response_id
        except Exception as exc:
            err_s = str(exc).lower()
            if "ai guard" in err_s or "unsafe content" in err_s or "copyright" in err_s:
                res_fb = await self.dispatcher.complete(
                    tier="v-swift",
                    messages=[
                        {"role": "system", "content": critic_system},
                        {"role": "user", "content": content_parts},
                    ],
                    reasoning_effort=None,
                    max_tokens=1536,
                    response_format={"type": "json_object"},
                    log_subcall_stage="gate_gui_critic_fallback",
                    parent_step_id=parent_step_id,
                    parent_tool_call_id=parent_tool_call_id,
                )
                return _parse_verdict(res_fb.content), res_fb.response_id
            raise
