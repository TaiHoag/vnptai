"""Self-contained helper scripts uploaded into container /tmp/work/."""

from __future__ import annotations

PROBE_SCRIPT = r'''#!/usr/bin/env python3
"""Zero-LLM Stage 1 environment prober (<2s): topology, inventory, SHA-256 baseline, capabilities."""
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path

WORK = Path("/tmp/work")
for sub in ("extracted", "bookmarks", "gui", "recalc", "solvers"):
    (WORK / sub).mkdir(parents=True, exist_ok=True)


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def check_cmd(name: str) -> bool:
    return shutil.which(name) is not None


def check_mod(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def check_gui_http() -> bool:
    tok_path = Path("/app/.gui_token")
    if tok_path.is_file():
        return True
    try:
        import urllib.request
        with urllib.request.urlopen("http://gui.local:8000/v1/screenshot", timeout=1.5):
            return True
    except Exception:
        return False


def check_gui_x11() -> bool:
    if Path("/tmp/.X11-unix/X99").exists():
        return True
    try:
        out = subprocess.check_output(["ps", "aux"], text=True, timeout=2)
        return "Xvfb" in out and ":99" in out
    except Exception:
        return False


def detect_hosts() -> list[str]:
    hosts = []
    etc_hosts = Path("/etc/hosts")
    if etc_hosts.is_file():
        txt = etc_hosts.read_text(encoding="utf-8", errors="ignore")
        for candidate in ("shop.local", "mail.local", "erp.local", "gui.local"):
            if candidate in txt:
                hosts.append(candidate)
    return sorted(set(hosts))


def inventory_dir(root: Path) -> tuple[list[dict], dict[str, str]]:
    items = []
    hashes = {}
    if not root.is_dir():
        return items, hashes
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = str(p)
        try:
            size = p.stat().st_size
            hashes[rel] = sha256_file(p)
        except OSError:
            continue
        entry = {"path": rel, "ext": p.suffix.lower(), "size": size}
        if entry["ext"] == ".xlsx" and check_mod("openpyxl"):
            try:
                import openpyxl, warnings
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
                    entry["sheets"] = wb.sheetnames
                    wb.close()
            except Exception:
                pass
        elif entry["ext"] in (".png", ".jpg", ".jpeg") and check_mod("PIL"):
            try:
                from PIL import Image
                with Image.open(p) as im:
                    entry["dimensions"] = [im.width, im.height]
            except Exception:
                pass
        elif entry["ext"] == ".pdf" and check_cmd("pdfinfo"):
            try:
                info = subprocess.check_output(["pdfinfo", rel], text=True, timeout=2, stderr=subprocess.DEVNULL)
                for ln in info.splitlines():
                    if ln.startswith("Pages:"):
                        entry["pages"] = int(ln.split(":", 1)[1].strip())
                        break
            except Exception:
                pass
        items.append(entry)
    return items, hashes


gui_http = check_gui_http()
gui_x11 = check_gui_x11()
hosts = detect_hosts()
has_session = Path("/app/.session").is_file()

if gui_http:
    topology = "GUI_HTTP"
elif gui_x11:
    topology = "GUI_X11"
elif has_session or any(h in hosts for h in ("shop.local", "mail.local", "erp.local")):
    topology = "BIZ_HTTP"
else:
    topology = "CLI_DATA"

def _extract_doc_text(p: Path) -> str:
    ext = p.suffix.lower()
    if ext == ".txt":
        try:
            return p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            return ""
    if ext == ".pdf":
        if check_cmd("pdftotext"):
            try:
                return subprocess.check_output(
                    ["pdftotext", "-layout", str(p), "-"],
                    text=True,
                    timeout=10,
                    stderr=subprocess.DEVNULL,
                )
            except Exception:
                pass
        if check_mod("pdfplumber"):
            try:
                import pdfplumber
                with pdfplumber.open(p) as pdf:
                    return "\n\n".join((pg.extract_text() or "") for pg in pdf.pages)
            except Exception:
                pass
    return ""


def extract_policy_docs(root: Path) -> tuple[dict[str, dict], list[dict]]:
    docs_map: dict[str, dict] = {}
    summary: list[dict] = []
    if not root.is_dir():
        return docs_map, summary

    total_map_chars = 0
    total_manifest_chars = 0
    extracted_dir = WORK / "extracted"
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in (".pdf", ".txt"):
            continue
        text = _extract_doc_text(p).strip()
        if not text:
            continue
        saved_path = extracted_dir / f"{p.stem}.txt"
        try:
            saved_path.write_text(text, encoding="utf-8")
        except OSError:
            pass

        map_budget = max(0, 30_000 - total_map_chars)
        map_preview = text[: min(12_000, map_budget)]
        total_map_chars += len(map_preview)
        docs_map[str(p)] = {
            "saved_path": str(saved_path),
            "total_chars": len(text),
            "text_preview": map_preview,
        }

        manifest_budget = max(0, 14_000 - total_manifest_chars)
        manifest_preview = text[: min(6_000, manifest_budget)]
        total_manifest_chars += len(manifest_preview)
        summary.append({
            "path": str(p),
            "saved_path": str(saved_path),
            "total_chars": len(text),
            "truncated": len(text) > len(manifest_preview),
            "preview": manifest_preview,
        })
    return docs_map, summary


# Back up auth session/token files immediately so accidental curl -c cannot destroy them.
for _tok_name in (".session", ".gui_token"):
    _src = Path("/app") / _tok_name
    if _src.is_file():
        try:
            _data = _src.read_bytes()
            if _data.strip():
                (WORK / f"{_tok_name}.bak").write_bytes(_data)
        except OSError:
            pass

def dump_xlsx_stdlib(path: Path) -> dict:
    """Stdlib-only XLSX reader resolving r:id -> rels -> worksheet XML + rich-text sharedStrings."""
    import posixpath
    import xml.etree.ElementTree as ET
    import zipfile

    out: dict = {"path": str(path), "sheets": {}}
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = set(zf.namelist())
            shared: list[str] = []
            if "xl/sharedStrings.xml" in names:
                sroot = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                for si in sroot.iter():
                    if si.tag.endswith("}si") or si.tag == "si":
                        parts = []
                        for t in si.iter():
                            if t.tag.endswith("}t") or t.tag == "t":
                                if t.text:
                                    parts.append(t.text)
                        shared.append("".join(parts))

            rels: dict[str, str] = {}
            if "xl/_rels/workbook.xml.rels" in names:
                rroot = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
                for rel in rroot.iter():
                    if rel.tag.endswith("}Relationship") or rel.tag == "Relationship":
                        rid = rel.attrib.get("Id", "")
                        tgt = rel.attrib.get("Target", "")
                        if rid and tgt:
                            if tgt.startswith("/"):
                                norm = tgt.lstrip("/")
                            elif tgt.startswith("xl/"):
                                norm = tgt
                            else:
                                norm = posixpath.normpath(posixpath.join("xl", tgt))
                            rels[rid] = norm

            wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
            rid_ns_key = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
            for elem in wb_root.iter():
                if not (elem.tag.endswith("}sheet") or elem.tag == "sheet"):
                    continue
                sname = elem.attrib.get("name", "")
                rid = elem.attrib.get(rid_ns_key) or elem.attrib.get("r:id") or ""
                target = rels.get(rid, "")
                if not sname or target not in names:
                    continue
                ws_root = ET.fromstring(zf.read(target))
                rows_out: list[dict] = []
                for row in ws_root.iter():
                    if not (row.tag.endswith("}row") or row.tag == "row"):
                        continue
                    rnum = int(row.attrib.get("r", "0") or 0)
                    cells: dict[str, object] = {}
                    for c in row:
                        if not (c.tag.endswith("}c") or c.tag == "c"):
                            continue
                        coord = c.attrib.get("r", "")
                        ctype = c.attrib.get("t", "")
                        val = None
                        formula = None
                        for child in c:
                            tag = child.tag.rsplit("}", 1)[-1]
                            if tag == "v" and child.text is not None:
                                if ctype == "s":
                                    try:
                                        idx = int(child.text)
                                        val = shared[idx] if 0 <= idx < len(shared) else child.text
                                    except ValueError:
                                        val = child.text
                                elif ctype == "b":
                                    val = child.text == "1"
                                else:
                                    val = child.text
                            elif tag == "is":
                                val = "".join(t.text or "" for t in child.iter() if t.tag.endswith("}t") or t.tag == "t")
                            elif tag == "f" and child.text:
                                formula = child.text
                        if coord and (val is not None or formula is not None):
                            cells[coord] = {"v": val, "f": formula} if formula else val
                    if cells:
                        rows_out.append({"row": rnum, "cells": cells})
                out["sheets"][sname] = rows_out
    except Exception as exc:
        out["error"] = str(exc)
    return out


def extract_xlsx_docs(root: Path) -> list[dict]:
    summary: list[dict] = []
    if not root.is_dir():
        return summary
    total_chars = 0
    extracted_dir = WORK / "extracted"
    for p in sorted(root.rglob("*.xlsx")):
        if not p.is_file():
            continue
        data = dump_xlsx_stdlib(p)
        saved_path = extracted_dir / f"{p.stem}.xlsx.json"
        try:
            saved_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass
        compact_str = json.dumps(data.get("sheets", {}), ensure_ascii=False)
        rem = max(0, 4_000 - total_chars)
        preview = compact_str[:rem]
        total_chars += len(preview)
        summary.append({
            "path": str(p),
            "saved_path": str(saved_path),
            "sheets": list(data.get("sheets", {}).keys()),
            "total_chars": len(compact_str),
            "truncated": len(compact_str) > len(preview),
            "preview": preview,
        })
    return summary


files_items, files_hashes = inventory_dir(Path("/app/files"))
legacy_items, legacy_hashes = inventory_dir(Path("/app/du_lieu_cu"))
all_hashes = {**files_hashes, **legacy_hashes}
policy_docs_map, policy_docs_summary = extract_policy_docs(Path("/app/files"))
xlsx_docs_summary = extract_xlsx_docs(Path("/app/files"))

(WORK / ".input_hashes.json").write_text(
    json.dumps(all_hashes, ensure_ascii=False, indent=2), encoding="utf-8"
)
(WORK / "policy_docs.json").write_text(
    json.dumps(policy_docs_map, ensure_ascii=False, indent=2), encoding="utf-8"
)

output_dir = Path("/app/output")
existing_outputs = (
    sorted(str(p) for p in output_dir.rglob("*") if p.is_file())
    if output_dir.is_dir()
    else []
)

manifest = {
    "topology": topology,
    "gui_http": gui_http,
    "gui_x11": gui_x11,
    "has_session_cookie": has_session,
    "hosts": hosts,
    "input_files": files_items + legacy_items,
    "input_hash_count": len(all_hashes),
    "existing_outputs": existing_outputs,
    "policy_docs": policy_docs_summary,
    "xlsx_docs": xlsx_docs_summary,
    "capabilities": {
        "python": {
            m: check_mod(m)
            for m in ("openpyxl", "pandas", "pdfplumber", "pypdf", "fitz", "PIL", "pytesseract", "cv2", "bs4")
        },
        "cli": {
            c: check_cmd(c)
            for c in ("pdftotext", "pdftoppm", "pdfinfo", "libreoffice", "soffice", "xdotool", "import", "curl", "tesseract", "unzip")
        },
    },
}

(WORK / "env_manifest.json").write_text(
    json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
)
print(json.dumps(manifest, ensure_ascii=False))
'''

