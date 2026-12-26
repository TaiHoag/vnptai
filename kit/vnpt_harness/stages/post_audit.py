"""Stage 6: Deterministic post-audit, recursive staged promotion, read-back, and bounded repair."""

from __future__ import annotations

import json
import posixpath
import re
import shlex
from dataclasses import dataclass, field
from typing import Any

from harbor.environments.base import BaseEnvironment

from ..control_plane.budget import BudgetAndTimeGovernor
from ..control_plane.container_io import exec_safe, upload_text
from ..control_plane.dispatcher import ModelDispatcher
from ..control_plane.guards import check_shell_command
from ._json_utils import extract_first_json_object, extract_last_json_object
from .verifier_gate import _detect_sanity_warnings

_AUTO_PROMOTE_DELIVERABLE_EXTS = frozenset({
    ".json", ".csv", ".tsv", ".xlsx", ".xls", ".txt", ".md",
    ".ini", ".env", ".conf", ".cfg", ".service", ".timer", ".socket", ".jobs", ".cron", ".rules",
    ".pdf", ".xml", ".docx", ".doc", ".yaml", ".yml", ".toml", ".sql",
    ".html", ".htm", ".png", ".jpg", ".jpeg", ".gz", ".zip", ".ics", ".eml",
})
_SCRATCH_BASENAME_RE = re.compile(
    r"(?:^(?:action_plan|email_plan|email_responses|mutation_plan|debug|scratch|tmp)(?:\.[^.]+)?$"
    r"|_(?:plan|responses|debug|scratch|tmp)\.json$)",
    flags=re.I,
)


@dataclass
class AuditReport:
    passed: bool
    input_intact_ok: bool | None
    issues: list[str] = field(default_factory=list)
    output_files: list[dict[str, Any]] = field(default_factory=list)
    readback_ok: bool | None = None
    readback_notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "input_intact_ok": self.input_intact_ok,
            "issues": list(self.issues),
            "output_files": list(self.output_files),
            "readback_ok": self.readback_ok,
            "readback_notes": list(self.readback_notes),
        }


def _parse_last_json_obj(raw: str) -> dict[str, Any]:
    return extract_last_json_object(raw) or {}


async def run_post_audit(
    env: BaseEnvironment,
    *,
    allow_empty_output: bool = False,
    require_cached_values: bool = False,
) -> AuditReport:
    """Execute /tmp/work/audit.py deterministically (fail-closed tri-state input_intact_ok)."""
    flags = []
    if allow_empty_output:
        flags.append("--allow-empty-output")
    if require_cached_values:
        flags.append("--require-cached-values")
    cmd = f"python3 /tmp/work/audit.py {' '.join(flags)}".strip()
    try:
        res = await env.exec(cmd, timeout_sec=60)
    except Exception as exc:
        return AuditReport(
            passed=False,
            input_intact_ok=None,
            issues=[f"POST_AUDIT_EXEC_EXCEPTION: {type(exc).__name__}: {exc}"],
        )

    data = _parse_last_json_obj(res.stdout or "")
    if not data:
        return AuditReport(
            passed=False,
            input_intact_ok=None,
            issues=[f"POST_AUDIT_EXEC_FAILED: rc={res.return_code} stderr={(res.stderr or '')[:300]}"],
        )
    intact_raw = data.get("input_intact_ok")
    intact: bool | None = intact_raw if isinstance(intact_raw, bool) else None
    passed = bool(data.get("passed", False)) and (intact is True)
    return AuditReport(
        passed=passed,
        input_intact_ok=intact,
        issues=list(data.get("issues", [])),
        output_files=list(data.get("output_files", [])),
    )


def _normalize_allowed_paths(allowed_paths: list[str] | None) -> set[str] | None:
    if not allowed_paths:
        return None
    norm_set: set[str] = set()
    for raw_p in allowed_paths:
        s = str(raw_p).strip().replace("\\", "/")
        if not s:
            continue
        for prefix in ("/app/output/", "/tmp/work/staged_output/"):
            if s.startswith(prefix):
                s = s[len(prefix) :]
                break
        s = s.lstrip("/")
        if s:
            norm_set.add(s)
            norm_set.add(posixpath.basename(s))
    return norm_set or None


async def _list_work_subdir_files(env: BaseEnvironment, subdir: str, limit: int = 40) -> list[dict[str, Any]]:
    py_list = (
        "import json, pathlib; "
        f"d = pathlib.Path({subdir!r}); "
        f"fs = [{{'path': str(p), 'size': p.stat().st_size}} for p in sorted(d.rglob('*'))[:{int(limit)}] if p.is_file()] if d.is_dir() else []; "
        "print(json.dumps(fs, ensure_ascii=False))"
    )
    try:
        res = await env.exec(f"python3 -c {shlex.quote(py_list)}", timeout_sec=10)
        raw = (res.stdout or "").strip()
        if res.return_code == 0 and raw.startswith("["):
            loaded = json.loads(raw)
            if isinstance(loaded, list):
                return loaded
    except Exception:
        pass
    return []


