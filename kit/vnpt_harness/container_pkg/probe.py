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
    fetch_file,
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


_JS_SCRIPT_SRC_RE = re.compile(r"""<script\b[^>]*\bsrc\s*=\s*["']([^"']+\.js(?:\?[^"']*)?)["']""", re.IGNORECASE)
_JS_API_ROUTE_RE = re.compile(r"""["'`](/api/[A-Za-z0-9_./:-]{1,100})(?:\?[^"'`]*)?["'`]""")
_JS_MUT_HINT_RE = re.compile(
    r"""(?:\b(?:POST|PUT|PATCH|DELETE)\b|method\s*:\s*["'](?:POST|PUT|PATCH|DELETE)["']|\.(?:post|put|patch|delete)\s*\()[^;\n]{0,120}["'`](/api/[A-Za-z0-9_./:-]{1,100})["'`]|["'`](/api/[A-Za-z0-9_./:-]{1,100})["'`][^;\n]{0,120}(?:\b(?:POST|PUT|PATCH|DELETE)\b|method\s*:\s*["'](?:POST|PUT|PATCH|DELETE)["'])""",
    re.IGNORECASE,
)
_NAV_SKIP_PATH_RE = re.compile(
    r"(?:/logout|/dang-xuat|/signout|/login|/signin|/dang-nhap|\.(?:css|js|png|jpg|jpeg|gif|webp|svg|ico|woff2?|ttf|pdf|xlsx|xls|docx|doc|zip|gz|tar)(?:$|[?#])|/(?:download|tai-ve|attachments?|uploads?|files)/)",
    re.IGNORECASE,
)
_MAIL_MSG_LINK_RE = re.compile(r"/mail/([A-Za-z0-9_-]{2,40})(?:$|[?#])", re.IGNORECASE)


def _summarize_api_json(payload: Any) -> tuple[int | None, list[str], dict[str, Any]]:
    meta: dict[str, Any] = {}
    if isinstance(payload, dict):
        keys = [str(k) for k in list(payload.keys())[:15]]
        total: int | None = None
        for tk in ("total", "count", "totalCount"):
            if isinstance(payload.get(tk), (int, float)):
                total = int(payload[tk])
                meta[tk] = total
                break
        for pk in ("offset", "nextOffset", "limit", "page", "pages"):
            if pk in payload and isinstance(payload[pk], (int, float, type(None))):
                meta[pk] = payload[pk]
        if isinstance(payload.get("items"), list):
            meta["items_len"] = len(payload["items"])
            if total is None:
                total = len(payload["items"])
            if payload["items"] and isinstance(payload["items"][0], dict):
                meta["item_keys"] = [str(k) for k in list(payload["items"][0].keys())[:14]]
        return total, keys, meta
    if isinstance(payload, list):
        item_keys = [str(k) for k in list(payload[0].keys())[:14]] if payload and isinstance(payload[0], dict) else []
        if item_keys:
            meta["item_keys"] = item_keys
        return len(payload), ["<list>"], meta
    return None, [], meta


