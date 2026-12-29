"""Raw text of the records a plan changes, for the reviewer.

The reviewer used to see only the solver's own reading of the data. In a v7.3.1 run the solver read an e-ticket as
"no receipt" and the reviewer approved the wrong amount; in another it rejected a right plan over a price it made up.
"""

from __future__ import annotations

import json
import re
import shlex
from typing import Any

from harbor.environments.base import BaseEnvironment

from ..control_plane.container_io import exec_safe
from ._json_utils import extract_last_json_object

_ID_RE = re.compile(r"(?<![A-Za-z0-9])[A-Z]{1,6}-?\d{2,}(?:-\d+)?(?![A-Za-z0-9])")
_MAX_IDS = 8

_COLLECT_PY = r'''
import hashlib, html, json, os, re, subprocess, sys
ids, roots = json.loads(sys.argv[1]), sys.argv[2:]
SKIP_DIRS = {"bookmarks", "staged_output", "gui", "__pycache__"}
SKIP = re.compile(r"\.(py|sh|pyc)$|^(action_plan|mutations|commit_ledger|correction_trace|state|policy_docs|_|\.)|^recheck", re.I)
TEXT = (".html", ".htm", ".xml", ".json", ".txt", ".csv", ".md", ".eml")
def read(p):
    if p.lower().endswith(".pdf"):
        return subprocess.run(["pdftotext", "-layout", p, "-"], capture_output=True, timeout=8).stdout.decode("utf-8", "replace")
    t = open(p, "rb").read().decode("utf-8", "replace")
    if p.lower().endswith((".html", ".htm")):
        t = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?s)<(script|style).*?</\1>", " ", t)))
    return t
files = []
for root in roots:
    for d, dirs, names in os.walk(root):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
        for n in names:
            p = os.path.join(d, n)
            if not SKIP.search(n) and n.lower().endswith(TEXT + (".pdf",)) and 0 < os.path.getsize(p) < 3_000_000: files.append(p)
nums = {i: max(re.findall(r"\d+", i), key=len) for i in ids}
named = lambda p, i: re.search(r"(?<!\d)" + nums[i] + r"(?!\d)", os.path.basename(p)) is not None
files.sort(key=lambda p: (not any(named(p, i) for i in ids), os.path.getsize(p)))
pdfs, docs = 0, []
for p in files[:1500]:
    if p.lower().endswith(".pdf"):
        pdfs += 1
        if pdfs > 40: continue
    try: t = re.sub(r"[ \t]{3,}", "  ", re.sub(r"\n\s*\n+", "\n", read(p))).strip()
    except Exception: continue
    if t: docs.append((p, t))
out, seen, left = [], set(), 14000
for i in ids:
    pat = re.compile(r"(?<!\d)" + nums[i] + r"(?!\d)")
    hits = sorted((d for d in docs if named(d[0], i) or pat.search(d[1])), key=lambda d: (not named(d[0], i), len(d[1])))
    got = 0
    for p, t in hits:
        if len(t) > 2500:
            spots = []
            for m in pat.finditer(t):
                if not spots or m.start() > spots[-1] + 800: spots.append(m.start())
            t = "\n[...]\n".join(t[max(0, x - 300): x + 500] for x in spots[:2]) or t[:2500]
        key = hashlib.sha1(re.sub(r"\s+", "", t).encode()).hexdigest()
        if key in seen: continue
        if got == 3 or len(t) > left: break
        seen.add(key); got += 1; left -= len(t)
        out.append({"record": i, "file": p, "text": t})
print(json.dumps({"records": out}, ensure_ascii=False))
'''


def record_ids(mutations: list[Any]) -> list[str]:
    """Identifiers of the records a plan touches, those in the URL first."""
    muts = [m for m in mutations if isinstance(m, dict)]
    urls = [str(m.get("url") or m.get("endpoint") or "") for m in muts]
    rest = [json.dumps([m.get(k) for k in ("form", "json", "data", "in_reply_to")], ensure_ascii=False) for m in muts]
    return list(dict.fromkeys(i for text in [*urls, *rest] for i in _ID_RE.findall(text)))[:_MAX_IDS]


async def source_records(env: BaseEnvironment, mutations: list[Any], dirs: list[str] | None) -> list[dict[str, str]]:
    ids = record_ids(mutations)
    if not ids:
        return []
    try:
        roots = " ".join(shlex.quote(d) for d in ["/tmp/work", *(dirs or [])])
        run = await exec_safe(env, f"python3 -c {shlex.quote(_COLLECT_PY)} {shlex.quote(json.dumps(ids))} {roots}", timeout_sec=20)
        found = (extract_last_json_object(run.stdout or "") or {}).get("records") or []
    except Exception:  # a review without them is still a review
        return []
    return [r for r in found if isinstance(r, dict)]
