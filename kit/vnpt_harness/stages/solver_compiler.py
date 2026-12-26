"""Stage 4: Read-only guarded policy solver compiler (max 2 v-pro calls, zero side-effects)."""

from __future__ import annotations

import ast
import json
import re
import shlex
from typing import Any

from harbor.environments.base import BaseEnvironment

from ..control_plane.budget import BudgetAndTimeGovernor
from ..control_plane.container_io import upload_text
from ..control_plane.dispatcher import ModelDispatcher
from ..control_plane.guards import check_solver_readonly
from ._json_utils import extract_last_json_object

_POLICY_DOCS_CHAR_CAP = 52_000
_SOLVER_TIMEOUT_SEC = 60
_MIN_RETRY_REMAINING_SEC = 45.0


def _strip_code_fences(text: str) -> str:
    s = (text or "").strip()
    m = re.match(r"^```(?:python|py)?\s*\n(.*?)\n```$", s, flags=re.S | re.I)
    if m:
        return m.group(1).strip() + "\n"
    if s.startswith("```"):
        lines = s.splitlines()
        if len(lines) >= 2 and lines[-1].strip().startswith("```"):
            return "\n".join(lines[1:-1]).strip() + "\n"
    return s + ("\n" if s else "")


def _check_python_syntax(code: str) -> str | None:
    if not code or not code.strip():
        return "Empty Python script."
    try:
        ast.parse(code)
        return None
    except SyntaxError as exc:
        return f"{exc.msg} at line {exc.lineno}"


