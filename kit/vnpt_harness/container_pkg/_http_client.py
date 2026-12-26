"""Pure-stdlib HTTP & HTML client helpers for .local portals (shop, mail, erp, etc.)."""

from __future__ import annotations

import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from _utils import sha256_bytes

_DEFAULT_UA = "vnpt-harness/5.3"
_LOGIN_PATH_RE = re.compile(r"(?:^|/)(?:login|signin|sign-in|dang-nhap|auth)(?:$|[/?#.])", re.IGNORECASE)
_API_URL_RE = re.compile(r"""["'](/(?:api|v\d+|graphql|rest|ajax|data)/[A-Za-z0-9_./?&=%{}-]{1,120})["']""")
_FETCH_URL_RE = re.compile(r"""\b(?:fetch|axios\.(?:get|post|put|patch|delete))\s*\(\s*["']([^"']{1,160})["']""")
_ATTACH_EXT_RE = re.compile(r"\.(?:pdf|xlsx|xls|docx|doc|csv|xml|zip|gz|tar|png|jpg|jpeg)(?:$|[?#])", re.IGNORECASE)
_ATTACH_HINT_RE = re.compile(
    r"(?:download|attachment|export|tai-ve|dinh-kem|file=|/(?:files|attachments|uploads)/[^/?#]+)",
    re.IGNORECASE,
)

# HTTP 200 login-page / unauthenticated-body detection patterns (general VN + EN).
_STRIP_SCRIPT_STYLE_RE = re.compile(r"(?is)<(script|style)\b[^>]*>.*?</\1>")
_STRIP_COMMENT_RE = re.compile(r"(?s)<!--.*?-->")
_STRIP_TAGS_RE = re.compile(r"(?s)<[^>]+>")
_LOGIN_TITLE_RE = re.compile(
    r"(?is)<title\b[^>]*>\s*[^<]{0,80}"
    r"(?:login|log\s*in|sign\s*in|đăng\s*nhập|dang\s*nhap|chưa\s*đăng\s*nhập|unauthorized|authentication\s*required)"
    r"[^<]{0,40}</title>"
)
_LOGIN_FORM_RE = re.compile(
    r"(?is)<form\b[^>]{0,240}(?:login|signin|sign-in|dang-nhap|authenticate)"
)
_PASSWORD_INPUT_RE = re.compile(
    r"""(?is)<input\b[^>]{0,200}type\s*=\s*["']?password["']?"""
)
_LOGIN_PHRASE_RE = re.compile(
    r"(?i)(?:chưa\s+đăng\s+nhập|vui\s+lòng\s+đăng\s+nhập|phiên\s+đăng\s+nhập\s+(?:đã\s+)?hết\s+hạn|"
    r"hết\s+phiên\s+đăng\s+nhập|not\s+logged\s+in|please\s+log\s*in|please\s+sign\s*in|"
    r"session\s+expired|authentication\s+required)"
)
_LOGIN_META_REDIR_RE = re.compile(
    r"""(?is)<meta\b[^>]*http-equiv\s*=\s*["']?refresh["']?[^>]*url\s*=\s*[^"'>\s]*(?:login|signin|sign-in|dang-nhap)"""
)
_LOGIN_JS_REDIR_RE = re.compile(
    r"""(?i)(?:window\.)?location(?:\.href|\.replace)?\s*[=(]\s*["'][^"']*(?:login|signin|sign-in|dang-nhap)"""
)
_NUMERIC_OR_DATE_CELL_RE = re.compile(
    r"^(?:[-+]?\d[\d.,\s/%:-]*|\d{4}-\d{2}-\d{2}|\d{1,2}[/.]\d{1,2}[/.]\d{2,4})$"
)

# Magic-byte validators for common binary deliverable/attachment extensions.
_ZIP_MAGICS = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
_OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_BINARY_EXTS = frozenset({
    ".pdf", ".xlsx", ".docx", ".zip", ".png", ".jpg", ".jpeg", ".gz", ".gif", ".webp", ".xls", ".doc",
})


