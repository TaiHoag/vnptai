"""Multi-model router v5.0: Speed-first Swift execution + surgical Pro reasoning/audit."""

from __future__ import annotations

import asyncio
import os
import random
import time
from dataclasses import dataclass
from typing import Any

import openai
from openai import AsyncOpenAI

INFRA_RETRY_EXCEPTIONS = (
    openai.RateLimitError,
    openai.APIConnectionError,
    openai.InternalServerError,
)


@dataclass
class ModelSpec:
    short_name: str  # "v-flash", "v-swift", "v-pro"
    full_name: str
    context_limit: int


def parse_models_from_env(default_model: str | None = None) -> dict[str, ModelSpec]:
    raw = os.environ.get("VNPTAI_MODELS", "").strip()
    names = [m.strip() for m in raw.split(",") if m.strip()]
    if not names and default_model:
        names = [default_model]
    if not names:
        raise RuntimeError("VNPTAI_MODELS is empty and no default model was provided")

    specs: dict[str, ModelSpec] = {}
    for full in names:
        short = full.split("/")[-1].lower()
        ctx = 128_000 if "flash" in short else 64_000
        specs[short] = ModelSpec(short_name=short, full_name=full, context_limit=ctx)
    return specs


class ModelRouter:
    """Speed-first, high-accuracy multi-model router (v5.0):
    - GUI turns (is_gui_turn=True):
        Use fast v-swift (no thinking, max_tokens=1536 -> ~1.5-2s/click!) so 60 GUI steps
        finish in ~120s instead of timing out at 535s! Only escalate to v-pro (low) on
        consecutive errors or explicit voucher/policy reasoning turns.
    - Non-GUI tasks (CLI / BIZ):
        * Step 0 (batched recon / extract_pdfs): v-swift (no thinking, fast).
        * Step 1 (architecture & complete Python solver design): v-pro (medium).
        * Routine execution & iteration steps: v-swift (no thinking, fast ~2s/turn!).
        * Document/handwritten image reading (`has_image` when NOT gui): v-pro (medium).
        * Stuck recovery (`consecutive_errors >= 2`): v-pro (medium).
        * Final Read-Only Audit (`is_verification=True`): v-pro (medium, strict_pro=True).
    - Large context (>46K tokens): v-flash (128K context window).
    """

    def __init__(
        self,
        client: AsyncOpenAI,
        default_model: str | None = None,
    ) -> None:
        self.client = client
        self.specs = parse_models_from_env(default_model=default_model)
        self._cooldown_until: dict[str, float] = {}
        self._last_call_at: float = 0.0
        self.calls_by_model: dict[str, int] = {}

    def _resolve_short(self, preferred: str) -> str:
        if preferred in self.specs:
            return preferred
        for key in self.specs:
            if preferred in key:
                return key
        return next(iter(self.specs))

    def choose_model(
        self,
        *,
        step: int,
        est_tokens: int,
        needs_reasoning: bool = False,
        has_image: bool = False,
        is_gui_turn: bool = False,
        is_verification: bool = False,
        consecutive_errors: int = 0,
    ) -> tuple[str, bool, str | None, int]:
        """Select (short_model_name, enable_thinking, reasoning_effort, max_tokens)."""
        pro = self._resolve_short("v-pro")
        swift = self._resolve_short("v-swift")
        flash = self._resolve_short("v-flash")

        # Audit turn: lock to v-pro (medium)
        if is_verification:
            if "pro" in pro:
                return pro, True, "medium", 8192
            return swift, True, None, 6144

        # Context overflow protection: v-flash (128K)
        if est_tokens > 46_000 and "flash" in flash:
            return flash, False, None, 4096

        # GUI fast path: v-swift (no thinking, 1536 max_tokens -> ~1.5-2s/click!)
        if is_gui_turn:
            if consecutive_errors >= 2 and not self._is_cooling_down(pro) and "pro" in pro:
                return pro, True, "low", 4096
            if not self._is_cooling_down(swift):
                return swift, False, None, 1536
            if not self._is_cooling_down(flash):
                return flash, False, None, 1536
            return pro, False, None, 1536

        # Non-GUI image reading (handwritten invoices, notices): v-pro (medium)
        if has_image:
            if not self._is_cooling_down(pro) and "pro" in pro:
                return pro, True, "medium", 6144
            return swift, True, None, 4096

        # Step 1 algorithm design or stuck recovery (>=2 errors): v-pro (medium)
        if needs_reasoning or consecutive_errors >= 2:
            if not self._is_cooling_down(pro) and "pro" in pro:
                return pro, True, "medium", 8192
            if not self._is_cooling_down(swift):
                return swift, True, None, 6144
            return flash, False, None, 4096

        # Default fast execution: v-swift (no thinking -> fast & cheap!)
        if not self._is_cooling_down(swift):
            return swift, False, None, 4096
        if not self._is_cooling_down(flash):
            return flash, False, None, 4096
        return pro, True, "low", 4096

    def _is_cooling_down(self, short_name: str) -> bool:
        return time.monotonic() < self._cooldown_until.get(short_name, 0.0)

    def _mark_cooldown(self, short_name: str, seconds: float) -> None:
        self._cooldown_until[short_name] = time.monotonic() + seconds

    def _fallback_order(self, primary: str, est_tokens: int, *, strict_pro: bool = False) -> list[str]:
        if est_tokens > 52_000 and "v-flash" in self.specs:
            return [self._resolve_short("v-flash")]
        if strict_pro:
            pro = self._resolve_short("v-pro")
            swift = self._resolve_short("v-swift")
            return [pro] if pro == swift else [pro, swift]
        order = [primary]
        for candidate in ("v-swift", "v-flash", "v-pro"):
            resolved = self._resolve_short(candidate)
            if resolved not in order:
                order.append(resolved)
        for key in self.specs:
            if key not in order:
                order.append(key)
        return order

    def token_budget_for(self, short_name: str, *, is_gui_turn: bool = False) -> int:
        if is_gui_turn:
            return 16_000
        spec = self.specs[short_name]
        return 48_000 if spec.context_limit >= 128_000 else 22_000

    async def complete(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        primary_model: str,
        enable_thinking: bool = False,
        reasoning_effort: str | None = None,
        max_tokens: int = 4096,
        tool_choice: str = "auto",
        est_tokens: int = 0,
        deadline: float | None = None,
        strict_pro: bool = False,
        is_gui_turn: bool = False,
    ) -> tuple[Any, str]:
        # Gentle pacing on fast GUI turns so parallel containers stay under RPM burst limits
        if is_gui_turn and self._last_call_at > 0:
            elapsed = time.monotonic() - self._last_call_at
            if elapsed < 1.2:
                await asyncio.sleep(1.2 - elapsed)

        candidates = self._fallback_order(primary_model, est_tokens, strict_pro=strict_pro)
        last_exc: Exception | None = None
        round_backoffs = (6.0, 15.0, 30.0, 45.0)

        for attempt_round in range(len(round_backoffs)):
            for short_name in candidates:
                if deadline is not None and time.monotonic() > deadline - 15:
                    break

                if self._is_cooling_down(short_name):
                    if attempt_round == 0 and any(not self._is_cooling_down(c) for c in candidates):
                        continue
                    wait_s = min(10.0, max(0.5, self._cooldown_until[short_name] - time.monotonic()))
                    await asyncio.sleep(wait_s)

                spec = self.specs[short_name]
                use_thinking = enable_thinking
                effort = reasoning_effort if "pro" in short_name else None

                kwargs: dict[str, Any] = {
                    "model": spec.full_name,
                    "messages": messages,
                    "tools": tools,
                    "tool_choice": tool_choice,
                    "max_tokens": max_tokens,
                    "stream": False,
                }

                if "pro" in short_name:
                    if effort:
                        kwargs["reasoning_effort"] = effort
                        kwargs["max_tokens"] = max(max_tokens, 6144)
                        kwargs["temperature"] = 1.0
                        kwargs["top_p"] = 0.95
                    else:
                        kwargs["temperature"] = 0.3
                        kwargs["top_p"] = 0.8
                else:
                    if use_thinking:
                        kwargs["max_tokens"] = max(max_tokens, 6144)
                        kwargs["temperature"] = 1.0
                        kwargs["top_p"] = 0.95
                        kwargs["extra_body"] = {"chat_template_kwargs": {"enable_thinking": True}}
                    else:
                        kwargs["temperature"] = 0.2
                        kwargs["top_p"] = 0.8
                        kwargs["extra_body"] = {"chat_template_kwargs": {"enable_thinking": False}}

                try:
                    self._last_call_at = time.monotonic()
                    resp = await self.client.chat.completions.create(**kwargs)
                    self.calls_by_model[spec.full_name] = self.calls_by_model.get(spec.full_name, 0) + 1

                    msg = resp.choices[0].message if resp.choices else None
                    finish_reason = resp.choices[0].finish_reason if resp.choices else None
                    if (
                        msg is not None
                        and finish_reason == "length"
                        and not msg.content
                        and not msg.tool_calls
                        and (use_thinking or effort)
                    ):
                        kwargs.pop("reasoning_effort", None)
                        kwargs.pop("extra_body", None)
                        if "pro" not in short_name:
                            kwargs["extra_body"] = {"chat_template_kwargs": {"enable_thinking": False}}
                        kwargs["max_tokens"] = 4096
                        kwargs["temperature"] = 0.2
                        resp = await self.client.chat.completions.create(**kwargs)
                        self.calls_by_model[spec.full_name] = self.calls_by_model.get(spec.full_name, 0) + 1

                    return resp, spec.full_name

                except openai.RateLimitError as exc:
                    last_exc = exc
                    self._mark_cooldown(short_name, 10.0 + random.uniform(1.0, 4.0))
                    await asyncio.sleep(2.0 + random.uniform(0.5, 2.0))
                    continue

                except (openai.APITimeoutError, openai.APIConnectionError) as exc:
                    last_exc = exc
                    self._mark_cooldown(short_name, 5.0)
                    await asyncio.sleep(1.0 + random.uniform(0.3, 1.0))
                    continue

                except openai.BadRequestError as exc:
                    last_exc = exc
                    if "v-flash" in self.specs and short_name != self._resolve_short("v-flash"):
                        continue
                    raise

                except openai.InternalServerError as exc:
                    last_exc = exc
                    self._mark_cooldown(short_name, 6.0)
                    await asyncio.sleep(1.2 + random.uniform(0.3, 1.2))
                    continue

            if attempt_round < len(round_backoffs) - 1:
                if deadline is not None and time.monotonic() + round_backoffs[attempt_round] > deadline - 15:
                    break
                await asyncio.sleep(round_backoffs[attempt_round] + random.uniform(0.5, 2.5))

        if last_exc is not None:
            raise last_exc
        raise RuntimeError("All model candidates failed before deadline")
