"""ATIF-v1.8 compliant incremental trajectory logger with base64 and secret scrubbing."""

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
_MAX_OBS_CHARS = 8_000
_MAX_MSG_CHARS = 12_000
_MAX_REASONING_CHARS = 6_000


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class TrajectoryLogger:
    """Writes valid ATIF-v1.8 trajectory.json atomically after every step."""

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
        self._api_key = api_key or ""
        self.tool_definitions = tool_definitions
        self.steps: list[Step] = []
        self._total_prompt = 0
        self._total_completion = 0
        self._total_cached = 0

    def sanitize_text(self, value: Any, max_chars: int = _MAX_OBS_CHARS) -> str:
        text = "" if value is None else str(value)
        text = _BASE64_DATA_URI_RE.sub("[IMAGE_BASE64_OMITTED]", text)
        if self._api_key and self._api_key in text:
            text = text.replace(self._api_key, "[REDACTED_SECRET]")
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
        if flush:
            self.flush()
        return step_id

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
        extra: dict[str, Any] | None = None,
        flush: bool = True,
    ) -> int:
        step_id = len(self.steps) + 1
        self._total_prompt += max(0, prompt_tokens)
        self._total_completion += max(0, completion_tokens)
        self._total_cached += max(0, cached_tokens)

        atif_calls = None
        if tool_calls:
            atif_calls = [
                ToolCall(
                    tool_call_id=str(tc.get("id") or f"call_{step_id}_{i}"),
                    function_name=str(tc.get("name") or "unknown"),
                    arguments=self._sanitize_obj(tc.get("arguments") or {}),
                )
                for i, tc in enumerate(tool_calls, 1)
            ]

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
        if extra:
            step_extra.update(self._sanitize_obj(extra))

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
            tool_calls=atif_calls,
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
        if flush:
            self.flush()
        return step_id

    def build_trajectory(self) -> Trajectory:
        if not self.steps:
            self.add_message_step(source="system", message="Session initialized.", flush=False)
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
            ),
        )

    def flush(self) -> None:
        if not self.steps:
            return
        data = self.build_trajectory().to_json_dict(exclude_none=True)
        payload = json.dumps(data, ensure_ascii=False, indent=2)
        # Double-check secret scrubbing on serialized JSON before writing to disk.
        if self._api_key and self._api_key in payload:
            payload = payload.replace(self._api_key, "[REDACTED_SECRET]")
        self.tmp_path.write_text(payload, encoding="utf-8")
        os.replace(self.tmp_path, self.path)
