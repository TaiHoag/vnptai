"""ATIF-v1.8 incremental trajectory logger with two-phase flush, AgentTrace surfaces, and secret scrubbing."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from harbor.models.trajectories import (
    Agent,
    FinalMetrics,
    Metrics,
    Observation,
    ObservationResult,
    Step,
    ToolCall,
    Trajectory,
)

_BASE64_DATA_URI_RE = re.compile(
    r"data:image/[a-zA-Z0-9+.\-]+;base64,[A-Za-z0-9+/=\s]+",
)
_AUTH_BEARER_RE = re.compile(
    r"(Authorization\s*:\s*Bearer\s+)[^\s\"',;}\]]+",
    flags=re.I,
)
_COOKIE_TOKEN_RE = re.compile(
    r"(Cookie\s*:\s*[^\"'\r\n]*?\b(?:session|sessionid|token|auth)=)[^;\s\"',}\]]+",
    flags=re.I,
)
_MAX_OBS_CHARS = 8_000
_MAX_MSG_CHARS = 12_000
_MAX_REASONING_CHARS = 6_000


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class TrajectoryLogger:
    """Writes valid ATIF-v1.8 trajectory.json atomically with two-phase in-place step updates."""

    def __init__(
        self,
        *,
        logs_dir: Path,
        agent_name: str,
        agent_version: str,
        default_model: str | None = None,
        session_id: str | None = None,
        api_key: str | None = None,
        tool_definitions: list[dict[str, Any]] | None = None,
    ) -> None:
        self.logs_dir = Path(logs_dir)
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.logs_dir / "trajectory.json"
        self.tmp_path = self.logs_dir / "trajectory.json.tmp"
        self.agent_name = agent_name
        self.agent_version = agent_version
        self.default_model = default_model
        self.session_id = session_id
        self._secrets: list[str] = []
        if api_key:
            self.register_secret(api_key)
        self.tool_definitions = tool_definitions
        self.steps: list[Step] = []
        self._steps_by_id: dict[int, Step] = {}
        self._total_prompt = 0
        self._total_completion = 0
        self._total_cached = 0
        self.extra_final_metrics: dict[str, Any] = {}

    def register_secret(self, secret: str) -> None:
        """Register a secret token string to scrub from all trajectory fields and JSON output."""
        s = (secret or "").strip()
        if len(s) >= 4 and s not in self._secrets:
            self._secrets.append(s)

    def _scrub_secrets(self, text: str) -> str:
        text = _AUTH_BEARER_RE.sub(r"\1[REDACTED_SECRET]", text)
        text = _COOKIE_TOKEN_RE.sub(r"\1[REDACTED_SECRET]", text)
        for sec in self._secrets:
            if sec in text:
                text = text.replace(sec, "[REDACTED_SECRET]")
        return text

    def sanitize_text(self, value: Any, max_chars: int = _MAX_OBS_CHARS) -> str:
        text = "" if value is None else str(value)
        text = _BASE64_DATA_URI_RE.sub("[IMAGE_BASE64_OMITTED]", text)
        text = self._scrub_secrets(text)
        if len(text) > max_chars:
            half = max_chars // 2 - 40
            text = f"{text[:half]}\n...[TRUNCATED {len(text) - max_chars} chars]...\n{text[-half:]}"
        return text

    def _sanitize_obj(self, obj: Any) -> Any:
        if isinstance(obj, str):
            return self.sanitize_text(obj, max_chars=2_000)
        if isinstance(obj, dict):
            return {str(k): self._sanitize_obj(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self._sanitize_obj(v) for v in obj]
        return obj

    def _merge_extra(
        self,
        base: dict[str, Any],
        *,
        cognitive: dict[str, Any] | None = None,
        operational: dict[str, Any] | None = None,
        contextual: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        for name, surface in (
            ("cognitive", cognitive),
            ("operational", operational),
            ("contextual", contextual),
        ):
            if surface:
                cur = base.get(name)
                if not isinstance(cur, dict):
                    cur = {}
                cur.update(self._sanitize_obj(surface))
                base[name] = cur
        return base

    def _build_atif_calls(self, step_id: int, tool_calls: list[dict[str, Any]] | None) -> list[ToolCall] | None:
        if not tool_calls:
            return None
        out: list[ToolCall] = []
        for i, tc in enumerate(tool_calls, 1):
            fn_name = str(tc.get("name") or "unknown")
            raw_args = tc.get("arguments") or {}
            if fn_name == "write_file" and isinstance(raw_args, dict):
                sanitized_args: dict[str, Any] = {}
                for k, v in raw_args.items():
                    ks = str(k)
                    if ks == "content" and isinstance(v, str):
                        sanitized_args[ks] = self.sanitize_text(v, max_chars=16_000)
                    else:
                        sanitized_args[ks] = self._sanitize_obj(v)
            else:
                sanitized_args = self._sanitize_obj(raw_args)
            out.append(
                ToolCall(
                    tool_call_id=str(tc.get("id") or f"call_{step_id}_{i}"),
                    function_name=fn_name,
                    arguments=sanitized_args,
                )
            )
        return out

    def logs_dir_bytes(self) -> int:
        total = 0
        try:
            for root, _, files in os.walk(self.logs_dir):
                for fname in files:
                    fpath = os.path.join(root, fname)
                    try:
                        total += os.path.getsize(fpath)
                    except OSError:
                        pass
        except OSError:
            pass
        return total

    def add_message_step(
        self,
        *,
        source: Literal["system", "user"],
        message: str,
        extra: dict[str, Any] | None = None,
        flush: bool = True,
    ) -> int:
        step_id = len(self.steps) + 1
        step = Step(
            step_id=step_id,
            timestamp=_iso_now(),
            source=source,
            message=self.sanitize_text(message, max_chars=_MAX_MSG_CHARS),
            extra=self._sanitize_obj(extra) if extra else None,
        )
        self.steps.append(step)
        self._steps_by_id[step_id] = step
        if flush:
            self.flush()
        return step_id

    def begin_agent_step(
        self,
        *,
        message: str,
        model_name: str,
        response_id: str,
        stage: str,
        reasoning_content: str | None = None,
        reasoning_effort: str | None = None,
        tool_calls: list[dict[str, Any]] | None = None,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        cached_tokens: int = 0,
        parent_step_id: int | None = None,
        parent_tool_call_id: str | None = None,
        cognitive: dict[str, Any] | None = None,
        operational: dict[str, Any] | None = None,
        contextual: dict[str, Any] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> int:
        """Phase 1: write Step N with observation=None and tool_status='in_progress', flushing BEFORE tools run."""
        step_id = len(self.steps) + 1
        self._total_prompt += max(0, int(prompt_tokens or 0))
        self._total_completion += max(0, int(completion_tokens or 0))
        self._total_cached += max(0, int(cached_tokens or 0))

        step_extra: dict[str, Any] = {
            "response_id": self.sanitize_text(response_id, max_chars=256),
            "stage": stage,
        }
        if parent_step_id is not None:
            step_extra["parent_step_id"] = parent_step_id
        if parent_tool_call_id is not None:
            step_extra["parent_tool_call_id"] = parent_tool_call_id
        if extra:
            step_extra.update(self._sanitize_obj(extra))

        op_surface: dict[str, Any] = {"tool_status": "in_progress"}
        if operational:
            op_surface.update(operational)
        self._merge_extra(
            step_extra,
            cognitive=cognitive,
            operational=op_surface,
            contextual=contextual,
        )

        step = Step(
            step_id=step_id,
            timestamp=_iso_now(),
            source="agent",
            model_name=model_name,
            reasoning_effort=reasoning_effort,
            message=self.sanitize_text(message, max_chars=_MAX_MSG_CHARS),
            reasoning_content=(
                self.sanitize_text(reasoning_content, max_chars=_MAX_REASONING_CHARS)
                if reasoning_content
                else None
            ),
            tool_calls=self._build_atif_calls(step_id, tool_calls),
            observation=None,
            metrics=Metrics(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cached_tokens=cached_tokens,
            ),
            llm_call_count=1,
            extra=step_extra,
        )
        self.steps.append(step)
        self._steps_by_id[step_id] = step
        self.flush()
        return step_id

    def append_step_observation(
        self,
        step_id: int,
        call_id: str | None,
        content: str,
        *,
        tool_latency_ms: int | None = None,
        exit_code: int | None = None,
        guard_blocked: bool | None = None,
        flush: bool = True,
    ) -> None:
        """Incrementally merge a single tool ObservationResult into an existing Step and flush."""
        step = self._steps_by_id.get(step_id)
        if step is None:
            return
        obs_result = ObservationResult(
            source_call_id=call_id,
            content=self.sanitize_text(content, max_chars=_MAX_OBS_CHARS),
        )
        if step.observation is None:
            step.observation = Observation(results=[obs_result])
        else:
            step.observation.results.append(obs_result)

        if step.extra is None:
            step.extra = {}
        op = step.extra.setdefault("operational", {})
        if not isinstance(op, dict):
            op = {}
            step.extra["operational"] = op
        if tool_latency_ms is not None:
            lat_map = op.setdefault("tool_latencies_ms", {})
            lat_map[str(call_id or f"idx_{len(lat_map)}")] = int(tool_latency_ms)
        if exit_code is not None:
            ec_map = op.setdefault("exit_codes", {})
            ec_map[str(call_id or f"idx_{len(ec_map)}")] = int(exit_code)
        if guard_blocked is not None:
            gb_map = op.setdefault("guard_blocked", {})
            gb_map[str(call_id or f"idx_{len(gb_map)}")] = bool(guard_blocked)
        if flush:
            self.flush()

    def finish_agent_step(
        self,
        step_id: int,
        *,
        cognitive: dict[str, Any] | None = None,
        operational: dict[str, Any] | None = None,
        contextual: dict[str, Any] | None = None,
        tool_status: str = "completed",
        flush: bool = True,
    ) -> None:
        """Phase 2: merge AgentTrace surfaces into Step.extra, update tool_status, and flush."""
        step = self._steps_by_id.get(step_id)
        if step is None:
            return
        if step.extra is None:
            step.extra = {}
        op_surface: dict[str, Any] = {"tool_status": tool_status}
        if operational:
            op_surface.update(operational)
        self._merge_extra(
            step.extra,
            cognitive=cognitive,
            operational=op_surface,
            contextual=contextual,
        )
        if flush:
            self.flush()

    def add_agent_step(
        self,
        *,
        message: str,
        model_name: str,
        response_id: str,
        stage: str,
        reasoning_content: str | None = None,
        reasoning_effort: str | None = None,
        tool_calls: list[dict[str, Any]] | None = None,
        observations: list[tuple[str | None, str]] | None = None,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        cached_tokens: int = 0,
        parent_step_id: int | None = None,
        parent_tool_call_id: str | None = None,
        cognitive: dict[str, Any] | None = None,
        operational: dict[str, Any] | None = None,
        contextual: dict[str, Any] | None = None,
        extra: dict[str, Any] | None = None,
        flush: bool = True,
    ) -> int:
        step_id = len(self.steps) + 1
        self._total_prompt += max(0, int(prompt_tokens or 0))
        self._total_completion += max(0, int(completion_tokens or 0))
        self._total_cached += max(0, int(cached_tokens or 0))

        atif_obs = None
        if observations:
            atif_obs = Observation(
                results=[
                    ObservationResult(
                        source_call_id=call_id,
                        content=self.sanitize_text(content, max_chars=_MAX_OBS_CHARS),
                    )
                    for call_id, content in observations
                ]
            )

        step_extra: dict[str, Any] = {
            "response_id": self.sanitize_text(response_id, max_chars=256),
            "stage": stage,
        }
        if parent_step_id is not None:
            step_extra["parent_step_id"] = parent_step_id
        if parent_tool_call_id is not None:
            step_extra["parent_tool_call_id"] = parent_tool_call_id
        if extra:
            step_extra.update(self._sanitize_obj(extra))
        self._merge_extra(
            step_extra,
            cognitive=cognitive,
            operational=operational,
            contextual=contextual,
        )

        step = Step(
            step_id=step_id,
            timestamp=_iso_now(),
            source="agent",
            model_name=model_name,
            reasoning_effort=reasoning_effort,
            message=self.sanitize_text(message, max_chars=_MAX_MSG_CHARS),
            reasoning_content=(
                self.sanitize_text(reasoning_content, max_chars=_MAX_REASONING_CHARS)
                if reasoning_content
                else None
            ),
            tool_calls=self._build_atif_calls(step_id, tool_calls),
            observation=atif_obs,
            metrics=Metrics(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cached_tokens=cached_tokens,
            ),
            llm_call_count=1,
            extra=step_extra,
        )
        self.steps.append(step)
        self._steps_by_id[step_id] = step
        if flush:
            self.flush()
        return step_id

    def record_subcall_step(
        self,
        *,
        stage: str,
        model_name: str,
        response_id: str,
        message: str,
        reasoning_content: str | None = None,
        reasoning_effort: str | None = None,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        cached_tokens: int = 0,
        parent_step_id: int | None = None,
        parent_tool_call_id: str | None = None,
        cognitive: dict[str, Any] | None = None,
        operational: dict[str, Any] | None = None,
        contextual: dict[str, Any] | None = None,
        extra: dict[str, Any] | None = None,
        flush: bool = True,
    ) -> int:
        """Record an internal sub-call (OCR, grounding, critic, policy compile, retries) for ATIF token parity."""
        merged_extra: dict[str, Any] = {"subcall": True}
        if extra:
            merged_extra.update(extra)
        return self.add_agent_step(
            message=message,
            model_name=model_name,
            response_id=response_id,
            stage=stage,
            reasoning_content=reasoning_content,
            reasoning_effort=reasoning_effort,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cached_tokens=cached_tokens,
            parent_step_id=parent_step_id,
            parent_tool_call_id=parent_tool_call_id,
            cognitive=cognitive,
            operational=operational,
            contextual=contextual,
            extra=merged_extra,
            flush=flush,
        )

    def build_trajectory(self) -> Trajectory:
        if not self.steps:
            self.add_message_step(source="system", message="Session initialized.", flush=False)
        final_extra: dict[str, Any] = dict(self.extra_final_metrics) if self.extra_final_metrics else {}
        final_extra["logs_dir_bytes"] = self.logs_dir_bytes()
        return Trajectory(
            schema_version="ATIF-v1.8",
            session_id=self.session_id,
            agent=Agent(
                name=self.agent_name,
                version=self.agent_version,
                model_name=self.default_model,
                tool_definitions=self.tool_definitions,
            ),
            steps=self.steps,
            final_metrics=FinalMetrics(
                total_prompt_tokens=self._total_prompt,
                total_completion_tokens=self._total_completion,
                total_cached_tokens=self._total_cached,
                total_steps=len(self.steps),
                extra=self._sanitize_obj(final_extra),
            ),
        )

    def flush(self) -> None:
        if not self.steps:
            return
        data = self.build_trajectory().to_json_dict(exclude_none=True)
        payload = json.dumps(data, ensure_ascii=False, indent=2)
        payload = self._scrub_secrets(payload)
        self.tmp_path.write_text(payload, encoding="utf-8")
        os.replace(self.tmp_path, self.path)
