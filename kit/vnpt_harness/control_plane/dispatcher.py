"""AsyncOpenAI 3-model dispatcher tailored to the VNPT AI Hackathon 2026 gateway (v6.0)."""

from __future__ import annotations

import asyncio
from collections import deque
import json
import os
import random
import time
from dataclasses import dataclass, field
from typing import Any

import openai
from harbor.models.agent.context import AgentContext

from .budget import BudgetAndTimeGovernor

VALID_PRO_EFFORTS = (None, "low", "medium", "xhigh")

# Process-wide gentle concurrency semaphores + key-wide shared pacing/429 cooldown.
# VNPT AI gateway RPM limits (idg_00000429) are enforced across the team API key across ALL tiers,
# so a 429 on any tier pauses sibling tiers cleanly instead of cascading 429 storms.
_TIER_SEMAPHORES: dict[tuple[int, str], asyncio.Semaphore] = {}
_GLOBAL_PACER_LOCKS: dict[int, asyncio.Lock] = {}
_TIER_LAST_LAUNCH: dict[tuple[int, str], float] = {}
_GLOBAL_LAST_LAUNCH: dict[int, float] = {}
_GLOBAL_COOLDOWN_UNTIL: dict[int, float] = {}
_TIER_TOKEN_WINDOW: dict[tuple[int, str], deque[tuple[float, int]]] = {}
_TIER_CONCURRENCY_LIMITS = {
    "v-pro": 2,
    "v-swift": 4,
    "v-flash": 4,
}
_TIER_MIN_GAP_SEC = {
    "v-pro": 2.0,
    "v-swift": 0.4,
    "v-flash": 0.5,
}
# Per-tier rolling 60s TPM soft caps (~10% headroom under v1.2 API limits: 53.3K / 66.7K / 80K).
_TIER_TPM_SOFT_CAP = {
    "v-pro": 48_000,
    "v-swift": 60_000,
    "v-flash": 72_000,
}
_GLOBAL_MIN_GAP_SEC = 0.45


def _get_tier_semaphore(tier: str) -> asyncio.Semaphore:
    loop_id = id(asyncio.get_running_loop())
    key = (loop_id, tier)
    sem = _TIER_SEMAPHORES.get(key)
    if sem is None:
        sem = asyncio.Semaphore(_TIER_CONCURRENCY_LIMITS.get(tier, 4))
        _TIER_SEMAPHORES[key] = sem
    return sem


def _prune_token_window(win: deque[tuple[float, int]], now: float) -> int:
    cutoff = now - 60.0
    while win and win[0][0] <= cutoff:
        win.popleft()
    return sum(tok for _, tok in win)


def _record_tier_tokens(tier: str, tokens: int) -> None:
    if tokens <= 0:
        return
    try:
        loop_id = id(asyncio.get_running_loop())
    except RuntimeError:
        return
    key = (loop_id, tier)
    win = _TIER_TOKEN_WINDOW.setdefault(key, deque())
    now = time.monotonic()
    _prune_token_window(win, now)
    win.append((now, int(tokens)))