def normalize_session_cookie(raw_cookie_or_path: str | Path | None) -> str:
    """Normalize a session cookie string or file path into a safe Cookie header value.

    Prevents the duplicate-prefix bug (`Cookie: session=session=...`) and parses
    Netscape cookie-jar lines if present. Never logs or prints the token value.
    """
    if raw_cookie_or_path is None:
        return ""

    raw = ""
    if isinstance(raw_cookie_or_path, Path):
        if raw_cookie_or_path.is_file():
            raw = raw_cookie_or_path.read_text(encoding="utf-8", errors="ignore")
    else:
        s = str(raw_cookie_or_path).strip()
        if not s:
            return ""
        # Treat as path if it looks like an existing file.
        if "\n" not in s and len(s) < 512 and (s.startswith("/") or s.startswith(".")):
            try:
                p = Path(s)
                if p.is_file():
                    raw = p.read_text(encoding="utf-8", errors="ignore")
                else:
                    return ""
            except OSError:
                raw = s
        else:
            raw = s

    raw = raw.strip()
    if not raw:
        return ""

    # Strip leading "Cookie:" header prefix if copied verbatim.
    if raw.lower().startswith("cookie:"):
        raw = raw.split(":", 1)[1].strip()

    # Netscape cookie-jar format (tab-separated, 7 fields).
    if "\n" in raw or "\t" in raw:
        jar_pairs: list[str] = []
        for line in raw.splitlines():
            ln = line.strip()
            if not ln or ln.startswith("#"):
                continue
            parts = ln.split("\t")
            if len(parts) >= 7:
                name, val = parts[5].strip(), parts[6].strip()
                if name and val:
                    jar_pairs.append(f"{name}={val}")
        if jar_pairs:
            raw = "; ".join(jar_pairs)
        else:
            raw = " ".join(raw.splitlines()).strip()

    # Split semicolon-delimited cookie pairs and deduplicate repeated `session=session=...`.
    parts_out: list[str] = []
    for chunk in raw.split(";"):
        item = chunk.strip()
        if not item:
            continue
        if "=" in item:
            name, val = item.split("=", 1)
            name = name.strip()
            val = val.strip()
            # Collapse repeated `name=name=...` prefixes (e.g. session=session=xyz).
            while name and val.startswith(f"{name}="):
                val = val[len(name) + 1 :].strip()
            if name and val:
                parts_out.append(f"{name}={val}")
        else:
            # Bare token value -> wrap as session=<token>.
            parts_out.append(f"session={item}")

    return "; ".join(parts_out)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Disable automatic redirects so callers handle 302/303 explicitly."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirectHandler)


def _is_login_url(url: str) -> bool:
    parsed = urllib.parse.urlsplit(url)
    return bool(_LOGIN_PATH_RE.search(parsed.path or ""))


def _is_login_page_body(body_text: str, content_type: str = "", final_url: str = "") -> bool:
    """Detect HTTP 200 login-gate / unauthenticated HTML or text bodies without false positives."""
    if not body_text:
        return False
    ct = (content_type or "").lower()
    head = body_text[:8192]
    head_stripped = head.lstrip()

    # Never misclassify JSON/XML API responses as HTML login pages.
    if ("application/json" in ct or "application/pdf" in ct or ct.startswith("image/")) and not head_stripped.startswith("<"):
        return False
    if head_stripped.startswith(("{", "[")) and "html" not in ct:
        return False

    if _LOGIN_FORM_RE.search(head):
        return True
    if _LOGIN_TITLE_RE.search(head):
        return True
    if _LOGIN_META_REDIR_RE.search(head):
        return True
    if len(body_text) <= 4_000 and _LOGIN_JS_REDIR_RE.search(head):
        return True

    # Strip tags/scripts/styles to measure visible text length for phrase/password checks.
    no_ss = _STRIP_SCRIPT_STYLE_RE.sub(" ", head)
    visible = " ".join(_STRIP_TAGS_RE.sub(" ", no_ss).split())
    if len(visible) <= 1_200 and _LOGIN_PHRASE_RE.search(visible):
        return True
    if (
        len(visible) <= 2_500
        and "<form" in head.lower()
        and _PASSWORD_INPUT_RE.search(head)
        and (
            _is_login_url(final_url)
            or re.search(r"(?i)(?:login|sign\s*in|đăng\s*nhập|dang\s*nhap|username|tài\s*khoản)", visible)
        )
    ):
        return True
    return False


