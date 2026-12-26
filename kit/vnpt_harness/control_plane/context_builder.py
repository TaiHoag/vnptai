"""Layer [C] Context Builder: Cache-stable frozen Zone 1 system prompt and Stage 1 manifest formatter."""

from __future__ import annotations

import json
import posixpath
from collections import Counter, defaultdict
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..casebank.retriever import CaseCard
    from ..stages.prober import EnvManifest
    from .router import RouteDecision

_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"})
_PRIORITY_EXTS = frozenset({".xml", ".docx", ".xlsx", ".xls", ".pdf"})
_PRIORITY_NAME_HINTS = (
    "policy", "rule", "quy_che", "quy-che", "quyche", "addendum", "phu_luc", "phu-luc",
    "phuluc", "amend", "override", "update", "cap_nhat", "dieu_chinh", "thong_bao", "readme", "note",
)


def _is_priority_file(entry: dict[str, Any]) -> bool:
    ext = str(entry.get("ext", "")).lower()
    name = str(entry.get("name") or posixpath.basename(str(entry.get("path", "")))).lower()
    if ext in _PRIORITY_EXTS or ext in _IMAGE_EXTS:
        return True
    if entry.get("scanned_pdf") or entry.get("encoding") == "legacy_non_utf8":
        return True
    return any(h in name for h in _PRIORITY_NAME_HINTS)


