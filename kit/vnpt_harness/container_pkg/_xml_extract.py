"""Pure-stdlib XML extractor supporting Vietnamese e-invoice (<HDon>/<DLHDon>) and generic XML."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _find_child(elem: ET.Element | None, name: str) -> ET.Element | None:
    if elem is None:
        return None
    for ch in elem:
        if _local(ch.tag) == name:
            return ch
    return None


def _find_children(elem: ET.Element | None, name: str) -> list[ET.Element]:
    if elem is None:
        return []
    return [ch for ch in elem if _local(ch.tag) == name]


def _find_desc(elem: ET.Element | None, name: str) -> ET.Element | None:
    if elem is None:
        return None
    for node in elem.iter():
        if _local(node.tag) == name:
            return node
    return None


def _text(elem: ET.Element | None, child_name: str | None = None) -> str | None:
    target = _find_child(elem, child_name) if child_name else elem
    if target is None or target.text is None:
        return None
    val = target.text.strip()
    return val if val != "" else None


def _extra_fields(elem: ET.Element | None) -> dict[str, str]:
    out: dict[str, str] = {}
    ttkhac = _find_child(elem, "TTKhac")
    if ttkhac is None:
        return out
    for ttin in _find_children(ttkhac, "TTin"):
        k = _text(ttin, "TTruong")
        v = _text(ttin, "DLieu")
        if k and v is not None:
            out[k] = v
    return out


def is_vn_einvoice(root: ET.Element) -> bool:
    """Return True if XML element follows Vietnamese e-invoice (<HDon>/<DLHDon>) schema."""
    root_name = _local(root.tag)
    if root_name in ("HDon", "DLHDon"):
        return True
    return _find_desc(root, "DLHDon") is not None


def _parse_party(elem: ET.Element | None) -> dict[str, Any]:
    if elem is None:
        return {}
    party: dict[str, Any] = {}
    for key in ("Ten", "MST", "DChi", "MKHang", "HVTNMHang", "SDThoai", "DCTDTu", "STKNHang", "TNHang", "Website", "MDVQHNSach", "CCCD"):
        val = _text(elem, key)
        if val is not None:
            party[key] = val
    extras = _extra_fields(elem)
    if extras:
        party["extra"] = extras
    return party


def parse_vn_einvoice(root: ET.Element) -> dict[str, Any]:
    """Extract structured Vietnamese e-invoice fields from <HDon>/<DLHDon> XML."""
    found_dlhdon = _find_desc(root, "DLHDon")
    dlhdon = root if _local(root.tag) == "DLHDon" else (found_dlhdon if found_dlhdon is not None else root)
    ttchung = _find_child(dlhdon, "TTChung")
    ndhdon = _find_child(dlhdon, "NDHDon")
    nban = _find_child(ndhdon, "NBan")
    nmua = _find_child(ndhdon, "NMua")
    dshhdvu = _find_child(ndhdon, "DSHHDVu")
    ttoan = _find_child(ndhdon, "TToan")

    header: dict[str, Any] = {}
    for key in (
        "PBan", "THDon", "KHMSHDon", "KHHDon", "SHDon", "NLap",
        "DVTTe", "TGia", "HTTToan", "MSTTCGP", "SBKe", "NBKe",
    ):
        val = _text(ttchung, key)
        if val is not None:
            header[key] = val
    if dlhdon.attrib.get("Id"):
        header["dlhdon_id"] = dlhdon.attrib["Id"]
    mccqt = _text(root, "MCCQT") or _text(_find_desc(root, "MCCQT"))
    if mccqt:
        header["MCCQT"] = mccqt
    mtcuu = _text(ttchung, "MTCuu") or _text(_find_desc(root, "MTCuu"))
    if mtcuu:
        header["MTCuu"] = mtcuu

    items: list[dict[str, Any]] = []
    for hhdvu in _find_children(dshhdvu, "HHDVu"):
        item: dict[str, Any] = {}
        for key in ("TChat", "STT", "MHHDVu", "THHDVu", "DVTinh", "SLuong", "DGia", "TLCKhau", "STCKhau", "ThTien", "TSuat", "TThue"):
            val = _text(hhdvu, key)
            if val is not None:
                item[key] = val
        extras = _extra_fields(hhdvu)
        if extras:
            item["extra"] = extras
        if item:
            items.append(item)

    tax_breakdown: list[dict[str, Any]] = []
    thttltsuat = _find_child(ttoan, "THTTLTSuat")
    for ltsuat in _find_children(thttltsuat, "LTSuat"):
        row = {}
        for key in ("TSuat", "ThTien", "TThue"):
            val = _text(ltsuat, key)
            if val is not None:
                row[key] = val
        if row:
            tax_breakdown.append(row)

    totals: dict[str, Any] = {}
    for key in ("TgTCThue", "TgTThue", "TTCKTMai", "TgTTTBSo", "TgTTTBChu"):
        val = _text(ttoan, key)
        if val is not None:
            totals[key] = val
    ttoan_extras = _extra_fields(ttoan)
    if ttoan_extras:
        totals["extra"] = ttoan_extras

    dscks = _find_desc(root, "DSCKS")
    sig_present = dscks is not None and any(_local(n.tag) == "Signature" for n in dscks.iter())

    return {
        "schema": "vn_einvoice",
        "header": header,
        "seller": _parse_party(nban),
        "buyer": _parse_party(nmua),
        "items": items,
        "item_count": len(items),
        "tax_breakdown": tax_breakdown,
        "totals": totals,
        "signature_present": sig_present,
    }


def xml_to_dict(elem: ET.Element) -> Any:
    """Convert any XML element tree into a compact JSON-serializable structure."""
    children = list(elem)
    attrs = {_local(k): v for k, v in elem.attrib.items()}
    text = (elem.text or "").strip()
    if not children and not attrs:
        return text
    node: dict[str, Any] = {}
    if attrs:
        node["@attrs"] = attrs
    if text:
        node["#text"] = text
    for ch in children:
        key = _local(ch.tag)
        val = xml_to_dict(ch)
        if key in node:
            existing = node[key]
            if isinstance(existing, list):
                existing.append(val)
            else:
                node[key] = [existing, val]
        else:
            node[key] = val
    return node


def extract_xml(path: str | Path, force_generic: bool = False) -> dict[str, Any]:
    """Parse an XML file; extracts Vietnamese e-invoice structure when detected."""
    p = Path(path)
    if not p.is_file():
        return {"ok": False, "path": str(p), "error": f"File not found: {p}"}
    try:
        raw = p.read_bytes()
        root = ET.fromstring(raw)
    except Exception as exc:
        return {"ok": False, "path": str(p), "error": f"XML parse error: {exc}"}

    if not force_generic and is_vn_einvoice(root):
        parsed = parse_vn_einvoice(root)
        parsed["ok"] = True
        parsed["path"] = str(p)
        parsed["root_tag"] = _local(root.tag)
        return parsed

    return {
        "ok": True,
        "path": str(p),
        "schema": "generic",
        "root_tag": _local(root.tag),
        "data": xml_to_dict(root),
    }


def xml_schema_summary(path: str | Path) -> dict[str, Any]:
    """Return lightweight schema summary of an XML file for introspect-schemas."""
    p = Path(path)
    try:
        root = ET.fromstring(p.read_bytes())
    except Exception as exc:
        return {"path": str(p), "error": str(exc)}
    child_tags = sorted({_local(ch.tag) for ch in root})
    all_tags = sorted({_local(n.tag) for n in root.iter()})
    return {
        "path": str(p),
        "root_tag": _local(root.tag),
        "is_vn_einvoice": is_vn_einvoice(root),
        "top_level_tags": child_tags[:30],
        "unique_tag_count": len(all_tags),
        "sample_tags": all_tags[:40],
    }


__all__ = [
    "extract_xml",
    "is_vn_einvoice",
    "parse_vn_einvoice",
    "xml_schema_summary",
    "xml_to_dict",
]
