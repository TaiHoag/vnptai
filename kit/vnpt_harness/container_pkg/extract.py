#!/usr/bin/env python3
"""Pure-stdlib container extraction & inspection CLI."""

from __future__ import annotations

import argparse
import base64
import csv
import gzip
import hashlib
import json
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from _http_client import (
    discover_portal_links,
    fetch_file,
    fetch_pages_concurrent,
    http_get,
    parse_html_structured,
)
from _ooxml import audit_xlsx, create_xlsx, dump_docx, dump_xlsx, patch_xlsx
from _utils import sha256_file as _sha256_file
from _xml_extract import extract_xml, xml_schema_summary

HASH_FILE = Path("/tmp/work/.input_hashes.json")
INPUT_DIRS_FILE = Path("/tmp/work/.input_dirs.json")
_TEXT_EXTS = {".json", ".csv", ".tsv", ".txt", ".md", ".xml", ".ini", ".conf", ".env", ".yaml", ".yml", ".log"}


def _png_dimensions(path: Path) -> tuple[int, int]:
    """Read (width, height) from PNG IHDR chunk without Pillow."""
    try:
        with path.open("rb") as f:
            hdr = f.read(24)
        if len(hdr) >= 24 and hdr[:8] == b"\x89PNG\r\n\x1a\n" and hdr[12:16] == b"IHDR":
            w, h = struct.unpack(">II", hdr[16:24])
            return int(w), int(h)
    except OSError:
        pass
    return 0, 0


def _load_json_arg(raw: str = "", file_path: str = "") -> Any:
    if file_path:
        fp = Path(file_path)
        if not fp.is_file():
            raise FileNotFoundError(f"JSON file not found: {fp}")
        return json.loads(fp.read_text(encoding="utf-8"))
    val = (raw or "").strip()
    if not val:
        raise ValueError("Provide JSON string or file path")
    if val.startswith("@"):
        fp = Path(val[1:])
        if not fp.is_file():
            raise FileNotFoundError(f"JSON file not found: {fp}")
        return json.loads(fp.read_text(encoding="utf-8"))
    if len(val) < 512 and Path(val).is_file():
        return json.loads(Path(val).read_text(encoding="utf-8"))
    return json.loads(val)


def cmd_xlsx_dump(args: argparse.Namespace) -> None:
    print(json.dumps(dump_xlsx(args.path, max_rows=args.max_rows), ensure_ascii=False, indent=2))


def cmd_xlsx_patch(args: argparse.Namespace) -> None:
    try:
        edits = _load_json_arg(args.updates_json, args.updates_file)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": f"Invalid updates JSON: {exc}"}, ensure_ascii=False))
        sys.exit(1)
    res = patch_xlsx(
        src=args.src,
        dst=args.dst,
        edits=edits,
        default_sheet=args.sheet,
        from_scratch=bool(args.from_scratch),
    )
    print(json.dumps(res, ensure_ascii=False))


def cmd_xlsx_create(args: argparse.Namespace) -> None:
    try:
        spec = _load_json_arg(args.spec_json, args.spec_file)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": f"Invalid spec JSON: {exc}"}, ensure_ascii=False))
        sys.exit(1)
    res = create_xlsx(dst=args.dst, sheets_spec=spec, recalc=not bool(args.no_recalc))
    print(json.dumps(res, ensure_ascii=False))
    if not res.get("ok"):
        sys.exit(1)


def cmd_docx_text(args: argparse.Namespace) -> None:
    p = Path(args.path)
    if not p.is_file():
        print(json.dumps({"error": f"File not found: {p}"}))
        return
    try:
        print(dump_docx(p))
    except Exception as exc:
        print(f"ERROR extracting DOCX text: {exc}")


def cmd_xml_dump(args: argparse.Namespace) -> None:
    res = extract_xml(args.path, force_generic=bool(args.generic))
    print(json.dumps(res, ensure_ascii=False, indent=2))


def cmd_gz_read(args: argparse.Namespace) -> None:
    p = Path(args.path)
    if not p.is_file():
        print(json.dumps({"error": f"File not found: {p}"}))
        return
    try:
        if args.all:
            with gzip.open(p, "rt", encoding="utf-8", errors="replace") as f:
                sys.stdout.write(f.read())
            return
        n_lines = max(5, int(args.lines))
        head: list[str] = []
        tail: list[str] = []
        total = 0
        with gzip.open(p, "rt", encoding="utf-8", errors="replace") as f:
            for line in f:
                total += 1
                s = line.rstrip("\r\n")
                if len(head) < n_lines:
                    head.append(s)
                tail.append(s)
                if len(tail) > 10:
                    tail.pop(0)
        print(json.dumps({"path": str(p), "total_lines": total, "head": head, "tail": tail}, ensure_ascii=False, indent=2))
    except Exception as exc:
        print(json.dumps({"error": f"gz-read failed: {exc}"}))


def cmd_hex_dump(args: argparse.Namespace) -> None:
    p = Path(args.path)
    if not p.is_file():
        print(json.dumps({"error": f"File not found: {p}"}))
        return
    max_lines = max(1, int(args.max_lines))
    raw_lines = p.read_bytes().splitlines()
    for i, line_bytes in enumerate(raw_lines[:max_lines], start=1):
        print(f"L{i}: hex={line_bytes.hex(' ')} | latin1={line_bytes.decode('latin-1', errors='replace')}")
    if len(raw_lines) > max_lines:
        print(f"... ({len(raw_lines) - max_lines} more line(s), total={len(raw_lines)})")


def _table_row_count(tb: Any) -> int:
    if isinstance(tb, dict):
        return int(tb.get("row_count", len(tb.get("rows") or [])))
    if isinstance(tb, list):
        return len(tb)
    return 0