async def promote_staged_outputs_if_needed(
    env: BaseEnvironment,
    *,
    allow_auto_promote: bool,
    allowed_paths: list[str] | None = None,
    rejected_hashes: dict[str, str] | None = None,
    block_sentinel_garbage: bool = True,
) -> list[dict[str, Any]]:
    """Recursively promote staged deliverables (refusing stale rejected hashes, scratch files, and sentinel garbage)."""
    if not allow_auto_promote:
        return []
    # Only promote when /app/output/ is completely empty.
    try:
        chk = await env.exec(
            "python3 -c \"import pathlib; p=pathlib.Path('/app/output'); print('EMPTY' if not p.is_dir() or not any(p.rglob('*')) else 'NONEMPTY')\"",
            timeout_sec=10,
        )
        if "EMPTY" not in (chk.stdout or ""):
            return []
    except Exception:
        return []

    explicit_allowed = _normalize_allowed_paths(allowed_paths)
    rejected = {str(k).strip().replace("\\", "/"): str(v).strip() for k, v in (rejected_hashes or {}).items() if k and v}

    staged_info: dict[str, Any] = {}
    try:
        insp = await env.exec("python3 /tmp/work/extract.py staged-inspect --dir /tmp/work/staged_output", timeout_sec=20)
        staged_info = extract_last_json_object(insp.stdout or "") or {}
    except Exception:
        staged_info = {}

    effective_allowed: list[str] | None = None
    if isinstance(staged_info.get("files"), list):
        files = staged_info["files"]
        if not files:
            return []
        sentinel_rels: set[str] = set()
        if block_sentinel_garbage and explicit_allowed is None:
            sanity_warnings = await _detect_sanity_warnings(staged_info, env)
            sentinel_rels = {
                w.split(":", 1)[0].strip()
                for w in sanity_warnings
                if "(sentinel/placeholder)" in w
            }

        eligible_rels: list[str] = []
        for finfo in files:
            if not isinstance(finfo, dict):
                continue
            rel = str(finfo.get("rel") or "").strip().replace("\\", "/")
            if not rel:
                continue
            base = posixpath.basename(rel)
            ext = str(finfo.get("ext") or posixpath.splitext(base)[1]).lower()
            sha = str(finfo.get("sha256") or "").strip()

            # Refuse stale deliverables whose SHA-256 still matches a Gate-REJECTED snapshot.
            if rejected and sha:
                if rejected.get(rel) == sha or rejected.get(base) == sha:
                    continue

            if explicit_allowed is not None:
                if rel not in explicit_allowed and base not in explicit_allowed:
                    continue
            else:
                if _SCRATCH_BASENAME_RE.search(base):
                    continue
                if base != ".env" and ext not in _AUTO_PROMOTE_DELIVERABLE_EXTS:
                    continue
                if rel in sentinel_rels:
                    continue

            eligible_rels.append(rel)

        if not eligible_rels:
            return []
        effective_allowed = eligible_rels
    else:
        # Fail-closed when rejected hashes exist but live staged files cannot be inspected.
        if rejected:
            return []
        if explicit_allowed is not None:
            effective_allowed = sorted(explicit_allowed)

    cmd = "python3 /tmp/work/audit.py promote-staged"
    if effective_allowed:
        await upload_text(env, "/tmp/work/_allowed_promote.json", json.dumps(effective_allowed, ensure_ascii=False))
        cmd += " --allowed-json @/tmp/work/_allowed_promote.json"
    try:
        res = await env.exec(cmd, timeout_sec=25)
        data = _parse_last_json_obj(res.stdout or "")
        return list(data.get("promoted") or [])
    except Exception:
        return []


async def verify_post_commit_readback(
    env: BaseEnvironment,
    *,
    topology: str,
    audit_report: AuditReport,
    readback_urls: list[str] | None = None,
) -> AuditReport:
    """Topology-scoped read-back verification checking HTTP endpoints or CLI output integrity."""
    notes: list[str] = []
    ok = True

    if topology == "BIZ_HTTP" and readback_urls:
        clean_urls = [u for u in readback_urls[:6] if str(u).startswith("http")]
        if clean_urls:
            urls_json = shlex.quote(json.dumps(clean_urls))
            try:
                res = await env.exec(
                    f"python3 /tmp/work/extract.py fetch-pages --urls-json {urls_json}",
                    timeout_sec=25,
                )
                if res.return_code == 0 and res.stdout:
                    data = json.loads(res.stdout.strip())
                    results = list(data.get("pages") or data.get("results") or [])
                    failed = [r for r in results if not r.get("ok")]
                    if failed:
                        ok = False
                        notes.append(f"HTTP readback failed on {len(failed)}/{len(results)} URL(s)")
                    else:
                        notes.append(f"HTTP readback OK on {len(results)} URL(s)")
            except Exception as exc:
                ok = False
                notes.append(f"HTTP readback exception: {type(exc).__name__}: {exc}")
    elif topology == "CLI_DATA":
        if audit_report.output_files:
            notes.append(f"CLI readback: {len(audit_report.output_files)} output file(s) hashed & audited.")
        elif not audit_report.passed:
            ok = False
            notes.append("CLI readback: no valid output files present.")

    audit_report.readback_ok = ok
    audit_report.readback_notes = notes
    if not ok:
        audit_report.passed = False
        audit_report.issues.extend(notes)
    return audit_report