def _looks_like_html_bytes(raw: bytes, content_type: str = "") -> bool:
    """Return True if raw response bytes or Content-Type indicate an HTML document."""
    ct = (content_type or "").lower()
    if "text/html" in ct or "application/xhtml" in ct:
        return True
    head = raw[:2048].lstrip().lower()
    if head.startswith((b"<!doctype html", b"<html", b"<head", b"<body", b"<form", b"<title", b"<script", b"<style")):
        return True
    if b"<html" in head[:512] or b"<form" in head[:512] or b"<title>" in head[:512]:
        return True
    return False


def _check_magic_bytes(ext: str, raw: bytes) -> bool:
    """Validate raw file bytes against known magic-byte headers for binary extensions."""
    if not raw:
        return False
    e = ext.lower()
    if e == ".pdf":
        return b"%PDF-" in raw[:1024]
    if e in (".xlsx", ".docx", ".zip"):
        return raw.startswith(_ZIP_MAGICS)
    if e == ".png":
        return raw.startswith(b"\x89PNG\r\n\x1a\n")
    if e in (".jpg", ".jpeg"):
        return raw.startswith(b"\xff\xd8\xff")
    if e == ".gz":
        return raw.startswith(b"\x1f\x8b")
    if e == ".gif":
        return raw.startswith((b"GIF87a", b"GIF89a"))
    if e == ".webp":
        return len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"
    if e in (".xls", ".doc"):
        return raw.startswith(_OLE2_MAGIC) or raw.startswith(_ZIP_MAGICS)
    return True


def _build_headers(session: str | Path | None, extra: dict[str, str] | None = None) -> dict[str, str]:
    headers: dict[str, str] = {"User-Agent": _DEFAULT_UA}
    ck = normalize_session_cookie(session)
    if ck:
        headers["Cookie"] = ck
    if extra:
        for k, v in extra.items():
            if k.lower() == "cookie":
                norm = normalize_session_cookie(v)
                if norm:
                    headers["Cookie"] = norm
            else:
                headers[k] = v
    return headers


def _single_request(
    url: str,
    method: str = "GET",
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 20.0,
) -> tuple[int, dict[str, str], bytes]:
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with _NO_REDIRECT_OPENER.open(req, timeout=timeout) as resp:
            status = int(getattr(resp, "status", 200))
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            return status, hdrs, resp.read()
    except urllib.error.HTTPError as exc:
        hdrs = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
        try:
            body = exc.read()
        except Exception:
            body = b""
        return int(exc.code), hdrs, body


def http_get(
    url: str,
    session: str | Path | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 20.0,
    follow_redirects: bool = True,
    max_redirects: int = 5,
) -> dict[str, Any]:
    """Perform an HTTP GET with normalized session cookie, safe redirects, and HTTP 200 login detection."""
    cur_url = url
    req_headers = _build_headers(session, headers)
    chain: list[dict[str, Any]] = []
    try:
        for _ in range(max_redirects + 1):
            status, hdrs, raw = _single_request(cur_url, method="GET", headers=req_headers, timeout=timeout)
            if follow_redirects and status in (301, 302, 303, 307, 308) and hdrs.get("location"):
                loc = urllib.parse.urljoin(cur_url, hdrs["location"])
                chain.append({"from": cur_url, "status": status, "to": loc})
                cur_url = loc
                continue
            ct = hdrs.get("content-type", "")
            body_text = raw.decode("utf-8", errors="replace")
            url_login_redir = _is_login_url(cur_url) and bool(chain)
            body_login = (not _is_login_url(url)) and _is_login_page_body(body_text, content_type=ct, final_url=cur_url)
            login_redir = url_login_redir or body_login
            return {
                "ok": 200 <= status < 300 and not login_redir,
                "url": url,
                "final_url": cur_url,
                "status": status,
                "redirect_chain": chain,
                "is_login_redirect": login_redir,
                "is_login_page": body_login,
                "content_type": ct,
                "body": body_text,
            }
        return {
            "ok": False,
            "url": url,
            "final_url": cur_url,
            "status": 310,
            "redirect_chain": chain,
            "is_login_redirect": False,
            "is_login_page": False,
            "body": "",
            "error": "Too many redirects",
        }
    except Exception as exc:
        return {
            "ok": False,
            "url": url,
            "final_url": cur_url,
            "status": 0,
            "redirect_chain": chain,
            "is_login_redirect": False,
            "is_login_page": False,
            "body": "",
            "error": f"{type(exc).__name__}: {exc}",
        }


