"""Budget, wall-clock phase, token quota, and telemetry governor for a single Track 2 v6 trial."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable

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

    def to_dict(self) -> dict[str, int]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "cached_tokens": self.cached_tokens,
            "total_tokens": self.total_tokens,
            "calls": self.calls,
        }


@dataclass
class BudgetAndTimeGovernor:
    """Enforces wall-clock phases, retry/audit budgets, generous accuracy-first token limits, and telemetry."""

    timeout_sec: float = 600.0
    max_gate_retries: int = 2
    max_ground_retries: int = 3
    max_loop_escalations: int = 3
    max_main_loop_pro_rescues: int = 60  # Legacy telemetry field; v6 is Pro-First.
    max_xhigh_escalations: int = 2
    max_tokens_budget: int = 1_200_000  # Accuracy-first cap; soft warn at 75% (900K).
    max_gui_critic_calls: int = 24
    clock: Callable[[], float] = time.monotonic

    start_ts: float = field(default=0.0)
    gate_retries: int = 0
    ground_retries: int = 0
    loop_escalations_used: int = 0
    pro_rescue_turns: int = 0
    xhigh_escalations_used: int = 0
    gui_critic_calls: int = 0
    usage_by_model: dict[str, TokenStats] = field(default_factory=dict)
    usage_by_stage: dict[str, TokenStats] = field(default_factory=dict)
    stage_latencies: dict[str, float] = field(default_factory=dict)
    cache_hits: int = 0
    dedup_hits: int = 0
    total_llm_ms: int = 0
    total_tool_ms: int = 0
    total_retry_sleep_ms: int = 0
    retry_count: int = 0
    overflow_count: int = 0
    livelock_count: int = 0
    guard_block_count: int = 0
    tool_error_count: int = 0
    gui_noop_clicks: int = 0
    s1_mask_count: int = 0
    s1_reclaimed_tokens: int = 0
    s2_compact_count: int = 0
    s3_guard_count: int = 0
    inspect_image_escalations: int = 0
    wall_clock_triggered: bool = False
    wall_clock_events: list[dict[str, Any]] = field(default_factory=list)
    termination_reason: str = ""
    rollout_config: dict[str, Any] = field(default_factory=dict)
    decision_events: list[dict[str, Any]] = field(default_factory=list)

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
        if elapsed >= 575.0 * scale:
            return "EMERGENCY_FLUSH"
        if elapsed >= 540.0 * scale:
            return "FINALIZE"
        if elapsed >= 420.0 * scale:
            return "CONVERGE"
        return "NORMAL"

    def can_retry_gate(self) -> bool:
        return self.gate_retries < self.max_gate_retries and self.remaining_sec() >= 45.0

    def can_retry_ground(self) -> bool:
        return self.ground_retries < self.max_ground_retries and self.remaining_sec() >= 50.0

    def can_escalate_loop(self) -> bool:
        return self.loop_escalations_used < self.max_loop_escalations and self.remaining_sec() >= 75.0

    def can_pro_rescue(self) -> bool:
        return self.pro_rescue_turns < self.max_main_loop_pro_rescues and self.remaining_sec() >= 45.0

    def can_escalate_xhigh(self) -> bool:
        return self.xhigh_escalations_used < self.max_xhigh_escalations and self.remaining_sec() >= 140.0

    def can_call_gui_critic(self) -> bool:
        return self.gui_critic_calls < self.max_gui_critic_calls and self.remaining_sec() >= 18.0

    def consume_gate_retry(self) -> None:
        self.gate_retries += 1

    def consume_ground_retry(self) -> None:
        self.ground_retries += 1

    def consume_loop_escalation(self) -> None:
        self.loop_escalations_used += 1

    def consume_pro_rescue(self) -> None:
        self.pro_rescue_turns += 1

    def consume_xhigh_escalation(self) -> None:
        self.xhigh_escalations_used += 1

    def consume_gui_critic_call(self) -> None:
        self.gui_critic_calls += 1

    def request_timeout_sec(self, reasoning_effort: str | None = None) -> float:
        rem = max(15.0, self.remaining_sec() - 15.0)
        if reasoning_effort == "xhigh":
            return min(150.0, rem)
        if reasoning_effort == "medium":
            return min(120.0, rem)
        return min(90.0, rem)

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

    def record_stage_usage(
        self,
        stage: str,
        prompt_tokens: int,
        completion_tokens: int,
        cached_tokens: int = 0,
    ) -> None:
        stats = self.usage_by_stage.setdefault(stage, TokenStats())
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

    def record_stage_latency(self, stage: str, sec: float) -> None:
        self.stage_latencies[stage] = round(self.stage_latencies.get(stage, 0.0) + max(0.0, float(sec)), 3)

    def record_wall_clock_event(self, event: str, detail: str = "") -> None:
        self.wall_clock_triggered = True
        entry: dict[str, Any] = {
            "event": str(event),
            "phase": self.phase(),
            "elapsed_sec": round(self.elapsed_sec(), 1),
        }
        if detail:
            entry["detail"] = str(detail)[:200]
        self.wall_clock_events.append(entry)
        if len(self.wall_clock_events) > 30:
            self.wall_clock_events = self.wall_clock_events[-30:]

    def record_decision(self, kind: str, payload: dict[str, Any]) -> None:
        """Record a bounded decision-model telemetry event (initial route, recovery, escalation)."""
        event: dict[str, Any] = {
            "kind": str(kind),
            "elapsed_sec": round(self.elapsed_sec(), 1),
            "phase": self.phase(),
        }
        event.update(payload)
        self.decision_events.append(event)
        if len(self.decision_events) > 30:
            self.decision_events = self.decision_events[-30:]

    def cache_hit_ratio(self) -> float:
        return round(self.total_cached_tokens() / max(1, self.total_prompt_tokens()), 4)

    def token_soft_warn(self) -> bool:
        return self.total_tokens() >= int(self.max_tokens_budget * 0.75)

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
        if getattr(context, "metadata", None) is None:
            context.metadata = {}
        if isinstance(context.metadata, dict):
            context.metadata["vnpt_telemetry"] = self.status_dict()

    def status_dict(self) -> dict[str, object]:
        return {
            "phase": self.phase(),
            "elapsed_sec": round(self.elapsed_sec(), 1),
            "remaining_sec": round(self.remaining_sec(), 1),
            "gate_retries": f"{self.gate_retries}/{self.max_gate_retries}",
            "ground_retries": f"{self.ground_retries}/{self.max_ground_retries}",
            "loop_escalations": f"{self.loop_escalations_used}/{self.max_loop_escalations}",
            "xhigh_escalations": f"{self.xhigh_escalations_used}/{self.max_xhigh_escalations}",
            "gui_critic_calls": f"{self.gui_critic_calls}/{self.max_gui_critic_calls}",
            "total_tokens": self.total_tokens(),
            "max_tokens_budget": self.max_tokens_budget,
            "token_soft_warn": self.token_soft_warn(),
            "token_budget_exceeded": self.token_budget_exceeded(),
            "cached_tokens": self.total_cached_tokens(),
            "cache_hit_ratio": self.cache_hit_ratio(),
            "cache_hits": self.cache_hits,
            "dedup_hits": self.dedup_hits,
            "usage_by_stage": {k: v.to_dict() for k, v in self.usage_by_stage.items()},
            "stage_latencies": dict(self.stage_latencies),
            "total_llm_ms": self.total_llm_ms,
            "total_tool_ms": self.total_tool_ms,
            "total_retry_sleep_ms": self.total_retry_sleep_ms,
            "retry_count": self.retry_count,
            "overflow_count": self.overflow_count,
            "livelock_count": self.livelock_count,
            "guard_block_count": self.guard_block_count,
            "tool_error_count": self.tool_error_count,
            "gui_noop_clicks": self.gui_noop_clicks,
            "s1_mask_count": self.s1_mask_count,
            "s1_reclaimed_tokens": self.s1_reclaimed_tokens,
            "s2_compact_count": self.s2_compact_count,
            "s3_guard_count": self.s3_guard_count,
            "inspect_image_escalations": self.inspect_image_escalations,
            "wall_clock_triggered": self.wall_clock_triggered,
            "wall_clock_events": list(self.wall_clock_events[-10:]),
            "termination_reason": self.termination_reason,
            "rollout_config": dict(self.rollout_config),
            "decision_count": len(self.decision_events),
            "decisions": list(self.decision_events[-10:]),
        }
