"""3-zone context builder, delta state, recoverable bookmarks, overflow breaker, and livelock monitor."""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import math
import pathlib
import posixpath
import re
import struct
from collections import deque
from dataclasses import dataclass
from typing import Any

from harbor.environments.base import BaseEnvironment

from .container_io import upload_text
from .tools import measure_messages

MAX_INLINE_OBS_CHARS = 4_200
POLICY_INLINE_OBS_CHARS = 16_000
MAX_BOOKMARK_RETURN_CHARS = 6_000
MAX_POLICY_BOOKMARK_RETURN_CHARS = 16_000
S1_INPUT_THRESHOLD_TOK = 12_000
S1_MIN_RECLAIM_TOK = 2_500
S2_INPUT_THRESHOLD_TOK = 32_000
MAX_HISTORY_TOOL_CHARS = 12_000
MAX_COMPACT_DIGEST_CHARS = 3_200
MAX_ZONE2_STATE_CHARS = 4_000
BOOKMARK_HEAD_CHARS = 1_800
BOOKMARK_TAIL_CHARS = 1_200
AGED_OBS_THRESHOLD_CHARS = 3_200
AGED_OBS_HEAD_CHARS = 1_200
AGED_OBS_TAIL_CHARS = 500
AGED_OBS_KEEP_HEAD = AGED_OBS_HEAD_CHARS
AGED_OBS_KEEP_TAIL = AGED_OBS_TAIL_CHARS
WRITE_FILE_COLLAPSE_CHARS = 1_200
RUN_SHELL_COLLAPSE_CHARS = 2_400
RECENT_FULL_OBS_TURNS = 8
RECENT_FULL_WF_TURNS = 4
STATE_PATH = "/tmp/work/state.json"
BOOKMARKS_DIR = "/tmp/work/bookmarks"
_CMD_PATH_RE = re.compile(r"/(?:app|tmp)/[^\s'\"|;&)]+")
_BOOKMARK_REF_RE = re.compile(r"bookmark '(obs_\d+)'")
_MICRO_READ_CMD_RE = re.compile(
    r"^\s*(?:cat|head|tail|sed\s+-n)\s+\S+(?:\s*\|\s*(?:head|tail|grep|wc|cut|sed)\b[^;\n]*)?\s*$"
)
_SINGLE_CURL_RE = re.compile(r"\bcurl\b", re.I)
_SINGLE_HTML_FETCH_RE = re.compile(r"\bextract\.py\s+html-fetch\b")
_URL_RE = re.compile(r"https?://\S+")
_LOOP_HINT_RE = re.compile(r"\b(?:for|while|xargs|fetch-pages)\b")


_BPE_ENCODER: Any = None
_BPE_INIT_DONE: bool = False


def _get_bpe_encoder() -> Any:
    """Lazily load bundled offline deepseek_tokenizer.json (fallback None -> safe chars/2.1)."""
    global _BPE_ENCODER, _BPE_INIT_DONE
    if _BPE_INIT_DONE:
        return _BPE_ENCODER
    _BPE_INIT_DONE = True
    try:
        import litellm
        from tokenizers import Tokenizer

        tok_path = pathlib.Path(litellm.__file__).resolve().parent / "litellm_core_utils" / "tokenizers" / "deepseek_tokenizer.json"
        if tok_path.is_file():
            _BPE_ENCODER = Tokenizer.from_file(str(tok_path))
    except Exception:
        _BPE_ENCODER = None
    return _BPE_ENCODER


def count_bpe_tokens(text: str) -> int:
    """Count exact BPE tokens using bundled deepseek_tokenizer.json (fallback: safe Vietnamese chars/2.1)."""
    if not text:
        return 0
    enc = _get_bpe_encoder()
    if enc is not None:
        try:
            return len(enc.encode(text, add_special_tokens=False).ids)
        except Exception:
            pass
    return int(math.ceil(len(text) / 2.1))