def _introspect_spa_apis(
    fetched: list[tuple[str, dict[str, Any]]],
    *,
    cookie_str: str,
    secrets: list[str],
    save_dir: Path,
    deadline: float,
) -> dict[str, Any]:
    """Detect SPA (e.g. `mot-trang` app.js), extract /api/* routes, and probe top GET collections."""
    from concurrent.futures import ThreadPoolExecutor

    js_targets: list[tuple[str, str]] = []  # (origin, js_url)
    seen_js: set[str] = set()
    for url, res in fetched:
        if not res.get("ok"):
            continue
        body = str(res.get("body") or "")
        if not body:
            continue
        final_u = str(res.get("final_url") or url)
        sp = urllib.parse.urlsplit(final_u)
        if not sp.netloc:
            continue
        origin = f"{sp.scheme}://{sp.netloc}"
        parsed_text = ""
        try:
            parsed_text = str(parse_html_structured(body, base_url=final_u).get("text") or "").strip()
        except Exception:
            parsed_text = ""
        looks_spa = (
            len(parsed_text) < 900
            or "mot-trang" in body.lower()
            or 'id="app"' in body.lower()
            or 'id="root"' in body.lower()
            or "/api/v1/" in body
        )
        if not looks_spa:
            continue
        for raw_src in _JS_SCRIPT_SRC_RE.findall(body):
            full_js = urllib.parse.urljoin(final_u, raw_src.strip())
            jsp = urllib.parse.urlsplit(full_js)
            if jsp.netloc == sp.netloc and full_js not in seen_js:
                seen_js.add(full_js)
                js_targets.append((origin, full_js))
                if len(js_targets) >= 2:
                    break
        if len(js_targets) >= 2:
            break

    if not js_targets or time.monotonic() >= deadline:
        return {}

    js_dir = save_dir / "js"
    api_dir = save_dir / "api"
    all_routes: set[str] = set()
    mutating_routes: set[str] = set()
    origin_for_route: dict[str, str] = {}
    js_files_saved: list[str] = []

    for idx, (origin, js_url) in enumerate(js_targets):
        rem = deadline - time.monotonic()
        if rem <= 0.4:
            break
        r_js = http_get(js_url, session=cookie_str or None, timeout=min(3.0, rem), follow_redirects=True)
        if not r_js.get("ok") or not r_js.get("body"):
            continue
        js_body = _sanitize_portal_text(str(r_js["body"]), secrets)
        try:
            js_dir.mkdir(parents=True, exist_ok=True)
            jname = Path(urllib.parse.urlsplit(js_url).path).name or f"app_{idx}.js"
            jname = re.sub(r"[^A-Za-z0-9_.-]+", "_", jname)[:60]
            jp = js_dir / jname
            jp.write_text(js_body, encoding="utf-8")
            js_files_saved.append(str(jp))
        except OSError:
            pass
        for rt in _JS_API_ROUTE_RE.findall(js_body):
            clean_rt = rt.rstrip("/") or rt
            if "{" in clean_rt or "${" in clean_rt or clean_rt.endswith(("/", ":")):
                continue
            all_routes.add(clean_rt)
            origin_for_route.setdefault(clean_rt, origin)
        for m1, m2 in _JS_MUT_HINT_RE.findall(js_body):
            mr = (m1 or m2).strip()
            if mr:
                mutating_routes.add(mr)

    if not all_routes:
        return {"js_files": js_files_saved, "routes": [], "mutating_routes": [], "collections": []}

    # Prioritize /api/v1/me then clean top-level collection endpoints (no dynamic segments).
    def _route_rank(rt: str) -> tuple[int, int, str]:
        if rt.endswith("/me"):
            return (0, 0, rt)
        segs = [s for s in rt.split("/") if s]
        is_top = 0 if len(segs) <= 3 else 1
        return (1, is_top, rt)

    candidate_gets = sorted(all_routes, key=_route_rank)
    probe_targets: list[tuple[str, str]] = []
    for rt in candidate_gets:
        # Skip obvious single-item routes with trailing numeric/code ids
        last = rt.rsplit("/", 1)[-1]
        if last.isdigit() or re.fullmatch(r"[A-Z]+-\d+", last):
            continue
        probe_targets.append((rt, f"{origin_for_route[rt]}{rt}"))
        if len(probe_targets) >= 7:
            break

    collections: list[dict[str, Any]] = []
    if probe_targets and time.monotonic() < deadline:
        def _probe_api(item: tuple[str, str]) -> tuple[str, str, dict[str, Any]]:
            rt, full_u = item
            rem = max(0.8, min(3.0, deadline - time.monotonic()))
            return rt, full_u, http_get(full_u, session=cookie_str or None, timeout=rem, follow_redirects=False)

        with ThreadPoolExecutor(max_workers=min(4, len(probe_targets))) as pool:
            api_results = list(pool.map(_probe_api, probe_targets))

        for idx, (rt, full_u, res) in enumerate(api_results):
            if not res.get("ok") or not res.get("body"):
                continue
            body_s = str(res["body"]).strip()
            if not body_s.startswith(("{", "[")):
                continue
            try:
                parsed = json.loads(body_s)
            except Exception:
                continue
            total, keys, meta = _summarize_api_json(parsed)
            saved_p: str | None = None
            try:
                api_dir.mkdir(parents=True, exist_ok=True)
                slug = re.sub(r"[^A-Za-z0-9_-]+", "_", rt.strip("/"))[:50] or f"api_{idx}"
                sp_out = api_dir / f"{slug}.json"
                sp_out.write_text(_sanitize_portal_text(body_s[:250_000], secrets), encoding="utf-8")
                saved_p = str(sp_out)
            except OSError:
                saved_p = None
            collections.append({
                "route": rt,
                "url": _sanitize_portal_text(full_u, secrets),
                "total": total,
                "keys": keys,
                "meta": meta,
                "saved_path": saved_p,
            })

    catalog = {
        "js_files": js_files_saved,
        "routes": sorted(all_routes)[:40],
        "mutating_routes": sorted(mutating_routes)[:25],
        "collections": collections,
        "saved_path": str(save_dir / "api_catalog.json"),
    }
    try:
        save_dir.mkdir(parents=True, exist_ok=True)
        (save_dir / "api_catalog.json").write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass
    return catalog


