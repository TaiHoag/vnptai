"""Checks that values about to be written to a live system really occur in the task's data or the solver's output.

In a v7.3.1 example the solver had the right delivery address, but the model retyped the change list from memory and
invented another one; the reviewer noticed and still approved. A value found nowhere is returned once for correction.
"""

from __future__ import annotations

import json
import re
import shlex
import unicodedata
from collections.abc import Iterator
from typing import Any
from urllib.parse import parse_qsl

from harbor.environments.base import BaseEnvironment

from ..control_plane.container_io import exec_safe, upload_text
from ._json_utils import extract_last_json_object

# Text the agent is expected to compose itself.
_COMPOSED_RE = re.compile(
    r"subject|body|content|message|note|reason|comment|desc|memo|remark|ghi_?chu|ly_?do|noi_?dung|tieu_?de|dien_?giai|idempotency", re.I
)
_MIN_LEN = 4
_VALUES_PATH = "/tmp/work/_grounding_values.json"

_FIND_PY = r'''
import html, json, os, re, sys, unicodedata
def norm(s): return re.sub(r"\s+", " ", unicodedata.normalize("NFC", s)).strip().casefold()
want = {v: norm(v) for v in json.load(open(sys.argv[1], encoding="utf-8"))}
SKIP = {"action_plan.json", "correction_trace.json", "commit_ledger.json", "state.json", "recheck.py", os.path.basename(sys.argv[1])}
def strings(o):
    if isinstance(o, dict):
        for k, v in o.items(): yield str(k); yield from strings(v)
    elif isinstance(o, list):
        for v in o: yield from strings(v)
    else: yield str(o)
for root in sys.argv[2:]:
    for d, _, names in os.walk(root):
        for n in names:
            p = os.path.join(d, n)
            if not want or n in SKIP or os.path.getsize(p) > 5_000_000: continue
            text = open(p, "rb").read().decode("utf-8", "replace")
            if n.endswith(".json"):
                try: text = "\n".join(strings(json.loads(text)))
                except ValueError: pass
            text = norm(html.unescape(text))
            want = {v: t for v, t in want.items() if t not in text}
print(json.dumps({"missing": list(want)}, ensure_ascii=False))
'''


def normalise(text: Any) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(text))).strip().casefold()


def leaf_strings(obj: Any) -> Iterator[str]:
    if isinstance(obj, dict):
        for v in obj.values():
            yield from leaf_strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from leaf_strings(v)
    elif obj is not None and not isinstance(obj, bool):
        yield str(obj)


def _copied_values(obj: Any, key: str = "") -> Iterator[str]:
    """Values of a change that should be copied from data, leaving out text the agent composes."""
    if key and _COMPOSED_RE.search(key):
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _copied_values(v, str(k))
    elif isinstance(obj, list):
        for v in obj:
            yield from _copied_values(v, key)
    elif obj is not None and not isinstance(obj, bool):
        yield str(obj).strip()


def values_to_check(mutations: list[Any]) -> list[str]:
    out: dict[str, None] = {}
    for m in mutations:
        if not isinstance(m, dict):
            continue
        payload: list[Any] = [m.get("form"), m.get("json"), {k: m.get(k) for k in ("to", "in_reply_to")}]
        data = m.get("data")
        payload.append(dict(parse_qsl(data)) if isinstance(data, str) and "=" in data else data)
        for part in payload:
            for v in _copied_values(part):
                if len(v) >= _MIN_LEN:
                    out[v] = None
    return list(out)


def _change_id(mut: dict[str, Any]) -> str:
    """What a change does, whatever key or description it carries."""
    body = [mut.get(k) for k in ("json", "form", "data", "body", "to", "in_reply_to", "subject")]
    return json.dumps(
        [str(mut.get("method") or "POST").upper(), str(mut.get("url") or mut.get("endpoint") or ""), body], ensure_ascii=False, sort_keys=True
    )


def new_changes(mutations: list[Any], sent: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Changes not sent before. A reused key gets a suffix, because the commit step skips keys it already knows."""
    done = {_change_id(m) for m in sent}
    keys = {str(m.get("idempotency_key") or "") for m in sent} - {""}
    out: list[dict[str, Any]] = []
    for m in mutations:
        if not isinstance(m, dict) or _change_id(m) in done:
            continue
        key = str(m.get("idempotency_key") or "")
        out.append({**m, "idempotency_key": f"{key}:followup{len(sent)}"} if key in keys else m)
    return out


_NUMBER_RE = re.compile(r"\d[\d.,\u00a0]*\d")


def _numbers(text: str) -> dict[str, str]:
    """Long numbers in a text, by their digits, whatever the thousands separator."""
    out: dict[str, str] = {}
    for raw in _NUMBER_RE.findall(text):
        digits = re.sub(r"\D", "", re.sub(r"[.,]0{1,2}$", "", raw))
        if len(digits) >= 5:
            out.setdefault(digits, raw)
    return out


def numbers_not_shown(claim: str, shown: str) -> list[str]:
    """Long numbers a reviewer quotes that occur nowhere in what it was given."""
    known = _numbers(shown)
    return [raw for digits, raw in _numbers(claim).items() if digits not in known]


async def unseen_values(env: BaseEnvironment, mutations: list[Any], seen_text: str, dirs: list[str]) -> list[str]:
    """Values of the planned changes that occur neither in earlier tool calls and results nor in any file of the task."""
    left = [v for v in values_to_check(mutations) if normalise(v) not in seen_text]
    if not left:
        return []
    try:
        await upload_text(env, _VALUES_PATH, json.dumps(left, ensure_ascii=False))
        roots = " ".join(shlex.quote(d) for d in ["/tmp/work", *dirs])
        run = await exec_safe(env, f"python3 -c {shlex.quote(_FIND_PY)} {_VALUES_PATH} {roots}", timeout_sec=20)
        found = extract_last_json_object(run.stdout or "") or {}
    except Exception:  # the check itself must never block a plan
        return []
    return [str(v) for v in found.get("missing") or []]
