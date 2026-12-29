"""Layer [T] v6.0 Tool Interface: Clean, concise tool schemas for Unified Pro-First + Visual GUI."""

from __future__ import annotations

import json
from typing import Any


def measure_messages(messages: list[dict[str, Any]]) -> tuple[int, int]:
    """Return (text_chars, n_images) across messages without inflating on base64 image payloads."""
    chars = 0
    n_images = 0
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") == "image_url":
                    n_images += 1
                elif isinstance(part, dict) and part.get("type") == "text":
                    chars += len(str(part.get("text", "")))
                else:
                    chars += len(json.dumps(part, ensure_ascii=False))
        elif isinstance(content, str):
            chars += len(content)
        elif content is not None:
            chars += len(json.dumps(content, ensure_ascii=False))
        if msg.get("tool_calls"):
            chars += len(json.dumps(msg["tool_calls"], ensure_ascii=False))
        if msg.get("reasoning_content"):
            chars += len(str(msg["reasoning_content"]))
    return chars, n_images


def estimate_prompt_chars(messages: list[dict[str, Any]]) -> int:
    """Estimate text prompt length without inflating on base64 image payloads (~4K chars per image)."""
    chars, n_images = measure_messages(messages)
    return chars + (4_000 * n_images)


def suppress_binary_stdout(text: str) -> str:
    """Suppress binary garbage (e.g., accidental `cat *.png`) before it pollutes context."""
    if not text:
        return text
    raw_len = len(text)
    if "\x00" in text:
        return f"[BINARY STDOUT SUPPRESSED ({raw_len} bytes). Use inspect_image or python3 to process binary/image files.]"
    sample = text[:2048]
    if sample:
        ctrl = sum(1 for ch in sample if ord(ch) < 32 and ch not in ("\n", "\r", "\t"))
        if (ctrl / len(sample)) > 0.15:
            return f"[BINARY STDOUT SUPPRESSED ({raw_len} bytes). Use inspect_image or python3 to process binary/image files.]"
    return text


