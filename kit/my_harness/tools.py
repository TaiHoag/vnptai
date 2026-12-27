"""Complete container tool suite v4.0: shell, files, single/batch vision, and unified GUI driver."""

from __future__ import annotations

import json
import shlex
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from harbor.environments.base import BaseEnvironment

MAX_SHELL_OUTPUT_CHARS = 6500
MAX_READ_FILE_CHARS = 9000
MAX_CUMULATIVE_VISION_IMAGES = 48


TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "run_shell",
            "description": (
                "Run a bash command inside the task container at `/app`. Use for exploring `/app`, "
                "querying local HTTP services (`shop.local`, `mail.local`), extracting PDF/Excel/DOCX/XML/GZ, "
                "running Python scripts, and verifying outputs. Long output is truncated."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Bash command to execute."},
                    "timeout_sec": {"type": "integer", "description": "Timeout in seconds (default 60, max 180)."},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read lines from a UTF-8 text file inside the container with line numbers.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute or /app-relative file path."},
                    "start_line": {"type": "integer", "description": "1-based start line (default 1)."},
                    "end_line": {"type": "integer", "description": "1-based end line inclusive (default 200)."},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": (
                "Write UTF-8 text content to a file inside the container (creates parent dirs). "
                "Prefer this over heredocs for Python scripts, JSON, and CSV outputs."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Destination file path in the container."},
                    "content": {"type": "string", "description": "Full UTF-8 text content to write."},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_image",
            "description": (
                "Load ONE image file (PNG/JPEG/GIF/WEBP/BMP — NOT PDF!) from the container, "
                "resize/optionally crop it, and attach it so you can visually read text, tables, "
                "handwritten invoices, stamps, or signatures directly."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Path to image file in the container."},
                    "question": {"type": "string", "description": "What specific details to read."},
                    "max_dim": {
                        "type": "integer",
                        "description": "Max width/height in pixels (default 1280; use 1800 for dense/handwritten text).",
                    },
                    "crop_box": {
                        "type": "array",
                        "items": {"type": "number"},
                        "description": "Optional normalized [x1, y1, x2, y2] in 0.0..1.0 to zoom into a region.",
                    },
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_images_batch",
            "description": (
                "Load up to 4 image files in ONE turn (resized to save tokens) to quickly read "
                "multiple invoices/documents/notices at once without wasting steps."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "paths": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "List of 1 to 4 image file paths in the container.",
                    },
                    "question": {"type": "string", "description": "What to extract from these images."},
                    "max_dim": {
                        "type": "integer",
                        "description": "Max dimension per image in pixels (default 1024, max 1400).",
                    },
                },
                "required": ["paths"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "gui_screenshot",
            "description": (
                "Capture a screenshot of the virtual desktop GUI. Automatically works for BOTH "
                "`http://gui.local:8000` (1280x720, token `/app/.gui_token`) AND local X11 (`DISPLAY=:99`, 1280x800). "
                "Draws a 100px labeled coordinate grid by default so you can click with pixel accuracy."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "grid": {
                        "type": "boolean",
                        "description": "Overlay a 100px coordinate grid with labels (default true).",
                    },
                    "crop_box": {
                        "type": "array",
                        "items": {"type": "number"},
                        "description": "Optional normalized [x1, y1, x2, y2] in 0.0..1.0 to zoom into a region (e.g., stamp/signature).",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "gui_action",
            "description": (
                "Perform ONE or a SEQUENCE (`actions` list) of GUI actions on the virtual desktop "
                "(`http://gui.local:8000` OR `DISPLAY=:99`) and automatically return ONE fresh screenshot "
                "at the end! Use `actions` list to chain click+type+enter in ONE turn and save steps! "
                "Single-action mode: pass `action` (`click`, `double_click`, `triple_click`, `drag`, `type`, `key`, `scroll`, `wait`)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["click", "double_click", "triple_click", "drag", "type", "key", "scroll", "wait"],
                        "description": "Single action type (omit if using `actions` batch list).",
                    },
                    "actions": {
                        "type": "array",
                        "items": {"type": "object"},
                        "description": "Optional list of up to 6 actions to execute sequentially before taking 1 screenshot, e.g. [{'action':'click','x':400,'y':200}, {'action':'key','keys':['ctrl','a']}, {'action':'type','text':'123'}, {'action':'key','keys':['enter']}].",
                    },
                    "x": {"type": "integer", "description": "X coordinate in pixels (for click/double_click/drag/scroll)."},
                    "y": {"type": "integer", "description": "Y coordinate in pixels (for click/double_click/drag/scroll)."},
                    "button": {
                        "type": "string",
                        "enum": ["left", "middle", "right"],
                        "description": "Mouse button (default 'left').",
                    },
                    "to_x": {"type": "integer", "description": "Destination X coordinate (for drag)."},
                    "to_y": {"type": "integer", "description": "Destination Y coordinate (for drag)."},
                    "text": {"type": "string", "description": "Text to type (for `type`)."},
                    "keys": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Key combo for `key`, e.g. ['ctrl', 'a'] or ['enter'] or ['pagedown'].",
                    },
                    "dy": {
                        "type": "integer",
                        "description": "Scroll notches in [-10, 10] non-zero (for `scroll`; positive=down, negative=up).",
                    },
                    "seconds": {
                        "type": "number",
                        "description": "Seconds to wait in (0, 10] (for `wait`, default 1.0).",
                    },
                    "take_screenshot": {
                        "type": "boolean",
                        "description": "Capture and attach post-action screenshot with grid (default true).",
                    },
                    "grid": {
                        "type": "boolean",
                        "description": "Overlay 100px grid on returned screenshot (default true).",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "extract_pdfs",
            "description": (
                "Fast-extract text from ALL PDF files in a directory (or a single PDF file) in ONE call! "
                "Saves full extracted text to `/tmp/extracted_pdfs.json` and returns a concise index "
                "(filename, page count, preview). Essential for tasks with 3–30 PDFs!"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Directory containing PDFs (e.g. '/app/files') or a single PDF path.",
                    },
                    "max_preview_chars": {
                        "type": "integer",
                        "description": "Preview chars per PDF in tool output (default 600; use 3000 for <=2 policy PDFs).",
                    },
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "finish_task",
            "description": (
                "Call this ONLY when all required outputs are written, verified against all rules/policies, "
                "and any required API/email/GUI actions are completed."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "summary": {
                        "type": "string",
                        "description": "Concise summary of outputs created and verification performed.",
                    }
                },
                "required": ["summary"],
            },
        },
    },
]