def estimate_image_tokens(url: str) -> int:
    """Resolution-aware image token estimate from PNG IHDR dimensions (28x28 patch grid), else conservative default."""
    u = str(url or "")
    if "base64," in u:
        try:
            b64_part = u.split("base64,", 1)[1][:64]
            pad = "=" * ((4 - len(b64_part) % 4) % 4)
            hdr = base64.b64decode(b64_part + pad, validate=False)
            if len(hdr) >= 24 and hdr[:8] == b"\x89PNG\r\n\x1a\n" and hdr[12:16] == b"IHDR":
                w, h = struct.unpack(">II", hdr[16:24])
                if 1 <= w <= 8192 and 1 <= h <= 8192:
                    patches = ((w + 27) // 28) * ((h + 27) // 28)
                    return max(256, min(2_048, patches))
        except Exception:
            pass
    if "crop" in u.lower():
        return 350
    return 1_500


def estimate_prompt_tokens(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    max_tokens: int = 2048,
) -> int:
    """Exact offline BPE token estimate (deepseek_tokenizer.json + per-message framing + resolution-aware images)."""
    total = max(0, int(max_tokens))
    if tools:
        total += count_bpe_tokens(json.dumps(tools, ensure_ascii=False, sort_keys=True)) + 16
    for msg in messages:
        total += 6  # role/framing overhead
        content = msg.get("content")
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") == "image_url":
                    url = str((part.get("image_url") or {}).get("url", ""))
                    total += estimate_image_tokens(url)
                elif isinstance(part, dict) and part.get("type") == "text":
                    total += count_bpe_tokens(str(part.get("text", "")))
                else:
                    total += count_bpe_tokens(json.dumps(part, ensure_ascii=False, sort_keys=True))
        elif isinstance(content, str):
            total += count_bpe_tokens(content)
        elif content is not None:
            total += count_bpe_tokens(json.dumps(content, ensure_ascii=False, sort_keys=True))
        if msg.get("tool_calls"):
            total += count_bpe_tokens(json.dumps(msg["tool_calls"], ensure_ascii=False, sort_keys=True)) + 8
        if msg.get("reasoning_content"):
            total += count_bpe_tokens(str(msg["reasoning_content"]))
    return total


def _extract_source_paths_for_tool_call(group: list[dict[str, Any]], tool_call_id: str) -> list[str]:
    """Extract up to 3 container paths from the matching assistant tool_call arguments."""
    if not tool_call_id:
        return []
    paths: list[str] = []
    for msg in group:
        if msg.get("role") != "assistant" or not isinstance(msg.get("tool_calls"), list):
            continue
        for tc in msg["tool_calls"]:
            if not isinstance(tc, dict) or tc.get("id") != tool_call_id:
                continue
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments")
            try:
                parsed = json.loads(raw_args) if isinstance(raw_args, str) else (dict(raw_args) if isinstance(raw_args, dict) else {})
            except (TypeError, ValueError):
                parsed = {}
            for k in ("path", "file_path"):
                v = str(parsed.get(k) or "").strip()
                if v and v not in paths:
                    paths.append(v)
            cmd = str(parsed.get("command") or "")
            if cmd:
                for m in _CMD_PATH_RE.findall(cmd):
                    clean = m.rstrip(".,;:)'\"")
                    if clean and clean not in paths:
                        paths.append(clean)
    return paths[:3]


def mask_old_observations_batch(
    raw_history: list[dict[str, Any]],
    *,
    keep_recent_turns: int = 4,
    min_reclaim_tokens: int = S1_MIN_RECLAIM_TOK,
    bookmark_lookup: dict[str, str] | None = None,
) -> tuple[bool, int]:
    """S1 single-batch observation masking (JetBrains + Anthropic clear_at_least).

    Masks bulky non-error tool observations older than `keep_recent_turns` atomic TurnGroups
    ONLY when total reclaimable tokens >= `min_reclaim_tokens`. Never masks error traces,
    assistant reasoning, or tool calls. Preserves extracted source path(s) and silent/explicit
    bookmark IDs so masked policy reads remain 100% restorable. Returns (did_mask, reclaimed_tokens).
    """
    turns = _group_turns(raw_history)
    if len(turns) <= keep_recent_turns:
        return False, 0
    cutoff = len(turns) - keep_recent_turns
    candidates: list[tuple[dict[str, Any], int, str]] = []
    reclaimable = 0
    for grp in turns[:cutoff]:
        for msg in grp:
            if msg.get("role") != "tool":
                continue
            content = msg.get("content")
            if not isinstance(content, str) or len(content) < 600:
                continue
            if content.startswith("[OBSERVATION MASKED:"):
                continue
            # Preserve error traces / tracebacks / gate rejections verbatim.
            if any(marker in content for marker in ("ERROR:", "Traceback", "EXIT=1", "EXIT=2", "BLOCKED", "PRE-COMMIT GATE: REJECT")):
                continue
            bm_match = _BOOKMARK_REF_RE.search(content)
            bm_id = bm_match.group(1) if bm_match else ""
            if not bm_id and bookmark_lookup:
                bm_id = bookmark_lookup.get(_sha256_hex(content), "")
            src_paths = _extract_source_paths_for_tool_call(grp, str(msg.get("tool_call_id") or ""))
            hints: list[str] = []
            if src_paths:
                hints.append("source=" + ", ".join(src_paths))
            if bm_id:
                hints.append(f"load_bookmark('{bm_id}')")
            hint_str = ("; " + "; ".join(hints)) if hints else ""
            placeholder = f"[OBSERVATION MASKED: {len(content)} chars omitted in S1 batch{hint_str}]"
            saved = max(0, count_bpe_tokens(content) - count_bpe_tokens(placeholder))
            if saved >= 120:
                candidates.append((msg, saved, placeholder))
                reclaimable += saved
    if reclaimable < min_reclaim_tokens:
        return False, 0
    for msg, _, placeholder in candidates:
        msg["content"] = placeholder
    return True, reclaimable


def _is_micro_shell_call(tool_name: str, args: dict[str, Any]) -> bool:
    """Detect single-URL curl/html-fetch or micro-cat shell calls that should be batched."""
    if tool_name != "run_shell":
        return False
    cmd = str(args.get("command") or "").strip()
    if not cmd or len(cmd) > 350 or cmd.count("\n") >= 2 or _LOOP_HINT_RE.search(cmd):
        return False
    if _MICRO_READ_CMD_RE.match(cmd):
        return True
    if (_SINGLE_CURL_RE.search(cmd) or _SINGLE_HTML_FETCH_RE.search(cmd)) and len(_URL_RE.findall(cmd)) == 1:
        return True
    return False


def _extract_cmd_paths(cmd: str) -> set[str]:
    return {posixpath.normpath(m.group(0).rstrip(".,:;)")) for m in _CMD_PATH_RE.finditer(cmd or "")}


def _collapse_write_file_args(
    tool_calls: list[dict[str, Any]],
    *,
    turn_idx: int,
    latest_wf_turn_by_path: dict[str, int],
    full_cutoff_turn: int,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for tc in tool_calls:
        fn = tc.get("function") if isinstance(tc, dict) else None
        if isinstance(fn, dict) and fn.get("name") == "write_file":
            raw_args = fn.get("arguments")
            try:
                parsed = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args or {})
            except (TypeError, ValueError):
                parsed = None
            if isinstance(parsed, dict):
                path = str(parsed.get("path", "")).strip()
                content = parsed.get("content")
                if isinstance(content, str) and len(content) > WRITE_FILE_COLLAPSE_CHARS:
                    superseded = turn_idx < latest_wf_turn_by_path.get(path, turn_idx)
                    aged = turn_idx < full_cutoff_turn
                    if superseded or aged:
                        nbytes = len(content.encode("utf-8"))
                        reason = "superseded" if superseded else "aged"
                        parsed["content"] = (
                            f"[collapsed {reason} write_file to {path} ({nbytes} bytes); "
                            "file is on disk — read or patch_file if needed]"
                        )
                        tc = {**tc, "function": {**fn, "arguments": json.dumps(parsed, ensure_ascii=False)}}
        elif isinstance(fn, dict) and fn.get("name") == "run_shell" and turn_idx < full_cutoff_turn:
            raw_args = fn.get("arguments")
            try:
                parsed = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args or {})
            except (TypeError, ValueError):
                parsed = None
            if isinstance(parsed, dict):
                cmd = parsed.get("command")
                if isinstance(cmd, str) and len(cmd) > RUN_SHELL_COLLAPSE_CHARS:
                    first_line = " ".join((cmd.splitlines()[0] if cmd.splitlines() else "").split())[:140]
                    parsed["command"] = f"[collapsed aged run_shell ({len(cmd)} chars): {first_line} ...]"
                    tc = {**tc, "function": {**fn, "arguments": json.dumps(parsed, ensure_ascii=False)}}
        out.append(tc)
    return out


