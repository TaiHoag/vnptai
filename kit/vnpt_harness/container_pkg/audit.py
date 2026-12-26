#!/usr/bin/env python3
"""Deterministic Stage 6 post-audit, tri-state E3 integrity check, and safe staged promotion."""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from _ooxml import audit_xlsx, sheet_names, xlsx_diff_info
from _utils import sha256_file as _sha256_file

HASH_FILE = Path("/tmp/work/.input_hashes.json")
INPUT_DIRS_FILE = Path("/tmp/work/.input_dirs.json")
EXCLUDED_INTERNAL_NAMES = frozenset({"action_plan.json", "email_plan.json"})
VALID_DELIVERABLE_EXTS = frozenset({
    ".json", ".csv", ".tsv", ".xlsx", ".xls", ".txt", ".md",
    ".ini", ".env", ".conf", ".cfg", ".service", ".timer", ".socket", ".jobs", ".cron", ".rules",
    ".pdf", ".xml", ".docx", ".doc", ".yaml", ".yml", ".toml", ".sql",
    ".html", ".htm", ".png", ".jpg", ".jpeg", ".gz", ".zip", ".log", ".sh", ".py", ".ics", ".eml",
})


def _load_input_roots() -> list[Path]:
    if INPUT_DIRS_FILE.is_file():
        try:
            data = json.loads(INPUT_DIRS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [Path(p) for p in data if p]
        except Exception:
            pass
    app_root = Path("/app")
    if not app_root.is_dir():
        return []
    return [
        c for c in sorted(app_root.iterdir())
        if c.is_dir() and not c.name.startswith(".") and c.name != "output"
    ]


def _find_matching_input(filename: str, roots: list[Path]) -> Path | None:
    for root in roots:
        if not root.is_dir():
            continue
        direct = root / filename
        if direct.is_file():
            return direct
    for root in roots:
        if not root.is_dir():
            continue
        matches = list(root.rglob(filename))
        if len(matches) == 1 and matches[0].is_file():
            return matches[0]
    return None


def check_inputs_intact(fast: bool = False) -> tuple[bool | None, list[str]]:
    """Tri-state E3 integrity check: True (intact), False (changed), None (check error)."""
    if not HASH_FILE.is_file():
        return None, [f"HASH_BASELINE_MISSING: {HASH_FILE}"]
    try:
        expected = json.loads(HASH_FILE.read_text(encoding="utf-8"))
        if not isinstance(expected, dict):
            return None, ["HASH_BASELINE_INVALID: expected JSON object"]
    except Exception as exc:
        return None, [f"HASH_BASELINE_UNREADABLE: {exc}"]

    roots = _load_input_roots()
    issues: list[str] = []
    current_paths: set[str] = set()

    for root in roots:
        if not root.is_dir():
            continue
        try:
            files = sorted(p for p in root.rglob("*") if p.is_file())
        except OSError as exc:
            return None, [f"INPUT_SCAN_ERROR: {root}: {exc}"]
        for p in files:
            ps = str(p)
            current_paths.add(ps)
            if ps not in expected:
                issues.append(f"INPUT_ADDED: {ps}")
                continue
            exp = expected[ps]
            try:
                if isinstance(exp, dict):
                    if fast:
                        st = p.stat()
                        if st.st_size == exp.get("size") and st.st_mtime_ns == exp.get("mtime_ns"):
                            continue
                    want_sha = str(exp.get("sha256", ""))
                else:
                    want_sha = str(exp)
                if _sha256_file(p) != want_sha:
                    issues.append(f"INPUT_MODIFIED: {ps}")
            except OSError as exc:
                return None, [f"INPUT_READ_ERROR: {ps}: {exc}"]

    for missing in sorted(set(expected.keys()) - current_paths):
        issues.append(f"INPUT_DELETED: {missing}")

    return len(issues) == 0, issues


def audit_outputs(
    allow_empty_output: bool = False,
    require_cached_values: bool = False,
) -> tuple[list[str], list[dict[str, Any]]]:
    """Recursively inventory /app/output/** with sha256/size and validate deliverables."""
    issues: list[str] = []
    files: list[dict[str, Any]] = []
    out_dir = Path("/app/output")
    if not out_dir.is_dir():
        return ([] if allow_empty_output else ["OUTPUT_DIR_MISSING: /app/output"]), files

    found = sorted(p for p in out_dir.rglob("*") if p.is_file())
    if not found:
        return ([] if allow_empty_output else ["NO_OUTPUT_FILES: /app/output is empty"]), files

    roots = _load_input_roots()
    for p in found:
        size = p.stat().st_size
        rel = str(p.relative_to(out_dir)).replace("\\", "/")
        entry: dict[str, Any] = {
            "path": str(p),
            "rel_path": rel,
            "size": size,
            "sha256": _sha256_file(p),
        }
        files.append(entry)
        if size == 0:
            issues.append(f"EMPTY_OUTPUT: {p}")
            continue

        ext = p.suffix.lower()
        if ext == ".json":
            try:
                json.loads(p.read_text(encoding="utf-8-sig"))
            except Exception as exc:
                issues.append(f"INVALID_JSON: {p}: {exc}")
        elif ext == ".csv":
            try:
                with p.open("r", encoding="utf-8-sig", newline="") as f:
                    rows = list(csv.reader(f))
                if not rows:
                    issues.append(f"EMPTY_CSV: {p}")
                elif len(rows) > 1:
                    hlen = len(rows[0])
                    bad_rows = [i + 1 for i, r in enumerate(rows[1:], 1) if len(r) != hlen]
                    if bad_rows:
                        issues.append(f"CSV_COL_MISMATCH: {p} header={hlen} bad_lines={bad_rows[:5]}")
            except Exception as exc:
                issues.append(f"INVALID_CSV: {p}: {exc}")
        elif ext == ".xml":
            try:
                ET.fromstring(p.read_bytes())
            except Exception as exc:
                issues.append(f"INVALID_XML: {p}: {exc}")
        elif ext == ".xlsx":
            inp_match = _find_matching_input(p.name, roots)
            expected_sheets = sheet_names(inp_match) if inp_match is not None else None
            aud = audit_xlsx(
                p,
                require_cached_values=require_cached_values,
                recalc_check=True,
                expected_sheets=expected_sheets,
            )
            issues.extend(aud["issues"])
            entry["xlsx_audit"] = {
                "ok": aud["ok"],
                "sheets": aud["sheets"],
                "formula_cells": aud["formula_cells"],
                "uncached_formula_cells": aud["uncached_formula_cells"],
                "recalc_checked": aud.get("recalc_checked", False),
            }
            if inp_match is not None:
                diff_info = xlsx_diff_info(p, inp_match)
                if diff_info is not None:
                    entry.update(diff_info)
    return issues, files


def _load_allowed_list(raw: str) -> set[str] | None:
    if not raw or not raw.strip():
        return None
    s = raw.strip()
    if s.startswith("@"):
        data = json.loads(Path(s[1:]).read_text(encoding="utf-8"))
    elif len(s) < 512 and Path(s).is_file():
        data = json.loads(Path(s).read_text(encoding="utf-8"))
    else:
        data = json.loads(s)
    if not isinstance(data, list):
        raise ValueError("--allowed-json must be a JSON list of filenames or relative paths")
    return {str(x).strip().lstrip("/").replace("\\", "/") for x in data if str(x).strip()}


def cmd_promote_staged(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(prog="audit.py promote-staged")
    ap.add_argument("--staged-dir", default="/tmp/work/staged_output")
    ap.add_argument("--output-dir", default="/app/output")
    ap.add_argument("--allowed-json", default="")
    args = ap.parse_args(argv)

    staged = Path(args.staged_dir)
    out_dir = Path(args.output_dir)
    if not staged.is_dir():
        print(json.dumps({"ok": False, "error": f"Staged dir missing: {staged}", "promoted": [], "skipped": [], "errors": []}))
        return

    try:
        allowed = _load_allowed_list(args.allowed_json)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": f"Invalid --allowed-json: {exc}", "promoted": [], "skipped": [], "errors": []}))
        sys.exit(1)

    out_dir.mkdir(parents=True, exist_ok=True)
    promoted: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    errors: list[str] = []

    for src in sorted(staged.rglob("*")):
        if not src.is_file():
            continue
        rel = str(src.relative_to(staged)).replace("\\", "/")
        name = src.name

        if name in EXCLUDED_INTERNAL_NAMES:
            skipped.append({"rel": rel, "reason": "internal_plan_file"})
            continue
        if name.startswith(".") and name != ".env":
            skipped.append({"rel": rel, "reason": "hidden_file"})
            continue
        if "__pycache__" in src.parts or name.endswith((".pyc", ".tmp", ".bak")):
            skipped.append({"rel": rel, "reason": "temp_or_cache"})
            continue

        if allowed is not None:
            if rel not in allowed and name not in allowed:
                skipped.append({"rel": rel, "reason": "not_in_allowed_json"})
                continue
        else:
            ext = src.suffix.lower()
            # Keep all valid deliverable extensions plus exact dotfiles like .env.
            if name != ".env" and ext not in VALID_DELIVERABLE_EXTS:
                skipped.append({"rel": rel, "reason": f"disallowed_ext:{ext or '(none)'}"})
                continue

        dst = out_dir / rel
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            promoted.append({
                "rel": rel,
                "dst": str(dst),
                "size": dst.stat().st_size,
                "sha256": _sha256_file(dst),
            })
        except Exception as exc:
            errors.append(f"COPY_FAILED: {rel}: {exc}")

    print(json.dumps({
        "ok": len(errors) == 0,
        "staged_dir": str(staged),
        "output_dir": str(out_dir),
        "promoted_count": len(promoted),
        "promoted": promoted,
        "skipped": skipped,
        "errors": errors,
    }, ensure_ascii=False))


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "promote-staged":
        cmd_promote_staged(sys.argv[2:])
        return

    ap = argparse.ArgumentParser(description="Deterministic Stage 6 post-audit")
    ap.add_argument("--inputs-only", action="store_true")
    ap.add_argument("--allow-empty-output", action="store_true")
    ap.add_argument("--require-cached-values", action="store_true")
    ap.add_argument("--fast", action="store_true")
    args = ap.parse_args()

    intact_ok, intact_issues = check_inputs_intact(fast=bool(args.fast))
    if args.inputs_only:
        print(json.dumps({
            "passed": intact_ok is True,
            "input_intact_ok": intact_ok,
            "issues": intact_issues,
            "output_files": [],
        }, ensure_ascii=False))
        return

    out_issues, out_files = audit_outputs(
        allow_empty_output=bool(args.allow_empty_output),
        require_cached_values=bool(args.require_cached_values),
    )
    all_issues = intact_issues + out_issues
    print(json.dumps({
        "passed": intact_ok is True and len(all_issues) == 0,
        "input_intact_ok": intact_ok,
        "issues": all_issues,
        "output_files": out_files,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
