"""3-zone context builder, delta state, recoverable bookmarks, and livelock monitor."""

from __future__ import annotations

import copy
import hashlib
import json
from collections import deque
from dataclasses import dataclass
from typing import Any

from harbor.environments.base import BaseEnvironment

from .container_io import upload_text

MAX_INLINE_OBS_CHARS = 4_500
BOOKMARK_HEAD_CHARS = 1_800
BOOKMARK_TAIL_CHARS = 1_200
STATE_PATH = "/tmp/work/state.json"
BOOKMARKS_DIR = "/tmp/work/bookmarks"


def _sha12(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:12]


def _novelty_ratio(text: str, seen_lines: set[str]) -> float:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return 0.0
    unseen = sum(1 for ln in lines if ln not in seen_lines)
    return unseen / len(lines)


def _evict_images_from_content(content: Any) -> Any:
    if not isinstance(content, list):
        return content
    cleaned: list[Any] = []
    for part in content:
        if isinstance(part, dict) and part.get("type") == "image_url":
            cleaned.append(
                {
                    "type": "text",
                    "text": "[Prior image evicted to preserve context; refer to extracted notes/bookmarks.]",
                }
            )
        else:
            cleaned.append(part)
    return cleaned


def _group_turns(messages: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Group messages into valid OpenAI turns so assistant tool_calls stay paired with tool replies."""
    turns: list[list[dict[str, Any]]] = []
    i = 0
    n = len(messages)
    while i < n:
        msg = messages[i]
        group = [msg]
        i += 1
        if msg.get("role") == "assistant" and msg.get("tool_calls"):
            while i < n and messages[i].get("role") == "tool":
                group.append(messages[i])
                i += 1
        turns.append(group)
    return turns


@dataclass
class _CallRecord:
    tool_name: str
    args_hash: str
    out_hash: str
    novelty: float
    screen_hash: str | None
    is_mutation: bool


class MemoryAndLivelockPlane:
    """Manages Delta State, recoverable disk bookmarks, 3-zone prompts, and loop detection."""

    def __init__(self, *, window_turns: int = 8) -> None:
        self.window_turns = window_turns
        self.state: dict[str, Any] = {
            "confirmed_rules": [],
            "ruled_out": [],
            "extracted_files": {},
            "items_status": {},
            "commits": [],
            "bookmarks": {},
        }
        self._bookmark_seq = 0
        self._bookmark_store: dict[str, str] = {}
        self._history: deque[_CallRecord] = deque(maxlen=6)
        self._seen_lines: set[str] = set()
        self._state_version = 0
        self._last_state_version_on_read: dict[tuple[str, str], int] = {}

    def apply_delta(self, delta: dict[str, Any]) -> str:
        """Apply structured delta updates to state without lossy full-text rewrites."""
        changed = False
        for key in ("confirmed_rules", "ruled_out"):
            items = delta.get(key)
            if isinstance(items, list):
                existing = set(self.state[key])
                for item in items:
                    s = str(item).strip()
                    if s and s not in existing:
                        self.state[key].append(s)
                        existing.add(s)
                        changed = True
        for key in ("extracted_files", "items_status"):
            mapping = delta.get(key)
            if isinstance(mapping, dict):
                for k, v in mapping.items():
                    self.state[key][str(k)] = v
                    changed = True
        commits = delta.get("commits")
        if isinstance(commits, list):
            for c in commits:
                self.state["commits"].append(c)
                changed = True
        if changed:
            self._state_version += 1
        return json.dumps(self.state, ensure_ascii=False, indent=2)

    def record_commit(self, item_id: str, detail: dict[str, Any]) -> None:
        self.state["commits"].append({"item_id": item_id, **detail})
        self.state["items_status"][item_id] = "COMMITTED"
        self._state_version += 1

    def is_committed(self, item_id: str) -> bool:
        return self.state["items_status"].get(item_id) == "COMMITTED"

    async def sync_state_to_container(self, env: BaseEnvironment) -> None:
        payload = json.dumps(self.state, ensure_ascii=False, indent=2)
        await upload_text(env, STATE_PATH, payload)

    async def store_observation(
        self,
        env: BaseEnvironment,
        text: str,
        label: str = "obs",
    ) -> str:
        """Keep short observations inline; offload long outputs verbatim via upload_file + host cache."""
        if len(text) <= MAX_INLINE_OBS_CHARS:
            return text

        self._bookmark_seq += 1
        bm_id = f"obs_{self._bookmark_seq:03d}"
        path = f"{BOOKMARKS_DIR}/{bm_id}.txt"
        self._bookmark_store[bm_id] = text
        try:
            await upload_text(env, path, text)
        except Exception:
            # Host copy in self._bookmark_store keeps load_bookmark working even if container upload fails.
            pass
        line_count = text.count("\n") + 1
        self.state["bookmarks"][bm_id] = {
            "path": path,
            "label": label,
            "lines": line_count,
            "chars": len(text),
        }
        self._state_version += 1
        head = text[:BOOKMARK_HEAD_CHARS]
        tail = text[-BOOKMARK_TAIL_CHARS:]
        return (
            f"{head}\n\n"
            f"...[TRUNCATED: full output saved to bookmark '{bm_id}' "
            f"({line_count} lines, {len(text)} chars, path={path}). "
            f"Call load_bookmark(bookmark_id='{bm_id}', start_line=1, end_line=120) to read verbatim.]...\n\n"
            f"{tail}"
        )

    async def load_bookmark(
        self,
        env: BaseEnvironment,
        bookmark_id: str,
        start_line: int = 1,
        end_line: int = 120,
    ) -> str:
        meta = self.state["bookmarks"].get(bookmark_id)
        if not meta:
            return f"ERROR: Unknown bookmark_id '{bookmark_id}'. Available: {sorted(self.state['bookmarks'])}"
        s = max(1, int(start_line))
        e = max(s, min(s + 300, int(end_line)))
        cached = self._bookmark_store.get(bookmark_id)
        if cached is not None:
            lines = cached.splitlines()
            chunk = [f"{i}: {ln}" for i, ln in enumerate(lines[s - 1 : e], start=s)]
            return "\n".join(chunk) + f"\n--- total_lines={len(lines)} ---"
        path = meta["path"]
        cmd = (
            f"python3 -c \"from pathlib import Path; "
            f"lines = Path('{path}').read_text(encoding='utf-8', errors='replace').splitlines(); "
            f"chunk = [f'{{i}}: {{ln}}' for i, ln in enumerate(lines[{s-1}:{e}], start={s})]; "
            f"print('\\n'.join(chunk)); print(f'--- total_lines={{len(lines)}} ---')\""
        )
        res = await env.exec(cmd, timeout_sec=15)
        return (res.stdout or "") + (f"\nSTDERR: {res.stderr}" if res.stderr else "")

    def shrink_window(self) -> int:
        self.window_turns = max(4, self.window_turns - 2)
        return self.window_turns

    def build_messages(
        self,
        *,
        system_prompt: str,
        pinned_task_block: str,
        raw_history: list[dict[str, Any]],
        extra_notice: str | None = None,
    ) -> list[dict[str, Any]]:
        """Assemble 3-zone messages: Zone 1 (Pinned), Zone 2 (Delta State), Zone 3 (Sliding Window)."""
        # Zone 1: Exactly one system message at index 0 (never contains images).
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": pinned_task_block},
        ]

        # Zone 2: Structured Delta State summary (compact JSON).
        state_payload = json.dumps(self.state, ensure_ascii=False)
        zone2 = f"### CURRENT DELTA STATE (authoritative, /tmp/work/state.json)\n```json\n{state_payload}\n```"
        if extra_notice:
            zone2 += f"\n\n### CONTROL NOTICE\n{extra_notice}"
        messages.append({"role": "user", "content": zone2})

        # Zone 3: Active sliding window grouped by valid tool_call turns.
        turns = _group_turns(raw_history)
        active_turns = turns[-self.window_turns :] if len(turns) > self.window_turns else turns
        # Never start Zone 3 with an orphan tool message.
        while active_turns and active_turns[0][0].get("role") == "tool":
            active_turns = active_turns[1:]

        last_idx = len(active_turns) - 1
        for idx, group in enumerate(active_turns):
            for msg in group:
                cloned = copy.deepcopy(msg)
                # Evict base64 images from any turn older than the most recent turn.
                if idx < last_idx and isinstance(cloned.get("content"), list):
                    cloned["content"] = _evict_images_from_content(cloned["content"])
                messages.append(cloned)

        return messages

    def record_and_check(
        self,
        *,
        tool_name: str,
        args: dict[str, Any],
        output_text: str,
        screen_hash: str | None = None,
        is_mutation: bool = False,
    ) -> str | None:
        """Detect read/compaction livelocks and zero-novelty action loops."""
        args_hash = _sha12(json.dumps(args, sort_keys=True, ensure_ascii=False))
        out_hash = _sha12(output_text)
        novelty = _novelty_ratio(output_text, self._seen_lines)
        for ln in output_text.splitlines():
            s = ln.strip()
            if s:
                self._seen_lines.add(s)

        if is_mutation:
            self._state_version += 1

        alert: str | None = None
        key = (tool_name, args_hash)

        # Trigger 1: Repeated identical non-mutating read without intervening state update.
        if not is_mutation:
            same_recent = [
                r
                for r in self._history
                if r.tool_name == tool_name and r.args_hash == args_hash
            ]
            last_ver = self._last_state_version_on_read.get(key)
            if len(same_recent) >= 1 and last_ver == self._state_version:
                alert = (
                    f"LIVELOCK ALERT: '{tool_name}' was repeated with identical arguments "
                    f"with no intervening state update. Extract the needed facts into update_state "
                    f"or move to the next step instead of re-reading."
                )
            self._last_state_version_on_read[key] = self._state_version

        record = _CallRecord(
            tool_name=tool_name,
            args_hash=args_hash,
            out_hash=out_hash,
            novelty=novelty,
            screen_hash=screen_hash,
            is_mutation=is_mutation,
        )
        self._history.append(record)

        # Trigger 2: 3 consecutive near-zero-novelty outputs or repeated (screen_hash, action).
        if alert is None and len(self._history) >= 3:
            last3 = list(self._history)[-3:]
            if all(r.novelty < 0.05 for r in last3):
                alert = (
                    "LIVELOCK ALERT: Last 3 tool calls produced <5% unseen output. "
                    "Change strategy, verify assumptions, or proceed to policy compilation / commit."
                )
            elif (
                screen_hash is not None
                and all(
                    r.screen_hash == screen_hash
                    and r.tool_name == tool_name
                    and r.args_hash == args_hash
                    for r in last3[-2:]
                )
            ):
                alert = (
                    "GUI LOOP ALERT: Repeated identical action on unchanged screen hash. "
                    "Use gui_crop_zoom to verify coordinates or choose a different control."
                )

        return alert