def _build_html_page_payload(
    url: str,
    *,
    final_url: str,
    status: int,
    body: str,
    is_login_redir: bool,
    redirect_chain: list[dict[str, Any]],
    discover: bool = False,
    parsed: dict[str, Any] | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    if parsed is None:
        parsed = parse_html_structured(body, base_url=final_url if final_url.startswith("http") else "")
    payload: dict[str, Any] = {
        "ok": 200 <= status < 300 and not is_login_redir and not error,
        "url": url or final_url,
        "final_url": final_url,
        "status": status,
        "is_login_redirect": is_login_redir,
        "redirect_chain": redirect_chain,
        **parsed,
    }
    if error:
        payload["error"] = error
    if discover and body:
        payload["discovery"] = discover_portal_links(body, base_url=final_url if final_url.startswith("http") else "")
    return payload


def _collect_table_row_links(tables: list[Any], max_links: int = 10) -> tuple[bool, list[str]]:
    has_truncated = False
    unique_links: list[str] = []
    seen: set[str] = set()
    for tb in tables or []:
        if not isinstance(tb, dict):
            continue
        if tb.get("has_truncated_cells"):
            has_truncated = True
        for row_urls in tb.get("row_links") or []:
            if not isinstance(row_urls, list):
                continue
            for href in row_urls:
                u = str(href or "").strip()
                if u and u not in seen:
                    seen.add(u)
                    unique_links.append(u)
                    if len(unique_links) >= max_links:
                        break
            if len(unique_links) >= max_links:
                break
    return has_truncated, unique_links


def _compact_html_summary(payload: dict[str, Any], *, saved_path: str = "", index: int | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if index is not None:
        out["index"] = index
    tables = payload.get("tables") or []
    has_truncated, sample_row_links = _collect_table_row_links(tables, max_links=10)
    out.update({
        "ok": payload.get("ok", False),
        "url": payload.get("url", ""),
        "final_url": payload.get("final_url", ""),
        "status": payload.get("status", 0),
        "is_login_redirect": bool(payload.get("is_login_redirect", False)),
        "title": payload.get("title", ""),
        "table_count": len(tables),
        "table_rows": [_table_row_count(tb) for tb in tables],
        "has_truncated_cells": has_truncated,
        "link_count": len(payload.get("links") or []),
        "form_count": len(payload.get("forms") or []),
        "attachment_count": len(payload.get("attachments") or []),
        "text_chars": len(payload.get("text") or ""),
    })
    if sample_row_links:
        out["row_links"] = sample_row_links
    if has_truncated and sample_row_links:
        out["hint"] = "TRUNCATED_TABLE_CELLS: batch-fetch row_links detail URLs with fetch-pages"
    if saved_path:
        out["out" if index is None else "saved_path"] = saved_path
    if payload.get("error"):
        out["error"] = payload["error"]
    return out


def cmd_fetch_file(args: argparse.Namespace) -> None:
    res = fetch_file(
        args.url,
        args.out,
        cookie_file=args.cookie_file,
        timeout=float(args.timeout),
    )
    print(json.dumps(res, ensure_ascii=False))
    if not res.get("ok"):
        sys.exit(1)


def cmd_html_fetch(args: argparse.Namespace) -> None:
    from_file = str(getattr(args, "from_file", "") or "").strip()
    raw_urls = list(getattr(args, "urls", None) or [])
    if not raw_urls and getattr(args, "url", ""):
        raw_urls = [str(args.url)]
    urls = [str(u).strip() for u in raw_urls if str(u).strip()]
    discover = bool(getattr(args, "discover", False))
    timeout = float(getattr(args, "timeout", 20.0) or 20.0)
    workers = int(getattr(args, "workers", 8) or 8)

    if not from_file and not urls:
        print(json.dumps({"ok": False, "error": "Provide one or more URLs or --from-file"}, ensure_ascii=False))
        sys.exit(2)

    # Multi-URL mode: auto-dispatch via fetch_pages_concurrent(..., parse_html=True).
    if not from_file and len(urls) > 1:
        http_positions: list[int] = []
        http_urls: list[str] = []
        page_payloads: list[dict[str, Any] | None] = [None] * len(urls)

        for idx, u in enumerate(urls):
            lp = Path(u)
            if not u.startswith(("http://", "https://")) and lp.is_file():
                body = lp.read_text(encoding="utf-8", errors="replace")
                page_payloads[idx] = _build_html_page_payload(
                    u,
                    final_url=str(lp),
                    status=200,
                    body=body,
                    is_login_redir=False,
                    redirect_chain=[],
                    discover=discover,
                )
            else:
                http_positions.append(idx)
                http_urls.append(u)

        if http_urls:
            fetched = fetch_pages_concurrent(
                http_urls,
                session_path=args.cookie_file,
                max_workers=workers,
                timeout=timeout,
                parse_html=True,
            )
            for idx, res in zip(http_positions, fetched):
                u = urls[idx]
                body = str(res.get("body") or "")
                if not res.get("ok") and not body:
                    page_payloads[idx] = {
                        "ok": False,
                        "url": u,
                        "final_url": res.get("final_url", u),
                        "status": res.get("status", 0),
                        "is_login_redirect": bool(res.get("is_login_redirect", False)),
                        "redirect_chain": res.get("redirect_chain", []),
                        "title": "",
                        "tables": [],
                        "links": [],
                        "forms": [],
                        "attachments": [],
                        "text": "",
                        "error": res.get("error", f"HTTP {res.get('status')}"),
                    }
                else:
                    page_payloads[idx] = _build_html_page_payload(
                        u,
                        final_url=str(res.get("final_url") or u),
                        status=int(res.get("status", 0) or 0),
                        body=body,
                        is_login_redir=bool(res.get("is_login_redirect")),
                        redirect_chain=list(res.get("redirect_chain") or []),
                        discover=discover,
                        parsed=res.get("parsed"),
                        error=res.get("error"),
                    )

        final_pages = [p for p in page_payloads if p is not None]
        out_dir = str(getattr(args, "out_dir", "") or "").strip()
        out_path = str(getattr(args, "out", "") or "").strip()

        if out_dir or (out_path and (out_path.endswith("/") or Path(out_path).is_dir())):
            od = Path(out_dir or out_path)
            od.mkdir(parents=True, exist_ok=True)
            summaries: list[dict[str, Any]] = []
            for idx, item in enumerate(final_pages):
                fp = od / f"page_{idx:04d}.json"
                fp.write_text(json.dumps(item, ensure_ascii=False, indent=2), encoding="utf-8")
                summaries.append(_compact_html_summary(item, saved_path=str(fp), index=idx))
            print(json.dumps({
                "ok": all(s["ok"] for s in summaries),
                "count": len(summaries),
                "ok_count": sum(1 for s in summaries if s["ok"]),
                "out_dir": str(od),
                "pages": summaries,
            }, ensure_ascii=False))
        elif out_path:
            op = Path(out_path)
            op.parent.mkdir(parents=True, exist_ok=True)
            bundle = {
                "ok": all(p.get("ok") for p in final_pages),
                "count": len(final_pages),
                "ok_count": sum(1 for p in final_pages if p.get("ok")),
                "pages": final_pages,
            }
            op.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps({
                "ok": bundle["ok"],
                "count": bundle["count"],
                "ok_count": bundle["ok_count"],
                "out": str(op),
                "pages": [_compact_html_summary(p, index=i) for i, p in enumerate(final_pages)],
            }, ensure_ascii=False))
        else:
            print(json.dumps({
                "ok": all(p.get("ok") for p in final_pages),
                "count": len(final_pages),
                "ok_count": sum(1 for p in final_pages if p.get("ok")),
                "pages": final_pages,
            }, ensure_ascii=False, indent=2))
        return

    # Single-URL or --from-file mode (backwards-compatible output schema).
    url = urls[0] if urls else ""
    local_path: Path | None = None
    if from_file:
        local_path = Path(from_file)
    elif not url.startswith(("http://", "https://")) and Path(url).is_file():
        local_path = Path(url)

    if local_path is not None:
        if not local_path.is_file():
            print(json.dumps({"ok": False, "error": f"File not found: {local_path}"}, ensure_ascii=False))
            return
        status = 200
        final_url = str(local_path)
        body = local_path.read_text(encoding="utf-8", errors="replace")
        is_login_redir = False
        redirect_chain: list[dict[str, Any]] = []
    else:
        res = http_get(url, session=args.cookie_file, timeout=timeout, follow_redirects=True)
        if not res.get("ok") and not res.get("body"):
            print(json.dumps({
                "ok": False,
                "url": url,
                "status": res.get("status", 0),
                "is_login_redirect": res.get("is_login_redirect", False),
                "error": res.get("error", f"HTTP {res.get('status')}"),
            }, ensure_ascii=False))
            return
        status = int(res.get("status", 0) or 0)
        final_url = str(res.get("final_url") or url)
        body = str(res.get("body") or "")
        is_login_redir = bool(res.get("is_login_redirect"))
        redirect_chain = list(res.get("redirect_chain") or [])

    payload = _build_html_page_payload(
        url or final_url,
        final_url=final_url,
        status=status,
        body=body,
        is_login_redir=is_login_redir,
        redirect_chain=redirect_chain,
        discover=discover,
    )

    out_path = str(getattr(args, "out", "") or "").strip()
    if out_path:
        op = Path(out_path)
        op.parent.mkdir(parents=True, exist_ok=True)
        op.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(_compact_html_summary(payload, saved_path=str(op)), ensure_ascii=False))
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))


