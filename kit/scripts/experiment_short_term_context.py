#!/usr/bin/env python3
"""Calibrated Short-Term Context Window & KV-Cache Experiments for vnpt_harness v6.1.

Fixes all 8 methodological & simulator flaws identified during audit:
  1. Option A (<=12K inline) + Option B (16K policy-read exemption) + S1 batched observation masking (>=6K reclaimable).
  2. Real Vietnamese prose + JSON slices from actual Track 2 tasks in Exp 2 (zero "S"*6200 / "P"*19000 / "X"*20000 BPE cheats).
  3. Zero illegal user -> user role adjacency (verified by assert_no_adjacent_user_roles on every simulated turn!).
  4. Fair apples-to-apples Exp 3 & Exp 7: real build_v61_progressive_manifest, realistic Zone-2 state, ~1,000-tok checkpoint
     embedded at end of messages[1], symmetric effort_affects_prefix testing, and 3,600c ingestion cap + S1 batched masking.
  5. Compact valid Excel schema cards (sheet, row_count, header_row, headers, sample_rows[:2]) in both probe & v6.1 manifest.
  6. Exp 4 GUI critic mutates gui_notes on every commit k, weights CROP (~300 tok) vs CTX (~1,500 tok), and adds a
     v6.1_frozen_rubric arm measuring BOTH raw v-pro TPD burn AND uncached tokens across 12 & 24 commits.
  7. Exp 7 auto-discovers v6.0 trajectories if present (clearly labeling local fallback version), compares against
     recorded_gateway_prompt_tokens with explicit sim_error_pct, and tracks completion tokens & Zone 2 state growth.
  8. Deterministic zlib.crc32 image token IDs (no salted hash()) and direct parse_pages() unit checks (no substring grep).
"""

from __future__ import annotations

import ast
import copy
import json
import pathlib
import posixpath
import re
import statistics
import sys
import zlib
from collections import Counter, defaultdict
from typing import Any

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
KIT_ROOT = REPO_ROOT / "kit"
if str(KIT_ROOT) not in sys.path:
    sys.path.insert(0, str(KIT_ROOT))

import litellm
from tokenizers import Tokenizer

from vnpt_harness.casebank.retriever import CasebankRetriever
from vnpt_harness.container_pkg._ooxml import dump_docx, dump_xlsx
from vnpt_harness.control_plane.budget import BudgetAndTimeGovernor
from vnpt_harness.control_plane.context_builder import (
    _format_portal_map_section,
    _is_priority_file,
    _sort_policy_docs_chronological,
    build_system_prompt,
    format_manifest_block,
)
from vnpt_harness.control_plane.memory import (
    MAX_INLINE_OBS_CHARS,
    MAX_ZONE2_STATE_CHARS,
    MemoryAndLivelockPlane,
    _serialize_bounded_state,
    count_bpe_tokens,
    estimate_prompt_tokens,
    mask_old_observations_batch,
    truncate_newest_turn,
)
from vnpt_harness.control_plane.router import DecisionRouter
from vnpt_harness.control_plane.tools import build_base_tools
from vnpt_harness.stages.prober import EnvManifest, instruction_requires_output_files
from vnpt_harness.stages.verifier_gate import _truncate_docs_chronological
from vnpt_harness.stages.vision_batch import parse_pages

_TOK_DIR = pathlib.Path(litellm.__file__).resolve().parent / "litellm_core_utils" / "tokenizers"
ENC_DS = Tokenizer.from_file(str(_TOK_DIR / "deepseek_tokenizer.json"))

_ISO_DATE_RE = re.compile(r"\b(20\d{2})-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\b")
_DMY_DATE_RE = re.compile(r"\b(0?[1-9]|[12]\d|3[01])[/.](0?[1-9]|1[0-2])[/.](20\d{2})\b")
_LOCAL_HOST_RE = re.compile(r"\b([a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*\.local)\b")
_LOCAL_URL_RE = re.compile(r"https?://[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*\.local(?::\d+)?(?:/[^\s\"'`<>)]*)?")


def _enc_ids(text: str) -> list[int]:
    if not text:
        return []
    return list(ENC_DS.encode(text, add_special_tokens=False).ids)


def bpe_tokens(text: str) -> int:
    return len(_enc_ids(text))


def assert_no_adjacent_user_roles(messages: list[dict[str, Any]], *, context: str = "") -> None:
    """Assert strict OpenAI/Jinja chat template role hygiene (zero consecutive user -> user messages)."""
    for i in range(1, len(messages)):
        prev_r = messages[i - 1].get("role")
        cur_r = messages[i].get("role")
        if prev_r == "user" and cur_r == "user":
            raise AssertionError(f"Illegal user -> user role adjacency at index {i - 1}->{i} ({context})")


def _synthetic_image_token_count(url: str) -> int:
    """Realistic resolution-aware synthetic image token weights: crops (~300 tok) vs full frames (~1,500 tok)."""
    u = str(url or "").lower()
    if "crop" in u:
        return 300
    return 1_500


def token_list_for_request(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    *,
    sort_keys: bool = False,
    reasoning_effort: str | None = None,
    effort_affects_prefix: bool = False,
) -> list[int]:
    """Encode serialized request into deterministic BPE token IDs with realistic crop vs full-frame image weights."""
    tokens: list[int] = []
    if effort_affects_prefix:
        tokens.extend(_enc_ids(f"<|reasoning_effort:{reasoning_effort or 'none'}|>\n"))
    if tools:
        t_str = "<|tools|>\n" + json.dumps(tools, ensure_ascii=False, sort_keys=sort_keys) + "\n</|tools|>\n"
        tokens.extend(_enc_ids(t_str))
    for m in messages:
        role = m.get("role", "")
        tokens.extend(_enc_ids(f"<|im_start|>{role}\n"))
        content = m.get("content")
        if isinstance(content, list):
            for p in content:
                if isinstance(p, dict) and p.get("type") == "image_url":
                    url = str((p.get("image_url") or {}).get("url", ""))
                    n_img_tok = _synthetic_image_token_count(url)
                    # Deterministic across runs via zlib.crc32 (never salted hash()).
                    seed = zlib.crc32(url.encode("utf-8", errors="replace")) & 0xFFFFF
                    base_id = 500_000 + seed * 2_048
                    tokens.extend(range(base_id, base_id + n_img_tok))
                elif isinstance(p, dict) and p.get("type") == "text":
                    tokens.extend(_enc_ids(str(p.get("text", ""))))
                else:
                    tokens.extend(_enc_ids(json.dumps(p, ensure_ascii=False, sort_keys=sort_keys)))
        elif isinstance(content, str):
            tokens.extend(_enc_ids(content))
        elif content is not None:
            tokens.extend(_enc_ids(json.dumps(content, ensure_ascii=False, sort_keys=sort_keys)))
        if m.get("tool_calls"):
            tc_str = "\n<|tool_calls|>" + json.dumps(m["tool_calls"], ensure_ascii=False, sort_keys=sort_keys)
            tokens.extend(_enc_ids(tc_str))
        if m.get("tool_call_id"):
            tokens.extend(_enc_ids(f"\n<|tool_call_id|>{m['tool_call_id']}"))
        tokens.extend(_enc_ids("\n<|im_end|>\n"))
    return tokens