async def run_bounded_repair(
    *,
    env: BaseEnvironment,
    dispatcher: ModelDispatcher,
    governor: BudgetAndTimeGovernor,
    instruction: str,
    audit_report: AuditReport,
    input_dirs: list[str] | None = None,
    input_write_re: Any | None = None,
    allow_empty_output: bool = False,
    capabilities: dict[str, Any] | None = None,
) -> tuple[bool, AuditReport, str]:
    """Single bounded Stage 6 repair carrying Attempt-1 failure context, capabilities, and extracted inventory."""
    if governor.remaining_sec() < 45.0:
        return False, audit_report, "skipped: insufficient remaining time"
    if audit_report.input_intact_ok is not True:
        return False, audit_report, "skipped: E3 input integrity violated or unverifiable"

    extracted_files = await _list_work_subdir_files(env, "/tmp/work/extracted", limit=40)
    staged_files = await _list_work_subdir_files(env, "/tmp/work/staged_output", limit=25)

    repair_system = (
        "You are performing a SINGLE bounded Stage 6 post-audit repair.\n"
        "You receive the exact Attempt-1 post-audit failure issues, output inventory, `environment_capabilities`, "
        "and existing `/tmp/work/extracted/` + `/tmp/work/staged_output/` files.\n"
        "Return ONLY JSON: {\"command\": \"<safe shell/python command to fix /app/output/ from /tmp/work/ or read-only inputs>\", \"summary\": \"...\"}\n"
        "HARD RULES:\n"
        "1. NEVER touch protected input directories or send HTTP POST/PUT/DELETE/mail requests.\n"
        "2. Use ONLY libraries installed in `environment_capabilities` (prefer Python stdlib and `/tmp/work/extract.py`).\n"
        "3. Use ONLY real data from `extracted_files`, `staged_files`, or read-only `input_dirs` — NEVER invent/mock data."
    )
    user_payload = {
        "instruction": instruction,
        "attempt_1_issues": audit_report.issues[:15],
        "attempt_1_outputs": audit_report.output_files[:20],
        "readback_notes": audit_report.readback_notes,
        "input_dirs": input_dirs or [],
        "environment_capabilities": capabilities or {},
        "extracted_files": extracted_files,
        "staged_files": staged_files,
    }
    messages = [
        {"role": "system", "content": repair_system},
        {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False, indent=2)},
    ]

    parsed: dict[str, Any] = {}
    last_err = ""
    tiers_to_try = [("v-flash", "post_audit_repair"), ("v-swift", "post_audit_repair_fallback")]
    for idx, (tier, subcall_stage) in enumerate(tiers_to_try):
        if idx > 0 and governor.remaining_sec() < 40.0:
            break
        try:
            res = await dispatcher.complete(
                tier=tier,
                messages=messages,
                max_tokens=3072,
                response_format={"type": "json_object"},
                log_subcall_stage=subcall_stage,
            )
        except Exception as exc:
            last_err = f"repair LLM error ({tier}): {type(exc).__name__}: {exc}"
            continue
        candidate = (
            extract_first_json_object(res.content, predicate=lambda obj: "command" in obj)
            or extract_last_json_object(res.content)
            or {}
        )
        if str(candidate.get("command") or "").strip():
            parsed = candidate
            break
        last_err = f"repair ({tier}) returned invalid JSON or empty command"

    if not parsed:
        return False, audit_report, last_err or "repair returned invalid JSON"
    cmd = str(parsed.get("command") or "").strip()
    if not cmd:
        return False, audit_report, "repair returned empty command"

    # Enforce safe_output_only: allows /app/output/ repairs while blocking input writes AND outbound HTTP/mail!
    guard_err = check_shell_command(
        cmd,
        commit_mode="safe_output_only",
        input_dirs=input_dirs,
        input_write_re=input_write_re,
    )
    if guard_err is not None:
        governor.guard_block_count += 1
        return False, audit_report, f"repair blocked by guard: {guard_err}"

    try:
        await exec_safe(env, cmd, timeout_sec=35)
    except Exception as exc:
        return False, audit_report, f"repair exec error: {type(exc).__name__}: {exc}"

    new_report = await run_post_audit(env, allow_empty_output=allow_empty_output)
    return new_report.passed, new_report, str(parsed.get("summary") or "repair executed")