async def _pace_tier_launch(tier: str, estimated_tokens: int = 0) -> None:
    """Enforce key-wide + per-tier launch spacing, rolling 60s TPM pacing, and shared 429 cooldown."""
    loop_id = id(asyncio.get_running_loop())
    key = (loop_id, tier)
    lock = _GLOBAL_PACER_LOCKS.get(loop_id)
    if lock is None:
        lock = asyncio.Lock()
        _GLOBAL_PACER_LOCKS[loop_id] = lock
    async with lock:
        now = time.monotonic()
        cooldown_until = _GLOBAL_COOLDOWN_UNTIL.get(loop_id, 0.0)
        tier_gap = _TIER_MIN_GAP_SEC.get(tier, 0.0)
        last_tier = _TIER_LAST_LAUNCH.get(key, 0.0)
        last_global = _GLOBAL_LAST_LAUNCH.get(loop_id, 0.0)

        tpm_wait_until = 0.0
        soft_cap = _TIER_TPM_SOFT_CAP.get(tier, 0)
        if soft_cap > 0:
            win = _TIER_TOKEN_WINDOW.setdefault(key, deque())
            used_60s = _prune_token_window(win, now)
            projected = used_60s + max(0, int(estimated_tokens))
            if projected > soft_cap and win:
                excess = projected - soft_cap
                freed = 0
                for ts_entry, tok_entry in win:
                    freed += tok_entry
                    if freed >= excess:
                        tpm_wait_until = ts_entry + 60.05
                        break
                else:
                    tpm_wait_until = win[-1][0] + 60.05

        target = max(
            cooldown_until,
            tpm_wait_until,
            last_tier + tier_gap if last_tier > 0 else 0.0,
            last_global + _GLOBAL_MIN_GAP_SEC if last_global > 0 else 0.0,
        )
        wait = target - now
        if wait > 0.01:
            await asyncio.sleep(min(wait, 15.0))
        ts = time.monotonic()
        _TIER_LAST_LAUNCH[key] = ts
        _GLOBAL_LAST_LAUNCH[loop_id] = ts


def _record_tier_cooldown(tier: str, wait_s: float) -> None:
    _ = tier
    try:
        loop_id = id(asyncio.get_running_loop())
    except RuntimeError:
        return
    until = time.monotonic() + max(0.0, min(wait_s, 18.0))
    if until > _GLOBAL_COOLDOWN_UNTIL.get(loop_id, 0.0):
        _GLOBAL_COOLDOWN_UNTIL[loop_id] = until


_CONTEXT_OVERFLOW_MARKERS = (
    "context length",
    "context window",
    "maximum context",
    "too many tokens",
    "prompt is too long",
    "exceeds the maximum",
    "input length",
    "token limit",
)

_PERMANENT_QUOTA_MARKERS = (
    "insufficient_quota",
    "quota exceeded",
    "credit balance",
    "out of credits",
    "billing",
    "budget exceeded",
    "hard limit",
    "account deactivated",
    "monthly limit",
    "daily limit",
    "token quota",
)

_PARAM_ERROR_MARKERS = (
    "invalid parameter",
    "unexpected keyword",
    "unknown parameter",
    "unsupported",
    "validation error",
    "schema",
    "tool_choice",
    "reasoning_effort",
    "chat_template_kwargs",
    "must be",
    "not a valid",
)


class ContextOverflowError(RuntimeError):
    """Raised when the gateway reports input exceeded model context limit."""


class BudgetExceededError(RuntimeError):
    """Non-retryable permanent quota/budget/credit exhaustion error (NOT in INFRA_ERRORS)."""


class ServiceUnavailableError(RuntimeError):
    """Exact class name matches track2/cli.py INFRA_ERRORS for Harbor trial retry."""


@dataclass
class DispatchResult:
    """Normalized response from a single Chat Completions call."""

    content: str
    reasoning_content: str | None
    tool_calls: list[dict[str, Any]]
    finish_reason: str
    response_id: str
    model: str
    tier: str
    prompt_tokens: int
    completion_tokens: int
    cached_tokens: int
    reasoning_effort: str | None = None
    llm_latency_ms: int = 0
    retry_sleep_ms: int = 0
    sampling_params: dict[str, Any] = field(default_factory=dict)
    raw_message_dict: dict[str, Any] = field(default_factory=dict)


def _extract_error_message(exc: Exception) -> str:
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err)
        return str(body)
    return str(exc)


def _is_pro_model(model_id: str) -> bool:
    short = str(model_id or "").split("/")[-1].strip().lower()
    return ("pro" in short) or (short == "v-pro")


def _resolve_model_map(models_env: str | None, default_model_id: str | None) -> tuple[dict[str, str], str | None]:
    raw = models_env if models_env is not None else os.environ.get("VNPTAI_MODELS", "")
    parsed: dict[str, str] = {}
    for item in raw.split(","):
        name = item.strip()
        if not name:
            continue
        short = name.split("/")[-1]
        parsed[short] = name

    fallback = default_model_id or next(iter(parsed.values()), "")
    for tier in ("v-flash", "v-swift", "v-pro"):
        if tier not in parsed and fallback:
            parsed[tier] = fallback

    tier_targets = {t: parsed.get(t, "") for t in ("v-flash", "v-swift", "v-pro") if parsed.get(t)}
    warning: str | None = None
    if len(tier_targets) >= 2 and len(set(tier_targets.values())) < len(tier_targets):
        warning = f"Tier collapse detected in VNPTAI_MODELS: {tier_targets}"
    return parsed, warning