EXTRACT_HELPERS_SCRIPT = r'''#!/usr/bin/env python3
"""Read-only extraction helpers: image crop/encode to base64 and PDF text dump."""
import argparse
import base64
import io
import json
import subprocess
from pathlib import Path


def cmd_image(args: argparse.Namespace) -> None:
    path = Path(args.path)
    if not path.is_file():
        print(json.dumps({"error": f"File not found: {path}"}))
        return
    try:
        from PIL import Image
    except ImportError:
        raw = path.read_bytes()
        mime = "image/jpeg" if path.suffix.lower() in (".jpg", ".jpeg") else "image/png"
        print(json.dumps({
            "path": str(path),
            "mime": mime,
            "b64": base64.b64encode(raw).decode("ascii"),
            "cropped": False,
        }))
        return

    with Image.open(path) as im:
        im = im.convert("RGB")
        orig_w, orig_h = im.width, im.height
        cropped = False
        box = None
        if args.box:
            parts = [int(x.strip()) for x in args.box.split(",")]
            if len(parts) == 4:
                x1, y1, x2, y2 = parts
                x1, y1 = max(0, x1), max(0, y1)
                x2, y2 = min(orig_w, x2), min(orig_h, y2)
                if x2 > x1 and y2 > y1:
                    im = im.crop((x1, y1, x2, y2))
                    cropped = True
                    box = [x1, y1, x2, y2]

        max_side = args.max_side
        if max(im.width, im.height) > max_side:
            scale = max_side / max(im.width, im.height)
            im = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.LANCZOS)

        buf = io.BytesIO()
        im.save(buf, format="PNG")
        print(json.dumps({
            "path": str(path),
            "orig_width": orig_w,
            "orig_height": orig_h,
            "width": im.width,
            "height": im.height,
            "cropped": cropped,
            "box": box,
            "mime": "image/png",
            "b64": base64.b64encode(buf.getvalue()).decode("ascii"),
        }))


def cmd_pdf_text(args: argparse.Namespace) -> None:
    path = Path(args.path)
    if not path.is_file():
        print(json.dumps({"error": f"File not found: {path}"}))
        return
    try:
        out = subprocess.check_output(["pdftotext", "-layout", str(path), "-"], text=True, timeout=30)
        print(out)
        return
    except Exception:
        pass
    try:
        import pdfplumber
        with pdfplumber.open(path) as pdf:
            pages = [f"=== PAGE {i+1} ===\n" + (pg.extract_text() or "") for i, pg in enumerate(pdf.pages)]
            print("\n\n".join(pages))
            return
    except Exception as exc:
        print(f"ERROR extracting PDF text: {exc}")


def cmd_xlsx_dump(args: argparse.Namespace) -> None:
    import posixpath
    import xml.etree.ElementTree as ET
    import zipfile

    path = Path(args.path)
    if not path.is_file():
        print(json.dumps({"error": f"File not found: {path}"}))
        return
    out: dict = {"path": str(path), "sheets": {}}
    with zipfile.ZipFile(path, "r") as zf:
        names = set(zf.namelist())
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            sroot = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in sroot.iter():
                if si.tag.endswith("}si") or si.tag == "si":
                    shared.append("".join(t.text or "" for t in si.iter() if t.tag.endswith("}t") or t.tag == "t"))
        rels: dict[str, str] = {}
        if "xl/_rels/workbook.xml.rels" in names:
            rroot = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
            for rel in rroot.iter():
                if rel.tag.endswith("}Relationship") or rel.tag == "Relationship":
                    rid = rel.attrib.get("Id", "")
                    tgt = rel.attrib.get("Target", "")
                    if rid and tgt:
                        norm = tgt.lstrip("/") if tgt.startswith("/") else (tgt if tgt.startswith("xl/") else posixpath.normpath(posixpath.join("xl", tgt)))
                        rels[rid] = norm
        wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
        rid_ns_key = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
        for elem in wb_root.iter():
            if not (elem.tag.endswith("}sheet") or elem.tag == "sheet"):
                continue
            sname = elem.attrib.get("name", "")
            rid = elem.attrib.get(rid_ns_key) or elem.attrib.get("r:id") or ""
            target = rels.get(rid, "")
            if not sname or target not in names:
                continue
            ws_root = ET.fromstring(zf.read(target))
            rows_out = []
            for row in ws_root.iter():
                if not (row.tag.endswith("}row") or row.tag == "row"):
                    continue
                rnum = int(row.attrib.get("r", "0") or 0)
                cells = {}
                for c in row:
                    if not (c.tag.endswith("}c") or c.tag == "c"):
                        continue
                    coord = c.attrib.get("r", "")
                    ctype = c.attrib.get("t", "")
                    val = None
                    formula = None
                    for child in c:
                        tag = child.tag.rsplit("}", 1)[-1]
                        if tag == "v" and child.text is not None:
                            if ctype == "s":
                                try:
                                    idx = int(child.text)
                                    val = shared[idx] if 0 <= idx < len(shared) else child.text
                                except ValueError:
                                    val = child.text
                            elif ctype == "b":
                                val = child.text == "1"
                            else:
                                val = child.text
                        elif tag == "is":
                            val = "".join(t.text or "" for t in child.iter() if t.tag.endswith("}t") or t.tag == "t")
                        elif tag == "f" and child.text:
                            formula = child.text
                    if coord and (val is not None or formula is not None):
                        cells[coord] = {"v": val, "f": formula} if formula else val
                if cells:
                    rows_out.append({"row": rnum, "cells": cells})
            out["sheets"][sname] = rows_out
    print(json.dumps(out, ensure_ascii=False, indent=2))


def cmd_html_text(args: argparse.Namespace) -> None:
    from html.parser import HTMLParser

    class _Stripper(HTMLParser):
        def __init__(self) -> None:
            super().__init__()
            self.skip = False
            self.parts: list[str] = []

        def handle_starttag(self, tag: str, attrs) -> None:
            if tag in ("script", "style"):
                self.skip = True
            elif tag in ("tr", "p", "div", "br", "h1", "h2", "h3", "li", "pre"):
                self.parts.append("\n")
            elif tag in ("td", "th"):
                self.parts.append(" | ")

        def handle_endtag(self, tag: str) -> None:
            if tag in ("script", "style"):
                self.skip = False

        def handle_data(self, data: str) -> None:
            if not self.skip:
                self.parts.append(data)

    raw = Path(args.path).read_text(encoding="utf-8", errors="replace")
    st = _Stripper()
    st.feed(raw)
    lines = [" ".join(ln.split()) for ln in "".join(st.parts).splitlines()]
    print("\n".join(ln for ln in lines if ln))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    im = sub.add_parser("image")
    im.add_argument("path")
    im.add_argument("--box", default="")
    im.add_argument("--max-side", type=int, default=1600)
    im.set_defaults(func=cmd_image)

    pdf = sub.add_parser("pdf-text")
    pdf.add_argument("path")
    pdf.set_defaults(func=cmd_pdf_text)

    xl = sub.add_parser("xlsx-dump")
    xl.add_argument("path")
    xl.set_defaults(func=cmd_xlsx_dump)

    ht = sub.add_parser("html-text")
    ht.add_argument("path")
    ht.set_defaults(func=cmd_html_text)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
'''