def cmd_fetch_pages(args: argparse.Namespace) -> None:
    try:
        urls = _load_json_arg(args.urls_json, args.urls_file)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": f"Invalid URLs JSON: {exc}"}))
        sys.exit(1)
    if not isinstance(urls, list):
        print(json.dumps({"ok": False, "error": "URLs input must be a JSON list"}))
        sys.exit(1)
    url_strs = [str(u) for u in urls if u]
    parse_html = bool(args.parse_html)
    results = fetch_pages_concurrent(
        url_strs,
        session_path=args.cookie_file,
        max_workers=args.workers,
        timeout=args.timeout,
        parse_html=parse_html,
    )

    if parse_html:
        flattened: list[dict[str, Any]] = []
        for item in results:
            parsed = item.get("parsed")
            if isinstance(parsed, dict):
                flat: dict[str, Any] = {
                    "ok": bool(item.get("ok")),
                    "url": item.get("url", ""),
                    "final_url": item.get("final_url", item.get("url", "")),
                    "status": int(item.get("status", 0) or 0),
                    "is_login_redirect": bool(item.get("is_login_redirect", False)),
                    "redirect_chain": list(item.get("redirect_chain") or []),
                    **parsed,
                }
            else:
                flat = {
                    "ok": bool(item.get("ok")),
                    "url": item.get("url", ""),
                    "final_url": item.get("final_url", item.get("url", "")),
                    "status": int(item.get("status", 0) or 0),
                    "is_login_redirect": bool(item.get("is_login_redirect", False)),
                    "redirect_chain": list(item.get("redirect_chain") or []),
                    "title": "",
                    "tables": [],
                    "links": [],
                    "forms": [],
                    "attachments": [],
                    "text": "",
                }
            if item.get("error"):
                flat["error"] = item["error"]
            flattened.append(flat)
        pages_out = flattened
    else:
        pages_out = results

    out_dir = str(args.out_dir or "").strip()
    if out_dir:
        od = Path(out_dir)
        od.mkdir(parents=True, exist_ok=True)
        summary: list[dict[str, Any]] = []
        for idx, item in enumerate(pages_out):
            fp = od / f"page_{idx:04d}.json"
            fp.write_text(json.dumps(item, ensure_ascii=False, indent=2 if parse_html else None), encoding="utf-8")
            if parse_html:
                summary.append(_compact_html_summary(item, saved_path=str(fp), index=idx))
            else:
                summary.append({
                    "index": idx,
                    "url": item.get("url"),
                    "status": item.get("status"),
                    "ok": item.get("ok"),
                    "bytes": len(item.get("body", "")),
                    "saved_path": str(fp),
                    "error": item.get("error"),
                })
        out_payload: dict[str, Any] = {
            "ok": all(s["ok"] for s in summary),
            "count": len(summary),
            "ok_count": sum(1 for s in summary if s["ok"]),
            "out_dir": str(od),
            "pages": summary,
        }
        if parse_html:
            any_trunc = any(bool(s.get("has_truncated_cells")) for s in summary)
            all_rlinks: list[str] = []
            seen_rl: set[str] = set()
            for s in summary:
                for u in s.get("row_links") or []:
                    if u not in seen_rl:
                        seen_rl.add(u)
                        all_rlinks.append(u)
                        if len(all_rlinks) >= 10:
                            break
                if len(all_rlinks) >= 10:
                    break
            if any_trunc:
                out_payload["has_truncated_cells"] = True
                if all_rlinks:
                    out_payload["row_links"] = all_rlinks
                    out_payload["hint"] = "TRUNCATED_TABLE_CELLS: batch-fetch row_links detail URLs with fetch-pages"
        print(json.dumps(out_payload, ensure_ascii=False))
    else:
        out_payload = {
            "ok": all(r.get("ok") for r in pages_out),
            "count": len(pages_out),
            "ok_count": sum(1 for r in pages_out if r.get("ok")),
            "pages": pages_out,
        }
        if parse_html:
            any_trunc = False
            all_rlinks = []
            seen_rl = set()
            for pg in pages_out:
                tr, rls = _collect_table_row_links(pg.get("tables") or [], max_links=10)
                if tr:
                    any_trunc = True
                for u in rls:
                    if u not in seen_rl and len(all_rlinks) < 10:
                        seen_rl.add(u)
                        all_rlinks.append(u)
            if any_trunc:
                out_payload["has_truncated_cells"] = True
                if all_rlinks:
                    out_payload["row_links"] = all_rlinks
                    out_payload["hint"] = "TRUNCATED_TABLE_CELLS: batch-fetch row_links detail URLs with fetch-pages"
        print(json.dumps(out_payload, ensure_ascii=False))