@dataclass
class ToolResult:
    text: str
    images: list[tuple[str, str]] = field(default_factory=list)  # [(data_url, meta), ...]
    finished: bool = False
    finish_summary: str = ""
    had_error: bool = False


def truncate_text(text: str, limit: int = MAX_SHELL_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    head = int(limit * 0.65)
    tail = limit - head
    omitted = len(text) - head - tail
    return (
        f"{text[:head]}\n\n... [TRUNCATED {omitted} chars — redirect to a file or filter with Python/head/tail] ...\n\n"
        f"{text[-tail:]}"
    )


_IMAGE_LOAD_HELPER = r"""
import base64, io, json, pathlib

def load_image_b64(path_str, max_dim=1280, crop_box=None, draw_grid=False):
    p = pathlib.Path(path_str)
    if not p.is_file():
        raise FileNotFoundError(f"Image not found: {p}")
    head = p.read_bytes()[:16]
    if head.startswith(b"%PDF"):
        raise ValueError(f"{p} is a PDF, NOT an image. Use pdftotext/pypdf/pdfplumber, or `pdftoppm -png -r 150 {p} /tmp/page` first.")
    is_png = head.startswith(b"\x89PNG\r\n\x1a\n")
    is_jpg = head.startswith(b"\xff\xd8\xff")
    is_gif = head.startswith((b"GIF87a", b"GIF89a"))
    is_webp = head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    is_bmp = head.startswith(b"BM")
    if not (is_png or is_jpg or is_gif or is_webp or is_bmp):
        raise ValueError(f"{p} is not a supported image format (PNG/JPEG/GIF/WEBP/BMP).")
    try:
        from PIL import Image, ImageDraw
        im = Image.open(p)
        orig_w, orig_h = im.size
        if im.mode not in ("RGB", "L"):
            im = im.convert("RGB")
        if draw_grid and crop_box is None:
            if im.mode != "RGB":
                im = im.convert("RGB")
            draw = ImageDraw.Draw(im)
            for x in range(100, orig_w, 100):
                draw.line([(x, 0), (x, orig_h)], fill=(220, 40, 40), width=1)
                draw.rectangle([(x + 2, 2), (x + 30, 14)], fill=(255, 255, 255))
                draw.text((x + 3, 2), str(x), fill=(200, 0, 0))
            for y in range(100, orig_h, 100):
                draw.line([(0, y), (orig_w, y)], fill=(220, 40, 40), width=1)
                draw.rectangle([(2, y + 2), (30, y + 14)], fill=(255, 255, 255))
                draw.text((3, y + 2), str(y), fill=(200, 0, 0))
        if crop_box is not None:
            x1, y1, x2, y2 = [max(0.0, min(1.0, float(v))) for v in crop_box]
            im = im.crop((int(x1 * orig_w), int(y1 * orig_h), int(x2 * orig_w), int(y2 * orig_h)))
        w, h = im.size
        scale = min(1.0, max_dim / max(w, h))
        if scale < 1.0:
            im = im.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="PNG", optimize=True)
        raw = buf.getvalue()
        mime = "image/png"
        out_w, out_h = im.size
    except ImportError:
        raw = p.read_bytes()
        mime = "image/jpeg" if is_jpg else ("image/webp" if is_webp else ("image/gif" if is_gif else "image/png"))
        orig_w = orig_h = out_w = out_h = 0
    return {
        "mime": mime,
        "orig": [orig_w, orig_h],
        "out": [out_w, out_h],
        "bytes": len(raw),
        "b64": base64.b64encode(raw).decode("ascii"),
    }
"""


class ToolExecutor:
    """Executes tool calls inside the Harbor container environment."""

    def __init__(self, environment: BaseEnvironment) -> None:
        self.env = environment
        self.vision_images_loaded = 0

    async def execute(self, name: str, raw_args: str | dict[str, Any]) -> ToolResult:
        if isinstance(raw_args, str):
            try:
                args = json.loads(raw_args) if raw_args.strip() else {}
            except json.JSONDecodeError as exc:
                return ToolResult(text=f"Error: invalid JSON arguments: {exc}", had_error=True)
        elif isinstance(raw_args, dict):
            args = raw_args
        else:
            return ToolResult(text="Error: arguments must be a JSON object.", had_error=True)

        if name == "run_shell":
            return await self._run_shell(args)
        if name == "read_file":
            return await self._read_file(args)
        if name == "write_file":
            return await self._write_file(args)
        if name == "inspect_image":
            return await self._inspect_image(args)
        if name == "inspect_images_batch":
            return await self._inspect_images_batch(args)
        if name == "gui_screenshot":
            return await self._gui_screenshot(args)
        if name == "gui_action":
            return await self._gui_action(args)
        if name == "extract_pdfs":
            return await self._extract_pdfs(args)
        if name == "finish_task":
            return ToolResult(
                text="Task marked finished.",
                finished=True,
                finish_summary=str(args.get("summary", "")),
            )
        return ToolResult(text=f"Error: unknown tool '{name}'.", had_error=True)

    async def _run_shell(self, args: dict[str, Any]) -> ToolResult:
        command = str(args.get("command", "")).strip()
        if not command:
            return ToolResult(text="Error: 'command' is required.", had_error=True)
        timeout_sec = max(5, min(180, int(args.get("timeout_sec") or 60)))

        try:
            res = await self.env.exec(command, cwd="/app", timeout_sec=timeout_sec)
        except Exception as exc:
            return ToolResult(text=f"Error executing command: {type(exc).__name__}: {exc}", had_error=True)

        parts: list[str] = [f"exit_code={res.return_code}"]
        if res.stdout:
            parts.append(f"STDOUT:\n{res.stdout}")
        if res.stderr:
            parts.append(f"STDERR:\n{res.stderr}")
        if not res.stdout and not res.stderr:
            parts.append("(no output)")

        return ToolResult(
            text=truncate_text("\n".join(parts), MAX_SHELL_OUTPUT_CHARS),
            had_error=(res.return_code != 0),
        )

    async def _read_file(self, args: dict[str, Any]) -> ToolResult:
        path = str(args.get("path", "")).strip()
        if not path:
            return ToolResult(text="Error: 'path' is required.", had_error=True)
        start = max(1, int(args.get("start_line") or 1))
        end = max(start, int(args.get("end_line") or (start + 199)))

        py = (
            "import pathlib; "
            f"p = pathlib.Path({path!r}); "
            "assert p.is_file(), f'File not found: {p}'; "
            "lines = p.read_text(encoding='utf-8', errors='replace').splitlines(); "
            f"s, e = {start}, min(len(lines), {end}); "
            "print(f'FILE: {p} (total_lines={len(lines)}, showing={s}..{e})'); "
            "print('\\n'.join(f'{i}: {lines[i-1]}' for i in range(s, e+1)))"
        )
        res = await self.env.exec(f"python3 -c {shlex.quote(py)}", cwd="/app", timeout_sec=30)
        if res.return_code != 0:
            err = (res.stderr or res.stdout or "failed to read file").strip()
            return ToolResult(text=f"Error reading {path}: {err}", had_error=True)
        return ToolResult(text=truncate_text(res.stdout or "", MAX_READ_FILE_CHARS))

    async def _write_file(self, args: dict[str, Any]) -> ToolResult:
        path = str(args.get("path", "")).strip()
        if not path:
            return ToolResult(text="Error: 'path' is required.", had_error=True)
        content = args.get("content")
        if content is None:
            return ToolResult(text="Error: 'content' is required.", had_error=True)
        content_str = str(content)

        parent = str(Path(path).parent).replace("\\", "/")
        if parent and parent != ".":
            await self.env.exec(f"mkdir -p {shlex.quote(parent)}", cwd="/app", timeout_sec=15)

        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False, newline="\n") as tf:
                tf.write(content_str)
                tmp_path = Path(tf.name)
            await self.env.upload_file(tmp_path, path)
            return ToolResult(text=f"Wrote {len(content_str.encode('utf-8'))} bytes to {path}")
        except Exception as exc:
            return ToolResult(text=f"Error writing {path}: {type(exc).__name__}: {exc}", had_error=True)
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    async def _inspect_image(self, args: dict[str, Any]) -> ToolResult:
        path = str(args.get("path", "")).strip()
        if not path:
            return ToolResult(text="Error: 'path' is required.", had_error=True)
        if self.vision_images_loaded >= MAX_CUMULATIVE_VISION_IMAGES:
            return ToolResult(
                text=f"Error: reached vision image cap ({MAX_CUMULATIVE_VISION_IMAGES} images). Summarize and finish with data already read.",
                had_error=True,
            )
        question = str(args.get("question") or "Read all visible text, tables, dates, numbers, stamps, and signatures accurately.").strip()
        max_dim = max(512, min(2048, int(args.get("max_dim") or 1280)))
        crop_box = args.get("crop_box")
        crop_repr = repr(crop_box) if isinstance(crop_box, list) and len(crop_box) == 4 else "None"

        py = _IMAGE_LOAD_HELPER + f"\nprint(json.dumps(load_image_b64({path!r}, {max_dim}, {crop_repr}, False)))\n"
        res = await self.env.exec(f"python3 -c {shlex.quote(py)}", cwd="/app", timeout_sec=30)
        if res.return_code != 0:
            err = (res.stderr or res.stdout or "failed to inspect image").strip()
            return ToolResult(text=f"Error inspecting image {path}: {err}", had_error=True)

        try:
            payload = json.loads((res.stdout or "").strip())
            self.vision_images_loaded += 1
            data_url = f"data:{payload['mime']};base64,{payload['b64']}"
            meta = (
                f"Image loaded: {path} (orig={payload['orig'][0]}x{payload['orig'][1]}, "
                f"sent={payload['out'][0]}x{payload['out'][1]}, bytes={payload['bytes']}). "
                f"Focus: {question}"
            )
            return ToolResult(text=meta, images=[(data_url, meta)])
        except Exception as exc:
            return ToolResult(text=f"Error decoding image payload: {exc}", had_error=True)

    async def _inspect_images_batch(self, args: dict[str, Any]) -> ToolResult:
        paths = args.get("paths")
        if not isinstance(paths, list) or not paths:
            return ToolResult(text="Error: 'paths' must be a non-empty list of 1..4 image paths.", had_error=True)
        paths = [str(p).strip() for p in paths[:4] if str(p).strip()]
        remaining = MAX_CUMULATIVE_VISION_IMAGES - self.vision_images_loaded
        if remaining <= 0:
            return ToolResult(
                text=f"Error: reached vision image cap ({MAX_CUMULATIVE_VISION_IMAGES} images).",
                had_error=True,
            )
        paths = paths[:remaining]
        question = str(args.get("question") or "Extract all key fields, numbers, dates, and labels from each image.").strip()
        max_dim = max(512, min(1400, int(args.get("max_dim") or 1024)))

        py = (
            _IMAGE_LOAD_HELPER
            + f"""
out = []
for p in {paths!r}:
    try:
        out.append({{"path": p, "ok": True, "data": load_image_b64(p, {max_dim}, None, False)}})
    except Exception as e:
        out.append({{"path": p, "ok": False, "error": str(e)}})
print(json.dumps(out))
"""
        )
        res = await self.env.exec(f"python3 -c {shlex.quote(py)}", cwd="/app", timeout_sec=45)
        if res.return_code != 0:
            err = (res.stderr or res.stdout or "batch image load failed").strip()
            return ToolResult(text=f"Error in inspect_images_batch: {err}", had_error=True)

        try:
            items = json.loads((res.stdout or "").strip())
            images: list[tuple[str, str]] = []
            lines: list[str] = []
            had_err = False
            for item in items:
                if item.get("ok"):
                    d = item["data"]
                    self.vision_images_loaded += 1
                    data_url = f"data:{d['mime']};base64,{d['b64']}"
                    meta = f"Batch image: {item['path']} ({d['orig'][0]}x{d['orig'][1]} -> {d['out'][0]}x{d['out'][1]}). Focus: {question}"
                    images.append((data_url, meta))
                    lines.append(f"OK: {item['path']} ({d['out'][0]}x{d['out'][1]})")
                else:
                    had_err = True
                    lines.append(f"ERR: {item['path']}: {item.get('error')}")
            return ToolResult(text="\n".join(lines), images=images, had_error=had_err and not images)
        except Exception as exc:
            return ToolResult(text=f"Error decoding batch image payload: {exc}", had_error=True)

    async def _gui_screenshot(self, args: dict[str, Any]) -> ToolResult:
        grid = bool(args.get("grid", True))
        crop_box = args.get("crop_box")
        crop_repr = repr(crop_box) if isinstance(crop_box, list) and len(crop_box) == 4 else "None"

        py = (
            _IMAGE_LOAD_HELPER
            + f"""
import os, subprocess, urllib.request
tok_p = pathlib.Path("/app/.gui_token")
shot_p = pathlib.Path("/tmp/_gui_shot.png")
mode = ""
if tok_p.is_file():
    mode = "gui_http"
    tok = tok_p.read_text(encoding="utf-8").strip()
    req = urllib.request.Request("http://gui.local:8000/v1/screenshot", headers={{"Authorization": f"Bearer {{tok}}"}})
    with urllib.request.urlopen(req, timeout=20) as r:
        shot_p.write_bytes(r.read())
else:
    mode = "x11_display99"
    env = {{**os.environ, "DISPLAY": ":99"}}
    r = subprocess.run(["import", "-window", "root", str(shot_p)], env=env, capture_output=True, text=True, timeout=20)
    if r.returncode != 0:
        r2 = subprocess.run(["scrot", "--overwrite", str(shot_p)], env=env, capture_output=True, text=True, timeout=20)
        if r2.returncode != 0:
            raise RuntimeError(f"Screenshot failed: import={{r.stderr}} scrot={{r2.stderr}}")
data = load_image_b64(str(shot_p), 1280, {crop_repr}, {grid!r})
data["mode"] = mode
print(json.dumps(data))
"""
        )
        res = await self.env.exec(f"python3 -c {shlex.quote(py)}", cwd="/app", timeout_sec=35)
        if res.return_code != 0:
            err = (res.stderr or res.stdout or "gui_screenshot failed").strip()
            return ToolResult(text=f"Error capturing GUI screenshot: {err}", had_error=True)

        try:
            payload = json.loads((res.stdout or "").strip())
            data_url = f"data:{payload['mime']};base64,{payload['b64']}"
            meta = (
                f"GUI screenshot ({payload['mode']}, {payload['orig'][0]}x{payload['orig'][1]}, "
                f"grid={'on' if grid and crop_box is None else 'off'}). "
                "Use red 100px grid labels to pick exact (x, y) pixel coordinates."
            )
            return ToolResult(text=meta, images=[(data_url, meta)])
        except Exception as exc:
            return ToolResult(text=f"Error decoding GUI screenshot: {exc}", had_error=True)

    async def _gui_action(self, args: dict[str, Any]) -> ToolResult:
        take_shot = bool(args.get("take_screenshot", True))
        grid = bool(args.get("grid", True))

        raw_list = args.get("actions")
        if isinstance(raw_list, list) and raw_list:
            raw_actions = [a for a in raw_list[:6] if isinstance(a, dict)]
        else:
            raw_actions = [args]

        if not raw_actions:
            return ToolResult(text="Error: provide 'action' or non-empty 'actions' list.", had_error=True)

        payloads: list[dict[str, Any]] = []
        for item in raw_actions:
            action = str(item.get("action") or item.get("type") or "").strip().lower()
            if action == "triple_click":
                if item.get("x") is None or item.get("y") is None:
                    return ToolResult(text="Error: 'triple_click' requires integer 'x' and 'y'.", had_error=True)
                x, y = int(item["x"]), int(item["y"])
                payloads.append({"type": "double_click", "x": x, "y": y})
                payloads.append({"type": "click", "x": x, "y": y, "button": "left"})
                continue
            if action not in ("click", "double_click", "drag", "type", "key", "scroll", "wait"):
                return ToolResult(text=f"Error: invalid GUI action '{action}'.", had_error=True)
            p: dict[str, Any] = {"type": action}
            if action in ("click", "double_click", "drag"):
                if item.get("x") is None or item.get("y") is None:
                    return ToolResult(text=f"Error: '{action}' requires integer 'x' and 'y'.", had_error=True)
                p["x"] = int(item["x"])
                p["y"] = int(item["y"])
            elif action == "scroll":
                p["x"] = int(item["x"]) if item.get("x") is not None else 640
                p["y"] = int(item["y"]) if item.get("y") is not None else 360
                dy = int(item.get("dy") or 3)
                p["dy"] = max(-10, min(10, dy if dy != 0 else 3))
            if action in ("click", "drag") and item.get("button"):
                p["button"] = str(item["button"])
            if action == "drag":
                if item.get("to_x") is None or item.get("to_y") is None:
                    return ToolResult(text="Error: 'drag' requires 'to_x' and 'to_y'.", had_error=True)
                p["to_x"] = int(item["to_x"])
                p["to_y"] = int(item["to_y"])
            if action == "type":
                text = item.get("text")
                if not text:
                    return ToolResult(text="Error: 'type' requires non-empty 'text'.", had_error=True)
                p["text"] = str(text)
            if action == "key":
                keys = item.get("keys")
                if not isinstance(keys, list) or not keys:
                    return ToolResult(text="Error: 'key' requires non-empty list 'keys'.", had_error=True)
                p["keys"] = [str(k) for k in keys]
            if action == "wait":
                secs = float(item.get("seconds") or 1.0)
                p["seconds"] = max(0.1, min(10.0, secs))
            payloads.append(p)

        py = (
            _IMAGE_LOAD_HELPER
            + f"""
import os, subprocess, time, urllib.error, urllib.request
acts = {payloads!r}
tok_p = pathlib.Path("/app/.gui_token")
mode = "gui_http" if tok_p.is_file() else "x11_display99"
resp_infos = []

def do_http_act(act):
    tok = tok_p.read_text(encoding="utf-8").strip()
    body = json.dumps(act).encode("utf-8")
    for attempt in range(2):
        req = urllib.request.Request(
            "http://gui.local:8000/v1/action",
            data=body,
            headers={{"Authorization": f"Bearer {{tok}}", "Content-Type": "application/json"}},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read().decode("utf-8", "replace")[:200]
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", "replace")[:300]
            if e.code >= 500 and attempt == 0:
                time.sleep(1.0)
                continue
            raise RuntimeError(f"HTTP {{e.code}}: {{err_body}}")
        except Exception:
            if attempt == 0:
                time.sleep(1.0)
                continue
            raise

def do_x11_act(act):
    env = {{**os.environ, "DISPLAY": ":99"}}
    btns = {{"left": "1", "middle": "2", "right": "3"}}
    kmap = {{
        "enter": "Return", "return": "Return", "tab": "Tab", "esc": "Escape", "escape": "Escape",
        "backspace": "BackSpace", "delete": "Delete", "del": "Delete", "space": "space",
        "up": "Up", "down": "Down", "left": "Left", "right": "Right",
        "home": "Home", "end": "End", "pageup": "Prior", "pagedown": "Next",
        "ctrl": "ctrl", "alt": "alt", "shift": "shift", "super": "super",
    }}
    t = act["type"]
    if t == "click":
        subprocess.run(["xdotool", "mousemove", str(act["x"]), str(act["y"]), "sleep", "0.05", "click", btns.get(act.get("button", "left"), "1")], env=env, check=True, timeout=15)
    elif t == "double_click":
        subprocess.run(["xdotool", "mousemove", str(act["x"]), str(act["y"]), "sleep", "0.05", "click", "--repeat", "2", "--delay", "80", "1"], env=env, check=True, timeout=15)
    elif t == "drag":
        b = btns.get(act.get("button", "left"), "1")
        subprocess.run(["xdotool", "mousemove", str(act["x"]), str(act["y"]), "mousedown", b, "sleep", "0.05", "mousemove", str(act["to_x"]), str(act["to_y"]), "sleep", "0.05", "mouseup", b], env=env, check=True, timeout=15)
    elif t == "type":
        subprocess.run(["xdotool", "type", "--clearmodifiers", "--delay", "20", act["text"]], env=env, check=True, timeout=20)
    elif t == "key":
        combo = "+".join(kmap.get(k.lower(), k) for k in act["keys"])
        subprocess.run(["xdotool", "key", "--clearmodifiers", combo], env=env, check=True, timeout=15)
    elif t == "scroll":
        btn = "5" if act["dy"] > 0 else "4"
        subprocess.run(["xdotool", "mousemove", str(act["x"]), str(act["y"]), "click", "--repeat", str(abs(act["dy"])), "--delay", "40", btn], env=env, check=True, timeout=15)
    elif t == "wait":
        time.sleep(act["seconds"])
    time.sleep(0.25)
    return "ok"

for act in acts:
    resp_infos.append(do_http_act(act) if mode == "gui_http" else do_x11_act(act))

out = {{"mode": mode, "n": len(acts), "resp": "; ".join(resp_infos)[:300]}}
if {take_shot!r}:
    shot_p = pathlib.Path("/tmp/_gui_shot.png")
    for attempt in range(2):
        try:
            if mode == "gui_http":
                tok = tok_p.read_text(encoding="utf-8").strip()
                req = urllib.request.Request("http://gui.local:8000/v1/screenshot", headers={{"Authorization": f"Bearer {{tok}}"}})
                with urllib.request.urlopen(req, timeout=20) as r:
                    shot_p.write_bytes(r.read())
            else:
                env = {{**os.environ, "DISPLAY": ":99"}}
                r = subprocess.run(["import", "-window", "root", str(shot_p)], env=env, capture_output=True, text=True, timeout=20)
                if r.returncode != 0:
                    subprocess.run(["scrot", "--overwrite", str(shot_p)], env=env, check=True, timeout=20)
            out["shot"] = load_image_b64(str(shot_p), 1280, None, {grid!r})
            break
        except Exception:
            if attempt == 0:
                time.sleep(1.0)
                continue
            raise
print(json.dumps(out))
"""
        )
        res = await self.env.exec(f"python3 -c {shlex.quote(py)}", cwd="/app", timeout_sec=60)
        if res.return_code != 0:
            err = (res.stderr or res.stdout or "gui_action failed").strip()
            return ToolResult(text=f"Error executing GUI action: {err}", had_error=True)

        try:
            data = json.loads((res.stdout or "").strip())
            text = f"GUI action ({data['n']} step(s), {data['mode']}) succeeded: {data.get('resp', 'ok')}"
            images: list[tuple[str, str]] = []
            if "shot" in data:
                s = data["shot"]
                data_url = f"data:{s['mime']};base64,{s['b64']}"
                meta = f"Post-action GUI screenshot ({s['orig'][0]}x{s['orig'][1]}, grid={'on' if grid else 'off'})."
                images.append((data_url, meta))
            return ToolResult(text=text, images=images)
        except Exception as exc:
            return ToolResult(text=f"Error decoding GUI action result: {exc}", had_error=True)

    async def _extract_pdfs(self, args: dict[str, Any]) -> ToolResult:
        path = str(args.get("path", "/app/files")).strip()
        preview = max(150, min(6000, int(args.get("max_preview_chars") or 600)))
        py = f"""
import json, pathlib, subprocess
root = pathlib.Path({path!r})
pdfs = [root] if root.is_file() else sorted(root.rglob("*.pdf"))
out = {{}}
lines = [f"Found {{len(pdfs)}} PDF(s) in {{root}} (full text saved to /tmp/extracted_pdfs.json):"]
for p in pdfs:
    txt = ""
    try:
        r = subprocess.run(["pdftotext", "-layout", str(p), "-"], capture_output=True, text=True, timeout=20)
        if r.returncode == 0 and r.stdout.strip():
            txt = r.stdout
    except Exception:
        pass
    if not txt:
        try:
            import pypdf
            reader = pypdf.PdfReader(str(p))
            txt = "\\n".join((pg.extract_text() or "") for pg in reader.pages)
        except Exception:
            pass
    out[str(p)] = txt
    clean = " ".join(txt.split())
    lines.append(f"- {{p}} ({{len(txt)}} chars): {{clean[:{preview}]}}")
pathlib.Path("/tmp/extracted_pdfs.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
print("\\n".join(lines))
"""
        res = await self.env.exec(f"python3 -c {shlex.quote(py)}", cwd="/app", timeout_sec=60)
        if res.return_code != 0:
            err = (res.stderr or res.stdout or "extract_pdfs failed").strip()
            return ToolResult(text=f"Error in extract_pdfs: {err}", had_error=True)
        return ToolResult(text=truncate_text(res.stdout or "", MAX_SHELL_OUTPUT_CHARS))
