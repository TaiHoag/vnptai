"""Pure-stdlib OOXML (XLSX & DOCX) reader, surgical patcher, and validator.

Single source of truth for workbook/document inspection inside containers that
lack openpyxl/python-docx. All helpers use only the Python standard library.
"""

from __future__ import annotations

import posixpath
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
XML_NS = "http://www.w3.org/XML/1998/namespace"

ERROR_TOKENS = ("#REF!", "#NAME?", "#VALUE!", "#N/A", "#DIV/0!", "#NUM!", "Err:")
RECALC_DIR = Path("/tmp/work/recalc")

_CELL_REF_RE = re.compile(r"^([A-Za-z]+)(\d+)$")
_STRICT_CELL_REF_RE = re.compile(r"^([A-Z]{1,3})([1-9]\d{0,6})$")
_MAX_EXCEL_COL = 16_384  # XFD
_MAX_EXCEL_ROW = 1_048_576
_COL_PREFIX_RE = re.compile(r"^([A-Za-z]+)")
_XMLNS_DECL_RE = re.compile(rb'xmlns:([A-Za-z_][\w.-]*)="([^"]+)"')


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def col_letters_to_idx(col: str) -> int:
    """Convert Excel column letters (e.g. 'A' -> 1, 'AA' -> 27) to 1-based index."""
    idx = 0
    for ch in col.upper():
        if "A" <= ch <= "Z":
            idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx


def split_cell_ref(ref: str) -> tuple[int, int]:
    """Parse 'B12' into (row_num=12, col_idx=2)."""
    m = _CELL_REF_RE.fullmatch(ref.strip())
    if not m:
        raise ValueError(f"Invalid cell ref: {ref!r}")
    return int(m.group(2)), col_letters_to_idx(m.group(1))


def _register_xml_namespaces(xml_bytes: bytes) -> None:
    """Preserve existing XML namespace prefixes before ET serialization."""
    ET.register_namespace("", MAIN_NS)
    ET.register_namespace("r", REL_NS)
    seen: set[tuple[str, str]] = {("", MAIN_NS), ("r", REL_NS)}
    for m in _XMLNS_DECL_RE.finditer(xml_bytes[:4096]):
        prefix = m.group(1).decode("ascii", errors="ignore")
        uri = m.group(2).decode("utf-8", errors="ignore")
        if prefix and uri and prefix != "xml" and (prefix, uri) not in seen:
            try:
                ET.register_namespace(prefix, uri)
                seen.add((prefix, uri))
            except ValueError:
                pass


def _read_shared_strings(zf: zipfile.ZipFile, names: set[str]) -> list[str]:
    if "xl/sharedStrings.xml" not in names:
        return []
    shared: list[str] = []
    sroot = ET.fromstring(zf.read("xl/sharedStrings.xml"))
    for si in sroot.iter():
        if _local_tag(si.tag) == "si":
            parts = [t.text for t in si.iter() if _local_tag(t.tag) == "t" and t.text]
            shared.append("".join(parts))
    return shared


def _read_workbook_rels(zf: zipfile.ZipFile, names: set[str]) -> dict[str, str]:
    rels: dict[str, str] = {}
    if "xl/_rels/workbook.xml.rels" not in names:
        return rels
    rroot = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
    for rel in rroot.iter():
        if _local_tag(rel.tag) != "Relationship":
            continue
        rid = rel.attrib.get("Id", "")
        tgt = rel.attrib.get("Target", "")
        if not rid or not tgt:
            continue
        if tgt.startswith("/"):
            norm = tgt.lstrip("/")
        elif tgt.startswith("xl/"):
            norm = tgt
        else:
            norm = posixpath.normpath(posixpath.join("xl", tgt))
        rels[rid] = norm
    return rels


def _read_sheet_map(zf: zipfile.ZipFile, names: set[str]) -> list[tuple[str, str]]:
    """Return ordered list of (sheet_name, worksheet_xml_path) pairs."""
    if "xl/workbook.xml" not in names:
        return []
    rels = _read_workbook_rels(zf, names)
    wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
    rid_key = f"{{{REL_NS}}}id"
    result: list[tuple[str, str]] = []
    for elem in wb_root.iter():
        if _local_tag(elem.tag) != "sheet":
            continue
        sname = elem.attrib.get("name", "")
        rid = elem.attrib.get(rid_key) or elem.attrib.get("r:id") or ""
        target = rels.get(rid, "")
        if sname and target in names:
            result.append((sname, target))
    return result


def sheet_names(path: str | Path) -> list[str] | None:
    """Return ordered sheet names from an XLSX workbook, or None if unreadable."""
    p = Path(path)
    try:
        with zipfile.ZipFile(p, "r") as zf:
            names = set(zf.namelist())
            if "xl/workbook.xml" not in names:
                return None
            wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
            sheets = [
                elem.attrib["name"]
                for elem in wb_root.iter()
                if _local_tag(elem.tag) == "sheet" and elem.attrib.get("name")
            ]
            return sheets
    except Exception:
        return None