def fetch_file(
    url: str,
    out_path: str | Path,
    cookie_file: str | Path | None = "/app/.session",
    timeout: float = 25.0,
    max_redirects: int = 5,
) -> dict[str, Any]:
    """Download raw bytes with normalized cookie and validate Content-Type / magic bytes.

    Refuses to write HTML or login-gate pages when targeting binary or non-HTML extensions,
    returning `ok: False, error: "AUTH_OR_HTML_RESPONSE: ..."`.
    """
    out_p = Path(out_path)
    cur_url = url
    req_headers = _build_headers(cookie_file)
    chain: list[dict[str, Any]] = []

    try:
        for _ in range(max_redirects + 1):
            status, hdrs, raw = _single_request(cur_url, method="GET", headers=req_headers, timeout=timeout)
            if status in (301, 302, 303, 307, 308) and hdrs.get("location"):
                loc = urllib.parse.urljoin(cur_url, hdrs["location"])
                chain.append({"from": cur_url, "status": status, "to": loc})
                cur_url = loc
                continue

            ct = hdrs.get("content-type", "")
            digest = sha256_bytes(raw) if raw else ""

            # Determine target extension from out_path first, falling back to URL path.
            ext = out_p.suffix.lower()
            if not ext:
                ext = Path(urllib.parse.urlsplit(cur_url).path).suffix.lower()

            if _is_login_url(cur_url) and bool(chain) and not _is_login_url(url):
                return {
                    "ok": False,
                    "url": url,
                    "final_url": cur_url,
                    "path": str(out_p),
                    "bytes": len(raw),
                    "content_type": ct,
                    "sha256": digest,
                    "status": status,
                    "error": f"AUTH_OR_HTML_RESPONSE: redirected to login URL ({cur_url})",
                }

            if not (200 <= status < 300):
                return {
                    "ok": False,
                    "url": url,
                    "final_url": cur_url,
                    "path": str(out_p),
                    "bytes": len(raw),
                    "content_type": ct,
                    "sha256": digest,
                    "status": status,
                    "error": f"HTTP_{status}: failed to download {url}",
                }

            sample_txt = raw[:8192].decode("utf-8", errors="replace")
            is_login_body = (not _is_login_url(url)) and _is_login_page_body(sample_txt, content_type=ct, final_url=cur_url)
            is_html = _looks_like_html_bytes(raw, ct)

            if ext in _BINARY_EXTS:
                if not raw:
                    return {
                        "ok": False,
                        "url": url,
                        "final_url": cur_url,
                        "path": str(out_p),
                        "bytes": 0,
                        "content_type": ct,
                        "sha256": "",
                        "status": status,
                        "error": f"EMPTY_RESPONSE: got 0 bytes for {ext}",
                    }
                if not _check_magic_bytes(ext, raw):
                    if is_login_body or is_html:
                        snippet = " ".join(sample_txt[:200].split())
                        return {
                            "ok": False,
                            "url": url,
                            "final_url": cur_url,
                            "path": str(out_p),
                            "bytes": len(raw),
                            "content_type": ct,
                            "sha256": digest,
                            "status": status,
                            "error": f"AUTH_OR_HTML_RESPONSE: got {ct or 'text/html'} instead of {ext} (preview={snippet!r})",
                        }
                    return {
                        "ok": False,
                        "url": url,
                        "final_url": cur_url,
                        "path": str(out_p),
                        "bytes": len(raw),
                        "content_type": ct,
                        "sha256": digest,
                        "status": status,
                        "error": f"MAGIC_MISMATCH: expected {ext} magic bytes, got content_type={ct!r} head={raw[:16].hex()}",
                    }
            elif ext not in (".html", ".htm"):
                if is_login_body or (ext in (".csv", ".json", ".xml") and "text/html" in ct.lower() and is_html):
                    snippet = " ".join(sample_txt[:200].split())
                    return {
                        "ok": False,
                        "url": url,
                        "final_url": cur_url,
                        "path": str(out_p),
                        "bytes": len(raw),
                        "content_type": ct,
                        "sha256": digest,
                        "status": status,
                        "error": f"AUTH_OR_HTML_RESPONSE: got {ct or 'text/html'} login/HTML page instead of {ext or 'file'} (preview={snippet!r})",
                    }

            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_bytes(raw)
            return {
                "ok": True,
                "url": url,
                "final_url": cur_url,
                "path": str(out_p),
                "bytes": len(raw),
                "content_type": ct,
                "sha256": digest,
                "status": status,
            }

        return {
            "ok": False,
            "url": url,
            "final_url": cur_url,
            "path": str(out_p),
            "bytes": 0,
            "content_type": "",
            "sha256": "",
            "status": 310,
            "error": "Too many redirects",
        }
    except Exception as exc:
        return {
            "ok": False,
            "url": url,
            "final_url": cur_url,
            "path": str(out_p),
            "bytes": 0,
            "content_type": "",
            "sha256": "",
            "status": 0,
            "error": f"{type(exc).__name__}: {exc}",
        }