GUI_DRIVER_SCRIPT = r'''#!/usr/bin/env python3
"""Unified GUI driver abstracting gui.local:8000 HTTP API and DISPLAY=:99 X11 (xdotool + import)."""
import argparse
import base64
import hashlib
import io
import json
import os
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path

GUI_DIR = Path("/tmp/work/gui")
GUI_DIR.mkdir(parents=True, exist_ok=True)
META_FILE = GUI_DIR / "meta.json"


def _load_meta() -> dict:
    if META_FILE.is_file():
        try:
            return json.loads(META_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"seq": 0, "last_raw": None}


def _save_meta(meta: dict) -> None:
    META_FILE.write_text(json.dumps(meta), encoding="utf-8")


def _detect_mode() -> str:
    if Path("/app/.gui_token").is_file():
        return "http"
    return "x11"


def _http_token() -> str:
    return Path("/app/.gui_token").read_text(encoding="utf-8").strip()


def _capture_raw_bytes(mode: str) -> bytes:
    if mode == "http":
        req = urllib.request.Request(
            "http://gui.local:8000/v1/screenshot",
            headers={"Authorization": f"Bearer {_http_token()}"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.read()
    # X11 mode: recover Xvfb if missing
    env = {**os.environ, "DISPLAY": os.environ.get("DISPLAY", ":99")}
    if not Path("/tmp/.X11-unix/X99").exists():
        subprocess.Popen(
            ["Xvfb", ":99", "-screen", "0", "1280x800x24", "-nolisten", "tcp"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        time.sleep(1.5)
    out_path = GUI_DIR / "_tmp_x11.png"
    if shutil.which("import"):
        subprocess.check_call(["import", "-window", "root", str(out_path)], env=env, timeout=10)
        return out_path.read_bytes()
    if shutil.which("scrot"):
        subprocess.check_call(["scrot", "-o", str(out_path)], env=env, timeout=10)
        return out_path.read_bytes()
    raise RuntimeError("No X11 screenshot tool (import/scrot) available")


def _compute_diff(prev_path: Path | None, cur_bytes: bytes) -> tuple[float, list[int] | None]:
    if prev_path is None or not prev_path.is_file():
        return 100.0, None
    try:
        from PIL import Image, ImageChops
        with Image.open(prev_path) as p_im, Image.open(io.BytesIO(cur_bytes)) as c_im:
            p_rgb = p_im.convert("RGB")
            c_rgb = c_im.convert("RGB")
            if p_rgb.size != c_rgb.size:
                return 100.0, [0, 0, c_rgb.width, c_rgb.height]
            diff = ImageChops.difference(p_rgb, c_rgb)
            bbox = diff.getbbox()
            if bbox is None:
                return 0.0, None
            gray = diff.convert("L")
            hist = gray.histogram()
            total = sum(hist) or 1
            changed = sum(hist[8:])
            pct = round((changed / total) * 100.0, 2)
            return pct, list(bbox)
    except Exception:
        prev_bytes = prev_path.read_bytes()
        return (0.0 if prev_bytes == cur_bytes else 100.0), None


def _draw_ruler(raw_bytes: bytes, step: int = 100) -> tuple[bytes, int, int]:
    try:
        from PIL import Image, ImageDraw
        with Image.open(io.BytesIO(raw_bytes)) as im:
            rgb = im.convert("RGB")
            w, h = rgb.width, rgb.height
            draw = ImageDraw.Draw(rgb, "RGBA")
            for x in range(0, w, step):
                draw.line([(x, 0), (x, h)], fill=(255, 0, 0, 55), width=1)
                draw.rectangle([x + 1, 0, x + 36, 14], fill=(0, 0, 0, 170))
                draw.text((x + 3, 2), str(x), fill=(255, 255, 0, 255))
            for y in range(0, h, step):
                draw.line([(0, y), (w, y)], fill=(0, 120, 255, 55), width=1)
                draw.rectangle([0, y + 1, 36, y + 14], fill=(0, 0, 0, 170))
                draw.text((3, y + 2), str(y), fill=(0, 255, 255, 255))
            buf = io.BytesIO()
            rgb.save(buf, format="PNG")
            return buf.getvalue(), w, h
    except Exception:
        return raw_bytes, 0, 0


def _ocr_boxes(raw_bytes: bytes) -> list[dict]:
    try:
        import pytesseract
        from PIL import Image
        with Image.open(io.BytesIO(raw_bytes)) as im:
            data = pytesseract.image_to_data(im, output_type=pytesseract.Output.DICT)
        boxes = []
        n = len(data.get("text", []))
        for i in range(n):
            txt = (data["text"][i] or "").strip()
            conf = float(data["conf"][i]) if str(data["conf"][i]).replace("-", "").isdigit() else -1
            if txt and conf >= 45:
                x, y, w, h = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
                boxes.append({
                    "text": txt[:60],
                    "bbox": [x, y, x + w, y + h],
                    "center": [x + w // 2, y + h // 2],
                })
        return boxes[:60]
    except Exception:
        return []


def do_capture(mode: str, include_b64: bool = True) -> dict:
    meta = _load_meta()
    raw_bytes = _capture_raw_bytes(mode)
    screen_hash = hashlib.sha256(raw_bytes).hexdigest()[:16]
    prev_path = Path(meta["last_raw"]) if meta.get("last_raw") else None
    diff_pct, changed_bbox = _compute_diff(prev_path, raw_bytes)

    meta["seq"] = int(meta.get("seq", 0)) + 1
    frame_id = f"frame_{meta['seq']:03d}"
    raw_path = GUI_DIR / f"{frame_id}.png"
    raw_path.write_bytes(raw_bytes)
    meta["last_raw"] = str(raw_path)
    _save_meta(meta)

    ann_bytes, w, h = _draw_ruler(raw_bytes, step=100)
    ann_path = GUI_DIR / f"annotated_{meta['seq']:03d}.png"
    ann_path.write_bytes(ann_bytes)
    ocr = _ocr_boxes(raw_bytes)

    result = {
        "mode": mode,
        "frame_id": frame_id,
        "width": w,
        "height": h,
        "screen_hash": screen_hash,
        "diff_pct": diff_pct,
        "changed_bbox": changed_bbox,
        "raw_path": str(raw_path),
        "annotated_path": str(ann_path),
        "ocr_boxes": ocr,
    }
    if include_b64:
        result["annotated_b64"] = base64.b64encode(ann_bytes).decode("ascii")
    return result


def do_crop(box_str: str) -> dict:
    meta = _load_meta()
    if not meta.get("last_raw") or not Path(meta["last_raw"]).is_file():
        return {"error": "No captured frame yet; call capture first."}
    parts = [int(x.strip()) for x in box_str.split(",")]
    if len(parts) != 4:
        return {"error": f"Invalid box: {box_str}"}
    x1, y1, x2, y2 = parts
    from PIL import Image, ImageDraw
    with Image.open(meta["last_raw"]) as im:
        rgb = im.convert("RGB")
        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(rgb.width, x2), min(rgb.height, y2)
        crop = rgb.crop((x1, y1, x2, y2))
        cw, ch = crop.width, crop.height
        # Draw absolute coordinate ruler (25px ticks) so grounder reads true screen coords.
        draw = ImageDraw.Draw(crop, "RGBA")
        step = 25 if max(cw, ch) <= 450 else 50
        for lx in range(0, cw, step):
            abs_x = x1 + lx
            draw.line([(lx, 0), (lx, ch)], fill=(255, 0, 0, 50), width=1)
            draw.text((lx + 2, 1), str(abs_x), fill=(255, 255, 0, 255))
        for ly in range(0, ch, step):
            abs_y = y1 + ly
            draw.line([(0, ly), (cw, ly)], fill=(0, 120, 255, 50), width=1)
            draw.text((2, ly + 1), str(abs_y), fill=(0, 255, 255, 255))
        buf = io.BytesIO()
        crop.save(buf, format="PNG")
    out_path = GUI_DIR / f"crop_{x1}_{y1}_{x2}_{y2}.png"
    out_path.write_bytes(buf.getvalue())
    return {
        "box": [x1, y1, x2, y2],
        "width": cw,
        "height": ch,
        "crop_path": str(out_path),
        "crop_b64": base64.b64encode(buf.getvalue()).decode("ascii"),
    }


def _dispatch_http_op(op: dict) -> dict:
    data = json.dumps(op).encode("utf-8")
    req = urllib.request.Request(
        "http://gui.local:8000/v1/action",
        data=data,
        headers={
            "Authorization": f"Bearer {_http_token()}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return {"status": resp.status, "body": resp.read().decode("utf-8", errors="replace")[:500]}


def _dispatch_x11_op(op: dict) -> dict:
    env = {**os.environ, "DISPLAY": os.environ.get("DISPLAY", ":99")}
    kind = op.get("action") or op.get("type")
    if kind == "click":
        subprocess.check_call(["xdotool", "mousemove", str(int(op["x"])), str(int(op["y"])), "click", "1"], env=env, timeout=10)
    elif kind == "double_click":
        subprocess.check_call(["xdotool", "mousemove", str(int(op["x"])), str(int(op["y"])), "click", "--repeat", "2", "1"], env=env, timeout=10)
    elif kind == "right_click":
        subprocess.check_call(["xdotool", "mousemove", str(int(op["x"])), str(int(op["y"])), "click", "3"], env=env, timeout=10)
    elif kind == "drag":
        subprocess.check_call([
            "xdotool", "mousemove", str(int(op["x1"])), str(int(op["y1"])),
            "mousedown", "1",
            "mousemove", str(int(op["x2"])), str(int(op["y2"])),
            "mouseup", "1",
        ], env=env, timeout=10)
    elif kind == "type":
        subprocess.check_call(["xdotool", "type", "--clearmodifiers", "--delay", "15", str(op.get("text", ""))], env=env, timeout=15)
    elif kind == "key":
        key = str(op.get("key", ""))
        key_map = {"enter": "Return", "esc": "Escape", "backspace": "BackSpace", "tab": "Tab", "space": "space"}
        key = key_map.get(key.lower(), key)
        subprocess.check_call(["xdotool", "key", "--clearmodifiers", key], env=env, timeout=10)
    elif kind == "scroll":
        if "x" in op and "y" in op:
            subprocess.check_call(["xdotool", "mousemove", str(int(op["x"])), str(int(op["y"]))], env=env, timeout=5)
        dy = int(op.get("dy", op.get("amount", -3)))
        btn = "4" if dy > 0 else "5"
        clicks = str(max(1, min(10, abs(dy))))
        subprocess.check_call(["xdotool", "click", "--repeat", clicks, btn], env=env, timeout=10)
    elif kind == "wait":
        time.sleep(min(5.0, float(op.get("seconds", 0.5))))
    else:
        return {"error": f"Unknown X11 op: {kind}"}
    return {"ok": True, "op": kind}


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    cap = sub.add_parser("capture")
    cap.add_argument("--no-b64", action="store_true")
    crp = sub.add_parser("crop")
    crp.add_argument("--box", required=True)
    act = sub.add_parser("act")
    act.add_argument("--ops-json", required=True)
    args = ap.parse_args()

    mode = _detect_mode()
    if args.cmd == "capture":
        print(json.dumps(do_capture(mode, include_b64=not args.no_b64)))
    elif args.cmd == "crop":
        print(json.dumps(do_crop(args.box)))
    elif args.cmd == "act":
        ops = json.loads(args.ops_json)
        if isinstance(ops, dict):
            ops = [ops]
        dispatched = []
        for op in ops:
            if mode == "http":
                dispatched.append(_dispatch_http_op(op))
            else:
                dispatched.append(_dispatch_x11_op(op))
            time.sleep(0.15)
        time.sleep(0.35)
        after = do_capture(mode, include_b64=True)
        after["dispatched"] = dispatched
        print(json.dumps(after))


if __name__ == "__main__":
    main()
'''