def cmd_pdf_pages(args: argparse.Namespace) -> None:
    path = Path(args.path)
    if not path.is_file():
        print(json.dumps({"ok": False, "error": f"File not found: {path}"}))
        return
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    page_count: int | None = None
    if shutil.which("pdfinfo"):
        try:
            info = subprocess.check_output(["pdfinfo", str(path)], text=True, timeout=5, stderr=subprocess.DEVNULL)
            for ln in info.splitlines():
                if ln.startswith("Pages:"):
                    page_count = int(ln.split(":", 1)[1].strip())
                    break
        except Exception:
            pass

    pstr = str(args.pages or "1-5").strip().lower()
    if pstr == "all":
        first_p, last_p = 1, (page_count if page_count else 20)
    elif "-" in pstr:
        a, b = pstr.split("-", 1)
        first_p = max(1, int(a.strip() or "1"))
        last_p = max(first_p, int(b.strip() or str(first_p)))
    elif pstr.isdigit():
        first_p = last_p = max(1, int(pstr))
    else:
        first_p, last_p = 1, 5

    if page_count is not None:
        last_p = min(last_p, page_count)

    if page_count is not None and first_p > page_count:
        print(json.dumps({"ok": False, "error": f"{path} has only {page_count} page(s)", "page_count": page_count, "pages": []}))
        return

    # One name per file and resolution: two folders may hold files with the same name.
    file_tag = hashlib.sha256(str(path.resolve()).encode("utf-8", errors="replace")).hexdigest()[:8]
    prefix = out_dir / f"{path.stem}_{file_tag}_r{int(args.dpi)}_p"
    pages_out: list[dict[str, Any]] = []
    if not shutil.which("pdftoppm"):
        print(json.dumps({"ok": False, "error": "pdftoppm not available"}))
        return

    try:
        subprocess.check_call(
            [
                "pdftoppm", "-png", "-r", str(int(args.dpi)),
                "-f", str(first_p), "-l", str(last_p),
                str(path), str(prefix),
            ],
            timeout=45,
            stderr=subprocess.DEVNULL,
        )
        created = sorted(fp for fp in out_dir.iterdir() if fp.name.startswith(f"{prefix.name}-") and fp.suffix == ".png")
        for fp in created:
            pnum = fp.stem.rsplit("-", 1)[-1]
            if not pnum.isdigit() or not first_p <= int(pnum) <= last_p:
                continue  # rendered by an earlier call
            w, h = _png_dimensions(fp)
            pages_out.append({
                "page": int(pnum),
                "path": str(fp),
                "width": w,
                "height": h,
                "size": fp.stat().st_size,
            })
        print(json.dumps({
            "ok": True,
            "pdf": str(path),
            "page_count": page_count if page_count is not None else len(pages_out),
            "rendered_count": len(pages_out),
            "pages": pages_out,
        }, ensure_ascii=False))
    except Exception as exc:
        print(json.dumps({"ok": False, "error": f"pdf-pages failed: {exc}"}))


def cmd_pdf_text(args: argparse.Namespace) -> None:
    p = Path(args.path)
    if not p.is_file():
        print(json.dumps({"error": f"File not found: {p}"}))
        return
    if shutil.which("pdftotext"):
        try:
            out = subprocess.check_output(
                ["pdftotext", "-layout", str(p), "-"],
                text=True,
                timeout=30,
                stderr=subprocess.DEVNULL,
            )
            print(out)
            return
        except Exception as exc:
            print(f"ERROR extracting PDF text: {exc}")
            return
    print("ERROR: pdftotext not available")


def cmd_html_text(args: argparse.Namespace) -> None:
    p = Path(args.path)
    if not p.is_file():
        print(json.dumps({"error": f"File not found: {p}"}))
        return
    parsed = parse_html_structured(p.read_text(encoding="utf-8", errors="replace"))
    print(parsed["text"])


def cmd_image(args: argparse.Namespace) -> None:
    p = Path(args.path)
    if not p.is_file():
        print(json.dumps({"error": f"File not found: {p}"}))
        return
    raw = p.read_bytes()
    ext = p.suffix.lower()
    mime = "image/jpeg" if ext in (".jpg", ".jpeg") else ("image/png" if ext == ".png" else "application/octet-stream")
    w, h = _png_dimensions(p) if ext == ".png" else (0, 0)
    print(json.dumps({
        "path": str(p),
        "mime": mime,
        "width": w,
        "height": h,
        "cropped": False,
        "b64": base64.b64encode(raw).decode("ascii"),
    }))


def _check_mojibake(text: str) -> list[str]:
    """Generic Unicode replacement char and C1 control-char mojibake checks."""
    flags: list[str] = []
    repl_count = text.count("\ufffd")
    if repl_count > 0:
        flags.append(f"REPLACEMENT_CHAR_U+FFFD:{repl_count}")
    c1_count = sum(1 for ch in text if 0x80 <= ord(ch) <= 0x9F)
    if c1_count > 0:
        flags.append(f"C1_CONTROL_CHARS:{c1_count}")
    return flags