def http_post(
    url: str,
    data: dict[str, Any] | str | bytes | None = None,
    json_body: Any = None,
    session: str | Path | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 20.0,
    follow_prg: bool = True,
) -> dict[str, Any]:
    """Perform an HTTP POST distinguishing POST-redirect-GET (302/303) success from failure.

    When the server responds with 303/302 after POST, it NEVER re-POSTs (preventing
    duplicate email sends or double mutations); if follow_prg=True it follows with GET.
    """
    req_headers = _build_headers(session, headers)
    payload: bytes | None = None
    if json_body is not None:
        payload = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json; charset=utf-8")
    elif isinstance(data, dict):
        payload = urllib.parse.urlencode(data, doseq=True).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/x-www-form-urlencoded; charset=utf-8")
    elif isinstance(data, str):
        payload = data.encode("utf-8")
    elif isinstance(data, bytes):
        payload = data

    try:
        status, hdrs, raw = _single_request(url, method="POST", data=payload, headers=req_headers, timeout=timeout)
        ct = hdrs.get("content-type", "")
        body_text = raw.decode("utf-8", errors="replace")
        location = hdrs.get("location", "")
        if status in (302, 303) and location:
            target = urllib.parse.urljoin(url, location)
            login_redir = _is_login_url(target)
            res: dict[str, Any] = {
                "ok": not login_redir,
                "url": url,
                "final_url": target,
                "status": status,
                "redirect_status": status,
                "prg_success": not login_redir,
                "is_login_redirect": login_redir,
                "location": target,
                "redirect_chain": [{"from": url, "status": status, "to": target}],
                "body": body_text,
            }
            if follow_prg and not login_redir:
                follow = http_get(target, session=session, timeout=timeout, follow_redirects=True)
                res["final_url"] = follow.get("final_url", target)
                res["prg_get_status"] = follow.get("status", 0)
                res["redirect_chain"].extend(follow.get("redirect_chain", []))
                if follow.get("body"):
                    res["body"] = follow["body"]
                if follow.get("is_login_redirect"):
                    res["is_login_redirect"] = True
                    res["prg_success"] = False
                    res["ok"] = False
            return res

        body_login = (not _is_login_url(url)) and _is_login_page_body(body_text, content_type=ct, final_url=url)
        return {
            "ok": 200 <= status < 300 and not body_login,
            "url": url,
            "final_url": url,
            "status": status,
            "redirect_status": None,
            "prg_success": False,
            "is_login_redirect": body_login,
            "location": urllib.parse.urljoin(url, location) if location else "",
            "redirect_chain": [],
            "content_type": ct,
            "body": body_text,
        }
    except Exception as exc:
        return {
            "ok": False,
            "url": url,
            "final_url": url,
            "status": 0,
            "redirect_status": None,
            "prg_success": False,
            "is_login_redirect": False,
            "location": "",
            "redirect_chain": [],
            "body": "",
            "error": f"{type(exc).__name__}: {exc}",
        }