def _age_decay_tool_content(text: str) -> str:
    if (
        len(text) <= AGED_OBS_THRESHOLD_CHARS
        or text.startswith("[READ CACHE HIT")
        or text.startswith("[DEDUP CACHE HIT")
        or text.startswith("[AGED OUTPUT")
    ):
        return text
    bm_match = _BOOKMARK_REF_RE.search(text)
    bm_note = f", bookmark '{bm_match.group(1)}'" if bm_match else ""
    return (
        f"{text[:AGED_OBS_HEAD_CHARS]}"
        f"\n...[AGED OUTPUT: {len(text)} chars collapsed{bm_note}; use load_bookmark or file on disk]...\n"
        f"{text[-AGED_OBS_TAIL_CHARS:]}"
    )


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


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


def _has_image_part(content: Any) -> bool:
    return isinstance(content, list) and any(
        isinstance(part, dict) and part.get("type") == "image_url" for part in content
    )


def _compact_turn_summary(turn_idx: int, group: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    tool_outputs: dict[str, str] = {}
    for msg in group:
        if msg.get("role") == "tool" and msg.get("tool_call_id"):
            raw = msg.get("content")
            if isinstance(raw, list):
                txt = " ".join(str(p.get("text", "")) for p in raw if isinstance(p, dict) and p.get("type") == "text")
            else:
                txt = str(raw or "")
            tool_outputs[str(msg["tool_call_id"])] = txt

    for msg in group:
        role = msg.get("role")
        if role == "assistant" and msg.get("tool_calls"):
            for tc in msg["tool_calls"]:
                fn = (tc.get("function") or {}) if isinstance(tc, dict) else {}
                name = str(fn.get("name") or "tool")
                raw_args = str(fn.get("arguments") or "")
                short_args = " ".join(raw_args.split())[:100]
                cid = str(tc.get("id") or "")
                out = tool_outputs.get(cid, "")
                bm_hint = ""
                if "bookmark '" in out:
                    idx = out.find("bookmark '")
                    bm_hint = out[idx : idx + 20]
                lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
                head = " | ".join(lines[:2])[:140]
                if bm_hint and bm_hint not in head:
                    head = f"{head} [{bm_hint}]"
                parts.append(f"[T{turn_idx}] {name}({short_args}) -> {head}")
        elif role == "assistant" and not msg.get("tool_calls"):
            txt = " ".join(str(msg.get("content") or "").split())[:120]
            if txt:
                parts.append(f"[T{turn_idx}] assistant: {txt}")
        elif role == "user":
            raw = msg.get("content")
            if isinstance(raw, list):
                txt = " ".join(str(p.get("text", "")) for p in raw if isinstance(p, dict) and p.get("type") == "text")
                txt = " ".join(txt.split())[:100]
                if txt:
                    parts.append(f"[T{turn_idx}] frame/user: {txt}")
    return "\n".join(parts)


def _group_turns(messages: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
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


def _serialize_bounded_state(state: dict[str, Any], max_chars: int = MAX_ZONE2_STATE_CHARS) -> str:
    """Serialize Zone 2 state with sort_keys=True, deterministically capped <= max_chars."""
    payload = json.dumps(state, ensure_ascii=False, sort_keys=True)
    if len(payload) <= max_chars:
        return payload

    slim = copy.deepcopy(state)
    # Step 1: Summarize bookmarks to counts + last 5 IDs.
    bms = slim.get("bookmarks")
    if isinstance(bms, dict) and len(bms) > 5:
        keep_keys = sorted(bms)[-5:]
        slim["bookmarks"] = {
            "_total": len(bms),
            "_recent": {k: bms[k].get("label", "") if isinstance(bms[k], dict) else bms[k] for k in keep_keys},
        }
        payload = json.dumps(slim, ensure_ascii=False, sort_keys=True)
        if len(payload) <= max_chars:
            return payload

    # Step 2: Keep tail of commits and confirmed_rules/ruled_out.
    for list_key, keep_n in (("commits", 15), ("confirmed_rules", 12), ("ruled_out", 8)):
        lst = slim.get(list_key)
        if isinstance(lst, list) and len(lst) > keep_n:
            slim[list_key] = lst[-keep_n:]
            payload = json.dumps(slim, ensure_ascii=False, sort_keys=True)
            if len(payload) <= max_chars:
                return payload

    # Step 3a: Cleanly compact gui_scope_manifest BEFORE falling back to truncation.
    # Collapse COMMITTED_VERIFIED / SKIPPED_OUT_OF_SCOPE items into compact ID lists while keeping PENDING items full.
    gsm = slim.get("gui_scope_manifest")
    if isinstance(gsm, dict) and gsm:
        committed_ids: list[str] = []
        skipped_ids: list[str] = []
        pending_map: dict[str, Any] = {}
        for k in sorted(gsm):
            v = gsm[k]
            st_u = str(v.get("status", "")).upper() if isinstance(v, dict) else str(v).upper()
            in_scope = v.get("in_scope") if isinstance(v, dict) else True
            if st_u in ("COMMITTED", "COMMITTED_VERIFIED", "DONE"):
                committed_ids.append(str(k))
            elif st_u in ("SKIPPED", "SKIPPED_OUT_OF_SCOPE") or in_scope is False:
                skipped_ids.append(str(k))
            else:
                pending_map[str(k)] = v

        def _build_compact_gsm(p_map: dict[str, Any], total_pending: int | None = None) -> dict[str, Any]:
            out_g: dict[str, Any] = {"_total": len(gsm)}
            if committed_ids:
                out_g["_committed_verified_ids"] = committed_ids
            if skipped_ids:
                out_g["_skipped_out_of_scope_ids"] = skipped_ids
            if total_pending is not None and total_pending > len(p_map):
                out_g["_pending_total"] = total_pending
            out_g["pending"] = p_map
            return out_g

        slim["gui_scope_manifest"] = _build_compact_gsm(pending_map)
        payload = json.dumps(slim, ensure_ascii=False, sort_keys=True)
        if len(payload) <= max_chars:
            return payload

        # If still oversized, strip verbose evidence/notes from pending entries while keeping decision & status.
        lean_pending: dict[str, Any] = {}
        for k, v in pending_map.items():
            if isinstance(v, dict):
                lean_pending[k] = {
                    fk: fv
                    for fk, fv in v.items()
                    if fk in ("in_scope", "decision", "reason_code", "status")
                }
            else:
                lean_pending[k] = v
        slim["gui_scope_manifest"] = _build_compact_gsm(lean_pending)
        payload = json.dumps(slim, ensure_ascii=False, sort_keys=True)
        if len(payload) <= max_chars:
            return payload

        # Cap pending items to first 20 if dozens remain.
        if len(lean_pending) > 20:
            p_keys = sorted(lean_pending)[:20]
            slim["gui_scope_manifest"] = _build_compact_gsm(
                {k: lean_pending[k] for k in p_keys},
                total_pending=len(lean_pending),
            )
            payload = json.dumps(slim, ensure_ascii=False, sort_keys=True)
            if len(payload) <= max_chars:
                return payload

    # Step 3b: Trim extracted_files / items_status entries if still oversized.
    for dict_key in ("extracted_files", "items_status"):
        d = slim.get(dict_key)
        if isinstance(d, dict) and len(d) > 20:
            keys = sorted(d)
            slim[dict_key] = {"_total": len(d), **{k: d[k] for k in keys[-20:]}}
            payload = json.dumps(slim, ensure_ascii=False, sort_keys=True)
            if len(payload) <= max_chars:
                return payload

    # Step 4: Guaranteed valid-JSON hard cap (never slice serialized JSON mid-string).
    hi = min(len(payload), max(0, max_chars - 40))
    lo = 0
    best = json.dumps({"_truncated": True, "_preview": ""}, ensure_ascii=False, sort_keys=True)
    while lo <= hi:
        mid = (lo + hi) // 2
        cand = json.dumps({"_truncated": True, "_preview": payload[:mid]}, ensure_ascii=False, sort_keys=True)
        if len(cand) <= max_chars:
            best = cand
            lo = mid + 1
        else:
            hi = mid - 1
    return best


def truncate_newest_turn(raw_history: list[dict[str, Any]], max_chars: int = 4_000) -> bool:
    """Shorten oversized content inside the newest turn for ContextOverflowError recovery."""
    if not raw_history:
        return False
    turns = _group_turns(raw_history)
    if not turns:
        return False
    newest = turns[-1]
    cap = max(200, int(max_chars))
    changed = False

    def _trim(text: str) -> str:
        half = max(60, cap // 2 - 40)
        bm_match = _BOOKMARK_REF_RE.search(text)
        bm_note = f", bookmark '{bm_match.group(1)}'" if bm_match else ""
        return f"{text[:half]}\n...[OVERFLOW TRUNCATED {len(text)} -> {cap} chars{bm_note}]...\n{text[-half:]}"

    for msg in newest:
        content = msg.get("content")
        if isinstance(content, str) and len(content) > cap:
            msg["content"] = _trim(content)
            changed = True
        elif isinstance(content, list):
            new_parts: list[Any] = []
            for part in content:
                if isinstance(part, dict) and part.get("type") == "image_url":
                    new_parts.append({"type": "text", "text": "[Image evicted due to context overflow.]"})
                    changed = True
                elif isinstance(part, dict) and part.get("type") == "text":
                    t = str(part.get("text", ""))
                    if len(t) > cap:
                        new_parts.append({**part, "text": _trim(t)})
                        changed = True
                    else:
                        new_parts.append(part)
                else:
                    new_parts.append(part)
            if changed:
                msg["content"] = new_parts
        if isinstance(msg.get("tool_calls"), list):
            for tc in msg["tool_calls"]:
                fn = tc.get("function") if isinstance(tc, dict) else None
                if isinstance(fn, dict) and isinstance(fn.get("arguments"), str) and len(fn["arguments"]) > cap:
                    fn["arguments"] = _trim(fn["arguments"])
                    changed = True
    return changed


@dataclass
class _CallRecord:
    tool_name: str
    args_hash: str
    out_hash: str
    novelty: float
    screen_hash: str | None
    is_mutation: bool
    is_cache_hit: bool = False
    is_micro_shell: bool = False


class MemoryAndLivelockPlane:
    """Manages Delta State, recoverable disk bookmarks, 3-zone prompts, and loop detection."""

    def __init__(self, *, window_turns: int = 12, is_gui: bool = False) -> None:
        self.window_turns = window_turns
        self.is_gui = is_gui
        self.state: dict[str, Any] = {
            "confirmed_rules": [],
            "ruled_out": [],
            "extracted_files": {},
            "items_status": {},
            "gui_scope_manifest": {},
            "commits": [],
            "bookmarks": {},
        }
        self._bookmark_seq = 0
        self._bookmark_store: dict[str, str] = {}
        self._silent_bookmark_index: dict[str, str] = {}  # sha256(text) -> bookmark_id for restorable S1 masking
        self._history: deque[_CallRecord] = deque(maxlen=6)
        self._seen_lines: set[str] = set()
        self._state_version = 0
        self._last_state_version_on_read: dict[tuple[str, str], int] = {}
        self._compacted_up_to_turn: int = 0
        self._compacted_digest: str = ""
        self._force_compact: bool = False
        self._read_cache: dict[tuple[str, str], tuple[int, str, str, frozenset[str]]] = {}
        self._obs_hash_index: dict[str, tuple[int, int, str]] = {}
        self._vision_cache: dict[tuple[str, int, str, bool, str], str] = {}
        self._latest_turn: int = 0
        self.cache_hits: int = 0
        self.dedup_hits: int = 0

    def lookup_read_cache(
        self,
        tool_name: str,
        norm_key: str,
        current_turn: int | None = None,
    ) -> tuple[int, str, str] | None:
        hit = self._read_cache.get((tool_name, norm_key))
        if hit is not None:
            prev_turn = hit[0]
            ref_turn = current_turn if current_turn is not None else self._latest_turn
            if prev_turn < self._compacted_up_to_turn:
                return None
            if ref_turn > 0 and (ref_turn - prev_turn) >= RECENT_FULL_OBS_TURNS:
                return None
            self.cache_hits += 1
            return hit[0], hit[1], hit[2]
        return None

    def store_read_cache(
        self,
        tool_name: str,
        norm_key: str,
        step_id: int,
        output_text: str,
        bookmark_id: str = "",
        paths: set[str] | frozenset[str] | None = None,
    ) -> None:
        self._latest_turn = max(self._latest_turn, int(step_id))
        ref_paths = frozenset(paths) if paths is not None else frozenset(_extract_cmd_paths(norm_key))
        self._read_cache[(tool_name, norm_key)] = (step_id, output_text, bookmark_id, ref_paths)
        if len(self._read_cache) > 128:
            oldest = next(iter(self._read_cache))
            self._read_cache.pop(oldest, None)

    def invalidate_read_cache(
        self,
        target_path: str | None = None,
        input_dirs: list[str] | None = None,
    ) -> None:
        """Invalidate read-cache entries overlapping `target_path`, preserving immutable `input_dirs`."""
        if not self._read_cache:
            return
        immutable_prefixes = tuple(
            posixpath.normpath(d) for d in (input_dirs or ["/app/files"]) if d
        )

        def _is_immutable_set(paths: frozenset[str]) -> bool:
            if not paths or not immutable_prefixes:
                return False
            return all(
                any(p == pref or p.startswith(pref + "/") for pref in immutable_prefixes)
                for p in paths
            )

        if target_path:
            norm_w = posixpath.normpath(target_path.strip())
            parent_w = posixpath.dirname(norm_w)
            to_drop = []
            for key, (_, _, _, paths) in self._read_cache.items():
                if not paths:
                    to_drop.append(key)
                    continue
                if _is_immutable_set(paths):
                    continue
                if any(
                    p == norm_w
                    or p.startswith(norm_w + "/")
                    or norm_w.startswith(p + "/")
                    or (parent_w not in ("/", "/tmp", "/app") and (p == parent_w or p.startswith(parent_w + "/")))
                    for p in paths
                ):
                    to_drop.append(key)
            for key in to_drop:
                self._read_cache.pop(key, None)
        else:
            self._read_cache = {
                k: v for k, v in self._read_cache.items() if _is_immutable_set(v[3])
            }

    def check_active_dedup(
        self,
        text: str,
        current_turn: int | None = None,
        bookmark_id: str = "",
    ) -> str | None:
        if current_turn is None:
            cur_turn = self._latest_turn
        else:
            cur_turn = int(current_turn)
            self._latest_turn = max(self._latest_turn, cur_turn)
        if len(text) < 1_200:
            return None
        digest = _sha256_hex(text)
        prev = self._obs_hash_index.get(digest)
        if prev is not None:
            prev_turn, prev_len, prev_bm = prev
            still_in_window = prev_turn >= self._compacted_up_to_turn
            still_unaged = (cur_turn - prev_turn) < RECENT_FULL_OBS_TURNS
            if still_in_window and still_unaged:
                self.dedup_hits += 1
                bm_note = f", bookmark '{prev_bm}'" if prev_bm else ""
                return (
                    f"[DEDUP CACHE HIT: identical {prev_len} chars already shown at turn T{prev_turn}"
                    f"{bm_note}. Reuse earlier output.]"
                )
        self._obs_hash_index[digest] = (cur_turn, len(text), bookmark_id)
        return None

    def register_obs_bookmark(self, text: str, current_turn: int, bookmark_id: str) -> None:
        self._latest_turn = max(self._latest_turn, int(current_turn))
        if len(text) >= 1_200 and bookmark_id:
            self._obs_hash_index[_sha256_hex(text)] = (current_turn, len(text), bookmark_id)

    def lookup_vision_cache(self, key: tuple[str, int, str, bool, str]) -> str | None:
        hit = self._vision_cache.get(key)
        if hit is not None:
            self.cache_hits += 1
        return hit

    def store_vision_cache(self, key: tuple[str, int, str, bool, str], value: str) -> None:
        self._vision_cache[key] = value

    def apply_delta(self, delta: dict[str, Any]) -> str:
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
        for key in ("extracted_files", "items_status", "gui_scope_manifest"):
            mapping = delta.get(key)
            if isinstance(mapping, dict):
                self.state.setdefault(key, {})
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
        return json.dumps(self.state, ensure_ascii=False, indent=2, sort_keys=True)

    def record_commit(self, item_id: str, detail: dict[str, Any]) -> None:
        self.state["commits"].append({"item_id": item_id, **detail})
        self.state["items_status"][item_id] = "COMMITTED"
        self._state_version += 1

    def _has_state_content(self) -> bool:
        return any(bool(v) for v in self.state.values())

    async def sync_state_to_container(self, env: BaseEnvironment) -> None:
        """Only sync state.json when is_gui=True or state has non-empty content."""
        if not self.is_gui and not self._has_state_content():
            return
        payload = json.dumps(self.state, ensure_ascii=False, indent=2, sort_keys=True)
        await upload_text(env, STATE_PATH, payload)

    async def store_observation(
        self,
        env: BaseEnvironment,
        text: str,
        label: str = "obs",
        max_inline_chars: int | None = None,
    ) -> str:
        inline_cap = MAX_INLINE_OBS_CHARS if max_inline_chars is None else max(MAX_INLINE_OBS_CHARS, int(max_inline_chars))
        if len(text) <= MAX_INLINE_OBS_CHARS:
            return text

        # Always persist raw output > MAX_INLINE_OBS_CHARS to /tmp/work/bookmarks/obs_NNN.txt.
        # When Option B exempts a policy read (MAX_INLINE_OBS_CHARS < len(text) <= inline_cap),
        # save silently and return full inline text so S1 masking 4 turns later has a guaranteed bookmark fallback!
        self._bookmark_seq += 1
        bm_id = f"obs_{self._bookmark_seq:03d}"
        path = f"{BOOKMARKS_DIR}/{bm_id}.txt"
        self._bookmark_store[bm_id] = text
        self._silent_bookmark_index[_sha256_hex(text)] = bm_id
        try:
            await upload_text(env, path, text)
        except Exception:
            pass
        line_count = text.count("\n") + 1
        self.state["bookmarks"][bm_id] = {
            "path": path,
            "label": label,
            "lines": line_count,
            "chars": len(text),
        }
        self._state_version += 1
        if len(text) <= inline_cap:
            return text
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
        path = meta["path"]

        ret_cap = (
            MAX_POLICY_BOOKMARK_RETURN_CHARS
            if str(meta.get("label") or "") == "policy_read"
            else MAX_BOOKMARK_RETURN_CHARS
        )

        def _cap_bookmark(text: str) -> str:
            if len(text) <= ret_cap:
                return text
            suffix = f"\n...[TRUNCATED AT {ret_cap} CHARS: bookmark '{bookmark_id}', path={path}]..."
            return text[: max(0, ret_cap - len(suffix))] + suffix

        cached = self._bookmark_store.get(bookmark_id)
        if cached is not None:
            lines = cached.splitlines()
            chunk = [f"{i}: {ln}" for i, ln in enumerate(lines[s - 1 : e], start=s)]
            return _cap_bookmark("\n".join(chunk) + f"\n--- total_lines={len(lines)} ---")
        cmd = (
            f"python3 -c \"from pathlib import Path; "
            f"lines = Path('{path}').read_text(encoding='utf-8', errors='replace').splitlines(); "
            f"chunk = [f'{{i}}: {{ln}}' for i, ln in enumerate(lines[{s-1}:{e}], start={s})]; "
            f"print('\\n'.join(chunk)); print(f'--- total_lines={{len(lines)}} ---')\""
        )
        res = await env.exec(cmd, timeout_sec=15)
        raw_out = (res.stdout or "") + (f"\nSTDERR: {res.stderr}" if res.stderr else "")
        return _cap_bookmark(raw_out)

    def shrink_window(self) -> int:
        self.window_turns = max(4, self.window_turns - 2)
        self._force_compact = True
        return self.window_turns

    def compact_to_recent(self, raw_history: list[dict[str, Any]], keep_recent_turns: int = 4) -> bool:
        """S2 epoch checkpoint compaction: summarize turns older than `keep_recent_turns` into _compacted_digest."""
        turns = _group_turns(raw_history)
        if len(turns) <= keep_recent_turns:
            return False
        new_cut = max(self._compacted_up_to_turn, len(turns) - keep_recent_turns)
        if new_cut <= self._compacted_up_to_turn:
            return False
        newly_evicted = turns[self._compacted_up_to_turn : new_cut]
        new_lines = [
            ln
            for i, g in enumerate(newly_evicted, start=self._compacted_up_to_turn + 1)
            if (ln := _compact_turn_summary(i, g))
        ]
        if new_lines:
            combined = (self._compacted_digest + "\n" if self._compacted_digest else "") + "\n".join(new_lines)
            if len(combined) > MAX_COMPACT_DIGEST_CHARS:
                combined = "...[older turns omitted]...\n" + combined[-MAX_COMPACT_DIGEST_CHARS:]
            self._compacted_digest = combined
        self._compacted_up_to_turn = new_cut
        return True

    def build_messages(
        self,
        *,
        system_prompt: str,
        pinned_task_block: str,
        raw_history: list[dict[str, Any]],
        extra_notice: str | None = None,
        window_turns_override: int | None = None,
    ) -> list[dict[str, Any]]:
        """Assemble prefix-stable 3-zone messages with ZERO user -> user adjacency.

        Zone 1 (system + pinned task block + optional embedded <epoch_checkpoint>) ->
        Zone 3 (active TurnGroups) ->
        Zone 2 (bounded delta state + control notice, merged if previous message is role='user').
        """
        turns = _group_turns(raw_history)
        if len(turns) < self._compacted_up_to_turn:
            self._compacted_up_to_turn = 0
            self._compacted_digest = ""

        should_compact = (len(turns) - self._compacted_up_to_turn) > self.window_turns or self._force_compact
        if should_compact:
            if self._force_compact:
                target_keep = self.window_turns
                self._force_compact = False
            else:
                target_keep = (self.window_turns - 3) if self.window_turns > 6 else self.window_turns
            new_cut = max(self._compacted_up_to_turn, len(turns) - target_keep)
            if new_cut > self._compacted_up_to_turn:
                newly_evicted = turns[self._compacted_up_to_turn : new_cut]
                new_lines = [
                    ln
                    for i, g in enumerate(newly_evicted, start=self._compacted_up_to_turn + 1)
                    if (ln := _compact_turn_summary(i, g))
                ]
                if new_lines:
                    combined = (self._compacted_digest + "\n" if self._compacted_digest else "") + "\n".join(new_lines)
                    if len(combined) > MAX_COMPACT_DIGEST_CHARS:
                        combined = "...[older turns omitted]...\n" + combined[-MAX_COMPACT_DIGEST_CHARS:]
                    self._compacted_digest = combined
                self._compacted_up_to_turn = new_cut

        # Embed S2 <epoch_checkpoint> cleanly at the end of messages[1] (zero user -> user adjacency!).
        pinned_with_checkpoint = pinned_task_block
        if self._compacted_digest:
            pinned_with_checkpoint = (
                f"{pinned_task_block}\n\n"
                f"<epoch_checkpoint compacted_turns=\"{self._compacted_up_to_turn}\">\n"
                f"{self._compacted_digest}\n"
                f"</epoch_checkpoint>"
            )

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": pinned_with_checkpoint},
        ]

        active_turns = turns[self._compacted_up_to_turn :]
        # Per-turn non-destructive window cap (e.g. S3 guard on transient xhigh max_tokens=20480 spikes)
        # without permanently ratcheting self.window_turns or mutating _compacted_up_to_turn.
        if window_turns_override is not None and len(active_turns) > max(2, int(window_turns_override)):
            active_turns = active_turns[-max(2, int(window_turns_override)) :]
        # Never leave an orphaned leading tool or user (GUI frame) turn directly after messages[1] (role='user').
        while active_turns and active_turns[0][0].get("role") in ("tool", "user"):
            active_turns = active_turns[1:]

        # Anti-"Clicking the Past" (arXiv:2612.33907): retain ONLY the latest single frame turn in prefill
        # so stale screenshots never pull GUI click coordinates toward old element locations.
        img_turns = [idx for idx, group in enumerate(active_turns) if any(_has_image_part(m.get("content")) for m in group)]
        keep_img_count = 1
        keep_img_turns = set(img_turns[-keep_img_count:]) if img_turns else set()
        latest_wf_turn_by_path: dict[str, int] = {}
        for idx, group in enumerate(active_turns):
            for m in group:
                if m.get("role") == "assistant" and isinstance(m.get("tool_calls"), list):
                    for tc in m["tool_calls"]:
                        fn = tc.get("function") if isinstance(tc, dict) else None
                        if isinstance(fn, dict) and fn.get("name") == "write_file":
                            raw_args = fn.get("arguments")
                            try:
                                parsed = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args or {})
                            except (TypeError, ValueError):
                                parsed = None
                            if isinstance(parsed, dict) and parsed.get("path"):
                                latest_wf_turn_by_path[str(parsed["path"]).strip()] = idx

        full_obs_cutoff = len(active_turns) - RECENT_FULL_OBS_TURNS
        full_wf_cutoff = len(active_turns) - RECENT_FULL_WF_TURNS

        for idx, group in enumerate(active_turns):
            for msg in group:
                cloned = copy.deepcopy(msg)
                if cloned.get("role") == "assistant":
                    cloned.pop("reasoning_content", None)
                if cloned.get("role") == "assistant" and isinstance(cloned.get("tool_calls"), list):
                    cloned["tool_calls"] = _collapse_write_file_args(
                        cloned["tool_calls"],
                        turn_idx=idx,
                        latest_wf_turn_by_path=latest_wf_turn_by_path,
                        full_cutoff_turn=full_wf_cutoff,
                    )
                if idx not in keep_img_turns and isinstance(cloned.get("content"), list):
                    cloned["content"] = _evict_images_from_content(cloned["content"])
                if cloned.get("role") == "tool" and isinstance(cloned.get("content"), str):
                    if idx < full_obs_cutoff:
                        cloned["content"] = _age_decay_tool_content(cloned["content"])
                    elif len(cloned["content"]) > MAX_HISTORY_TOOL_CHARS:
                        orig_len = len(cloned["content"])
                        cloned["content"] = (
                            cloned["content"][:MAX_HISTORY_TOOL_CHARS]
                            + f"\n...[TRUNCATED IN HISTORY: {orig_len} chars -> {MAX_HISTORY_TOOL_CHARS} chars]..."
                        )
                if cloned.get("role") == "user" and messages and messages[-1].get("role") == "user":
                    prev_c = messages[-1].get("content")
                    cur_c = cloned.get("content")
                    if isinstance(prev_c, str) and isinstance(cur_c, str):
                        messages[-1]["content"] = f"{prev_c}\n\n{cur_c}"
                    else:
                        prev_parts = [{"type": "text", "text": prev_c}] if isinstance(prev_c, str) else list(prev_c or [])
                        cur_parts = [{"type": "text", "text": cur_c}] if isinstance(cur_c, str) else list(cur_c or [])
                        messages[-1]["content"] = prev_parts + cur_parts
                else:
                    messages.append(cloned)

        # Zone 2: Bounded mutable state (sort_keys=True, <= 4,000 chars) + control notice.
        # Merge into trailing user message if messages[-1] is already role='user' (zero user -> user adjacency!).
        compact_state = {k: v for k, v in self.state.items() if v}
        zone2_parts: list[str] = []
        if self.is_gui or compact_state:
            target_state = self.state if self.is_gui else compact_state
            state_payload = _serialize_bounded_state(target_state, MAX_ZONE2_STATE_CHARS)
            zone2_parts.append(
                f"### CURRENT DELTA STATE (authoritative, {STATE_PATH})\n```json\n{state_payload}\n```"
            )
        if extra_notice:
            zone2_parts.append(f"### CONTROL NOTICE\n{extra_notice}")
        if zone2_parts:
            zone2 = "\n\n".join(zone2_parts)
            if messages and messages[-1].get("role") == "user":
                prev_content = messages[-1].get("content")
                if isinstance(prev_content, list):
                    prev_content.append({"type": "text", "text": zone2})
                else:
                    messages[-1]["content"] = f"{prev_content}\n\n{zone2}"
            else:
                messages.append({"role": "user", "content": zone2})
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

        if not is_mutation:
            same_recent = [r for r in self._history if r.tool_name == tool_name and r.args_hash == args_hash]
            last_ver = self._last_state_version_on_read.get(key)
            if len(same_recent) >= 1 and last_ver == self._state_version:
                next_hint = (
                    "Extract the needed facts into update_state or move to the next step instead of re-reading."
                    if self.is_gui
                    else "Save extracted facts to /tmp/work/extracted/, write /tmp/work/solver.py, or call submit_action_plan instead of re-reading."
                )
                alert = (
                    f"LIVELOCK ALERT: '{tool_name}' was repeated with identical arguments "
                    f"with no intervening state update. {next_hint}"
                )
            self._last_state_version_on_read[key] = self._state_version

        is_cache_hit = output_text.lstrip().startswith(("[READ CACHE HIT", "[DEDUP CACHE HIT"))
        is_micro_shell = _is_micro_shell_call(tool_name, args)

        record = _CallRecord(
            tool_name=tool_name,
            args_hash=args_hash,
            out_hash=out_hash,
            novelty=novelty,
            screen_hash=screen_hash,
            is_mutation=is_mutation,
            is_cache_hit=is_cache_hit,
            is_micro_shell=is_micro_shell,
        )
        self._history.append(record)

        if alert is None and is_mutation and len(self._history) >= 2:
            prev_rec, cur_rec = self._history[-2], self._history[-1]
            if (
                prev_rec.is_mutation
                and cur_rec.is_mutation
                and prev_rec.tool_name == cur_rec.tool_name
                and prev_rec.args_hash == cur_rec.args_hash
                and prev_rec.out_hash == cur_rec.out_hash
            ):
                alert = (
                    f"LIVELOCK ALERT: Mutating call '{tool_name}' repeated identically "
                    "2+ consecutive times with identical output. Stop repeating this command; "
                    "verify state on disk or proceed to the next step / finish_task."
                )

        if alert is None:
            last4 = list(self._history)[-4:]
            if sum(1 for r in last4 if r.is_cache_hit) >= 2:
                alert = (
                    "LIVELOCK ALERT: >=2 [READ CACHE HIT]/[DEDUP CACHE HIT] returns in the last 4 turns. "
                    "Stop re-reading cached data; reuse earlier output, inspect a new source, "
                    "or proceed to /tmp/work/solver.py / submit_action_plan."
                )

        if alert is None and len(self._history) >= 3:
            last3 = list(self._history)[-3:]
            if all((not r.is_mutation) and r.novelty < 0.05 for r in last3):
                alert = (
                    "LIVELOCK ALERT: Last 3 non-mutating tool calls produced <5% unseen output. "
                    "Change strategy, verify assumptions, or proceed to policy compilation / commit."
                )
            elif (
                screen_hash is not None
                and all(
                    r.screen_hash == screen_hash and r.tool_name == tool_name and r.args_hash == args_hash
                    for r in last3[-2:]
                )
            ):
                alert = (
                    "GUI LOOP ALERT: Repeated identical action on unchanged screen hash. "
                    "Use gui_crop_zoom to verify coordinates or choose a different control."
                )
            elif all(r.is_micro_shell for r in last3):
                alert = (
                    "BATCHING NUDGE: Last 3 turns ran single-URL curl/fetch or micro-cat shell commands. "
                    "Batch remaining fetches/reads into ONE Python loop script (using _http_client.py) "
                    "or `python3 /tmp/work/extract.py fetch-pages --urls-json '[...]' --parse-html --out-dir /tmp/work/extracted/`."
                )

        return alert
