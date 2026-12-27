"""Stage 2B: Bounded parallel batch OCR/document ingestion (v-flash triage + v-pro escalation)."""

from __future__ import annotations

import asyncio
import json
import posixpath
import re
import shlex
import time
from typing import Any

from harbor.environments.base import BaseEnvironment

from ..control_plane.budget import BudgetAndTimeGovernor
from ..control_plane.container_io import upload_text
from ..control_plane.dispatcher import ContextOverflowError, ModelDispatcher
from ..control_plane.memory import MemoryAndLivelockPlane
from ._json_utils import extract_first_json_object

_DEFAULT_CONCURRENCY = 2
_DEFAULT_DPI = 150
_ESCALATE_DPI = 200
_MAX_PRO_ESCALATIONS = 8
_MAX_BATCH_PAGES = 24
_NATIVE_TEXT_SKIP_CHARS = 120


def _parse_json_dict(text: str) -> dict[str, Any]:
    parsed = extract_first_json_object(text)
    if parsed is not None:
        return parsed
    return {"summary": (text or "").strip()[:1500], "needs_pro_review": False}


async def _fetch_image_b64(env: BaseEnvironment, path: str) -> str | None:
    try:
        res = await env.exec(
            f"python3 /tmp/work/extract.py image {shlex.quote(path)}",
            timeout_sec=20,
        )
        if res.return_code != 0 or not res.stdout:
            return None
        data = json.loads(res.stdout.strip())
        return str(data.get("b64") or "") or None
    except Exception:
        return None


def parse_pages(pages_arg: str | None, default_max: int = 8) -> tuple[int, int]:
    """Parse 1-based page range string into (first_page, page_count).

    Examples:
      parse_pages("3-5") -> (3, 3)
      parse_pages("4")   -> (4, 1)
      parse_pages("")    -> (1, default_max)
    """
    raw = str(pages_arg or "").strip()
    fallback_max = max(1, int(default_max or 8))
    if not raw:
        return 1, fallback_max
    if "-" in raw:
        parts = raw.split("-", 1)
        if parts[0].strip().isdigit() and parts[1].strip().isdigit():
            first_pg = max(1, int(parts[0].strip()))
            end_pg = max(first_pg, int(parts[1].strip()))
            return first_pg, max(1, end_pg - first_pg + 1)
    if raw.isdigit():
        return max(1, int(raw)), 1
    return 1, fallback_max


async def _render_pdf_pages(
    env: BaseEnvironment,
    pdf_path: str,
    *,
    dpi: int,
    max_pages: int,
    first_page: int = 1,
) -> list[dict[str, Any]]:
    last_page = first_page + max(1, max_pages) - 1
    cmd = (
        f"python3 /tmp/work/extract.py pdf-pages {shlex.quote(pdf_path)} "
        f"--dpi {int(dpi)} --pages {int(first_page)}-{int(last_page)}"
    )
    try:
        res = await env.exec(cmd, timeout_sec=50)
        if res.return_code != 0 or not res.stdout:
            return []
        data = json.loads(res.stdout.strip())
        return list(data.get("pages") or [])
    except Exception:
        return []


async def _try_native_pdf_text(env: BaseEnvironment, pdf_path: str) -> str:
    """Fast 0-LLM pdftotext check to avoid wasting vision RPM on text-rich native PDFs."""
    cmd = f"pdftotext -layout {shlex.quote(pdf_path)} - 2>/dev/null || true"
    try:
        res = await env.exec(cmd, timeout_sec=8)
        if res.return_code == 0 and res.stdout:
            return str(res.stdout).strip()
    except Exception:
        pass
    return ""


