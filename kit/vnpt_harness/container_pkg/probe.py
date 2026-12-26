#!/usr/bin/env python3
"""Zero-LLM Stage 1/2 environment prober: topology, Docker DNS, readiness, inventory, docs."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from _http_client import (
    discover_portal_links,
    http_get,
    normalize_session_cookie,
    parse_html_structured,
)
from _ooxml import dump_docx, dump_xlsx
from _utils import sha256_file as _sha256_file

WORK = Path("/tmp/work")
PDF_WALL_CLOCK_CAP_SEC = 15.0
X11_READY_TIMEOUT_SEC = 20.0
X11_READY_POLL_SEC = 0.5
PORTAL_MAP_MAX_URLS = 4
PORTAL_MAP_TIMEOUT_SEC = 5.0
PORTAL_MAP_MAX_LINKS = 25
PORTAL_MAP_MAX_FORMS = 10
PORTAL_MAP_MAX_API_ENDPOINTS = 15
PORTAL_MAP_MAX_ATTACHMENTS = 15
PORTAL_MAP_TEXT_PREVIEW_CHARS = 700
PORTAL_MAP_MANIFEST_MAX_CHARS = 3_500

_SECRET_HEADER_RE = re.compile(
    r"(?i)\b(?:set-cookie|cookie|authorization)\s*:\s*[^\r\n<>]{1,300}"
)
_BEARER_TOKEN_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}")

_LOCAL_HOST_RE = re.compile(r"\b([a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*\.local)\b")
_LOCAL_URL_RE = re.compile(r"https?://[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*\.local(?::\d+)?(?:/[^\s\"'`<>)]*)?")
_ISO_DATE_RE = re.compile(r"\b(20\d{2})-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\b")
_DMY_DATE_RE = re.compile(r"\b(0?[1-9]|[12]\d|3[01])[/.](0?[1-9]|1[0-2])[/.](20\d{2})\b")
_VN_DATE_RE = re.compile(
    r"ng[aà]y\s+(0?[1-9]|[12]\d|3[01])\s+th[aá]ng\s+(0?[1-9]|1[0-2])\s+n[aă]m\s+(20\d{2})",
    re.IGNORECASE,
)

_OVERRIDE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("addendum", re.compile(r"\b(?:ph[uụ]\s+l[uụ]c|addendum|appendix|b[oổ]\s+sung|annex)\b", re.IGNORECASE)),
    ("amendment", re.compile(r"\b(?:s[uử]a\s+[đd][oổ]i|[đd]i[eề]u\s+ch[iỉ]nh|amendment|amended|revised|c[aậ]p\s+nh[aậ]t)\b", re.IGNORECASE)),
    ("override", re.compile(r"\b(?:thay\s+th[eế]|override|supersede[sd]?|hi[eệ]u\s+l[uự]c\s+t[uừ]|effective\s+from)\b", re.IGNORECASE)),
    ("revocation", re.compile(r"\b(?:h[uủ]y\s+b[oỏ]|thu\s+h[oồ]i|b[aã]i\s+b[oỏ]|revok(?:e|ed|es|ation)|cancel(?:led|ed)?|errata|[đd][ií]nh\s+ch[ií]nh)\b", re.IGNORECASE)),
)


def _check_cmd(name: str) -> bool:
    return shutil.which(name) is not None


def _check_mod(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def _read_instruction_text() -> str:
    for cand in (WORK / "instruction.txt", WORK / "instruction.md"):
        if cand.is_file():
            try:
                return cand.read_text(encoding="utf-8", errors="replace")
            except OSError:
                pass
    return ""


def _resolve_host(host: str) -> list[str]:
    """Resolve hostname via OS/Docker DNS (socket.getaddrinfo), NOT /etc/hosts only."""
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
        ips = sorted({str(info[4][0]) for info in infos if info[4]})
        return ips
    except Exception:
        return []


def discover_hosts_and_urls(instruction_text: str) -> tuple[list[str], dict[str, list[str]], list[str]]:
    """Discover .local hosts from /etc/hosts, env, instruction, and defaults; resolve via DNS."""
    candidates: set[str] = {"gui.local", "shop.local", "mail.local", "erp.local", "web.local", "biz.local", "api.local"}
    etc_hosts = Path("/etc/hosts")
    if etc_hosts.is_file():
        try:
            txt = etc_hosts.read_text(encoding="utf-8", errors="ignore")
            candidates.update(m.lower() for m in _LOCAL_HOST_RE.findall(txt))
        except OSError:
            pass
    for val in os.environ.values():
        if ".local" in val:
            candidates.update(m.lower() for m in _LOCAL_HOST_RE.findall(val))

    instruction_urls: list[str] = []
    seen_urls: set[str] = set()
    if instruction_text:
        candidates.update(m.lower() for m in _LOCAL_HOST_RE.findall(instruction_text))
        for raw_u in _LOCAL_URL_RE.findall(instruction_text):
            cleaned = raw_u.rstrip(".,;:!?)]}\"'`*>_")
            if cleaned not in seen_urls:
                seen_urls.add(cleaned)
                instruction_urls.append(cleaned)

    from concurrent.futures import ThreadPoolExecutor

    resolved_map: dict[str, list[str]] = {}
    sorted_hosts = sorted(candidates)
    with ThreadPoolExecutor(max_workers=min(6, max(1, len(sorted_hosts)))) as pool:
        for host, ips in zip(sorted_hosts, pool.map(_resolve_host, sorted_hosts)):
            if ips:
                resolved_map[host] = ips
    return sorted(resolved_map.keys()), resolved_map, instruction_urls


def discover_input_dirs() -> list[Path]:
    """Dynamically discover ALL non-output, non-hidden subdirectories under /app."""
    app_root = Path("/app")
    dirs: list[Path] = []
    if app_root.is_dir():
        for child in sorted(app_root.iterdir()):
            if not child.is_dir():
                continue
            if child.name.startswith(".") or child.name == "output":
                continue
            dirs.append(child)
    return dirs


def _check_gui_http_present() -> bool:
    if Path("/app/.gui_token").is_file():
        return True
    try:
        with urllib.request.urlopen("http://gui.local:8000/healthz", timeout=1.5) as resp:
            return 200 <= int(getattr(resp, "status", 200)) < 500
    except Exception:
        return False


def _check_gui_x11_present() -> bool:
    if Path("/tmp/.X11-unix/X99").exists():
        return True
    if any(p.exists() for p in (Path("/tmp/.san_sang"), Path("/app/.san_sang"))):
        return True
    try:
        out = subprocess.check_output(["ps", "aux"], text=True, timeout=2, stderr=subprocess.DEVNULL)
        return "Xvfb" in out and ":99" in out
    except Exception:
        return False


def _probe_gui_http_readiness() -> dict[str, Any]:
    """GET /healthz + authenticated GET /v1/status (NEVER prints bearer token)."""
    info: dict[str, Any] = {
        "ok": False,
        "healthz_ok": False,
        "healthz_status": 0,
        "status_ok": False,
        "status_code": 0,
        "token_present": False,
    }
    hz = http_get("http://gui.local:8000/healthz", timeout=3.0, follow_redirects=False)
    info["healthz_status"] = hz.get("status", 0)
    info["healthz_ok"] = 200 <= int(hz.get("status", 0)) < 300
    if hz.get("error"):
        info["healthz_error"] = hz["error"]

    tok_path = Path("/app/.gui_token")
    token = ""
    if tok_path.is_file():
        try:
            token = tok_path.read_text(encoding="utf-8", errors="ignore").strip()
            info["token_present"] = bool(token)
        except OSError:
            pass

    if token:
        st = http_get(
            "http://gui.local:8000/v1/status",
            headers={"Authorization": f"Bearer {token}"},
            timeout=3.0,
            follow_redirects=False,
        )
        info["status_code"] = st.get("status", 0)
        info["status_ok"] = 200 <= int(st.get("status", 0)) < 300
        if info["status_ok"] and st.get("body"):
            try:
                parsed = json.loads(st["body"])
                if isinstance(parsed, dict):
                    # Keep only non-secret scalar fields.
                    info["status_fields"] = {
                        k: v for k, v in parsed.items()
                        if k.lower() not in ("token", "api_key", "secret", "authorization", "cookie")
                        and isinstance(v, (str, int, float, bool, type(None)))
                    }
            except Exception:
                pass
        elif st.get("error"):
            info["status_error"] = st["error"]

    info["ok"] = bool(info["healthz_ok"] and info["status_ok"])
    return info


def _extract_cookie_secrets(cookie_header: str) -> list[str]:
    """Extract secret cookie values (never logged) so they can be redacted if echoed."""
    secrets: list[str] = []
    if not cookie_header:
        return secrets
    if len(cookie_header) >= 6:
        secrets.append(cookie_header)
    for part in cookie_header.split(";"):
        item = part.strip()
        if "=" in item:
            _, val = item.split("=", 1)
            val = val.strip()
            if len(val) >= 6:
                secrets.append(val)
        elif len(item) >= 6:
            secrets.append(item)
    return sorted(set(secrets), key=len, reverse=True)


def _sanitize_portal_text(text: str, secrets: list[str]) -> str:
    """Redact any cookie/session/auth header or token values before storing in portal_map."""
    if not text:
        return ""
    out = _SECRET_HEADER_RE.sub("[REDACTED_HEADER]", text)
    out = _BEARER_TOKEN_RE.sub("Bearer [REDACTED]", out)
    for sec in secrets:
        if sec and sec in out:
            out = out.replace(sec, "[REDACTED]")
    return out


def _select_biz_http_targets(
    hosts: list[str],
    instruction_urls: list[str],
    max_urls: int = PORTAL_MAP_MAX_URLS,
) -> list[str]:
    """Select distinct .local instruction URLs plus uncovered http://<host>:8080/ roots."""
    targets: list[str] = []
    seen_urls: set[str] = set()
    covered_hosts: set[str] = set()

    for raw_u in instruction_urls:
        sp = urllib.parse.urlsplit(raw_u.strip().rstrip(".,;:!?)]}\"'`*>_"))
        host_l = (sp.hostname or "").lower()
        if sp.scheme not in ("http", "https") or not sp.netloc or not host_l:
            continue
        if host_l == "gui.local" or not host_l.endswith(".local"):
            continue
        clean_u = urllib.parse.urlunsplit((sp.scheme, sp.netloc, sp.path or "/", sp.query, ""))
        if clean_u not in seen_urls:
            seen_urls.add(clean_u)
            targets.append(clean_u)
        covered_hosts.add(host_l)

    for h in hosts:
        host_l = h.strip().lower()
        if not host_l or host_l == "gui.local" or not host_l.endswith(".local"):
            continue
        if host_l in covered_hosts:
            continue
        root_u = f"http://{host_l}:8080/"
        if root_u not in seen_urls:
            seen_urls.add(root_u)
            targets.append(root_u)
        covered_hosts.add(host_l)

    return targets[:max_urls]


