"""Second, blind calculation of the answer, run while the main loop continues.

In v7.2 both wrong examples were approved by the gate: the reviewer saw only the first solver's code and output,
so it accepted a misread date and a missed refund rule. Here a fresh request, which never sees the first solver,
writes its own script from the task, the policy and the raw files. The gate reviewer then compares both results.
"""

from __future__ import annotations

import asyncio
import re

from harbor.environments.base import BaseEnvironment

from ..control_plane.budget import BudgetAndTimeGovernor
from ..control_plane.container_io import exec_safe, upload_text
from ..control_plane.dispatcher import ModelDispatcher
from ..control_plane.guards import check_file_write, check_shell_command
from .verifier_gate import load_policy_docs

RECHECK_PATH = "/tmp/work/recheck.py"
START_MIN_SEC = 190.0  # below this the result could no longer be acted on
_LEAVE_SEC = 110.0  # kept for the review and one correction
_MAX_ATTEMPTS = 3
_CODE_RE = re.compile(r"```(?:python|py)?\s*\n(.*?)```", flags=re.S)

# Lists the data the first engineer collected, with a sample of each file, but none of the engineer's own results.
_INDEX_PY = r'''
import os, re, sys
from collections import defaultdict
TEXT = {".txt", ".md", ".json", ".csv", ".xml", ".html", ".log", ".eml", ".tsv", ".yaml", ".yml", ".conf", ".ini"}
groups = defaultdict(list)
for root in ["/tmp/work/extracted"] + sys.argv[1:]:
    for d, _, names in os.walk(root):
        for n in sorted(names):
            groups[d + "/" + re.sub(r"\d+", "#", n)].append(os.path.join(d, n))  # one group per kind of file
left = 26000
for d in sorted(groups, key=lambda g: (not re.search("digest|ocr_all", g), g)):
    files = groups[d]
    print(f"## {d} ({len(files)} files)")
    shown = files if len(files) <= 6 else files[:2]
    for p in shown:
        size = os.path.getsize(p)
        print(f"- {p} ({size} bytes)")
        if os.path.splitext(p)[1].lower() in TEXT and left > 0:
            cap = min(left, 6000 if "digest" in p or "ocr_all" in p else 900)
            text = open(p, "rb").read(cap * 3).decode("utf-8", "replace")[:cap]
            left -= len(text)
            print("<<<\n" + text + ("\n...[cut]" if size > len(text.encode()) else "") + "\n>>>")
    if len(files) > len(shown):
        print(f"- ... names from {os.path.basename(files[2])} to {os.path.basename(files[-1])}, same kind")
'''

_SYSTEM = (
    "You recompute the result of an office task independently, to catch mistakes before anything is sent. Someone else has already "
    "solved it; you do not see their method.\n"
    "Write ONE read-only Python 3 script (standard library only) that:\n"
    "- reads the data files listed below from disk; never type data values from the samples into the code;\n"
    "- applies every clause of the policy literally. Handle both directions of period rules (what moves out of the period AND what "
    "earlier events move into it), exceptions, amendments, cancelled entries, tie-breaks and strict versus non-strict limits;\n"
    "- treats dates as day-first (dd/mm/yyyy) unless the data proves otherwise, and normalises text with unicodedata NFC;\n"
    "- prints how many rows it read from each source, the intermediate figures behind each answer, and for each excluded candidate the "
    "exact source row that excludes it;\n"
    "- ends by printing one line `RECHECK: ` followed by JSON with every value the task asks for (and every message or change to make).\n"
    "Do not write files and do not send anything. Reply with the script only, in one ```python block."
)


async def independent_recheck(
    *,
    env: BaseEnvironment,
    dispatcher: ModelDispatcher,
    governor: BudgetAndTimeGovernor,
    instruction: str,
    input_dirs: list[str] | None = None,
) -> str:
    """Return the second script's printed result, or '' when it could not be produced in time."""
    try:
        return await asyncio.wait_for(
            _recheck(env, dispatcher, instruction, list(input_dirs or [])),
            timeout=max(1.0, governor.remaining_sec() - _LEAVE_SEC),
        )
    except asyncio.CancelledError:
        raise
    except Exception:  # an optional check must never end the task
        return ""


async def _recheck(env: BaseEnvironment, dispatcher: ModelDispatcher, instruction: str, input_dirs: list[str]) -> str:
    policy, _ = await load_policy_docs(env)
    await upload_text(env, "/tmp/work/recheck_index.py", _INDEX_PY)
    index = await exec_safe(env, "python3 /tmp/work/recheck_index.py " + " ".join(input_dirs), timeout_sec=20)
    policy_text = "\n\n".join(
        f"#### {path}\n{doc.get('text_preview', '') if isinstance(doc, dict) else doc}" for path, doc in policy.items()
    )
    messages = [
        {"role": "system", "content": _SYSTEM},
        {
            "role": "user",
            "content": f"### TASK\n{instruction}\n\n### POLICY\n{policy_text[:40_000]}\n\n### DATA FILES\n{(index.stdout or '')[:34_000]}",
        },
    ]
    for _ in range(_MAX_ATTEMPTS):
        res = await dispatcher.complete(
            tier="v-pro", messages=messages, reasoning_effort="medium", max_tokens=12_288, log_subcall_stage="independent_recheck"
        )
        found = _CODE_RE.search(res.content or "")
        if not found:
            return ""
        code = found.group(1)
        command = f"python3 {RECHECK_PATH}"
        if check_file_write(RECHECK_PATH, code, commit_mode="readonly", input_dirs=input_dirs) or check_shell_command(
            code, commit_mode="readonly", input_dirs=input_dirs
        ):
            return ""
        await upload_text(env, RECHECK_PATH, code)
        run = await exec_safe(env, command, timeout_sec=60)
        out = (run.stdout or "").strip()
        if run.return_code == 0 and "RECHECK:" in out:
            return out if len(out) <= 7_000 else out[:3_000] + "\n...[cut]...\n" + out[-4_000:]
        messages += [
            {"role": "assistant", "content": res.content},
            {
                "role": "user",
                "content": f"It failed (exit {run.return_code}).\n{out[-1_500:]}\n{(run.stderr or '')[-1_500:]}\nSend the whole corrected script.",
            },
        ]
    return ""