def _format_portal_map_section(portal_map: list[Any], max_chars: int = 2500) -> str:
    """Render a compact pre-fetched portal map section strictly capped at max_chars."""
    header = (
        "### PRE-FETCHED PORTAL MAP (/tmp/work/portal_map.json)\n"
        "_Landing pages & dirs (`/tmp/work/extracted`, `/tmp/work/staged_output`) are already prepared — "
        "do NOT waste turns on `mkdir -p`, `cat /app/.session`, or re-fetching root pages._\n"
    )
    entries = [e for e in portal_map if isinstance(e, dict)]
    if not entries:
        return header[:max_chars]

    lines: list[str] = [header]
    used = len(header)
    per_entry_preview = max(120, min(320, (max_chars - used) // max(1, len(entries)) // 2))

    for entry in entries:
        url = str(entry.get("url") or "").strip()
        final_url = str(entry.get("final_url") or "").strip()
        status = entry.get("status")
        ok = entry.get("ok")
        title = " ".join(str(entry.get("title") or "").split())[:100]
        saved_html = str(entry.get("saved_html") or "").strip()
        saved_json = str(entry.get("saved_json") or "").strip()
        url_label = f"{url} -> {final_url}" if (final_url and final_url != url) else (url or final_url or "(unknown)")
        chunk_lines = [f"- **{url_label}** (status={status}, ok={ok}" + (f", title={title!r})" if title else ")")]
        if saved_html:
            chunk_lines.append(f"  - saved_html: {saved_html}")
        if saved_json:
            chunk_lines.append(f"  - saved_json: {saved_json}")

        raw_links = entry.get("links") or []
        if isinstance(raw_links, list) and raw_links:
            fmt_links: list[str] = []
            for lk in raw_links[:12]:
                if isinstance(lk, dict):
                    href = str(lk.get("href") or "").strip()
                    txt = " ".join(str(lk.get("text") or "").split())[:40]
                    if href:
                        fmt_links.append(f"{txt} ({href})" if txt and txt != href else href)
                elif lk:
                    fmt_links.append(str(lk).strip()[:60])
            if fmt_links:
                chunk_lines.append("  - nav: " + ", ".join(fmt_links))

        raw_forms = entry.get("forms") or []
        if isinstance(raw_forms, list) and raw_forms:
            fmt_forms: list[str] = []
            for fm in raw_forms[:5]:
                if isinstance(fm, dict):
                    method = str(fm.get("method") or "GET").upper()
                    action = str(fm.get("action") or "").strip()
                    inputs = fm.get("inputs") or []
                    if isinstance(inputs, list):
                        in_names = [
                            str(i.get("name") or i.get("id") or "") if isinstance(i, dict) else str(i)
                            for i in inputs[:8]
                        ]
                        in_names = [n for n in in_names if n]
                    else:
                        in_names = []
                    fmt_forms.append(f"{method} {action}" + (f" [{', '.join(in_names)}]" if in_names else ""))
            if fmt_forms:
                chunk_lines.append("  - forms: " + "; ".join(fmt_forms))

        raw_apis = entry.get("api_endpoints") or []
        if isinstance(raw_apis, list) and raw_apis:
            apis = [str(a).strip() for a in raw_apis[:8] if a]
            if apis:
                chunk_lines.append("  - api: " + ", ".join(apis))

        raw_atts = entry.get("attachments") or []
        if isinstance(raw_atts, list) and raw_atts:
            fmt_atts: list[str] = []
            for att in raw_atts[:10]:
                if isinstance(att, dict):
                    href = str(att.get("href") or att.get("url") or "").strip()
                    txt = " ".join(str(att.get("text") or att.get("name") or "").split())[:40]
                    if href:
                        fmt_atts.append(f"{txt} ({href})" if txt and txt != href else href)
                elif att:
                    fmt_atts.append(str(att).strip()[:80])
            if fmt_atts:
                chunk_lines.append("  - attachments: " + ", ".join(fmt_atts))

        preview = " ".join(str(entry.get("text_preview") or "").split())
        if preview:
            if len(preview) > per_entry_preview:
                preview = preview[: per_entry_preview - 3].rstrip() + "..."
            chunk_lines.append(f"  - preview: {preview}")

        chunk = "\n".join(chunk_lines) + "\n"
        if used + len(chunk) > max_chars:
            rem = max_chars - used
            if rem > 40:
                lines.append(chunk[: rem - 4].rstrip() + "...\n")
            break
        lines.append(chunk)
        used += len(chunk)

    rendered = "".join(lines).rstrip("\n")
    if len(rendered) > max_chars:
        rendered = rendered[: max_chars - 3].rstrip() + "..."
    return rendered


def build_system_prompt(
    cards: list[CaseCard] | list[tuple[str, str]],
    manifest: EnvManifest,
    route: RouteDecision | None = None,
) -> str:
    """Build byte-stable frozen Zone 1 system prompt (computed once per trial)."""
    card_blocks: list[str] = []
    verify_checks: list[str] = []
    loaded_names: list[str] = []

    for item in cards:
        if isinstance(item, tuple):
            fname, content = item
            loaded_names.append(fname)
            card_blocks.append(f"---\n{content}")
        else:
            loaded_names.append(item.id)
            card_blocks.append(f"---\n{item.content}")
            for chk in item.verify_checks:
                if chk not in verify_checks:
                    verify_checks.append(chk)

    dirs_note = ", ".join(manifest.input_dirs) if manifest.input_dirs else "/app/files/"
    route_block = ""
    if route is not None:
        route_block = (
            f"\nRoute: topology={route.topology} | task_type={route.task_type} | "
            f"difficulty={route.difficulty} | multi_svc={route.is_multi_service} | "
            f"heavy_scans={route.has_heavy_scans} | needs_upfront_policy={route.needs_upfront_policy} | "
            f"cards={loaded_names}\n"
        )
    if verify_checks:
        checks_text = "\n".join(f"- {c}" for c in verify_checks[:8])
        route_block += f"\nVerification Checklist (also checked by Stage 5):\n{checks_text}\n"

    skill_section = ""
    if card_blocks:
        skill_section = f"\nLoaded Casebank cards ({len(card_blocks)}):\n" + "\n\n".join(card_blocks)

    rules: list[str] = [
        f"1. Input protection: NEVER modify/delete/add files under read-only dirs ({dirs_note}) or `/app/.session` / `/app/.gui_token`.",
        "2. Workflow: extract raw data into `/tmp/work/extracted/` in `readonly` mode -> stage deliverables in `/tmp/work/staged_output/` -> call `submit_action_plan` (Stage 5 Gate) -> write `/app/output/` & approved mutations -> call `finish_task`.",
        "3. Compute arithmetic, dates, and constraints in Python — never in prose.",
        "4. Turn-Latency Discipline (2-Step Inspect-DOM-Then-Batch): Inspect 1 sample structure first, then batch remaining fetches/reads in ONE Python script; use `patch_file` for edits. Emit tool calls directly with zero narrative prose before tool calls.",
    ]
    if route is None or route.needs_upfront_policy:
        rules.append(
            "5. Policy Solver Delegation: When `needs_upfront_policy=True`, save structured raw data under `/tmp/work/extracted/` first, then delegate multi-rule computation to `compile_policy_solver` (`v-pro`) rather than hand-writing solver scripts."
        )
    if manifest.is_gui:
        rules.append(
            f"{len(rules) + 1}. GUI: prefer `box_id` clicks (scroll: dy>0 DOWN, dy<0 UP); use `gui_act_commit` only for irreversible actions."
        )

    return (
        "You are an autonomous enterprise builder agent inside a Docker container (VNPT AI Hackathon 2026 Track 2).\n"
        "Strict rules:\n"
        + "\n".join(rules)
        + f"\n\nDetected topology: {manifest.topology} | requires_output_files={manifest.requires_output_files}\n"
        + route_block
        + skill_section
    )


def format_manifest_block(instruction: str, manifest: EnvManifest) -> str:
    """Format pinned task instruction + full summarized Stage 1 manifest (no silent truncation)."""
    input_files = list(manifest.input_files or [])
    scanned_pdfs = list(manifest.scanned_pdfs or [])

    dir_counts: Counter[str] = Counter()
    ext_by_dir: dict[str, Counter[str]] = defaultdict(Counter)
    priority_docs: list[str] = []
    image_inputs: list[str] = []
    legacy_inputs: list[dict[str, Any]] = []

    for entry in input_files:
        path = str(entry.get("path", "")).strip()
        if not path:
            continue
        parent = posixpath.dirname(path) or "/"
        ext = str(entry.get("ext", "")).lower() or "(noext)"
        dir_counts[parent] += 1
        ext_by_dir[parent][ext] += 1
        if ext in _IMAGE_EXTS:
            image_inputs.append(path)
        if entry.get("encoding") == "legacy_non_utf8":
            legacy_inputs.append(entry)
        if _is_priority_file(entry):
            tags: list[str] = []
            if entry.get("scanned_pdf"):
                tags.append("SCANNED")
            if entry.get("encoding") == "legacy_non_utf8":
                tags.append("LEGACY_ENC")
            if ext in (".xml", ".docx", ".xlsx", ".xls", ".pdf"):
                tags.append(ext.lstrip(".").upper())
            if ext in _IMAGE_EXTS:
                tags.append("IMAGE")
            tag_str = f" [{','.join(tags)}]" if tags else ""
            priority_docs.append(f"{path}{tag_str}")

    dir_summary = {
        d: {"count": dir_counts[d], "exts": dict(sorted(ext_by_dir[d].items()))}
        for d in sorted(dir_counts)
    }

    compact: dict[str, Any] = {
        "topology": manifest.topology,
        "hosts": sorted(set(manifest.hosts or [])),
        "has_session_cookie": manifest.has_session_cookie,
        "input_dirs": manifest.input_dirs,
        "total_input_files": len(input_files),
        "input_hash_count": manifest.input_hash_count,
        "directory_summary": dir_summary,
        "scanned_pdf_count": len(scanned_pdfs),
        "image_count": len(image_inputs),
        "requires_output_files": manifest.requires_output_files,
        "existing_outputs": manifest.existing_outputs,
        "capabilities": manifest.capabilities,
        "full_manifest_path": "/tmp/work/manifest.json",
    }
    block = (
        f"### TASK INSTRUCTION\n{instruction.strip()}\n\n"
        f"### STAGE 1 ENVIRONMENT MANIFEST\n```json\n{json.dumps(compact, ensure_ascii=False, indent=2)}\n```\n"
        "_Full file-by-file inventory (no truncation) is saved at `/tmp/work/manifest.json`._\n\n"
    )

    portal_map = getattr(manifest, "portal_map", None)
    if portal_map:
        block += _format_portal_map_section(list(portal_map), max_chars=2500) + "\n\n"

    if priority_docs:
        block += (
            f"### PRIORITY INPUT FILES ({len(priority_docs)} flagged: policy/addendum/xml/docx/xlsx/pdf/images)\n"
            + "\n".join(f"- {p}" for p in priority_docs)
            + "\n\n"
        )

    heavy_visual = len(scanned_pdfs) >= 2 or len(image_inputs) >= 3 or (len(scanned_pdfs) + len(image_inputs)) >= 3
    if scanned_pdfs or image_inputs:
        block += "### VISUAL / SCANNED DOCUMENT INPUTS\n"
        if heavy_visual:
            block += (
                "Multiple scanned PDFs/images detected. Prefer `batch_inspect_documents(paths=[...], question=..., escalate_pro=True)` "
                "for parallel `v-flash` extraction with `v-pro` escalation on handwriting/stamps/tables.\n"
            )
        if scanned_pdfs:
            block += (
                f"Scanned / image-only PDFs ({len(scanned_pdfs)} — no embedded text layer):\n"
                + "\n".join(f"- {p}" for p in scanned_pdfs)
                + "\n"
            )
        if image_inputs:
            block += (
                f"Image files ({len(image_inputs)}):\n"
                + "\n".join(f"- {p}" for p in image_inputs)
                + "\n"
            )
        block += "\n"

    if legacy_inputs:
        block += (
            "### LEGACY NON-UTF-8 FILES DETECTED\n"
            "Inspect raw bytes with `python3 /tmp/work/extract.py hex-dump <path>` and decode per policy docs:\n"
            + "\n".join(
                f"- {f.get('path')} (hex_preview={str(f.get('hex_preview', ''))[:120]})"
                for f in legacy_inputs
            )
            + "\n\n"
        )

    if manifest.policy_docs:
        doc_chunks: list[str] = []
        used = 0
        for doc in manifest.policy_docs:
            preview = str(doc.get("preview", ""))
            rem = max(0, 12_000 - used)
            snippet = preview[:rem]
            used += len(snippet)
            if doc.get("scanned_pdf"):
                note = " (SCANNED_IMAGE_ONLY_PDF — use inspect_image or batch_inspect_documents)"
            elif doc.get("truncated") or len(snippet) < int(doc.get("total_chars", 0)):
                note = f" (truncated; full text saved at {doc.get('saved_path')})"
            else:
                note = f" (full text, {doc.get('total_chars')} chars)"
            doc_chunks.append(f"#### {doc.get('path')}{note}\n```\n{snippet}\n```")
            if used >= 12_000:
                break
        block += (
            "### VERBATIM EXTRACTED POLICY / TEXT DOCS\n"
            "_Non-truncated docs above are already loaded verbatim — do NOT re-read them with shell commands._\n\n"
            + "\n\n".join(doc_chunks)
            + "\n\n"
        )

    if manifest.xlsx_docs:
        xl_chunks: list[str] = []
        used_xl = 0
        for doc in manifest.xlsx_docs:
            preview = str(doc.get("preview", ""))
            rem = max(0, 4_000 - used_xl)
            snippet = preview[:rem]
            used_xl += len(snippet)
            note = f" (sheets={doc.get('sheets')}; full JSON saved at {doc.get('saved_path')})"
            xl_chunks.append(f"#### {doc.get('path')}{note}\n```json\n{snippet}\n```")
            if used_xl >= 4_000:
                break
        block += "### PRE-EXTRACTED EXCEL WORKBOOKS (STDLIB JSON)\n" + "\n\n".join(xl_chunks) + "\n\n"

    block += "Start by extracting any remaining inputs (HTTP portals, XML/DOCX/archives, scanned PDFs, images) into /tmp/work/extracted/."
    return block