def block_lcp_tokens(prev_tokens: list[int], cur_tokens: list[int], block_size: int = 16) -> int:
    limit = min(len(prev_tokens), len(cur_tokens))
    i = 0
    while i < limit and prev_tokens[i] == cur_tokens[i]:
        i += 1
    return (i // block_size) * block_size


def _load_real_vn_corpus_text(min_chars: int = 25_000) -> str:
    """Gather clean, real UTF-8 Vietnamese instruction + .txt/.md text from Track 2 tasks (no dummy 'P'*N)."""
    chunks: list[str] = []
    total = 0
    for split in ("examples", "public"):
        base = KIT_ROOT / "tasks" / split
        if not base.is_dir():
            continue
        for td in sorted(base.iterdir()):
            if not td.is_dir():
                continue
            ip = td / "instruction.md"
            if ip.is_file():
                txt = ip.read_text(encoding="utf-8", errors="replace").strip()
                if txt:
                    chunks.append(f"### {td.name}\n{txt}")
                    total += len(txt)
            if total >= min_chars:
                break
        if total >= min_chars:
            break
    joined = "\n\n".join(chunks)
    if len(joined) < min_chars:
        joined = (joined + "\n\n") * ((min_chars // max(1, len(joined))) + 2)
    return joined


def _build_xlsx_schema_card(data: dict[str, Any]) -> dict[str, Any]:
    """Build compact, strictly valid JSON schema card matching fixed probe.py."""
    schema_card: dict[str, Any] = {}
    sheets_map = data.get("sheets") or {}
    stats_map = data.get("sheet_stats") or {}
    for sname, rows in sheets_map.items():
        if not isinstance(rows, list):
            continue
        row_count = int((stats_map.get(sname) or {}).get("total_rows") or len(rows))
        header_idx = 0
        for r_i, r_obj in enumerate(rows[:5]):
            if isinstance(r_obj, dict) and len(r_obj.get("cols") or {}) >= 2:
                header_idx = r_i
                break
        h_row = rows[header_idx] if rows else {}
        headers = {
            col: (val.get("v") if isinstance(val, dict) else val)
            for col, val in list((h_row.get("cols") or {}).items())[:24]
        }
        sample_rows = []
        for s_row in rows[header_idx + 1 : header_idx + 3]:
            if isinstance(s_row, dict):
                sample_rows.append({
                    "row": s_row.get("row"),
                    "cols": {ck: cv for ck, cv in list((s_row.get("cols") or {}).items())[:24]},
                })
        schema_card[sname] = {
            "row_count": row_count,
            "header_row": h_row.get("row") if isinstance(h_row, dict) else None,
            "headers": headers,
            "sample_rows": sample_rows,
        }
    return schema_card


def extract_pdf_info_pure(path: pathlib.Path) -> tuple[str, int, bool]:
    raw = path.read_bytes()
    pages = len(re.findall(rb"/Type\s*/Page\b", raw)) or 1
    has_img = bool(re.search(rb"/Subtype\s*/Image\b", raw))
    obj_streams: dict[int, bytes] = {}
    for m in re.finditer(rb"(\d+)\s+0\s+obj\b(.*?)endobj", raw, re.S):
        oid = int(m.group(1))
        sm = re.search(rb"stream\r?\n(.*?)\r?\nendstream", m.group(2), re.S)
        if sm:
            try:
                obj_streams[oid] = zlib.decompress(sm.group(1))
            except Exception:
                pass
    cmaps_by_obj: dict[int, dict[str, str]] = {}
    for oid, s in obj_streams.items():
        if b"beginbfchar" in s or b"beginbfrange" in s:
            cmap: dict[str, str] = {}
            txt = s.decode("latin-1", errors="ignore")
            for src, dst in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", txt):
                try:
                    cmap[src.upper()] = bytes.fromhex(dst).decode("utf-16-be", errors="ignore")
                except Exception:
                    pass
            for s1, s2, d1 in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", txt):
                try:
                    w = len(s1)
                    base_c = int(d1, 16)
                    for code in range(int(s1, 16), int(s2, 16) + 1):
                        cmap[f"{code:0{w}X}"] = chr(base_c + (code - int(s1, 16)))
                except Exception:
                    pass
            if cmap:
                cmaps_by_obj[oid] = cmap
    font_obj_to_cmap: dict[int, dict[str, str]] = {}
    for m in re.finditer(rb"(\d+)\s+0\s+obj\b(.*?)endobj", raw, re.S):
        oid = int(m.group(1))
        tm = re.search(rb"/ToUnicode\s+(\d+)\s+0\s+R", m.group(2))
        if tm and int(tm.group(1)) in cmaps_by_obj:
            font_obj_to_cmap[oid] = cmaps_by_obj[int(tm.group(1))]
    fname_to_cmap: dict[str, dict[str, str]] = {}
    for m in re.finditer(rb"/([A-Za-z0-9_+-]+)\s+(\d+)\s+0\s+R", raw):
        fname = m.group(1).decode("latin-1", errors="ignore")
        foid = int(m.group(2))
        if foid in font_obj_to_cmap:
            fname_to_cmap[fname] = font_obj_to_cmap[foid]
    default_cmap: dict[str, str] = {}
    for cm in cmaps_by_obj.values():
        default_cmap = {**cm, **default_cmap}
    lines_out: list[str] = []
    for oid, s in sorted(obj_streams.items()):
        if oid in cmaps_by_obj or b"BT" not in s:
            continue
        txt = s.decode("latin-1", errors="ignore")
        cur_cmap = default_cmap
        for blk in re.findall(r"BT(.*?)ET", txt, re.S):
            buf: list[str] = []
            for tok in re.finditer(r"/([A-Za-z0-9_+-]+)\s+[\d.]+\s+Tf|<([0-9A-Fa-f]+)>|\(((?:\\.|[^\\)])*)\)|(\bT\*\b)", blk):
                fn, hx, lit, nl = tok.group(1), tok.group(2), tok.group(3), tok.group(4)
                if fn:
                    cur_cmap = fname_to_cmap.get(fn, default_cmap)
                elif hx:
                    hx_u = hx.upper()
                    step = 4 if (cur_cmap and any(len(k) == 4 for k in cur_cmap) and len(hx_u) % 4 == 0) else 2
                    for i in range(0, len(hx_u), step):
                        ch = cur_cmap.get(hx_u[i : i + step], "")
                        if ch and (ch >= " " or ch in "\n\t"):
                            buf.append(ch)
                elif lit is not None:
                    buf.append(lit)
                elif nl:
                    buf.append("\n")
            s_blk = " ".join("".join(buf).split())
            if s_blk:
                lines_out.append(s_blk)
    joined = "\n".join(lines_out)
    non_ws = len("".join(joined.split()))
    is_scanned = has_img and non_ws < 30 and len(raw) > 2_000
    return joined, pages, is_scanned


def reconstruct_task_manifest(task_dir: pathlib.Path) -> tuple[str, EnvManifest]:
    """Reconstruct Stage 1 EnvManifest matching fixed probe.py (24K/12K priority-first policies + valid Excel schema cards)."""
    instr_path = task_dir / "instruction.md"
    instruction = instr_path.read_text(encoding="utf-8", errors="replace") if instr_path.is_file() else ""
    env_dir = task_dir / "environment"
    dockerfile = (env_dir / "Dockerfile").read_text(encoding="utf-8", errors="ignore") if (env_dir / "Dockerfile").is_file() else ""
    compose = (env_dir / "docker-compose.yaml").read_text(encoding="utf-8", errors="ignore") if (env_dir / "docker-compose.yaml").is_file() else ""

    gui_http = ("track2-gui-desktop" in compose) or (".gui_token" in dockerfile)
    gui_x11 = ("track2-gui-service" in compose) or ("Xvfb" in dockerfile)
    has_session = (".session" in dockerfile) or ("SHOP_SESSION_TOKEN" in compose)
    hosts: set[str] = {m.lower() for m in _LOCAL_HOST_RE.findall(compose + "\n" + instruction)}
    if gui_http:
        hosts.discard("erp.local")

    if gui_http:
        topology = "GUI_HTTP"
    elif gui_x11:
        topology = "GUI_X11"
    elif has_session or any(h != "gui.local" for h in hosts) or ("track2-biz-app" in compose):
        topology = "BIZ_HTTP"
    else:
        topology = "CLI_DATA"

    instruction_urls = [u.rstrip(".,;:!?)]}\"'`*>_") for u in _LOCAL_URL_RE.findall(instruction)]
    mounted_pairs: list[tuple[pathlib.Path, str]] = []
    for line in dockerfile.splitlines():
        m = re.match(r"^COPY\s+(\S+)\s+(/app/\S+)", line.strip())
        if m:
            src_rel, dst_app = m.group(1).rstrip("/"), m.group(2).rstrip("/")
            if dst_app.startswith("/app/.") or dst_app == "/app/output":
                continue
            src_p = env_dir / src_rel
            if src_p.is_dir():
                mounted_pairs.append((src_p, dst_app))
    if not mounted_pairs and (env_dir / "files").is_dir():
        mounted_pairs.append((env_dir / "files", "/app/files"))

    input_dirs = sorted({dst for _, dst in mounted_pairs})
    input_files: list[dict[str, Any]] = []
    policy_summary: list[dict[str, Any]] = []
    pending_text_policies: list[dict[str, Any]] = []
    xlsx_summary: list[dict[str, Any]] = []
    scanned_pdfs: list[str] = []

    for src_root, dst_root in mounted_pairs:
        for p in sorted(src_root.rglob("*")):
            if not p.is_file():
                continue
            if p.name.startswith(".") and "team" in p.name.lower():
                continue
            rel = p.relative_to(src_root).as_posix()
            container_path = f"{dst_root}/{rel}"
            ext = p.suffix.lower()
            sz = p.stat().st_size
            entry: dict[str, Any] = {"path": container_path, "name": p.name, "ext": ext, "size": sz}

            if ext == ".csv" and sz <= 5_000_000:
                raw_b = p.read_bytes()
                try:
                    lns = raw_b.decode("utf-8-sig").splitlines()
                    entry["encoding"] = "utf-8"
                    entry["header"] = lns[0].strip()[:200] if lns else ""
                    entry["row_count"] = max(0, len(lns) - 1)
                except UnicodeDecodeError:
                    lns_b = raw_b.splitlines()
                    entry["encoding"] = "legacy_non_utf8"
                    entry["header"] = lns_b[0].decode("latin-1", errors="replace").strip()[:200] if lns_b else ""
                    entry["row_count"] = max(0, len(lns_b) - 1)
                    entry["hex_preview"] = raw_b[:120].hex(" ")
            elif ext == ".xlsx":
                data = dump_xlsx(p, max_rows=200)
                sheets = list(data.get("sheets", {}).keys()) if not data.get("error") else []
                entry["sheets"] = sheets
                compact_str = json.dumps(data.get("sheets", {}), ensure_ascii=False)
                schema_card = _build_xlsx_schema_card(data)
                card_json = json.dumps(schema_card, ensure_ascii=False, sort_keys=True)
                xlsx_summary.append({
                    "path": container_path,
                    "name": p.name,
                    "saved_path": f"/tmp/work/extracted/{p.stem}.xlsx.json",
                    "sheets": sheets,
                    "schema_card": schema_card,
                    "total_chars": len(compact_str),
                    "truncated": len(compact_str) > len(card_json),
                    "preview": card_json,
                })

            if ext in (".pdf", ".txt", ".md", ".docx"):
                text, is_scanned = "", False
                if ext in (".txt", ".md"):
                    text = p.read_bytes().decode("utf-8-sig", errors="replace").strip()
                elif ext == ".docx":
                    try:
                        text = dump_docx(p).strip()
                    except Exception:
                        text = ""
                elif ext == ".pdf":
                    text, pages, is_scanned = extract_pdf_info_pure(p)
                    entry["pages"] = pages
                    text = text.strip()

                dates = sorted(
                    {f"{y}-{m}-{d}" for y, m, d in _ISO_DATE_RE.findall(f"{p.name}\n{text[:8000]}")}
                    | {f"{y}-{int(m):02d}-{int(d):02d}" for d, m, y in _DMY_DATE_RE.findall(f"{p.name}\n{text[:8000]}")}
                )
                hints = [k for k in ("bo_sung", "phu_luc", "addendum", "override", "dinh_chinh", "dieu_chinh") if k in p.name.lower()]
                if is_scanned:
                    entry["scanned_pdf"] = True
                    scanned_pdfs.append(container_path)
                    policy_summary.append({
                        "path": container_path, "name": p.name, "size": sz, "pages": entry.get("pages"),
                        "detected_dates": dates, "override_hints": hints, "saved_path": None,
                        "total_chars": 0, "truncated": False, "scanned_pdf": True, "preview": "[SCANNED_IMAGE_ONLY_PDF]",
                    })
                elif text:
                    pending_text_policies.append({
                        "path": container_path, "name": p.name, "size": sz, "pages": entry.get("pages"),
                        "detected_dates": dates, "override_hints": hints,
                        "saved_path": f"/tmp/work/extracted/{p.stem}.txt", "full_text": text,
                    })
            input_files.append(entry)

    # Sort newest/override-first BEFORE budgeting (matches fixed probe.py).
    pending_text_policies = _sort_policy_docs_chronological(pending_text_policies)
    total_manifest_chars = 0
    for item in pending_text_policies:
        text = item["full_text"]
        man_budget = max(0, 24_000 - total_manifest_chars)
        man_preview = text[: min(12_000, man_budget)]
        total_manifest_chars += len(man_preview)
        policy_summary.append({
            "path": item["path"], "name": item["name"], "size": item["size"], "pages": item["pages"],
            "detected_dates": item["detected_dates"], "override_hints": item["override_hints"],
            "saved_path": item["saved_path"], "total_chars": len(text),
            "truncated": len(text) > len(man_preview), "scanned_pdf": False, "preview": man_preview,
        })
    policy_summary = _sort_policy_docs_chronological(policy_summary)

    portal_map: list[dict[str, Any]] = []
    if topology == "BIZ_HTTP":
        non_gui_hosts = sorted(h for h in hosts if h != "gui.local") or ["shop.local"]
        for idx, h in enumerate(non_gui_hosts[:4]):
            portal_map.append({
                "url": f"http://{h}:8080/", "final_url": f"http://{h}:8080/dashboard", "status": 200, "ok": True,
                "title": f"Portal {h}", "saved_html": f"/tmp/work/extracted/portal_{idx}.html",
                "saved_json": f"/tmp/work/extracted/portal_{idx}.json",
                "links": [{"href": f"http://{h}:8080/items?page={k}", "text": f"Page {k}"} for k in range(1, 7)],
                "forms": [{"action": "/submit", "method": "POST", "inputs": ["id:text", "status:select[approve|reject]"]}],
                "api_endpoints": ["/api/v1/orders", "/api/v1/items"],
                "text_preview": "Hệ thống quản trị dữ liệu doanh nghiệp nội bộ. Danh sách bản ghi trang 1/6. " * 4,
            })

    capabilities = {
        "python": {m: False for m in ("openpyxl", "pandas", "pdfplumber", "pypdf", "fitz", "PIL", "cv2", "bs4")},
        "cli": {c: True for c in ("pdftotext", "pdftoppm", "pdfinfo", "libreoffice", "soffice", "xdotool", "import", "convert", "curl", "jq", "unzip", "xclip", "xsel", "xwininfo", "xprop")},
    }
    return instruction, EnvManifest(
        topology=topology, gui_http=gui_http, gui_x11=gui_x11, has_session_cookie=has_session,
        hosts=sorted(hosts), instruction_urls=instruction_urls, readiness={"ok": True},
        input_dirs=input_dirs, input_files=input_files, input_hash_count=len(input_files),
        scanned_pdfs=sorted(set(scanned_pdfs)), requires_output_files=instruction_requires_output_files(instruction),
        policy_docs=policy_summary, xlsx_docs=xlsx_summary, portal_map=portal_map, capabilities=capabilities,
    )


def build_v61_progressive_manifest(instruction: str, manifest: EnvManifest) -> str:
    """Pro-First v6.1 manifest: Option A (<=12K policies verbatim), Option B (16K exempt reads), valid Excel schema cards w/ headers."""
    input_files = list(manifest.input_files or [])
    scanned_pdfs = set(manifest.scanned_pdfs or [])
    img_exts = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}
    dir_counts: Counter[str] = Counter()
    ext_by_dir: dict[str, Counter[str]] = defaultdict(Counter)
    priority_non_visual: list[str] = []
    image_inputs: list[str] = []
    legacy_inputs: list[str] = []

    for entry in input_files:
        path = str(entry.get("path", "")).strip()
        if not path:
            continue
        parent = posixpath.dirname(path) or "/"
        ext = str(entry.get("ext", "")).lower() or "(noext)"
        dir_counts[parent] += 1
        ext_by_dir[parent][ext] += 1
        if ext in img_exts:
            image_inputs.append(path)
        elif path in scanned_pdfs:
            pass
        elif _is_priority_file(entry):
            priority_non_visual.append(f"{path} [{ext.lstrip('.').upper()},{entry.get('size', 0)}B]")
        if entry.get("encoding") == "legacy_non_utf8":
            legacy_inputs.append(f"{path} (rows={entry.get('row_count')}, hex={str(entry.get('hex_preview', ''))[:60]})")

    installed_py = sorted(k for k, v in (manifest.capabilities.get("python") or {}).items() if v)
    installed_cli = sorted(k for k, v in (manifest.capabilities.get("cli") or {}).items() if v)
    compact = {
        "topology": manifest.topology, "hosts": manifest.hosts, "has_session": manifest.has_session_cookie,
        "input_dirs": manifest.input_dirs, "files_total": len(input_files),
        "dirs": {d: dict(sorted(ext_by_dir[d].items())) for d in sorted(dir_counts)},
        "requires_output_files": manifest.requires_output_files,
        "py_pkgs": installed_py, "cli_tools": installed_cli,
        "manifest_json": "/tmp/work/manifest.json",
    }
    block = (
        f"<task_instruction>\n{instruction.strip()}\n</task_instruction>\n\n"
        f"<environment_manifest>\n{json.dumps(compact, ensure_ascii=False, sort_keys=True)}\n</environment_manifest>\n"
    )
    if manifest.portal_map:
        block += "\n" + _format_portal_map_section(manifest.portal_map, max_chars=1800) + "\n"
    if priority_non_visual:
        capped = priority_non_visual[:20]
        more = f"\n- ... (+{len(priority_non_visual) - 20} more in /tmp/work/manifest.json)" if len(priority_non_visual) > 20 else ""
        block += f"\n<priority_files count=\"{len(priority_non_visual)}\">\n" + "\n".join(f"- {p}" for p in capped) + more + "\n</priority_files>\n"
    if scanned_pdfs or image_inputs:
        vis = [f"{p} [SCANNED_PDF]" for p in sorted(scanned_pdfs)] + [f"{p} [IMAGE]" for p in image_inputs]
        capped_v = vis[:20]
        more_v = f"\n- ... (+{len(vis) - 20} more in /tmp/work/manifest.json)" if len(vis) > 20 else ""
        block += f"\n<visual_inputs count=\"{len(vis)}\">\n" + "\n".join(f"- {p}" for p in capped_v) + more_v + "\n</visual_inputs>\n"
    if legacy_inputs:
        block += "\n<legacy_encoding_files>\n" + "\n".join(f"- {x}" for x in legacy_inputs[:10]) + "\n</legacy_encoding_files>\n"

    # Option A: inline full chronological policy docs whenever total <= 12,000 chars (0 extra v-pro turns!).
    # Option B: for huge policies > 12,000 chars, emit chronological index + 16K unchopped policy reads.
    non_scan_docs = _sort_policy_docs_chronological(
        [d for d in (manifest.policy_docs or []) if not d.get("scanned_pdf")]
    )
    total_pol_chars = sum(int(d.get("total_chars", 0)) for d in non_scan_docs)
    if non_scan_docs:
        if total_pol_chars <= 12_000:
            chunks = [f"#### {d['path']} ({d['total_chars']}c)\n{d['preview']}" for d in non_scan_docs]
            block += "\n<policy_docs mode=\"inline_full\">\n" + "\n\n".join(chunks) + "\n</policy_docs>\n"
        else:
            cards = []
            for d in non_scan_docs:
                first_lines = [ln.strip() for ln in str(d.get("preview", "")).splitlines() if ln.strip()][:3]
                cards.append(
                    f"- {d['path']} -> saved={d.get('saved_path')} "
                    f"(chars={d.get('total_chars')}, dates={d.get('detected_dates')}, head={' | '.join(first_lines)[:180]!r})"
                )
            block += (
                "\n<policy_docs_index mode=\"just_in_time\" full_store=\"/tmp/work/policy_docs.json\">\n"
                "Read full policy files via `read_file` or `run_shell` (exempt from truncation up to 16K chars/read).\n"
                + "\n".join(cards)
                + "\n</policy_docs_index>\n"
            )

    # Always include valid compact Excel schema cards WITH column headers + sample_rows[:2] (Bug 5 fix!).
    if manifest.xlsx_docs:
        xcards = []
        for x in manifest.xlsx_docs:
            sc = x.get("schema_card") or {"sheets": x.get("sheets"), "saved_path": x.get("saved_path")}
            xcards.append(
                f"#### {x.get('path')} -> saved={x.get('saved_path')} (full_json_chars={x.get('total_chars')})\n"
                f"```json\n{json.dumps(sc, ensure_ascii=False, sort_keys=True)}\n```"
            )
        block += "\n<excel_workbooks_schema>\n" + "\n\n".join(xcards) + "\n</excel_workbooks_schema>\n"
    return block


# ============================================================================
# EXP 1: 106-TASK TURN-1 BUDGET & KEY/SCHEMA VERIFICATION
# ============================================================================
def run_exp1_corpus_v6() -> dict[str, Any]:
    task_dirs = sorted((KIT_ROOT / "tasks" / "examples").iterdir()) + sorted((KIT_ROOT / "tasks" / "public").iterdir())
    task_dirs = [d for d in task_dirs if d.is_dir()]
    retriever = CasebankRetriever()
    records: list[dict[str, Any]] = []
    broken_xlsx_fences = 0
    dup_visual_tasks = 0
    total_dup_visual_paths = 0
    probe_12k_truncated_docs = 0
    zero_preview_policy_docs = 0
    date_sort_actually_broken_tasks = 0

    for td in task_dirs:
        instruction, manifest = reconstruct_task_manifest(td)
        gov = BudgetAndTimeGovernor()
        router = DecisionRouter(governor=gov, retriever=retriever)
        route, cards = router.route_initial(instruction, manifest)

        sys_v6 = build_system_prompt(cards, manifest, route=route)
        pin_v6 = format_manifest_block(instruction, manifest)
        pin_v61 = build_v61_progressive_manifest(instruction, manifest)
        tools_v6 = build_base_tools(manifest.is_gui)

        mem = MemoryAndLivelockPlane(window_turns=12, is_gui=manifest.is_gui)
        msgs_v6 = mem.build_messages(system_prompt=sys_v6, pinned_task_block=pin_v6, raw_history=[])
        assert_no_adjacent_user_roles(msgs_v6, context=f"exp1_v6:{td.name}")
        msgs_v61 = [{"role": "system", "content": sys_v6}, {"role": "user", "content": pin_v61}]

        if "### PRE-EXTRACTED EXCEL WORKBOOKS" in pin_v6:
            after_xl = pin_v6.split("### PRE-EXTRACTED EXCEL WORKBOOKS", 1)[1]
            for mj in re.finditer(r"```json\n(.*?)\n```", after_xl, re.S):
                try:
                    json.loads(mj.group(1))
                except Exception:
                    broken_xlsx_fences += 1
                    break

        n_vis = len(manifest.scanned_pdfs) + sum(
            1 for f in manifest.input_files if str(f.get("ext", "")).lower() in {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}
        )
        if n_vis > 0:
            dup_visual_tasks += 1
            total_dup_visual_paths += n_vis

        for d in manifest.policy_docs:
            if not d.get("scanned_pdf"):
                if d.get("truncated"):
                    probe_12k_truncated_docs += 1
                if int(d.get("total_chars", 0)) > 0 and len(str(d.get("preview", ""))) == 0:
                    zero_preview_policy_docs += 1

        # Actually test whether _sort_policy_docs_chronological places the newest non-override doc before older ones!
        dated_non_ovr = [
            d for d in manifest.policy_docs
            if (d.get("detected_dates") or []) and not (d.get("override_hints") or [])
        ]
        if len(dated_non_ovr) >= 2:
            sorted_d = _sort_policy_docs_chronological(list(reversed(dated_non_ovr)))
            newest_expected = max(max(d["detected_dates"]) for d in dated_non_ovr)
            if max(sorted_d[0]["detected_dates"]) != newest_expected:
                date_sort_actually_broken_tasks += 1

        records.append({
            "task_id": td.name,
            "topology": manifest.topology,
            "difficulty": route.difficulty,
            "tok_tools_v6": bpe_tokens(json.dumps(tools_v6, ensure_ascii=False, sort_keys=True)),
            "tok_sys_v6": bpe_tokens(sys_v6),
            "tok_pinned_v6": bpe_tokens(pin_v6),
            "tok_pinned_v61": bpe_tokens(pin_v61),
            "tok_turn1_v6": len(token_list_for_request(msgs_v6, tools_v6, sort_keys=True)),
            "tok_turn1_v61": len(token_list_for_request(msgs_v61, tools_v6, sort_keys=True)),
        })

    def _agg(vals: list[float]) -> dict[str, float]:
        s = sorted(vals)
        return {
            "count": len(s), "min": round(s[0], 1), "median": round(statistics.median(s), 1),
            "mean": round(statistics.mean(s), 1), "p90": round(s[min(len(s) - 1, int(round(0.9 * (len(s) - 1))))], 1),
            "max": round(s[-1], 1),
        }

    by_topo = {}
    for topo in ("CLI_DATA", "BIZ_HTTP", "GUI_HTTP", "GUI_X11"):
        sub = [r for r in records if r["topology"] == topo]
        by_topo[topo] = {
            "n": len(sub),
            "turn1_v6_tok": _agg([r["tok_turn1_v6"] for r in sub]),
            "turn1_v61_tok": _agg([r["tok_turn1_v61"] for r in sub]),
            "sys_v6_tok": _agg([r["tok_sys_v6"] for r in sub]),
            "pinned_v6_tok": _agg([r["tok_pinned_v6"] for r in sub]),
            "pinned_v61_tok": _agg([r["tok_pinned_v61"] for r in sub]),
            "tools_v6_tok": sub[0]["tok_tools_v6"],
        }

    # Verify fixed policy key handling using real Vietnamese text (NOT "X"*20000!).
    vn_blob = _load_real_vn_corpus_text(22_000)
    sample_docs = [
        {"path": "/app/files/base_policy.pdf", "detected_dates": ["2026-01-01"], "preview": vn_blob[:800], "total_chars": 800},
        {"path": "/app/files/z_newer_update.pdf", "detected_dates": ["2026-11-15"], "preview": vn_blob[800:1600], "total_chars": 800},
    ]
    sorted_by_cb = [d["path"] for d in _sort_policy_docs_chronological(sample_docs)]
    big_probe_policy_map = {
        f"/app/files/doc_{i}.pdf": {
            "detected_dates": [f"2026-0{i}-01"],
            "text_preview": vn_blob[(i * 1500) : (i * 1500) + 20_000],
            "total_chars": 20_000,
        }
        for i in range(1, 5)
    }
    truncated_by_gate = _truncate_docs_chronological(big_probe_policy_map, char_cap=56_000)

    mean_v6 = statistics.mean(r["tok_turn1_v6"] for r in records)
    mean_v61 = statistics.mean(r["tok_turn1_v61"] for r in records)
    return {
        "total_tasks": len(records),
        "overall_turn1_v6_tok": _agg([r["tok_turn1_v6"] for r in records]),
        "overall_turn1_v61_tok": _agg([r["tok_turn1_v61"] for r in records]),
        "by_topology": by_topo,
        "broken_xlsx_json_fences_tasks": broken_xlsx_fences,
        "duplicate_visual_listings_tasks": dup_visual_tasks,
        "total_duplicate_visual_paths": total_dup_visual_paths,
        "probe_12k_truncated_docs": probe_12k_truncated_docs,
        "zero_preview_starved_policy_docs": zero_preview_policy_docs,
        "date_sort_actually_broken_tasks": date_sort_actually_broken_tasks,
        "key_mismatch_proof": {
            "context_builder_sort_result_expected_newer_first": "/app/files/z_newer_update.pdf",
            "context_builder_sort_actual_first": sorted_by_cb[0],
            "verifier_gate_input_docs": len(big_probe_policy_map),
            "verifier_gate_surviving_docs": len(truncated_by_gate),
            "verifier_gate_dropped_docs_completely": sorted(set(big_probe_policy_map) - set(truncated_by_gate)),
        },
        "cum_25_turn_v6_mean_tok": round(mean_v6 * 25),
        "cum_25_turn_v61_mean_tok": round(mean_v61 * 25),
        "cum_25_turn_saved_per_task_tok": round((mean_v6 - mean_v61) * 25),
    }


# ============================================================================
# EXP 2: REAL VIETNAMESE BPE CALIBRATION, S1/S2/S3 LADDER (ACTUALLY CROSSING 54K!) & ZONE-2
# ============================================================================
def run_exp2_v6_guard_and_quota() -> dict[str, Any]:
    vn_corpus = _load_real_vn_corpus_text(80_000)
    vn_json_sample = json.dumps(
        {
            "don_hang": [
                {
                    "ma_don": f"DH-2026-{i:04d}",
                    "khach_hang": f"Công ty TNHH Thương mại & Dịch vụ Miền Bắc {i}",
                    "ngay_giao": f"2026-09-{(i % 28) + 1:02d}",
                    "tong_tien": i * 1_250_000,
                    "trang_thai": "HOÀN_THÀNH" if i % 3 else "ĐÃ_HUỶ",
                }
                for i in range(1, 140)
            ]
        },
        ensure_ascii=False,
    )[:19_000]

    # Calibration table comparing legacy chars/2.7 vs exact deepseek_tokenizer.json on REAL Vietnamese vs fake repeated chars.
    calibration = {}
    for label, txt in (
        ("fake_P_19k", "P" * 19_000),
        ("real_vn_prose_19k", vn_corpus[:19_000]),
        ("real_vn_json_19k", vn_json_sample),
    ):
        real_b = bpe_tokens(txt)
        old_heur = round(len(txt) / 2.7, 1)
        new_bpe = count_bpe_tokens(txt)
        calibration[label] = {
            "chars": len(txt),
            "old_chars_div_2_7": old_heur,
            "real_bpe_tokens": real_b,
            "new_estimate_bpe": new_bpe,
            "chars_per_token": round(len(txt) / max(1, real_b), 2),
            "old_heuristic_error_pct": round(100.0 * (old_heur - real_b) / max(1, real_b), 1),
        }

    # Drive S1/S2/S3 ladder with REAL Vietnamese manifests + realistic JSON/HTML stdout large enough to trigger S1, S2, AND S3!
    tools = build_base_tools(False)
    sys_p = vn_corpus[:6_200]
    pin_p = vn_corpus[6_200:25_200]
    mem = MemoryAndLivelockPlane(window_turns=12, is_gui=False)
    raw_history: list[dict[str, Any]] = []
    trace: list[dict[str, Any]] = []
    s1_triggers = s2_triggers = s3_triggers = 0

    for turn in range(1, 16):
        is_xhigh = (turn == 12)
        turn_max_tok = 20_480 if is_xhigh else 12_288
        # Alternate real Vietnamese prose and JSON chunks (large enough to push input past 22K -> 32K -> 54K!)
        start_off = (turn * 3_700) % max(1, len(vn_corpus) - 8_000)
        obs_body = vn_corpus[start_off : start_off + 7_500] if turn <= 12 else vn_json_sample[:600]
        obs = f"EXIT=0\nSTDOUT:\nBản ghi đợt {turn}:\n{obs_body}"
        raw_history.append({
            "role": "assistant", "content": "",
            "tool_calls": [{"id": f"c{turn}", "type": "function", "function": {"name": "run_shell", "arguments": json.dumps({"command": f"python3 /tmp/work/step_{turn}.py"}, sort_keys=True)}}],
        })
        raw_history.append({"role": "tool", "tool_call_id": f"c{turn}", "content": obs})

        win_before = mem.window_turns
        msgs = mem.build_messages(system_prompt=sys_p, pinned_task_block=pin_p, raw_history=raw_history)
        assert_no_adjacent_user_roles(msgs, context=f"exp2_turn_{turn}_pre")
        in_tok = estimate_prompt_tokens(msgs, tools=tools, max_tokens=0)

        s1_fired = s2_fired = s3_fired = False
        if in_tok >= 16_000:
            did_m, _ = mask_old_observations_batch(raw_history, keep_recent_turns=4, min_reclaim_tokens=4_000)
            if did_m:
                s1_fired = True
                s1_triggers += 1
                msgs = mem.build_messages(system_prompt=sys_p, pinned_task_block=pin_p, raw_history=raw_history)
                in_tok = estimate_prompt_tokens(msgs, tools=tools, max_tokens=0)

        if in_tok >= 32_000:
            if mem.compact_to_recent(raw_history, keep_recent_turns=4):
                s2_fired = True
                s2_triggers += 1
                msgs = mem.build_messages(system_prompt=sys_p, pinned_task_block=pin_p, raw_history=raw_history)
                in_tok = estimate_prompt_tokens(msgs, tools=tools, max_tokens=0)

        eff_override: int | None = None
        eff_max_tok = turn_max_tok
        for _ in range(4):
            if (in_tok + eff_max_tok) <= 54_000:
                break
            s3_fired = True
            s3_triggers += 1
            if eff_max_tok > 8_192:
                eff_max_tok = 12_288 if eff_max_tok > 12_288 else 8_192
                continue
            cur_eff = mem.window_turns if eff_override is None else eff_override
            if cur_eff > 2:
                eff_override = max(2, cur_eff - 2)
            else:
                truncate_newest_turn(raw_history, max_chars=3500)
            msgs = mem.build_messages(system_prompt=sys_p, pinned_task_block=pin_p, raw_history=raw_history, window_turns_override=eff_override)
            in_tok = estimate_prompt_tokens(msgs, tools=tools, max_tokens=0)

        assert_no_adjacent_user_roles(msgs, context=f"exp2_turn_{turn}_post")
        real_in_tok = len(token_list_for_request(msgs, tools, sort_keys=True))
        trace.append({
            "turn": turn,
            "effort": "xhigh" if is_xhigh else "low",
            "eff_max_tokens": eff_max_tok,
            "window_before": win_before,
            "window_after": mem.window_turns,
            "s1_masked": s1_fired,
            "s2_compacted": s2_fired,
            "s3_guarded": s3_fired,
            "est_input_bpe": in_tok,
            "real_bpe_input_tokens": real_in_tok,
            "total_with_reserve": real_in_tok + eff_max_tok,
            "overflowed_64k": (real_in_tok + eff_max_tok) > 64_000,
        })

    # Verify Zone-2 gui_scope_manifest compaction preserves valid JSON & PENDING entries.
    gui_state = {
        "confirmed_rules": ["Rule A: amount <= 50M", "Rule B: director signature required"],
        "ruled_out": [],
        "extracted_files": {},
        "items_status": {f"PC-{i:03d}": "COMMITTED" for i in range(1, 15)},
        "gui_scope_manifest": {
            f"PC-{i:03d}": {
                "in_scope": True,
                "decision": "APPROVE" if i % 2 == 0 else "REJECT",
                "reason_code": "R02_EXCEEDS_LIMIT_OR_MISSING_STAMP",
                "status": "COMMITTED_VERIFIED" if i < 15 else "PENDING",
                "evidence": f"Kiểm tra phiếu chi PC-{i:03d} số tiền={i * 1_000_000} dấu đỏ=OK",
            }
            for i in range(1, 32)
        },
        "commits": [],
        "bookmarks": {},
    }
    serialized_zone2 = _serialize_bounded_state(gui_state, MAX_ZONE2_STATE_CHARS)
    parsed_z2 = json.loads(serialized_zone2)

    return {
        "bpe_calibration_real_vn_vs_fake": calibration,
        "s1_s2_s3_trigger_counts": {"s1": s1_triggers, "s2": s2_triggers, "s3": s3_triggers},
        "v61_ladder_trace": [trace[i] for i in (0, 5, 8, 10, 11, 14)],
        "final_window_turns_after_xhigh_spike": mem.window_turns,
        "any_turn_overflowed_64k": any(t["overflowed_64k"] for t in trace),
        "zone2_gui_scope_manifest_valid_json": True,
        "zone2_gui_scope_manifest_overflow_destroyed_json_structure": bool(parsed_z2.get("_truncated")),
        "zone2_serialized_len": len(serialized_zone2),
    }


# ============================================================================
# EXP 3: FAIR APPLES-TO-APPLES KV-CACHE ABLATIONS (REAL MANIFESTS, ZONE 2, 1K CHECKPOINT, ZERO USER->USER)
# ============================================================================
def _build_realistic_checkpoint(compacted_turns: int, state: dict[str, Any], vn_slice: str) -> str:
    """Realistic ~900-1,100-token source-anchored <epoch_checkpoint> (never a 15-token fake tag!)."""
    payload = {
        "compacted_turns": compacted_turns,
        "confirmed_rules": state.get("confirmed_rules") or [],
        "extracted_files": state.get("extracted_files") or {},
        "items_status": state.get("items_status") or {},
        "verified_notes": vn_slice[:2_000],
    }
    return f"<epoch_checkpoint>\n{json.dumps(payload, ensure_ascii=False, sort_keys=True)}\n</epoch_checkpoint>"


def generate_workload_real(kind: str) -> tuple[str, str, str, bool, list[dict[str, Any]]]:
    vn = _load_real_vn_corpus_text(50_000)
    retriever = CasebankRetriever()
    if kind == "BIZ_HTTP_26T":
        td = KIT_ROOT / "tasks" / "examples" / "d1.tra-cuu-doanh-so.s0001"
        n_turns = 26
    elif kind == "CLI_D3_30T":
        td = KIT_ROOT / "tasks" / "examples" / "d3.chuyen-du-lieu-cu.s0004"
        n_turns = 30
    else:
        td = KIT_ROOT / "tasks" / "public" / "d1.duyet-phieu-chi-gui.s0104"
        n_turns = 24

    instruction, manifest = reconstruct_task_manifest(td)
    route, cards = DecisionRouter(governor=BudgetAndTimeGovernor(), retriever=retriever).route_initial(instruction, manifest)
    sys_p = build_system_prompt(cards, manifest, route=route)
    pin_v60 = format_manifest_block(instruction, manifest)
    pin_v61 = build_v61_progressive_manifest(instruction, manifest)

    steps = []
    for t in range(1, n_turns + 1):
        if manifest.is_gui:
            tool_n = "gui_act_reversible" if t % 3 != 0 else "gui_act_commit"
            eff_v60 = "low" if (t > 1 and (t - 1) % 3 != 0) else "medium"
            eff_v61 = "medium"  # Fixed steady effort in v6.1 router!
            obs = json.dumps({"ok": True, "frame_id": f"frame_{t:03d}", "screen_hash": f"h_{t:04x}", "diff_pct": 11.2}, ensure_ascii=False, sort_keys=True)
            steps.append({
                "tool": tool_n,
                "args": {"ops": [{"action": "click", "x": 420, "y": 210 + t * 8}], "intent_text": f"Xử lý phiếu {t}"},
                "obs": obs,
                "gui_frame_b64": f"CTX_FRAME_V6_{t}",
                "effort_v60": eff_v60,
                "effort_v61": eff_v61,
            })
        else:
            eff_v60 = "medium" if (t == 1 or (t - 1) % 5 == 0) else "low"
            eff_v61 = "medium" if t == 1 else "low"  # Fixed steady effort after Turn 0 in v6.1 router!
            off = (t * 2_900) % max(1, len(vn) - 4_000)
            if t % 5 == 0:
                code = f"# /tmp/work/solver.py v{t}\nimport json\n# {vn[off : off + 1_600]}\n"
                steps.append({"tool": "write_file", "args": {"path": "/tmp/work/solver.py", "content": code}, "obs": f"Wrote {len(code)} bytes to /tmp/work/solver.py", "effort_v60": eff_v60, "effort_v61": eff_v61})
            else:
                obs = f"EXIT=0\nSTDOUT:\nKết quả trích xuất đợt {t}:\n{vn[off : off + 3_500]}"
                steps.append({"tool": "run_shell", "args": {"command": f"python3 /tmp/work/extract_batch.py --part {t}"}, "obs": obs, "effort_v60": eff_v60, "effort_v61": eff_v61})
    return sys_p, pin_v60, pin_v61, manifest.is_gui, steps


def simulate_v6_kv_fair(workload_name: str, policy: str, *, effort_affects_prefix: bool) -> dict[str, Any]:
    """Fair apples-to-apples KV simulation: real manifests, Zone 2 on BOTH arms, realistic 1K checkpoint, ZERO user->user."""
    sys_p, pin_v60, pin_v61, is_gui, steps = generate_workload_real(workload_name)
    tools = build_base_tools(is_gui)
    vn_ref = _load_real_vn_corpus_text(5_000)

    mem = MemoryAndLivelockPlane(window_turns=12, is_gui=is_gui)
    raw_history: list[dict[str, Any]] = []
    cache_tree: list[list[int]] = []
    comp_turns = 0
    ep_cnt = 0
    s1_masks = 0
    ep_text = ""
    tot_p = tot_c = 0

    for idx, st in enumerate(steps, 1):
        # Realistic growing Zone-2 state on BOTH v6.0 and v6.1!
        if idx % 3 == 0:
            mem.apply_delta({
                "confirmed_rules": [f"Quy tắc {idx}: kiểm tra chứng từ gốc và phụ lục mới nhất"],
                "items_status": {f"ITEM-{idx:03d}": "COMMITTED"} if is_gui else {},
                "extracted_files": {f"batch_{idx}": f"/tmp/work/extracted/b_{idx}.json"} if not is_gui else {},
            })

        eff = st["effort_v60"] if policy == "v60_baseline" else st["effort_v61"]

        if policy == "v60_baseline":
            msgs = mem.build_messages(system_prompt=sys_p, pinned_task_block=pin_v60, raw_history=raw_history)
            assert_no_adjacent_user_roles(msgs, context=f"exp3_v60:{workload_name}:t{idx}")
            toks = token_list_for_request(
                msgs, tools, sort_keys=False, reasoning_effort=eff, effort_affects_prefix=effort_affects_prefix
            )
        else:
            # v6.1 Dual-Optimum: real pin_v61 + realistic 1K checkpoint embedded in messages[1] (zero user->user!)
            # + 3,600c structure-aware ingestion cap + S1 batched observation masking (>=6K reclaimable)
            # + Zone 2 state merged cleanly (zero user->user!) + ephemeral GUI live frame tail.
            def _assemble_v61() -> list[dict[str, Any]]:
                pin_block = f"{pin_v61}\n\n{ep_text}" if ep_text else pin_v61
                out_m: list[dict[str, Any]] = [
                    {"role": "system", "content": sys_p},
                    {"role": "user", "content": pin_block},
                ]
                turns_all = []
                i = 0
                while i < len(raw_history):
                    g = [raw_history[i]]
                    i += 1
                    if g[0].get("role") == "assistant" and g[0].get("tool_calls"):
                        while i < len(raw_history) and raw_history[i].get("role") == "tool":
                            g.append(raw_history[i])
                            i += 1
                    turns_all.append(g)
                for g in turns_all[comp_turns:]:
                    out_m.extend(g)
                # Build trailing user content (ephemeral GUI live image + realistic Zone-2 delta state)
                # merged into messages[-1] if messages[-1] is already role="user" -> ZERO user->user!
                compact_st = {k: v for k, v in mem.state.items() if v}
                z2_text = (
                    f"### CURRENT DELTA STATE\n```json\n{_serialize_bounded_state(mem.state if is_gui else compact_st, MAX_ZONE2_STATE_CHARS)}\n```"
                    if (is_gui or compact_st)
                    else ""
                )
                if is_gui and idx > 1:
                    parts: list[dict[str, Any]] = [
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,LIVE_CTX_{idx - 1}"}},
                        {"type": "text", "text": f"Live frame {idx - 1}" + (f"\n\n{z2_text}" if z2_text else "")},
                    ]
                    if out_m[-1].get("role") == "user":
                        prev_c = out_m[-1]["content"]
                        out_m[-1]["content"] = ([{"type": "text", "text": prev_c}] if isinstance(prev_c, str) else list(prev_c)) + parts
                    else:
                        out_m.append({"role": "user", "content": parts})
                elif z2_text:
                    if out_m[-1].get("role") == "user":
                        out_m[-1]["content"] = f"{out_m[-1]['content']}\n\n{z2_text}"
                    else:
                        out_m.append({"role": "user", "content": z2_text})
                assert_no_adjacent_user_roles(out_m, context=f"exp3_v61:{workload_name}:t{idx}")
                return out_m

            msgs = _assemble_v61()
            toks = token_list_for_request(
                msgs, tools, sort_keys=True, reasoning_effort=eff, effort_affects_prefix=effort_affects_prefix
            )
            # S1 batched observation masking (input >= 16K & reclaimable >= 4K)
            if len(toks) >= 16_000:
                did_m, _ = mask_old_observations_batch(raw_history, keep_recent_turns=4, min_reclaim_tokens=4_000)
                if did_m:
                    s1_masks += 1
                    msgs = _assemble_v61()
                    toks = token_list_for_request(
                        msgs, tools, sort_keys=True, reasoning_effort=eff, effort_affects_prefix=effort_affects_prefix
                    )
            # S2 realistic ~1,000-token checkpoint compaction (input >= 32K)
            if len(toks) >= 32_000:
                n_total_turns = sum(1 for m in raw_history if m.get("role") == "assistant")
                if n_total_turns - comp_turns > 4:
                    comp_turns = n_total_turns - 4
                    ep_cnt += 1
                    ep_text = _build_realistic_checkpoint(comp_turns, mem.state, vn_ref)
                    msgs = _assemble_v61()
                    toks = token_list_for_request(
                        msgs, tools, sort_keys=True, reasoning_effort=eff, effort_affects_prefix=effort_affects_prefix
                    )

        lcp = max((block_lcp_tokens(p, toks) for p in cache_tree[-8:]), default=0)
        cache_tree.append(toks)
        tot_p += len(toks)
        tot_c += lcp

        tc_id = f"c{idx}"
        raw_history.append({
            "role": "assistant", "content": "",
            "tool_calls": [{"id": tc_id, "type": "function", "function": {"name": st["tool"], "arguments": json.dumps(st["args"], ensure_ascii=False, sort_keys=(policy != "v60_baseline"))}}],
        })
        ob = st["obs"]
        if policy != "v60_baseline" and len(ob) > 3_600:
            ob = ob[:2_400] + f"\n...[SAVED obs_{idx:03d}]...\n" + ob[-900:]
        if is_gui and policy != "v60_baseline":
            # Embed archived GUI frame summary inside tool observation -> NEVER creates user->user with live tail!
            ob = f"{ob}\n[GUI frame_{idx:03d} archived; hash=h_{idx:04x}; diff=11.2%]"
        raw_history.append({"role": "tool", "tool_call_id": tc_id, "content": ob})
        if is_gui and policy == "v60_baseline" and st.get("gui_frame_b64"):
            raw_history.append({"role": "user", "content": [{"type": "image_url", "image_url": {"url": f"data:image/png;base64,{st['gui_frame_b64']}"}}, {"type": "text", "text": f"Frame {idx}"}]})

    return {
        "policy": f"{policy}{'_effort_flips' if effort_affects_prefix else '_effort_neutral'}",
        "turns": len(steps),
        "total_prompt_tokens": tot_p,
        "cached_prefix_tokens": tot_c,
        "uncached_new_tokens": tot_p - tot_c,
        "kv_hit_rate_pct": round(100.0 * tot_c / max(1, tot_p), 2),
        "s1_batch_masks": s1_masks,
        "s2_epochs": ep_cnt,
    }


def run_exp3_kv_v6() -> dict[str, Any]:
    out = {}
    for wl in ("BIZ_HTTP_26T", "CLI_D3_30T", "GUI_HTTP_24T"):
        out[wl] = [
            simulate_v6_kv_fair(wl, "v60_baseline", effort_affects_prefix=False),
            simulate_v6_kv_fair(wl, "v60_baseline", effort_affects_prefix=True),
            simulate_v6_kv_fair(wl, "v61_dual_optimum", effort_affects_prefix=False),
            simulate_v6_kv_fair(wl, "v61_dual_optimum", effort_affects_prefix=True),
        ]
    return out


# ============================================================================
# EXP 4: GUI CRITIC MUTATING gui_notes + REALISTIC 300/1500 IMAGE WEIGHTS + FROZEN RUBRIC ARM
# ============================================================================
def run_exp4_subcalls_v6() -> dict[str, Any]:
    vn = _load_real_vn_corpus_text(30_000)
    policy_docs = {
        f"/app/files/quy_che_{i}.pdf": {"detected_dates": [f"2026-0{i}-15"], "text_preview": vn[(i * 4000) : (i * 4000) + 6_000]}
        for i in range(1, 5)
    }
    frozen_rubric = (
        "FROZEN GUI COMMIT RUBRIC (distilled once via v-swift):\n"
        + vn[:3_800]
    )
    instruction = "Đối chiếu toàn bộ hồ sơ thanh toán, áp dụng phụ lục mới nhất và duyệt/từ chối đúng phạm vi."
    critic_sys = "You are an independent, adversarial Stage 2 Pre-Commit Auditor (VNPT AI Track 2).\n" + vn[:1_400]
    solver_code = "import json\n" + vn[:3_500]

    # Batch critic Try 1 -> Try 2: old dynamic-first vs fixed static-first JSON key order.
    t1_old = {"sanity_warnings": ["report.json: 'total' is 0"], "instruction": instruction, "action_plan": {"summary": "Try 1"}, "solver_code": solver_code, "policy_docs": policy_docs}
    t2_old = {**t1_old, "sanity_warnings": [], "action_plan": {"summary": "Try 2 fixed"}}
    b1_old = token_list_for_request([{"role": "system", "content": critic_sys}, {"role": "user", "content": json.dumps(t1_old, ensure_ascii=False, indent=2)}])
    b2_old = token_list_for_request([{"role": "system", "content": critic_sys}, {"role": "user", "content": json.dumps(t2_old, ensure_ascii=False, indent=2)}])

    t1_new = {"instruction": instruction, "policy_docs": policy_docs, "sanity_warnings": ["report.json: 'total' is 0"], "action_plan": {"summary": "Try 1"}, "solver_code": solver_code}
    t2_new = {"instruction": instruction, "policy_docs": policy_docs, "sanity_warnings": [], "action_plan": {"summary": "Try 2 fixed"}, "solver_code": solver_code}
    b1_new = token_list_for_request([{"role": "system", "content": critic_sys}, {"role": "user", "content": json.dumps(t1_new, ensure_ascii=False, indent=2)}])
    b2_new = token_list_for_request([{"role": "system", "content": critic_sys}, {"role": "user", "content": json.dumps(t2_new, ensure_ascii=False, indent=2)}])

    # GUI critic: MUTATE gui_notes on every commit k! Weight CROP (300 tok) vs CTX (1,500 tok)!
    # Compare 4 arms:
    #  1) v60_images_first (raw policy_docs + images first)
    #  2) v61_buggy_gui_notes_in_static (raw policy_docs + mutating gui_notes in static -> shows cache bust!)
    #  3) v61_static_policy_gui_notes_dynamic (raw policy_docs static, mutating gui_notes dynamic -> good KV hit, still high raw TPD)
    #  4) v61_frozen_rubric_gui_notes_dynamic (<=2K-tok distilled rubric static, mutating gui_notes dynamic -> cuts BOTH raw v-pro TPD AND uncached tok!)
    gui_sys = "You are an independent pre-commit gate verifying an IRREVERSIBLE GUI click.\n" + vn[:800]
    results_gui: dict[str, Any] = {}
    for n_commits in (12, 24):
        arms = ("v60_images_first", "v61_buggy_gui_notes_in_static", "v61_raw_policy_notes_dynamic", "v61_frozen_rubric_notes_dynamic")
        totals = {a: 0 for a in arms}
        cached = {a: 0 for a in arms}
        prevs: dict[str, list[int]] = {a: [] for a in arms}
        gui_notes = "Ghi chú ban đầu: kiểm tra chữ ký giám đốc và dấu đỏ."
        for k in range(1, n_commits + 1):
            gui_notes += f"\n- Đã duyệt/kiểm tra PC-{k:03d} (trạng thái={k % 2})"
            intent = {"item_id": f"PC-{k:03d}", "target_xy": [820, 180 + k * 20]}
            crop_part = {"type": "image_url", "image_url": {"url": f"data:image/png;base64,CROP_{k}"}}
            ctx_part = {"type": "image_url", "image_url": {"url": f"data:image/png;base64,CTX_{k}"}}
            msgs_by_arm = {
                "v60_images_first": [
                    {"role": "system", "content": gui_sys},
                    {"role": "user", "content": [crop_part, ctx_part, {"type": "text", "text": json.dumps({"instruction": instruction, "gui_intent": intent, "policy_docs": policy_docs, "gui_notes": gui_notes}, ensure_ascii=False, indent=2)}]},
                ],
                "v61_buggy_gui_notes_in_static": [
                    {"role": "system", "content": gui_sys},
                    {"role": "user", "content": [{"type": "text", "text": json.dumps({"instruction": instruction, "policy_docs": policy_docs, "gui_notes": gui_notes}, ensure_ascii=False, sort_keys=True)}, {"type": "text", "text": json.dumps({"gui_intent": intent}, ensure_ascii=False, sort_keys=True)}, crop_part, ctx_part]},
                ],
                "v61_raw_policy_notes_dynamic": [
                    {"role": "system", "content": gui_sys},
                    {"role": "user", "content": [{"type": "text", "text": json.dumps({"instruction": instruction, "policy_docs": policy_docs}, ensure_ascii=False, sort_keys=True)}, {"type": "text", "text": json.dumps({"gui_intent": intent, "gui_notes": gui_notes}, ensure_ascii=False, sort_keys=True)}, crop_part, ctx_part]},
                ],
                "v61_frozen_rubric_notes_dynamic": [
                    {"role": "system", "content": gui_sys},
                    {"role": "user", "content": [{"type": "text", "text": json.dumps({"instruction": instruction, "gui_commit_rubric": frozen_rubric}, ensure_ascii=False, sort_keys=True)}, {"type": "text", "text": json.dumps({"gui_intent": intent, "gui_notes": gui_notes}, ensure_ascii=False, sort_keys=True)}, crop_part, ctx_part]},
                ],
            }
            for a, m_arm in msgs_by_arm.items():
                toks = token_list_for_request(m_arm, sort_keys=True)
                if prevs[a]:
                    cached[a] += block_lcp_tokens(prevs[a], toks)
                totals[a] += len(toks)
                prevs[a] = toks
        results_gui[f"gui_{n_commits}_commits"] = {
            a: {
                "raw_vpro_tokens": totals[a],
                "cached_tokens": cached[a],
                "uncached_tokens": totals[a] - cached[a],
                "kv_hit_pct": round(100.0 * cached[a] / max(1, totals[a]), 2),
                "raw_tpd_reduction_vs_v60_pct": round(100.0 * (1.0 - totals[a] / max(1, totals["v60_images_first"])), 1),
            }
            for a in arms
        }

    return {
        "batch_critic_retry": {
            "old_dynamic_first_try2_tokens": len(b2_old),
            "old_cached": block_lcp_tokens(b1_old, b2_old),
            "old_hit_pct": round(100.0 * block_lcp_tokens(b1_old, b2_old) / len(b2_old), 2),
            "fixed_static_first_try2_tokens": len(b2_new),
            "fixed_cached": block_lcp_tokens(b1_new, b2_new),
            "fixed_hit_pct": round(100.0 * block_lcp_tokens(b1_new, b2_new) / len(b2_new), 2),
        },
        **results_gui,
    }


# ============================================================================
# EXP 6: SYSTEM PROMPTS & DIRECT TOOL/HELPER INVARIANT CHECKS (NO SUBSTRING GREP!)
# ============================================================================
def run_exp6_prompts_and_tools_v6() -> dict[str, Any]:
    tools_cli = build_base_tools(False)
    tools_gui = build_base_tools(True)
    cli_names = {t["function"]["name"] for t in tools_cli}
    per_tool = [
        {"name": t["function"]["name"], "scope": "all" if t["function"]["name"] in cli_names else "gui_only", "bpe_tokens": bpe_tokens(json.dumps(t, ensure_ascii=False, sort_keys=True))}
        for t in tools_gui
    ]

    mem_src = (KIT_ROOT / "vnpt_harness" / "control_plane" / "memory.py").read_text(encoding="utf-8")
    agent_src = (KIT_ROOT / "vnpt_harness" / "agent.py").read_text(encoding="utf-8")
    submit_props = set(next(t["function"]["parameters"]["properties"] for t in tools_cli if t["function"]["name"] == "submit_action_plan"))
    batch_props = set(next(t["function"]["parameters"]["properties"] for t in tools_cli if t["function"]["name"] == "batch_inspect_documents"))

    return {
        "tools_cli_bpe_tokens": bpe_tokens(json.dumps(tools_cli, ensure_ascii=False, sort_keys=True)),
        "tools_gui_bpe_tokens": bpe_tokens(json.dumps(tools_gui, ensure_ascii=False, sort_keys=True)),
        "per_tool_breakdown": per_tool,
        "verified_invariants": {
            "stale_compile_policy_solver_removed": ("compile_policy_solver" not in mem_src),
            "parse_pages_3_to_5_ok": (parse_pages("3-5") == (3, 3)),
            "parse_pages_single_4_ok": (parse_pages("4") == (4, 1)),
            "duplicate_livelock_removed": ('obs = f"{obs}\\n\\n{alert}"' not in agent_src),
            "readback_urls_present": ("readback_urls" in submit_props),
            "batch_inspect_undocumented_args": sorted({"max_pages_per_pdf", "escalate_patterns"} - batch_props),
            "read_file_documented": ("read_file" in cli_names),
            "update_state_on_non_gui": ("update_state" in cli_names),
        },
    }


# ============================================================================
# EXP 7: GATEWAY-CALIBRATED TRAJECTORY REPLAY (AUTO-DISCOVERS v6.7/v6 JOBS + HONEST CALIBRATION)
# ============================================================================
def _discover_replay_trials() -> tuple[str, list[pathlib.Path]]:
    """Prefer live examples_v6_7_run* -> examples_v6_1_run* -> other v6 job dirs; else archived fallback."""
    jobs_dir = KIT_ROOT / "jobs"
    v67_trials: list[pathlib.Path] = []
    v61_trials: list[pathlib.Path] = []
    v6_trials: list[pathlib.Path] = []
    if jobs_dir.is_dir():
        for jdir in sorted(jobs_dir.iterdir()):
            if not jdir.is_dir():
                continue
            if jdir.name.startswith("examples_v6_7_run"):
                for tjson in sorted(jdir.glob("*/agent/trajectory.json")):
                    v67_trials.append(tjson.parent.parent)
            elif jdir.name.startswith("examples_v6_1_run"):
                for tjson in sorted(jdir.glob("*/agent/trajectory.json")):
                    v61_trials.append(tjson.parent.parent)
            elif any(tag in jdir.name for tag in ("v6_", "v6.", "pilot_v6")):
                for tjson in sorted(jdir.glob("*/agent/trajectory.json")):
                    v6_trials.append(tjson.parent.parent)
    if v67_trials:
        return "v6.7_live_examples_k3", v67_trials
    if v61_trials:
        return "v6.1_live_examples_k3", v61_trials
    if v6_trials:
        return "v6.0_live_jobs", v6_trials[:36]

    fallback = [
        jobs_dir / "p0_tier1_examples" / "d1.tra-cuu-doanh-so.s0001__LTyzauD",
        jobs_dir / "p0_tier1_examples" / "d2.tra-nhieu-ma.s0004__L9nt7Rf",
        jobs_dir / "p0_tier1_examples" / "d3.chuyen-du-lieu-cu.s0004__RfQkBC3",
        jobs_dir / "p0_tier1_examples" / "d4.tong-tien-hoa-don.s0008__F6BgLJi",
        jobs_dir / "p0_tier1_d5_d6_recheck" / "d5.xep-lich-phong-van.s0001__VPHVtEd",
        jobs_dir / "p0_tier1_d5_d6_recheck" / "d6.huy-doi-don.s0002__dwjqXYk",
    ]
    return "archived_local_fallback_no_v6_jobs_on_disk", [p for p in fallback if (p / "agent" / "trajectory.json").is_file()]


def _hydrate_manifest_from_trajectory(manifest: EnvManifest, steps: list[dict[str, Any]]) -> bool:
    """Hydrate live Stage-0 portal/API/mail sections from probe_and_route extra when persisted (v6.7+)."""
    hydrated = False
    for s in steps:
        extra = s.get("extra") if isinstance(s.get("extra"), dict) else {}
        if extra.get("stage") != "probe_and_route":
            continue
        if isinstance(extra.get("portal_map"), list):
            manifest.portal_map = list(extra["portal_map"])
            hydrated = True
        if isinstance(extra.get("spa_api_catalog"), dict):
            manifest.spa_api_catalog = dict(extra["spa_api_catalog"])
            hydrated = True
        if isinstance(extra.get("nav_pages"), list):
            manifest.nav_pages = list(extra["nav_pages"])
            hydrated = True
        if isinstance(extra.get("mail_inbox"), dict):
            manifest.mail_inbox = dict(extra["mail_inbox"])
            hydrated = True
        break
    return hydrated


def replay_single_trajectory_v67(
    td: dict[str, Any],
    *,
    task_name: str,
    instruction: str,
    manifest: EnvManifest,
) -> dict[str, Any]:
    """Replay a recorded trajectory honestly: separate subcalls, hydrate live probe fields, apply S1=12K/2.5K."""
    all_steps = td.get("steps", [])
    hydrated = _hydrate_manifest_from_trajectory(manifest, all_steps)
    route, cards = DecisionRouter(governor=BudgetAndTimeGovernor()).route_initial(instruction, manifest)
    sys_v6 = build_system_prompt(cards, manifest, route=route)
    pin_v6 = format_manifest_block(instruction, manifest)
    pin_v67 = format_manifest_block(instruction, manifest)
    tools = build_base_tools(manifest.is_gui)

    agent_steps = [s for s in all_steps if s.get("source") == "agent"]
    main_steps = [s for s in agent_steps if (s.get("extra") or {}).get("subcall") is not True]
    subcall_steps = [s for s in agent_steps if (s.get("extra") or {}).get("subcall") is True]

    recorded_main_prompt = sum(int((s.get("metrics") or {}).get("prompt_tokens") or 0) for s in main_steps)
    recorded_subcall_prompt = sum(int((s.get("metrics") or {}).get("prompt_tokens") or 0) for s in subcall_steps)
    recorded_prompt = recorded_main_prompt + recorded_subcall_prompt
    recorded_completion = sum(int((s.get("metrics") or {}).get("completion_tokens") or 0) for s in agent_steps)
    traj_ver = str((td.get("agent") or {}).get("version") or "unknown")

    mem_60 = MemoryAndLivelockPlane(window_turns=12, is_gui=manifest.is_gui)
    mem_67 = MemoryAndLivelockPlane(window_turns=12, is_gui=manifest.is_gui)
    hist_60: list[dict[str, Any]] = []
    hist_67: list[dict[str, Any]] = []
    prev_60: list[int] = []
    prev_67: list[int] = []
    t60_main_sum = c60_sum = t67_main_sum = c67_sum = 0
    s1_masks = 0

    for idx, step in enumerate(main_steps, 1):
        ctx_extra = ((step.get("extra") or {}).get("contextual")) or {}
        extra_notice = ctx_extra.get("extra_notice") if isinstance(ctx_extra, dict) else None

        m60 = mem_60.build_messages(
            system_prompt=sys_v6,
            pinned_task_block=pin_v6,
            raw_history=hist_60,
            extra_notice=extra_notice,
        )
        assert_no_adjacent_user_roles(m60, context=f"exp7_v60:{task_name}:t{idx}")
        t60 = token_list_for_request(m60, tools, sort_keys=False)

        m67 = mem_67.build_messages(
            system_prompt=sys_v6,
            pinned_task_block=pin_v67,
            raw_history=hist_67,
            extra_notice=extra_notice,
        )
        assert_no_adjacent_user_roles(m67, context=f"exp7_v67:{task_name}:t{idx}")
        t67 = token_list_for_request(m67, tools, sort_keys=True)
        if len(t67) >= 12_000:
            did_m, _ = mask_old_observations_batch(hist_67, keep_recent_turns=4, min_reclaim_tokens=2_500)
            if did_m:
                s1_masks += 1
                m67 = mem_67.build_messages(
                    system_prompt=sys_v6,
                    pinned_task_block=pin_v67,
                    raw_history=hist_67,
                    extra_notice=extra_notice,
                )
                t67 = token_list_for_request(m67, tools, sort_keys=True)
        if len(t67) >= 32_000 and mem_67.compact_to_recent(hist_67, keep_recent_turns=4):
            m67 = mem_67.build_messages(
                system_prompt=sys_v6,
                pinned_task_block=pin_v67,
                raw_history=hist_67,
                extra_notice=extra_notice,
            )
            t67 = token_list_for_request(m67, tools, sort_keys=True)

        if prev_60:
            c60_sum += block_lcp_tokens(prev_60, t60)
        if prev_67:
            c67_sum += block_lcp_tokens(prev_67, t67)
        t60_main_sum += len(t60)
        t67_main_sum += len(t67)
        prev_60, prev_67 = t60, t67

        tcs = step.get("tool_calls") or []
        obs_results = ((step.get("observation") or {}).get("results")) or []
        if tcs:
            api_tcs = [
                {
                    "id": tc.get("tool_call_id", f"c_{idx}_{i}"),
                    "type": "function",
                    "function": {
                        "name": tc.get("function_name", "run_shell"),
                        "arguments": json.dumps(tc.get("arguments") or {}, ensure_ascii=False, sort_keys=True),
                    },
                }
                for i, tc in enumerate(tcs)
            ]
            hist_60.append({"role": "assistant", "content": step.get("message") or "", "tool_calls": api_tcs})
            hist_67.append({"role": "assistant", "content": step.get("message") or "", "tool_calls": api_tcs})
            for i, tc in enumerate(api_tcs):
                fn_name = tc["function"]["name"]
                if fn_name == "update_state":
                    raw_args = tcs[i].get("arguments") if i < len(tcs) else {}
                    if isinstance(raw_args, dict):
                        mem_60.apply_delta(raw_args)
                        mem_67.apply_delta(raw_args)
                raw_obs = str(obs_results[i].get("content", "")) if i < len(obs_results) else ""
                if len(raw_obs) > MAX_INLINE_OBS_CHARS:
                    bm_stub = raw_obs[:1_800] + f"\n...[TRUNCATED: {len(raw_obs)} chars saved to bookmark]...\n" + raw_obs[-1_200:]
                    mem_60.state["bookmarks"][f"obs_{idx}_{i}"] = {"chars": len(raw_obs), "label": fn_name}
                    mem_67.state["bookmarks"][f"obs_{idx}_{i}"] = {"chars": len(raw_obs), "label": fn_name}
                else:
                    bm_stub = raw_obs
                hist_60.append({"role": "tool", "tool_call_id": tc["id"], "content": bm_stub})
                hist_67.append({"role": "tool", "tool_call_id": tc["id"], "content": bm_stub})
        else:
            hist_60.append({"role": "assistant", "content": step.get("message") or ""})
            hist_67.append({"role": "assistant", "content": step.get("message") or ""})

    sim_v67_total_prompt = t67_main_sum + recorded_subcall_prompt
    main_cal_err_pct = (
        round(100.0 * (t67_main_sum - recorded_main_prompt) / max(1, recorded_main_prompt), 2)
        if recorded_main_prompt
        else None
    )
    total_cal_err_pct = (
        round(100.0 * (sim_v67_total_prompt - recorded_prompt) / max(1, recorded_prompt), 2)
        if recorded_prompt
        else None
    )
    return {
        "task_id": task_name,
        "trajectory_agent_version": traj_ver,
        "topology": manifest.topology,
        "hydrated_live_probe": hydrated,
        "steps": len(agent_steps),
        "main_steps": len(main_steps),
        "subcall_steps": len(subcall_steps),
        "recorded_gateway_prompt_tokens": recorded_prompt,
        "recorded_main_prompt_tokens": recorded_main_prompt,
        "subcall_prompt_tokens": recorded_subcall_prompt,
        "recorded_gateway_completion_tokens": recorded_completion,
        "sim_v60_prompt_tok": t60_main_sum + recorded_subcall_prompt,
        "sim_v67_main_prompt_tok": t67_main_sum,
        "sim_v67_prompt_tok": sim_v67_total_prompt,
        "calibration_err_pct": main_cal_err_pct,
        "total_calibration_err_pct": total_cal_err_pct,
        "v60_uncached_tok": t60_main_sum - c60_sum,
        "v60_kv_hit_pct": round(100.0 * c60_sum / max(1, t60_main_sum), 2),
        "v67_uncached_tok": t67_main_sum - c67_sum,
        "v67_kv_hit_pct": round(100.0 * c67_sum / max(1, t67_main_sum), 2),
        "v67_s1_masks": s1_masks,
        "raw_prompt_reduction_pct": round(100.0 * (1.0 - t67_main_sum / max(1, t60_main_sum)), 2),
        "uncached_reduction_pct": round(100.0 * (1.0 - (t67_main_sum - c67_sum) / max(1, t60_main_sum - c60_sum)), 2),
    }


def run_exp7_replay_v6() -> dict[str, Any]:
    source_label, trials = _discover_replay_trials()
    replays = []
    for trial_dir in trials:
        tpath = trial_dir / "agent" / "trajectory.json"
        td = json.loads(tpath.read_text(encoding="utf-8"))
        task_name = trial_dir.name.split("__")[0]
        task_path = KIT_ROOT / "tasks" / "examples" / task_name
        if not task_path.is_dir():
            task_path = KIT_ROOT / "tasks" / "public" / task_name
        if not task_path.is_dir():
            continue

        instruction, manifest = reconstruct_task_manifest(task_path)
        replays.append(
            replay_single_trajectory_v67(
                td,
                task_name=task_name,
                instruction=instruction,
                manifest=manifest,
            )
        )
    return {"trajectory_source": source_label, "replays": replays}


def main() -> None:
    results = {
        "exp1_corpus_106_v6": run_exp1_corpus_v6(),
        "exp2_v6_guard_and_quota": run_exp2_v6_guard_and_quota(),
        "exp3_kv_cache_v6": run_exp3_kv_v6(),
        "exp4_subcalls_v6": run_exp4_subcalls_v6(),
        "exp6_prompts_and_tools_v6": run_exp6_prompts_and_tools_v6(),
        "exp7_replay_v6": run_exp7_replay_v6(),
    }
    out_json = pathlib.Path("/home/khanhteo1604/.gemini/antigravity/brain/bcecf5a1-479f-48ce-aaa4-f39be122d342/scratch/experiment_results_v6.json")
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote calibrated v6.1 results to {out_json} ({out_json.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