def _dedupe_headers(raw_headers: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    out: list[str] = []
    for idx, h in enumerate(raw_headers):
        base = h.strip() or f"col_{idx}"
        cnt = seen.get(base, 0) + 1
        seen[base] = cnt
        out.append(base if cnt == 1 else f"{base}_{cnt}")
    return out


def _looks_like_header_row(row0: list[str], all_rows: list[list[str]], meta0: dict[str, Any]) -> bool:
    if not row0 or not any(c.strip() for c in row0):
        return False
    # Explicit semantic HTML header markers (<thead> or all-<th> row).
    if meta0.get("in_thead") or (meta0.get("th_count", 0) > 0 and meta0.get("td_count", 0) == 0):
        return True
    # Fallback heuristic for plain <td> tables with >= 3 columns and distinct short non-numeric labels.
    if len(all_rows) >= 2 and len(row0) >= 3:
        if all(c.strip() and len(c.strip()) <= 60 and not _NUMERIC_OR_DATE_CELL_RE.match(c.strip()) for c in row0):
            if len({c.strip().lower() for c in row0}) == len(row0):
                if any(len(r) == len(row0) for r in all_rows[1:5]):
                    return True
    return False


def _cell_is_truncated(cell: str) -> bool:
    s = (cell or "").rstrip()
    return s.endswith("…") or s.endswith("...")


def _finalize_table(
    raw_rows: list[list[str]],
    row_metas: list[dict[str, Any]],
    row_links: list[list[str]] | None = None,
) -> dict[str, Any]:
    links_aligned = list(row_links) if row_links is not None else [[] for _ in raw_rows]
    if len(links_aligned) < len(raw_rows):
        links_aligned.extend([] for _ in range(len(raw_rows) - len(links_aligned)))
    if not raw_rows:
        return {
            "headers": [],
            "rows": [],
            "rows_dict": [],
            "row_links": [],
            "has_truncated_cells": False,
            "row_count": 0,
        }
    has_truncated = any(_cell_is_truncated(c) for r in raw_rows for c in r)
    has_header = _looks_like_header_row(raw_rows[0], raw_rows, row_metas[0] if row_metas else {})
    if not has_header:
        return {
            "headers": [],
            "rows": raw_rows,
            "rows_dict": [],
            "row_links": links_aligned,
            "has_truncated_cells": has_truncated,
            "row_count": len(raw_rows),
        }
    headers = _dedupe_headers(raw_rows[0])
    data_rows = raw_rows[1:]
    rows_dict: list[dict[str, str]] = []
    for r in data_rows:
        rec = {headers[i]: (r[i] if i < len(r) else "") for i in range(len(headers))}
        for extra_i in range(len(headers), len(r)):
            rec[f"col_{extra_i}"] = r[extra_i]
        rows_dict.append(rec)
    return {
        "headers": headers,
        "rows": raw_rows,
        "rows_dict": rows_dict,
        "row_links": links_aligned,
        "has_truncated_cells": has_truncated,
        "row_count": len(rows_dict),
    }


class _StructuredHTML(HTMLParser):
    def __init__(self, base_url: str = "") -> None:
        super().__init__()
        self.base_url = base_url
        self._skip_depth = 0
        self.in_title = False
        self.title_parts: list[str] = []
        self.text_parts: list[str] = []
        self.links: list[dict[str, Any]] = []
        self._cur_href: str | None = None
        self._cur_link_download = False
        self._cur_link_text: list[str] = []
        self.tables: list[dict[str, Any]] = []
        self._table_stack: list[dict[str, Any]] = []
        self.forms: list[dict[str, Any]] = []
        self._cur_form: dict[str, Any] | None = None
        self._cur_select: dict[str, Any] | None = None
        self._in_option = False
        self._opt_val = ""
        self._opt_text: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        ad = {k.lower(): (v if v is not None else "") for k, v in attrs}
        attr_keys = {k.lower() for k, _ in attrs}
        t = tag.lower()
        if t in ("script", "style", "template"):
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if t == "title":
            self.in_title = True
        elif t in ("p", "div", "br", "h1", "h2", "h3", "h4", "h5", "h6", "li", "tr", "pre", "section", "article"):
            self.text_parts.append("\n")
            if t == "br" and self._table_stack and self._table_stack[-1]["in_cell"]:
                self._table_stack[-1]["cur_cell"].append(" ")
        if t == "a" and ad.get("href"):
            self._cur_href = ad["href"]
            self._cur_link_download = "download" in attr_keys
            self._cur_link_text = []
            if self._table_stack and self._table_stack[-1]["in_row"]:
                raw_h = ad["href"].strip()
                if raw_h and not raw_h.startswith(("javascript:", "mailto:", "tel:", "#")):
                    res_h = urllib.parse.urljoin(self.base_url, raw_h) if self.base_url else raw_h
                    cur_rlinks = self._table_stack[-1]["cur_row_links"]
                    if res_h not in cur_rlinks:
                        cur_rlinks.append(res_h)
        if t == "table":
            self._table_stack.append({
                "rows": [],
                "metas": [],
                "row_links": [],
                "in_thead": False,
                "in_row": False,
                "cur_row": [],
                "cur_row_links": [],
                "th_count": 0,
                "td_count": 0,
                "in_cell": False,
                "cur_cell": [],
            })
        elif self._table_stack:
            tb = self._table_stack[-1]
            if t == "thead":
                tb["in_thead"] = True
            elif t == "tr":
                tb["in_row"] = True
                tb["cur_row"] = []
                tb["cur_row_links"] = []
                tb["th_count"] = 0
                tb["td_count"] = 0
            elif t in ("td", "th"):
                tb["in_cell"] = True
                tb["cur_cell"] = []
                if t == "th":
                    tb["th_count"] += 1
                else:
                    tb["td_count"] += 1
                self.text_parts.append(" | ")
        if t == "form":
            self._cur_form = {
                "action": ad.get("action", ""),
                "method": ad.get("method", "GET").upper(),
                "fields": [],
            }
        elif t in ("input", "textarea") and self._cur_form is not None:
            self._cur_form["fields"].append({
                "name": ad.get("name", ""),
                "type": ad.get("type", t),
                "value": ad.get("value", ""),
            })
        elif t == "select" and self._cur_form is not None:
            self._cur_select = {"name": ad.get("name", ""), "type": "select", "value": "", "options": []}
        elif t == "option" and self._cur_select is not None:
            self._in_option = True
            self._opt_val = ad.get("value", "")
            self._opt_text = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style", "template"):
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return
        if t == "title":
            self.in_title = False
        if t == "a" and self._cur_href is not None:
            lbl = " ".join("".join(self._cur_link_text).split())
            self.links.append({
                "text": lbl,
                "href": self._cur_href,
                "_download": self._cur_link_download,
            })
            self._cur_href = None
            self._cur_link_download = False
        if self._table_stack:
            tb = self._table_stack[-1]
            if t in ("td", "th") and tb["in_cell"]:
                tb["cur_row"].append(" ".join("".join(tb["cur_cell"]).split()))
                tb["in_cell"] = False
            elif t == "tr" and tb["in_row"]:
                if tb["cur_row"]:
                    tb["rows"].append(tb["cur_row"])
                    tb["row_links"].append(list(tb["cur_row_links"]))
                    tb["metas"].append({
                        "in_thead": tb["in_thead"],
                        "th_count": tb["th_count"],
                        "td_count": tb["td_count"],
                    })
                tb["cur_row"] = []
                tb["cur_row_links"] = []
                tb["in_row"] = False
            elif t == "thead":
                tb["in_thead"] = False
            elif t == "table":
                finished = self._table_stack.pop()
                if finished["rows"]:
                    self.tables.append(
                        _finalize_table(finished["rows"], finished["metas"], finished["row_links"])
                    )
        if t == "option" and self._in_option and self._cur_select is not None:
            lbl = " ".join("".join(self._opt_text).split())
            self._cur_select["options"].append(self._opt_val or lbl)
            self._in_option = False
        elif t == "select" and self._cur_select is not None and self._cur_form is not None:
            self._cur_form["fields"].append(self._cur_select)
            self._cur_select = None
        elif t == "form" and self._cur_form is not None:
            self.forms.append(self._cur_form)
            self._cur_form = None

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self.in_title:
            self.title_parts.append(data)
        self.text_parts.append(data)
        if self._cur_href is not None:
            self._cur_link_text.append(data)
        if self._table_stack and self._table_stack[-1]["in_cell"]:
            self._table_stack[-1]["cur_cell"].append(data)
        if self._in_option:
            self._opt_text.append(data)


def parse_html_structured(html: str, base_url: str = "") -> dict[str, Any]:
    """Strip <style>/<script> boilerplate and parse HTML into structured tables, links, forms, attachments, and text."""
    cleaned_html = _STRIP_COMMENT_RE.sub("", _STRIP_SCRIPT_STYLE_RE.sub("", html or ""))
    parser = _StructuredHTML(base_url=base_url)
    parser.feed(cleaned_html)
    parser.close()

    links: list[dict[str, str]] = []
    attachments: list[dict[str, str]] = []
    seen_att: set[str] = set()

    for raw_ln in parser.links:
        raw_href = str(raw_ln.get("href") or "").strip()
        txt = str(raw_ln.get("text") or "")
        is_dl = bool(raw_ln.get("_download"))
        resolved = urllib.parse.urljoin(base_url, raw_href) if base_url else raw_href
        links.append({"text": txt, "href": resolved})

        if not resolved or resolved.startswith(("javascript:", "mailto:", "tel:", "#")):
            continue
        sp = urllib.parse.urlsplit(resolved)
        if is_dl or _ATTACH_EXT_RE.search(sp.path or "") or _ATTACH_HINT_RE.search(resolved):
            if resolved not in seen_att:
                seen_att.add(resolved)
                attachments.append({"text": txt, "url": resolved})

    text_lines = [" ".join(ln.split()) for ln in "".join(parser.text_parts).splitlines()]
    return {
        "title": " ".join("".join(parser.title_parts).split()),
        "tables": parser.tables,
        "links": links,
        "forms": parser.forms,
        "attachments": attachments,
        "text": "\n".join(ln for ln in text_lines if ln),
    }


def discover_portal_links(html: str, base_url: str) -> dict[str, Any]:
    """Auto-discover navigation links, forms, JSON API endpoints, and attachments."""
    parsed = parse_html_structured(html, base_url=base_url)
    base_netloc = urllib.parse.urlsplit(base_url).netloc.lower() if base_url else ""

    nav_links: list[dict[str, str]] = []
    seen_nav: set[str] = set()
    attachments: list[dict[str, str]] = []
    seen_att: set[str] = set()

    for att in parsed.get("attachments") or []:
        href = str(att.get("url") or "").strip()
        if not href:
            continue
        sp = urllib.parse.urlsplit(href)
        if sp.scheme in ("http", "https") and href not in seen_att:
            seen_att.add(href)
            attachments.append({"text": str(att.get("text") or ""), "url": href})

    for ln in parsed["links"]:
        href = ln["href"].strip()
        if not href or href.startswith(("javascript:", "mailto:", "tel:", "#")):
            continue
        sp = urllib.parse.urlsplit(href)
        if sp.scheme not in ("http", "https"):
            continue
        if href in seen_att or _ATTACH_EXT_RE.search(sp.path) or _ATTACH_HINT_RE.search(href):
            if href not in seen_att:
                seen_att.add(href)
                attachments.append({"text": ln["text"], "url": href})
            continue
        if base_netloc and sp.netloc.lower() != base_netloc:
            continue
        if href not in seen_nav:
            seen_nav.add(href)
            nav_links.append({"text": ln["text"], "url": href})

    forms: list[dict[str, Any]] = []
    for form in parsed["forms"]:
        action = form.get("action", "")
        resolved = urllib.parse.urljoin(base_url, action) if base_url else action
        forms.append({
            "action": resolved,
            "method": form.get("method", "GET"),
            "fields": form.get("fields", []),
        })

    api_candidates: set[str] = set()
    for m in _API_URL_RE.finditer(html):
        ep = m.group(1)
        api_candidates.add(urllib.parse.urljoin(base_url, ep) if base_url else ep)
    for m in _FETCH_URL_RE.finditer(html):
        ep = m.group(1).strip()
        if ep and not ep.startswith(("data:", "blob:")):
            api_candidates.add(urllib.parse.urljoin(base_url, ep) if base_url else ep)

    return {
        "base_url": base_url,
        "title": parsed["title"],
        "nav_links": nav_links,
        "forms": forms,
        "api_endpoints": sorted(api_candidates),
        "attachments": attachments,
    }


def fetch_pages_concurrent(
    urls: list[str],
    session_path: str | Path = "/app/.session",
    max_workers: int = 8,
    timeout: float = 20.0,
    parse_html: bool = False,
) -> list[dict[str, Any]]:
    """Fetch multiple URLs concurrently using ThreadPoolExecutor with normalized cookie."""
    if not urls:
        return []
    cookie = normalize_session_cookie(session_path)
    workers = max(1, min(int(max_workers), len(urls), 16))

    def _worker(u: str) -> dict[str, Any]:
        res = http_get(u, session=cookie, timeout=timeout, follow_redirects=True)
        if parse_html and res.get("body"):
            res["parsed"] = parse_html_structured(res["body"], base_url=res.get("final_url", u))
        return res

    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(_worker, urls))


__all__ = [
    "discover_portal_links",
    "fetch_file",
    "fetch_pages_concurrent",
    "http_get",
    "http_post",
    "normalize_session_cookie",
    "parse_html_structured",
]