def _validate_messages(messages: list[dict[str, Any]]) -> None:
    """Assert sole system message at index 0 with zero image parts."""
    if not messages:
        raise ValueError("messages must be non-empty.")
    sys_indices = [i for i, m in enumerate(messages) if isinstance(m, dict) and m.get("role") == "system"]
    if sys_indices != [0]:
        raise ValueError(f"Expected a single system message at index 0; found roles='system' at indices {sys_indices}.")
    sys_content = messages[0].get("content")
    if isinstance(sys_content, list) and any(
        isinstance(p, dict) and p.get("type") == "image_url" for p in sys_content
    ):
        raise ValueError("System message at index 0 must not contain image_url parts.")


def _parse_tool_calls(message: Any) -> list[dict[str, Any]]:
    raw_calls = getattr(message, "tool_calls", None) or []
    result: list[dict[str, Any]] = []
    for call in raw_calls:
        fn = getattr(call, "function", None)
        args_str = getattr(fn, "arguments", "{}") if fn else "{}"
        parsed_args: dict[str, Any]
        parse_error: str | None = None
        if isinstance(args_str, dict):
            parsed_args = args_str
        else:
            try:
                loaded = json.loads(args_str or "{}")
                parsed_args = loaded if isinstance(loaded, dict) else {"_raw": loaded}
            except json.JSONDecodeError as err:
                parsed_args = {}
                parse_error = f"Malformed JSON arguments: {err}; raw={str(args_str)[:400]}"
        result.append(
            {
                "id": getattr(call, "id", ""),
                "name": getattr(fn, "name", "") if fn else "",
                "arguments": parsed_args,
                "raw_arguments": args_str if isinstance(args_str, str) else json.dumps(args_str),
                "parse_error": parse_error,
            }
        )
    return result