def _build_portal_map_entry(
    url: str,
    res: dict[str, Any],
    secrets: list[str] | None = None,
    saved_html: str | None = None,
    saved_json: str | None = None,
) -> dict[str, Any]:
    """Parse an authenticated HTTP GET result into a compact, secret-free portal_map entry."""
    sec_list = secrets or []
    safe_url = _sanitize_portal_text(url, sec_list)
    final_url = _sanitize_portal_text(str(res.get("final_url") or url), sec_list)
    status = int(res.get("status", 0) or 0)
    ok = bool(res.get("ok"))
    body = str(res.get("body") or "")

    title = ""
    links: list[dict[str, str]] = []
    forms: list[dict[str, Any]] = []
    api_endpoints: list[str] = []
    attachments: list[dict[str, str]] = []
    text_preview = ""

    if body:
        parsed: dict[str, Any] = {}
        discovered: dict[str, Any] = {}
        try:
            parsed = parse_html_structured(body, base_url=final_url)
            discovered = discover_portal_links(body, base_url=final_url)
        except Exception:
            parsed = {}
            discovered = {}

        title = _sanitize_portal_text(
            str(parsed.get("title") or discovered.get("title") or "").strip(),
            sec_list,
        )[:160]

        seen_att: set[str] = set()
        for item in list(discovered.get("attachments") or []) + list(parsed.get("attachments") or []):
            att_url = _sanitize_portal_text(str(item.get("url") or "").strip(), sec_list)
            if not att_url or att_url in seen_att:
                continue
            seen_att.add(att_url)
            att_txt = _sanitize_portal_text(str(item.get("text") or "").strip(), sec_list)[:100]
            attachments.append({"url": att_url, "text": att_txt})
            if len(attachments) >= PORTAL_MAP_MAX_ATTACHMENTS:
                break

        seen_hrefs: set[str] = set()
        for item in list(discovered.get("nav_links") or []) + list(discovered.get("attachments") or []):
            href = _sanitize_portal_text(str(item.get("url") or "").strip(), sec_list)
            if not href or href in seen_hrefs:
                continue
            seen_hrefs.add(href)
            txt = _sanitize_portal_text(str(item.get("text") or "").strip(), sec_list)[:100]
            links.append({"href": href, "text": txt})
            if len(links) >= PORTAL_MAP_MAX_LINKS:
                break

        if len(links) < PORTAL_MAP_MAX_LINKS:
            for ln in parsed.get("links") or []:
                href = _sanitize_portal_text(str(ln.get("href") or "").strip(), sec_list)
                if not href or href in seen_hrefs:
                    continue
                sp = urllib.parse.urlsplit(href)
                if sp.scheme not in ("http", "https") or not (sp.hostname or "").lower().endswith(".local"):
                    continue
                seen_hrefs.add(href)
                txt = _sanitize_portal_text(str(ln.get("text") or "").strip(), sec_list)[:100]
                links.append({"href": href, "text": txt})
                if len(links) >= PORTAL_MAP_MAX_LINKS:
                    break

        for form in (discovered.get("forms") or [])[:PORTAL_MAP_MAX_FORMS]:
            action = _sanitize_portal_text(str(form.get("action") or "").strip(), sec_list)
            method = str(form.get("method") or "GET").upper()
            inputs: list[str] = []
            seen_inp: set[str] = set()
            for fld in (form.get("fields") or [])[:20]:
                # Never include raw field `value` attributes (prevents leaking CSRF/tokens/secrets).
                fname = str(fld.get("name") or "").strip()
                ftype = str(fld.get("type") or "text").strip().lower()
                if not fname:
                    continue
                opts = fld.get("options")
                if opts and isinstance(opts, list):
                    opt_preview = "|".join(
                        _sanitize_portal_text(str(o).strip(), sec_list)[:24]
                        for o in opts[:6]
                        if str(o).strip()
                    )
                    desc = f"{fname}:{ftype}[{opt_preview}]" if opt_preview else f"{fname}:{ftype}"
                else:
                    desc = f"{fname}:{ftype}"
                if desc not in seen_inp:
                    seen_inp.add(desc)
                    inputs.append(desc)
            forms.append({
                "action": action,
                "method": method,
                "inputs": inputs,
            })

        seen_eps: set[str] = set()
        for ep in discovered.get("api_endpoints") or []:
            clean_ep = _sanitize_portal_text(str(ep).strip(), sec_list)
            if clean_ep and clean_ep not in seen_eps:
                seen_eps.add(clean_ep)
                api_endpoints.append(clean_ep)
                if len(api_endpoints) >= PORTAL_MAP_MAX_API_ENDPOINTS:
                    break

        raw_text = str(parsed.get("text") or "").strip()
        if not raw_text:
            raw_text = " ".join(body.split())
        text_preview = _sanitize_portal_text(raw_text, sec_list)[:PORTAL_MAP_TEXT_PREVIEW_CHARS]
    elif res.get("error"):
        err = _sanitize_portal_text(str(res["error"]), sec_list)
        text_preview = f"[error: {err}]"[:PORTAL_MAP_TEXT_PREVIEW_CHARS]

    entry: dict[str, Any] = {
        "url": safe_url,
        "final_url": final_url,
        "status": status,
        "ok": ok,
        "title": title,
        "links": links,
        "attachments": attachments,
        "forms": forms,
        "api_endpoints": api_endpoints,
        "text_preview": text_preview,
    }
    if saved_html:
        entry["saved_html"] = saved_html
    if saved_json:
        entry["saved_json"] = saved_json
    return entry


