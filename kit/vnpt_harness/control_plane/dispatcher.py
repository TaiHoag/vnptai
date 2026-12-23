"""AsyncOpenAI 3-model dispatcher tailored to the VNPT AI Hackathon 2026 gateway."""

from __future__ import annotations

import asyncio
import json
import os
import random
from dataclasses import dataclass, field
from typing import Any

import openai
from harbor.models.agent.context import AgentContext

from .governor import BudgetAndTimeGovernor

VALID_PRO_EFFORTS = (None, "low", "medium", "xhigh")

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
    raw_message_dict: dict[str, Any] = field(default_factory=dict)


def _extract_error_message(exc: Exception) -> str:
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err)
        return str(body)
    return str(exc)


def _resolve_model_map(models_env: str | None, default_model_id: str | None) -> dict[str, str]:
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
    return parsed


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
    """Cross-cutting dispatcher managing VNPT model quirks, retries, and usage accounting."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        default_model_id: str | None,
        governor: BudgetAndTimeGovernor,
        context: AgentContext | None = None,
        models_env: str | None = None,
        client: Any | None = None,
    ) -> None:
        self.base_url = base_url
        self.default_model_id = default_model_id
        self.governor = governor
        self.context = context
        self.models = _resolve_model_map(models_env, default_model_id)
        self._client = client or openai.AsyncOpenAI(
            base_url=base_url,
            api_key=api_key,
            timeout=90.0,
            max_retries=0,
        )

    def resolve_model(self, tier: str) -> str:
        return self.models.get(tier) or self.default_model_id or tier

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
        max_tokens: int = 2048,
        temperature: float | None = None,
        response_format: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> tuple[dict[str, Any], str | None, bool]:
        """Build gateway-compliant Chat Completions kwargs for the given model tier."""
        if tier not in ("v-flash", "v-swift", "v-pro"):
            tier = "v-swift"
        model_id = self.resolve_model(tier)
        kwargs: dict[str, Any] = {
            "model": model_id,
            "messages": messages,
            "stream": False,
        }

        effective_reasoning: str | None = None
        thinking_active = False
        if tier == "v-pro":
            if reasoning_effort not in VALID_PRO_EFFORTS:
                raise ValueError(
                    f"Invalid reasoning_effort={reasoning_effort!r} for v-pro; "
                    f"allowed: {VALID_PRO_EFFORTS}"
                )
            if reasoning_effort is not None:
                kwargs["reasoning_effort"] = reasoning_effort
                effective_reasoning = reasoning_effort
                thinking_active = True
        else:
            if enable_thinking:
                kwargs["extra_body"] = {"chat_template_kwargs": {"enable_thinking": True}}
                thinking_active = True

        effective_max_tokens = max(max_tokens, 8192) if thinking_active else max_tokens
        kwargs["max_tokens"] = effective_max_tokens

        if temperature is None:
            kwargs["temperature"] = 1.0 if thinking_active else 0.2
        else:
            kwargs["temperature"] = temperature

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
            kwargs["timeout"] = timeout
        else:
            kwargs["timeout"] = self.governor.request_timeout_sec()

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
        max_tokens: int = 2048,
        temperature: float | None = None,
        response_format: dict[str, Any] | None = None,
    ) -> DispatchResult:
        """Execute a Chat Completions request with retries, truncation recovery, and infra-error pass-through."""
        cur_max_tokens = max_tokens
        cur_enable_thinking = enable_thinking
        cur_reasoning_effort = reasoning_effort
        truncation_retries = 0
        infra_attempts = 0
        max_infra_attempts = 3  # initial + 2 bounded retries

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
                temperature=temperature,
                response_format=response_format,
                timeout=self.governor.request_timeout_sec(),
            )
            try:
                response = await self._client.chat.completions.create(**kwargs)
            except openai.BadRequestError as exc:
                msg = _extract_error_message(exc).lower()
                if any(marker in msg for marker in _CONTEXT_OVERFLOW_MARKERS):
                    raise ContextOverflowError(_extract_error_message(exc)) from exc
                raise
            except openai.InternalServerError as exc:
                msg = _extract_error_message(exc).lower()
                if any(marker in msg for marker in _PARAM_ERROR_MARKERS):
                    raise ValueError(f"Gateway 500 parameter error: {_extract_error_message(exc)}") from exc
                infra_attempts += 1
                if infra_attempts < 2 and self.governor.remaining_sec() > 45.0:
                    await asyncio.sleep(random.uniform(1.0, 2.5))
                    continue
                raise
            except openai.RateLimitError as exc:
                infra_attempts += 1
                if infra_attempts < 4 and self.governor.remaining_sec() > 60.0:
                    retry_after = 0.0
                    resp = getattr(exc, "response", None)
                    hdrs = getattr(resp, "headers", None) if resp is not None else None
                    if hdrs:
                        raw_ra = hdrs.get("retry-after") or hdrs.get("Retry-After")
                        if raw_ra:
                            try:
                                retry_after = min(45.0, max(1.0, float(raw_ra)))
                            except ValueError:
                                retry_after = 0.0
                    wait_s = retry_after or min(35.0, (8.0 * infra_attempts) + random.uniform(1.0, 4.0))
                    await asyncio.sleep(min(wait_s, max(1.0, self.governor.remaining_sec() - 45.0)))
                    continue
                raise
            except openai.APITimeoutError as exc:
                infra_attempts += 1
                if infra_attempts < max_infra_attempts and self.governor.remaining_sec() > 45.0:
                    await asyncio.sleep(random.uniform(1.5, 3.5) * infra_attempts)
                    continue
                raise openai.APIConnectionError(request=exc.request) from exc
            except openai.APIConnectionError:
                infra_attempts += 1
                if infra_attempts < max_infra_attempts and self.governor.remaining_sec() > 45.0:
                    await asyncio.sleep(random.uniform(1.5, 3.5) * infra_attempts)
                    continue
                raise
            except openai.APIStatusError as exc:
                if getattr(exc, "status_code", None) == 503:
                    infra_attempts += 1
                    if infra_attempts < max_infra_attempts and self.governor.remaining_sec() > 45.0:
                        await asyncio.sleep(random.uniform(2.0, 5.0) * infra_attempts)
                        continue
                    raise ServiceUnavailableError(_extract_error_message(exc)) from exc
                raise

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
            self.governor.sync_context(self.context)

            # Recover when thinking exhausts max_tokens leaving empty content & no tool calls.
            if (
                finish_reason == "length"
                and not content.strip()
                and not tool_calls
                and thinking_active
                and truncation_retries < 2
                and self.governor.remaining_sec() > 45.0
            ):
                truncation_retries += 1
                if truncation_retries == 1:
                    cur_max_tokens = 16384
                else:
                    cur_enable_thinking = False
                    cur_reasoning_effort = None
                    cur_max_tokens = 4096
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
                raw_message_dict=raw_dict,
            )

    async def close(self) -> None:
        close_fn = getattr(self._client, "close", None)
        if close_fn is not None:
            result = close_fn()
            if asyncio.iscoroutine(result):
                await result