def _decode_cell(c_elem: ET.Element, shared: list[str]) -> tuple[str, Any, str | None, bool]:
    """Return (coord, value, formula, has_cached_value)."""
    coord = c_elem.attrib.get("r", "")
    ctype = c_elem.attrib.get("t", "")
    val: Any = None
    formula: str | None = None
    has_v = False
    for child in c_elem:
        tag = _local_tag(child.tag)
        if tag == "v":
            if child.text is not None:
                has_v = child.text != ""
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
            val = "".join(t.text or "" for t in child.iter() if _local_tag(t.tag) == "t")
            has_v = val != ""
        elif tag == "f":
            formula = child.text if child.text is not None else ""
    return coord, val, formula, has_v


def dump_xlsx(path: str | Path, max_rows: int = 200) -> dict[str, Any]:
    """Read an XLSX workbook using pure stdlib, resolving rels and sharedStrings."""
    p = Path(path)
    out: dict[str, Any] = {"path": str(p), "sheets": {}, "sheet_stats": {}}
    if not p.is_file():
        out["error"] = f"File not found: {p}"
        return out
    limit = int(max_rows) if max_rows is not None else 0
    try:
        with zipfile.ZipFile(p, "r") as zf:
            names = set(zf.namelist())
            shared = _read_shared_strings(zf, names)
            for sname, target in _read_sheet_map(zf, names):
                ws_root = ET.fromstring(zf.read(target))
                rows_out: list[dict[str, Any]] = []
                total_rows = 0
                for row in ws_root.iter():
                    if _local_tag(row.tag) != "row":
                        continue
                    rnum = int(row.attrib.get("r", "0") or 0)
                    cells: dict[str, Any] = {}
                    cols: dict[str, Any] = {}
                    for c in row:
                        if _local_tag(c.tag) != "c":
                            continue
                        coord, val, formula, _ = _decode_cell(c, shared)
                        if coord and (val is not None or formula is not None):
                            cell_val = {"v": val, "f": formula} if formula is not None else val
                            cells[coord] = cell_val
                            m_col = _COL_PREFIX_RE.match(coord)
                            if m_col:
                                cols[m_col.group(1).upper()] = cell_val
                    if cells:
                        total_rows += 1
                        if limit <= 0 or len(rows_out) < limit:
                            rows_out.append({"row": rnum, "cells": cells, "cols": cols})
                out["sheets"][sname] = rows_out
                out["sheet_stats"][sname] = {
                    "total_rows": total_rows,
                    "returned_rows": len(rows_out),
                    "truncated": total_rows > len(rows_out),
                }
    except Exception as exc:
        out["error"] = str(exc)
    return out


def xlsx_cells_map(path: str | Path) -> dict[str, str]:
    """Return flat {'Sheet!A1': 'value'} map for diffing two workbooks."""
    cells: dict[str, str] = {}
    p = Path(path)
    if not p.is_file():
        return cells
    try:
        with zipfile.ZipFile(p, "r") as zf:
            names = set(zf.namelist())
            shared = _read_shared_strings(zf, names)
            for sname, target in _read_sheet_map(zf, names):
                ws_root = ET.fromstring(zf.read(target))
                for c in ws_root.iter():
                    if _local_tag(c.tag) != "c":
                        continue
                    coord, val, formula, _ = _decode_cell(c, shared)
                    if coord:
                        if val is not None:
                            cells[f"{sname}!{coord}"] = str(val)
                        elif formula is not None:
                            cells[f"{sname}!{coord}"] = f"={formula}"
    except Exception:
        pass
    return cells


def xlsx_diff_info(out_path: str | Path, inp_path: str | Path) -> dict[str, Any] | None:
    """Compare cell values between output workbook and matching input template."""
    op = Path(out_path)
    ip = Path(inp_path)
    if not ip.is_file() or not op.is_file():
        return None
    before = xlsx_cells_map(ip)
    after = xlsx_cells_map(op)
    if not before:
        return None
    changed = sorted(k for k in (set(before) | set(after)) if before.get(k) != after.get(k))
    return {"changed_cells_count": len(changed), "sample_changed_cells": changed[:20]}