async def run_batch_inspect_documents(
    *,
    env: BaseEnvironment,
    dispatcher: ModelDispatcher,
    governor: BudgetAndTimeGovernor,
    memory: MemoryAndLivelockPlane,
    paths: list[str],
    extraction_prompt: str,
    max_pages_per_pdf: int = 8,
    first_page: int = 1,
    escalate_patterns: list[str] | None = None,
    escalate_pro: bool = True,
    concurrency: int = _DEFAULT_CONCURRENCY,
    parent_step_id: int | None = None,
    parent_tool_call_id: str | None = None,
) -> dict[str, Any]:
    """Render PDFs and transcribe documents in bounded parallel v-flash calls with selective v-pro escalation."""
    clean_paths = [str(p).strip() for p in (paths or []) if str(p).strip()]
    if not clean_paths:
        return {"ok": False, "error": "No paths provided.", "documents": []}

    # Hard CONVERGE guard: never start a new heavy batch OCR sweep with <160s remaining.
    if governor.remaining_sec() < 160.0:
        return {
            "ok": False,
            "error": (
                f"BATCH_OCR_TIME_CAP ({governor.remaining_sec():.0f}s left): Do NOT start new batch OCR sweeps late in the trial. "
                "Use already-extracted `/tmp/work/ocr_index.json` + `pdftotext` and finish `/tmp/work/solver.py` + `submit_action_plan` now."
            ),
            "documents": [],
        }

    # Load any existing /tmp/work/ocr_index.json so repeated batch calls merge & deduplicate instead of overwriting.
    existing_docs: dict[tuple[str, int], dict[str, Any]] = {}
    try:
        r_prev = await env.exec("cat /tmp/work/ocr_index.json 2>/dev/null || true", timeout_sec=10)
        if r_prev.return_code == 0 and (r_prev.stdout or "").strip().startswith("{"):
            prev_idx = json.loads(r_prev.stdout.strip())
            for d in prev_idx.get("documents") or []:
                if isinstance(d, dict) and d.get("ok") and d.get("source"):
                    existing_docs[(str(d["source"]), int(d.get("page") or 1))] = d
    except Exception:
        existing_docs = {}

    # Step 1: Expand PDFs into page PNGs (bounded per-PDF & total pages + wall-clock budget).
    # Native text-rich PDFs that don't match escalation hints are extracted via pdftotext (0 LLM tokens/RPM!).
    t_batch_start = time.monotonic()
    max_batch_sec = min(150.0, max(45.0, governor.remaining_sec() - 200.0))
    eff_max_pages = min(
        max(1, int(max_pages_per_pdf)),
        2 if len(clean_paths) >= 15 else (4 if len(clean_paths) >= 8 else max(1, int(max_pages_per_pdf))),
    )
    esc_hints = [p.lower() for p in (escalate_patterns or []) if str(p).strip()]
    targets: list[dict[str, Any]] = []
    native_results: list[dict[str, Any]] = []
    skipped_overflow: list[str] = []
    for src in clean_paths:
        if len(targets) >= _MAX_BATCH_PAGES:
            skipped_overflow.append(src)
            continue
        if src.lower().endswith(".pdf"):
            prev_rec = existing_docs.get((src, 1))
            if prev_rec is not None:
                targets.append({"source": src, "page": 1, "img_path": ""})
                continue
            native_txt = await _try_native_pdf_text(env, src)
            non_ws_len = len("".join(native_txt.split()))
            src_low = src.lower()
            txt_low = native_txt.lower()
            matches_esc = any(h in src_low or h in txt_low for h in esc_hints)
            if non_ws_len >= _NATIVE_TEXT_SKIP_CHARS and not matches_esc:
                stem = re.sub(r"[^A-Za-z0-9_-]+", "_", posixpath.splitext(posixpath.basename(src))[0]).strip("_")[:60] or "doc"
                saved_txt_path = f"/tmp/work/extracted/native_{stem}.txt"
                try:
                    await upload_text(env, saved_txt_path, native_txt)
                except Exception:
                    saved_txt_path = ""
                native_results.append({
                    "source": src,
                    "page": 1,
                    "img_path": "",
                    "ok": True,
                    "tier": "pdftotext",
                    "extracted": {
                        "summary": native_txt[:2000],
                        "native_text": True,
                        "total_chars": len(native_txt),
                        "saved_path": saved_txt_path,
                    },
                })
                continue
            rem_slots = max(1, _MAX_BATCH_PAGES - len(targets))
            pages = await _render_pdf_pages(
                env,
                src,
                dpi=_DEFAULT_DPI,
                max_pages=min(eff_max_pages, rem_slots),
                first_page=max(1, int(first_page)),
            )
            if not pages:
                targets.append({"source": src, "page": 0, "img_path": None, "error": "pdf render failed"})
            else:
                for pg in pages:
                    if len(targets) >= _MAX_BATCH_PAGES:
                        break
                    targets.append({"source": src, "page": int(pg.get("page") or 1), "img_path": str(pg.get("path") or "")})
        else:
            targets.append({"source": src, "page": 1, "img_path": src})

    sem = asyncio.Semaphore(max(1, min(2, int(concurrency))))

    flash_system = (
        "Extract factual structured fields from this document page/image.\n"
        "Return ONLY JSON:\n"
        '{"summary": "...", "dates": ["YYYY-MM-DD"], "ids": ["..."], "amounts": ["..."], '
        '"key_tables": [], "override_signals": [], "needs_pro_review": false, "review_reason": ""}\n'
        "Set `needs_pro_review=true` if the image has handwriting, red stamps/seals, strikethroughs, "
        "checkmarks/crosses (✓/✗), blurry/low-contrast digits, or conflicting totals."
    )

    async def _process_one(item: dict[str, Any]) -> dict[str, Any]:
        prev_rec = existing_docs.get((str(item.get("source", "")), int(item.get("page") or 1)))
        if prev_rec is not None:
            return {**item, "ok": True, "tier": str(prev_rec.get("tier") or "v-flash"), "extracted": prev_rec.get("extracted") or {}, "cached": True}
        if item.get("error") or not item.get("img_path"):
            return {**item, "ok": False, "tier": "none", "extracted": {"error": item.get("error", "missing image")}}
        if governor.remaining_sec() < 120.0 or (time.monotonic() - t_batch_start) > max_batch_sec:
            return {**item, "ok": False, "tier": "none", "extracted": {"error": "skipped: batch wall-clock cap"}}
        async with sem:
            img_b64 = await _fetch_image_b64(env, item["img_path"])
            if not img_b64:
                return {**item, "ok": False, "tier": "none", "extracted": {"error": "image read failed"}}
            try:
                res = await dispatcher.complete(
                    tier="v-flash",
                    messages=[
                        {"role": "system", "content": flash_system},
                        {
                            "role": "user",
                            "content": [
                                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img_b64}"}},
                                {
                                    "type": "text",
                                    "text": f"File: {item['source']} (page {item['page']})\nExtraction goal: {extraction_prompt}",
                                },
                            ],
                        },
                    ],
                    max_tokens=1536,
                    response_format={"type": "json_object"},
                    log_subcall_stage="vision_batch_flash",
                    parent_step_id=parent_step_id,
                    parent_tool_call_id=parent_tool_call_id,
                )
                parsed = _parse_json_dict(res.content)
                return {**item, "ok": True, "tier": "v-flash", "extracted": parsed}
            except ContextOverflowError as exc:
                return {**item, "ok": False, "tier": "v-flash", "extracted": {"error": f"overflow: {str(exc)[:120]}"}}
            except Exception as exc:
                return {**item, "ok": False, "tier": "v-flash", "extracted": {"error": f"{type(exc).__name__}: {str(exc)[:120]}"}}

    results = list(native_results) + list(await asyncio.gather(*(_process_one(t) for t in targets)))

    # Step 2: Selective v-pro escalation for flagged pages/images (handwriting, stamps, strikethrough, ✓/✗).
    escalated_count = 0
    pro_system = (
        "You are a precision document auditor reviewing a FLAGGED scan/image. "
        "Carefully verify handwritten numbers vs words, red stamps/seals, signatures, strikethroughs, "
        "✓/✗ checkmarks, dates, IDs, and line-item arithmetic.\n"
        "Return ONLY strict JSON with verified fields: "
        '{"summary": "...", "dates": [], "ids": [], "amounts": [], "verified_checks": [], "conflicts": []}'
    )

    for rec in (results if escalate_pro else ()):
        if (
            escalated_count >= _MAX_PRO_ESCALATIONS
            or governor.remaining_sec() < 130.0
            or (time.monotonic() - t_batch_start) > (max_batch_sec + 30.0)
        ):
            break
        if not rec.get("ok") or rec.get("tier") == "pdftotext":
            continue
        ext = rec.get("extracted") or {}
        text_blob = json.dumps(ext, ensure_ascii=False).lower()
        hint_match = any(h in text_blob or h in str(rec.get("source", "")).lower() for h in esc_hints)
        if not (ext.get("needs_pro_review") or hint_match):
            continue
        escalated_count += 1
        img_path = str(rec.get("img_path") or "")
        src = str(rec.get("source") or "")
        if src.lower().endswith(".pdf") and rec.get("page", 0) >= 1:
            hi_pages = await _render_pdf_pages(env, src, dpi=_ESCALATE_DPI, max_pages=1, first_page=int(rec["page"]))
            if hi_pages and hi_pages[0].get("path"):
                img_path = str(hi_pages[0]["path"])
        img_b64 = await _fetch_image_b64(env, img_path)
        if not img_b64:
            continue
        try:
            res_pro = await dispatcher.complete(
                tier="v-pro",
                messages=[
                    {"role": "system", "content": pro_system},
                    {
                        "role": "user",
                        "content": [
                            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img_b64}"}},
                            {
                                "type": "text",
                                "text": (
                                    f"File: {src} (page {rec['page']})\n"
                                    f"Flag reason: {ext.get('review_reason') or 'pattern match'}\n"
                                    f"Goal: {extraction_prompt}\n"
                                    f"Prior v-flash draft: {json.dumps(ext, ensure_ascii=False)[:1500]}"
                                ),
                            },
                        ],
                    },
                ],
                reasoning_effort="low",
                max_tokens=4096,
                response_format={"type": "json_object"},
                log_subcall_stage="vision_batch_pro",
                parent_step_id=parent_step_id,
                parent_tool_call_id=parent_tool_call_id,
            )
            rec["tier"] = "v-pro"
            rec["extracted_flash"] = ext
            rec["extracted"] = _parse_json_dict(res_pro.content)
        except Exception as exc:
            rec["pro_error"] = f"{type(exc).__name__}: {str(exc)[:120]}"

    merged_map: dict[tuple[str, int], dict[str, Any]] = dict(existing_docs)
    for r in results:
        merged_map[(str(r["source"]), int(r.get("page") or 1))] = {
            "source": r["source"],
            "page": r["page"],
            "tier": r["tier"],
            "ok": r["ok"],
            "extracted": r["extracted"],
        }
    merged_docs = list(merged_map.values())
    index_payload = {
        "total_sources": len({d["source"] for d in merged_docs}),
        "total_pages": len(merged_docs),
        "ok_pages": sum(1 for d in merged_docs if d.get("ok")),
        "pro_escalated": escalated_count,
        "documents": merged_docs,
    }
    await upload_text(env, "/tmp/work/ocr_index.json", json.dumps(index_payload, ensure_ascii=False, indent=2))

    # Build compact bounded summary for the main loop.
    summary_lines = [
        f"Batch OCR complete: {index_payload['ok_pages']}/{index_payload['total_pages']} pages across "
        f"{index_payload['total_sources']} source(s) (pro_escalated={escalated_count}). Full index: /tmp/work/ocr_index.json"
    ]
    for d in index_payload["documents"][:24]:
        ext = d["extracted"]
        snippet = str(ext.get("summary") or ext.get("error") or "")[:180].replace("\n", " ")
        dates = ext.get("dates") or []
        flags = ext.get("override_signals") or []
        meta = f" dates={dates[:2]}" if dates else ""
        meta += f" override={flags[:2]}" if flags else ""
        summary_lines.append(f"- {d['source']}#p{d['page']} [{d['tier']}]{meta}: {snippet}")
    if len(index_payload["documents"]) > 24:
        summary_lines.append(f"... ({len(index_payload['documents']) - 24} more pages in /tmp/work/ocr_index.json)")
    if skipped_overflow:
        summary_lines.append(
            f"NOTE: {len(skipped_overflow)} source(s) exceeded the {_MAX_BATCH_PAGES}-page per-call cap "
            f"(e.g. {skipped_overflow[:5]}); use `pdftotext` for text PDFs or call `inspect_image` on specific files."
        )

    summary_text = "\n".join(summary_lines)
    summary_text = await memory.store_observation(env, summary_text, label="batch_ocr")
    return {"ok": index_payload["ok_pages"] > 0, "summary": summary_text, "index": index_payload}