def build_base_tools(is_gui: bool = False) -> list[dict[str, Any]]:
    """Build v6.0 tool schemas (zero split-brain compiler; transactional commit_plan; clean GUI)."""
    tools: list[dict[str, Any]] = [
        {
            "type": "function",
            "function": {
                "name": "run_shell",
                "description": (
                    "Run bash/python inside the container (default 90s timeout, returns EXIT=124 on timeout). "
                    "In readonly mode: write scratch/extracted/staged files only under `/tmp/work/`; "
                    "never modify protected input dirs or `/app/output/` before Gate approval."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "command": {"type": "string"},
                        "timeout_sec": {"type": "integer", "description": "Optional timeout (10-180s, default 90)."},
                    },
                    "required": ["command"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "write_file",
                "description": (
                    "Write UTF-8 text to an absolute path (e.g. `/tmp/work/solver.py`). "
                    "Use `patch_file` for targeted edits to existing scripts."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "content": {"type": "string"},
                        "then_run": {
                            "type": "string",
                            "description": "Optional shell command to run right after a successful edit, e.g. `python3 /tmp/work/solver.py`. Saves a turn.",
                        },
                    },
                    "required": ["path", "content"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "patch_file",
                "description": "Replace an exact non-empty substring inside an existing file.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "old_str": {"type": "string"},
                        "new_str": {"type": "string"},
                        "replace_all": {"type": "boolean", "description": "Replace every occurrence (default false: first only)."},
                        "then_run": {
                            "type": "string",
                            "description": "Optional shell command to run right after a successful edit, e.g. `python3 /tmp/work/solver.py`. Saves a turn.",
                        },
                    },
                    "required": ["path", "old_str", "new_str"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "inspect_image",
                "description": (
                    "Inspect an image or a single PDF page (auto-rendered at 200 DPI) using multimodal vision. "
                    "Optionally crop-zoom via `box='x1,y1,x2,y2'`. Defaults to `use_pro=true` for maximum accuracy."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "question": {"type": "string"},
                        "box": {"type": "string", "description": "Optional crop box 'x1,y1,x2,y2'."},
                        "page": {"type": "integer", "description": "1-based page number for PDFs (default 1)."},
                        "use_pro": {"type": "boolean", "description": "Default true for precision OCR/stamps/handwriting."},
                    },
                    "required": ["path", "question"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "batch_inspect_documents",
                "description": (
                    "Transcribe many scanned PDFs or images in one call (all pages, up to 48). Returns verbatim text with "
                    "✓/✗, stamps and struck-out lines marked, re-checks unclear pages at higher resolution, and saves every "
                    "page read so far to `/tmp/work/extracted/ocr_all.txt`. Pages already read are not read again."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "paths": {"type": "array", "items": {"type": "string"}},
                        "question": {"type": "string"},
                        "pages": {"type": "string", "description": "Page range for PDFs, e.g. '1-5' (default '1-8')."},
                        "escalate_pro": {"type": "boolean", "description": "Default true."},
                    },
                    "required": ["paths", "question"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "summarize_large_doc",
                "description": (
                    "Read-only 128K-context `v-flash` extractor for a single oversized (>35K chars) log, PDF text, "
                    "or HTML dump so it does not crowd main context."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Absolute container path to UTF-8 text/JSON/HTML/log file."},
                        "question": {"type": "string", "description": "Exact fields/rules/records to extract."},
                    },
                    "required": ["path", "question"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "load_bookmark",
                "description": "Read verbatim lines (<=6K chars) from a truncated observation bookmark in `/tmp/work/bookmarks/`.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "bookmark_id": {"type": "string"},
                        "start_line": {"type": "integer"},
                        "end_line": {"type": "integer"},
                    },
                    "required": ["bookmark_id"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "submit_action_plan",
                "description": (
                    "Submit staged deliverables (`/tmp/work/staged_output/*`), `policy_checklist`, and planned "
                    "mutations to the 2-Layer Pre-Commit Gate (Deterministic Checks + Independent `v-pro` Policy Audit). "
                    "On APPROVE, the harness AUTOMATICALLY and IDEMPOTENTLY promotes approved outputs to `/app/output/` "
                    "and executes structured `external_mutations` (or one-shot `commit_script`) exactly once!"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "outputs": {
                            "type": "array",
                            "description": "Deliverables to promote to `/app/output/...` (each `{path, summary}`).",
                            "items": {"type": "object"},
                        },
                        "external_mutations": {
                            "type": "array",
                            "description": (
                                "Executable HTTP/mail mutations (must be [] for read-only tasks). Each entry may include "
                                "`idempotency_key`, `method` (POST/PUT/PATCH/DELETE), `url`, `json` or `form` or `data`, "
                                "and for emails `to`, `in_reply_to`, `subject`, `body`."
                            ),
                            "items": {"type": "object"},
                        },
                        "mutations_file": {
                            "type": "string",
                            "description": (
                                "Preferred over typing `external_mutations`: path of a JSON list with the same entries, written by the "
                                "solver (e.g. `/tmp/work/mutations.json`), so that no value is retyped. Pass `external_mutations: []` with it."
                            ),
                        },
                        "commit_script": {
                            "type": "string",
                            "description": (
                                "Optional path (e.g. `/tmp/work/commit_mutations.py`) for complex multi-step mutations "
                                "(e.g. CSRF tokens). Executed ONCE by the harness on APPROVE; never run manually twice."
                            ),
                        },
                        "policy_checklist": {
                            "type": "array",
                            "description": "Rule-by-rule verification checklist: [{clause, rule, how_enforced, verified_result}].",
                            "items": {"type": "object"},
                        },
                        "processed_item_ids": {
                            "type": "array",
                            "description": "For GUI tasks: list of in-scope item_ids committed via `gui_act_commit`.",
                            "items": {"type": "string"},
                        },
                        "readback_urls": {
                            "type": "array",
                            "description": "Optional HTTP GET URLs to verify after commit.",
                            "items": {"type": "string"},
                        },
                        "solver_path": {"type": "string", "description": "Path to solver script (default `/tmp/work/solver.py`)."},
                        "verification_summary": {"type": "string"},
                    },
                    "required": ["outputs", "external_mutations", "verification_summary"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "finish_task",
                "description": "Finish execution and run Stage 4 Post-Commit Readback & Deterministic Audit.",
                "parameters": {
                    "type": "object",
                    "properties": {"summary": {"type": "string"}},
                    "required": ["summary"],
                },
            },
        },
    ]

    if is_gui:
        tools.extend(
            [
                {
                    "type": "function",
                    "function": {
                        "name": "update_state",
                        "description": (
                            "Update `/tmp/work/state.json`. Maintain `gui_scope_manifest` mapping every discovered "
                            "item_id to `{in_scope: bool, decision: str, reason_code?: str, status: 'PENDING'|'COMMITTED_VERIFIED'|'SKIPPED_OUT_OF_SCOPE'}`."
                        ),
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "confirmed_rules": {"type": "array", "items": {"type": "string"}},
                                "ruled_out": {"type": "array", "items": {"type": "string"}},
                                "extracted_files": {"type": "object"},
                                "items_status": {"type": "object"},
                                "gui_scope_manifest": {"type": "object"},
                            },
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "gui_observe",
                        "description": "Capture the current screenshot with crisp 50/100px coordinate ruler, pixel diff, and screen_hash.",
                        "parameters": {"type": "object", "properties": {}},
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "gui_capture_sweep",
                        "description": (
                            "Capture up to 4-6 sequential scrolled/paged screenshots in ONE tool call (stops early when "
                            "diff_pct < 0.15%). Ideal for reading multi-page browser PDFs or scrolling entire tables in "
                            "one turn instead of 10+ single scroll turns. Supports lossless local `rotate_deg` (90/180/270) "
                            "if a PDF page renders sideways/upside-down."
                        ),
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "steps": {"type": "integer", "description": "Max frames to capture (1-6, default 4)."},
                                "key": {"type": "string", "description": "Key per step (default 'pagedown'; ignored if scroll_dy != 0)."},
                                "scroll_dy": {"type": "integer", "description": "Scroll wheel delta per step (dy>0 DOWN, dy<0 UP; 0 uses key)."},
                                "x": {"type": "integer", "description": "Optional scroll cursor x."},
                                "y": {"type": "integer", "description": "Optional scroll cursor y."},
                                "rotate_deg": {"type": "integer", "description": "Clockwise lossless rotation: 0, 90, 180, or 270."},
                            },
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "gui_crop_zoom",
                        "description": "Crop the latest GUI frame at 1:1 resolution with absolute coordinate rulers (`box='x1,y1,x2,y2'`) and inspect with vision.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "box": {"type": "string"},
                                "question": {"type": "string"},
                                "use_pro": {"type": "boolean", "description": "Default true."},
                            },
                            "required": ["box", "question"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "gui_act_reversible",
                        "description": (
                            "Execute a batched sequence of REVERSIBLE GUI actions (click row/tab/field, type text with "
                            "`clear_first: true`, press Tab/Escape, scroll `dy > 0` DOWN / `dy < 0` UP, wait). "
                            "Do NOT use for final Approve/Reject/Save/Submit/Send buttons — use `gui_act_commit` for those."
                        ),
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "screen_notes": {
                                    "type": "string",
                                    "description": (
                                        "Everything on the CURRENT screenshot that you will need later: record id, date, amount, status, "
                                        "attachments, stamps, rules. The screenshot is removed after this action; only these notes stay."
                                    ),
                                },
                                "clicks_on": {
                                    "type": "array",
                                    "items": {"type": "string"},
                                    "description": (
                                        "What each click in `ops` lands on, with its visible text, e.g. ['row PC-101', 'dropdown Mã lý do']; "
                                        "[] if there is no click. A button that saves a decision is refused here, also just to see what it does."
                                    ),
                                },
                                "ops": {"type": "array", "items": {"type": "object"}},
                                "intent_text": {"type": "string"},
                                "target_description": {"type": "string"},
                            },
                            "required": ["screen_notes", "clicks_on", "ops"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "gui_act_commit",
                        "description": (
                            "Execute an IRREVERSIBLE GUI action (Approve, Reject, Save Answer, Submit, Send, Delete) "
                            "at exact `(x, y)` (or `target_description`). Draws a crosshair crop for pre-click target "
                            "verification, completes a plain confirmation dialog by itself, and reports `click_result`. The item counts "
                            "as committed only when `ok` is true; otherwise follow `next_step`."
                        ),
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "screen_notes": {
                                    "type": "string",
                                    "description": (
                                        "Everything on the CURRENT screenshot that you will need later: record id, date, amount, status, "
                                        "attachments, stamps, rules. The screenshot is removed after this action; only these notes stay."
                                    ),
                                },
                                "item_id": {"type": "string"},
                                "target_description": {"type": "string"},
                                "x": {"type": "integer", "description": "Exact target pixel x from coordinate ruler."},
                                "y": {"type": "integer", "description": "Exact target pixel y from coordinate ruler."},
                                "scope_attributes": {"type": "object"},
                                "evidence_summary": {"type": "string"},
                                "reason_code": {"type": "string"},
                                "crop_box": {"type": "string"},
                                "extra_ops_after_click": {"type": "array", "items": {"type": "object"}},
                                "recommit": {"type": "boolean", "description": "Set true only to save an already committed form again with corrected values."},
                            },
                            "required": [
                                "item_id",
                                "target_description",
                                "scope_attributes",
                                "evidence_summary",
                            ],
                        },
                    },
                },
            ]
        )
    return tools