class ModelDispatcher:
    """Cross-cutting dispatcher managing VNPT model quirks, retries, pacing, latency, and ATIF logging."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        default_model_id: str | None,
        governor: BudgetAndTimeGovernor,
        context: AgentContext | None = None,
        trajectory: Any | None = None,
        models_env: str | None = None,
        client: Any | None = None,
    ) -> None:
        if not str(base_url or "").strip():
            raise ValueError("ModelDispatcher requires a non-empty base_url.")
        if not str(api_key or "").strip():
            raise ValueError("ModelDispatcher requires a non-empty api_key.")
        self.base_url = base_url
        self.default_model_id = default_model_id
        self.governor = governor
        self.context = context
        self.trajectory = trajectory
        self.models, self.tier_collapse_warning = _resolve_model_map(models_env, default_model_id)
        if self.trajectory is not None and hasattr(self.trajectory, "register_secret"):
            try:
                self.trajectory.register_secret(api_key)
            except Exception:
                pass
        self._client = client or openai.AsyncOpenAI(
            base_url=base_url,
            api_key=api_key,
            timeout=150.0,
            max_retries=0,
        )

    def resolve_model(self, tier: str) -> str:
        return self.models.get(tier) or self.default_model_id or tier

    def _log_system_retry(self, reason: str, *, attempt: int, sleep_ms: int = 0, detail: str = "") -> None:
        if self.trajectory is None or not hasattr(self.trajectory, "add_message_step"):
            return
        try:
            msg = f"Gateway retry ({reason}, attempt={attempt}, sleep_ms={sleep_ms})"
            if detail:
                msg += f": {detail[:300]}"
            self.trajectory.add_message_step(
                source="system",
                message=msg,
                extra={
                    "stage": "gateway_retry",
                    "operational": {
                        "retry_reason": reason,
                        "attempt": attempt,
                        "retry_sleep_ms": sleep_ms,
                    },
                },
            )
        except Exception:
            pass

    def build_request_kwargs(
        self,
        *,
        tier: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        require_tool: bool = False,
        tool_choice: Any | None = None,
        enable_thinking: bool = False,
        reasoning_effort: str | None = None,
        max_tokens: int = 4096,
        temperature: float | None = None,
        response_format: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> tuple[dict[str, Any], str | None, bool]:
        """Build gateway-compliant Chat Completions kwargs keyed on the resolved model_id."""
        if tier not in ("v-flash", "v-swift", "v-pro"):
            tier = "v-pro"
        model_id = self.resolve_model(tier)
        kwargs: dict[str, Any] = {
            "model": model_id,
            "messages": messages,
            "stream": False,
        }

        effective_reasoning: str | None = None
        thinking_active = False
        if _is_pro_model(model_id):
            if reasoning_effort not in VALID_PRO_EFFORTS:
                raise ValueError(
                    f"Invalid reasoning_effort={reasoning_effort!r} for model {model_id!r}; "
                    f"allowed: {VALID_PRO_EFFORTS}"
                )
            if reasoning_effort is not None:
                kwargs["reasoning_effort"] = reasoning_effort
                effective_reasoning = reasoning_effort
                thinking_active = True
            kwargs.pop("extra_body", None)
        else:
            kwargs.pop("reasoning_effort", None)
            if enable_thinking:
                kwargs["extra_body"] = {"chat_template_kwargs": {"enable_thinking": True}}
                thinking_active = True

        # Accuracy-first max_tokens floors so reasoning + large write_file(/tmp/work/solver.py)
        # calls NEVER truncate mid-JSON (a ceiling costs 0 extra tokens on short replies).
        if _is_pro_model(model_id) and effective_reasoning == "xhigh":
            effective_max_tokens = max(max_tokens, 20480)
        elif _is_pro_model(model_id) and effective_reasoning == "medium":
            effective_max_tokens = max(max_tokens, 16384)
        elif _is_pro_model(model_id) and effective_reasoning == "low":
            effective_max_tokens = max(max_tokens, 12288)
        elif thinking_active:
            effective_max_tokens = max(max_tokens, 4096)
        else:
            effective_max_tokens = max_tokens
        kwargs["max_tokens"] = effective_max_tokens

        if temperature is None:
            if thinking_active:
                kwargs["temperature"] = 1.0
                kwargs["top_p"] = 0.95
            else:
                kwargs["temperature"] = 0.2
                kwargs["top_p"] = 1.0
        else:
            kwargs["temperature"] = temperature
            kwargs["top_p"] = 0.95 if thinking_active else 1.0

        if tools:
            kwargs["tools"] = tools
            if tool_choice is not None:
                kwargs["tool_choice"] = tool_choice
            elif tier == "v-flash" and require_tool:
                kwargs["tool_choice"] = "required"
            else:
                kwargs["tool_choice"] = "auto"

        if response_format is not None:
            kwargs["response_format"] = response_format

        if timeout is not None:
            raw_timeout = float(timeout)
        else:
            try:
                raw_timeout = float(self.governor.request_timeout_sec(effective_reasoning))
            except TypeError:
                raw_timeout = float(self.governor.request_timeout_sec())
        # Never let a single API call hang past Harbor's hard trial wall-clock cutoff.
        rem_cap = max(15.0, self.governor.remaining_sec() - 12.0)
        kwargs["timeout"] = min(raw_timeout, rem_cap)
        return kwargs, effective_reasoning, thinking_active

    async def complete(
        self,
        *,
        tier: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        require_tool: bool = False,
        tool_choice: Any | None = None,
        enable_thinking: bool = False,
        reasoning_effort: str | None = None,
        max_tokens: int = 4096,
        temperature: float | None = None,
        response_format: dict[str, Any] | None = None,
        log_subcall_stage: str | None = None,
        parent_step_id: int | None = None,
        parent_tool_call_id: str | None = None,
    ) -> DispatchResult:
        """Execute a Chat Completions request with validation, retries, concurrency pacing, and full ATIF parity."""
        _validate_messages(messages)

        cur_max_tokens = max_tokens
        cur_enable_thinking = enable_thinking
        cur_reasoning_effort = reasoning_effort
        cur_temperature = temperature
        sampling_fallback_used = False
        truncation_retries = 0
        infra_attempts = 0
        max_infra_attempts = 3
        total_llm_ms = 0
        total_retry_sleep_ms = 0

        async def _sleep_and_record(wait_s: float, reason: str, attempt: int, detail: str = "") -> None:
            nonlocal total_retry_sleep_ms
            ms = int(round(max(0.0, wait_s) * 1000.0))
            total_retry_sleep_ms += ms
            self.governor.total_retry_sleep_ms += ms
            self.governor.retry_count += 1
            self._log_system_retry(reason, attempt=attempt, sleep_ms=ms, detail=detail)
            await asyncio.sleep(wait_s)

        while True:
            kwargs, eff_reasoning, thinking_active = self.build_request_kwargs(
                tier=tier,
                messages=messages,
                tools=tools,
                require_tool=require_tool,
                tool_choice=tool_choice,
                enable_thinking=cur_enable_thinking,
                reasoning_effort=cur_reasoning_effort,
                max_tokens=cur_max_tokens,
                temperature=cur_temperature,
                response_format=response_format,
            )
            sampling_params = {
                "temperature": kwargs.get("temperature"),
                "top_p": kwargs.get("top_p"),
                "max_tokens": kwargs.get("max_tokens"),
                "thinking_active": thinking_active,
                "reasoning_effort": eff_reasoning,
            }
            t0 = time.monotonic()
            sem = _get_tier_semaphore(tier)
            try:
                async with sem:
                    if self._client is not None and not isinstance(self._client, type):
                        # Only pace real network clients (skip tiny mock delays in unit tests when base_url is example.invalid).
                        if "example.invalid" not in self.base_url:
                            est_req_tok = max(1_000, len(json.dumps(messages, ensure_ascii=False)) // 3)
                            await _pace_tier_launch(tier, estimated_tokens=est_req_tok)
                    response = await self._client.chat.completions.create(**kwargs)
            except openai.BadRequestError as exc:
                msg = _extract_error_message(exc).lower()
                if any(marker in msg for marker in _CONTEXT_OVERFLOW_MARKERS):
                    raise ContextOverflowError(_extract_error_message(exc)) from exc
                if not sampling_fallback_used and ("temperature" in msg or "top_p" in msg):
                    sampling_fallback_used = True
                    cur_temperature = 1.0 if thinking_active else 0.7
                    self.governor.retry_count += 1
                    self._log_system_retry("sampling_fallback_400", attempt=1, detail=msg)
                    continue
                raise
            except openai.InternalServerError as exc:
                msg = _extract_error_message(exc).lower()
                if not sampling_fallback_used and ("temperature" in msg or "top_p" in msg):
                    sampling_fallback_used = True
                    cur_temperature = 1.0 if thinking_active else 0.7
                    self.governor.retry_count += 1
                    self._log_system_retry("sampling_fallback_500", attempt=1, detail=msg)
                    continue
                if any(marker in msg for marker in _PARAM_ERROR_MARKERS):
                    raise ValueError(f"Gateway 500 parameter error: {_extract_error_message(exc)}") from exc
                infra_attempts += 1
                if infra_attempts < 2 and self.governor.remaining_sec() > 45.0:
                    await _sleep_and_record(random.uniform(1.0, 2.5), "http_500", infra_attempts, msg)
                    continue
                raise
            except openai.RateLimitError as exc:
                msg = _extract_error_message(exc).lower()
                if any(marker in msg for marker in _PERMANENT_QUOTA_MARKERS):
                    raise BudgetExceededError(_extract_error_message(exc)) from exc
                infra_attempts += 1
                if infra_attempts < 6 and self.governor.remaining_sec() > 45.0:
                    retry_after = 0.0
                    resp = getattr(exc, "response", None)
                    hdrs = getattr(resp, "headers", None) if resp is not None else None
                    if hdrs:
                        raw_ra = hdrs.get("retry-after") or hdrs.get("Retry-After")
                        if raw_ra:
                            try:
                                retry_after = min(30.0, max(1.0, float(raw_ra)))
                            except ValueError:
                                retry_after = 0.0
                    wait_s = retry_after or min(24.0, (3.5 * infra_attempts) + random.uniform(0.5, 2.5))
                    wait_s = min(wait_s, max(1.0, self.governor.remaining_sec() - 35.0))
                    if "example.invalid" not in self.base_url:
                        _record_tier_cooldown(tier, wait_s)
                    await _sleep_and_record(wait_s, "rate_limit_429", infra_attempts, msg)
                    continue
                raise
            except openai.APITimeoutError as exc:
                infra_attempts += 1
                # If xhigh/medium timed out once, step down reasoning effort on retry so we don't repeat a 120s timeout.
                if cur_reasoning_effort == "xhigh":
                    cur_reasoning_effort = "medium"
                elif cur_reasoning_effort == "medium" and infra_attempts >= 2:
                    cur_reasoning_effort = "low"
                if infra_attempts < max_infra_attempts and self.governor.remaining_sec() > 45.0:
                    await _sleep_and_record(random.uniform(1.5, 3.0) * infra_attempts, "timeout", infra_attempts, str(exc))
                    continue
                raise openai.APIConnectionError(request=exc.request) from exc
            except openai.APIConnectionError as exc:
                infra_attempts += 1
                if infra_attempts < max_infra_attempts and self.governor.remaining_sec() > 45.0:
                    await _sleep_and_record(random.uniform(1.5, 3.0) * infra_attempts, "connection_error", infra_attempts, str(exc))
                    continue
                raise
            except openai.APIStatusError as exc:
                if getattr(exc, "status_code", None) == 503:
                    infra_attempts += 1
                    if infra_attempts < max_infra_attempts and self.governor.remaining_sec() > 45.0:
                        await _sleep_and_record(
                            random.uniform(2.0, 5.0) * infra_attempts,
                            "http_503",
                            infra_attempts,
                            _extract_error_message(exc),
                        )
                        continue
                    raise ServiceUnavailableError(_extract_error_message(exc)) from exc
                raise

            attempt_llm_ms = int(round((time.monotonic() - t0) * 1000.0))
            total_llm_ms += attempt_llm_ms
            self.governor.total_llm_ms += attempt_llm_ms

            choice = response.choices[0]
            msg = choice.message
            content = getattr(msg, "content", None) or ""
            reasoning_content = getattr(msg, "reasoning_content", None)
            finish_reason = getattr(choice, "finish_reason", None) or "stop"
            tool_calls = _parse_tool_calls(msg)
            response_id = str(getattr(response, "id", "") or "")
            model_used = str(getattr(response, "model", None) or kwargs["model"])

            usage = getattr(response, "usage", None)
            prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0) if usage else 0
            completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0) if usage else 0
            cached_tokens = 0
            if usage is not None:
                details = getattr(usage, "prompt_tokens_details", None)
                if details is not None:
                    cached_tokens = int(getattr(details, "cached_tokens", 0) or 0)

            self.governor.record_usage(model_used, prompt_tokens, completion_tokens, cached_tokens)
            if "example.invalid" not in self.base_url:
                _record_tier_tokens(tier, prompt_tokens + completion_tokens)
            if log_subcall_stage:
                self.governor.record_stage_usage(log_subcall_stage, prompt_tokens, completion_tokens, cached_tokens)
            self.governor.sync_context(self.context)

            retry_reason: str | None = None
            next_max_tokens = cur_max_tokens
            next_enable_thinking = cur_enable_thinking
            next_reasoning_effort = cur_reasoning_effort
            next_temperature = cur_temperature

            def _has_truncated_tool_args(tcs: list[dict[str, Any]]) -> bool:
                for tc in tcs:
                    if tc.get("parse_error"):
                        return True
                    fn = tc.get("name")
                    a = tc.get("arguments") or {}
                    if fn == "write_file" and not str(a.get("content") or "").strip():
                        return True
                    if fn == "run_shell" and not str(a.get("command") or "").strip():
                        return True
                return False

            if (
                (finish_reason == "length" or (completion_tokens >= int(kwargs["max_tokens"]) - 16))
                and tool_calls
                and _has_truncated_tool_args(tool_calls)
                and truncation_retries < 1
                and self.governor.remaining_sec() > 45.0
            ):
                retry_reason = "truncated_tool_json"
                next_max_tokens = min(24576, max(int(kwargs["max_tokens"]) + 8192, 20480))
            elif (
                finish_reason == "length"
                and not content.strip()
                and not tool_calls
                and thinking_active
                and truncation_retries < 2
                and self.governor.remaining_sec() > 45.0
            ):
                if truncation_retries == 0 and int(kwargs["max_tokens"]) < 24576:
                    retry_reason = "truncated_thinking_expand"
                    next_max_tokens = 24576
                elif _is_pro_model(model_used) and cur_reasoning_effort in ("xhigh", "medium"):
                    retry_reason = "truncated_thinking_stepdown"
                    next_reasoning_effort = "medium" if cur_reasoning_effort == "xhigh" else "low"
                    next_max_tokens = 12288
                else:
                    retry_reason = "truncated_thinking_disable"
                    next_enable_thinking = False
                    next_reasoning_effort = None
                    next_max_tokens = 4096
                    next_temperature = None

            will_discard = retry_reason is not None

            if self.trajectory is not None and (log_subcall_stage or will_discard):
                step_stage = log_subcall_stage or "main_truncation_retry"
                try:
                    self.trajectory.record_subcall_step(
                        stage=step_stage,
                        model_name=model_used,
                        response_id=response_id,
                        message=content or f"[{step_stage} tool_calls={len(tool_calls)}]",
                        reasoning_content=reasoning_content,
                        reasoning_effort=eff_reasoning,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        cached_tokens=cached_tokens,
                        parent_step_id=parent_step_id,
                        parent_tool_call_id=parent_tool_call_id,
                        cognitive={"discarded": will_discard, "retry_reason": retry_reason} if will_discard else {"discarded": False},
                        operational={
                            "finish_reason": finish_reason,
                            "llm_latency_ms": attempt_llm_ms,
                            "sampling_params": sampling_params,
                        },
                        extra={"finish_reason": finish_reason},
                    )
                except Exception:
                    pass

            if will_discard and retry_reason is not None:
                truncation_retries += 1
                self.governor.retry_count += 1
                self._log_system_retry(retry_reason, attempt=truncation_retries, detail=f"finish_reason={finish_reason}")
                cur_max_tokens = next_max_tokens
                cur_enable_thinking = next_enable_thinking
                cur_reasoning_effort = next_reasoning_effort
                cur_temperature = next_temperature
                continue

            if hasattr(msg, "model_dump"):
                raw_dict = msg.model_dump(exclude_none=True)
            else:
                raw_dict = {"role": "assistant", "content": content}
                if tool_calls:
                    raw_dict["tool_calls"] = [
                        {
                            "id": tc["id"],
                            "type": "function",
                            "function": {"name": tc["name"], "arguments": tc["raw_arguments"]},
                        }
                        for tc in tool_calls
                    ]
            raw_dict.pop("reasoning_content", None)

            return DispatchResult(
                content=content,
                reasoning_content=reasoning_content,
                tool_calls=tool_calls,
                finish_reason=finish_reason,
                response_id=response_id,
                model=model_used,
                tier=tier,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cached_tokens=cached_tokens,
                reasoning_effort=eff_reasoning,
                llm_latency_ms=total_llm_ms,
                retry_sleep_ms=total_retry_sleep_ms,
                sampling_params=sampling_params,
                raw_message_dict=raw_dict,
            )

    async def close(self) -> None:
        close_fn = getattr(self._client, "close", None)
        if close_fn is not None:
            result = close_fn()
            if asyncio.iscoroutine(result):
                await result
