"""Stage 1: Zero-LLM container prober (<2s) and modular skill selector (<=2 cards)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from harbor.environments.base import BaseEnvironment

from ..control_plane.container_io import upload_text
from .container_scripts import (
    EXTRACT_HELPERS_SCRIPT,
    GUI_DRIVER_SCRIPT,
    POST_AUDIT_SCRIPT,
    PROBE_SCRIPT,
)

_SKILLS_DIR = Path(__file__).resolve().parent.parent / "skills"


@dataclass
class EnvManifest:
    topology: str = "CLI_DATA"
    gui_http: bool = False
    gui_x11: bool = False
    has_session_cookie: bool = False
    hosts: list[str] = field(default_factory=list)
    input_files: list[dict[str, Any]] = field(default_factory=list)
    input_hash_count: int = 0
    existing_outputs: list[str] = field(default_factory=list)
    policy_docs: list[dict[str, Any]] = field(default_factory=list)
    xlsx_docs: list[dict[str, Any]] = field(default_factory=list)
    capabilities: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def is_gui(self) -> bool:
        return self.topology in ("GUI_HTTP", "GUI_X11")


def select_skills(manifest: EnvManifest, instruction: str, max_skills: int = 2) -> list[tuple[str, str]]:
    """Select at most `max_skills` concise skill cards matching topology, files, and instruction."""
    low_instr = instruction.lower()
    exts = {str(f.get("ext", "")).lower() for f in manifest.input_files}
    paths = " ".join(str(f.get("path", "")).lower() for f in manifest.input_files)

    scored: list[tuple[int, str]] = []
    if manifest.is_gui:
        scored.append((100, "gui_desktop.md"))
    if manifest.topology == "BIZ_HTTP" or any(h in manifest.hosts for h in ("shop.local", "mail.local", "erp.local")):
        scored.append((90, "biz_http.md"))
    if ".xlsx" in exts or "xlsx" in low_instr or "excel" in low_instr or "bảng tính" in low_instr:
        scored.append((80, "excel_calc.md"))
    if (
        "du_lieu_cu" in paths
        or any(k in low_instr for k in ("tcvn3", "vni-windows", "viscii", "cp1258", "bảng mã"))
    ):
        scored.append((85, "vn_encoding.md"))
    if (
        any(e in exts for e in (".png", ".jpg", ".jpeg"))
        or any(k in low_instr for k in ("hóa đơn", "hoa_don", "ảnh", "chứng từ", "con dấu", "chữ ký"))
    ):
        scored.append((70, "invoice_ocr.md"))

    scored.sort(key=lambda item: (-item[0], item[1]))
    chosen: list[tuple[str, str]] = []
    seen: set[str] = set()
    for _, fname in scored:
        if fname in seen:
            continue
        p = _SKILLS_DIR / fname
        if p.is_file():
            chosen.append((fname, p.read_text(encoding="utf-8").strip()))
            seen.add(fname)
        if len(chosen) >= max_skills:
            break
    return chosen


async def upload_container_helpers(env: BaseEnvironment) -> None:
    """Install all container helper scripts into /tmp/work/ via upload_file."""
    await env.exec(
        "mkdir -p /tmp/work/extracted /tmp/work/bookmarks /tmp/work/gui /tmp/work/recalc /tmp/work/solvers",
        timeout_sec=15,
    )
    await upload_text(env, "/tmp/work/probe.py", PROBE_SCRIPT, executable=True)
    await upload_text(env, "/tmp/work/extract_helpers.py", EXTRACT_HELPERS_SCRIPT, executable=True)
    await upload_text(env, "/tmp/work/gui_driver.py", GUI_DRIVER_SCRIPT, executable=True)
    await upload_text(env, "/tmp/work/post_audit.py", POST_AUDIT_SCRIPT, executable=True)


async def run_prober(env: BaseEnvironment, instruction: str) -> tuple[EnvManifest, list[tuple[str, str]]]:
    """Upload helpers, execute zero-LLM Stage 1 prober, and select <=2 matching skills."""
    await upload_container_helpers(env)
    res = await env.exec("python3 /tmp/work/probe.py", timeout_sec=20)
    raw: dict[str, Any] = {}
    if res.stdout:
        for line in reversed(res.stdout.strip().splitlines()):
            line = line.strip()
            if line.startswith("{") and line.endswith("}"):
                try:
                    raw = json.loads(line)
                    break
                except json.JSONDecodeError:
                    continue
    manifest = EnvManifest(
        topology=str(raw.get("topology", "CLI_DATA")),
        gui_http=bool(raw.get("gui_http", False)),
        gui_x11=bool(raw.get("gui_x11", False)),
        has_session_cookie=bool(raw.get("has_session_cookie", False)),
        hosts=list(raw.get("hosts", [])),
        input_files=list(raw.get("input_files", [])),
        input_hash_count=int(raw.get("input_hash_count", 0)),
        existing_outputs=list(raw.get("existing_outputs", [])),
        policy_docs=list(raw.get("policy_docs", [])),
        xlsx_docs=list(raw.get("xlsx_docs", [])),
        capabilities=dict(raw.get("capabilities", {})),
        raw=raw,
    )
    skills = select_skills(manifest, instruction, max_skills=2)
    return manifest, skills
