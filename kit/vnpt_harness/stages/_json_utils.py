"""Shared non-greedy JSON object extraction helpers for execution stages."""

from __future__ import annotations

import json
from typing import Any, Callable


def extract_first_json_object(
    text: str,
    *,
    predicate: Callable[[dict[str, Any]], bool] | None = None,
) -> dict[str, Any] | None:
    """Non-greedy JSONDecoder scan returning the first dict in `text` matching `predicate`."""
    s = (text or "").strip()
    if not s:
        return None
    decoder = json.JSONDecoder()
    pos = 0
    while True:
        idx = s.find("{", pos)
        if idx < 0:
            return None
        try:
            obj, _ = decoder.raw_decode(s, idx)
            if isinstance(obj, dict) and (predicate is None or predicate(obj)):
                return obj
        except json.JSONDecodeError:
            pass
        pos = idx + 1


def extract_last_json_object(
    text: str,
    *,
    predicate: Callable[[dict[str, Any]], bool] | None = None,
) -> dict[str, Any] | None:
    """Return the last JSON dict in `text` (fast reverse-line scan with non-greedy fallback)."""
    s = (text or "").strip()
    if not s:
        return None
    for line in reversed(s.splitlines()):
        ln = line.strip()
        if ln.startswith("{") and ln.endswith("}"):
            try:
                loaded = json.loads(ln)
                if isinstance(loaded, dict) and (predicate is None or predicate(loaded)):
                    return loaded
            except json.JSONDecodeError:
                continue

    decoder = json.JSONDecoder()
    last_match: dict[str, Any] | None = None
    pos = 0
    while True:
        idx = s.find("{", pos)
        if idx < 0:
            break
        try:
            obj, end = decoder.raw_decode(s, idx)
            if isinstance(obj, dict) and (predicate is None or predicate(obj)):
                last_match = obj
                pos = end
                continue
        except json.JSONDecodeError:
            pass
        pos = idx + 1
    return last_match