def _crawl_ssr_nav_pages(
    portal_map: list[dict[str, Any]],
    *,
    already_seen: set[str],
    cookie_str: str,
    secrets: list[str],
    save_dir: Path,
    deadline: float,
    max_pages: int = 12,
) -> list[dict[str, Any]]:
    """Concurrently crawl up to `max_pages` depth-1 same-origin nav links for SSR skins."""
    from concurrent.futures import ThreadPoolExecutor

    candidates: list[str] = []
    seen: set[str] = set(already_seen)
    for entry in portal_map:
        for lk in entry.get("links") or []:
            href = str(lk.get("href") or "").strip() if isinstance(lk, dict) else str(lk or "").strip()
            if not href or href in seen:
                continue
            sp = urllib.parse.urlsplit(href)
            if sp.scheme not in ("http", "https") or not (sp.hostname or "").lower().endswith(".local"):
                continue
            if (sp.hostname or "").lower() == "gui.local":
                continue
            if _NAV_SKIP_PATH_RE.search(sp.path or ""):
                continue
            if _MAIL_MSG_LINK_RE.search(sp.path or ""):
                continue
            seen.add(href)
            candidates.append(href)
            if len(candidates) >= max_pages:
                break
        if len(candidates) >= max_pages:
            break

    if not candidates or time.monotonic() >= deadline:
        return []

    def _fetch_nav(u: str) -> tuple[str, dict[str, Any]]:
        rem = max(0.8, min(3.0, deadline - time.monotonic()))
        return u, http_get(u, session=cookie_str or None, timeout=rem, follow_redirects=True)

    with ThreadPoolExecutor(max_workers=min(6, len(candidates))) as pool:
        results = list(pool.map(_fetch_nav, candidates))

    nav_summary: list[dict[str, Any]] = []
    for idx, (u, res) in enumerate(results):
        if not res.get("ok") or not res.get("body"):
            continue
        raw_body = _sanitize_portal_text(str(res["body"]), secrets)
        final_u = _sanitize_portal_text(str(res.get("final_url") or u), secrets)
        try:
            parsed = parse_html_structured(raw_body, base_url=final_u)
            disc = discover_portal_links(raw_body, base_url=final_u)
        except Exception:
            continue
        safe_forms = [
            {
                "action": _sanitize_portal_text(str(fm.get("action") or ""), secrets),
                "method": str(fm.get("method") or "GET").upper(),
                "inputs": [
                    str(fl.get("name") or "") for fl in (fm.get("fields") or [])[:12] if isinstance(fl, dict) and fl.get("name")
                ],
            }
            for fm in (disc.get("forms") or [])[:8]
        ]
        tables_meta = [
            {
                "headers": [str(h)[:30] for h in (tb.get("headers") or [])[:10]],
                "row_count": len(tb.get("rows") or []),
            }
            for tb in (parsed.get("tables") or [])[:5]
            if isinstance(tb, dict)
        ]
        saved_json: str | None = None
        try:
            save_dir.mkdir(parents=True, exist_ok=True)
            sp_json = save_dir / f"nav_{idx:02d}.json"
            payload = {
                "url": _sanitize_portal_text(u, secrets),
                "final_url": final_u,
                "status": int(res.get("status", 0) or 0),
                **parsed,
                "forms": [
                    {
                        "action": str(fm.get("action") or ""),
                        "method": str(fm.get("method") or "GET"),
                        "fields": [{k: v for k, v in fl.items() if k != "value"} for fl in (fm.get("fields") or [])],
                    }
                    for fm in (parsed.get("forms") or [])
                ],
            }
            sp_json.write_text(_sanitize_portal_text(json.dumps(payload, ensure_ascii=False, indent=2), secrets), encoding="utf-8")
            saved_json = str(sp_json)
        except OSError:
            saved_json = None
        nav_summary.append({
            "url": _sanitize_portal_text(u, secrets),
            "title": _sanitize_portal_text(str(parsed.get("title") or ""), secrets)[:80],
            "tables": tables_meta,
            "forms": safe_forms,
            "attachments": len(disc.get("attachments") or []),
            "saved_json": saved_json,
        })

    if nav_summary:
        try:
            (WORK / "portal_nav_map.json").write_text(json.dumps(nav_summary, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass
    return nav_summary


def _dump_mail_inbox(
    hosts: list[str],
    portal_map: list[dict[str, Any]],
    *,
    cookie_str: str,
    secrets: list[str],
    save_dir: Path,
    deadline: float,
    max_messages: int = 20,
) -> dict[str, Any]:
    """Auto-discover /mail inbox across shop/mail hosts and dump up to `max_messages` messages."""
    from concurrent.futures import ThreadPoolExecutor

    inbox_candidates: list[str] = []
    seen_inbox: set[str] = set()

    def _add_inbox(u: str) -> None:
        if u and u not in seen_inbox:
            seen_inbox.add(u)
            inbox_candidates.append(u)

    for entry in portal_map:
        for lk in entry.get("links") or []:
            href = str(lk.get("href") or "").strip() if isinstance(lk, dict) else ""
            if href and urllib.parse.urlsplit(href).path.rstrip("/") in ("/mail", "/inbox", "/mail/inbox"):
                _add_inbox(href)
    for h in hosts:
        hl = h.strip().lower()
        if hl in ("mail.local", "shop.local"):
            _add_inbox(f"http://{hl}:8080/mail")

    if not inbox_candidates or time.monotonic() >= deadline:
        return {}

    msg_urls: list[tuple[str, str]] = []
    seen_msgs: set[str] = set()
    active_inbox_url: str | None = None

    for inbox_u in inbox_candidates:
        rem = deadline - time.monotonic()
        if rem <= 0.5:
            break
        res = http_get(inbox_u, session=cookie_str or None, timeout=min(3.0, rem), follow_redirects=True)
        if not res.get("ok") or not res.get("body"):
            continue
        body_s = _sanitize_portal_text(str(res["body"]), secrets)
        final_u = str(res.get("final_url") or inbox_u)
        try:
            disc = discover_portal_links(body_s, base_url=final_u)
            parsed = parse_html_structured(body_s, base_url=final_u)
        except Exception:
            continue
        found_here: list[tuple[str, str]] = []
        for lk in list(disc.get("nav_links") or []) + list(parsed.get("links") or []):
            href = str(lk.get("url") or lk.get("href") or "").strip()
            if not href or href in seen_msgs:
                continue
            sp = urllib.parse.urlsplit(href)
            m = _MAIL_MSG_LINK_RE.search(sp.path or "")
            if m and m.group(1).lower() not in ("inbox", "sent", "send", "compose", "drafts"):
                seen_msgs.add(href)
                found_here.append((m.group(1), href))
                if len(msg_urls) + len(found_here) >= max_messages:
                    break
        if found_here or active_inbox_url is None:
            active_inbox_url = active_inbox_url or _sanitize_portal_text(final_u, secrets)
        msg_urls.extend(found_here)
        if len(msg_urls) >= max_messages:
            break

    if not active_inbox_url and not msg_urls:
        return {}

    messages_out: list[dict[str, Any]] = []
    if msg_urls and time.monotonic() < deadline:
        def _fetch_msg(item: tuple[str, str]) -> tuple[str, str, dict[str, Any]]:
            mid, mu = item
            rem = max(0.8, min(3.0, deadline - time.monotonic()))
            return mid, mu, http_get(mu, session=cookie_str or None, timeout=rem, follow_redirects=True)

        with ThreadPoolExecutor(max_workers=min(6, len(msg_urls))) as pool:
            fetched_msgs = list(pool.map(_fetch_msg, msg_urls))

        for mid, mu, res in fetched_msgs:
            if not res.get("ok") or not res.get("body"):
                continue
            raw_m = _sanitize_portal_text(str(res["body"]), secrets)
            try:
                p_m = parse_html_structured(raw_m, base_url=mu)
                d_m = discover_portal_links(raw_m, base_url=mu)
            except Exception:
                continue
            atts = [
                {
                    "url": _sanitize_portal_text(str(a.get("url") or ""), secrets),
                    "text": _sanitize_portal_text(str(a.get("text") or ""), secrets)[:80],
                }
                for a in (d_m.get("attachments") or [])[:10]
                if isinstance(a, dict) and a.get("url")
            ]
            messages_out.append({
                "id": mid,
                "url": _sanitize_portal_text(mu, secrets),
                "title": _sanitize_portal_text(str(p_m.get("title") or ""), secrets)[:140],
                "text": _sanitize_portal_text(str(p_m.get("text") or ""), secrets)[:4000],
                "attachments": atts,
                "forms": [
                    {
                        "action": _sanitize_portal_text(str(fm.get("action") or ""), secrets),
                        "method": str(fm.get("method") or "GET").upper(),
                        "inputs": [str(fl.get("name") or "") for fl in (fm.get("fields") or [])[:12] if isinstance(fl, dict) and fl.get("name")],
                    }
                    for fm in (d_m.get("forms") or [])[:4]
                ],
            })

    inbox_payload = {
        "inbox_url": active_inbox_url,
        "count": len(messages_out),
        "messages": messages_out,
        "saved_path": str(save_dir / "mail_inbox.json"),
    }
    try:
        save_dir.mkdir(parents=True, exist_ok=True)
        (save_dir / "mail_inbox.json").write_text(json.dumps(inbox_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass
    return {
        "inbox_url": active_inbox_url,
        "count": len(messages_out),
        "saved_path": str(save_dir / "mail_inbox.json"),
        "messages": [
            {"id": m["id"], "url": m["url"], "title": m["title"], "attachments": len(m["attachments"])}
            for m in messages_out[:20]
        ],
    }


_DIGEST_MAX_DETAILS = 40
_DIGEST_MAX_ROWS = 60
_DIGEST_MAX_FILES = 12
_ACTION_LINK_RE = re.compile(
    r"(?:logout|dang-xuat|delete|remove|approve|reject|cancel|confirm|/xoa|/huy|/duyet|/tu-choi|/xac-nhan|/gui(?:$|[/?]))",
    re.IGNORECASE,
)


def _table_lines(table: dict[str, Any], max_rows: int) -> list[str]:
    rows = table.get("rows") or []  # includes the header row
    lines = [" | ".join(" ".join(str(c).split()) for c in row) for row in rows[:max_rows]]
    if len(rows) > max_rows:
        lines.append(f"... {len(rows) - max_rows} more rows on this page")
    return lines


def _build_site_digest(
    *,
    save_dir: Path,
    cookie_str: str,
    secrets: list[str],
    deadline: float,
) -> dict[str, Any]:
    """Write one plain-text file with every list, linked detail page and message already fetched.

    Web tasks spent about 9 commands printing saved JSON and 8 fetching pages before the first solver. Long lists
    (more linked rows than the cap) are catalogues, so only a few sample details are opened for them.
    """
    from concurrent.futures import ThreadPoolExecutor

    sections: list[str] = []
    detail_urls: list[str] = []
    seen: set[str] = set()
    large_lists: list[str] = []
    pages: list[dict[str, Any]] = []
    for saved in sorted(save_dir.glob("portal_*.json")) + sorted(save_dir.glob("nav_*.json")):
        try:
            page = json.loads(saved.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(page, dict):
            pages.append(page)
            seen.update(str(page.get(k) or "") for k in ("url", "final_url"))
    for page in pages:
        lines = [f"##### LIST PAGE {page.get('url')} — {page.get('title', '')}"]
        for table in page.get("tables") or []:
            if not isinstance(table, dict):
                continue
            lines.extend(_table_lines(table, _DIGEST_MAX_ROWS))
            row_links: list[str] = []
            for urls in table.get("row_links") or []:
                for href in (urls or [])[:2]:
                    href = str(href or "")
                    parts = urllib.parse.urlsplit(href)
                    if (
                        parts.scheme in ("http", "https")
                        and (parts.hostname or "").lower().endswith(".local")
                        and href not in seen
                        and not _ACTION_LINK_RE.search(f"{parts.path}?{parts.query}")
                        and not _NAV_SKIP_PATH_RE.search(parts.path or "")
                        and not _MAIL_MSG_LINK_RE.search(parts.path or "")
                    ):
                        seen.add(href)
                        row_links.append(href)
            if len(row_links) > _DIGEST_MAX_DETAILS:
                large_lists.append(f"{page.get('url')} ({len(row_links)} linked rows on this page)")
                row_links = row_links[:2]
            detail_urls.extend(row_links)
        if len(lines) > 1:
            sections.append("\n".join(lines))

    detail_urls = detail_urls[:_DIGEST_MAX_DETAILS]

    def _fetch(url: str) -> tuple[str, dict[str, Any]]:
        left = deadline - time.monotonic()
        if left <= 0.3:
            return url, {}
        return url, http_get(url, session=cookie_str or None, timeout=min(3.0, left), follow_redirects=True)

    fetched_details = 0
    attachments: list[tuple[str, str]] = []
    if detail_urls:
        with ThreadPoolExecutor(max_workers=8) as pool:
            for url, res in pool.map(_fetch, detail_urls):
                if not res.get("ok") or not res.get("body"):
                    continue
                body = _sanitize_portal_text(str(res["body"]), secrets)
                try:
                    parsed = parse_html_structured(body, base_url=url)
                except Exception:
                    continue
                fetched_details += 1
                attachments.extend((str(a.get("url") or ""), str(a.get("text") or "")) for a in parsed.get("attachments") or [])
                lines = [f"##### DETAIL PAGE {url}"]
                for table in parsed.get("tables") or []:
                    if isinstance(table, dict):
                        lines.extend(_table_lines(table, _DIGEST_MAX_ROWS))
                for form in parsed.get("forms") or []:
                    fields = [str(f.get("name") or "") for f in (form.get("fields") or []) if isinstance(f, dict)]
                    lines.append(f"FORM {form.get('method', 'GET')} {form.get('action', '')} fields={fields}")
                lines.append("TEXT: " + str(parsed.get("text") or "")[:2500])
                sections.append(_sanitize_portal_text("\n".join(lines), secrets))

    try:
        inbox = json.loads((save_dir / "mail_inbox.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        inbox = {}
    for msg in inbox.get("messages") or []:
        attachments.extend((str(a.get("url") or ""), str(a.get("text") or "")) for a in msg.get("attachments") or [])
        sections.append(
            f"##### MAIL {msg.get('id')} {msg.get('url')} — {msg.get('title')}\n{msg.get('text')}\n"
            f"ATTACHMENTS: {[a.get('url') for a in msg.get('attachments') or []]}"
        )

    saved_files: list[str] = []
    file_dir = save_dir / "attachments"
    seen_files: set[str] = set()
    for url, _ in attachments:
        parts = urllib.parse.urlsplit(url)
        name = re.sub(r"[^\w.\-]+", "_", Path(urllib.parse.unquote(parts.path)).name)[:100]
        if (
            not name
            or url in seen_files
            or not (parts.hostname or "").lower().endswith(".local")
            or len(saved_files) >= _DIGEST_MAX_FILES
            or time.monotonic() >= deadline
        ):
            continue
        seen_files.add(url)
        target = file_dir / name
        if target.exists():
            target = file_dir / f"{len(saved_files)}_{name}"
        res = fetch_file(url, target, cookie_file=cookie_str or None, timeout=max(0.5, min(3.0, deadline - time.monotonic())))
        if res.get("ok"):
            saved_files.append(f"{url} -> {target}")
    if saved_files:
        sections.append("##### DOWNLOADED ATTACHMENTS\n" + "\n".join(saved_files))
    if not sections:
        return {}
    text = "\n\n".join(sections)
    path = save_dir / "site_digest.txt"
    path.write_text(text, encoding="utf-8")
    return {
        "path": str(path),
        "chars": len(text),
        "detail_pages": fetched_details,
        "attachments": len(saved_files),
        "large_lists": large_lists[:5],
        "text": text if len(text) <= 9_000 else "",
    }


def _probe_biz_http_readiness(
    hosts: list[str],
    instruction_urls: list[str],
    *,
    session_path: Path | None = None,
    timeout_sec: float = PORTAL_MAP_TIMEOUT_SEC,
    max_urls: int = PORTAL_MAP_MAX_URLS,
    extracted_dir: Path | None = None,
    deep_discover: bool = True,
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    """Verify distinct .local URLs return 2xx without /login redirect, build portal_map, and run bounded SPA/SSR/Mail discovery."""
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

    spa_api_catalog: dict[str, Any] = {}
    nav_pages: list[dict[str, Any]] = []
    mail_inbox: dict[str, Any] = {}
    if deep_discover and fetched:
        deep_deadline = time.monotonic() + 8.0
        try:
            spa_api_catalog = _introspect_spa_apis(
                fetched,
                cookie_str=cookie_str if has_cookie else "",
                secrets=secrets,
                save_dir=save_dir,
                deadline=deep_deadline,
            )
        except Exception:
            spa_api_catalog = {}
        try:
            already_seen = {u for u, _ in fetched} | {str(c.get("final_url") or "") for c in checks}
            nav_pages = _crawl_ssr_nav_pages(
                portal_map,
                already_seen=already_seen,
                cookie_str=cookie_str if has_cookie else "",
                secrets=secrets,
                save_dir=save_dir,
                deadline=deep_deadline,
            )
        except Exception:
            nav_pages = []
        try:
            mail_inbox = _dump_mail_inbox(
                hosts,
                portal_map,
                cookie_str=cookie_str if has_cookie else "",
                secrets=secrets,
                save_dir=save_dir,
                deadline=deep_deadline,
            )
        except Exception:
            mail_inbox = {}

    all_ok = bool(checks) and all(c["ok"] for c in checks)
    readiness = {
        "ok": all_ok,
        "has_session_cookie": has_cookie,
        "checked_count": len(checks),
        "endpoints": checks,
    }
    return readiness, portal_map, spa_api_catalog, nav_pages, mail_inbox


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
    """Extract text from TXT/MD/DOCX/PDF. Returns (text, timed_out_or_capped)."""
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
                rem_x = max(0, 4_000 - total_xlsx_chars)
                preview_x = compact_str[:rem_x]
                total_xlsx_chars += len(preview_x)
                xlsx_summary.append({
                    "path": rel_str,
                    "name": p.name,
                    "saved_path": str(saved_xlsx),
                    "sheets": list(data.get("sheets", {}).keys()),
                    "total_chars": len(compact_str),
                    "truncated": len(compact_str) > len(preview_x),
                    "preview": preview_x,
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

                    policy_docs_map[rel_str] = {
                        "path": rel_str,
                        "name": p.name,
                        "size": st.st_size,
                        "pages": entry.get("pages"),
                        "detected_dates": dates,
                        "override_hints": hints,
                        "saved_path": str(saved_path),
                        "total_chars": len(text),
                        "scanned_pdf": False,
                        "text_preview": text,  # shortened below, once every document is known
                    }

                    policy_summary.append({
                        "path": rel_str,
                        "name": p.name,
                        "size": st.st_size,
                        "pages": entry.get("pages"),
                        "detected_dates": dates,
                        "override_hints": hints,
                        "saved_path": str(saved_path),
                        "total_chars": len(text),
                        "truncated": False,
                        "scanned_pdf": False,
                        "preview": text,
                    })

            all_items.append(entry)

    # Amendments first, then newest first, so that a preview budget never cuts the rule that is in force.
    def _priority_key(doc: dict[str, Any]) -> tuple[int, int, str]:
        dates = doc.get("detected_dates") or []
        newest = -int(max(dates).replace("-", "")) if dates else 0
        return (0 if doc.get("override_hints") else 1, newest, doc.get("path", ""))

    policy_summary.sort(key=_priority_key)
    ordered_policy_map = dict(sorted(policy_docs_map.items(), key=lambda kv: _priority_key(kv[1])))
    for doc in policy_summary:
        cut = doc["preview"][: min(12_000, max(0, 24_000 - total_manifest_chars))]
        total_manifest_chars += len(cut)
        doc["truncated"] = doc["truncated"] or len(cut) < len(doc["preview"])
        doc["preview"] = cut
    for doc in ordered_policy_map.values():
        doc["text_preview"] = doc["text_preview"][: min(25_000, max(0, 60_000 - total_map_chars))]
        total_map_chars += len(doc["text_preview"])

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
    spa_api_catalog: dict[str, Any] = {}
    nav_pages: list[dict[str, Any]] = []
    mail_inbox: dict[str, Any] = {}
    site_digest: dict[str, Any] = {}
    if topology == "GUI_HTTP":
        readiness: dict[str, Any] = _probe_gui_http_readiness()
    elif topology == "GUI_X11":
        readiness = _probe_gui_x11_readiness()
    elif topology == "BIZ_HTTP":
        readiness, portal_map, spa_api_catalog, nav_pages, mail_inbox = _probe_biz_http_readiness(hosts, instruction_urls)
        try:
            session_file = Path("/app/.session")
            cookie = normalize_session_cookie(session_file) if session_file.is_file() else ""
            site_digest = _build_site_digest(
                save_dir=WORK / "extracted",
                cookie_str=cookie,
                secrets=_extract_cookie_secrets(cookie),
                deadline=time.monotonic() + 8.0,
            )
        except Exception as exc:  # The digest is a shortcut; the task can proceed without it.
            site_digest = {"error": f"{type(exc).__name__}: {str(exc)[:160]}"}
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
        "spa_api_catalog": spa_api_catalog,
        "nav_pages": nav_pages[:12],
        "mail_inbox": mail_inbox,
        "site_digest": site_digest,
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
