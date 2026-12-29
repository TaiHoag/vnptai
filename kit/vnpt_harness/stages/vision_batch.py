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
from ..control_plane.container_io import exec_safe, upload_text
from ..control_plane.dispatcher import ModelDispatcher
from ..control_plane.memory import MemoryAndLivelockPlane
from ._json_utils import extract_first_json_object

_DEFAULT_CONCURRENCY = 2
_DEFAULT_DPI = 150
_ESCALATE_DPI = 200
_MAX_PRO_ESCALATIONS = 8
_MAX_BATCH_PAGES = 48
# Several pages per request: the quota counts requests, and one page per call spent up to 24 of them on one batch.
_PAGES_PER_CALL = 4
_NATIVE_TEXT_SKIP_CHARS = 120


def _parse_json_dict(text: str) -> dict[str, Any]:
    parsed = extract_first_json_object(text)
    if parsed is not None:
        return parsed
    return {"summary": (text or "").strip()[:1500], "needs_pro_review": False}


def _page_text(extracted: dict[str, Any]) -> str:
    """Readable text of one page: goal answer first, then the verbatim transcript."""
    if extracted.get("error"):
        return f"ERROR: {extracted['error']}"
    parts = [str(extracted.get(k) or "").strip() for k in ("summary", "answer", "transcript")]
    extras = {
        k: extracted[k] for k in ("ids", "amounts", "verified_checks", "conflicts", "native_text", "saved_path") if extracted.get(k)
    }
    if extras:
        parts.append(json.dumps(extras, ensure_ascii=False))
    return "\n".join(p for p in parts if p)


async def _fetch_image_b64(env: BaseEnvironment, path: str) -> str | None:
    try:
        res = await exec_safe(
            env, f"python3 /tmp/work/extract.py image {shlex.quote(path)}",
            timeout_sec=20,
        )
        if res.return_code != 0 or not res.stdout:
            return None
        data = json.loads(res.stdout.strip())
        return str(data.get("b64") or "") or None
    except Exception:
        return None


def parse_pages(pages: str | None, default_count: int = 8) -> tuple[int, int]:
    """'3-5' -> (3, 3); '4' -> (4, 1); empty or unreadable -> (1, default_count)."""
    m = re.fullmatch(r"\s*(\d+)\s*(?:-\s*(\d+)\s*)?", str(pages or ""))
    if not m:
        return 1, max(1, int(default_count))
    first = max(1, int(m.group(1)))
    last = max(first, int(m.group(2) or first))
    return first, last - first + 1


def unread_pages(docs: list[dict[str, Any]]) -> dict[str, list[int]]:
    """Pages of partly read PDFs that no call has read, per file."""
    read: dict[str, set[int]] = {}
    count: dict[str, int] = {}
    for d in docs:
        src = str(d.get("source"))
        count[src] = max(count.get(src, 0), int(d.get("page_count") or 0))
        if d.get("ok"):
            read.setdefault(src, set()).add(int(d.get("page") or 1))
    return {s: left for s, n in count.items() if (left := sorted(set(range(1, n + 1)) - read.get(s, set())))}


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
        res = await exec_safe(env, cmd, timeout_sec=50)
        if res.return_code != 0 or not res.stdout:
            return []
        data = json.loads(res.stdout.strip())
        count = int(data.get("page_count") or 0)
        pages = [{**pg, "page_count": count} for pg in data.get("pages") or []]
        return [pg for pg in pages if first_page <= int(pg.get("page") or 1) <= last_page]
    except Exception:
        return []


