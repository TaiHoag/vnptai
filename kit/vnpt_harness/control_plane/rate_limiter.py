"""Shared gateway limiter: counts requests, tokens and open calls over a rolling 60 s window.

Two profiles exist because the two rounds have different rules (organiser documents, 12/2026):
- team    : one key shared by every parallel trial, 20 requests/min and 200K tokens/min. Harbor re-runs a
            trial that ends in a gateway error, so an empty trial may still raise.
- private : 30 requests/min, 300K tokens/min and 5 open requests for each task. Nothing is re-run.

A rolling window that stays under the limit also stays under it for any clock-aligned minute.
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows without WSL
    fcntl = None  # type: ignore[assignment]

WINDOW_SEC = 60.0
_EXPECTED_COMPLETION_TOKENS = 1_500


@dataclass(frozen=True)
class RateProfile:
    name: str
    rpm: int
    tpm: int
    max_open: int
    shared: bool  # state is shared with other processes that use the same key
    minute_aligned: bool  # a 429 clears at the next clock minute
    rerun_on_infra_error: bool  # Harbor re-runs the trial when a gateway error is raised


# About 90% of the published limits, so that estimation error does not cause 429s.
TEAM = RateProfile("team", rpm=18, tpm=180_000, max_open=4, shared=True, minute_aligned=True, rerun_on_infra_error=True)
PRIVATE = RateProfile("private", rpm=27, tpm=270_000, max_open=4, shared=False, minute_aligned=False, rerun_on_infra_error=False)
_PROFILES = {"team": TEAM, "private": PRIVATE}


def detect_profile() -> RateProfile:
    """Use VNPT_RATE_PROFILE when set; otherwise `team` only when run from the starter kit folder.

    Falling back to `private` is deliberate: raising a gateway error there would lose the task.
    """
    explicit = os.environ.get("VNPT_RATE_PROFILE", "").strip().lower()
    if explicit in _PROFILES:
        return _PROFILES[explicit]
    return TEAM if Path("track2.json").is_file() else PRIVATE


def estimate_request_tokens(prompt_tokens: int, max_tokens: int) -> int:
    return max(0, int(prompt_tokens)) + min(max(0, int(max_tokens)), _EXPECTED_COMPLETION_TOKENS)


class RateLimiter:
    """Reserve a slot before each request, then settle it with the real token count."""

    def __init__(
        self,
        profile: RateProfile,
        *,
        state_path: Path | None = None,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[Any]] | None = None,
    ) -> None:
        self.profile = profile
        self._clock = clock
        self._sleep = sleep or asyncio.sleep
        self._memory_state: dict[str, Any] = {"entries": [], "blocked": {}}
        self._semaphores: dict[int, asyncio.Semaphore] = {}
        self._path: Path | None = None
        if profile.shared and fcntl is not None:
            self._path = state_path or Path(os.environ.get("VNPT_PACER_STATE_FILE", "/tmp/vnpt_rate_window.json"))

    def slot(self) -> asyncio.Semaphore:
        """Cap on open requests across all three models."""
        key = id(asyncio.get_running_loop())
        sem = self._semaphores.get(key)
        if sem is None:
            sem = self._semaphores[key] = asyncio.Semaphore(self.profile.max_open)
        return sem

    # -- state ---------------------------------------------------------------------------------
    def _update(self, mutate: Callable[[dict[str, Any]], Any]) -> Any:
        if self._path is None:
            return mutate(self._memory_state)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with Path(f"{self._path}.lock").open("a+", encoding="utf-8") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            try:
                state: dict[str, Any] = {"entries": [], "blocked": {}}
                try:
                    loaded = json.loads(self._path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict) and isinstance(loaded.get("entries"), list):
                        blocked = loaded.get("blocked")
                        state = {
                            "entries": loaded["entries"],
                            "blocked": {str(k): float(v) for k, v in blocked.items()} if isinstance(blocked, dict) else {},
                        }
                except (OSError, ValueError, TypeError):
                    pass
                result = mutate(state)
                tmp = Path(f"{self._path}.{os.getpid()}.tmp")
                tmp.write_text(json.dumps(state), encoding="utf-8")
                os.replace(tmp, self._path)
                return result
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

    def _prune(self, state: dict[str, Any], now: float) -> None:
        # Entries from the future come from a clock change; dropping them avoids a permanent block.
        state["entries"] = [e for e in state["entries"] if now - WINDOW_SEC < float(e[1]) <= now + 1.0]
        state["blocked"] = {k: v for k, v in state["blocked"].items() if now < v <= now + WINDOW_SEC + 5.0}

    def _try_reserve(self, tokens: int, tier: str = "") -> tuple[str | None, float]:
        """Return (reservation id, 0) or (None, seconds until a slot may open)."""
        profile = self.profile

        def mutate(state: dict[str, Any]) -> tuple[str | None, float]:
            now = self._clock()
            self._prune(state, now)
            until = max(float(state["blocked"].get(tier, 0.0)), float(state["blocked"].get("", 0.0)))
            if until > now:
                return None, until - now
            entries = sorted(state["entries"], key=lambda e: e[1])
            free_at = now
            if len(entries) >= profile.rpm:
                free_at = max(free_at, float(entries[len(entries) - profile.rpm][1]) + WINDOW_SEC)
            used = sum(int(e[2]) for e in entries)
            # A single request larger than the budget is still allowed once the window is empty.
            for e in entries:
                if used + tokens <= profile.tpm:
                    break
                used -= int(e[2])
                free_at = max(free_at, float(e[1]) + WINDOW_SEC)
            if free_at > now:
                return None, free_at - now + 0.05
            rid = uuid.uuid4().hex[:12]
            state["entries"].append([rid, now, int(tokens)])
            return rid, 0.0

        return self._update(mutate)

    # -- public --------------------------------------------------------------------------------
    async def reserve(self, tokens: int, max_wait: float, tier: str = "") -> tuple[str | None, float]:
        """Wait up to `max_wait` seconds for a slot. Returns (reservation id or None, seconds waited)."""
        waited = 0.0
        while True:
            rid, wait = self._try_reserve(tokens, tier)
            if rid is not None:
                return rid, waited
            if waited + wait > max_wait:
                return None, waited
            await self._sleep(wait)
            waited += wait

    def settle(self, rid: str | None, tokens: int) -> None:
        if rid is None:
            return

        def mutate(state: dict[str, Any]) -> None:
            for e in state["entries"]:
                if e[0] == rid:
                    e[2] = int(tokens)

        self._update(mutate)

    def backoff_seconds(self, attempt: int, retry_after: float = 0.0) -> float:
        """How long to hold requests to the refused model after a 429."""
        if retry_after > 0.0:
            return min(60.0, retry_after)
        if self.profile.minute_aligned:
            return (WINDOW_SEC - self._clock() % WINDOW_SEC) + random.uniform(0.3, 1.5)
        return min(20.0, 1.5 * 2 ** max(0, attempt - 1)) + random.uniform(0.0, 1.0)

    def block(self, seconds: float, tier: str = "") -> None:
        """Hold one model. The published per-minute token limits are separate for each model, so the others may go on."""

        def mutate(state: dict[str, Any]) -> None:
            state["blocked"][tier] = max(float(state["blocked"].get(tier, 0.0)), self._clock() + seconds)

        self._update(mutate)


_SHARED: dict[str, RateLimiter] = {}


def get_limiter(profile: RateProfile) -> RateLimiter:
    """Team trials share one limiter; each private task has its own process and quota."""
    if not profile.shared:
        return RateLimiter(profile)
    limiter = _SHARED.get(profile.name)
    if limiter is None:
        limiter = _SHARED[profile.name] = RateLimiter(profile)
    return limiter