def cmd_staged_inspect(args: argparse.Namespace) -> None:
    root = Path(args.dir)
    if not root.is_dir():
        print(json.dumps({"ok": False, "dir": str(root), "error": "Directory not found", "files": [], "issues": ["DIR_MISSING"]}))
        return
    files_out: list[dict[str, Any]] = []
    issues: list[str] = []
    total_preview_chars = 0
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = str(p.relative_to(root)).replace("\\", "/")
        size = p.stat().st_size
        ext = p.suffix.lower()
        info: dict[str, Any] = {
            "rel": rel,
            "path": str(p),
            "ext": ext,
            "size": size,
            "sha256": _sha256_file(p),
            "issues": [],
        }
        if size == 0:
            info["issues"].append("EMPTY_FILE")
            issues.append(f"EMPTY_FILE: {rel}")
            files_out.append(info)
            continue

        if ext in _TEXT_EXTS and size <= 5_000_000:
            try:
                txt = p.read_text(encoding="utf-8-sig")
                if total_preview_chars < 12_000:
                    cap = min(2_500, 12_000 - total_preview_chars)
                    info["preview"] = txt[:cap]
                    info["preview_truncated"] = len(txt) > cap
                    total_preview_chars += len(info["preview"])
                mb = _check_mojibake(txt)
                if mb:
                    info["mojibake_flags"] = mb
                    info["issues"].extend(mb)
                    issues.extend(f"MOJIBAKE({flag}): {rel}" for flag in mb)
            except UnicodeDecodeError as exc:
                msg = f"NON_UTF8: {exc}"
                info["issues"].append(msg)
                issues.append(f"NON_UTF8: {rel}")

        if ext == ".json":
            try:
                obj = json.loads(p.read_text(encoding="utf-8-sig"))
                info["json_type"] = type(obj).__name__
                if isinstance(obj, list):
                    info["json_len"] = len(obj)
                elif isinstance(obj, dict):
                    info["json_keys"] = list(obj.keys())[:20]
            except Exception as exc:
                msg = f"INVALID_JSON: {exc}"
                info["issues"].append(msg)
                issues.append(f"INVALID_JSON: {rel}: {exc}")
        elif ext == ".csv":
            try:
                with p.open("r", encoding="utf-8-sig", newline="") as f:
                    rows = list(csv.reader(f))
                info["row_count"] = len(rows)
                if not rows:
                    info["issues"].append("EMPTY_CSV")
                    issues.append(f"EMPTY_CSV: {rel}")
                else:
                    hlen = len(rows[0])
                    info["col_count"] = hlen
                    info["header"] = rows[0][:20]
                    bad = [i + 1 for i, r in enumerate(rows[1:], 1) if len(r) != hlen]
                    if bad:
                        msg = f"CSV_COL_MISMATCH: header={hlen} bad_lines={bad[:5]}"
                        info["issues"].append(msg)
                        issues.append(f"{msg} ({rel})")
            except Exception as exc:
                msg = f"INVALID_CSV: {exc}"
                info["issues"].append(msg)
                issues.append(f"INVALID_CSV: {rel}: {exc}")
        elif ext == ".xml":
            xres = extract_xml(p)
            if not xres.get("ok"):
                msg = f"INVALID_XML: {xres.get('error')}"
                info["issues"].append(msg)
                issues.append(f"INVALID_XML: {rel}: {xres.get('error')}")
            else:
                info["xml_schema"] = xres.get("schema")
                info["xml_root_tag"] = xres.get("root_tag")
        elif ext == ".xlsx":
            xaud = audit_xlsx(p, require_cached_values=False, recalc_check=False)
            info["xlsx_sheets"] = xaud["sheets"]
            info["formula_cells"] = xaud["formula_cells"]
            info["uncached_formula_cells"] = xaud["uncached_formula_cells"]
            if not xaud["ok"]:
                info["issues"].extend(xaud["issues"])
                issues.extend(f"{rel}: {iss}" for iss in xaud["issues"])

        files_out.append(info)

    print(json.dumps({
        "ok": len(issues) == 0,
        "dir": str(root),
        "file_count": len(files_out),
        "issues": issues,
        "files": files_out,
    }, ensure_ascii=False, indent=2))


_SCHEMA_JSON_SAMPLE_MAX_CHARS = 1_500
_SCHEMA_XLSX_JSON_SAMPLE_MAX_CHARS = 3_500
_SCHEMA_TEXT_PREVIEW_MAX_CHARS = 1_200
_SCHEMA_PDF_PREVIEW_MAX_CHARS = 4_000


def _describe_json_structure(val: Any, depth: int = 0, max_depth: int = 5) -> Any:
    """Return a concise nested structural description (default depth 5) of an arbitrary JSON value."""
    if val is None:
        return "null"
    if isinstance(val, bool):
        return "bool"
    if isinstance(val, (int, float, str)):
        return type(val).__name__
    if isinstance(val, list):
        if not val:
            return "list[0]"
        if depth >= max_depth:
            return f"list[{len(val)} of {type(val[0]).__name__}]"
        dict_items = [x for x in val[:5] if isinstance(x, dict)]
        if dict_items:
            merged: dict[str, Any] = {}
            for item in dict_items:
                for k, v in item.items():
                    if k not in merged and len(merged) < 25:
                        merged[str(k)] = _describe_json_structure(v, depth + 1, max_depth)
            return {"__list_len__": len(val), "__item_schema__": merged}
        return {"__list_len__": len(val), "__item_type__": _describe_json_structure(val[0], depth + 1, max_depth)}
    if isinstance(val, dict):
        if not val:
            return "dict[0]"
        if depth >= max_depth:
            return f"dict[{len(val)} keys]"
        items = list(val.items())
        if len(items) > 25:
            out: dict[str, Any] = {
                str(k): _describe_json_structure(v, depth + 1, max_depth)
                for k, v in items[:10]
            }
            out["__total_keys__"] = len(items)
            return out
        return {
            str(k): _describe_json_structure(v, depth + 1, max_depth)
            for k, v in items
        }
    return type(val).__name__


