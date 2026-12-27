#!/usr/bin/env python3
"""Unified pure-stdlib GUI driver for gui.local:8000 HTTP API and DISPLAY=:99 X11."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import shutil
import struct
import subprocess
import time
import urllib.request
import zlib
from pathlib import Path
from typing import Any

GUI_DIR = Path("/tmp/work/gui")
META_FILE = GUI_DIR / "meta.json"
MAX_SAVED_FRAMES = 12
TASKBAR_RIGHT_CLICK_Y = 692
SETTLE_INITIAL_SEC = 0.25
SETTLE_POLL_INTERVAL_SEC = 0.20
SETTLE_POLL_CAP_SEC = 1.50
SETTLE_DIFF_THRESHOLD_PCT = 0.05


def _ensure_gui_dir() -> None:
    GUI_DIR.mkdir(parents=True, exist_ok=True)


def _load_meta() -> dict[str, Any]:
    if META_FILE.is_file():
        try:
            return json.loads(META_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"seq": 0, "last_raw": None}


def _save_meta(meta: dict[str, Any]) -> None:
    _ensure_gui_dir()
    META_FILE.write_text(json.dumps(meta), encoding="utf-8")


def _detect_mode() -> str:
    return "http" if Path("/app/.gui_token").is_file() else "x11"


def _http_token() -> str:
    return Path("/app/.gui_token").read_text(encoding="utf-8").strip()


def _prune_old_frames(keep: int = MAX_SAVED_FRAMES) -> None:
    """Keep only the latest `keep` raw/annotated/crop PNG frames in /tmp/work/gui/."""
    for pattern in ("frame_*.png", "annotated_*.png", "crop_*.png"):
        files = sorted(GUI_DIR.glob(pattern), key=lambda p: p.stat().st_mtime_ns if p.exists() else 0)
        if len(files) > keep:
            for old in files[:-keep]:
                try:
                    old.unlink()
                except OSError:
                    pass


def _capture_raw_bytes(mode: str) -> bytes:
    _ensure_gui_dir()
    if mode == "http":
        req = urllib.request.Request(
            "http://gui.local:8000/v1/screenshot",
            headers={"Authorization": f"Bearer {_http_token()}"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.read()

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


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _png_decode_rgb(raw_bytes: bytes) -> tuple[int, int, bytearray] | None:
    """Pure-stdlib PNG decoder for 8-bit RGB/RGBA non-interlaced screenshots."""
    if raw_bytes[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    pos = 8
    w = h = bit_depth = color_type = 0
    idat = bytearray()
    n = len(raw_bytes)
    while pos + 8 <= n:
        length = struct.unpack(">I", raw_bytes[pos : pos + 4])[0]
        ctype = raw_bytes[pos + 4 : pos + 8]
        chunk = raw_bytes[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            w, h, bit_depth, color_type, comp, filt, interlace = struct.unpack(">IIBBBBB", chunk)
            if bit_depth != 8 or color_type not in (2, 6) or comp != 0 or filt != 0 or interlace != 0:
                return None
        elif ctype == b"IDAT":
            idat.extend(chunk)
        elif ctype == b"IEND":
            break
    if w <= 0 or h <= 0 or not idat:
        return None
    bpp = 3 if color_type == 2 else 4
    stride = w * bpp
    raw = zlib.decompress(bytes(idat))
    if len(raw) < h * (stride + 1):
        return None
    rgb = bytearray(w * h * 3)
    prev = bytearray(stride)
    cur = bytearray(stride)
    off = 0
    for y in range(h):
        ftype = raw[off]
        off += 1
        row = raw[off : off + stride]
        off += stride
        if ftype == 0:
            cur[:] = row
        elif ftype == 1:
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                cur[i] = (row[i] + left) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                cur[i] = (row[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                cur[i] = (row[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                up = prev[i]
                ul = prev[i - bpp] if i >= bpp else 0
                cur[i] = (row[i] + _paeth(left, up, ul)) & 0xFF
        else:
            return None
        dst = y * w * 3
        if bpp == 3:
            rgb[dst : dst + w * 3] = cur
        else:
            rgb[dst : dst + w * 3 : 3] = cur[0::4]
            rgb[dst + 1 : dst + w * 3 : 3] = cur[1::4]
            rgb[dst + 2 : dst + w * 3 : 3] = cur[2::4]
        prev, cur = cur, prev
    return w, h, rgb


def _png_encode_rgb(w: int, h: int, rgb: bytearray) -> bytes:
    """Pure-stdlib RGB PNG encoder."""
    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    stride = w * 3
    scan = bytearray((stride + 1) * h)
    for y in range(h):
        so = y * (stride + 1)
        scan[so] = 0
        scan[so + 1 : so + 1 + stride] = rgb[y * stride : (y + 1) * stride]
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(bytes(scan), 3))
        + _chunk(b"IEND", b"")
    )


_FONT_3X5 = {
    "0": ("111", "101", "101", "101", "111"),
    "1": ("010", "110", "010", "010", "111"),
    "2": ("111", "001", "111", "100", "111"),
    "3": ("111", "001", "111", "001", "111"),
    "4": ("101", "101", "111", "001", "001"),
    "5": ("111", "100", "111", "001", "111"),
    "6": ("111", "100", "111", "101", "111"),
    "7": ("111", "001", "001", "010", "010"),
    "8": ("111", "101", "111", "101", "111"),
    "9": ("111", "101", "111", "001", "111"),
}


def _classify_color(r: int, g: int, b: int) -> str:
    if r >= 180 and g >= 150 and b < 110:
        return "yellow"
    if r >= 185 and 90 <= g < 165 and b < 95:
        return "orange"
    if r >= 150 and g < 110 and b < 110:
        return "red"
    if g >= 120 and g >= r + 25 and g >= b + 15:
        return "green"
    if g >= 120 and b >= 120 and r < 100:
        return "teal"
    if b >= 130 and b >= r + 25 and b >= g + 15:
        return "blue"
    if r >= 100 and b >= 120 and g < 100:
        return "purple"
    return "neutral"


def _box_iou(a: list[int], b: list[int]) -> float:
    ix1 = max(a[0], b[0])
    iy1 = max(a[1], b[1])
    ix2 = min(a[2], b[2])
    iy2 = min(a[3], b[3])
    iw = ix2 - ix1
    ih = iy2 - iy1
    if iw <= 0 or ih <= 0:
        return 0.0
    inter = iw * ih
    aa = max(1, (a[2] - a[0]) * (a[3] - a[1]))
    ab = max(1, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / float(aa + ab - inter)


def _detect_table_rows_rgb(rgb: bytearray, w: int, h: int, existing_boxes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    x_min = 4
    x_max = int(w * 0.78)
    y_min = 30
    y_max = h - 20
    if x_max - x_min < 140 or y_max - y_min < 24:
        return []

    step_x = 2
    row_has_ink = bytearray(h)
    row_first_x = [0] * h
    row_last_x = [0] * h
    for y in range(y_min, y_max):
        row_off = y * w * 3
        edges = 0
        fx = -1
        lx = -1
        prev_idx = row_off + x_min * 3
        prev_lum = (rgb[prev_idx] * 2 + rgb[prev_idx + 1] * 5 + rgb[prev_idx + 2]) >> 3
        for x in range(x_min + step_x, x_max, step_x):
            i = row_off + x * 3
            lum = (rgb[i] * 2 + rgb[i + 1] * 5 + rgb[i + 2]) >> 3
            if abs(lum - prev_lum) >= 24:
                edges += 1
                if fx < 0:
                    fx = x
                lx = x
            prev_lum = lum
        if edges >= 10 and (lx - fx) >= 120:
            row_has_ink[y] = 1
            row_first_x[y] = fx
            row_last_x[y] = lx

    raw_bands: list[tuple[int, int, int, int]] = []
    in_band = False
    by1 = by2 = 0
    bx1 = w
    bx2 = 0
    gap = 0
    for y in range(y_min, y_max):
        if row_has_ink[y]:
            if not in_band:
                in_band = True
                by1 = by2 = y
                bx1 = row_first_x[y]
                bx2 = row_last_x[y]
            else:
                by2 = y
                if row_first_x[y] < bx1:
                    bx1 = row_first_x[y]
                if row_last_x[y] > bx2:
                    bx2 = row_last_x[y]
            gap = 0
        elif in_band:
            gap += 1
            if gap >= 2:
                raw_bands.append((bx1, by1, bx2, by2))
                in_band = False
                gap = 0
    if in_band:
        raw_bands.append((bx1, by1, bx2, by2))

    bands: list[tuple[int, int, int, int]] = []
    for bx1, by1, bx2, by2 in raw_bands:
        bh = by2 - by1 + 1
        bw = bx2 - bx1 + 1
        if bw < 120:
            continue
        if 30 < bh <= 120:
            n_split = max(2, round(bh / 20))
            step_h = bh / float(n_split)
            for s_idx in range(n_split):
                sy1 = int(by1 + s_idx * step_h)
                sy2 = int(by1 + (s_idx + 1) * step_h) - 1
                bands.append((bx1, sy1, bx2, max(sy1, sy2)))
        else:
            bands.append((bx1, by1, bx2, by2))

    rows: list[dict[str, Any]] = []
    for bx1, by1, bx2, by2 in bands:
        bh = by2 - by1 + 1
        bw = bx2 - bx1 + 1
        if 8 <= bh <= 30 and bw >= 120:
            rb = [max(0, bx1 - 6), max(0, by1 - 3), min(w, bx2 + 6), min(h, by2 + 3)]
            if any(_box_iou(rb, ex["bbox"]) >= 0.35 for ex in existing_boxes):
                continue
            rows.append({
                "bbox": rb,
                "center": [(rb[0] + rb[2]) // 2, (rb[1] + rb[3]) // 2],
                "kind": "row",
                "color": "row",
            })
            if len(rows) >= 24:
                break
    return rows


def _detect_ui_boxes_rgb(rgb: bytearray, w: int, h: int) -> list[dict[str, Any]]:
    """Pure-stdlib Set-of-Marks (SoM) UI button/control detector on a 4px grid."""
    if w < 64 or h < 48 or not rgb:
        return []
    step = 4
    gw = w // step
    gh = h // step
    if gw < 8 or gh < 8:
        return []

    candidates: list[dict[str, Any]] = []
    gr = bytearray(gw * gh)
    gg = bytearray(gw * gh)
    gb = bytearray(gw * gh)
    sat_mask = bytearray(gw * gh)
    for gy in range(gh):
        py_off = (gy * step + 1) * w * 3
        row_g = gy * gw
        for gx in range(gw):
            idx = py_off + (gx * step + 1) * 3
            r, g, b = rgb[idx], rgb[idx + 1], rgb[idx + 2]
            gi = row_g + gx
            gr[gi] = r
            gg[gi] = g
            gb[gi] = b
            mx = r if r >= g and r >= b else (g if g >= b else b)
            mn = r if r <= g and r <= b else (g if g <= b else b)
            if (mx - mn) >= 22 and mn < 235:
                sat_mask[gi] = 1

    # Pass 1: Saturated button blobs.
    visited = bytearray(gw * gh)
    min_gw = max(2, 44 // step)
    max_gw = 360 // step
    min_gh = max(2, 16 // step)
    max_gh = 66 // step
    for gy in range(gh):
        row_g = gy * gw
        for gx in range(gw):
            gi = row_g + gx
            if not sat_mask[gi] or visited[gi]:
                continue
            sr, sg, sb = gr[gi], gg[gi], gb[gi]
            stack = [(gx, gy)]
            visited[gi] = 1
            min_x = max_x = gx
            min_y = max_y = gy
            count = 0
            sum_r = sum_g = sum_b = 0
            while stack:
                cx, cy = stack.pop()
                ci = cy * gw + cx
                count += 1
                sum_r += gr[ci]
                sum_g += gg[ci]
                sum_b += gb[ci]
                if cx < min_x: min_x = cx
                if cx > max_x: max_x = cx
                if cy < min_y: min_y = cy
                if cy > max_y: max_y = cy
                for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
                    if 0 <= nx < gw and 0 <= ny < gh:
                        ni = ny * gw + nx
                        if (
                            sat_mask[ni]
                            and not visited[ni]
                            and (abs(gr[ni] - sr) + abs(gg[ni] - sg) + abs(gb[ni] - sb)) <= 48
                        ):
                            visited[ni] = 1
                            stack.append((nx, ny))
            bw_g = max_x - min_x + 1
            bh_g = max_y - min_y + 1
            if min_gw <= bw_g <= max_gw and min_gh <= bh_g <= max_gh:
                if count / float(bw_g * bh_g) >= 0.50:
                    x1 = max(0, min_x * step)
                    y1 = max(0, min_y * step)
                    x2 = min(w, (max_x + 1) * step)
                    y2 = min(h, (max_y + 1) * step)
                    candidates.append({
                        "bbox": [x1, y1, x2, y2],
                        "center": [(x1 + x2) // 2, (y1 + y2) // 2],
                        "kind": "button",
                        "color": _classify_color(sum_r // count, sum_g // count, sum_b // count),
                    })

    # Pass 2: Neutral bordered controls.
    def _lum(px_idx: int) -> int:
        return (rgb[px_idx] * 2 + rgb[px_idx + 1] * 5 + rgb[px_idx + 2]) >> 3

    horiz_runs: list[tuple[int, int, int]] = []
    min_run, max_run = 44, 340
    for y in range(2, h - 2):
        row_cur = y * w * 3
        row_up = (y - 1) * w * 3
        row_dn = (y + 1) * w * 3
        run_start = -1
        for gx in range(gw):
            px = gx * step + 1
            off = px * 3
            lc = _lum(row_cur + off)
            if abs(lc - _lum(row_up + off)) >= 20 or abs(lc - _lum(row_dn + off)) >= 20:
                if run_start < 0:
                    run_start = px
            elif run_start >= 0:
                if min_run <= (px - run_start) <= max_run:
                    horiz_runs.append((y, run_start, px))
                run_start = -1
        if run_start >= 0:
            run_end = (gw - 1) * step + 1
            if min_run <= (run_end - run_start) <= max_run:
                horiz_runs.append((y, run_start, run_end))

    dedup_runs: dict[tuple[int, int], list[tuple[int, int, int]]] = {}
    for y, rx1, rx2 in horiz_runs:
        bucket = dedup_runs.setdefault((rx1 // 8, rx2 // 8), [])
        if bucket and y - bucket[-1][0] <= 2:
            continue
        bucket.append((y, rx1, rx2))

    neutral_cands: list[dict[str, Any]] = []
    for bucket in dedup_runs.values():
        n_b = len(bucket)
        for i in range(n_b):
            y1, ax1, ax2 = bucket[i]
            for j in range(i + 1, n_b):
                y2, bx1, bx2 = bucket[j]
                dy = y2 - y1
                if dy < 20:
                    continue
                if dy > 52:
                    break
                x1, x2 = (ax1 + bx1) // 2, (ax2 + bx2) // 2
                bw = x2 - x1
                if bw < 44 or bw > 340:
                    continue
                samples = light_ok = 0
                for sy_f in (0.3, 0.5, 0.7):
                    sy = min(h - 1, max(0, int(y1 + dy * sy_f)))
                    for sx_f in (0.15, 0.35, 0.5, 0.65, 0.85):
                        sx = min(w - 1, max(0, int(x1 + bw * sx_f)))
                        idx = (sy * w + sx) * 3
                        r, g, b = rgb[idx], rgb[idx + 1], rgb[idx + 2]
                        samples += 1
                        if (r + g + b) // 3 >= 165 and (max(r, g, b) - min(r, g, b)) < 55:
                            light_ok += 1
                if samples == 0 or light_ok < samples - 2:
                    continue
                mid_y = (y1 + y2) // 2
                l_edge = r_edge = False
                for dx in range(-2, 3):
                    lx = min(w - 2, max(1, x1 + dx))
                    rx = min(w - 2, max(1, x2 + dx))
                    li = (mid_y * w + lx) * 3
                    ri = (mid_y * w + rx) * 3
                    if abs(_lum(li) - _lum(li - 3)) >= 20 or abs(_lum(li) - _lum(li + 3)) >= 20:
                        l_edge = True
                    if abs(_lum(ri) - _lum(ri - 3)) >= 20 or abs(_lum(ri) - _lum(ri + 3)) >= 20:
                        r_edge = True
                if not (l_edge and r_edge):
                    continue
                neutral_cands.append({
                    "bbox": [x1, y1, x2, y2],
                    "center": [(x1 + x2) // 2, (y1 + y2) // 2],
                    "kind": "control",
                    "color": "neutral",
                })
                break

    merged: list[dict[str, Any]] = []
    for cand in candidates + neutral_cands:
        if not any(_box_iou(cand["bbox"], m["bbox"]) >= 0.45 for m in merged):
            merged.append(cand)
    merged.extend(_detect_table_rows_rgb(rgb, w, h, merged))
    merged.sort(key=lambda item: (item["bbox"][1] // 18, item["bbox"][0]))
    merged = merged[:50]
    for idx, item in enumerate(merged, start=1):
        item["id"] = idx
        cx = item["center"][0]
        item["region"] = "left" if cx < int(w * 0.45) else ("center" if cx < int(w * 0.72) else "right")
    return merged


def _draw_rect_outline_rgb(
    rgb: bytearray, w: int, h: int, x1: int, y1: int, x2: int, y2: int, color: tuple[int, int, int]
) -> None:
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w - 1, x2), min(h - 1, y2)
    if x2 <= x1 or y2 <= y1:
        return
    r, g, b = color
    for px in range(x1, x2 + 1):
        it = (y1 * w + px) * 3
        ib = (y2 * w + px) * 3
        rgb[it], rgb[it + 1], rgb[it + 2] = r, g, b
        rgb[ib], rgb[ib + 1], rgb[ib + 2] = r, g, b
    for py in range(y1, y2 + 1):
        il = (py * w + x1) * 3
        ir = (py * w + x2) * 3
        rgb[il], rgb[il + 1], rgb[il + 2] = r, g, b
        rgb[ir], rgb[ir + 1], rgb[ir + 2] = r, g, b


def _draw_label_rgb(
    rgb: bytearray, w: int, h: int, x0: int, y0: int, text: str, fg: tuple[int, int, int], scale: int = 2
) -> None:
    tw = len(text) * 4 * scale + 2
    th = 5 * scale + 2
    for py in range(max(0, y0), min(h, y0 + th)):
        row_off = py * w * 3
        for px in range(max(0, x0), min(w, x0 + tw)):
            idx = row_off + px * 3
            rgb[idx] = rgb[idx + 1] = rgb[idx + 2] = 0
    cx, cy = x0 + 1, y0 + 1
    for ch in text:
        glyph = _FONT_3X5.get(ch)
        if glyph:
            for gy, line in enumerate(glyph):
                for gx, bit in enumerate(line):
                    if bit == "1":
                        for dy in range(scale):
                            py = cy + gy * scale + dy
                            if 0 <= py < h:
                                for dx in range(scale):
                                    px = cx + gx * scale + dx
                                    if 0 <= px < w:
                                        idx = (py * w + px) * 3
                                        rgb[idx], rgb[idx + 1], rgb[idx + 2] = fg
        cx += 4 * scale


def _draw_som_boxes_rgb(rgb: bytearray, w: int, h: int, ui_boxes: list[dict[str, Any]]) -> None:
    for box in ui_boxes:
        x1, y1, x2, y2 = box["bbox"]
        kind = box.get("kind")
        outline = (0, 255, 80) if kind == "button" else ((0, 210, 255) if kind == "row" else (255, 220, 0))
        _draw_rect_outline_rgb(rgb, w, h, x1, y1, x2, y2, outline)
        _draw_label_rgb(rgb, w, h, max(0, x1), max(0, y1 - 8), str(box["id"]), outline, scale=1)


def _draw_crosshair_rgb(rgb: bytearray, w: int, h: int, mx: int, my: int) -> None:
    if not (0 <= mx < w and 0 <= my < h):
        return
    fg = (255, 0, 255)
    alt = (255, 255, 0)
    for d in range(-18, 19):
        px = mx + d
        if 0 <= px < w:
            for dy in (-1, 0, 1):
                py = my + dy
                if 0 <= py < h:
                    i = (py * w + px) * 3
                    rgb[i], rgb[i + 1], rgb[i + 2] = fg if dy == 0 else alt
        py = my + d
        if 0 <= py < h:
            for dx in (-1, 0, 1):
                px = mx + dx
                if 0 <= px < w:
                    i = (py * w + px) * 3
                    rgb[i], rgb[i + 1], rgb[i + 2] = fg if dx == 0 else alt
    _draw_rect_outline_rgb(rgb, w, h, mx - 5, my - 5, mx + 5, my + 5, (255, 0, 0))


def _draw_ruler_rgb(rgb: bytearray, w: int, h: int, step: int = 100, x_offset: int = 0, y_offset: int = 0) -> None:
    for lx in range(0, w, step):
        for py in range(h):
            idx = (py * w + lx) * 3
            rgb[idx] = min(255, (rgb[idx] * 3 + 255) >> 2)
            rgb[idx + 1] = (rgb[idx + 1] * 3) >> 2
            rgb[idx + 2] = (rgb[idx + 2] * 3) >> 2
        _draw_label_rgb(rgb, w, h, lx + 2, 2, str(x_offset + lx), (255, 255, 0))
    for ly in range(0, h, step):
        row_off = ly * w * 3
        for px in range(w):
            idx = row_off + px * 3
            rgb[idx] = (rgb[idx] * 3) >> 2
            rgb[idx + 1] = min(255, (rgb[idx + 1] * 3 + 120) >> 2)
            rgb[idx + 2] = min(255, (rgb[idx + 2] * 3 + 255) >> 2)
        _draw_label_rgb(rgb, w, h, 2, ly + 2, str(y_offset + ly), (0, 255, 255))


def _compute_diff_bytes(prev_bytes: bytes | None, cur_bytes: bytes) -> tuple[float, list[int] | None]:
    """Compute percentage of changed pixels between two PNG byte buffers (pure stdlib)."""
    if not prev_bytes:
        return 100.0, None
    if prev_bytes == cur_bytes:
        return 0.0, None
    pd = _png_decode_rgb(prev_bytes)
    cd = _png_decode_rgb(cur_bytes)
    if not pd or not cd or (pd[0], pd[1]) != (cd[0], cd[1]):
        return 100.0, None
    w, h, prgb = pd
    crgb = cd[2]
    min_x, min_y, max_x, max_y = w, h, -1, -1
    changed = 0
    for y in range(0, h, 2):
        row_off = y * w * 3
        for x in range(0, w, 2):
            i = row_off + x * 3
            if abs(crgb[i] - prgb[i]) + abs(crgb[i + 1] - prgb[i + 1]) + abs(crgb[i + 2] - prgb[i + 2]) > 24:
                changed += 1
                if x < min_x: min_x = x
                if x > max_x: max_x = x
                if y < min_y: min_y = y
                if y > max_y: max_y = y
    total = max(1, ((h + 1) // 2) * ((w + 1) // 2))
    if changed == 0:
        return 0.0, None
    return round((changed / total) * 100.0, 2), [min_x, min_y, max_x + 2, max_y + 2]


def _settle_and_capture_bytes(mode: str) -> tuple[bytes, float]:
    """After an action: sleep 0.25s settle, then poll every 0.20s until diff < 0.05% (cap 1.5s)."""
    time.sleep(SETTLE_INITIAL_SEC)
    t_start = time.monotonic()
    prev = _capture_raw_bytes(mode)
    while (time.monotonic() - t_start) < SETTLE_POLL_CAP_SEC:
        time.sleep(SETTLE_POLL_INTERVAL_SEC)
        cur = _capture_raw_bytes(mode)
        diff_pct, _ = _compute_diff_bytes(prev, cur)
        prev = cur
        if diff_pct < SETTLE_DIFF_THRESHOLD_PCT:
            break
    return prev, round(SETTLE_INITIAL_SEC + (time.monotonic() - t_start), 3)


def _rotate_rgb(w: int, h: int, rgb: bytearray, deg: int) -> tuple[int, int, bytearray]:
    """Pure-stdlib lossless clockwise rotation (0, 90, 180, 270 degrees) for RGB buffers."""
    d = int(deg or 0) % 360
    if d == 0 or w <= 0 or h <= 0:
        return w, h, rgb
    if d == 180:
        out = bytearray(len(rgb))
        row_b = w * 3
        for y in range(h):
            src_row = rgb[y * row_b : (y + 1) * row_b]
            dst_off = (h - 1 - y) * row_b
            for x in range(w):
                si = x * 3
                di = dst_off + (w - 1 - x) * 3
                out[di] = src_row[si]
                out[di + 1] = src_row[si + 1]
                out[di + 2] = src_row[si + 2]
        return w, h, out
    if d == 90:
        nw, nh = h, w
        out = bytearray(nw * nh * 3)
        for y in range(h):
            row_off = y * w * 3
            nx = h - 1 - y
            for x in range(w):
                si = row_off + x * 3
                di = (x * nw + nx) * 3
                out[di] = rgb[si]
                out[di + 1] = rgb[si + 1]
                out[di + 2] = rgb[si + 2]
        return nw, nh, out
    if d == 270:
        nw, nh = h, w
        out = bytearray(nw * nh * 3)
        for y in range(h):
            row_off = y * w * 3
            for x in range(w):
                si = row_off + x * 3
                ny = w - 1 - x
                di = (ny * nw + y) * 3
                out[di] = rgb[si]
                out[di + 1] = rgb[si + 1]
                out[di + 2] = rgb[si + 2]
        return nw, nh, out
    return w, h, rgb


def do_capture(
    mode: str,
    include_b64: bool = True,
    raw_bytes_override: bytes | None = None,
    with_som: bool = False,
    rotate_deg: int = 0,
) -> dict[str, Any]:
    _ensure_gui_dir()
    meta = _load_meta()
    raw_bytes = raw_bytes_override if raw_bytes_override is not None else _capture_raw_bytes(mode)
    screen_hash = hashlib.sha256(raw_bytes).hexdigest()[:16]
    prev_path = Path(meta["last_raw"]) if meta.get("last_raw") else None
    prev_bytes = prev_path.read_bytes() if (prev_path is not None and prev_path.is_file()) else None
    diff_pct, changed_bbox = _compute_diff_bytes(prev_bytes, raw_bytes)

    meta["seq"] = int(meta.get("seq", 0)) + 1
    frame_id = f"frame_{meta['seq']:03d}"
    raw_path = GUI_DIR / f"{frame_id}.png"
    raw_path.write_bytes(raw_bytes)

    dec = _png_decode_rgb(raw_bytes)
    ui_boxes: list[dict[str, Any]] = []
    if dec is not None:
        w, h, rgb = dec
        if int(rotate_deg or 0) % 360 in (90, 180, 270):
            w, h, rgb = _rotate_rgb(w, h, rgb, int(rotate_deg))
        # v6: crisp coordinate ruler only by default (zero label-less neon boxes occluding text).
        _draw_ruler_rgb(rgb, w, h, step=100)
        if with_som:
            ui_boxes = _detect_ui_boxes_rgb(rgb, w, h)
            if ui_boxes:
                _draw_som_boxes_rgb(rgb, w, h, ui_boxes)
        ann_bytes = _png_encode_rgb(w, h, rgb)
    else:
        ann_bytes, w, h = raw_bytes, 0, 0

    meta["last_raw"] = str(raw_path)
    meta["last_ui_boxes"] = ui_boxes
    if w > 0 and h > 0:
        meta["width"] = w
        meta["height"] = h
    _save_meta(meta)

    ann_path = GUI_DIR / f"annotated_{meta['seq']:03d}.png"
    ann_path.write_bytes(ann_bytes)
    _prune_old_frames(MAX_SAVED_FRAMES)

    result: dict[str, Any] = {
        "mode": mode,
        "frame_id": frame_id,
        "width": w,
        "height": h,
        "screen_hash": screen_hash,
        "diff_pct": diff_pct,
        "changed_bbox": changed_bbox,
        "raw_path": str(raw_path),
        "annotated_path": str(ann_path),
        "ui_boxes": ui_boxes,
    }
    if include_b64:
        result["annotated_b64"] = base64.b64encode(ann_bytes).decode("ascii")
    return result


def do_crop(box_str: str, mark_xy: tuple[int, int] | None = None) -> dict[str, Any]:
    meta = _load_meta()
    if not meta.get("last_raw") or not Path(meta["last_raw"]).is_file():
        return {"error": "No captured frame yet; call capture/observe first."}
    cleaned = box_str.strip().strip("[]()")
    parts = [int(float(x.strip())) for x in cleaned.split(",") if x.strip()]
    if len(parts) != 4:
        return {"error": f"Invalid box: {box_str}"}
    x1, y1, x2, y2 = parts
    dec = _png_decode_rgb(Path(meta["last_raw"]).read_bytes())
    if dec is None:
        return {"error": "Could not decode PNG for crop."}
    w, h, full_rgb = dec
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w, x2), min(h, y2)
    if x2 <= x1 or y2 <= y1:
        return {"error": f"Empty crop box {[x1, y1, x2, y2]} for {w}x{h} image"}
    cw, ch = x2 - x1, y2 - y1
    crop_rgb = bytearray(cw * ch * 3)
    for ry in range(ch):
        src_off = ((y1 + ry) * w + x1) * 3
        dst_off = ry * cw * 3
        crop_rgb[dst_off : dst_off + cw * 3] = full_rgb[src_off : src_off + cw * 3]
    step = 50 if max(cw, ch) <= 700 else 100
    _draw_ruler_rgb(crop_rgb, cw, ch, step=step, x_offset=x1, y_offset=y1)

    cached_boxes = list(meta.get("last_ui_boxes") or [])
    intersect_boxes = [
        b for b in cached_boxes
        if isinstance(b, dict)
        and len(b.get("bbox", [])) == 4
        and b["bbox"][2] > x1 and b["bbox"][0] < x2
        and b["bbox"][3] > y1 and b["bbox"][1] < y2
    ]
    if mark_xy is not None:
        mx, my = mark_xy
        if x1 <= mx < x2 and y1 <= my < y2:
            _draw_crosshair_rgb(crop_rgb, cw, ch, mx - x1, my - y1)

    out_bytes = _png_encode_rgb(cw, ch, crop_rgb)
    suffix = f"_m{mark_xy[0]}_{mark_xy[1]}" if mark_xy is not None else ""
    out_path = GUI_DIR / f"crop_{x1}_{y1}_{x2}_{y2}{suffix}.png"
    out_path.write_bytes(out_bytes)
    _prune_old_frames(MAX_SAVED_FRAMES)
    return {
        "box": [x1, y1, x2, y2],
        "width": cw,
        "height": ch,
        "crop_path": str(out_path),
        "crop_b64": base64.b64encode(out_bytes).decode("ascii"),
        "ui_boxes": intersect_boxes,
    }


_KEY_ALIASES_HTTP = {
    "return": "enter",
    "escape": "esc",
    "del": "delete",
    "page_up": "pageup",
    "pgup": "pageup",
    "page_down": "pagedown",
    "pgdn": "pagedown",
    "arrowup": "up",
    "arrowdown": "down",
    "arrowleft": "left",
    "arrowright": "right",
    "control": "ctrl",
    "cmd": "super",
    "win": "super",
    "meta": "super",
    "spacebar": "space",
}


def _clamp(val: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(val)))


def _normalize_scroll_dy(op: dict[str, Any], default_dy: int = 3) -> int:
    """Normalize scroll dy with convention: dy > 0 = DOWN, dy < 0 = UP."""
    raw_kind = str(op.get("type") or op.get("action") or op.get("op") or "").strip().lower()
    if raw_kind in ("scroll_down", "scroll_up"):
        raw_mag = abs(int(op.get("amount", op.get("dy", 3))))
        mag = 3 if raw_mag > 20 else max(1, min(10, raw_mag))
        return mag if raw_kind == "scroll_down" else -mag
    if "dy" in op and op["dy"] is not None:
        return max(-10, min(10, int(op["dy"])))
    if "amount" in op and op["amount"] is not None:
        val = int(op["amount"])
        if abs(val) > 20:
            return 3 if val > 0 else -3
        return max(-10, min(10, val))
    return default_dy


def _clamp_wait_seconds(raw: Any) -> float:
    secs = float(raw if raw is not None else 0.5)
    return max(0.05, min(10.0, secs))


def _normalize_http_op(op: dict[str, Any], max_w: int = 1280, max_h: int = 720) -> dict[str, Any]:
    """Normalize action dicts into strict /v1/action schema (dy > 0 = DOWN, wait in [0.05, 10.0])."""
    mx = max(1, int(max_w) - 1)
    my = max(1, int(max_h) - 1)
    raw_kind = str(op.get("type") or op.get("action") or op.get("op") or "").strip().lower()
    if raw_kind in ("scroll_down", "scroll_up", "scroll"):
        return {
            "type": "scroll",
            "x": _clamp(op.get("x", max_w // 2), 0, mx),
            "y": _clamp(op.get("y", max_h // 2), 0, my),
            "dy": _normalize_scroll_dy(op, default_dy=3),
        }
    if raw_kind == "right_click":
        cy = _clamp(op["y"], 0, my)
        if cy >= TASKBAR_RIGHT_CLICK_Y:
            raise ValueError(f"Blocked right click on panel/taskbar region y={cy} (>= {TASKBAR_RIGHT_CLICK_Y})")
        return {"type": "click", "x": _clamp(op["x"], 0, mx), "y": cy, "button": "right"}
    if raw_kind == "click":
        cy = _clamp(op["y"], 0, my)
        btn = str(op.get("button", "left")).lower()
        if btn == "right" and cy >= TASKBAR_RIGHT_CLICK_Y:
            raise ValueError(f"Blocked right click on panel/taskbar region y={cy} (>= {TASKBAR_RIGHT_CLICK_Y})")
        out: dict[str, Any] = {"type": "click", "x": _clamp(op["x"], 0, mx), "y": cy}
        if btn in ("left", "middle", "right"):
            out["button"] = btn
        return out
    if raw_kind == "double_click":
        return {"type": "double_click", "x": _clamp(op["x"], 0, mx), "y": _clamp(op["y"], 0, my)}
    if raw_kind == "drag":
        x1 = op["x"] if "x" in op else op["x1"]
        y1 = op["y"] if "y" in op else op["y1"]
        x2 = op["to_x"] if "to_x" in op else op["x2"]
        y2 = op["to_y"] if "to_y" in op else op["y2"]
        out = {
            "type": "drag",
            "x": _clamp(x1, 0, mx),
            "y": _clamp(y1, 0, my),
            "to_x": _clamp(x2, 0, mx),
            "to_y": _clamp(y2, 0, my),
        }
        btn = str(op.get("button", "left")).lower()
        if btn in ("left", "middle", "right"):
            out["button"] = btn
        return out
    if raw_kind == "type":
        return {"type": "type", "text": str(op.get("text", ""))[:2000]}
    if raw_kind == "key":
        if isinstance(op.get("keys"), list) and op["keys"]:
            keys = [_KEY_ALIASES_HTTP.get(str(k).lower(), str(k).lower()) for k in op["keys"]]
        else:
            raw_k = str(op.get("key", "enter")).strip()
            parts = [p.strip() for p in raw_k.split("+") if p.strip()]
            keys = [_KEY_ALIASES_HTTP.get(p.lower(), p.lower()) for p in parts] or ["enter"]
        return {"type": "key", "keys": keys}
    if raw_kind == "wait":
        return {"type": "wait", "seconds": _clamp_wait_seconds(op.get("seconds", 0.5))}
    raise ValueError(f"Unsupported GUI HTTP op: {raw_kind!r}")


def _post_http_action(norm: dict[str, Any]) -> dict[str, Any]:
    data = json.dumps(norm).encode("utf-8")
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
        return {"status": resp.status, "sent": norm, "body": resp.read().decode("utf-8", errors="replace")[:500]}


def _dispatch_http_op(op: dict[str, Any]) -> dict[str, Any]:
    meta = _load_meta()
    mw = int(meta.get("width") or 1280)
    mh = int(meta.get("height") or 720)
    raw_kind = str(op.get("type") or op.get("action") or op.get("op") or "").strip().lower()
    if raw_kind in ("screenshot", "observe", "noop"):
        return {"ok": True, "op": raw_kind}
    try:
        if raw_kind == "type" and op.get("clear_first"):
            _post_http_action({"type": "key", "keys": ["ctrl", "a"]})
            _post_http_action({"type": "key", "keys": ["backspace"]})
        norm = _normalize_http_op(op, max_w=mw, max_h=mh)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    return _post_http_action(norm)


def _dispatch_x11_op(op: dict[str, Any]) -> dict[str, Any]:
    env = {**os.environ, "DISPLAY": os.environ.get("DISPLAY", ":99")}
    kind = str(op.get("type") or op.get("action") or op.get("op") or "").strip().lower()
    if kind in ("scroll_down", "scroll_up"):
        dy = _normalize_scroll_dy(op, default_dy=3)
        op = {**op, "dy": dy}
        kind = "scroll"
    if kind == "click":
        cy = int(op["y"])
        btn_name = str(op.get("button", "left")).lower()
        if btn_name == "right" and cy >= TASKBAR_RIGHT_CLICK_Y:
            return {"ok": False, "error": f"Blocked right click on panel/taskbar region y={cy} (>= {TASKBAR_RIGHT_CLICK_Y})"}
        btn = {"left": "1", "middle": "2", "right": "3"}.get(btn_name, "1")
        subprocess.check_call(
            ["xdotool", "mousemove", str(int(op["x"])), str(cy), "sleep", "0.05", "click", "--clearmodifiers", btn],
            env=env,
            timeout=10,
        )
    elif kind == "double_click":
        subprocess.check_call(
            ["xdotool", "mousemove", str(int(op["x"])), str(int(op["y"])), "sleep", "0.05", "click", "--clearmodifiers", "--repeat", "2", "--delay", "80", "1"],
            env=env,
            timeout=10,
        )
    elif kind == "right_click":
        cy = int(op["y"])
        if cy >= TASKBAR_RIGHT_CLICK_Y:
            return {"ok": False, "error": f"Blocked right click on panel/taskbar region y={cy} (>= {TASKBAR_RIGHT_CLICK_Y})"}
        subprocess.check_call(
            ["xdotool", "mousemove", str(int(op["x"])), str(cy), "sleep", "0.05", "click", "--clearmodifiers", "3"],
            env=env,
            timeout=10,
        )
    elif kind == "drag":
        x1 = int(op["x"] if "x" in op else op["x1"])
        y1 = int(op["y"] if "y" in op else op["y1"])
        x2 = int(op["to_x"] if "to_x" in op else op["x2"])
        y2 = int(op["to_y"] if "to_y" in op else op["y2"])
        subprocess.check_call([
            "xdotool", "mousemove", str(x1), str(y1),
            "mousedown", "1",
            "mousemove", str(x2), str(y2),
            "mouseup", "1",
        ], env=env, timeout=10)
    elif kind == "type":
        text = str(op.get("text", ""))
        if op.get("clear_first"):
            # Universal clear across Tkinter (where Ctrl+A jumps to line start), GTK, Qt, and Chromium:
            # End + Shift+Home + BackSpace clears Tk Entry, then Ctrl+A + BackSpace clears multiline/web inputs.
            subprocess.check_call(
                ["xdotool", "key", "--clearmodifiers", "End", "shift+Home", "BackSpace", "ctrl+a", "BackSpace"],
                env=env,
                timeout=5,
            )
        has_unicode = any(ord(ch) > 127 for ch in text) or ("\n" in text)
        if has_unicode:
            payload = text.encode("utf-8")
            if shutil.which("xclip"):
                # Redirect stdout/stderr to DEVNULL so xclip's background owner process never blocks subprocess.run!
                proc = subprocess.Popen(
                    ["xclip", "-selection", "clipboard", "-i"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    env=env,
                )
                assert proc.stdin is not None
                proc.stdin.write(payload)
                proc.stdin.close()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass
                time.sleep(0.05)
                subprocess.check_call(["xdotool", "key", "--clearmodifiers", "ctrl+v"], env=env, timeout=5)
            elif shutil.which("xsel"):
                subprocess.run(
                    ["xsel", "-b", "--input"],
                    input=payload,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    env=env,
                    timeout=5,
                    check=True,
                )
                time.sleep(0.05)
                subprocess.check_call(["xdotool", "key", "--clearmodifiers", "ctrl+v"], env=env, timeout=5)
            else:
                return {"ok": False, "error": "UTF-8/multiline typing requires xclip or xsel"}
        else:
            subprocess.check_call(["xdotool", "type", "--clearmodifiers", "--delay", "20", text], env=env, timeout=15)
    elif kind == "key":
        key_map = {
            "enter": "Return", "return": "Return", "esc": "Escape", "escape": "Escape",
            "backspace": "BackSpace", "tab": "Tab", "space": "space",
            "up": "Up", "down": "Down", "left": "Left", "right": "Right", "delete": "Delete",
            "pageup": "Prior", "pagedown": "Next", "home": "Home", "end": "End",
        }
        if isinstance(op.get("keys"), list) and op["keys"]:
            combo = "+".join(key_map.get(str(k).lower(), str(k)) for k in op["keys"])
        else:
            raw_k = str(op.get("key", ""))
            combo = "+".join(key_map.get(p.strip().lower(), p.strip()) for p in raw_k.split("+") if p.strip())
        subprocess.check_call(["xdotool", "key", "--clearmodifiers", combo], env=env, timeout=10)
    elif kind == "scroll":
        if "x" in op and "y" in op:
            subprocess.check_call(["xdotool", "mousemove", str(int(op["x"])), str(int(op["y"])), "sleep", "0.05"], env=env, timeout=5)
        dy = _normalize_scroll_dy(op, default_dy=3)
        # Aligned with GUI_HTTP: dy > 0 -> button 5 (DOWN), dy < 0 -> button 4 (UP).
        btn = "5" if dy > 0 else "4"
        clicks = str(max(1, min(10, abs(dy))))
        subprocess.check_call(["xdotool", "click", "--clearmodifiers", "--repeat", clicks, btn], env=env, timeout=10)
    elif kind == "wait":
        time.sleep(_clamp_wait_seconds(op.get("seconds", 0.5)))
    elif kind in ("screenshot", "observe", "noop"):
        pass
    else:
        return {"ok": False, "error": f"Unknown X11 op: {kind}"}
    return {"ok": True, "op": kind}


def do_sweep(
    mode: str,
    *,
    steps: int = 4,
    step_op: dict[str, Any] | None = None,
    rotate_deg: int = 0,
    stop_diff_threshold: float = 0.15,
) -> dict[str, Any]:
    """Capture multiple scrolled/paged screenshots in one call; stops early when screen stops changing."""
    max_steps = max(1, min(6, int(steps or 4)))
    frames: list[dict[str, Any]] = []
    stopped_early = False
    op = dict(step_op) if step_op else {"type": "key", "key": "pagedown"}

    first = do_capture(mode, include_b64=True, rotate_deg=rotate_deg)
    frames.append(first)
    for _ in range(max_steps - 1):
        disp = _dispatch_http_op(op) if mode == "http" else _dispatch_x11_op(op)
        if isinstance(disp, dict) and disp.get("error"):
            break
        settled_bytes, _ = _settle_and_capture_bytes(mode)
        cap = do_capture(mode, include_b64=True, raw_bytes_override=settled_bytes, rotate_deg=rotate_deg)
        frames.append(cap)
        if float(cap.get("diff_pct") or 0.0) < stop_diff_threshold:
            stopped_early = True
            break

    return {
        "ok": True,
        "mode": mode,
        "total_frames": len(frames),
        "stopped_early": stopped_early,
        "rotate_deg": int(rotate_deg or 0) % 360,
        "frames": frames,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Unified GUI driver (pure stdlib)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for cap_cmd in ("capture", "observe"):
        cap = sub.add_parser(cap_cmd)
        cap.add_argument("--no-b64", action="store_true")
        cap.add_argument("--rotate-deg", type=int, default=0)
    crp = sub.add_parser("crop")
    crp.add_argument("--box", required=True)
    crp.add_argument("--mark-x", type=int, default=-1)
    crp.add_argument("--mark-y", type=int, default=-1)
    act = sub.add_parser("act")
    act.add_argument("--ops-json", required=True)
    swp = sub.add_parser("sweep")
    swp.add_argument("--steps", type=int, default=4)
    swp.add_argument("--key", default="pagedown")
    swp.add_argument("--scroll-dy", type=int, default=0)
    swp.add_argument("--x", type=int, default=-1)
    swp.add_argument("--y", type=int, default=-1)
    swp.add_argument("--rotate-deg", type=int, default=0)
    args = ap.parse_args()

    mode = _detect_mode()
    try:
        if args.cmd in ("capture", "observe"):
            print(json.dumps(do_capture(mode, include_b64=not args.no_b64, rotate_deg=args.rotate_deg)))
        elif args.cmd == "crop":
            mark_xy = (args.mark_x, args.mark_y) if args.mark_x >= 0 and args.mark_y >= 0 else None
            print(json.dumps(do_crop(args.box, mark_xy=mark_xy)))
        elif args.cmd == "sweep":
            if int(args.scroll_dy or 0) != 0:
                step_op: dict[str, Any] = {"type": "scroll", "dy": int(args.scroll_dy)}
                if int(args.x) >= 0 and int(args.y) >= 0:
                    step_op["x"] = int(args.x)
                    step_op["y"] = int(args.y)
            else:
                step_op = {"type": "key", "key": str(args.key or "pagedown")}
            print(json.dumps(do_sweep(mode, steps=args.steps, step_op=step_op, rotate_deg=args.rotate_deg)))
        elif args.cmd == "act":
            ops = json.loads(args.ops_json)
            if isinstance(ops, dict):
                ops = [ops]
            dispatched: list[dict[str, Any]] = []
            for op in ops:
                dispatched.append(_dispatch_http_op(op) if mode == "http" else _dispatch_x11_op(op))
            settled_bytes, settle_sec = _settle_and_capture_bytes(mode)
            after = do_capture(mode, include_b64=True, raw_bytes_override=settled_bytes)
            after["dispatched"] = dispatched
            after["settle_sec"] = settle_sec
            errors = [str(d["error"]) for d in dispatched if isinstance(d, dict) and d.get("error")]
            if errors:
                after["ok"] = False
                after["error"] = "; ".join(errors)
            else:
                after["ok"] = True
            print(json.dumps(after))
    except Exception as exc:
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}))


if __name__ == "__main__":
    main()
