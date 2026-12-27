"""Layer [C] v6.0 Context Builder: Concise, high-signal system prompt & fact-complete Stage 1 manifest."""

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
    "policy",
    "rule",
    "quy_che",
    "quy-che",
    "quyche",
    "quy_uoc",
    "chinh_sach",
    "addendum",
    "phu_luc",
    "phu-luc",
    "phuluc",
    "bo_sung",
    "amend",
    "override",
    "update",
    "cap_nhat",
    "dieu_chinh",
    "dinh_chinh",
    "thong_bao",
    "readme",
    "note",
)

_INLINE_POLICY_CHAR_CAP = 24_000


def _is_priority_file(entry: dict[str, Any]) -> bool:
    ext = str(entry.get("ext", "")).lower()
    name = str(entry.get("name") or posixpath.basename(str(entry.get("path", "")))).lower()
    if ext in _PRIORITY_EXTS or ext in _IMAGE_EXTS:
        return True
    if entry.get("scanned_pdf") or entry.get("encoding") == "legacy_non_utf8":
        return True
    return any(h in name for h in _PRIORITY_NAME_HINTS)


def _format_portal_map_section(portal_map: list[Any], max_chars: int = 1_800) -> str:
    """Render a compact pre-fetched portal map prioritizing critical structural fields over nav/preview.

    Always preserves url, final_url, saved_html/saved_json, forms, api_endpoints, and attachments across
    every portal entry; trims low-value text_preview and redundant pagination nav links first when tight.
    """
    header = (
        "### PRE-FETCHED PORTAL MAP (`/tmp/work/portal_map.json`)\n"
        "_Workspace dirs (`/tmp/work/extracted`, `/tmp/work/staged_output`) and landing pages are ready — "
        "do NOT waste turns on `mkdir -p`, `ls`, or `cat /app/.session`._\n"
    )
    entries = [e for e in portal_map if isinstance(e, dict)]
    if not entries:
        return header[:max_chars]

    # Phase 1: Build must-keep structural core + optional nav/preview per portal entry.
    parsed_entries: list[tuple[list[str], str, str]] = []
    for entry in entries:
        url = str(entry.get("url") or "").strip()
        final_url = str(entry.get("final_url") or "").strip()
        status = entry.get("status")
        ok = entry.get("ok")
        title = " ".join(str(entry.get("title") or "").split())[:80]
        saved_html = str(entry.get("saved_html") or "").strip()
        saved_json = str(entry.get("saved_json") or "").strip()
        url_label = f"{url} -> {final_url}" if (final_url and final_url != url) else (url or final_url or "(unknown)")
        core: list[str] = [f"- **{url_label}** (status={status}, ok={ok}" + (f", title={title!r})" if title else ")")]
        if saved_html:
            core.append(f"  - saved_html: {saved_html}")
        if saved_json:
            core.append(f"  - saved_json: {saved_json}")

        raw_forms = entry.get("forms") or []
        if isinstance(raw_forms, list) and raw_forms:
            fmt_forms: list[str] = []
            for fm in raw_forms[:6]:
                if isinstance(fm, dict):
                    method = str(fm.get("method") or "GET").upper()
                    action = str(fm.get("action") or "").strip()
                    inputs = fm.get("inputs") or []
                    in_names = [
                        str(i.get("name") or i.get("id") or "") if isinstance(i, dict) else str(i)
                        for i in (inputs[:8] if isinstance(inputs, list) else [])
                    ]
                    in_names = [n for n in in_names if n]
                    fmt_forms.append(f"{method} {action}" + (f" [{', '.join(in_names)}]" if in_names else ""))
            if fmt_forms:
                core.append("  - forms: " + "; ".join(fmt_forms))

        raw_apis = entry.get("api_endpoints") or []
        if isinstance(raw_apis, list) and raw_apis:
            apis = [str(a).strip() for a in raw_apis[:8] if a]
            if apis:
                core.append("  - api: " + ", ".join(apis))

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
                core.append("  - attachments: " + ", ".join(fmt_atts))

        nav_line = ""
        raw_links = entry.get("links") or []
        if isinstance(raw_links, list) and raw_links:
            fmt_links: list[str] = []
            seen_hrefs: set[str] = set()
            for lk in raw_links:
                if isinstance(lk, dict):
                    href = str(lk.get("href") or "").strip()
                    txt = " ".join(str(lk.get("text") or "").split())[:32]
                    if href and href not in seen_hrefs:
                        seen_hrefs.add(href)
                        fmt_links.append(f"{txt} ({href})" if txt and txt != href else href)
                elif lk:
                    s_lk = str(lk).strip()[:60]
                    if s_lk and s_lk not in seen_hrefs:
                        seen_hrefs.add(s_lk)
                        fmt_links.append(s_lk)
                if len(fmt_links) >= 10:
                    break
            if fmt_links:
                nav_line = "  - nav: " + ", ".join(fmt_links)

        preview_text = " ".join(str(entry.get("text_preview") or "").split())
        parsed_entries.append((core, nav_line, preview_text))

    # Phase 2: Reserve space for ALL entries' critical core fields first, then allocate surplus to nav -> preview.
    core_blocks = ["\n".join(core) for core, _, _ in parsed_entries]
    core_total = len(header) + sum(len(cb) + 1 for cb in core_blocks)
    surplus = max(0, max_chars - core_total)

    nav_budget_per = surplus // max(1, len(parsed_entries)) if surplus > 0 else 0
    chosen_navs: list[str] = []
    nav_used = 0
    for _, nav_line, _ in parsed_entries:
        if nav_line and nav_budget_per >= 40:
            trimmed_nav = nav_line if len(nav_line) <= nav_budget_per else (nav_line[: nav_budget_per - 3].rstrip(", ") + "...")
            if nav_used + len(trimmed_nav) + 1 <= surplus:
                chosen_navs.append(trimmed_nav)
                nav_used += len(trimmed_nav) + 1
                continue
        chosen_navs.append("")

    rem_after_nav = max(0, surplus - nav_used)
    prev_budget_per = min(220, rem_after_nav // max(1, len(parsed_entries))) if rem_after_nav > 0 else 0
    chosen_prevs: list[str] = []
    prev_used = 0
    for _, _, ptxt in parsed_entries:
        if ptxt and prev_budget_per >= 48:
            max_p = prev_budget_per - 14
            snip = ptxt if len(ptxt) <= max_p else (ptxt[: max_p - 3].rstrip() + "...")
            pline = f"  - preview: {snip}"
            if prev_used + len(pline) + 1 <= rem_after_nav:
                chosen_prevs.append(pline)
                prev_used += len(pline) + 1
                continue
        chosen_prevs.append("")

    out_chunks: list[str] = [header]
    for cb, nl, pl in zip(core_blocks, chosen_navs, chosen_prevs):
        parts = [cb]
        if nl:
            parts.append(nl)
        if pl:
            parts.append(pl)
        out_chunks.append("\n".join(parts) + "\n")

    rendered = "".join(out_chunks).rstrip("\n")
    if len(rendered) > max_chars:
        rendered = rendered[: max_chars - 3].rstrip() + "..."
    return rendered


def build_system_prompt(
    cards: list[CaseCard] | list[tuple[str, str]],
    manifest: EnvManifest,
    route: RouteDecision | None = None,
) -> str:
    """Build concise, high-signal v6.0 system prompt (optimized for 0% gateway KV cache & max accuracy)."""
    card_blocks: list[str] = []
    verify_checks: list[str] = []
    loaded_names: list[str] = []

    for item in cards:
        if isinstance(item, tuple):
            fname, content = item
            loaded_names.append(fname)
            card_blocks.append(f"---\n{content.strip()}")
        else:
            loaded_names.append(item.id)
            card_blocks.append(f"---\n{item.content.strip()}")
            for chk in item.verify_checks:
                if chk not in verify_checks:
                    verify_checks.append(chk)

    dirs_note = ", ".join(manifest.input_dirs) if manifest.input_dirs else "/app/files/"
    helper_cheatsheet = (
        ""
        if manifest.is_gui
        else (
            "Stdlib helpers in `/tmp/work/extract.py`: "
            "`fetch-pages --urls-json '[...]' --workers 8 --parse-html --out-dir /tmp/work/extracted` | "
            "`fetch-file <url> --out <dst>` | `xlsx-dump <f>` (`row['cols']['A']` & `row['cells']['A2']`) | "
            "`xlsx-patch <src> <dst> --updates-file <u.json>` (NEVER hack XLSX XML via zipfile) | "
            "`xlsx-create <dst> --spec-file <s.json>` (or `from _ooxml import create_xlsx` for new `.xlsx` + recalc) | "
            "`docx-text <f>` | `xml-dump <f>` | `hex-dump <f>` | `pdf-pages <f> --dpi 180 --pages 1-5`"
        )
    )

    if manifest.is_gui:
        gui_isolation_note = (
            "   - **GUI_HTTP Isolation:** The target web portal / webmail runs inside the remote Chromium browser behind `gui.local` "
            "and is NOT directly reachable by `curl`/shell from your container. NEVER waste turns probing `curl`, `/app/.gui_token`, "
            "`getent`, `/etc/hosts`, `ps`, or `find /` for webmail/portal URLs — use `gui_observe`, `gui_crop_zoom`, "
            "`gui_act_reversible`, and `gui_act_commit` exclusively for browser interactions (use `run_shell` ONLY for local "
            "files under `/app/` or Python arithmetic / `/tmp/work/staged_output/`).\n"
            if manifest.topology == "GUI_HTTP"
            else "   - **GUI_X11 Desktop:** Interact with the desktop app exclusively via `gui_observe`, `gui_crop_zoom`, `gui_act_reversible`, and `gui_act_commit` (never invoke `xdotool` via `run_shell`).\n"
        )
        workflow_rules = (
            "1. **E3 Input Protection:** NEVER modify/delete/add files under protected dirs "
            f"({dirs_note}) or `/app/.session` / `/app/.gui_token`.\n"
            "2. **Visual-Action Protocol:** Start with `gui_observe` (crisp 50/100px ruler). Use `gui_capture_sweep` "
            "to capture multi-page browser PDFs or scrollable item tables in ONE tool call (pass `rotate_deg=90/180/270` "
            "if a PDF page renders sideways/upside-down instead of clicking browser rotate buttons!). Use `gui_crop_zoom` at 1:1 "
            "to read stamps, signatures, handwritten numbers, dates, and small buttons. Batch reversible steps "
            "(click row/tab, fill fields with `clear_first: true`, scroll `dy>0` DOWN / `dy<0` UP) in `gui_act_reversible`.\n"
            f"{gui_isolation_note}"
            "3. **Scope Manifest First:** Before any irreversible click, discover ALL items across all pages/scrolls and record "
            "them in `update_state(gui_scope_manifest={item_id: {in_scope, decision, reason_code, status}})`. "
            "Verify every policy rule in Python if arithmetic/limits/balances apply.\n"
            "4. **Verified Commits:** Execute every Approve/Reject/Save/Submit/Send click via `gui_act_commit(item_id, x, y, ...)` "
            "and confirm visual state change on screen. NEVER touch out-of-scope items. "
            "If `/app/output/` deliverables are also required, stage them under `/tmp/work/staged_output/` and call `submit_action_plan`.\n"
            "5. **Hard Completion:** Do NOT call `finish_task` until every `in_scope` item is `COMMITTED_VERIFIED` on screen."
        )
    else:
        workflow_rules = (
            "1. **E3 Input Protection:** NEVER modify/delete/add files under protected dirs "
            f"({dirs_note}) or `/app/.session` / `/app/.gui_token`.\n"
            "2. **Fast Batched Extraction:** Inspect structure in 2-4 batched commands, then crawl/parse ALL remaining sources in ONE parallel Python script "
            "or `extract.py fetch-pages --workers 8 --parse-html` into `/tmp/work/extracted/`. Never re-read verbatim pre-extracted docs; move to writing `/tmp/work/solver.py` early (by Step 6-8).\n"
            "3. **Unified Verified Solver (`/tmp/work/solver.py`):** Write ONE clean, data-driven, strictly read-only Python script "
            "that reads raw extracted/input files, enforces EVERY policy rule, exception, date/period boundary "
            "(for closing-day / period-shift rules, check BOTH outflows shifted out AND prior-period events shifted INTO the target period), "
            "and chronological addendum/override literally, asserts non-zero parsed rows & arithmetic invariants, stages deliverables directly under "
            "`/tmp/work/staged_output/<rel_path>`, and prints a concise per-record verification trace to stdout.\n"
            "4. **Transactional Commit via `submit_action_plan`:** Pass `outputs`, `policy_checklist` (one entry per policy clause), "
            "`solver_path`, and for state-mutating tasks either structured `external_mutations` (with `idempotency_key`, `method`, `url`, `json`/`form`) "
            "OR a verified one-shot `commit_script` (e.g. `/tmp/work/commit_mutations.py`). On Gate APPROVE, the harness AUTOMATICALLY and IDEMPOTENTLY "
            "promotes outputs to `/app/output/` and executes your mutations ONCE — NEVER manually re-send mutations after APPROVE!\n"
            "5. **Readback & Finish:** Verify mutated HTTP state via GET (if applicable) and call `finish_task`."
        )

    route_line = (
        f"Topology: {manifest.topology} | requires_output_files={manifest.requires_output_files}"
        + (f" | task_type={route.task_type} | difficulty={route.difficulty}" if route else "")
    )
    checks_block = ""
    if verify_checks:
        checks_block = "\nChecklist:\n" + "\n".join(f"- {c}" for c in verify_checks[:6])
    cards_block = ""
    if card_blocks:
        cards_block = "\nModality Notes:\n" + "\n".join(card_blocks)

    helper_section = f"\n\n{helper_cheatsheet}" if helper_cheatsheet else ""
    return (
        "You are an autonomous principal engineer inside a Docker container (VNPT AI Hackathon 2026 Track 2).\n"
        "Accuracy and consistency are paramount: verify every clause, edge case, and calculation in code; emit tool calls directly without narrative fluff.\n\n"
        f"{workflow_rules}"
        f"{helper_section}\n\n"
        f"{route_line}"
        f"{checks_block}"
        f"{cards_block}"
    )


def _sort_policy_docs_chronological(docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Place override/addendum and newest-dated docs first so nothing critical gets truncated."""
    def _key(doc: dict[str, Any]) -> tuple[int, int, str]:
        path = str(doc.get("path") or "").lower()
        hints = doc.get("override_hints") or []
        dates = doc.get("detected_dates") or doc.get("dates") or []
        is_ovr = 0 if (hints or any(k in path for k in ("bo_sung", "phu_luc", "addendum", "override", "errata", "dinh_chinh", "dieu_chinh"))) else 1
        date_rank = 0
        if dates:
            mx = max(str(d) for d in dates).replace("-", "")
            if mx.isdigit():
                date_rank = -int(mx)
        return (is_ovr, date_rank, path)

    return sorted(docs, key=_key)


def format_manifest_block(instruction: str, manifest: EnvManifest) -> str:
    """Format pinned task instruction + full summarized Stage 1 manifest (no silent truncation)."""
    input_files = list(manifest.input_files or [])
    scanned_pdfs = list(manifest.scanned_pdfs or [])

    dir_counts: Counter[str] = Counter()
    ext_by_dir: dict[str, Counter[str]] = defaultdict(Counter)
    priority_docs: list[str] = []
    image_inputs: list[str] = []
    legacy_inputs: list[dict[str, Any]] = []

    scanned_set = set(scanned_pdfs)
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
        # Deduplicate visual paths: images and scanned PDFs are listed once under VISUAL / SCANNED DOCUMENT INPUTS.
        if ext in _IMAGE_EXTS or path in scanned_set or entry.get("scanned_pdf"):
            continue
        if _is_priority_file(entry):
            tags: list[str] = []
            if entry.get("encoding") == "legacy_non_utf8":
                tags.append("LEGACY_ENC")
            if ext in (".xml", ".docx", ".xlsx", ".xls", ".pdf"):
                tags.append(ext.lstrip(".").upper())
            tag_str = f" [{','.join(tags)}]" if tags else ""
            priority_docs.append(f"{path}{tag_str}")

    dir_summary = {d: dict(sorted(ext_by_dir[d].items())) for d in sorted(dir_counts)}
    caps = manifest.capabilities or {}
    installed_py = sorted(k for k, v in (caps.get("python") or {}).items() if v)
    installed_cli = sorted(k for k, v in (caps.get("cli") or {}).items() if v)

    compact: dict[str, Any] = {
        "topology": manifest.topology,
        "hosts": sorted(set(manifest.hosts or [])),
        "has_session_cookie": manifest.has_session_cookie,
        "input_dirs": manifest.input_dirs,
        "total_input_files": len(input_files),
        "dirs": dir_summary,
        "requires_output_files": manifest.requires_output_files,
        "py_pkgs": installed_py,
        "cli_tools": installed_cli,
        "manifest_json": "/tmp/work/manifest.json",
    }
    if scanned_pdfs:
        compact["scanned_pdf_count"] = len(scanned_pdfs)
    if image_inputs:
        compact["image_count"] = len(image_inputs)
    if manifest.existing_outputs:
        compact["existing_outputs"] = manifest.existing_outputs

    block = (
        f"### TASK INSTRUCTION\n{instruction.strip()}\n\n"
        f"### STAGE 1 ENVIRONMENT MANIFEST\n```json\n{json.dumps(compact, ensure_ascii=False, sort_keys=True)}\n```\n\n"
    )

    portal_map = getattr(manifest, "portal_map", None)
    if portal_map:
        block += _format_portal_map_section(list(portal_map), max_chars=1_800) + "\n\n"

    # Bounded Stage 1 deep-discovery sections (<= 2,500 chars combined).
    deep_parts: list[str] = []
    spa_cat = getattr(manifest, "spa_api_catalog", None) or {}
    if isinstance(spa_cat, dict) and (spa_cat.get("collections") or spa_cat.get("routes")):
        spa_lines = [
            "### PRE-DISCOVERED SPA API CATALOG (`/tmp/work/extracted/api_catalog.json`)",
            "_JS bundle(s) and top collection endpoints were ALREADY fetched — skip downloading/grepping app.js!_",
        ]
        if spa_cat.get("js_files"):
            spa_lines.append(f"- js_files: {', '.join(str(x) for x in spa_cat['js_files'][:2])}")
        if spa_cat.get("mutating_routes"):
            spa_lines.append(f"- mutating_routes: {', '.join(str(x) for x in spa_cat['mutating_routes'][:12])}")
        for col in (spa_cat.get("collections") or [])[:8]:
            if isinstance(col, dict):
                spa_lines.append(
                    f"- GET `{col.get('url')}` (total={col.get('total')}, keys={col.get('keys', [])[:6]}, saved=`{col.get('saved_path')}`)"
                )
        if spa_cat.get("routes"):
            spa_lines.append(f"- all_routes ({len(spa_cat['routes'])}): {', '.join(str(x) for x in spa_cat['routes'][:18])}")
        deep_parts.append("\n".join(spa_lines))

    nav_pages = getattr(manifest, "nav_pages", None) or []
    if nav_pages:
        nav_lines = [
            "### PRE-CRAWLED NAV PAGES & FORMS (`/tmp/work/portal_nav_map.json`)",
            "_Depth-1 SSR pages are ALREADY parsed to JSON — read them directly instead of re-fetching._",
        ]
        for np in nav_pages[:10]:
            if not isinstance(np, dict):
                continue
            tb_cnt = len(np.get("tables") or [])
            fm_strs = [
                f"{f.get('method', 'GET')} {f.get('action', '')} [{','.join(str(x) for x in (f.get('inputs') or [])[:6])}]"
                for f in (np.get('forms') or [])[:2]
                if isinstance(f, dict)
            ]
            fm_note = f" forms={'; '.join(fm_strs)}" if fm_strs else ""
            nav_lines.append(f"- `{np.get('url')}` ({np.get('title', '')[:40]}, tables={tb_cnt}{fm_note}) -> `{np.get('saved_json')}`")
        deep_parts.append("\n".join(nav_lines))

    mail_inb = getattr(manifest, "mail_inbox", None) or {}
    if isinstance(mail_inb, dict) and mail_inb.get("count", 0) > 0:
        ml_lines = [
            f"### PRE-FETCHED MAIL INBOX ({mail_inb.get('count')} msgs -> `{mail_inb.get('saved_path')}`)",
            "_Inbox messages and attachment links are ALREADY fetched — do NOT brute-force message IDs!_",
        ]
        for m in (mail_inb.get("messages") or [])[:12]:
            if isinstance(m, dict):
                ml_lines.append(f"- `{m.get('id')}`: {str(m.get('title') or '')[:60]} (atts={m.get('attachments', 0)}, `{m.get('url')}`)")
        deep_parts.append("\n".join(ml_lines))

    if deep_parts:
        deep_blob = "\n\n".join(deep_parts)
        if len(deep_blob) > 2_500:
            deep_blob = deep_blob[:2_490].rstrip() + "\n..."
        block += deep_blob + "\n\n"

    if priority_docs:
        shown = priority_docs[:25]
        extra_note = f"\n- ... (+{len(priority_docs) - 25} more in /tmp/work/manifest.json)" if len(priority_docs) > 25 else ""
        block += (
            f"### PRIORITY INPUT FILES ({len(priority_docs)})\n"
            + "\n".join(f"- {p}" for p in shown)
            + extra_note
            + "\n\n"
        )

    heavy_visual = len(scanned_pdfs) >= 2 or len(image_inputs) >= 3 or (len(scanned_pdfs) + len(image_inputs)) >= 3
    if scanned_pdfs or image_inputs:
        block += "### VISUAL / SCANNED DOCUMENT INPUTS\n"
        if heavy_visual:
            block += (
                "Multiple scanned PDFs/images detected. Use `batch_inspect_documents(paths=[...], question=..., escalate_pro=True)` "
                "for parallel `v-flash` extraction + high-DPI `v-pro` (`medium`) verification of stamps/handwriting/tables.\n"
            )
        else:
            block += (
                "For clear single-page scans/images, 1 full-page `inspect_image` plus at most 1-2 targeted crops on genuinely "
                "ambiguous digits, stamps, or handwritten edits is sufficient; avoid redundant crops once values are clear.\n"
            )
        if scanned_pdfs:
            block += (
                f"Scanned / image-only PDFs ({len(scanned_pdfs)}):\n"
                + "\n".join(f"- {p}" for p in scanned_pdfs[:30])
                + "\n"
            )
        if image_inputs:
            block += (
                f"Image files ({len(image_inputs)}):\n"
                + "\n".join(f"- {p}" for p in image_inputs[:30])
                + "\n"
            )
        block += "\n"

    if legacy_inputs:
        block += (
            "### LEGACY NON-UTF-8 FILES DETECTED\n"
            "Inspect raw bytes with `python3 /tmp/work/extract.py hex-dump <path>` and decode programmatically per policy:\n"
            + "\n".join(
                f"- {f.get('path')} (hex_preview={str(f.get('hex_preview', ''))[:120]})"
                for f in legacy_inputs[:20]
            )
            + "\n\n"
        )

    if manifest.policy_docs:
        ordered_docs = _sort_policy_docs_chronological(list(manifest.policy_docs))
        doc_chunks: list[str] = []
        used = 0
        for doc in ordered_docs:
            preview = str(doc.get("preview", ""))
            rem = max(0, _INLINE_POLICY_CHAR_CAP - used)
            if rem <= 200:
                doc_chunks.append(
                    f"#### {doc.get('path')} (NOT INLINED — READ FULL TEXT AT `{doc.get('saved_path')}`, {doc.get('total_chars')} chars; policy reads return up to 16K chars unchopped)"
                )
                continue
            snippet = preview[:rem]
            used += len(snippet)
            if doc.get("scanned_pdf"):
                note = " (SCANNED_IMAGE_ONLY_PDF — use `inspect_image` or `batch_inspect_documents`)"
            elif doc.get("truncated") or len(snippet) < int(doc.get("total_chars", 0)):
                note = f" (TRUNCATED — full text saved at `{doc.get('saved_path')}`, {doc.get('total_chars')} chars; reading this policy file returns up to 16K chars unchopped)"
            else:
                note = f" (full text, {doc.get('total_chars')} chars, saved at `{doc.get('saved_path')}`)"
            doc_chunks.append(f"#### {doc.get('path')}{note}\n```\n{snippet}\n```")
        block += (
            "### VERBATIM EXTRACTED POLICY / TEXT DOCS (overrides/newest first)\n"
            "_Full texts of all non-truncated docs above are ALREADY loaded — do NOT re-run `pdftotext`/`cat` on them._\n\n"
            + "\n\n".join(doc_chunks)
            + "\n\n"
        )

    if manifest.xlsx_docs:
        xl_chunks: list[str] = []
        used_xl = 0
        for doc in manifest.xlsx_docs:
            schema_card = doc.get("schema_card")
            if isinstance(schema_card, dict) and schema_card:
                snippet = json.dumps(schema_card, ensure_ascii=False, sort_keys=True)
            else:
                raw_prev = str(doc.get("preview", "")).strip()
                try:
                    parsed_prev = json.loads(raw_prev) if raw_prev else None
                except (TypeError, ValueError):
                    parsed_prev = None
                if parsed_prev is not None:
                    snippet = json.dumps(parsed_prev, ensure_ascii=False, sort_keys=True)
                else:
                    snippet = json.dumps(
                        {"sheets": doc.get("sheets") or [], "saved_path": doc.get("saved_path"), "total_chars": doc.get("total_chars")},
                        ensure_ascii=False,
                        sort_keys=True,
                    )
            if used_xl > 0 and (used_xl + len(snippet) > 6_000):
                snippet = json.dumps(
                    {"sheets": doc.get("sheets") or [], "saved_path": doc.get("saved_path"), "note": "see saved_path"},
                    ensure_ascii=False,
                    sort_keys=True,
                )
            used_xl += len(snippet)
            note = f" (sheets={doc.get('sheets')}; full JSON saved at `{doc.get('saved_path')}`)"
            xl_chunks.append(f"#### {doc.get('path')}{note}\n```json\n{snippet}\n```")
        block += "### PRE-EXTRACTED EXCEL WORKBOOKS (STDLIB JSON — read `row['cols']['A']`)\n" + "\n\n".join(xl_chunks) + "\n\n"

    if manifest.is_gui:
        block += "Start by calling `gui_observe` to inspect the live screen."
    else:
        block += "Proceed immediately to batch-extract any remaining data (portals, attachments, XML/DOCX/archives, images) and write `/tmp/work/solver.py`."
    return block