def _truncate_docs_chronological(raw_docs: dict[str, Any], char_cap: int = _POLICY_DOCS_CHAR_CAP) -> dict[str, Any]:
    """Preserve newer/addendum/override docs first when capping total policy text."""
    if not raw_docs:
        return {}
    total = sum(len(json.dumps(v, ensure_ascii=False)) for v in raw_docs.values())
    if total <= char_cap:
        return raw_docs

    # Sort deterministically: override docs first, then newest dates, then name.
    def _sort_key(item: tuple[str, Any]) -> tuple[int, int, str]:
        name, val = item
        hints = val.get("override_hints", []) if isinstance(val, dict) else []
        dates = val.get("dates", []) if isinstance(val, dict) else []
        low = name.lower()
        is_override = 0 if (hints or any(k in low for k in ("bo_sung", "phu_luc", "addendum", "override", "errata", "dinh_chinh"))) else 1
        # Higher date string -> smaller negative key for earlier placement.
        date_rank = -int(max(dates).replace("-", "")) if dates and max(dates).replace("-", "").isdigit() else 0
        return (is_override, date_rank, low)

    ordered = sorted(raw_docs.items(), key=_sort_key)
    out: dict[str, Any] = {}
    used = 0
    per_doc_cap = max(4_000, char_cap // max(1, min(len(ordered), 6)))
    for k, v in ordered:
        txt = v.get("text", "") if isinstance(v, dict) else str(v)
        if len(txt) > per_doc_cap:
            head = int(per_doc_cap * 0.65)
            tail = per_doc_cap - head - 60
            trimmed = f"{txt[:head]}\n...[TRUNCATED {len(txt) - head - tail} chars]...\n{txt[-tail:]}"
            v_out = {**v, "text": trimmed} if isinstance(v, dict) else trimmed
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
        res = await env.exec("cat /tmp/work/policy_docs.json 2>/dev/null || echo '{}'", timeout_sec=15)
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


async def introspect_schemas(env: BaseEnvironment, paths: list[str]) -> tuple[list[dict[str, Any]], str | None]:
    """Delegate schema introspection to /tmp/work/extract.py introspect-schemas (no inline Python strings)."""
    clean_paths = [str(p).strip() for p in (paths or []) if str(p).strip()]
    if not clean_paths:
        return [], None
    quoted = " ".join(shlex.quote(p) for p in clean_paths[:32])
    try:
        res = await env.exec(f"python3 /tmp/work/extract.py introspect-schemas {quoted}", timeout_sec=20)
        if res.return_code != 0:
            return [], f"introspect-schemas rc={res.return_code}: {(res.stderr or '')[:200]}"
        raw = (res.stdout or "").strip()
        data = json.loads(raw) if raw else {}
        return list(data.get("schemas") or []), None
    except Exception as exc:
        return [], f"introspect-schemas error: {type(exc).__name__}: {exc}"


async def _preflight_extracted_paths(
    env: BaseEnvironment,
    paths: list[str] | None,
) -> str | None:
    """Validate `extracted_data_paths` before calling v-pro (reject missing paths & raw bookmark dumps)."""
    clean_paths = [str(p).strip() for p in (paths or []) if str(p).strip()]
    if not clean_paths:
        return None

    bookmark_paths = [
        p for p in clean_paths if p.startswith("/tmp/work/bookmarks/") or "/bookmarks/obs_" in p
    ]
    missing_paths: list[str] = []
    available_extracted: list[str] = []

    py_chk = (
        "import json, pathlib; "
        f"paths = {clean_paths!r}; "
        "missing = [p for p in paths if not pathlib.Path(p).exists()]; "
        "ed = pathlib.Path('/tmp/work/extracted'); "
        "avail = [str(p) for p in sorted(ed.rglob('*'))[:40] if p.is_file()] if ed.is_dir() else []; "
        "print(json.dumps({'missing': missing, 'available_extracted': avail}, ensure_ascii=False))"
    )
    try:
        res = await env.exec(f"python3 -c {shlex.quote(py_chk)}", timeout_sec=15)
        data = extract_last_json_object(res.stdout or "")
        if isinstance(data, dict):
            if isinstance(data.get("missing"), list):
                missing_paths = [str(p) for p in data["missing"] if str(p).strip()]
            if isinstance(data.get("available_extracted"), list):
                available_extracted = [str(p) for p in data["available_extracted"] if str(p).strip()]
    except Exception:
        pass

    if not bookmark_paths and not missing_paths:
        return None

    reasons: list[str] = []
    if bookmark_paths:
        reasons.append(
            f"Bookmark dump path(s) are not clean structured data inputs: {bookmark_paths}. "
            "Save parsed JSON/CSV/TXT under /tmp/work/extracted/ instead of passing /tmp/work/bookmarks/obs_*.txt."
        )
    if missing_paths:
        reasons.append(f"Non-existent extracted_data_paths: {missing_paths}.")
    avail_str = json.dumps(available_extracted, ensure_ascii=False) if available_extracted else "[]"
    return (
        "PREFLIGHT_ERROR (0 LLM calls used): "
        + " ".join(reasons)
        + f"\nActual files currently in /tmp/work/extracted/: {avail_str}\n"
        + "Pass only existing clean data paths and re-call compile_policy_solver."
    )


async def _discover_workspace_data_paths(
    env: BaseEnvironment,
    explicit_paths: list[str] | None,
    input_dirs: list[str] | None,
) -> list[str]:
    """Merge caller `extracted_data_paths` with auto-discovered `/tmp/work/extracted/` and small `input_dirs` files."""
    merged: list[str] = []
    seen: set[str] = set()
    for p in explicit_paths or []:
        s = str(p).strip()
        if s and s not in seen:
            seen.add(s)
            merged.append(s)

    in_dirs = [str(d).strip() for d in (input_dirs or []) if str(d).strip()]
    py_disc = (
        "import json, pathlib; "
        "ext_ok = {'.json','.csv','.tsv','.txt','.md','.xml','.pdf','.xlsx','.xls','.html','.htm'}; "
        "in_ok = {'.json','.csv','.tsv','.txt','.md','.xml','.xlsx','.xls'}; "
        "out_ext, out_in = [], []; "
        "ed = pathlib.Path('/tmp/work/extracted'); "
        "if ed.is_dir():\n"
        "  for p in sorted(ed.rglob('*')):\n"
        "    if p.is_file() and p.suffix.lower() in ext_ok and '/bookmarks/' not in str(p):\n"
        "      out_ext.append(str(p))\n"
        "      if len(out_ext) >= 25: break\n"
        f"for d in {in_dirs!r}:\n"
        "  dp = pathlib.Path(d)\n"
        "  if not dp.is_dir(): continue\n"
        "  for p in sorted(dp.rglob('*')):\n"
        "    if p.is_file() and p.suffix.lower() in in_ok:\n"
        "      try:\n"
        "        if p.stat().st_size <= 2_000_000:\n"
        "          out_in.append(str(p))\n"
        "          if len(out_in) >= 20: break\n"
        "      except OSError: pass\n"
        "  if len(out_in) >= 20: break\n"
        "print(json.dumps({'extracted': out_ext, 'inputs': out_in}, ensure_ascii=False))"
    )
    try:
        res = await env.exec(f"python3 -c {shlex.quote(py_disc)}", timeout_sec=15)
        data = extract_last_json_object(res.stdout or "")
        if isinstance(data, dict):
            for key in ("extracted", "inputs"):
                for p in data.get(key) or []:
                    s = str(p).strip()
                    if s and s not in seen:
                        seen.add(s)
                        merged.append(s)
    except Exception:
        pass
    return merged


class PolicySolverCompiler:
    """Compiles and executes a strictly READ-ONLY computation script under /tmp/work/."""

    def __init__(self, dispatcher: ModelDispatcher, governor: BudgetAndTimeGovernor) -> None:
        self.dispatcher = dispatcher
        self.governor = governor

    async def compile_policy_solver(
        self,
        *,
        env: BaseEnvironment,
        instruction: str,
        task_summary: str,
        extracted_data_paths: list[str] | None = None,
        data_sample: str = "",
        target_script_path: str = "/tmp/work/policy_solver.py",
        input_dirs: list[str] | None = None,
        input_write_re: re.Pattern[str] | None = None,
        case_verify_checks: list[str] | None = None,
        compiler_effort: str = "low",
        capabilities: dict[str, Any] | None = None,
        parent_step_id: int | None = None,
        parent_tool_call_id: str | None = None,
    ) -> tuple[str, str, int, str]:
        """Generate, guard-check (input + /app/output + HTTP/POST), execute, and allow <=1 fix call."""
        preflight_err = await _preflight_extracted_paths(env, extracted_data_paths)
        if preflight_err is not None:
            return target_script_path, preflight_err, 1, "preflight-error"

        merged_data_paths = await _discover_workspace_data_paths(env, extracted_data_paths, input_dirs)
        policy_docs, policy_err = await load_policy_docs(env)
        schemas, schema_err = await introspect_schemas(env, merged_data_paths)

        # Keep compile latency <50s (avoids 90s gateway timeouts): always use low reasoning effort + 8192 max_tokens.
        _ = compiler_effort
        effort = "low"
        compiler_system = (
            "You are a senior Python engineer writing a CONCISE, DATA-DRIVEN, STRICTLY READ-ONLY solver script.\n"
            "HARD RULES:\n"
            "1. Read ALL input data from files under `extracted_data_paths` or protected input dirs (read-only). "
            "NEVER hardcode large data arrays inside Python source (keep script compact, well under 4,000 tokens).\n"
            "2. Apply every rule, exception, threshold, and chronological override literally from `policy_docs` and `instruction`.\n"
            "3. STRICTLY READ-ONLY: NEVER send HTTP POST/PUT/DELETE/PATCH requests, NEVER send emails, "
            "NEVER call `urllib.request.Request(..., data=...)`, `requests.post`, `curl -X POST`, or `xdotool`. "
            "If external mutations are needed, ONLY write a JSON plan file under `/tmp/work/staged_output/`.\n"
            "4. NEVER write, delete, rename, or chmod files inside input directories or `/app/output/`. "
            "Write ALL deliverables strictly directly under `/tmp/work/staged_output/<relative_path>` "
            "(NEVER hardcode nested `/tmp/work/staged_output/app/output/...`).\n"
            "5. Use exact keys/columns from `auto_inspected_schemas` and only installed modules from `environment_capabilities` "
            "(prefer pure Python stdlib; use `/tmp/work/extract.py` helpers for XLSX/DOCX/XML when openpyxl is unavailable). "
            "For `*.xlsx.json` files produced by `dump_xlsx`, each row provides column-letter keyed `row[\"cols\"][\"A\"]` "
            "alongside `row[\"cells\"][\"A2\"]` — always read `row.get(\"cols\", {})` (never look up bare column letters inside `row[\"cells\"]`).\n"
            "6. For editing/updating existing `.xlsx` template workbooks, ALWAYS call "
            "`python3 /tmp/work/extract.py xlsx-patch <src> <dst> --updates-file <json>` "
            "(via `subprocess.run`) instead of hand-rolling raw `zipfile`/`xml.etree.ElementTree` sheet XML — preserving styles, formulas, and untouched cells.\n"
            "7. SELF-CHECK ASSERTIONS: Whenever any referenced input or extracted file is non-empty, you MUST assert that parsed inputs/rows/records are non-zero "
            "(exit non-zero with a concise diagnostic printing actual keys/sample on empty parse) so parsing bugs are caught and auto-repaired instead of silently exiting 0 with 0 rows parsed.\n"
            "8. Print a concise diagnostic summary (input row counts, filtered/excluded counts, key totals, written staged paths) to stdout.\n"
            "9. Return ONLY raw executable Python source code — no markdown fences, no commentary."
        )

        payload: dict[str, Any] = {
            "instruction": instruction,
            "task_summary": task_summary,
            "target_script_path": target_script_path,
            "extracted_data_paths": merged_data_paths,
            "data_sample": (data_sample or "")[:6_000],
            "auto_inspected_schemas": schemas,
            "policy_docs": policy_docs,
            "environment_capabilities": capabilities or {},
        }
        if case_verify_checks:
            payload["verify_checks"] = list(case_verify_checks)
        if policy_err:
            payload["policy_load_warning"] = policy_err
        if schema_err:
            payload["schema_load_warning"] = schema_err

        # Call #1 of max 2.
        res = await self.dispatcher.complete(
            tier="v-pro",
            messages=[
                {"role": "system", "content": compiler_system},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False, indent=2)},
            ],
            reasoning_effort=effort,
            max_tokens=8192,
            log_subcall_stage="policy_compile",
            parent_step_id=parent_step_id,
            parent_tool_call_id=parent_tool_call_id,
        )
        code = _strip_code_fences(res.content)
        problem = self._validate_code(code, input_dirs=input_dirs, input_write_re=input_write_re)

        calls_used = 1
        if problem is None:
            await upload_text(env, target_script_path, code)
            er = await env.exec(f"python3 {shlex.quote(target_script_path)}", timeout_sec=_SOLVER_TIMEOUT_SEC)
            if er.return_code == 0:
                return target_script_path, self._format_run(er), 0, res.response_id
            problem = (
                f"RUNTIME_CRASH (rc={er.return_code}):\n"
                f"STDOUT:\n{(er.stdout or '')[-1200:]}\n"
                f"STDERR:\n{(er.stderr or '')[-2000:]}"
            )
            last_output = self._format_run(er)
            last_rc = er.return_code
        else:
            last_output = problem
            last_rc = 1

        # Call #2 of max 2 (single bounded repair if time permits).
        if calls_used < 2 and self.governor.remaining_sec() >= _MIN_RETRY_REMAINING_SEC:
            calls_used += 1
            fix_payload = {
                "problem": problem,
                "previous_script": code[:16_000],
                "auto_inspected_schemas": schemas,
                "environment_capabilities": capabilities or {},
                "reminder": (
                    "Fix ONLY the problem above. Keep script compact (<4,000 tokens). "
                    "STRICTLY read-only: NO /app/output/ writes, NO input dir writes, NO HTTP POST/PUT/DELETE/mail sends. "
                    "Assert non-zero parsed records for non-empty input files. "
                    "Write outputs ONLY under /tmp/work/staged_output/. Return raw Python code only."
                ),
            }
            res_fix = await self.dispatcher.complete(
                tier="v-pro",
                messages=[
                    {"role": "system", "content": compiler_system},
                    {"role": "user", "content": json.dumps(fix_payload, ensure_ascii=False, indent=2)},
                ],
                reasoning_effort=effort,
                max_tokens=8192,
                log_subcall_stage="policy_compile_fix",
                parent_step_id=parent_step_id,
                parent_tool_call_id=parent_tool_call_id,
            )
            code_fix = _strip_code_fences(res_fix.content)
            fix_problem = self._validate_code(code_fix, input_dirs=input_dirs, input_write_re=input_write_re)
            if fix_problem is not None:
                return target_script_path, fix_problem, 1, res_fix.response_id
            await upload_text(env, target_script_path, code_fix)
            er_fix = await env.exec(f"python3 {shlex.quote(target_script_path)}", timeout_sec=_SOLVER_TIMEOUT_SEC)
            return target_script_path, self._format_run(er_fix), er_fix.return_code, res_fix.response_id

        return target_script_path, last_output, last_rc, res.response_id

    @staticmethod
    def _validate_code(
        code: str,
        *,
        input_dirs: list[str] | None,
        input_write_re: re.Pattern[str] | None,
    ) -> str | None:
        syntax_err = _check_python_syntax(code)
        if syntax_err is not None:
            return f"SYNTAX_ERROR in compiled solver: {syntax_err}"
        guard_err = check_solver_readonly(code, input_dirs=input_dirs, input_write_re=input_write_re)
        if guard_err is not None:
            return guard_err
        return None

    @staticmethod
    def _format_run(er: Any) -> str:
        return (
            f"EXIT={er.return_code}\n"
            f"STDOUT:\n{(er.stdout or '')[:4500]}\n"
            f"STDERR:\n{(er.stderr or '')[:2000]}"
        )