def _prune_json_sample(
    val: Any,
    *,
    depth: int = 0,
    max_depth: int = 6,
    list_cap: int = 3,
    dict_cap: int = 16,
    str_cap: int = 160,
) -> Any:
    """Prune nested lists/dicts/strings so sample records stay compact while preserving deep leaf keys."""
    if isinstance(val, str):
        return val if len(val) <= str_cap else val[: str_cap - 3] + "..."
    if val is None or isinstance(val, (bool, int, float)):
        return val
    if depth >= max_depth:
        if isinstance(val, list):
            return f"<list len={len(val)}>"
        if isinstance(val, dict):
            return f"<dict keys={len(val)}>"
        return str(val)[:str_cap]
    if isinstance(val, list):
        return [
            _prune_json_sample(
                x,
                depth=depth + 1,
                max_depth=max_depth,
                list_cap=list_cap,
                dict_cap=dict_cap,
                str_cap=str_cap,
            )
            for x in val[:list_cap]
        ]
    if isinstance(val, dict):
        items = list(val.items())
        cap = dict_cap if depth == 0 else min(dict_cap, 16)
        pruned = {
            str(k): _prune_json_sample(
                v,
                depth=depth + 1,
                max_depth=max_depth,
                list_cap=list_cap,
                dict_cap=dict_cap,
                str_cap=str_cap,
            )
            for k, v in items[:cap]
        }
        if len(items) > cap:
            pruned["__more_keys__"] = len(items) - cap
        return pruned
    return str(val)[:str_cap]


def _extract_json_sample(obj: Any, max_chars: int = _SCHEMA_JSON_SAMPLE_MAX_CHARS) -> Any:
    """Extract up to 3 concrete sample records capped at ~max_chars."""
    for list_cap, dict_cap, str_cap in (
        (3, 16, 160),
        (3, 12, 100),
        (2, 12, 100),
        (2, 8, 80),
        (1, 8, 80),
    ):
        cand = _prune_json_sample(obj, list_cap=list_cap, dict_cap=dict_cap, str_cap=str_cap)
        ser = json.dumps(cand, ensure_ascii=False)
        if len(ser) <= max_chars:
            return cand
    ser = json.dumps(_prune_json_sample(obj, list_cap=1, dict_cap=6, str_cap=60), ensure_ascii=False)
    return ser[: max_chars - 15] + "...[truncated]"


def _extract_pdf_text_preview(p: Path, timeout: float = 10.0) -> tuple[str, str | None]:
    """Extract plain text from a PDF via pdftotext (timeout-bounded), with optional pure-Python fallback."""
    if shutil.which("pdftotext"):
        try:
            out = subprocess.check_output(
                ["pdftotext", "-layout", str(p), "-"],
                text=True,
                timeout=timeout,
                stderr=subprocess.DEVNULL,
            )
            return out, None
        except Exception as exc:
            last_err = f"pdftotext failed: {exc}"
    else:
        last_err = "pdftotext not available"

    # Optional fallback if pypdf/fitz/pdfplumber happens to exist in the container.
    try:
        import pypdf  # type: ignore
        reader = pypdf.PdfReader(str(p))
        parts = [(pg.extract_text() or "") for pg in reader.pages[:20]]
        return "\n".join(parts), None
    except Exception:
        pass
    try:
        import fitz  # type: ignore
        with fitz.open(str(p)) as doc:
            parts = [doc[i].get_text("text") for i in range(min(len(doc), 20))]
        return "\n".join(parts), None
    except Exception:
        pass
    return "", last_err


def _prune_row_sample(row: Any, str_cap: int = 120) -> Any:
    if isinstance(row, dict):
        return {
            str(k): (v if len(str(v)) <= str_cap else str(v)[: str_cap - 3] + "...")
            for k, v in list(row.items())[:25]
        }
    if isinstance(row, list):
        return [
            (str(c) if len(str(c)) <= str_cap else str(c)[: str_cap - 3] + "...")
            for c in row[:25]
        ]
    return row