def _run_libreoffice_convert(src: Path, out_dir: Path, timeout_sec: int = 45) -> Path | None:
    """Run headless LibreOffice conversion into out_dir; returns converted file path or None."""
    lo = shutil.which("libreoffice") or shutil.which("soffice")
    if not lo:
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / src.name
    if target.exists():
        try:
            target.unlink()
        except OSError:
            pass
    subprocess.check_call(
        [lo, "--headless", "--convert-to", "xlsx", "--outdir", str(out_dir), str(src)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=timeout_sec,
    )
    if target.is_file() and target.stat().st_size > 0:
        return target
    return None


def _is_error_text(val: Any) -> bool:
    if not isinstance(val, str):
        return False
    s = val.strip()
    return any(s.startswith(tok) for tok in ERROR_TOKENS)


def audit_xlsx(
    path: str | Path,
    require_cached_values: bool = False,
    recalc_check: bool = False,
    expected_sheets: list[str] | None = None,
) -> dict[str, Any]:
    """Validate OOXML structure, namespace hygiene, cell order, numeric types, and formula errors.

    Returns:
        {ok, issues, sheets, formula_cells, uncached_formula_cells, errors}
    """
    p = Path(path)
    issues: list[str] = []
    errors: list[dict[str, str]] = []
    formula_cells = 0
    uncached_formula_cells = 0
    main_prefix = f"{{{MAIN_NS}}}"

    if not p.is_file():
        return {
            "ok": False,
            "issues": [f"XLSX_MISSING: {p}"],
            "sheets": [],
            "formula_cells": 0,
            "uncached_formula_cells": 0,
            "errors": [{"code": "XLSX_MISSING", "detail": str(p)}],
        }

    out_sheets = sheet_names(p)
    if out_sheets is None:
        return {
            "ok": False,
            "issues": [f"XLSX_CORRUPT: {p}: cannot read xl/workbook.xml"],
            "sheets": [],
            "formula_cells": 0,
            "uncached_formula_cells": 0,
            "errors": [{"code": "XLSX_CORRUPT", "detail": f"{p.name}: unreadable xl/workbook.xml"}],
        }

    if expected_sheets is not None and out_sheets != expected_sheets:
        issues.append(f"XLSX_SHEETS_CHANGED: {p.name} got={out_sheets} expected={expected_sheets}")
        errors.append({"code": "XLSX_SHEETS_CHANGED", "detail": f"got={out_sheets} expected={expected_sheets}"})

    def _scan_workbook(target_path: Path, is_recalc: bool = False) -> tuple[int, int]:
        f_count = 0
        u_count = 0
        label = f"{p.name}[recalc]" if is_recalc else p.name
        try:
            with zipfile.ZipFile(target_path, "r") as zf:
                names = set(zf.namelist())
                sheet_files = sorted(
                    n for n in names if n.startswith("xl/worksheets/") and n.endswith(".xml")
                )
                for sf in sheet_files:
                    root = ET.fromstring(zf.read(sf))
                    if not is_recalc and root.tag != f"{main_prefix}worksheet":
                        msg = f"XLSX_BAD_XML_NAMESPACE: {label}!{sf} root={root.tag!r}"
                        issues.append(msg)
                        errors.append({"code": "XLSX_BAD_XML_NAMESPACE", "detail": msg})
                        if len(issues) >= 20:
                            return f_count, u_count

                    for elem in root.iter():
                        local = _local_tag(elem.tag)
                        if local == "row" and not is_recalc:
                            prev_ci = 0
                            for ch_el in elem:
                                if _local_tag(ch_el.tag) != "c":
                                    continue
                                ref = ch_el.attrib.get("r", "")
                                if not ch_el.tag.startswith(main_prefix):
                                    msg = f"XLSX_BAD_XML_NAMESPACE: {label}!{sf} un-namespaced <c> ref={ref!r}"
                                    issues.append(msg)
                                    errors.append({"code": "XLSX_BAD_XML_NAMESPACE", "detail": msg})
                                m = _COL_PREFIX_RE.match(ref)
                                ci = col_letters_to_idx(m.group(1)) if m else -1
                                if ci > 0 and prev_ci > 0 and ci <= prev_ci:
                                    msg = f"XLSX_CELL_ORDER_ERROR: {label}!{sf} row={elem.attrib.get('r', '?')} ref={ref!r}"
                                    issues.append(msg)
                                    errors.append({"code": "XLSX_CELL_ORDER_ERROR", "detail": msg})
                                if ci > 0:
                                    prev_ci = ci
                                if len(issues) >= 20:
                                    return f_count, u_count
                            continue

                        if local != "c":
                            continue

                        ref = elem.attrib.get("r", "?")
                        ctype = elem.attrib.get("t", "")
                        has_f = False
                        has_v = False
                        v_text: str | None = None
                        for child in elem:
                            ctag = _local_tag(child.tag)
                            if ctag == "f":
                                has_f = True
                            elif ctag == "v":
                                v_text = child.text
                                if v_text is not None and v_text.strip() != "":
                                    has_v = True

                        if has_f and not is_recalc:
                            f_count += 1
                            if not has_v:
                                u_count += 1

                        if ctype == "e" or _is_error_text(v_text):
                            msg = f"XLSX_FORMULA_ERROR: {label}!{sf}!{ref}={v_text!r}"
                            if msg not in issues:
                                issues.append(msg)
                                errors.append({"code": "XLSX_FORMULA_ERROR", "detail": f"{sf}!{ref}={v_text!r}"})
                        elif not is_recalc and ctype in ("", "n") and has_v and v_text is not None:
                            try:
                                float(v_text.strip())
                            except ValueError:
                                msg = (
                                    f"XLSX_INVALID_NUMERIC_CELL: {label}!{sf}!{ref}={v_text!r} "
                                    "(raw string written into numeric XML cell; use extract.py xlsx-patch)"
                                )
                                issues.append(msg)
                                errors.append({"code": "XLSX_INVALID_NUMERIC_CELL", "detail": f"{sf}!{ref}={v_text!r}"})

                        if len(issues) >= 20:
                            return f_count, u_count
        except Exception as exc:
            msg = f"XLSX_CORRUPT: {label}: {exc}"
            issues.append(msg)
            errors.append({"code": "XLSX_CORRUPT", "detail": str(exc)})
        return f_count, u_count

    formula_cells, uncached_formula_cells = _scan_workbook(p, is_recalc=False)

    if require_cached_values and uncached_formula_cells > 0:
        msg = f"XLSX_UNCACHED_FORMULAS: {p.name} has {uncached_formula_cells}/{formula_cells} formula cell(s) without cached values"
        issues.append(msg)
        errors.append({"code": "XLSX_UNCACHED_FORMULAS", "detail": msg})

    recalc_checked = False
    if recalc_check and len(issues) < 20:
        try:
            recalc_subdir = RECALC_DIR / "audit_ro"
            recalc_p = _run_libreoffice_convert(p, recalc_subdir, timeout_sec=45)
            if recalc_p is not None:
                recalc_checked = True
                _scan_workbook(recalc_p, is_recalc=True)
        except Exception as exc:
            msg = f"LIBREOFFICE_RECALC_FAILED: {p.name}: {exc}"
            issues.append(msg)
            errors.append({"code": "LIBREOFFICE_RECALC_FAILED", "detail": str(exc)})

    return {
        "ok": len(issues) == 0,
        "issues": issues,
        "sheets": out_sheets,
        "formula_cells": formula_cells,
        "uncached_formula_cells": uncached_formula_cells,
        "errors": errors,
        "recalc_checked": recalc_checked,
    }


def patch_xlsx(
    src: str | Path,
    dst: str | Path,
    edits: dict[str, Any],
    default_sheet: str = "",
    from_scratch: bool = False,
) -> dict[str, Any]:
    """Surgically patch cell values/formulas in an XLSX workbook using pure stdlib.

    Split XLSX mode:
    - from_scratch=False (default, template editing): patches XML preserving styles,
      other sheets, and existing formulas; copies to /tmp/work/recalc/ for READ-ONLY
      LibreOffice formula-error checking; NEVER overwrites `dst` with LO output.
    - from_scratch=True: runs LibreOffice conversion and writes recalculated workbook
      back to `dst` so cached formula values are populated.
    """
    src_p = Path(src)
    dst_p = Path(dst)
    if not src_p.is_file():
        return {"ok": False, "error": f"Source file not found: {src_p}"}
    if not isinstance(edits, dict):
        return {"ok": False, "error": "edits must be a dict mapping cell refs to values"}

    with zipfile.ZipFile(src_p, "r") as zf:
        names = list(zf.namelist())
        contents = {n: zf.read(n) for n in names}
        if "xl/workbook.xml" not in contents:
            return {"ok": False, "error": f"Invalid XLSX (missing xl/workbook.xml): {src_p}"}
        sheet_pairs = _read_sheet_map(zf, set(names))
    if not sheet_pairs:
        return {"ok": False, "error": "No worksheets found in workbook"}

    sheet_to_xml = dict(sheet_pairs)
    sheet_order = [name for name, _ in sheet_pairs]

    # Expand flat {"D5": val} / {"Sheet1!D5": val} AND nested {"Sheet1": {"D5": val}} dicts.
    flat_pairs: list[tuple[str, str, Any]] = []
    for k, val in edits.items():
        key = str(k).strip()
        key_unquoted = key.strip("'")
        if "!" not in key and isinstance(val, dict):
            if key_unquoted in sheet_to_xml:
                for sub_k, sub_v in val.items():
                    flat_pairs.append((key_unquoted, str(sub_k).strip(), sub_v))
                continue
            return {
                "ok": False,
                "error": (
                    f"Nested dict key {key!r} is not a valid worksheet name "
                    f"(available: {sheet_order}). Use 'D5', 'Sheet1!D5', or {{sheet: {{cell: scalar}}}}."
                ),
            }
        if "!" in key:
            sname, cref = key.split("!", 1)
            sname = sname.strip().strip("'")
        else:
            sname = default_sheet.strip() or sheet_order[0]
            cref = key
        flat_pairs.append((sname, cref.strip(), val))

    by_sheet: dict[str, dict[str, Any]] = {}
    updated: list[str] = []
    for sname, cref, val in flat_pairs:
        if sname not in sheet_to_xml:
            return {
                "ok": False,
                "error": f"Sheet {sname!r} not found (available: {sheet_order})",
            }
        if isinstance(val, (dict, list)):
            return {
                "ok": False,
                "error": (
                    f"Invalid cell value for {sname}!{cref}: expected scalar "
                    f"(str/int/float/bool/None), got {type(val).__name__}"
                ),
            }
        cref_u = cref.upper()
        m_ref = _STRICT_CELL_REF_RE.fullmatch(cref_u)
        if (
            not m_ref
            or col_letters_to_idx(m_ref.group(1)) > _MAX_EXCEL_COL
            or int(m_ref.group(2)) > _MAX_EXCEL_ROW
        ):
            return {
                "ok": False,
                "error": (
                    f"Invalid Excel cell reference {cref!r} for sheet {sname!r} "
                    f"(expected A1-style ref matching ^[A-Z]{{1,3}}[1-9]\\d{{0,6}}$ within XFD1048576)"
                ),
            }
        by_sheet.setdefault(sname, {})[cref_u] = val
        updated.append(f"{sname}!{cref_u}")

    dst_p.parent.mkdir(parents=True, exist_ok=True)
    if src_p.resolve() != dst_p.resolve():
        shutil.copy2(src_p, dst_p)

    for sname, cell_updates in by_sheet.items():
        xml_path = sheet_to_xml[sname]
        raw_xml = contents[xml_path]
        _register_xml_namespaces(raw_xml)
        ws_root = ET.fromstring(raw_xml)
        sheet_data = ws_root.find(f"{{{MAIN_NS}}}sheetData")
        if sheet_data is None:
            sheet_data = ET.SubElement(ws_root, f"{{{MAIN_NS}}}sheetData")

        rows_map: dict[int, ET.Element] = {}
        for r_elem in sheet_data.findall(f"{{{MAIN_NS}}}row"):
            r_attr = r_elem.attrib.get("r", "")
            if r_attr.isdigit():
                rows_map[int(r_attr)] = r_elem

        for cref_u, val in cell_updates.items():
            rnum, cidx = split_cell_ref(cref_u)
            r_elem = rows_map.get(rnum)
            if r_elem is None:
                r_elem = ET.Element(f"{{{MAIN_NS}}}row", {"r": str(rnum)})
                inserted = False
                for pos, ex_r in enumerate(list(sheet_data)):
                    ex_ra = ex_r.attrib.get("r", "")
                    if ex_ra.isdigit() and int(ex_ra) > rnum:
                        sheet_data.insert(pos, r_elem)
                        inserted = True
                        break
                if not inserted:
                    sheet_data.append(r_elem)
                rows_map[rnum] = r_elem

            target_c: ET.Element | None = None
            for c_el in r_elem.findall(f"{{{MAIN_NS}}}c"):
                if c_el.attrib.get("r", "").upper() == cref_u:
                    target_c = c_el
                    break

            style_attr = target_c.attrib.get("s") if target_c is not None else None
            if target_c is None:
                target_c = ET.Element(f"{{{MAIN_NS}}}c", {"r": cref_u})
                inserted_c = False
                for pos, ex_c in enumerate(list(r_elem)):
                    ex_ref = ex_c.attrib.get("r", "")
                    try:
                        _, ex_cidx = split_cell_ref(ex_ref)
                    except ValueError:
                        ex_cidx = 10**9
                    if ex_cidx > cidx:
                        r_elem.insert(pos, target_c)
                        inserted_c = True
                        break
                if not inserted_c:
                    r_elem.append(target_c)
            else:
                for ch in list(target_c):
                    target_c.remove(ch)
                target_c.attrib.clear()
                target_c.attrib["r"] = cref_u

            if style_attr is not None:
                target_c.attrib["s"] = style_attr

            if val is None:
                pass
            elif isinstance(val, bool):
                target_c.attrib["t"] = "b"
                v_el = ET.SubElement(target_c, f"{{{MAIN_NS}}}v")
                v_el.text = "1" if val else "0"
            elif isinstance(val, (int, float)):
                v_el = ET.SubElement(target_c, f"{{{MAIN_NS}}}v")
                v_el.text = str(val)
            else:
                s_val = str(val)
                if s_val.startswith("="):
                    f_el = ET.SubElement(target_c, f"{{{MAIN_NS}}}f")
                    f_el.text = s_val[1:]
                else:
                    target_c.attrib["t"] = "inlineStr"
                    is_el = ET.SubElement(target_c, f"{{{MAIN_NS}}}is")
                    t_el = ET.SubElement(is_el, f"{{{MAIN_NS}}}t")
                    if s_val.startswith(" ") or s_val.endswith(" ") or "\n" in s_val:
                        t_el.attrib[f"{{{XML_NS}}}space"] = "preserve"
                    t_el.text = s_val

        contents[xml_path] = ET.tostring(ws_root, encoding="utf-8", xml_declaration=True)

    with zipfile.ZipFile(dst_p, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        for n in names:
            zout.writestr(n, contents[n])

    # Split XLSX mode:
    # - Template edit (from_scratch=False): read-only LO check in /tmp/work/recalc/, NEVER overwrite dst.
    # - From-scratch (from_scratch=True): LO recalc write-back to populate cached values.
    recalced_written = False
    recalc_checked = False
    recalc_errors: list[str] = []
    if shutil.which("libreoffice") or shutil.which("soffice"):
        recalc_subdir = RECALC_DIR / ("scratch_wb" if from_scratch else "patch_ro")
        try:
            recalc_p = _run_libreoffice_convert(dst_p, recalc_subdir, timeout_sec=35)
            if recalc_p is not None:
                recalc_checked = True
                ro_audit = audit_xlsx(recalc_p, require_cached_values=False, recalc_check=False)
                recalc_errors = [
                    e for e in ro_audit["issues"]
                    if "XLSX_FORMULA_ERROR" in e or "XLSX_CORRUPT" in e
                ]
                if from_scratch:
                    shutil.copy2(recalc_p, dst_p)
                    recalced_written = True
        except Exception as exc:
            recalc_errors.append(f"LIBREOFFICE_RECALC_FAILED: {exc}")

    post = audit_xlsx(dst_p, require_cached_values=from_scratch, recalc_check=False)
    all_issues = post["issues"] + [e for e in recalc_errors if e not in post["issues"]]
    return {
        "ok": len(all_issues) == 0,
        "dst": str(dst_p),
        "updated_cells": updated,
        "method": "stdlib_xml",
        "from_scratch": bool(from_scratch),
        "recalculated_written": recalced_written,
        "recalc_checked": recalc_checked,
        "recalc_errors": recalc_errors,
        "issues": all_issues,
        "formula_cells": post["formula_cells"],
        "uncached_formula_cells": post["uncached_formula_cells"],
    }


def _extract_docx_paragraph(p_elem: ET.Element, w_ns: str) -> str:
    segs: list[str] = []
    for r in p_elem.iter(f"{w_ns}r"):
        rpr = r.find(f"{w_ns}rPr")
        is_strike = False
        if rpr is not None:
            for tag_name in ("strike", "dstrike"):
                st_el = rpr.find(f"{w_ns}{tag_name}")
                if st_el is not None:
                    val = st_el.attrib.get(f"{w_ns}val", st_el.attrib.get("val", "1")).lower()
                    if val not in ("0", "false", "none", "off"):
                        is_strike = True
                        break
        parts: list[str] = []
        for child in r:
            local = _local_tag(child.tag)
            if local == "t" and child.text:
                parts.append(child.text)
            elif local == "tab":
                parts.append("\t")
            elif local in ("br", "cr"):
                parts.append("\n")
        txt = "".join(parts)
        if not txt:
            continue
        segs.append(f"[STRIKETHROUGH: {txt}]" if is_strike else txt)
    return "".join(segs).strip()


def _extract_docx_xml_part(xml_bytes: bytes) -> list[str]:
    w_ns = f"{{{W_NS}}}"
    root = ET.fromstring(xml_bytes)
    container = root.find(f"{w_ns}body")
    if container is None:
        container = root
    lines: list[str] = []
    for child in container:
        if child.tag == f"{w_ns}p":
            ln = _extract_docx_paragraph(child, w_ns)
            if ln:
                lines.append(ln)
        elif child.tag == f"{w_ns}tbl":
            for tr in child.findall(f"{w_ns}tr"):
                cells = [
                    " ".join(s for s in (_extract_docx_paragraph(pe, w_ns) for pe in tc.findall(f"{w_ns}p")) if s)
                    for tc in tr.findall(f"{w_ns}tc")
                ]
                if any(cells):
                    lines.append(" | ".join(cells))
    return lines


def dump_docx(path: str | Path) -> str:
    """Pure-stdlib DOCX text extractor preserving [STRIKETHROUGH: ...] and table structure."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"DOCX file not found: {p}")
    lines: list[str] = []
    with zipfile.ZipFile(p, "r") as zf:
        names = set(zf.namelist())
        if "word/document.xml" not in names:
            raise ValueError(f"Invalid DOCX (missing word/document.xml): {p}")
        headers = sorted(n for n in names if n.startswith("word/header") and n.endswith(".xml"))
        footers = sorted(n for n in names if n.startswith("word/footer") and n.endswith(".xml"))
        for hf in headers:
            hlines = _extract_docx_xml_part(zf.read(hf))
            if hlines:
                lines.extend(hlines)
        lines.extend(_extract_docx_xml_part(zf.read("word/document.xml")))
        for ff in footers:
            flines = _extract_docx_xml_part(zf.read(ff))
            if flines:
                lines.extend(flines)
    return "\n".join(lines)


def _idx_to_col_letters(idx: int) -> str:
    """Convert 1-based column index (1 -> 'A', 27 -> 'AA') to Excel column letters."""
    out: list[str] = []
    n = int(idx)
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out.append(chr(ord("A") + rem))
    return "".join(reversed(out)) or "A"


def create_xlsx(
    dst: str | Path,
    sheets_spec: Any,
    *,
    recalc: bool = True,
) -> dict[str, Any]:
    """Create a valid multi-sheet `.xlsx` workbook from scratch using pure stdlib + optional LO recalc.

    Accepted `sheets_spec` shapes:
      - `{"Sheet1": [[val, ...], ...], "Sheet2": [...]}`
      - `[{"name": "Sheet1", "rows": [[...] | {"A": val, ...}], "col_widths": {"A": 20}}, ...]`
      - `{"sheets": <either shape above>}`
    """
    from xml.sax.saxutils import escape as _xml_esc

    spec = sheets_spec.get("sheets") if isinstance(sheets_spec, dict) and "sheets" in sheets_spec else sheets_spec
    norm_sheets: list[tuple[str, list[Any], dict[str, float]]] = []
    if isinstance(spec, dict):
        for sname, rows in spec.items():
            norm_sheets.append((str(sname)[:31] or "Sheet1", list(rows or []), {}))
    elif isinstance(spec, list):
        for idx, item in enumerate(spec, start=1):
            if not isinstance(item, dict):
                continue
            sname = str(item.get("name") or f"Sheet{idx}")[:31] or f"Sheet{idx}"
            rows = list(item.get("rows") or [])
            cw = item.get("col_widths") if isinstance(item.get("col_widths"), dict) else {}
            norm_sheets.append((sname, rows, {str(k).upper(): float(v) for k, v in cw.items() if str(k).strip()}))
    else:
        return {"ok": False, "issues": ["CREATE_XLSX_INVALID_SPEC: expected dict or list of sheets"]}

    if not norm_sheets:
        return {"ok": False, "issues": ["CREATE_XLSX_EMPTY_SPEC: no sheets supplied"]}

    dst_p = Path(dst)
    dst_p.parent.mkdir(parents=True, exist_ok=True)

    # Deduplicate sheet names safely (Excel forbids duplicate names and []:*?/\)
    used_names: set[str] = set()
    clean_sheets: list[tuple[str, list[Any], dict[str, float]]] = []
    for idx, (raw_name, rows, cw) in enumerate(norm_sheets, start=1):
        safe = re.sub(r"[\[\]:*?/\\]", "_", raw_name).strip() or f"Sheet{idx}"
        safe = safe[:31]
        cand = safe
        n = 2
        while cand.lower() in used_names:
            suf = f"_{n}"
            cand = safe[: 31 - len(suf)] + suf
            n += 1
        used_names.add(cand.lower())
        clean_sheets.append((cand, rows, cw))

    def _build_cell_xml(coord: str, val: Any) -> str:
        if val is None:
            return ""
        if isinstance(val, bool):
            return f'<c r="{coord}" t="b"><v>{1 if val else 0}</v></c>'
        if isinstance(val, (int, float)):
            if isinstance(val, float) and (val != val or val in (float("inf"), float("-inf"))):
                return f'<c r="{coord}" t="inlineStr"><is><t>{_xml_esc(str(val))}</t></is></c>'
            return f'<c r="{coord}"><v>{val}</v></c>'
        s_val = str(val)
        if s_val.startswith("="):
            return f'<c r="{coord}"><f>{_xml_esc(s_val[1:])}</f></c>'
        space_attr = ' xml:space="preserve"' if (s_val.startswith(" ") or s_val.endswith(" ") or "\n" in s_val) else ""
        return f'<c r="{coord}" t="inlineStr"><is><t{space_attr}>{_xml_esc(s_val)}</t></is></c>'

    def _build_sheet_xml(rows: list[Any], col_widths: dict[str, float]) -> bytes:
        cols_xml = ""
        if col_widths:
            col_entries: list[str] = []
            for col_l, width in sorted(col_widths.items(), key=lambda kv: col_letters_to_idx(kv[0])):
                cidx = col_letters_to_idx(col_l)
                if 1 <= cidx <= _MAX_EXCEL_COL and width > 0:
                    col_entries.append(f'<col min="{cidx}" max="{cidx}" width="{width:.2f}" customWidth="1"/>')
            if col_entries:
                cols_xml = "<cols>" + "".join(col_entries) + "</cols>"

        row_chunks: list[str] = []
        for r_idx, row in enumerate(rows, start=1):
            cells_xml: list[str] = []
            if isinstance(row, dict):
                # Accept {"A": val, ...} or {"row": N, "cells": {...}}
                actual_r = int(row["row"]) if isinstance(row.get("row"), int) and row["row"] >= 1 else r_idx
                mapping = row["cols"] if isinstance(row.get("cols"), dict) else (row["cells"] if isinstance(row.get("cells"), dict) else row)
                pairs: list[tuple[int, str, Any]] = []
                for k, v in mapping.items():
                    ks = str(k).strip().upper()
                    m_cr = _STRICT_CELL_REF_RE.fullmatch(ks)
                    if m_cr:
                        cidx = col_letters_to_idx(m_cr.group(1))
                        coord = f"{m_cr.group(1)}{actual_r}"
                    elif ks.isalpha():
                        cidx = col_letters_to_idx(ks)
                        coord = f"{ks}{actual_r}"
                    else:
                        continue
                    pairs.append((cidx, coord, v))
                for _, coord, v in sorted(pairs, key=lambda t: t[0]):
                    cx = _build_cell_xml(coord, v)
                    if cx:
                        cells_xml.append(cx)
                if cells_xml:
                    row_chunks.append(f'<row r="{actual_r}">' + "".join(cells_xml) + "</row>")
            elif isinstance(row, (list, tuple)):
                for c_idx, v in enumerate(row, start=1):
                    coord = f"{_idx_to_col_letters(c_idx)}{r_idx}"
                    cx = _build_cell_xml(coord, v)
                    if cx:
                        cells_xml.append(cx)
                if cells_xml:
                    row_chunks.append(f'<row r="{r_idx}">' + "".join(cells_xml) + "</row>")

        xml_str = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<worksheet xmlns="{MAIN_NS}" xmlns:r="{REL_NS}">'
            f"{cols_xml}"
            "<sheetData>"
            + "".join(row_chunks)
            + "</sheetData>"
            "</worksheet>"
        )
        return xml_str.encode("utf-8")

    overrides = "".join(
        f'<Override PartName="/xl/worksheets/sheet{i}.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        for i in range(1, len(clean_sheets) + 1)
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/styles.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        f"{overrides}</Types>"
    ).encode("utf-8")

    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/>'
        "</Relationships>"
    ).encode("utf-8")

    sheets_xml = "".join(
        f'<sheet name="{_xml_esc(sname)}" sheetId="{i}" r:id="rId{i}"/>'
        for i, (sname, _, _) in enumerate(clean_sheets, start=1)
    )
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<workbook xmlns="{MAIN_NS}" xmlns:r="{REL_NS}">'
        f"<sheets>{sheets_xml}</sheets>"
        "</workbook>"
    ).encode("utf-8")

    wb_rels_items = "".join(
        f'<Relationship Id="rId{i}" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        f'Target="worksheets/sheet{i}.xml"/>'
        for i in range(1, len(clean_sheets) + 1)
    )
    styles_rid = len(clean_sheets) + 1
    wb_rels_items += (
        f'<Relationship Id="rId{styles_rid}" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
        'Target="styles.xml"/>'
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f"{wb_rels_items}</Relationships>"
    ).encode("utf-8")

    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<styleSheet xmlns="{MAIN_NS}">'
        '<fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>'
        '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/></cellXfs>'
        "</styleSheet>"
    ).encode("utf-8")

    with zipfile.ZipFile(dst_p, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        zout.writestr("[Content_Types].xml", content_types)
        zout.writestr("_rels/.rels", root_rels)
        zout.writestr("xl/workbook.xml", workbook_xml)
        zout.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zout.writestr("xl/styles.xml", styles_xml)
        for i, (_, rows, cw) in enumerate(clean_sheets, start=1):
            zout.writestr(f"xl/worksheets/sheet{i}.xml", _build_sheet_xml(rows, cw))

    recalced_written = False
    recalc_checked = False
    recalc_errors: list[str] = []
    if recalc and (shutil.which("libreoffice") or shutil.which("soffice")):
        try:
            recalc_p = _run_libreoffice_convert(dst_p, RECALC_DIR / "create_wb", timeout_sec=35)
            if recalc_p is not None:
                recalc_checked = True
                ro_audit = audit_xlsx(recalc_p, require_cached_values=False, recalc_check=False)
                recalc_errors = [
                    e for e in ro_audit["issues"]
                    if "XLSX_FORMULA_ERROR" in e or "XLSX_CORRUPT" in e
                ]
                if not recalc_errors:
                    shutil.copy2(recalc_p, dst_p)
                    recalced_written = True
        except Exception as exc:
            recalc_errors.append(f"LIBREOFFICE_RECALC_FAILED: {exc}")

    post = audit_xlsx(dst_p, require_cached_values=recalced_written, recalc_check=False)
    all_issues = post["issues"] + [e for e in recalc_errors if e not in post["issues"]]
    return {
        "ok": len(all_issues) == 0,
        "dst": str(dst_p),
        "sheets": [sname for sname, _, _ in clean_sheets],
        "method": "stdlib_create_xlsx",
        "recalculated_written": recalced_written,
        "recalc_checked": recalc_checked,
        "recalc_errors": recalc_errors,
        "issues": all_issues,
        "formula_cells": post["formula_cells"],
        "uncached_formula_cells": post["uncached_formula_cells"],
    }


__all__ = [
    "ERROR_TOKENS",
    "MAIN_NS",
    "REL_NS",
    "W_NS",
    "audit_xlsx",
    "col_letters_to_idx",
    "create_xlsx",
    "dump_docx",
    "dump_xlsx",
    "patch_xlsx",
    "sheet_names",
    "split_cell_ref",
    "xlsx_cells_map",
    "xlsx_diff_info",
]