POST_AUDIT_SCRIPT = r'''#!/usr/bin/env python3
"""Deterministic Stage 6 post-audit + early SHA-256 input-intact checker."""
import argparse
import csv
import hashlib
import json
import shutil
import subprocess
import warnings
from pathlib import Path

HASH_FILE = Path("/tmp/work/.input_hashes.json")
RECALC_DIR = Path("/tmp/work/recalc")
ERROR_TOKENS = ("#REF!", "#NAME?", "#VALUE!", "#N/A", "#DIV/0!", "#NUM!", "Err:")


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def check_inputs_intact() -> tuple[bool, list[str]]:
    issues = []
    if not HASH_FILE.is_file():
        return True, []
    expected = json.loads(HASH_FILE.read_text(encoding="utf-8"))
    current = {}
    for root in (Path("/app/files"), Path("/app/du_lieu_cu")):
        if not root.is_dir():
            continue
        for p in sorted(root.rglob("*")):
            if p.is_file():
                current[str(p)] = sha256_file(p)
    for path, want_hash in sorted(expected.items()):
        got_hash = current.get(path)
        if got_hash is None:
            issues.append(f"INPUT_DELETED: {path}")
        elif got_hash != want_hash:
            issues.append(f"INPUT_MODIFIED: {path}")
    for path in sorted(current.keys() - expected.keys()):
        issues.append(f"INPUT_ADDED: {path}")
    return len(issues) == 0, issues


def _xlsx_sheet_names_stdlib(path: Path) -> list[str] | None:
    import xml.etree.ElementTree as ET
    import zipfile
    try:
        with zipfile.ZipFile(path, "r") as zf:
            xml_bytes = zf.read("xl/workbook.xml")
        root = ET.fromstring(xml_bytes)
        sheets = []
        for elem in root.iter():
            if elem.tag.endswith("}sheet") or elem.tag == "sheet":
                name = elem.attrib.get("name")
                if name:
                    sheets.append(name)
        return sheets
    except Exception:
        return None


def _xlsx_formula_errors_stdlib(path: Path) -> list[str]:
    import xml.etree.ElementTree as ET
    import zipfile
    errs = []
    try:
        with zipfile.ZipFile(path, "r") as zf:
            sheet_files = sorted(n for n in zf.namelist() if n.startswith("xl/worksheets/") and n.endswith(".xml"))
            for sf in sheet_files:
                root = ET.fromstring(zf.read(sf))
                for elem in root.iter():
                    if (elem.tag.endswith("}c") or elem.tag == "c") and elem.attrib.get("t") == "e":
                        ref = elem.attrib.get("r", "?")
                        val = ""
                        for child in elem:
                            if child.tag.endswith("}v") or child.tag == "v":
                                val = child.text or ""
                        errs.append(f"XLSX_FORMULA_ERROR: {path.name}!{sf}!{ref}={val!r}")
                        if len(errs) >= 15:
                            return errs
    except Exception as exc:
        errs.append(f"XLSX_CORRUPT: {path.name}: {exc}")
    return errs


def audit_xlsx(path: Path) -> list[str]:
    issues = []
    # 1. Verify sheet names match input workbook (works with OR without openpyxl!)
    out_sheets = _xlsx_sheet_names_stdlib(path)
    if out_sheets is None:
        return [f"XLSX_CORRUPT: {path}: cannot read xl/workbook.xml"]

    inp_match = Path("/app/files") / path.name
    if inp_match.is_file():
        in_sheets = _xlsx_sheet_names_stdlib(inp_match)
        if in_sheets is not None and out_sheets != in_sheets:
            issues.append(f"XLSX_SHEETS_CHANGED: {path.name} got={out_sheets} expected={in_sheets}")

    # 2. Recalculate via LibreOffice if available.
    lo = shutil.which("libreoffice") or shutil.which("soffice")
    check_path = path
    if lo:
        RECALC_DIR.mkdir(parents=True, exist_ok=True)
        try:
            subprocess.check_call(
                [lo, "--headless", "--convert-to", "xlsx", "--outdir", str(RECALC_DIR), str(path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=45,
            )
            recalc = RECALC_DIR / path.name
            if recalc.is_file():
                check_path = recalc
        except Exception as exc:
            issues.append(f"LIBREOFFICE_RECALC_FAILED: {path.name}: {exc}")

    # 3. Check formula errors (openpyxl if present, else stdlib XML fallback).
    try:
        import openpyxl
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            wb_val = openpyxl.load_workbook(check_path, data_only=True)
            for sname in wb_val.sheetnames:
                ws = wb_val[sname]
                for row in ws.iter_rows():
                    for cell in row:
                        v = cell.value
                        if isinstance(v, str) and any(v.startswith(tok) for tok in ERROR_TOKENS):
                            issues.append(f"XLSX_FORMULA_ERROR: {path.name}!{sname}!{cell.coordinate}={v!r}")
                            if len(issues) >= 15:
                                wb_val.close()
                                return issues
            wb_val.close()
    except ImportError:
        issues.extend(_xlsx_formula_errors_stdlib(check_path))
    except Exception as exc:
        issues.append(f"XLSX_VALUE_READ_ERROR: {path.name}: {exc}")
    return issues


def audit_outputs() -> tuple[list[str], list[dict]]:
    issues = []
    files = []
    out_dir = Path("/app/output")
    if not out_dir.is_dir():
        return ["OUTPUT_DIR_MISSING: /app/output"], files
    found = sorted(p for p in out_dir.rglob("*") if p.is_file())
    if not found:
        return ["NO_OUTPUT_FILES: /app/output is empty"], files
    for p in found:
        size = p.stat().st_size
        files.append({"path": str(p), "size": size})
        if size == 0:
            issues.append(f"EMPTY_OUTPUT: {p}")
            continue
        ext = p.suffix.lower()
        if ext == ".json":
            try:
                json.loads(p.read_text(encoding="utf-8"))
            except Exception as exc:
                issues.append(f"INVALID_JSON: {p}: {exc}")
        elif ext == ".csv":
            try:
                with p.open("r", encoding="utf-8-sig", newline="") as f:
                    rows = list(csv.reader(f))
                if not rows:
                    issues.append(f"EMPTY_CSV: {p}")
                elif len(rows) > 1:
                    hlen = len(rows[0])
                    bad_rows = [i + 1 for i, r in enumerate(rows[1:], 1) if len(r) != hlen]
                    if bad_rows:
                        issues.append(f"CSV_COL_MISMATCH: {p} header={hlen} bad_lines={bad_rows[:5]}")
            except Exception as exc:
                issues.append(f"INVALID_CSV: {p}: {exc}")
        elif ext == ".xlsx":
            issues.extend(audit_xlsx(p))
    return issues, files


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--inputs-only", action="store_true")
    args = ap.parse_args()

    intact_ok, intact_issues = check_inputs_intact()
    if args.inputs_only:
        print(json.dumps({
            "passed": intact_ok,
            "input_intact_ok": intact_ok,
            "issues": intact_issues,
            "output_files": [],
        }, ensure_ascii=False))
        return

    out_issues, out_files = audit_outputs()
    all_issues = intact_issues + out_issues
    print(json.dumps({
        "passed": len(all_issues) == 0,
        "input_intact_ok": intact_ok,
        "issues": all_issues,
        "output_files": out_files,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
'''