def _summarize_schema(p: Path) -> dict[str, Any] | None:
    ext = p.suffix.lower()
    if ext == ".json":
        try:
            obj = json.loads(p.read_text(encoding="utf-8-sig"))
            structure = _describe_json_structure(obj, max_depth=5)
            is_xlsx_dump = (
                isinstance(obj, dict)
                and isinstance(obj.get("sheets"), dict)
                and "sheet_stats" in obj
            )
            sample_cap = _SCHEMA_XLSX_JSON_SAMPLE_MAX_CHARS if is_xlsx_dump else _SCHEMA_JSON_SAMPLE_MAX_CHARS
            sample = _extract_json_sample(obj, max_chars=sample_cap)
            if isinstance(obj, dict):
                return {
                    "path": str(p),
                    "type": "json_object",
                    "keys": list(obj.keys())[:40],
                    "key_count": len(obj),
                    "structure": structure,
                    "sample": sample,
                }
            if isinstance(obj, list):
                sample_keys = list(obj[0].keys())[:40] if obj and isinstance(obj[0], dict) else []
                return {
                    "path": str(p),
                    "type": "json_array",
                    "length": len(obj),
                    "sample_keys": sample_keys,
                    "structure": structure,
                    "sample": sample,
                }
            return {
                "path": str(p),
                "type": f"json_{type(obj).__name__}",
                "structure": structure,
                "sample": sample,
            }
        except Exception as exc:
            return {"path": str(p), "type": "json", "error": str(exc)}
    if ext in (".html", ".htm"):
        try:
            raw_html = p.read_text(encoding="utf-8", errors="replace")
            parsed = parse_html_structured(raw_html)
            tables_summary: list[dict[str, Any]] = []
            for idx, tb in enumerate((parsed.get("tables") or [])[:10]):
                if isinstance(tb, dict):
                    headers = list(tb.get("headers") or [])[:30]
                    rows_dict = tb.get("rows_dict") or []
                    raw_rows = tb.get("rows") or []
                    sample_src = rows_dict[:2] if rows_dict else raw_rows[:2]
                    tables_summary.append({
                        "table_index": idx,
                        "headers": headers,
                        "row_count": int(tb.get("row_count", len(raw_rows))),
                        "has_truncated_cells": bool(tb.get("has_truncated_cells", False)),
                        "sample_rows": [_prune_row_sample(r) for r in sample_src],
                        "sample_row_links": [u for r_urls in (tb.get("row_links") or [])[:5] for u in r_urls][:10],
                    })
            links_preview = [
                {"text": str(ln.get("text") or "")[:80], "href": str(ln.get("href") or "")[:160]}
                for ln in (parsed.get("links") or [])[:15]
            ]
            attachments_preview = [
                {"text": str(att.get("text") or "")[:80], "url": str(att.get("url") or "")[:160]}
                for att in (parsed.get("attachments") or [])[:15]
            ]
            forms_preview = []
            for fm in (parsed.get("forms") or [])[:8]:
                forms_preview.append({
                    "action": str(fm.get("action") or "")[:160],
                    "method": str(fm.get("method") or "GET"),
                    "fields": [
                        {"name": str(fl.get("name") or ""), "type": str(fl.get("type") or "")}
                        for fl in (fm.get("fields") or [])[:15]
                    ],
                })
            clean_text = str(parsed.get("text") or "")
            return {
                "path": str(p),
                "type": "html",
                "title": str(parsed.get("title") or "")[:200],
                "table_count": len(parsed.get("tables") or []),
                "tables": tables_summary,
                "link_count": len(parsed.get("links") or []),
                "links": links_preview,
                "form_count": len(parsed.get("forms") or []),
                "forms": forms_preview,
                "attachment_count": len(parsed.get("attachments") or []),
                "attachments": attachments_preview,
                "text_chars": len(clean_text),
                "text_snippet": clean_text[:1000],
            }
        except Exception as exc:
            return {"path": str(p), "type": "html", "error": str(exc)}
    if ext in (".txt", ".md"):
        try:
            txt = p.read_text(encoding="utf-8-sig", errors="replace")
            line_count = len(txt.splitlines())
            if len(txt) <= _SCHEMA_TEXT_PREVIEW_MAX_CHARS:
                preview = txt
                truncated = False
            else:
                head_len = 750
                tail_len = _SCHEMA_TEXT_PREVIEW_MAX_CHARS - head_len - 40
                omitted = len(txt) - head_len - tail_len
                preview = f"{txt[:head_len]}\n...[TRUNCATED {omitted} chars]...\n{txt[-tail_len:]}"
                truncated = True
            return {
                "path": str(p),
                "type": "text",
                "line_count": line_count,
                "total_chars": len(txt),
                "truncated": truncated,
                "preview": preview,
            }
        except Exception as exc:
            return {"path": str(p), "type": "text", "error": str(exc)}
    if ext == ".csv":
        try:
            with p.open("r", encoding="utf-8-sig", newline="") as f:
                reader = csv.reader(f)
                header = next(reader, [])
                sample_rows: list[list[str]] = []
                row_count = 0
                for row in reader:
                    row_count += 1
                    if len(sample_rows) < 2:
                        sample_rows.append(_prune_row_sample(row))
            return {
                "path": str(p),
                "type": "csv",
                "columns": header[:40],
                "row_count": row_count,
                "sample_rows": sample_rows,
            }
        except Exception as exc:
            return {"path": str(p), "type": "csv", "error": str(exc)}
    if ext == ".xlsx":
        d = dump_xlsx(p, max_rows=3)
        if d.get("error"):
            return {"path": str(p), "type": "xlsx", "error": d["error"]}
        return {
            "path": str(p),
            "type": "xlsx",
            "sheets": {
                sname: {
                    "total_rows": d["sheet_stats"][sname]["total_rows"],
                    "head_rows": rows,
                }
                for sname, rows in d["sheets"].items()
            },
        }
    if ext == ".pdf":
        txt, err = _extract_pdf_text_preview(p, timeout=10.0)
        if err is not None:
            return {
                "path": str(p),
                "type": "pdf_text",
                "char_count": 0,
                "text_preview": "",
                "error": err,
            }
        clean_txt = txt.strip()
        return {
            "path": str(p),
            "type": "pdf_text",
            "char_count": len(clean_txt),
            "truncated": len(clean_txt) > _SCHEMA_PDF_PREVIEW_MAX_CHARS,
            "text_preview": clean_txt[:_SCHEMA_PDF_PREVIEW_MAX_CHARS],
        }
    if ext == ".xml":
        s = xml_schema_summary(p)
        s["type"] = "xml"
        return s
    return None


_INTROSPECT_EXTS = frozenset({".json", ".csv", ".xlsx", ".xml", ".html", ".htm", ".txt", ".md", ".pdf"})


def cmd_introspect_schemas(args: argparse.Namespace) -> None:
    targets: list[Path] = []
    for raw in args.paths:
        p = Path(raw)
        if p.is_file():
            targets.append(p)
        elif p.is_dir():
            targets.extend(sorted(f for f in p.rglob("*") if f.is_file()))
    if not targets:
        if INPUT_DIRS_FILE.is_file():
            try:
                for d in json.loads(INPUT_DIRS_FILE.read_text(encoding="utf-8")):
                    dp = Path(d)
                    if dp.is_dir():
                        targets.extend(sorted(f for f in dp.rglob("*") if f.is_file()))
            except Exception:
                pass
    schemas = []
    for fp in targets:
        if fp.suffix.lower() in _INTROSPECT_EXTS:
            info = _summarize_schema(fp)
            if info is not None:
                schemas.append(info)
    print(json.dumps({"ok": True, "count": len(schemas), "schemas": schemas}, ensure_ascii=False, indent=2))