def _bound_portal_map(
    portal_map: list[dict[str, Any]],
    max_chars: int = PORTAL_MAP_MANIFEST_MAX_CHARS,
) -> list[dict[str, Any]]:
    """Bound portal_map so its compact JSON serialization is <= max_chars."""
    if not portal_map:
        return []

    def _ser_len(obj: Any) -> int:
        return len(json.dumps(obj, ensure_ascii=False))

    bounded: list[dict[str, Any]] = json.loads(json.dumps(portal_map, ensure_ascii=False))
    if _ser_len(bounded) <= max_chars:
        return bounded

    profiles = (
        (350, 15, 6, 8, 80, 160),
        (200, 10, 4, 5, 60, 140),
        (120, 6, 3, 3, 45, 120),
        (60, 4, 2, 2, 30, 100),
        (0, 2, 1, 1, 20, 80),
        (0, 0, 0, 0, 0, 80),
    )
    for txt_cap, lnk_cap, frm_cap, api_cap, lnk_txt_cap, href_cap in profiles:
        for entry in bounded:
            entry["text_preview"] = str(entry.get("text_preview") or "")[:txt_cap]
            entry["links"] = [
                {
                    "href": str(l.get("href") or "")[:href_cap],
                    "text": str(l.get("text") or "")[:lnk_txt_cap],
                }
                for l in (entry.get("links") or [])[:lnk_cap]
            ]
            entry["attachments"] = [
                {
                    "url": str(a.get("url") or "")[:href_cap],
                    "text": str(a.get("text") or "")[:lnk_txt_cap],
                }
                for a in (entry.get("attachments") or [])[:lnk_cap]
            ]
            entry["forms"] = [
                {
                    "action": str(f.get("action") or "")[:href_cap],
                    "method": str(f.get("method") or "GET"),
                    "inputs": list(f.get("inputs") or [])[:6],
                }
                for f in (entry.get("forms") or [])[:frm_cap]
            ]
            entry["api_endpoints"] = [
                str(ep)[:href_cap] for ep in (entry.get("api_endpoints") or [])[:api_cap]
            ]
        if _ser_len(bounded) <= max_chars:
            return bounded

    while bounded and _ser_len(bounded) > max_chars:
        bounded.pop()
    return bounded


