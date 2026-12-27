"""Context window management v5.0: ultra-lean compaction to target ~150K tokens/task."""

from __future__ import annotations

import copy
import json
from typing import Any


def estimate_message_tokens(msg: dict[str, Any]) -> int:
    total_chars = 0
    content = msg.get("content")
    if isinstance(content, str):
        total_chars += len(content)
    elif isinstance(content, list):
        for part in content:
            if not isinstance(part, dict):
                continue
            ptype = part.get("type")
            if ptype == "text":
                total_chars += len(part.get("text", ""))
            elif ptype == "image_url":
                total_chars += 5500
    if msg.get("tool_calls"):
        total_chars += len(json.dumps(msg["tool_calls"], ensure_ascii=False))
    if msg.get("reasoning_content"):
        total_chars += len(str(msg["reasoning_content"]))
    return max(1, total_chars // 3) + 10


def estimate_tokens(messages: list[dict[str, Any]]) -> int:
    return sum(estimate_message_tokens(m) for m in messages)


def strip_old_images(messages: list[dict[str, Any]], keep_last_n: int = 1) -> list[dict[str, Any]]:
    image_indices: list[int] = []
    for idx, msg in enumerate(messages):
        content = msg.get("content")
        if isinstance(content, list) and any(
            isinstance(p, dict) and p.get("type") == "image_url" for p in content
        ):
            image_indices.append(idx)

    to_strip = set(image_indices[:-keep_last_n]) if keep_last_n > 0 else set(image_indices)
    if not to_strip:
        return messages

    out: list[dict[str, Any]] = []
    for idx, msg in enumerate(messages):
        if idx not in to_strip:
            out.append(msg)
            continue
        new_msg = dict(msg)
        new_parts = []
        for part in msg.get("content", []):
            if isinstance(part, dict) and part.get("type") == "image_url":
                new_parts.append({"type": "text", "text": "[Old image omitted]"})
            else:
                new_parts.append(part)
        new_msg["content"] = new_parts
        out.append(new_msg)
    return out


def compact_tool_content(text: str, head: int = 220, tail: int = 140) -> str:
    if len(text) <= head + tail + 50:
        return text
    omitted = len(text) - head - tail
    return f"{text[:head]}\n... [compacted {omitted} chars] ...\n{text[-tail:]}"


def _group_turns(messages: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    groups: list[list[dict[str, Any]]] = []
    i = 0
    n = len(messages)
    while i < n:
        msg = messages[i]
        if msg.get("role") == "assistant" and msg.get("tool_calls"):
            group = [msg]
            i += 1
            while i < n and messages[i].get("role") == "tool":
                group.append(messages[i])
                i += 1
            if (
                i < n
                and messages[i].get("role") == "user"
                and isinstance(messages[i].get("content"), list)
            ):
                group.append(messages[i])
                i += 1
            groups.append(group)
        else:
            groups.append([msg])
            i += 1
    return groups


def prepare_messages_for_model(
    messages: list[dict[str, Any]],
    *,
    token_budget: int = 20000,
    keep_recent_groups: int = 4,
) -> list[dict[str, Any]]:
    """Return a lean, compacted copy of messages under token_budget.

    - Keeps system + user instruction + first recon/policy group intact (up to 1000 chars)
      + last `keep_recent_groups` full turns.
    - Strips all old base64 images (keeps only the latest image turn).
    - Aggressively compacts middle tool outputs to slash token burn & latency.
    """
    cleaned: list[dict[str, Any]] = []
    for msg in messages:
        m = copy.deepcopy(msg)
        m.pop("reasoning_content", None)
        cleaned.append(m)

    cleaned = strip_old_images(cleaned, keep_last_n=1)

    if len(cleaned) <= 2:
        return cleaned

    header = cleaned[:2]
    body = cleaned[2:]
    groups = _group_turns(body)

    cutoff = max(0, len(groups) - keep_recent_groups)
    for g_idx in range(cutoff):
        head_len, tail_len = (1000, 250) if g_idx < 2 else (220, 120)
        for msg in groups[g_idx]:
            if msg.get("role") == "tool" and isinstance(msg.get("content"), str):
                msg["content"] = compact_tool_content(msg["content"], head=head_len, tail=tail_len)

    assembled = header + [m for g in groups for m in g]
    if estimate_tokens(assembled) <= token_budget:
        return assembled

    for g_idx in range(cutoff):
        head_len, tail_len = (450, 150) if g_idx < 2 else (100, 60)
        for msg in groups[g_idx]:
            if msg.get("role") == "tool" and isinstance(msg.get("content"), str):
                msg["content"] = compact_tool_content(msg["content"], head=head_len, tail=tail_len)

    assembled = header + [m for g in groups for m in g]
    if estimate_tokens(assembled) <= token_budget:
        return assembled

    dropped = 0
    while len(groups) > 3 and estimate_tokens(header + [m for g in groups for m in g]) > token_budget:
        groups.pop(1)
        dropped += 1

    if dropped > 0:
        notice = {
            "role": "user",
            "content": f"[Context compacted: {dropped} earlier step(s) omitted. Continue from current state.]",
        }
        assembled = header + [notice] + [m for g in groups for m in g]
    else:
        assembled = header + [m for g in groups for m in g]

    return assembled