def cmd_fast_e3_stat(args: argparse.Namespace) -> None:
    """Fast size+mtime_ns check against .input_hashes.json, falling back to SHA-256 on mismatch."""
    hpath = Path(args.hashes)
    if not hpath.is_file():
        print(json.dumps({"input_intact_ok": None, "error": f"Hash file missing: {hpath}", "issues": []}))
        return
    try:
        expected_raw = json.loads(hpath.read_text(encoding="utf-8"))
        if not isinstance(expected_raw, dict):
            raise ValueError("Hash file is not a JSON object")
    except Exception as exc:
        print(json.dumps({"input_intact_ok": None, "error": f"Hash file unreadable: {exc}", "issues": []}))
        return

    if INPUT_DIRS_FILE.is_file():
        try:
            roots = [Path(d) for d in json.loads(INPUT_DIRS_FILE.read_text(encoding="utf-8"))]
        except Exception:
            roots = []
    else:
        roots = [c for c in sorted(Path("/app").iterdir()) if c.is_dir() and not c.name.startswith(".") and c.name != "output"] if Path("/app").is_dir() else []

    seen: set[str] = set()
    issues: list[str] = []
    stat_hits = 0
    sha_fallbacks = 0

    for root in roots:
        if not root.is_dir():
            continue
        for p in sorted(root.rglob("*")):
            if not p.is_file():
                continue
            ps = str(p)
            seen.add(ps)
            if ps not in expected_raw:
                issues.append(f"INPUT_ADDED: {ps}")
                continue
            exp = expected_raw[ps]
            try:
                st = p.stat()
            except OSError as exc:
                issues.append(f"INPUT_UNREADABLE: {ps}: {exc}")
                continue

            if isinstance(exp, dict):
                if st.st_size == exp.get("size") and st.st_mtime_ns == exp.get("mtime_ns"):
                    stat_hits += 1
                    continue
                sha_fallbacks += 1
                got_sha = _sha256_file(p)
                if got_sha != exp.get("sha256"):
                    issues.append(f"INPUT_MODIFIED: {ps}")
            else:
                # Legacy string-hash format fallback.
                sha_fallbacks += 1
                if _sha256_file(p) != str(exp):
                    issues.append(f"INPUT_MODIFIED: {ps}")

    for missing in sorted(set(expected_raw.keys()) - seen):
        issues.append(f"INPUT_DELETED: {missing}")

    print(json.dumps({
        "input_intact_ok": len(issues) == 0,
        "checked": len(seen),
        "stat_hits": stat_hits,
        "sha_fallbacks": sha_fallbacks,
        "issues": issues,
    }, ensure_ascii=False))


def main() -> None:
    ap = argparse.ArgumentParser(description="Container extraction & inspection helpers (pure stdlib)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    xl = sub.add_parser("xlsx-dump")
    xl.add_argument("path")
    xl.add_argument("--max-rows", type=int, default=200)
    xl.set_defaults(func=cmd_xlsx_dump)

    xp = sub.add_parser("xlsx-patch")
    xp.add_argument("src")
    xp.add_argument("dst")
    xp.add_argument("--updates-json", default="")
    xp.add_argument("--updates-file", default="")
    xp.add_argument("--sheet", default="")
    xp.add_argument("--from-scratch", action="store_true")
    xp.set_defaults(func=cmd_xlsx_patch)

    xc = sub.add_parser("xlsx-create")
    xc.add_argument("dst")
    xc.add_argument("--spec-json", default="")
    xc.add_argument("--spec-file", default="")
    xc.add_argument("--no-recalc", action="store_true")
    xc.set_defaults(func=cmd_xlsx_create)

    dx = sub.add_parser("docx-text")
    dx.add_argument("path")
    dx.set_defaults(func=cmd_docx_text)

    xd = sub.add_parser("xml-dump")
    xd.add_argument("path")
    xd.add_argument("--generic", action="store_true")
    xd.set_defaults(func=cmd_xml_dump)

    for gz_cmd in ("gz-read", "gz-peek"):
        gz = sub.add_parser(gz_cmd)
        gz.add_argument("path")
        gz.add_argument("--lines", type=int, default=40)
        gz.add_argument("--all", action="store_true")
        gz.set_defaults(func=cmd_gz_read)

    hd = sub.add_parser("hex-dump")
    hd.add_argument("path")
    hd.add_argument("--max-lines", type=int, default=25)
    hd.set_defaults(func=cmd_hex_dump)

    ff = sub.add_parser("fetch-file")
    ff.add_argument("url")
    ff.add_argument("--out", required=True)
    ff.add_argument("--cookie-file", default="/app/.session")
    ff.add_argument("--timeout", type=float, default=25.0)
    ff.set_defaults(func=cmd_fetch_file)

    hf = sub.add_parser("html-fetch")
    hf.add_argument("urls", nargs="*")
    hf.add_argument("--from-file", default="")
    hf.add_argument("--cookie-file", default="/app/.session")
    hf.add_argument("--out", default="")
    hf.add_argument("--out-dir", default="")
    hf.add_argument("--workers", type=int, default=8)
    hf.add_argument("--timeout", type=float, default=20.0)
    hf.add_argument("--discover", action="store_true")
    hf.set_defaults(func=cmd_html_fetch)

    fp = sub.add_parser("fetch-pages")
    fp.add_argument("--urls-json", default="")
    fp.add_argument("--urls-file", default="")
    fp.add_argument("--cookie-file", default="/app/.session")
    fp.add_argument("--workers", type=int, default=8)
    fp.add_argument("--timeout", type=float, default=20.0)
    fp.add_argument("--out-dir", default="")
    fp.add_argument("--parse-html", action="store_true")
    fp.set_defaults(func=cmd_fetch_pages)

    for pr_cmd in ("pdf-pages", "pdf-render"):
        pr = sub.add_parser(pr_cmd)
        pr.add_argument("path")
        pr.add_argument("--dpi", type=int, default=150)
        pr.add_argument("--pages", default="1-5")
        pr.add_argument("--out-dir", default="/tmp/work/ocr_pages")
        pr.set_defaults(func=cmd_pdf_pages)

    si = sub.add_parser("staged-inspect")
    si.add_argument("--dir", default="/tmp/work/staged_output")
    si.set_defaults(func=cmd_staged_inspect)

    isc = sub.add_parser("introspect-schemas")
    isc.add_argument("paths", nargs="*")
    isc.set_defaults(func=cmd_introspect_schemas)

    fe3 = sub.add_parser("fast-e3-stat")
    fe3.add_argument("--hashes", default=str(HASH_FILE))
    fe3.set_defaults(func=cmd_fast_e3_stat)

    # Compact aliases retained for compatibility with older callers.
    pt = sub.add_parser("pdf-text")
    pt.add_argument("path")
    pt.set_defaults(func=cmd_pdf_text)

    ht = sub.add_parser("html-text")
    ht.add_argument("path")
    ht.set_defaults(func=cmd_html_text)

    im = sub.add_parser("image")
    im.add_argument("path")
    im.set_defaults(func=cmd_image)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