def _probe_biz_http_readiness(
    hosts: list[str],
    instruction_urls: list[str],
    *,
    session_path: Path | None = None,
    timeout_sec: float = PORTAL_MAP_TIMEOUT_SEC,
    max_urls: int = PORTAL_MAP_MAX_URLS,
    extracted_dir: Path | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Verify distinct .local URLs return 2xx without /login redirect and build portal_map."""
    from concurrent.futures import ThreadPoolExecutor

    cookie_path = session_path if session_path is not None else Path("/app/.session")
    cookie_str = normalize_session_cookie(cookie_path) if cookie_path.is_file() else ""
    has_cookie = bool(cookie_str)
    secrets = _extract_cookie_secrets(cookie_str)

    targets = _select_biz_http_targets(hosts, instruction_urls, max_urls=max_urls)
    eff_timeout = min(float(timeout_sec), 6.0)

    def _fetch_one(url: str) -> tuple[str, dict[str, Any]]:
        res = http_get(
            url,
            session=cookie_str if has_cookie else None,
            timeout=eff_timeout,
            follow_redirects=True,
        )
        return url, res

    fetched: list[tuple[str, dict[str, Any]]] = []
    if targets:
        with ThreadPoolExecutor(max_workers=min(4, len(targets))) as pool:
            fetched = list(pool.map(_fetch_one, targets))

    save_dir = extracted_dir if extracted_dir is not None else (WORK / "extracted")
    checks: list[dict[str, Any]] = []
    portal_map: list[dict[str, Any]] = []
    for idx, (url, res) in enumerate(fetched):
        checks.append({
            "url": _sanitize_portal_text(url, secrets),
            "final_url": _sanitize_portal_text(str(res.get("final_url", url)), secrets),
            "status": res.get("status", 0),
            "ok": bool(res.get("ok")),
            "is_login_redirect": bool(res.get("is_login_redirect")),
            "error": _sanitize_portal_text(str(res["error"]), secrets) if res.get("error") else None,
        })
        saved_html: str | None = None
        saved_json: str | None = None
        raw_body = str(res.get("body") or "")
        if bool(res.get("ok")) and raw_body.strip():
            safe_url = _sanitize_portal_text(url, secrets)
            safe_final_url = _sanitize_portal_text(str(res.get("final_url") or url), secrets)
            sanitized_html = _sanitize_portal_text(raw_body, secrets)
            try:
                save_dir.mkdir(parents=True, exist_ok=True)
                saved_path = save_dir / f"portal_{idx}.html"
                saved_path.write_text(sanitized_html, encoding="utf-8")
                saved_html = str(saved_path)
            except OSError:
                saved_html = None
            try:
                save_dir.mkdir(parents=True, exist_ok=True)
                parsed_struct = parse_html_structured(sanitized_html, base_url=safe_final_url)
                # Strip raw form field values before persisting portal JSON to avoid leaking CSRF/tokens.
                safe_forms = [
                    {
                        "action": str(fm.get("action") or ""),
                        "method": str(fm.get("method") or "GET"),
                        "fields": [
                            {k: v for k, v in fl.items() if k != "value"}
                            for fl in (fm.get("fields") or [])
                        ],
                    }
                    for fm in (parsed_struct.get("forms") or [])
                ]
                json_payload = {
                    "url": safe_url,
                    "final_url": safe_final_url,
                    "status": int(res.get("status", 0) or 0),
                    "ok": True,
                    **parsed_struct,
                    "forms": safe_forms,
                }
                json_text = _sanitize_portal_text(
                    json.dumps(json_payload, ensure_ascii=False, indent=2),
                    secrets,
                )
                saved_json_path = save_dir / f"portal_{idx}.json"
                saved_json_path.write_text(json_text, encoding="utf-8")
                saved_json = str(saved_json_path)
            except Exception:
                saved_json = None
        portal_map.append(
            _build_portal_map_entry(url, res, secrets, saved_html=saved_html, saved_json=saved_json)
        )

    all_ok = bool(checks) and all(c["ok"] for c in checks)
    readiness = {
        "ok": all_ok,
        "has_session_cookie": has_cookie,
        "checked_count": len(checks),
        "endpoints": checks,
    }
    return readiness, portal_map


def _check_frame_nonblank(env: dict[str, str]) -> tuple[bool, float | None]:
    """Capture root window and verify frame stddev > 0 (convert first, stdlib fallback)."""
    tmp_png = WORK / "gui" / "_ready_probe.png"
    tmp_png.parent.mkdir(parents=True, exist_ok=True)
    if _check_cmd("import"):
        cmd = ["import", "-window", "root", str(tmp_png)]
    elif _check_cmd("scrot"):
        cmd = ["scrot", "-o", str(tmp_png)]
    else:
        return False, None
    try:
        subprocess.check_call(cmd, env=env, timeout=5, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        return False, None
    if not tmp_png.is_file() or tmp_png.stat().st_size == 0:
        return False, None

    if _check_cmd("convert"):
        try:
            out = subprocess.check_output(
                ["convert", str(tmp_png), "-format", "%[standard_deviation]", "info:"],
                text=True,
                timeout=4,
                stderr=subprocess.DEVNULL,
            ).strip()
            stddev = float(out)
            return stddev > 0.0, round(stddev, 4)
        except Exception:
            pass

    # Pure-stdlib fallback: check PNG byte diversity / decoded RGB variance.
    try:
        from gui_driver import _png_decode_rgb
        dec = _png_decode_rgb(tmp_png.read_bytes())
        if dec is not None:
            w, h, rgb = dec
            step = max(1, (w * h) // 500)
            vals = [rgb[i * 3] + rgb[i * 3 + 1] + rgb[i * 3 + 2] for i in range(0, w * h, step)]
            if vals:
                mean = sum(vals) / len(vals)
                var = sum((v - mean) ** 2 for v in vals) / len(vals)
                stddev = var ** 0.5
                return stddev > 0.0, round(stddev, 4)
    except Exception:
        pass
    return False, None


def _probe_gui_x11_readiness() -> dict[str, Any]:
    """Bounded wait (<=20s @ 0.5s) checking X99 socket, .san_sang, visible window, non-blank frame."""
    env = {**os.environ, "DISPLAY": os.environ.get("DISPLAY", ":99")}
    deadline = time.monotonic() + X11_READY_TIMEOUT_SEC
    san_sang_paths = [Path("/app/.san_sang"), Path("/tmp/.san_sang"), WORK / ".san_sang"]
    san_sang_expected = any(p.exists() for p in san_sang_paths)

    last_state: dict[str, Any] = {
        "ok": False,
        "x99_socket": False,
        "san_sang_present": False,
        "window_count": 0,
        "frame_nonblank": False,
        "frame_stddev": None,
        "wait_sec": 0.0,
    }
    start = time.monotonic()
    has_xdotool = _check_cmd("xdotool")

    while True:
        x99_ok = Path("/tmp/.X11-unix/X99").exists()
        san_ok = any(p.exists() for p in san_sang_paths)
        win_count = 0
        if x99_ok and has_xdotool:
            try:
                out = subprocess.check_output(
                    ["xdotool", "search", "--onlyvisible", "--name", "."],
                    text=True,
                    env=env,
                    timeout=3,
                    stderr=subprocess.DEVNULL,
                )
                win_count = len([ln for ln in out.splitlines() if ln.strip()])
            except Exception:
                win_count = 0

        nonblank = False
        stddev: float | None = None
        if x99_ok and (win_count > 0 or not has_xdotool):
            nonblank, stddev = _check_frame_nonblank(env)

        ready = (
            x99_ok
            and (not san_sang_expected or san_ok)
            and (win_count > 0 if has_xdotool else True)
            and nonblank
        )
        last_state = {
            "ok": ready,
            "x99_socket": x99_ok,
            "san_sang_present": san_ok,
            "window_count": win_count,
            "frame_nonblank": nonblank,
            "frame_stddev": stddev,
            "wait_sec": round(time.monotonic() - start, 3),
        }
        if ready or time.monotonic() >= deadline:
            break
        time.sleep(X11_READY_POLL_SEC)
    return last_state


def _detect_dates(text: str, filename: str = "") -> list[str]:
    """Extract normalized ISO YYYY-MM-DD dates from filename and text."""
    found: set[str] = set()
    sample = f"{filename}\n{text[:8000]}"
    for y, m, d in _ISO_DATE_RE.findall(sample):
        found.add(f"{y}-{m}-{d}")
    for d, m, y in _DMY_DATE_RE.findall(sample):
        found.add(f"{y}-{int(m):02d}-{int(d):02d}")
    for d, m, y in _VN_DATE_RE.findall(sample):
        found.add(f"{y}-{int(m):02d}-{int(d):02d}")
    return sorted(found)


def _detect_override_hints(text: str, filename: str = "") -> list[str]:
    sample = f"{filename}\n{text[:8000]}"
    return [label for label, pat in _OVERRIDE_PATTERNS if pat.search(sample)]


def _pdf_page_count(p: Path, timeout_sec: float = 2.0) -> int | None:
    if not _check_cmd("pdfinfo"):
        return None
    try:
        info = subprocess.check_output(
            ["pdfinfo", str(p)],
            text=True,
            timeout=max(0.5, timeout_sec),
            stderr=subprocess.DEVNULL,
        )
        for ln in info.splitlines():
            if ln.startswith("Pages:"):
                return int(ln.split(":", 1)[1].strip())
    except Exception:
        pass
    return None


def _extract_doc_text(p: Path, pdf_deadline: float) -> tuple[str, bool]:
    """Extract policy prose from TXT/MD/DOCX/PDF with Vietnamese NFC normalization.

    Scoped strictly to policy doc prose (NEVER applied to raw CSV/JSON/XML/hex data files).
    Returns (text, timed_out_or_capped).
    """
    ext = p.suffix.lower()
    if ext in (".txt", ".md"):
        try:
            return unicodedata.normalize("NFC", p.read_bytes().decode("utf-8-sig", errors="replace")), False
        except Exception:
            return "", False
    if ext == ".docx":
        try:
            return unicodedata.normalize("NFC", dump_docx(p)), False
        except Exception:
            return "", False
    if ext == ".pdf":
        remaining = pdf_deadline - time.monotonic()
        if remaining <= 0.1:
            return "", True
        if _check_cmd("pdftotext"):
            try:
                txt = subprocess.check_output(
                    ["pdftotext", "-layout", str(p), "-"],
                    text=True,
                    timeout=min(8.0, remaining),
                    stderr=subprocess.DEVNULL,
                )
                return unicodedata.normalize("NFC", txt), False
            except subprocess.TimeoutExpired:
                return "", True
            except Exception:
                pass
    return "", False


def _inventory_and_extract(
    input_dirs: list[Path],
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], dict[str, dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[str], bool, int]:
    all_items: list[dict[str, Any]] = []
    all_hashes: dict[str, dict[str, Any]] = {}
    policy_docs_map: dict[str, dict[str, Any]] = {}
    policy_summary: list[dict[str, Any]] = []
    xlsx_summary: list[dict[str, Any]] = []
    scanned_pdfs: list[str] = []

    extracted_dir = WORK / "extracted"
    used_stems: set[str] = set()
    total_map_chars = 0
    total_manifest_chars = 0
    total_xlsx_chars = 0
    pending_text_policies: list[dict[str, Any]] = []

    pdf_deadline = time.monotonic() + PDF_WALL_CLOCK_CAP_SEC
    pdf_extract_capped = False
    pdf_skipped_due_to_cap = 0

    for root in input_dirs:
        if not root.is_dir():
            continue
        for p in sorted(root.rglob("*")):
            if not p.is_file():
                continue
            rel_str = str(p)
            try:
                st = p.stat()
                digest = _sha256_file(p)
            except OSError:
                continue

            all_hashes[rel_str] = {
                "sha256": digest,
                "size": st.st_size,
                "mtime_ns": st.st_mtime_ns,
            }

            ext = p.suffix.lower()
            entry: dict[str, Any] = {"path": rel_str, "name": p.name, "ext": ext, "size": st.st_size}

            if ext == ".csv" and st.st_size <= 5_000_000:
                try:
                    raw_bytes = p.read_bytes()
                    try:
                        decoded = raw_bytes.decode("utf-8-sig")
                        lines = decoded.splitlines()
                        entry["encoding"] = "utf-8"
                        entry["header"] = lines[0].strip()[:200] if lines else ""
                        entry["row_count"] = max(0, len(lines) - 1)
                    except UnicodeDecodeError:
                        lines_b = raw_bytes.splitlines()
                        entry["encoding"] = "legacy_non_utf8"
                        entry["header"] = lines_b[0].decode("latin-1", errors="replace").strip()[:200] if lines_b else ""
                        entry["row_count"] = max(0, len(lines_b) - 1)
                        entry["hex_preview"] = raw_bytes[:120].hex(" ")
                except OSError:
                    pass

            elif ext == ".pdf":
                rem_for_info = max(0.5, min(2.0, pdf_deadline - time.monotonic()))
                pages = _pdf_page_count(p, timeout_sec=rem_for_info) if not pdf_extract_capped else None
                if pages is not None:
                    entry["pages"] = pages

            elif ext == ".xlsx":
                data = dump_xlsx(p, max_rows=200)
                if not data.get("error"):
                    entry["sheets"] = list(data.get("sheets", {}).keys())
                stem = p.stem
                if stem in used_stems:
                    stem = f"{root.name}_" + "_".join(p.relative_to(root).with_suffix("").parts)
                used_stems.add(stem)
                saved_xlsx = extracted_dir / f"{stem}.xlsx.json"
                try:
                    saved_xlsx.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                except OSError:
                    pass
                compact_str = json.dumps(data.get("sheets", {}), ensure_ascii=False)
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
                card_json = json.dumps(schema_card, ensure_ascii=False, sort_keys=True)
                total_xlsx_chars += len(card_json)
                xlsx_summary.append({
                    "path": rel_str,
                    "name": p.name,
                    "saved_path": str(saved_xlsx),
                    "sheets": list(sheets_map.keys()),
                    "schema_card": schema_card,
                    "total_chars": len(compact_str),
                    "truncated": len(compact_str) > len(card_json),
                    "preview": card_json,
                })

            # Extract policy docs across ALL discovered input_dirs.
            if ext in (".pdf", ".txt", ".md", ".docx"):
                capped_here = False
                text = ""
                if ext == ".pdf" and time.monotonic() >= pdf_deadline:
                    capped_here = True
                    pdf_extract_capped = True
                    pdf_skipped_due_to_cap += 1
                else:
                    raw_txt, capped_here = _extract_doc_text(p, pdf_deadline)
                    text = raw_txt.strip()
                    if ext == ".pdf" and capped_here:
                        pdf_extract_capped = True
                        pdf_skipped_due_to_cap += 1

                non_ws = len("".join(text.split()))
                is_scanned = (ext == ".pdf" and not capped_here and non_ws < 30 and st.st_size > 2_000)
                dates = _detect_dates(text, p.name)
                hints = _detect_override_hints(text, p.name)

                if is_scanned:
                    entry["scanned_pdf"] = True
                    scanned_pdfs.append(rel_str)
                    policy_docs_map[rel_str] = {
                        "path": rel_str,
                        "name": p.name,
                        "size": st.st_size,
                        "pages": entry.get("pages"),
                        "detected_dates": dates,
                        "override_hints": hints,
                        "saved_path": None,
                        "total_chars": non_ws,
                        "scanned_pdf": True,
                        "text_preview": "[SCANNED_IMAGE_ONLY_PDF: render via extract.py pdf-pages and inspect visually.]",
                    }
                    policy_summary.append({
                        "path": rel_str,
                        "name": p.name,
                        "size": st.st_size,
                        "pages": entry.get("pages"),
                        "detected_dates": dates,
                        "override_hints": hints,
                        "saved_path": None,
                        "total_chars": non_ws,
                        "truncated": False,
                        "scanned_pdf": True,
                        "preview": "[SCANNED_IMAGE_ONLY_PDF]",
                    })
                elif capped_here:
                    policy_docs_map[rel_str] = {
                        "path": rel_str,
                        "name": p.name,
                        "size": st.st_size,
                        "pages": entry.get("pages"),
                        "detected_dates": dates,
                        "override_hints": hints,
                        "saved_path": None,
                        "total_chars": 0,
                        "scanned_pdf": False,
                        "extract_capped": True,
                        "text_preview": "[PDF_EXTRACT_DEFERRED: wall-clock cap reached; inspect on demand via pdftotext or extract.py pdf-pages]",
                    }
                    policy_summary.append({
                        "path": rel_str,
                        "name": p.name,
                        "size": st.st_size,
                        "pages": entry.get("pages"),
                        "detected_dates": dates,
                        "override_hints": hints,
                        "saved_path": None,
                        "total_chars": 0,
                        "truncated": True,
                        "scanned_pdf": False,
                        "extract_capped": True,
                        "preview": "[PDF_EXTRACT_DEFERRED]",
                    })
                elif text:
                    stem = p.stem
                    if stem in used_stems:
                        stem = f"{root.name}_" + "_".join(p.relative_to(root).with_suffix("").parts)
                    used_stems.add(stem)
                    saved_path = extracted_dir / f"{stem}.txt"
                    try:
                        saved_path.write_text(text, encoding="utf-8")
                    except OSError:
                        pass

                    pending_text_policies.append({
                        "path": rel_str,
                        "name": p.name,
                        "size": st.st_size,
                        "pages": entry.get("pages"),
                        "detected_dates": dates,
                        "override_hints": hints,
                        "saved_path": str(saved_path),
                        "full_text": text,
                    })

            all_items.append(entry)

    # Sort policy docs with overrides/addenda and newest detected dates FIRST before allocating preview budgets
    # so newer amendments are never starved by alphabetical file order.
    def _chrono_key(doc: dict[str, Any]) -> tuple[int, int, str]:
        path_low = str(doc.get("path") or "").lower()
        hints = doc.get("override_hints") or []
        dates = doc.get("detected_dates") or doc.get("dates") or []
        is_override = (
            0
            if (hints or any(k in path_low for k in ("bo_sung", "phu_luc", "addendum", "override", "errata", "dinh_chinh", "dieu_chinh")))
            else 1
        )
        date_rank = 0
        if dates:
            mx = max(str(d) for d in dates).replace("-", "")
            if mx.isdigit():
                date_rank = -int(mx)
        return (is_override, date_rank, path_low)

    pending_text_policies.sort(key=_chrono_key)
    for item in pending_text_policies:
        rel_str = item["path"]
        text = item["full_text"]
        map_budget = max(0, 60_000 - total_map_chars)
        map_preview = text[: min(25_000, map_budget)]
        total_map_chars += len(map_preview)
        policy_docs_map[rel_str] = {
            "path": rel_str,
            "name": item["name"],
            "size": item["size"],
            "pages": item["pages"],
            "detected_dates": item["detected_dates"],
            "override_hints": item["override_hints"],
            "saved_path": item["saved_path"],
            "total_chars": len(text),
            "scanned_pdf": False,
            "text_preview": map_preview,
        }

        # Align manifest preview budget with context_builder._INLINE_POLICY_CHAR_CAP (24K total, 12K/doc)
        # so policies <= 12K chars arrive verbatim at Turn 1 with zero extra read turns.
        man_budget = max(0, 24_000 - total_manifest_chars)
        man_preview = text[: min(12_000, man_budget)]
        total_manifest_chars += len(man_preview)
        policy_summary.append({
            "path": rel_str,
            "name": item["name"],
            "size": item["size"],
            "pages": item["pages"],
            "detected_dates": item["detected_dates"],
            "override_hints": item["override_hints"],
            "saved_path": item["saved_path"],
            "total_chars": len(text),
            "truncated": len(text) > len(man_preview),
            "scanned_pdf": False,
            "preview": man_preview,
        })

    policy_summary.sort(key=_chrono_key)
    ordered_policy_map = dict(sorted(policy_docs_map.items(), key=lambda kv: _chrono_key(kv[1])))

    return (
        all_items,
        all_hashes,
        ordered_policy_map,
        policy_summary,
        xlsx_summary,
        sorted(set(scanned_pdfs)),
        pdf_extract_capped,
        pdf_skipped_due_to_cap,
    )


def main() -> None:
    t0 = time.monotonic()
    for sub in ("extracted", "bookmarks", "gui", "recalc", "solvers", "ocr_pages"):
        (WORK / sub).mkdir(parents=True, exist_ok=True)

    # Back up auth files silently so accidental curl -c never destroys them.
    for tok_name in (".session", ".gui_token"):
        src = Path("/app") / tok_name
        if src.is_file():
            try:
                data = src.read_bytes()
                if data.strip():
                    (WORK / f"{tok_name}.bak").write_bytes(data)
            except OSError:
                pass

    instruction_text = _read_instruction_text()
    hosts, host_ips, instruction_urls = discover_hosts_and_urls(instruction_text)
    has_session = Path("/app/.session").is_file()
    gui_http = _check_gui_http_present()
    gui_x11 = _check_gui_x11_present()

    if gui_http:
        topology = "GUI_HTTP"
    elif gui_x11:
        topology = "GUI_X11"
    elif has_session or any(h != "gui.local" for h in hosts):
        topology = "BIZ_HTTP"
    else:
        topology = "CLI_DATA"

    # Stage 2 live readiness checks (+ Stage 1 BIZ_HTTP portal pre-discovery).
    portal_map: list[dict[str, Any]] = []
    if topology == "GUI_HTTP":
        readiness: dict[str, Any] = _probe_gui_http_readiness()
    elif topology == "GUI_X11":
        readiness = _probe_gui_x11_readiness()
    elif topology == "BIZ_HTTP":
        readiness, portal_map = _probe_biz_http_readiness(hosts, instruction_urls)
    else:
        readiness = {"ok": True, "mode": "CLI_DATA"}

    input_dirs = discover_input_dirs()
    input_dir_strs = [str(d) for d in input_dirs]

    (
        all_items,
        all_hashes,
        policy_docs_map,
        policy_summary,
        xlsx_summary,
        scanned_pdfs,
        pdf_capped,
        pdf_skipped,
    ) = _inventory_and_extract(input_dirs)

    (WORK / ".input_dirs.json").write_text(
        json.dumps(input_dir_strs, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (WORK / ".input_hashes.json").write_text(
        json.dumps(all_hashes, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (WORK / "policy_docs.json").write_text(
        json.dumps(policy_docs_map, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if topology == "BIZ_HTTP" or portal_map:
        (WORK / "portal_map.json").write_text(
            json.dumps(portal_map, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    bounded_portal_map = _bound_portal_map(portal_map, max_chars=PORTAL_MAP_MANIFEST_MAX_CHARS)

    output_dir = Path("/app/output")
    existing_outputs = (
        sorted(str(p) for p in output_dir.rglob("*") if p.is_file())
        if output_dir.is_dir()
        else []
    )

    manifest: dict[str, Any] = {
        "topology": topology,
        "gui_http": gui_http,
        "gui_x11": gui_x11,
        "has_session_cookie": has_session,
        "hosts": hosts,
        "host_ips": host_ips,
        "instruction_urls": instruction_urls[:20],
        "readiness": readiness,
        "input_dirs": input_dir_strs,
        "input_files": all_items,
        "input_hash_count": len(all_hashes),
        "scanned_pdfs": scanned_pdfs,
        "pdf_extract_capped": pdf_capped,
        "pdf_extract_skipped": pdf_skipped,
        "existing_outputs": existing_outputs,
        "policy_docs": policy_summary,
        "xlsx_docs": xlsx_summary,
        "portal_map": bounded_portal_map,
        "probe_elapsed_sec": round(time.monotonic() - t0, 3),
        "capabilities": {
            "python": {
                m: _check_mod(m)
                for m in ("openpyxl", "pandas", "pdfplumber", "pypdf", "fitz", "PIL", "cv2", "bs4")
            },
            "cli": {
                c: _check_cmd(c)
                for c in (
                    "pdftotext", "pdftoppm", "pdfinfo", "libreoffice", "soffice",
                    "xdotool", "import", "convert", "curl", "jq", "unzip",
                    "xclip", "xsel", "xwininfo", "xprop",
                )
            },
        },
    }

    manifest_text = json.dumps(manifest, ensure_ascii=False)
    (WORK / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (WORK / "env_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(manifest_text)


if __name__ == "__main__":
    main()
