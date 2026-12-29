#!/usr/bin/env python3
"""Transactional, idempotent Stage 3 Commit Executor (pure stdlib).

Prevents duplicate HTTP POSTs / duplicate emails structurally via a persistent
`/tmp/work/commit_ledger.json` keyed by canonical `idempotency_key`s.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from _http_client import normalize_session_cookie
from _utils import sha256_file as _sha256_file
from audit import check_inputs_intact

LEDGER_PATH = Path("/tmp/work/commit_ledger.json")
STAGED_DIR = Path("/tmp/work/staged_output")
OUTPUT_DIR = Path("/app/output")
SESSION_FILE = Path("/app/.session")


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Do NOT auto-follow 301/302/303/307/308 on mutating requests (prevents duplicate POSTs)."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


class _FormParser(HTMLParser):
    """Collect every form with its action, method, hidden values and whether a person still has to fill something in."""

    def __init__(self) -> None:
        super().__init__()
        self.forms: list[dict[str, Any]] = []
        self._open = False

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "form":
            self.forms.append({"action": a.get("action", ""), "method": a.get("method", "get").lower(), "hidden": {}, "open_fields": 0})
            self._open = True
        elif self._open and tag == "input" and a.get("type", "text").lower() == "hidden":
            if a.get("name"):
                self.forms[-1]["hidden"][a["name"]] = a.get("value", "")
        elif self._open and (tag in ("select", "textarea") or (tag == "input" and a.get("type", "text").lower() not in ("submit", "button", "reset", "image"))):
            self.forms[-1]["open_fields"] += 1

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self._open = False


def _same_text(a: Any, b: Any) -> bool:
    return " ".join(str(a if a is not None else "").split()) == " ".join(str(b if b is not None else "").split())


def confirmation_form(body: str, url: str, sent: Any) -> dict[str, str] | None:
    """The hidden fields of an 'are you sure?' page, or None.

    Such a page answers a form POST with HTTP 200 and changes nothing. It is recognised by structure, not wording: its form
    posts back to the same address, repeats every value that was sent, adds at least one more and leaves nothing to fill in.
    """
    if not isinstance(sent, dict) or not sent:
        return None
    parser = _FormParser()
    try:
        parser.feed(body)
    except Exception:
        return None
    for form in parser.forms:
        target = urllib.parse.urljoin(url, form["action"] or url)
        hidden = form["hidden"]
        if (
            form["method"] == "post"
            and not form["open_fields"]
            and urllib.parse.urlsplit(target)[:3] == urllib.parse.urlsplit(url)[:3]
            and all(k in hidden and _same_text(hidden[k], v) for k, v in sent.items())
            and set(hidden) - set(sent)
        ):
            return dict(hidden)
    return None


def visible_text(body: str, limit: int = 400) -> str:
    """What a person would read on the page, so that the start of the reply is not just its style sheet."""
    text = re.sub(r"(?is)<(style|script)\b.*?</\1>", " ", body)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).split())[:limit]


def _load_ledger() -> dict[str, Any]:
    if LEDGER_PATH.is_file():
        try:
            data = json.loads(LEDGER_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("committed"), dict):
                return data
        except Exception:
            pass
    return {"committed": {}, "promoted_outputs": {}}


def _save_ledger(ledger: dict[str, Any]) -> None:
    LEDGER_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = LEDGER_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(ledger, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(LEDGER_PATH)


def _read_cookie_header() -> str:
    if not SESSION_FILE.is_file():
        return ""
    try:
        raw = SESSION_FILE.read_text(encoding="utf-8", errors="ignore").strip()
        return normalize_session_cookie(raw)
    except OSError:
        return ""


def canonical_mutation_key(mut: dict[str, Any]) -> str:
    """Compute a deterministic idempotency key for any structured HTTP/mail mutation."""
    explicit = str(mut.get("idempotency_key") or "").strip()
    if explicit:
        return explicit
    method = str(mut.get("method") or "POST").strip().upper()
    url = str(mut.get("url") or mut.get("endpoint") or mut.get("path") or "").strip()
    to = str(mut.get("to") or mut.get("recipient") or "").strip().lower()
    in_reply_to = str(mut.get("in_reply_to") or "").strip()
    if to and in_reply_to:
        return f"mail:{to}:reply:{in_reply_to}"
    payload = mut.get("json") if "json" in mut else (mut.get("form") if "form" in mut else mut.get("data", mut.get("body", "")))
    payload_str = json.dumps(payload, ensure_ascii=False, sort_keys=True) if isinstance(payload, (dict, list)) else str(payload or "")
    digest = hashlib.sha256(f"{method}|{url}|{to}|{payload_str}".encode("utf-8", errors="replace")).hexdigest()[:16]
    if to:
        return f"mail:{to}:{digest}"
    return f"http:{method}:{url}:{digest}"


def _send_http_mutation(mut: dict[str, Any], cookie_header: str) -> dict[str, Any]:
    """Send one approved change and, if the site only asks to confirm exactly that change, confirm it once."""
    res = _send_once(mut, cookie_header)
    sent = mut.get("form") if isinstance(mut.get("form"), dict) else mut.get("data")
    url = str(mut.get("url") or mut.get("endpoint") or "").strip()
    page = str(res.pop("_body", ""))
    fields = confirmation_form(page, url, sent) if res.get("status") == 200 else None
    if fields is None:
        return res
    second = _send_once({**{k: v for k, v in mut.items() if k not in ("data", "json", "body")}, "form": fields}, cookie_header)
    page = str(second.pop("_body", ""))
    if second.get("status") == 200 and confirmation_form(page, url, sent) is not None:
        return {**second, "ok": False, "error": f"The site asks to confirm again and saved nothing: {visible_text(page, 300)}"}
    return {**second, "confirmed": "the site asked to confirm this change and the harness confirmed it"}


def _send_once(mut: dict[str, Any], cookie_header: str) -> dict[str, Any]:
    """Execute one HTTP mutation without auto-following redirects; treats 2xx and 302/303 as committed."""
    method = str(mut.get("method") or "POST").strip().upper()
    url = str(mut.get("url") or mut.get("endpoint") or "").strip()
    if not url.startswith(("http://", "https://")):
        return {"ok": False, "status": 0, "error": f"Invalid or non-HTTP mutation url: {url!r}"}

    headers: dict[str, str] = {}
    if isinstance(mut.get("headers"), dict):
        for k, v in mut["headers"].items():
            headers[str(k)] = str(v)
    if cookie_header and not any(k.lower() == "cookie" for k in headers):
        headers["Cookie"] = cookie_header

    data_bytes: bytes | None = None
    if "json" in mut and mut["json"] is not None:
        data_bytes = json.dumps(mut["json"], ensure_ascii=False).encode("utf-8")
        headers.setdefault("Content-Type", "application/json; charset=utf-8")
    elif "form" in mut and isinstance(mut["form"], dict):
        data_bytes = urllib.parse.urlencode(mut["form"], doseq=True).encode("utf-8")
        headers.setdefault("Content-Type", "application/x-www-form-urlencoded; charset=utf-8")
    elif "data" in mut and mut["data"] is not None:
        raw_d = mut["data"]
        if isinstance(raw_d, dict):
            data_bytes = urllib.parse.urlencode(raw_d, doseq=True).encode("utf-8")
            headers.setdefault("Content-Type", "application/x-www-form-urlencoded; charset=utf-8")
        else:
            data_bytes = str(raw_d).encode("utf-8")
            headers.setdefault("Content-Type", "text/plain; charset=utf-8")
    elif "body" in mut and mut["body"] is not None:
        data_bytes = str(mut["body"]).encode("utf-8")
        headers.setdefault("Content-Type", "text/plain; charset=utf-8")
    elif method in ("POST", "PUT", "PATCH"):
        data_bytes = b""

    req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method)
    opener = urllib.request.build_opener(_NoRedirectHandler())
    try:
        with opener.open(req, timeout=25) as resp:
            status = int(getattr(resp, "status", 200))
            body = resp.read(500_000).decode("utf-8", errors="replace")
            return {
                "ok": 200 <= status < 400,
                "status": status,
                "location": str(resp.headers.get("Location") or ""),
                "body_preview": visible_text(body),
                "_body": body,
            }
    except urllib.error.HTTPError as exc:
        status = int(getattr(exc, "code", 0) or 0)
        body = ""
        try:
            body = exc.read(1024).decode("utf-8", errors="replace")
        except Exception:
            pass
        # HTTP 301/302/303 after POST in form-based web apps means the mutation succeeded!
        if status in (301, 302, 303):
            loc = str(exc.headers.get("Location") or "") if getattr(exc, "headers", None) else ""
            return {"ok": True, "status": status, "location": loc, "body_preview": visible_text(body)}
        return {"ok": False, "status": status, "error": f"HTTP {status}: {body[:300]}"}
    except Exception as exc:
        return {"ok": False, "status": 0, "error": f"{type(exc).__name__}: {exc}"}


def _normalize_output_rel(raw_path: str) -> str:
    s = str(raw_path or "").strip().replace("\\", "/")
    for pref in ("/app/output/", "/tmp/work/staged_output/"):
        if s.startswith(pref):
            s = s[len(pref) :]
            break
    return s.lstrip("/")


def _promote_approved_outputs(outputs: list[Any], ledger: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    promoted: list[dict[str, Any]] = []
    errors: list[str] = []
    if not outputs:
        return promoted, errors
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    wanted_rels: list[str] = []
    for item in outputs:
        raw_p = item.get("path", "") if isinstance(item, dict) else str(item)
        rel = _normalize_output_rel(raw_p)
        if rel and rel not in wanted_rels:
            wanted_rels.append(rel)

    for rel in wanted_rels:
        src = STAGED_DIR / rel
        if not src.is_file():
            # Fallback: check if placed by basename directly under STAGED_DIR
            alt = STAGED_DIR / Path(rel).name
            if alt.is_file() and "/" not in rel:
                src = alt
            else:
                # If already present in /app/output/ (e.g. written directly), record it rather than failing.
                existing = OUTPUT_DIR / rel
                if existing.is_file() and existing.stat().st_size > 0:
                    promoted.append({
                        "rel": rel,
                        "dst": str(existing),
                        "size": existing.stat().st_size,
                        "sha256": _sha256_file(existing),
                        "note": "already_in_output",
                    })
                    continue
                errors.append(f"MISSING_STAGED_OUTPUT: {src} (for /app/output/{rel})")
                continue
        dst = OUTPUT_DIR / rel
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            info = {
                "rel": rel,
                "dst": str(dst),
                "size": dst.stat().st_size,
                "sha256": _sha256_file(dst),
            }
            promoted.append(info)
            ledger.setdefault("promoted_outputs", {})[rel] = info
        except Exception as exc:
            errors.append(f"PROMOTE_ERROR({rel}): {exc}")
    _save_ledger(ledger)
    return promoted, errors


def execute_plan(plan: dict[str, Any]) -> dict[str, Any]:
    intact_ok, intact_issues = check_inputs_intact(fast=True)
    if intact_ok is not True:
        return {
            "ok": False,
            "error": f"ABORTED: E3 input integrity check failed: {intact_issues[:5]}",
            "promoted": [],
            "mutations": [],
        }

    ledger = _load_ledger()
    promoted, promo_errors = _promote_approved_outputs(list(plan.get("outputs") or []), ledger)

    cookie_header = _read_cookie_header()
    mut_results: list[dict[str, Any]] = []
    mut_errors: list[str] = []

    for idx, mut in enumerate(list(plan.get("external_mutations") or [])):
        if not isinstance(mut, dict):
            continue
        # Only execute entries that look like actual executable HTTP mutations (have url/endpoint).
        url = str(mut.get("url") or mut.get("endpoint") or "").strip()
        if not url.startswith(("http://", "https://")):
            continue
        key = canonical_mutation_key(mut)
        if key in ledger["committed"]:
            mut_results.append({
                "index": idx,
                "idempotency_key": key,
                "ok": True,
                "skipped": True,
                "reason": "already_committed_in_ledger",
            })
            continue
        res = _send_http_mutation(mut, cookie_header)
        entry = {
            "index": idx,
            "idempotency_key": key,
            "url": url,
            "method": str(mut.get("method") or "POST").upper(),
            **res,
        }
        mut_results.append(entry)
        if res.get("ok"):
            ledger["committed"][key] = entry
            _save_ledger(ledger)
        else:
            mut_errors.append(f"MUTATION_FAILED[{idx}] {key}: {res.get('error')}")

    script_result: dict[str, Any] | None = None
    commit_script = str(plan.get("commit_script") or "").strip()
    if commit_script:
        sp = Path(commit_script)
        if not sp.is_file():
            mut_errors.append(f"MISSING_COMMIT_SCRIPT: {commit_script}")
        else:
            script_key = f"script:{_sha256_file(sp)}"
            if script_key in ledger["committed"]:
                script_result = {
                    "script": commit_script,
                    "idempotency_key": script_key,
                    "ok": True,
                    "skipped": True,
                    "reason": "script_already_committed_in_ledger",
                }
            else:
                try:
                    proc = subprocess.run(
                        ["python3", str(sp)],
                        capture_output=True,
                        text=True,
                        timeout=120,
                    )
                    ok = proc.returncode == 0
                    script_result = {
                        "script": commit_script,
                        "idempotency_key": script_key,
                        "ok": ok,
                        "return_code": proc.returncode,
                        "stdout": (proc.stdout or "")[:3000],
                        "stderr": (proc.stderr or "")[:1500],
                    }
                    if ok:
                        ledger["committed"][script_key] = {
                            "script": commit_script,
                            "return_code": 0,
                        }
                        _save_ledger(ledger)
                    else:
                        mut_errors.append(f"COMMIT_SCRIPT_FAILED (rc={proc.returncode}): {(proc.stderr or proc.stdout or '')[:400]}")
                except subprocess.TimeoutExpired:
                    mut_errors.append(f"COMMIT_SCRIPT_TIMEOUT: {commit_script} exceeded 120s")
                except Exception as exc:
                    mut_errors.append(f"COMMIT_SCRIPT_EXCEPTION: {type(exc).__name__}: {exc}")

    all_errors = promo_errors + mut_errors
    return {
        "ok": len(all_errors) == 0,
        "promoted": promoted,
        "mutations": mut_results,
        "commit_script_result": script_result,
        "errors": all_errors,
        "ledger_committed_count": len(ledger["committed"]),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Idempotent transactional Stage 3 commit executor")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ex = sub.add_parser("execute")
    ex.add_argument("--plan", required=True)
    sub.add_parser("status")
    args = ap.parse_args()

    if args.cmd == "status":
        print(json.dumps(_load_ledger(), ensure_ascii=False))
        return

    plan_path = Path(args.plan)
    if not plan_path.is_file():
        print(json.dumps({"ok": False, "error": f"Plan file not found: {plan_path}"}))
        sys.exit(1)
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    res = execute_plan(plan)
    print(json.dumps(res, ensure_ascii=False))
    if not res.get("ok"):
        sys.exit(1)


if __name__ == "__main__":
    main()
