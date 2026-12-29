"""AsyncOpenAI 3-model dispatcher tailored to the VNPT AI Hackathon 2026 gateway (v6.0)."""

from __future__ import annotations

import asyncio
import json
import os
import random
import time
from dataclasses import dataclass, field
from typing import Any

import httpx
import openai
from harbor.models.agent.context import AgentContext

from .budget import BudgetAndTimeGovernor
from .memory import estimate_prompt_tokens
from .rate_limiter import RateLimiter, detect_profile, estimate_request_tokens, get_limiter

VALID_PRO_EFFORTS = (None, "low", "medium", "xhigh")

# Stop retrying this long before the trial's hard cutoff, so staged work can still be saved.
_DEADLINE_RESERVE_SEC = 15.0
_MAX_SERVER_ERROR_ATTEMPTS = 6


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


def _server_backoff_sec(attempt: int) -> float:
    return min(15.0, 1.5 * 2 ** max(0, attempt - 1)) + random.uniform(0.0, 1.0)


def _retry_after_sec(exc: Exception) -> float:
    headers = getattr(getattr(exc, "response", None), "headers", None) or {}
    try:
        return max(0.0, float(headers.get("retry-after") or 0.0))
    except (TypeError, ValueError):
        return 0.0


def _local_rate_limit_error(base_url: str) -> openai.RateLimitError:
    """Same type as a gateway 429, raised when no quota slot opens before the trial deadline."""
    request = httpx.Request("POST", f"{base_url.rstrip('/')}/chat/completions")
    exc = openai.RateLimitError(
        "No quota slot available before the trial deadline", response=httpx.Response(429, request=request), body=None
    )
    exc.is_local = True  # type: ignore[attr-defined]
    return exc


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
        limiter: RateLimiter | None = None,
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
        self.limiter = limiter or get_limiter(detect_profile())
        # Unit tests use the reserved `.invalid` host and must not wait on real quotas.
        self._limit_requests = limiter is not None or "example.invalid" not in str(base_url)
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
        rem_cap = max(10.0, self.governor.remaining_sec() - _DEADLINE_RESERVE_SEC)
        kwargs["timeout"] = min(raw_timeout, rem_cap)
        return kwargs, effective_reasoning, thinking_active

    async def _create(self, kwargs: dict[str, Any]) -> Any:
        """The client's timeout restarts with every byte received, so a slow answer needs a limit on the whole call too."""
        try:
            return await asyncio.wait_for(self._client.chat.completions.create(**kwargs), timeout=float(kwargs["timeout"]) + 2.0)
        except asyncio.TimeoutError as exc:
            raise openai.APITimeoutError(request=httpx.Request("POST", self.base_url)) from exc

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
        timeout: float | None = None,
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
        total_llm_ms = 0
        total_retry_sleep_ms = 0

        def _seconds_left() -> float:
            return self.governor.remaining_sec() - _DEADLINE_RESERVE_SEC

        async def _wait_before_retry(wait_s: float, reason: str, detail: str, exc: Exception) -> None:
            """Sleep and retry, or re-raise when the wait would not leave time for another call."""
            nonlocal total_retry_sleep_ms, infra_attempts
            infra_attempts += 1
            if wait_s >= _seconds_left():
                raise exc
            ms = int(round(max(0.0, wait_s) * 1000.0))
            total_retry_sleep_ms += ms
            self.governor.total_retry_sleep_ms += ms
            self.governor.retry_count += 1
            self._log_system_retry(reason, attempt=infra_attempts, sleep_ms=ms, detail=detail)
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
                timeout=timeout,
            )
            sampling_params = {
                "temperature": kwargs.get("temperature"),
                "top_p": kwargs.get("top_p"),
                "max_tokens": kwargs.get("max_tokens"),
                "thinking_active": thinking_active,
                "reasoning_effort": eff_reasoning,
            }
            reservation: str | None = None
            try:
                async with self.limiter.slot():
                    if self._limit_requests:
                        estimate = estimate_request_tokens(
                            estimate_prompt_tokens(messages, tools=tools, max_tokens=0), int(kwargs["max_tokens"])
                        )
                        reservation, waited = await self.limiter.reserve(
                            estimate, max_wait=max(0.0, _seconds_left()), tier=tier
                        )
                        self.governor.total_pacing_wait_ms += int(waited * 1000.0)
                        if reservation is None:
                            raise _local_rate_limit_error(self.base_url)
                        kwargs["timeout"] = min(kwargs["timeout"], max(10.0, _seconds_left()))
                    t0 = time.monotonic()
                    response = await self._create(kwargs)
            except openai.BadRequestError as exc:
                self.limiter.settle(reservation, 0)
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
                self.limiter.settle(reservation, 0)
                msg = _extract_error_message(exc).lower()
                if not sampling_fallback_used and ("temperature" in msg or "top_p" in msg):
                    sampling_fallback_used = True
                    cur_temperature = 1.0 if thinking_active else 0.7
                    self.governor.retry_count += 1
                    self._log_system_retry("sampling_fallback_500", attempt=1, detail=msg)
                    continue
                status = int(getattr(exc, "status_code", 500) or 500)
                if status == 500 and any(marker in msg for marker in _PARAM_ERROR_MARKERS):
                    raise ValueError(f"Gateway 500 parameter error: {_extract_error_message(exc)}") from exc
                final: Exception = ServiceUnavailableError(_extract_error_message(exc)) if status == 503 else exc
                if infra_attempts + 1 >= _MAX_SERVER_ERROR_ATTEMPTS and status != 503:
                    raise
                await _wait_before_retry(_server_backoff_sec(infra_attempts + 1), f"http_{status}", msg, final)
                continue
            except openai.RateLimitError as exc:
                self.limiter.settle(reservation, 0)
                if getattr(exc, "is_local", False):
                    raise
                msg = _extract_error_message(exc).lower()
                if any(marker in msg for marker in _PERMANENT_QUOTA_MARKERS):
                    raise BudgetExceededError(_extract_error_message(exc)) from exc
                self.governor.rate_limit_errors += 1
                wait_s = self.limiter.backoff_seconds(infra_attempts + 1, _retry_after_sec(exc))
                if self._limit_requests:
                    self.limiter.block(wait_s, tier=tier)
                await _wait_before_retry(wait_s, "rate_limit_429", msg, exc)
                continue
            except openai.APIConnectionError as exc:  # includes APITimeoutError
                self.limiter.settle(reservation, 0)
                is_timeout = isinstance(exc, openai.APITimeoutError)
                if is_timeout:
                    # Do not repeat a request that already ran for its full timeout at the same effort.
                    cur_reasoning_effort = {"xhigh": "medium", "medium": "low"}.get(
                        cur_reasoning_effort or "", cur_reasoning_effort
                    )
                final = openai.APIConnectionError(request=exc.request) if is_timeout else exc
                await _wait_before_retry(
                    _server_backoff_sec(infra_attempts + 1), "timeout" if is_timeout else "connection_error", str(exc), final
                )
                continue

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

            self.limiter.settle(reservation, prompt_tokens + completion_tokens)
            self.governor.record_usage(model_used, prompt_tokens, completion_tokens, cached_tokens)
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
