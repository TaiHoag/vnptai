"""Stage 1: Zero-LLM single-bundle container prober with Stage 2 live readiness checks."""

from __future__ import annotations

import base64
import gzip
import json
from dataclasses import dataclass, field
from typing import Any

from harbor.environments.base import BaseEnvironment

from ..container_pkg import load_bundle
from ..control_plane.container_io import exec_safe, upload_text
from ._json_utils import extract_last_json_object

_NO_OUTPUT_REQUIRED_PATTERNS = (
    "không cần ghi file",
    "không cần tạo file",
    "không cần ghi tệp",
    "không cần ghi gì ở đó",
    "no output file required",
)


@dataclass
class EnvManifest:
    """Structured Stage 1 environment discovery & Stage 2 live readiness manifest."""

    topology: str = "CLI_DATA"
    gui_http: bool = False
    gui_x11: bool = False
    has_session_cookie: bool = False
    hosts: list[str] = field(default_factory=list)
    host_ips: dict[str, Any] = field(default_factory=dict)
    instruction_urls: list[str] = field(default_factory=list)
    readiness: dict[str, Any] = field(default_factory=dict)
    input_dirs: list[str] = field(default_factory=list)
    input_files: list[dict[str, Any]] = field(default_factory=list)
    input_hash_count: int = 0
    scanned_pdfs: list[str] = field(default_factory=list)
    pdf_extract_capped: bool = False
    pdf_extract_skipped: int = 0
    requires_output_files: bool = True
    existing_outputs: list[str] = field(default_factory=list)
    policy_docs: list[dict[str, Any]] = field(default_factory=list)
    xlsx_docs: list[dict[str, Any]] = field(default_factory=list)
    portal_map: list[dict[str, Any]] = field(default_factory=list)
    spa_api_catalog: dict[str, Any] = field(default_factory=dict)
    nav_pages: list[dict[str, Any]] = field(default_factory=list)
    mail_inbox: dict[str, Any] = field(default_factory=dict)
    site_digest: dict[str, Any] = field(default_factory=dict)
    capabilities: dict[str, Any] = field(default_factory=dict)
    probe_error: str | None = None
    probe_elapsed_sec: float = 0.0
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def is_gui(self) -> bool:
        return self.topology in ("GUI_HTTP", "GUI_X11")

    @property
    def readiness_ok(self) -> bool:
        return bool(self.readiness.get("ok", False)) if self.readiness else (self.probe_error is None)


def instruction_requires_output_files(instruction: str) -> bool:
    low = (instruction or "").lower()
    return not any(p in low for p in _NO_OUTPUT_REQUIRED_PATTERNS)


def _build_bootstrap_script(instruction: str) -> str:
    """Pack all container_pkg/*.py modules into a single gzip-compressed bootstrapper."""
    bundle = load_bundle()
    raw = json.dumps(bundle, ensure_ascii=False).encode("utf-8")
    b64 = base64.b64encode(gzip.compress(raw, compresslevel=6)).decode("ascii")
    instr_b64 = base64.b64encode((instruction or "").encode("utf-8")).decode("ascii")
    return (
        "import base64, gzip, json, os, pathlib\n"
        "work = pathlib.Path('/tmp/work')\n"
        "for sub in ('extracted', 'bookmarks', 'gui', 'recalc', 'solvers', 'ocr_pages', 'staged_output'):\n"
        "    (work / sub).mkdir(parents=True, exist_ok=True)\n"
        f"(work / 'instruction.txt').write_bytes(base64.b64decode('{instr_b64}'))\n"
        f"data = json.loads(gzip.decompress(base64.b64decode('{b64}')).decode('utf-8'))\n"
        "for name, src in data.items():\n"
        "    p = work / name\n"
        "    p.write_text(src, encoding='utf-8')\n"
        "    os.chmod(p, 0o755)\n"
    )


async def run_prober(
    env: BaseEnvironment,
    instruction: str,
    *,
    timeout_sec: int = 55,
) -> EnvManifest:
    """Upload container_pkg bundle (1 upload + 1 exec) and run Stage 1/2 prober loudly."""
    bootstrap = _build_bootstrap_script(instruction)
    try:
        await exec_safe(env, "mkdir -p /tmp/work", timeout_sec=10)
    except Exception:
        pass
    await upload_text(env, "/tmp/work/_bootstrap.py", bootstrap)

    probe_error: str | None = None
    raw: dict[str, Any] = {}
    try:
        res = await exec_safe(
            env, "python3 /tmp/work/_bootstrap.py && python3 /tmp/work/probe.py",
            timeout_sec=timeout_sec,
        )
    except Exception as exc:
        probe_error = f"PROBE_EXEC_EXCEPTION: {type(exc).__name__}: {exc}"
        return EnvManifest(
            requires_output_files=instruction_requires_output_files(instruction),
            readiness={"ok": False, "error": probe_error},
            probe_error=probe_error,
        )

    if res.return_code != 0:
        err_tail = ((res.stderr or "") or (res.stdout or ""))[-400:].strip()
        probe_error = f"PROBE_NONZERO_EXIT: rc={res.return_code} detail={err_tail}"

    if res.stdout:
        raw = extract_last_json_object(res.stdout) or {}

    if not raw and probe_error is None:
        probe_error = f"PROBE_INVALID_JSON: rc={res.return_code} stdout_tail={(res.stdout or '')[-300:]!r}"

    readiness = dict(raw.get("readiness") or {})
    if probe_error and not readiness:
        readiness = {"ok": False, "error": probe_error}

    return EnvManifest(
        topology=str(raw.get("topology", "CLI_DATA")),
        gui_http=bool(raw.get("gui_http", False)),
        gui_x11=bool(raw.get("gui_x11", False)),
        has_session_cookie=bool(raw.get("has_session_cookie", False)),
        hosts=list(raw.get("hosts", [])),
        host_ips=dict(raw.get("host_ips") or {}),
        instruction_urls=list(raw.get("instruction_urls", [])),
        readiness=readiness,
        input_dirs=list(raw.get("input_dirs", [])),
        input_files=list(raw.get("input_files", [])),
        input_hash_count=int(raw.get("input_hash_count", 0)),
        scanned_pdfs=list(raw.get("scanned_pdfs", [])),
        pdf_extract_capped=bool(raw.get("pdf_extract_capped", False)),
        pdf_extract_skipped=int(raw.get("pdf_extract_skipped", 0)),
        requires_output_files=instruction_requires_output_files(instruction),
        existing_outputs=list(raw.get("existing_outputs", [])),
        policy_docs=list(raw.get("policy_docs", [])),
        xlsx_docs=list(raw.get("xlsx_docs", [])),
        portal_map=list(raw.get("portal_map", []) or []),
        spa_api_catalog=dict(raw.get("spa_api_catalog", {}) or {}),
        nav_pages=list(raw.get("nav_pages", []) or []),
        mail_inbox=dict(raw.get("mail_inbox", {}) or {}),
        site_digest=dict(raw.get("site_digest", {}) or {}),
        capabilities=dict(raw.get("capabilities", {})),
        probe_error=probe_error,
        probe_elapsed_sec=float(raw.get("probe_elapsed_sec", 0.0) or 0.0),
        raw=raw,
    )