async def _try_native_pdf_text(env: BaseEnvironment, pdf_path: str) -> str:
    """Fast 0-LLM pdftotext check to avoid wasting vision RPM on text-rich native PDFs."""
    cmd = f"pdftotext -layout {shlex.quote(pdf_path)} - 2>/dev/null || true"
    try:
        res = await exec_safe(env, cmd, timeout_sec=8)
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
        r_prev = await exec_safe(env, "cat /tmp/work/ocr_index.json 2>/dev/null || true", timeout_sec=10)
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
    eff_max_pages = max(1, int(max_pages_per_pdf))
    esc_hints = [p.lower() for p in (escalate_patterns or []) if str(p).strip()]
    targets: list[dict[str, Any]] = []
    native_results: list[dict[str, Any]] = []
    cached_targets: list[dict[str, Any]] = []
    skipped_overflow: list[str] = []
    for src in clean_paths:
        if len(targets) >= _MAX_BATCH_PAGES:
            skipped_overflow.append(src)
            continue
        if src.lower().endswith(".pdf"):
            known_pages = sorted(pg for (known_src, pg) in existing_docs if known_src == src)
            if known_pages:
                cached_targets.extend({"source": src, "page": pg, "img_path": ""} for pg in known_pages)
                known_count = max(int(existing_docs[(src, pg)].get("page_count") or 0) for pg in known_pages)
                wanted = range(first_page, min(first_page + eff_max_pages - 1, known_count) + 1)
                if set(wanted) <= set(known_pages):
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
            pages = await _render_pdf_pages(env, src, dpi=_DEFAULT_DPI, max_pages=min(eff_max_pages, rem_slots), first_page=first_page)
            if not pages:
                targets.append({"source": src, "page": 0, "img_path": None, "error": "pdf render failed"})
            else:
                for pg in pages:
                    if len(targets) >= _MAX_BATCH_PAGES:
                        break
                    if (src, int(pg.get("page") or 1)) in existing_docs:
                        continue
                    targets.append({
                        "source": src, "page": int(pg.get("page") or 1), "img_path": str(pg.get("path") or ""),
                        "page_count": int(pg.get("page_count") or 0),
                    })
        else:
            targets.append({"source": src, "page": 1, "img_path": src})

    sem = asyncio.Semaphore(max(1, min(3, int(concurrency))))

    flash_system = (
        "You transcribe document pages. Each image is preceded by its page number `idx`.\n"
        "Return ONLY JSON with one entry per image:\n"
        '{"pages": [{"idx": 1, "summary": "document type and purpose in one line", '
        '"transcript": "every line verbatim, table rows as a | b | c", "answer": "what the extraction goal asks for", '
        '"dates": ["YYYY-MM-DD"], "needs_pro_review": false, "review_reason": ""}]}\n'
        "In the transcript keep every ID, number and date exactly, and mark ✓, ✗, [STRUCK OUT], [STAMP: text] and "
        "[SIGNATURE] where they appear. Never skip a row and never guess: write [?] for unreadable characters.\n"
        "Set needs_pro_review=true ONLY when digits are unreadable, handwriting carries a value, or totals conflict."
    )

    def _failed(item: dict[str, Any], error: str, tier: str = "none") -> dict[str, Any]:
        return {**item, "ok": False, "tier": tier, "extracted": {"error": error}}

    async def _transcribe(group: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if governor.remaining_sec() < 120.0 or (time.monotonic() - t_batch_start) > max_batch_sec:
            return [_failed(it, "skipped: batch wall-clock cap") for it in group]
        async with sem:
            images = await asyncio.gather(*(_fetch_image_b64(env, it["img_path"]) for it in group))
            done = [_failed(it, "image read failed") for it, b64 in zip(group, images) if not b64]
            readable = [(it, b64) for it, b64 in zip(group, images) if b64]
            if not readable:
                return done
            content: list[dict[str, Any]] = []
            for idx, (it, b64) in enumerate(readable, start=1):
                content.append({"type": "text", "text": f"idx={idx}: {it['source']} (page {it['page']})"})
                content.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}})
            content.append({"type": "text", "text": f"Extraction goal: {extraction_prompt}"})
            try:
                res = await dispatcher.complete(
                    tier="v-flash",
                    messages=[{"role": "system", "content": flash_system}, {"role": "user", "content": content}],
                    max_tokens=1024 + 1536 * len(readable),
                    response_format={"type": "json_object"},
                    log_subcall_stage="vision_batch_flash",
                    parent_step_id=parent_step_id,
                    parent_tool_call_id=parent_tool_call_id,
                )
            except Exception as exc:
                return done + [_failed(it, f"{type(exc).__name__}: {str(exc)[:120]}", "v-flash") for it, _ in readable]
        parsed = _parse_json_dict(res.content)
        pages = parsed.get("pages")
        by_idx: dict[int, dict[str, Any]] = {}
        if isinstance(pages, list):
            for pos, page in enumerate(pages, start=1):
                if isinstance(page, dict):
                    raw_idx = page.get("idx")
                    by_idx[int(raw_idx) if str(raw_idx).isdigit() else pos] = page
        elif len(readable) == 1:
            by_idx[1] = parsed
        missing: list[dict[str, Any]] = []
        for idx, (it, _) in enumerate(readable, start=1):
            if idx in by_idx:
                done.append({**it, "ok": True, "tier": "v-flash", "extracted": by_idx[idx]})
            else:
                missing.append(it)
        if missing and len(readable) > 1:  # Reply was cut short or malformed: read the lost pages one by one.
            for part in await asyncio.gather(*(_transcribe([it]) for it in missing)):
                done.extend(part)
        else:
            done.extend(_failed(it, "no transcript returned", "v-flash") for it in missing)
        return done

    results: list[dict[str, Any]] = list(native_results)
    to_read: list[dict[str, Any]] = []
    for item in cached_targets + targets:
        prev_rec = existing_docs.get((str(item.get("source", "")), int(item.get("page") or 1)))
        if prev_rec is not None:
            results.append({
                **item, "ok": True, "tier": str(prev_rec.get("tier") or "v-flash"),
                "extracted": prev_rec.get("extracted") or {}, "cached": True,
            })
        elif item.get("error") or not item.get("img_path"):
            results.append(_failed(item, str(item.get("error") or "missing image")))
        else:
            to_read.append(item)
    groups = [to_read[i : i + _PAGES_PER_CALL] for i in range(0, len(to_read), _PAGES_PER_CALL)]
    for part in await asyncio.gather(*(_transcribe(g) for g in groups)):
        results.extend(part)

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
        if not rec.get("ok") or rec.get("cached") or rec.get("tier") != "v-flash":
            continue
        ext = rec.get("extracted") or {}
        text_blob = json.dumps(ext, ensure_ascii=False).lower()
        # Match hints against what the page says, not the goal echoed back in `answer`.
        hint_text = str(ext.get("transcript") or text_blob).lower()
        hint_match = any(h in hint_text for h in esc_hints)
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
            verified = _parse_json_dict(res_pro.content)
            verified.setdefault("transcript", ext.get("transcript", ""))
            rec["extracted"] = verified
        except Exception as exc:
            rec["pro_error"] = f"{type(exc).__name__}: {str(exc)[:120]}"

    merged_map: dict[tuple[str, int], dict[str, Any]] = dict(existing_docs)
    for r in results:
        merge_key = (str(r["source"]), int(r.get("page") or 1))
        if not r["ok"] and (merged_map.get(merge_key) or {}).get("ok"):
            continue
        merged_map[merge_key] = {
            "source": r["source"],
            "page": r["page"],
            "tier": r["tier"],
            "ok": r["ok"],
            "extracted": r["extracted"],
            "page_count": int(r.get("page_count") or (merged_map.get(merge_key) or {}).get("page_count") or 0),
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

    # One readable file with every page, so the model never has to page through the JSON index.
    digest = "\n\n".join(
        f"=== {d['source']} p{d['page']} [{d['tier']}{'' if d.get('ok') else ', FAILED'}] ===\n{_page_text(d['extracted'])}"
        for d in sorted(merged_docs, key=lambda d: (str(d["source"]), int(d.get("page") or 1)))
    )
    await upload_text(env, "/tmp/work/extracted/ocr_all.txt", digest)
    fresh = {(str(r["source"]), int(r.get("page") or 1)) for r in results if not r.get("cached")}
    n_cached = len(results) - len(fresh)

    # Build compact bounded summary for the main loop.
    summary_lines = [
        f"Batch OCR complete: {index_payload['ok_pages']}/{index_payload['total_pages']} pages across "
        f"{index_payload['total_sources']} source(s) (pro_escalated={escalated_count}, already_read={n_cached}).",
        "Full transcripts of ALL pages read so far: /tmp/work/extracted/ocr_all.txt (JSON: /tmp/work/ocr_index.json). "
        "Parse that file in your solver; do NOT send the same files again.",
    ]
    for r in results:
        if r.get("cached"):
            continue
        flags = "" if r.get("ok") else ", FAILED"  # same header as ocr_all.txt: scripts are written from this text
        summary_lines.append(f"=== {r['source']} p{r['page']} [{r['tier']}{flags}] ===\n{_page_text(r['extracted'])[:1500]}")
    unread = unread_pages(merged_docs)
    if unread:
        summary_lines.insert(2, f"PAGES NOT READ YET: {json.dumps(unread, ensure_ascii=False)}. Send these files again with `pages` to read them.")
    if skipped_overflow:
        summary_lines.append(
            f"NOTE: {len(skipped_overflow)} source(s) exceeded the {_MAX_BATCH_PAGES}-page per-call cap and were NOT read: "
            f"{skipped_overflow}. Send exactly these in one more call."
        )

    summary_text = "\n".join(summary_lines)
    summary_text = await memory.store_observation(env, summary_text, label="batch_ocr")
    return {"ok": index_payload["ok_pages"] > 0, "summary": summary_text, "index": index_payload}
