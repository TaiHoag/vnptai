"""Budget, wall-clock phase, and bounded retry governor for a single Track 2 trial."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

from harbor.models.agent.context import AgentContext, ModelUsage

Phase = str  # "NORMAL" | "CONVERGE" | "FINALIZE" | "EMERGENCY_FLUSH"


@dataclass
class TokenStats:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    calls: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass
class BudgetAndTimeGovernor:
    """Enforces 600s wall-clock phases, retry budgets, and token usage accounting."""

    timeout_sec: float = 600.0
    max_gate_retries: int = 2
    max_ground_retries: int = 2
    max_repair_retries: int = 2
    max_tokens_budget: int = 1_500_000
    clock: Callable[[], float] = time.monotonic

    start_ts: float = field(default=0.0)
    gate_retries: int = 0
    ground_retries: int = 0
    repair_retries: int = 0
    usage_by_model: dict[str, TokenStats] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.start_ts == 0.0:
            self.start_ts = self.clock()

    def elapsed_sec(self) -> float:
        return max(0.0, self.clock() - self.start_ts)

    def remaining_sec(self) -> float:
        return max(0.0, self.timeout_sec - self.elapsed_sec())

    def phase(self) -> Phase:
        """Compute current execution phase based on elapsed wall-clock time."""
        elapsed = self.elapsed_sec()
        scale = self.timeout_sec / 600.0 if self.timeout_sec > 0 else 1.0
        if elapsed >= 570.0 * scale:
            return "EMERGENCY_FLUSH"
        if elapsed >= 510.0 * scale:
            return "FINALIZE"
        if elapsed >= 420.0 * scale:
            return "CONVERGE"
        return "NORMAL"

    def can_retry_gate(self) -> bool:
        return self.gate_retries < self.max_gate_retries and self.remaining_sec() >= 90.0

    def can_retry_ground(self) -> bool:
        return self.ground_retries < self.max_ground_retries and self.remaining_sec() >= 60.0

    def can_retry_repair(self) -> bool:
        return self.repair_retries < self.max_repair_retries and self.remaining_sec() >= 45.0

    def consume_gate_retry(self) -> None:
        self.gate_retries += 1

    def consume_ground_retry(self) -> None:
        self.ground_retries += 1

    def consume_repair_retry(self) -> None:
        self.repair_retries += 1

    def request_timeout_sec(self) -> float:
        return min(90.0, max(15.0, self.remaining_sec() - 15.0))

    def record_usage(
        self,
        model_id: str,
        prompt_tokens: int,
        completion_tokens: int,
        cached_tokens: int = 0,
    ) -> None:
        stats = self.usage_by_model.setdefault(model_id, TokenStats())
        stats.prompt_tokens += max(0, int(prompt_tokens or 0))
        stats.completion_tokens += max(0, int(completion_tokens or 0))
        stats.cached_tokens += max(0, int(cached_tokens or 0))
        stats.calls += 1

    def total_prompt_tokens(self) -> int:
        return sum(s.prompt_tokens for s in self.usage_by_model.values())

    def total_completion_tokens(self) -> int:
        return sum(s.completion_tokens for s in self.usage_by_model.values())

    def total_cached_tokens(self) -> int:
        return sum(s.cached_tokens for s in self.usage_by_model.values())

    def total_tokens(self) -> int:
        return self.total_prompt_tokens() + self.total_completion_tokens()

    def token_budget_exceeded(self) -> bool:
        return self.total_tokens() >= self.max_tokens_budget

    def sync_context(self, context: AgentContext | None) -> None:
        if context is None:
            return
        context.n_input_tokens = self.total_prompt_tokens()
        context.n_output_tokens = self.total_completion_tokens()
        context.n_cache_tokens = self.total_cached_tokens()
        context.model_usage = {
            model_id: ModelUsage(
                n_input_tokens=s.prompt_tokens,
                n_cache_tokens=s.cached_tokens,
                n_output_tokens=s.completion_tokens,
            )
            for model_id, s in self.usage_by_model.items()
        }

    def status_dict(self) -> dict[str, object]:
        return {
            "phase": self.phase(),
            "elapsed_sec": round(self.elapsed_sec(), 1),
            "remaining_sec": round(self.remaining_sec(), 1),
            "gate_retries": f"{self.gate_retries}/{self.max_gate_retries}",
            "ground_retries": f"{self.ground_retries}/{self.max_ground_retries}",
            "repair_retries": f"{self.repair_retries}/{self.max_repair_retries}",
            "total_tokens": self.total_tokens(),
        }
