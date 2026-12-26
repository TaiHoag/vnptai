#!/usr/bin/env python3
"""Probe A: Lightweight 4-call VNPT Gateway Prefix-Cache & Reasoning-Effort TTFT Probe.

Sends a ~10K-token Vietnamese prompt to `v-pro` across 4 short-output (`max_tokens=32`) calls:
  1. Cold `low`  (baseline prefill TTFT)
  2. Warm `low`  (identical prefix -> measures backend KV-cache TTFT speedup + cached_tokens)
  3. Flip `medium` (identical prefix with effort flip -> tests if effort alters prefix cache)
  4. Perturbed `low` (1st token changed -> confirms cold prefill baseline)

Usage (run by user with VNPTAI_BASE_URL and VNPTAI_API_KEY already exported in shell;
this script NEVER reads any .env file and NEVER prints credentials):
  PYTHONPATH=kit .venv/bin/python kit/scripts/probe_prefix_cache.py
"""

from __future__ import annotations

import asyncio
import json
import os
import pathlib
import sys
import time

KIT_ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(KIT_ROOT) not in sys.path:
    sys.path.insert(0, str(KIT_ROOT))

import openai


def _build_10k_vn_prompt() -> str:
    chunks: list[str] = []
    for split in ("examples", "public"):
        base = KIT_ROOT / "tasks" / split
        if not base.is_dir():
            continue
        for td in sorted(base.iterdir()):
            ip = td / "instruction.md"
            if ip.is_file():
                chunks.append(ip.read_text(encoding="utf-8", errors="replace").strip())
            if sum(len(c) for c in chunks) >= 24_000:
                break
        if sum(len(c) for c in chunks) >= 24_000:
            break
    return ("\n\n".join(chunks))[:24_000]


async def _measure_ttft(
    client: openai.AsyncOpenAI,
    *,
    model: str,
    sys_msg: str,
    user_msg: str,
    effort: str,
    label: str,
) -> dict:
    t0 = time.monotonic()
    ttft_ms: float | None = None
    prompt_tokens = 0
    completion_tokens = 0
    cached_tokens = 0
    stream = await client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": sys_msg},
            {"role": "user", "content": user_msg},
        ],
        reasoning_effort=effort,
        max_tokens=32,
        stream=True,
        stream_options={"include_usage": True},
    )
    async for chunk in stream:
        if ttft_ms is None and chunk.choices:
            delta = chunk.choices[0].delta
            if getattr(delta, "content", None) or getattr(delta, "reasoning_content", None):
                ttft_ms = (time.monotonic() - t0) * 1000.0
        usage = getattr(chunk, "usage", None)
        if usage is not None:
            prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
            completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
            details = getattr(usage, "prompt_tokens_details", None)
            if details is not None:
                cached_tokens = int(getattr(details, "cached_tokens", 0) or 0)
    total_ms = (time.monotonic() - t0) * 1000.0
    return {
        "label": label,
        "effort": effort,
        "ttft_ms": round(ttft_ms if ttft_ms is not None else total_ms, 1),
        "total_ms": round(total_ms, 1),
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "cached_tokens": cached_tokens,
    }


async def main() -> None:
    base_url = os.environ.get("VNPTAI_BASE_URL", "").strip()
    api_key = os.environ.get("VNPTAI_API_KEY", "").strip()
    model = os.environ.get("VNPTAI_PRO_MODEL", "vnptai-hackathon-2026/v-pro").strip()
    if not base_url or not api_key:
        print("Set VNPTAI_BASE_URL and VNPTAI_API_KEY in your shell environment before running Probe A.", file=sys.stderr)
        sys.exit(2)

    body = _build_10k_vn_prompt()
    sys_msg = "You are a concise assistant. Reply with exactly the single word OK."
    user_same = f"{body}\n\nRespond with exactly: OK"
    user_perturbed = f"PERTURBED_PREFIX_TOKEN_0\n{body}\n\nRespond with exactly: OK"

    client = openai.AsyncOpenAI(base_url=base_url, api_key=api_key, timeout=90.0, max_retries=0)
    try:
        r1 = await _measure_ttft(client, model=model, sys_msg=sys_msg, user_msg=user_same, effort="low", label="1_cold_low")
        await asyncio.sleep(2.5)
        r2 = await _measure_ttft(client, model=model, sys_msg=sys_msg, user_msg=user_same, effort="low", label="2_warm_low")
        await asyncio.sleep(2.5)
        r3 = await _measure_ttft(client, model=model, sys_msg=sys_msg, user_msg=user_same, effort="medium", label="3_flip_medium")
        await asyncio.sleep(2.5)
        r4 = await _measure_ttft(client, model=model, sys_msg=sys_msg, user_msg=user_perturbed, effort="low", label="4_perturbed_low")
    finally:
        await client.close()

    warm_drop_pct = round(100.0 * (1.0 - r2["ttft_ms"] / max(1.0, r1["ttft_ms"])), 1)
    flip_ratio = round(r3["ttft_ms"] / max(1.0, r2["ttft_ms"]), 2)
    summary = {
        "calls": [r1, r2, r3, r4],
        "warm_low_ttft_drop_pct": warm_drop_pct,
        "flip_medium_vs_warm_low_ratio": flip_ratio,
        "recommendation": (
            "Backend prefix cache ACTIVE (>=25% TTFT drop): keep S1 at 16K/4K hysteresis."
            if warm_drop_pct >= 25.0 or r2["cached_tokens"] > 0
            else "No measurable backend prefix cache (<15% TTFT drop & cached_tokens==0): tighten S1 to 12K/2.5K."
        ),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
