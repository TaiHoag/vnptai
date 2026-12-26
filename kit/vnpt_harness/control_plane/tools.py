"""Layer [T] Tool Interface: Static cache-friendly tool schemas, prompt size estimation, and binary suppression."""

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
    """Build static OpenAI tool definitions (never mutated mid-run to preserve prompt prefix caching)."""
    tools: list[dict[str, Any]] = [
        {
            "type": "function",
            "function": {
                "name": "run_shell",
                "description": (
                    "Run a bash/python command in the container. Batch multi-URL/file reads into one Python script; "
                    "use `patch_file` for edits. Enforces `commit_mode`: `readonly` (/tmp/work/ only), "
                    "`safe_output_only` (/app/output/ only), `full_commit` (approved outputs & mutations)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {"command": {"type": "string"}},
                    "required": ["command"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "write_file",
                "description": (
                    "Write UTF-8 text to an absolute path (use `/tmp/work/` in readonly; `/app/output/` after Stage 5). "
                    "Prefer `patch_file` for edits to existing scripts."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "content": {"type": "string"},
                    },
                    "required": ["path", "content"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "patch_file",
                "description": "Surgically replace an exact non-empty substring inside an existing file. Prefer this over rewriting whole scripts with write_file when fixing parser/logic bugs.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "old_str": {"type": "string"},
                        "new_str": {"type": "string"},
                    },
                    "required": ["path", "old_str", "new_str"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "compile_policy_solver",
                "description": (
                    "Compile and execute a read-only `/tmp/work/policy_solver.py` via fresh-context `v-pro` "
                    "grounded in verbatim policy docs and extracted schemas; stages deliverables in `/tmp/work/staged_output/`."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "task_summary": {"type": "string", "description": "Brief target output and schema summary."},
                        "extracted_data_paths": {"type": "array", "items": {"type": "string"}, "description": "Full paths under /tmp/work/extracted/."},
                        "data_sample": {"type": "string", "description": "Compact schema and 2-3 sample rows."},
                        "target_script_path": {"type": "string", "description": "Optional, default /tmp/work/policy_solver.py."},
                    },
                    "required": ["task_summary"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "inspect_image",
                "description": (
                    "Inspect an image file OR a single page of a scanned PDF (auto-rendered via pdftoppm). "
                    "Optionally crop-zoom to box='x1,y1,x2,y2'. Set use_pro=true for hard handwriting, stamps, or arithmetic."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "question": {"type": "string"},
                        "box": {"type": "string", "description": "Optional crop box 'x1,y1,x2,y2'."},
                        "page": {"type": "integer", "description": "1-based page number for PDFs (default 1)."},
                        "use_pro": {"type": "boolean"},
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
                    "Run parallel OCR/visual extraction across multiple scanned PDFs or images using v-flash "
                    "with optional v-pro escalation for ambiguous handwriting, stamps, or tables. "
                    "Saves structured results to /tmp/work/ocr_index.json and returns a compact summary."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "paths": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Absolute container paths to PDFs or images.",
                        },
                        "question": {
                            "type": "string",
                            "description": "Extraction prompt applied to each document/page.",
                        },
                        "pages": {
                            "type": "string",
                            "description": "Optional page range for PDFs, e.g. '1-3' (default '1-5').",
                        },
                        "escalate_pro": {
                            "type": "boolean",
                            "description": "Escalate low-confidence/handwriting/stamp pages to v-pro.",
                        },
                    },
                    "required": ["paths", "question"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "load_bookmark",
                "description": "Read verbatim lines (capped <= 7K chars) from a truncated observation bookmark in /tmp/work/bookmarks/.",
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
                    "Submit staged deliverables and planned mutations to the Stage 5 Pre-Commit Gate. "
                    "On APPROVE, unlocks `commit_mode` for `/app/output/` writes and approved mutations."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "outputs": {
                            "type": "array",
                            "description": "Planned deliverable files under /app/output/ with summary of schema/values.",
                            "items": {"type": "object"},
                        },
                        "external_mutations": {
                            "type": "array",
                            "description": "Planned HTTP POST/PUT/DELETE or email sends. Must be [] for read-only tasks.",
                            "items": {"type": "object"},
                        },
                        "processed_item_ids": {
                            "type": "array",
                            "description": "For GUI tasks: list of item_ids committed via gui_act_commit.",
                            "items": {"type": "string"},
                        },
                        "verification_summary": {"type": "string"},
                        "solver_path": {"type": "string", "description": "Optional path to solver script (default /tmp/work/policy_solver.py)."},
                    },
                    "required": ["outputs", "external_mutations", "verification_summary"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "finish_task",
                "description": "Finish execution and run Stage 6 deterministic Post-Audit.",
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
                            "Apply structured delta updates to /tmp/work/state.json. "
                            "Track confirmed_rules, ruled_out hypotheses, extracted_files paths, and GUI items_status."
                        ),
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "confirmed_rules": {"type": "array", "items": {"type": "string"}},
                                "ruled_out": {"type": "array", "items": {"type": "string"}},
                                "extracted_files": {"type": "object"},
                                "items_status": {"type": "object"},
                            },
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "gui_observe",
                        "description": "Capture current annotated screenshot (ruler grid + SoM ui_boxes), pixel diff, and screen_hash.",
                        "parameters": {"type": "object", "properties": {}},
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "gui_crop_zoom",
                        "description": "Crop the latest GUI screenshot at 1:1 resolution (box='x1,y1,x2,y2') and inspect with vision.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "box": {"type": "string"},
                                "question": {"type": "string"},
                                "use_pro": {"type": "boolean"},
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
                            "Execute reversible GUI navigation/filtering/scrolling/typing ops. "
                            "Scroll uses dy > 0 for DOWN and dy < 0 for UP. Prefer box_id for exact SoM clicks."
                        ),
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "ops": {"type": "array", "items": {"type": "object"}},
                                "intent_text": {"type": "string"},
                                "target_description": {"type": "string"},
                            },
                            "required": ["ops"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "gui_act_commit",
                        "description": (
                            "Execute an IRREVERSIBLE GUI commit click (approve/reject/submit/save/delete). "
                            "Prefer box_id from ui_boxes. Intercepted inline by Stage 5 Pre-Commit Gate before clicking."
                        ),
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "item_id": {"type": "string"},
                                "target_description": {"type": "string"},
                                "box_id": {"type": "integer", "description": "Optional SoM ui_boxes id for exact center click."},
                                "scope_attributes": {"type": "object"},
                                "evidence_summary": {"type": "string"},
                                "reason_code": {"type": "string"},
                                "crop_box": {"type": "string"},
                                "extra_ops_after_click": {"type": "array", "items": {"type": "object"}},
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
