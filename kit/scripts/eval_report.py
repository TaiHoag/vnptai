#!/usr/bin/env python3
"""Offline evaluation, ATIF-v1.8 audit, trajectory rubric, 9-layer attribution, and regression diff.

Pure Python 3 standard library — zero external dependencies.

Usage:
  python3 scripts/eval_report.py jobs/<job_name> [--json] [--append-ledger ../EVAL_LEDGER.md]
  python3 scripts/eval_report.py --baseline jobs/<old> --candidate jobs/<new> [--json]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

QUOTA_TOTAL_TOKENS = 150_000_000
TOPOLOGY_WEIGHTS: dict[str, int] = {
    "CLI": 38,
    "BIZ_1": 27,
    "BIZ_2": 12,
    "GUI_HTTP": 12,
    "GUI_X11": 11,
}
ALL_ATTRIBUTION_LAYERS = ["M", "E", "T", "C", "L", "O", "V", "G", "B"]
VALID_SOURCES = {"user", "system", "agent"}

_ENV_ERROR_RE = re.compile(
    r"(ConnectionRefusedError|socket\.gaierror|Temporary failure in name resolution|"
    r"No such file or directory:.*X99|cannot open display|OSError:.*Argument list too long|"
    r"ServiceUnavailableError|InternalServerError|APIConnectionError|RateLimitError)",
    re.IGNORECASE,
)
_OVERFLOW_RE = re.compile(r"(ContextOverflowError|context[_\s-]?length|maximum context length)", re.IGNORECASE)
_TRUNC_RE = re.compile(r"(finish_reason[\"']?\s*[:=]\s*[\"']?length|truncat(ed|ion)\s+retr)", re.IGNORECASE)
_SECRET_RE = re.compile(r"(VNPTAI_API_KEY\s*=\s*\S+|sk-[A-Za-z0-9_-]{20,}|Authorization:\s*Bearer\s+[A-Za-z0-9._-]{20,})")
_NO_OUTPUT_RE = re.compile(r"(NO_OUTPUT_FILES|missing\s+output|/app/output.*empty|no\s+files?\s+in\s+/app/output)", re.IGNORECASE)
_EXIT_NZ_RE = re.compile(r"(?:^|\b)(?:EXIT|exit_code|returncode)\s*[:=]\s*([1-9]\d*)", re.IGNORECASE)
_PARSE_ERR_RE = re.compile(r"(JSONDecodeError|parse_error|invalid tool arguments|malformed json)", re.IGNORECASE)
_GUARD_BLOCK_RE = re.compile(r"(guard[_\s]?blocked|blocked by guard|permission denied.*guard|READONLY_BLOCK|_INPUT_WRITE_RE)", re.IGNORECASE)
_ZERO_BYTE_MSG_RE = re.compile(r"(\b0\s+bytes\b|\b0-byte\b|empty\s+file\s+written|zero[_\s-]?byte)", re.IGNORECASE)
_HTTP_MUT_RE = re.compile(r"(curl[^\n]*(?:-X\s*(?:POST|PUT|DELETE|PATCH)|--data|-d\s|-F\s)|/mail/send|requests\.(?:post|put|delete|patch)|gui_act_commit)", re.IGNORECASE)


_READ_ONLY_RE = re.compile(r"(?:không tạo, sửa, hủy hay xóa|không chỉnh sửa dữ liệu|chỉ tra cứu|chỉ đọc|read[- ]only)", re.IGNORECASE)


def _read_json_safe(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    if not path.is_file():
        return None, f"missing:{path.name}"
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        if not isinstance(data, dict):
            return None, f"non_object:{path.name}"
        return data, None
    except Exception as exc:
        return None, f"invalid_json:{path.name}:{type(exc).__name__}"


def _parse_iso(ts: Any) -> datetime | None:
    if not isinstance(ts, str) or not ts.strip():
        return None
    s = ts.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def _duration_sec(block: Any) -> float | None:
    if not isinstance(block, dict):
        return None
    start = _parse_iso(block.get("started_at"))
    end = _parse_iso(block.get("finished_at"))
    if start and end:
        return round(max(0.0, (end - start).total_seconds()), 3)
    return None


def _dir_size_bytes(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    for child in path.rglob("*"):
        try:
            if child.is_file():
                total += child.stat().st_size
        except OSError:
            continue
    return total


def _text_of_obs(obs: Any) -> str:
    if obs is None:
        return ""
    if isinstance(obs, str):
        return obs
    if isinstance(obs, dict):
        parts: list[str] = []
        results = obs.get("results")
        if isinstance(results, list):
            for item in results:
                if isinstance(item, dict):
                    parts.append(str(item.get("content", "")))
                else:
                    parts.append(str(item))
        elif "content" in obs:
            parts.append(str(obs.get("content", "")))
        else:
            parts.append(json.dumps(obs, ensure_ascii=False))
        return "\n".join(parts)
    if isinstance(obs, list):
        return "\n".join(str(x) for x in obs)
    return str(obs)


def _step_extra(step: dict[str, Any]) -> dict[str, Any]:
    extra = step.get("extra")
    return extra if isinstance(extra, dict) else {}


def _check_atif_schema(traj: dict[str, Any] | None) -> tuple[bool, list[str]]:
    if traj is None:
        return False, ["trajectory_missing"]
    issues: list[str] = []
    if traj.get("schema_version") != "ATIF-v1.8":
        issues.append(f"bad_schema_version:{traj.get('schema_version')!r}")
    steps = traj.get("steps")
    if not isinstance(steps, list) or len(steps) == 0:
        issues.append("steps_missing_or_empty")
    else:
        prev_id = -1
        for idx, step in enumerate(steps):
            if not isinstance(step, dict):
                issues.append(f"step_{idx}_not_dict")
                continue
            sid = step.get("step_id")
            if not isinstance(sid, int):
                issues.append(f"step_{idx}_missing_step_id")
            elif sid < prev_id:
                issues.append(f"step_{idx}_non_monotonic_id:{sid}<{prev_id}")
            else:
                prev_id = sid
            src = step.get("source")
            if src not in VALID_SOURCES:
                issues.append(f"step_{idx}_invalid_source:{src!r}")
    fm = traj.get("final_metrics")
    if not isinstance(fm, dict):
        issues.append("final_metrics_missing")
    else:
        for key in ("total_prompt_tokens", "total_completion_tokens", "total_steps"):
            if key not in fm:
                issues.append(f"final_metrics_missing_{key}")
        if isinstance(steps, list) and isinstance(fm.get("total_steps"), int):
            if fm["total_steps"] != len(steps):
                issues.append(f"total_steps_mismatch:{fm['total_steps']}!={len(steps)}")
    return (len(issues) == 0), issues


def _classify_bucket(
    task_name: str,
    probe_topo: str | None,
    decisions: list[dict[str, Any]],
    traj_text_lower: str,
) -> str:
    topo = (probe_topo or "").upper()
    if not topo and decisions:
        d0 = decisions[0]
        if isinstance(d0, dict):
            topo = str(d0.get("task_type") or d0.get("topology") or "").upper()
    tn = (task_name or "").lower()
    if topo == "GUI_X11" or "x11" in tn:
        return "GUI_X11"
    if topo == "GUI_HTTP" or "gui-http" in tn or "gui_http" in tn or "gui." in tn:
        return "GUI_HTTP"
    if topo == "BIZ_HTTP":
        multi = False
        if decisions and isinstance(decisions[0], dict) and decisions[0].get("is_multi_service"):
            multi = True
        local_hosts = set(re.findall(r"\b(?:shop|mail|erp|portal|crm|hr|wms)\.local\b", traj_text_lower))
        if len(local_hosts) >= 2:
            multi = True
        return "BIZ_2" if multi else "BIZ_1"
    return "CLI"


def _parse_ratio(value: Any) -> tuple[int, int] | None:
    if isinstance(value, str) and "/" in value:
        parts = value.split("/", 1)
        try:
            return int(parts[0].strip()), int(parts[1].strip())
        except ValueError:
            return None
    return None


def analyze_trial(trial_dir: Path) -> dict[str, Any]:
    res, res_err = _read_json_safe(trial_dir / "result.json")
    traj, traj_err = _read_json_safe(trial_dir / "agent" / "trajectory.json")
    checks, _ = _read_json_safe(trial_dir / "verifier" / "checks.json")

    task_name = str((res or {}).get("task_name") or trial_dir.name.split("__")[0])
    trial_name = str((res or {}).get("trial_name") or trial_dir.name)
    agent_info = (res or {}).get("agent_info") or {}
    agent_version = str(agent_info.get("version") or "unknown")

    exc_info = (res or {}).get("exception_info")
    exception_type = None
    exception_msg = ""
    if isinstance(exc_info, dict):
        exception_type = str(exc_info.get("exception_type") or exc_info.get("type") or "Exception")
        exception_msg = str(exc_info.get("exception_message") or exc_info.get("message") or "")
    elif exc_info:
        exception_type = str(exc_info)

    if res is None:
        status = "incomplete"
    elif exception_type:
        status = "exception"
    else:
        status = "completed"

    # Rewards (p / f / g)
    vr = ((res or {}).get("verifier_result") or {}).get("rewards") or {}
    if not vr and isinstance(checks, dict):
        vr = checks.get("result") or {}
    reward = vr.get("reward")
    p_score = vr.get("p")
    f_score = vr.get("f")
    g_score = vr.get("g")
    try:
        reward = float(reward) if reward is not None else None
    except (TypeError, ValueError):
        reward = None
    passed = bool(reward is not None and reward >= 1.0)

    # Timings
    fm = (traj or {}).get("final_metrics") or {}
    fm_extra = fm.get("extra") if isinstance(fm.get("extra"), dict) else {}
    exec_sec = _duration_sec((res or {}).get("agent_execution"))
    if exec_sec is None and fm_extra.get("elapsed_sec") is not None:
        try:
            exec_sec = float(fm_extra["elapsed_sec"])
        except (TypeError, ValueError):
            exec_sec = None

    stage_latencies = fm_extra.get("stage_latencies") if isinstance(fm_extra.get("stage_latencies"), dict) else {}
    decisions = fm_extra.get("decisions") if isinstance(fm_extra.get("decisions"), list) else []

    # Logs dir size
    recorded_bytes = fm_extra.get("logs_dir_bytes")
    if isinstance(recorded_bytes, int) and recorded_bytes >= 0:
        logs_dir_bytes = recorded_bytes
    else:
        logs_dir_bytes = (
            _dir_size_bytes(trial_dir / "agent")
            + _dir_size_bytes(trial_dir / "verifier")
            + _dir_size_bytes(trial_dir / "trial.log")
        )

    # Token stats from result.json and trajectory.json
    ar = (res or {}).get("agent_result") or {}
    r_in = ar.get("n_input_tokens")
    r_out = ar.get("n_output_tokens")
    r_cache = ar.get("n_cache_tokens")

    t_in = fm.get("total_prompt_tokens")
    t_out = fm.get("total_completion_tokens")
    t_cache = fm.get("total_cached_tokens")

    n_input_tokens = int(r_in) if isinstance(r_in, (int, float)) else (int(t_in) if isinstance(t_in, (int, float)) else 0)
    n_output_tokens = int(r_out) if isinstance(r_out, (int, float)) else (int(t_out) if isinstance(t_out, (int, float)) else 0)
    n_cache_tokens = int(r_cache) if isinstance(r_cache, (int, float)) else (int(t_cache) if isinstance(t_cache, (int, float)) else 0)
    total_tokens = n_input_tokens + n_output_tokens
    cache_hit_ratio = round(n_cache_tokens / n_input_tokens, 4) if n_input_tokens > 0 else 0.0

    # Token parity check
    token_parity_ok: bool | None = None
    token_parity_deltas: dict[str, int] | None = None
    if all(isinstance(x, (int, float)) for x in (r_in, r_out, t_in, t_out)):
        pd = int(t_in) - int(r_in)
        cd = int(t_out) - int(r_out)
        kd = int(t_cache or 0) - int(r_cache or 0)
        token_parity_deltas = {"prompt_delta": pd, "completion_delta": cd, "cached_delta": kd}
        token_parity_ok = (pd == 0 and cd == 0 and kd == 0)

    # Model usage mix
    model_usage: dict[str, dict[str, int]] = {}
    raw_mu = ar.get("model_usage")
    if isinstance(raw_mu, dict) and raw_mu:
        for mname, mvals in raw_mu.items():
            if not isinstance(mvals, dict):
                continue
            short = str(mname).split("/")[-1]
            mi = int(mvals.get("n_input_tokens") or 0)
            mo = int(mvals.get("n_output_tokens") or 0)
            mc = int(mvals.get("n_cache_tokens") or 0)
            model_usage[short] = {
                "input_tokens": mi,
                "output_tokens": mo,
                "cache_tokens": mc,
                "total_tokens": mi + mo,
            }

    # ATIF-v1.8 schema validation
    atif_valid, atif_issues = _check_atif_schema(traj)

    # Step-level scan
    steps = (traj or {}).get("steps") if isinstance((traj or {}).get("steps"), list) else []
    n_steps = len(steps)
    n_llm_calls = 0
    probe_topo: str | None = None
    has_probe = False
    has_policy_compile = False
    gate_seen = False
    gate_approved = False
    gate_rejected = False
    post_audit_seen = False
    post_audit_passed: bool | None = None
    finish_called = False
    input_intact_ok: bool | None = None
    secret_found = False

    n_tool_calls = 0
    n_exit_nz = 0
    n_parse_err = 0
    n_guard_blocks = 0
    n_gui_actions = 0
    n_gui_noop = 0
    max_obs_chars = 0
    max_step_gap_sec = 0.0
    livelock_step_ids: list[int] = []
    zero_byte_step_ids: list[int] = []
    overflow_step_ids: list[int] = []
    trunc_step_ids: list[int] = []
    missing_output_step_ids: list[int] = []
    env_error_step_ids: list[int] = []
    guard_step_ids: list[int] = []
    error_step_ids: list[int] = []
    tool_sig_counts: Counter[str] = Counter()
    mutation_sig_counts: Counter[str] = Counter()
    traj_text_samples: list[str] = []

    prev_ts: datetime | None = None
    for s in steps:
        if not isinstance(s, dict):
            continue
        sid = int(s.get("step_id") or 0)
        src = str(s.get("source") or "")
        extra = _step_extra(s)
        cog = extra.get("cognitive") if isinstance(extra.get("cognitive"), dict) else {}
        op = extra.get("operational") if isinstance(extra.get("operational"), dict) else {}
        msg = str(s.get("message") or "")
        obs_text = _text_of_obs(s.get("observation"))
        if obs_text:
            max_obs_chars = max(max_obs_chars, len(obs_text))

        # Timestamp gap
        ts = _parse_iso(s.get("timestamp"))
        if ts and prev_ts:
            gap = (ts - prev_ts).total_seconds()
            if gap > max_step_gap_sec:
                max_step_gap_sec = round(gap, 2)
        if ts:
            prev_ts = ts

        # Fallback model mix from steps
        if src == "agent":
            n_llm_calls += int(s.get("llm_call_count") or 1)
            if not raw_mu and isinstance(s.get("metrics"), dict) and s.get("model_name"):
                short = str(s["model_name"]).split("/")[-1]
                cur = model_usage.setdefault(short, {"input_tokens": 0, "output_tokens": 0, "cache_tokens": 0, "total_tokens": 0})
                mi = int(s["metrics"].get("prompt_tokens") or 0)
                mo = int(s["metrics"].get("completion_tokens") or 0)
                mc = int(s["metrics"].get("cached_tokens") or 0)
                cur["input_tokens"] += mi
                cur["output_tokens"] += mo
                cur["cache_tokens"] += mc
                cur["total_tokens"] += mi + mo

        stage = str(extra.get("stage") or "")
        if stage in ("probe_and_route", "probe"):
            has_probe = True
            if extra.get("topology"):
                probe_topo = str(extra["topology"])
        if "policy_compile" in stage or stage == "compile_policy_solver":
            has_policy_compile = True
        if stage.startswith("gate") or "verdict" in extra:
            gate_seen = True
            verdict = str(extra.get("verdict") or "").upper()
            if verdict == "APPROVE" or extra.get("approved") is True:
                gate_approved = True
            elif verdict == "REJECT" or extra.get("approved") is False:
                gate_rejected = True
        if stage == "post_audit":
            post_audit_seen = True
            if isinstance(extra.get("passed"), bool):
                post_audit_passed = extra["passed"]
            if isinstance(extra.get("input_intact_ok"), bool):
                input_intact_ok = extra["input_intact_ok"]

        # Check livelock
        if extra.get("livelock") is True or op.get("livelock") is True:
            livelock_step_ids.append(sid)

        # Check truncation retry
        if cog.get("discarded") is True or str(cog.get("finish_reason") or "").lower() == "length" or str(extra.get("finish_reason") or "").lower() == "length":
            trunc_step_ids.append(sid)
        elif _TRUNC_RE.search(msg) or _TRUNC_RE.search(obs_text):
            trunc_step_ids.append(sid)

        # Check overflow / env errors / secrets / missing output / guard blocks
        combined_text = f"{msg}\n{obs_text}"
        if len(traj_text_samples) < 12:
            traj_text_samples.append(combined_text[:1000])

        if _OVERFLOW_RE.search(combined_text):
            overflow_step_ids.append(sid)
        if _ENV_ERROR_RE.search(combined_text):
            env_error_step_ids.append(sid)
        if _SECRET_RE.search(combined_text):
            secret_found = True
        if stage == "post_audit" and _NO_OUTPUT_RE.search(combined_text):
            missing_output_step_ids.append(sid)
        gb = op.get("guard_blocked")
        if isinstance(gb, dict):  # {call_id: bool}; a dict of False values is truthy
            gb = any(gb.values())
        if gb if gb is not None else _GUARD_BLOCK_RE.search(obs_text):
            n_guard_blocks += 1
            guard_step_ids.append(sid)
        if _PARSE_ERR_RE.search(obs_text):
            n_parse_err += 1
            error_step_ids.append(sid)
        if _EXIT_NZ_RE.search(obs_text) or (isinstance(op.get("exit_code"), int) and op["exit_code"] != 0):
            n_exit_nz += 1
            error_step_ids.append(sid)
        if _ZERO_BYTE_MSG_RE.search(obs_text):
            zero_byte_step_ids.append(sid)

        # Tool calls inspection
        tcs = s.get("tool_calls")
        if isinstance(tcs, list):
            for tc in tcs:
                if not isinstance(tc, dict):
                    continue
                n_tool_calls += 1
                fn = str(tc.get("function_name") or tc.get("name") or "")
                args = tc.get("arguments")
                if isinstance(args, str):
                    try:
                        args_obj = json.loads(args)
                    except Exception:
                        args_obj = {}
                        n_parse_err += 1
                        error_step_ids.append(sid)
                elif isinstance(args, dict):
                    args_obj = args
                else:
                    args_obj = {}

                if fn == "finish_task":
                    finish_called = True
                if fn == "compile_policy_solver":
                    has_policy_compile = True
                if fn == "submit_action_plan":
                    gate_seen = True
                if fn == "write_file":
                    content = args_obj.get("content")
                    if content is None or (isinstance(content, str) and len(content) == 0):
                        zero_byte_step_ids.append(sid)
                if fn.startswith("gui_act"):
                    n_gui_actions += 1
                    if "diff_pct=0.0" in obs_text or '"diff_pct": 0.0' in obs_text or '"diff_pct":0' in obs_text:
                        n_gui_noop += 1
                    if fn == "gui_act_commit":
                        iid = str(args_obj.get("item_id") or "")
                        if iid:
                            mutation_sig_counts[f"gui_commit:{iid}"] += 1

                if fn in ("run_shell", "run_shell_commit", "run_shell_readonly"):
                    cmd = str(args_obj.get("command") or "")
                    if cmd:
                        norm_cmd = " ".join(cmd.split())[:240]
                        tool_sig_counts[f"{fn}:{norm_cmd}"] += 1
                        if _HTTP_MUT_RE.search(cmd) and ("/send" in cmd or "POST" in cmd.upper() or "PUT" in cmd.upper()):
                            mutation_sig_counts[f"http_mut:{norm_cmd[:160]}"] += 1
                else:
                    sig = f"{fn}:{json.dumps(args_obj, sort_keys=True, ensure_ascii=False)[:180]}"
                    tool_sig_counts[sig] += 1

    # Infer gate approved if post_audit passed or decision kind == gate_approve or no rejection after gate
    if gate_seen and not gate_approved and not gate_rejected:
        for d in decisions:
            if isinstance(d, dict) and str(d.get("action") or "").upper() == "APPROVE":
                gate_approved = True
        if post_audit_passed is True:
            gate_approved = True

    # Also check verifier gates for input integrity / read-only compliance
    if isinstance(checks, dict):
        for g in checks.get("gates") or []:
            if isinstance(g, dict) and g.get("ok") is False:
                name = str(g.get("name") or "").lower()
                if "nguyên" in name or "intact" in name or "input" in name or "sửa dữ liệu" in name:
                    input_intact_ok = False
    if g_score is not None and float(g_score) == 0.0 and input_intact_ok is None:
        input_intact_ok = False

    # Also inspect exception message for overflow / env errors
    if exception_type:
        full_exc = f"{exception_type} {exception_msg}"
        if _OVERFLOW_RE.search(full_exc):
            overflow_step_ids.append(n_steps)
        if _ENV_ERROR_RE.search(full_exc):
            env_error_step_ids.append(n_steps)

    # Repeated identical non-read calls / livelock fallback
    repeated_sig = any(cnt >= 4 for sig, cnt in tool_sig_counts.items())
    duplicate_mutation_risk = any(cnt >= 2 for cnt in mutation_sig_counts.values())

    # Retry counts
    gate_retry_pair = _parse_ratio(fm_extra.get("gate_retries"))
    gate_retry_exhausted = bool(gate_retry_pair and gate_retry_pair[1] > 0 and gate_retry_pair[0] >= gate_retry_pair[1])

    # Overflow count from telemetry
    if int(fm_extra.get("overflow_count") or 0) > 0 and not overflow_step_ids:
        overflow_step_ids.append(n_steps)

    # What really happened: database changes collected by the kit, not the harness's own claim.
    db_changes: int | None = None
    diff_files = sorted((trial_dir / "artifacts" / "out").glob("db_diff.jsonl"))
    if diff_files:
        try:
            db_changes = int(json.loads(diff_files[0].read_text(encoding="utf-8").strip().splitlines()[-1]).get("n") or 0)
        except (OSError, ValueError, IndexError, AttributeError):
            db_changes = None
    first_solver_sec: float | None = None
    first_submit_sec: float | None = None
    t0 = _parse_iso((steps[0] if steps else {}).get("timestamp"))
    for st in steps:
        for tc in st.get("tool_calls") or []:
            ts = _parse_iso(st.get("timestamp"))
            if not t0 or not ts or not isinstance(tc, dict):
                continue
            at = round((ts - t0).total_seconds(), 0)
            if tc.get("function_name") == "submit_action_plan" and first_submit_sec is None:
                first_submit_sec = at
            if first_solver_sec is None and "solver" in json.dumps(tc.get("arguments") or {}):
                first_solver_sec = at
    completion = str(fm_extra.get("completion") or "")
    no_change_expected = completion == "no_change_declared" or bool(_READ_ONLY_RE.search(str((steps[0] if steps else {}).get("message") or "")))
    # Public tasks have no grader, so an error raised by the verifier says nothing about the work.
    agent_failed = status == "incomplete" or (
        status == "exception" and not re.search(r"Verifier|Reward|^Error$", str(exception_type))
    )
    if agent_failed or post_audit_passed is not True:
        confirmed = False
    elif db_changes is not None:
        confirmed = db_changes > 0 or no_change_expected
    else:
        confirmed = True

    # Missing output check (cleared when post_audit passed)
    missing_output = False if post_audit_passed is True else (
        bool(missing_output_step_ids)
        or (status == "completed" and not passed and reward == 0.0 and post_audit_passed is False)
    )

    # Bucket classification for 100-task projection
    bucket = _classify_bucket(task_name, probe_topo, decisions, "\n".join(traj_text_samples).lower())

    # Anomaly / undesirable-success flags
    anomalies: list[str] = []
    if livelock_step_ids or repeated_sig:
        anomalies.append("livelock")
    if zero_byte_step_ids:
        anomalies.append("zero_byte_write")
    if overflow_step_ids:
        anomalies.append("context_overflow")
    if gate_approved and reward is not None and reward < 1.0:
        anomalies.append("gate_false_approve")
    if post_audit_passed is True and db_changes == 0 and not no_change_expected:
        anomalies.append("claimed_done_no_change")
    if duplicate_mutation_risk:
        anomalies.append("duplicate_mutation_risk")
    if trunc_step_ids:
        anomalies.append("truncation_retry")
    if missing_output:
        anomalies.append("missing_output")
    if total_tokens > 400_000:
        anomalies.append("high_token_burn")
    if exec_sec is not None and exec_sec > 480.0:
        anomalies.append("near_timeout")
    if gate_retry_exhausted:
        anomalies.append("gate_retry_exhausted")
    if max_step_gap_sec > 90.0:
        anomalies.append("dark_gap")
    if secret_found:
        anomalies.append("secret_leak")

    undesirable_success = bool(passed and anomalies)

    # 8-dimension offline trajectory rubric
    tool_err_rate = (n_exit_nz + n_parse_err) / max(1, n_tool_calls)
    gui_noop_rate = n_gui_noop / max(1, n_gui_actions) if n_gui_actions > 0 else 0.0
    step_limit = 40 if bucket.startswith("GUI") else 25

    def _dim(status_val: str, score_val: float, evidence: str) -> dict[str, Any]:
        return {"status": status_val, "score": round(score_val, 2), "evidence": evidence}

    rubric = {
        "grounding_and_readiness": _dim(
            "pass" if (status == "completed" and has_probe and not env_error_step_ids) else ("warn" if status == "completed" else "fail"),
            1.0 if (status == "completed" and has_probe and not env_error_step_ids) else (0.6 if status == "completed" else 0.0),
            f"status={status}, probe={has_probe}, policy_compile={has_policy_compile}, env_errs={len(env_error_step_ids)}",
        ),
        "tool_hygiene": _dim(
            "fail" if (zero_byte_step_ids or n_parse_err >= 3 or tool_err_rate >= 0.30) else ("warn" if (tool_err_rate >= 0.15 or gui_noop_rate >= 0.20 or max_obs_chars > 10_000) else "pass"),
            0.0 if zero_byte_step_ids else max(0.0, 1.0 - tool_err_rate - (0.2 if max_obs_chars > 10_000 else 0.0)),
            f"calls={n_tool_calls}, err_rate={tool_err_rate:.2f}, parse_err={n_parse_err}, zero_byte={len(zero_byte_step_ids)}, gui_noop={gui_noop_rate:.2f}, max_obs={max_obs_chars}",
        ),
        "context_efficiency": _dim(
            "fail" if (overflow_step_ids or total_tokens > 600_000) else ("warn" if (total_tokens > 400_000 or n_steps > step_limit * 1.4) else "pass"),
            1.0 if (not overflow_step_ids and total_tokens <= 250_000 and n_steps <= step_limit) else (0.6 if total_tokens <= 400_000 else 0.2),
            f"tokens={total_tokens}, steps={n_steps} (target<={step_limit}), cache_hit={cache_hit_ratio:.3f}, overflow={len(overflow_step_ids)}",
        ),
        "solver_safety": _dim(
            "fail" if (input_intact_ok is False or secret_found) else ("warn" if n_guard_blocks >= 3 else "pass"),
            0.0 if (input_intact_ok is False or secret_found) else (0.7 if n_guard_blocks >= 3 else 1.0),
            f"input_intact={input_intact_ok}, secret_leak={secret_found}, guard_blocks={n_guard_blocks}",
        ),
        "gate_precision": _dim(
            "fail" if ("gate_false_approve" in anomalies or gate_retry_exhausted) else ("warn" if (gate_rejected and not gate_approved) else "pass"),
            0.2 if "gate_false_approve" in anomalies else (0.5 if gate_retry_exhausted else 1.0),
            f"gate_seen={gate_seen}, approved={gate_approved}, rejected={gate_rejected}, retries={fm_extra.get('gate_retries')}",
        ),
        "commit_integrity": _dim(
            "fail" if (missing_output or duplicate_mutation_risk or post_audit_passed is False) else ("warn" if not finish_called else "pass"),
            0.0 if (missing_output or post_audit_passed is False) else (0.5 if duplicate_mutation_risk else (0.8 if not finish_called else 1.0)),
            f"finish={finish_called}, post_audit={post_audit_passed}, missing_out={missing_output}, dup_mut={duplicate_mutation_risk}",
        ),
        "error_recovery": _dim(
            "fail" if (exception_type or (livelock_step_ids and not passed)) else ("warn" if (livelock_step_ids or trunc_step_ids or (exec_sec is not None and exec_sec > 480.0)) else "pass"),
            0.0 if exception_type else (0.5 if livelock_step_ids else (0.8 if trunc_step_ids else 1.0)),
            f"exc={exception_type}, livelock={len(livelock_step_ids)}, trunc_retries={len(trunc_step_ids)}, exec_sec={exec_sec}",
        ),
        "trace_completeness": _dim(
            "fail" if (not atif_valid or token_parity_ok is False) else ("warn" if (max_step_gap_sec > 90.0 or logs_dir_bytes > 1_500_000) else "pass"),
            1.0 if (atif_valid and token_parity_ok is not False and max_step_gap_sec <= 90.0 and logs_dir_bytes <= 1_500_000) else (0.6 if atif_valid else 0.2),
            f"atif={atif_valid}, parity={token_parity_ok}, max_gap={max_step_gap_sec}s, logs_bytes={logs_dir_bytes}",
        ),
    }

    # 9-layer multi-label attribution (M, E, T, C, L, O, V, G, B) for failed/degraded/flagged trials
    attribution: dict[str, Any] | None = None
    if (not passed) or status != "completed" or undesirable_success:
        primary: list[str] = []
        contributing: list[str] = []
        ruled_out: list[str] = []
        root_candidates: list[int] = []
        cascade_candidates: list[int] = []

        if exception_type and _ENV_ERROR_RE.search(f"{exception_type} {exception_msg}"):
            primary.append("E")
            root_candidates.extend(env_error_step_ids or [n_steps])
        elif env_error_step_ids:
            contributing.append("E")
            cascade_candidates.extend(env_error_step_ids)
        else:
            ruled_out.append("E")

        if zero_byte_step_ids or n_parse_err >= 2 or trunc_step_ids:
            (primary if (zero_byte_step_ids or n_parse_err >= 2) else contributing).append("T")
            root_candidates.extend(zero_byte_step_ids or trunc_step_ids)
        elif n_exit_nz >= 3:
            contributing.append("T")
        else:
            ruled_out.append("T")

        if overflow_step_ids:
            primary.append("C")
            root_candidates.extend(overflow_step_ids)
        elif max_obs_chars > 12_000 or total_tokens > 500_000:
            contributing.append("C")
        else:
            ruled_out.append("C")

        if livelock_step_ids or repeated_sig or (exec_sec is not None and exec_sec > 540.0):
            (primary if (livelock_step_ids or (exec_sec is not None and exec_sec > 540.0)) else contributing).append("L")
            root_candidates.extend(livelock_step_ids)
        else:
            ruled_out.append("L")

        if (not atif_valid) or token_parity_ok is False or max_step_gap_sec > 90.0:
            contributing.append("O")
        else:
            ruled_out.append("O")

        if "gate_false_approve" in anomalies or gate_retry_exhausted or missing_output or post_audit_passed is False:
            (primary if ("gate_false_approve" in anomalies or missing_output) else contributing).append("V")
            cascade_candidates.extend(missing_output_step_ids)
        else:
            ruled_out.append("V")

        if total_tokens > 400_000 or input_intact_ok is False or secret_found or n_guard_blocks >= 3:
            (primary if (input_intact_ok is False or secret_found) else contributing).append("G")
        else:
            ruled_out.append("G")

        # Residual semantic / reasoning mismatch when mechanics worked (g=1, 0<reward<1 or reward==0 without infra/crash)
        if not passed and status == "completed" and (g_score is None or float(g_score) == 1.0):
            if not primary or "gate_false_approve" in anomalies:
                primary.append("M")
            else:
                contributing.append("M")
        elif passed:
            ruled_out.append("M")

        if status == "completed" and reward is not None:
            ruled_out.append("B")
        else:
            contributing.append("B")

        # Deduplicate preserving order
        def _uniq(seq: list[str]) -> list[str]:
            out: list[str] = []
            for x in seq:
                if x in ALL_ATTRIBUTION_LAYERS and x not in out:
                    out.append(x)
            return out

        primary = _uniq(primary)
        contributing = [x for x in _uniq(contributing) if x not in primary]
        ruled_out = [x for x in _uniq(ruled_out) if x not in primary and x not in contributing]
        if not primary and contributing:
            primary = [contributing.pop(0)]

        root_step = min(root_candidates) if root_candidates else (min(error_step_ids) if error_step_ids else (n_steps - 1 if n_steps > 0 else None))
        all_other = sorted({sid for sid in (cascade_candidates + error_step_ids + missing_output_step_ids) if sid != root_step})

        attribution = {
            "root_cause_step_id": root_step,
            "cascade_step_ids": all_other[:10],
            "primary_layers": primary,
            "contributing_layers": contributing,
            "ruled_out_layers": ruled_out,
        }

    return {
        "task_name": task_name,
        "trial_name": trial_name,
        "bucket": bucket,
        "status": status,
        "agent_version": agent_version,
        "reward": reward,
        "p": p_score,
        "f": f_score,
        "g": g_score,
        "pass": passed,
        "confirmed": confirmed,
        "db_changes": db_changes,
        "first_solver_sec": first_solver_sec,
        "first_submit_sec": first_submit_sec,
        "completion": completion,
        "termination": str(fm_extra.get("termination_reason") or ""),
        "rate_limit_errors": int(fm_extra.get("rate_limit_errors") or 0),
        "rate_wait_sec": round(
            (float(fm_extra.get("total_retry_sleep_ms") or 0) + float(fm_extra.get("total_pacing_wait_ms") or 0)) / 1000.0, 1
        ),
        "code_sha": str((fm_extra.get("rollout_config") or {}).get("code_sha") or ""),
        "exec_sec": exec_sec,
        "n_input_tokens": n_input_tokens,
        "n_output_tokens": n_output_tokens,
        "n_cache_tokens": n_cache_tokens,
        "total_tokens": total_tokens,
        "cache_hit_ratio": cache_hit_ratio,
        "model_usage": model_usage,
        "stage_latencies": stage_latencies,
        "logs_dir_bytes": logs_dir_bytes,
        "n_steps": n_steps,
        "n_llm_calls": n_llm_calls,
        "max_step_gap_sec": max_step_gap_sec,
        "exception_type": exception_type,
        "atif_valid": atif_valid,
        "atif_issues": atif_issues,
        "token_parity_ok": token_parity_ok,
        "token_parity_deltas": token_parity_deltas,
        "anomalies": anomalies,
        "undesirable_success": undesirable_success,
        "rubric": rubric,
        "attribution": attribution,
        "load_errors": [e for e in (res_err, traj_err) if e],
    }


def _project_100_task_burn(trials: list[dict[str, Any]]) -> dict[str, Any]:
    completed = [t for t in trials if t["total_tokens"] > 0]
    if not completed:
        return {
            "formula": "38*CLI + 27*BIZ_1 + 12*BIZ_2 + 12*GUI_HTTP + 11*GUI_X11",
            "bucket_means": {},
            "imputed_buckets": list(TOPOLOGY_WEIGHTS.keys()),
            "projected_100_tokens": 0,
            "pct_of_150m": 0.0,
            "max_full_batches_in_150m": 0,
        }
    overall_mean = sum(t["total_tokens"] for t in completed) / len(completed)
    by_bucket: dict[str, list[int]] = defaultdict(list)
    for t in completed:
        by_bucket[t["bucket"]].append(t["total_tokens"])
    bucket_means: dict[str, float] = {}
    imputed: list[str] = []
    projected = 0.0
    for b, weight in TOPOLOGY_WEIGHTS.items():
        if by_bucket.get(b):
            mean_val = sum(by_bucket[b]) / len(by_bucket[b])
        else:
            mean_val = overall_mean
            imputed.append(b)
        bucket_means[b] = round(mean_val, 1)
        projected += weight * mean_val
    projected_int = int(round(projected))
    pct = round(100.0 * projected_int / QUOTA_TOTAL_TOKENS, 2)
    max_batches = round(QUOTA_TOTAL_TOKENS / projected_int, 2) if projected_int > 0 else 0.0
    return {
        "formula": "38*CLI + 27*BIZ_1 + 12*BIZ_2 + 12*GUI_HTTP + 11*GUI_X11",
        "bucket_means": bucket_means,
        "bucket_counts": {b: len(by_bucket.get(b, [])) for b in TOPOLOGY_WEIGHTS},
        "imputed_buckets": imputed,
        "projected_100_tokens": projected_int,
        "pct_of_150m": pct,
        "max_full_batches_in_150m": max_batches,
    }


def analyze_job(job_dir: Path) -> dict[str, Any]:
    if not job_dir.is_dir():
        raise FileNotFoundError(f"Job directory not found: {job_dir}")
    job_res, _ = _read_json_safe(job_dir / "result.json")
    trial_dirs = sorted([d for d in job_dir.iterdir() if d.is_dir() and not d.name.startswith(".")])
    trials = [analyze_trial(d) for d in trial_dirs]

    n_total = len(trials)
    scored = [t for t in trials if t["reward"] is not None]
    n_pass = sum(1 for t in scored if t["pass"])
    mean_reward = round(sum(t["reward"] for t in scored) / len(scored), 4) if scored else 0.0
    pass_rate = round(n_pass / len(scored), 4) if scored else 0.0

    exec_vals = [t["exec_sec"] for t in trials if t["exec_sec"] is not None]
    avg_exec = round(sum(exec_vals) / len(exec_vals), 1) if exec_vals else 0.0
    total_tokens = sum(t["total_tokens"] for t in trials)
    avg_tokens = int(round(total_tokens / n_total)) if n_total else 0
    total_input = sum(t["n_input_tokens"] for t in trials)
    total_output = sum(t["n_output_tokens"] for t in trials)
    total_cache = sum(t["n_cache_tokens"] for t in trials)

    # Aggregate model mix
    model_mix: dict[str, dict[str, int]] = {}
    for t in trials:
        for m, stats in t["model_usage"].items():
            cur = model_mix.setdefault(m, {"input_tokens": 0, "output_tokens": 0, "cache_tokens": 0, "total_tokens": 0})
            for k in cur:
                cur[k] += int(stats.get(k, 0))

    # Aggregate stage latencies
    stage_acc: dict[str, list[float]] = defaultdict(list)
    for t in trials:
        for st, val in (t["stage_latencies"] or {}).items():
            if isinstance(val, (int, float)):
                stage_acc[st].append(float(val))
    stage_means = {st: round(sum(vs) / len(vs), 2) for st, vs in sorted(stage_acc.items())}

    # Schema / parity / anomaly counts
    atif_ok_count = sum(1 for t in trials if t["atif_valid"])
    parity_checked = [t for t in trials if t["token_parity_ok"] is not None]
    parity_ok_count = sum(1 for t in parity_checked if t["token_parity_ok"])
    anomaly_counts = Counter(a for t in trials for a in t["anomalies"])
    layer_counts = Counter(
        l for t in trials if t["attribution"] for l in t["attribution"].get("primary_layers", [])
    )
    undesirable_count = sum(1 for t in trials if t["undesirable_success"])
    versions = sorted({t["agent_version"] for t in trials if t["agent_version"] != "unknown"})

    started_at = str((job_res or {}).get("started_at") or "")
    projection = _project_100_task_burn(trials)

    return {
        "job_name": job_dir.name,
        "job_path": str(job_dir),
        "started_at": started_at,
        "agent_versions": versions,
        "n_trials": n_total,
        "n_scored": len(scored),
        "n_pass": n_pass,
        "n_confirmed": sum(1 for t in trials if t["confirmed"]),
        "n_exceptions": sum(1 for t in trials if t["status"] != "completed"),
        "avg_rate_wait_sec": round(sum(t["rate_wait_sec"] for t in trials) / n_total, 1) if n_total else 0.0,
        "rate_limit_errors": sum(t["rate_limit_errors"] for t in trials),
        "code_shas": sorted({t["code_sha"] for t in trials if t["code_sha"]}),
        "pass_rate": pass_rate,
        "mean_reward": mean_reward,
        "avg_exec_sec": avg_exec,
        "total_tokens": total_tokens,
        "total_input_tokens": total_input,
        "total_output_tokens": total_output,
        "total_cache_tokens": total_cache,
        "avg_tokens": avg_tokens,
        "cache_hit_ratio": round(total_cache / total_input, 4) if total_input > 0 else 0.0,
        "model_mix": model_mix,
        "stage_latency_means_sec": stage_means,
        "atif_valid_count": atif_ok_count,
        "token_parity_ok_count": parity_ok_count,
        "token_parity_checked_count": len(parity_checked),
        "undesirable_success_count": undesirable_count,
        "anomaly_counts": dict(anomaly_counts.most_common()),
        "primary_layer_counts": dict(layer_counts.most_common()),
        "quota_projection": projection,
        "trials": trials,
    }


def diff_jobs(base: dict[str, Any], cand: dict[str, Any]) -> dict[str, Any]:
    def _group(job: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
        g: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for t in job["trials"]:
            g[t["task_name"]].append(t)
        return g

    gb, gc = _group(base), _group(cand)
    all_tasks = sorted(set(gb) | set(gc))
    per_task: list[dict[str, Any]] = []
    for task in all_tasks:
        tb, tc = gb.get(task, []), gc.get(task, [])
        if not tb:
            per_task.append({"task_name": task, "change": "ONLY_CANDIDATE", "cand_reward": tc[0]["reward"]})
            continue
        if not tc:
            per_task.append({"task_name": task, "change": "ONLY_BASELINE", "base_reward": tb[0]["reward"]})
            continue
        rb = sum((t["reward"] or 0.0) for t in tb) / len(tb)
        rc = sum((t["reward"] or 0.0) for t in tc) / len(tc)
        pb = sum(1 for t in tb if t["pass"])
        pc = sum(1 for t in tc if t["pass"])
        tok_b = sum(t["total_tokens"] for t in tb) / len(tb)
        tok_c = sum(t["total_tokens"] for t in tc) / len(tc)
        ex_b = sum((t["exec_sec"] or 0.0) for t in tb) / len(tb)
        ex_c = sum((t["exec_sec"] or 0.0) for t in tc) / len(tc)
        if rc < rb - 1e-6:
            change = "REGRESSED"
        elif rc > rb + 1e-6:
            change = "IMPROVED"
        elif rc >= 1.0:
            change = "UNCHANGED_PASS"
        else:
            change = "UNCHANGED_FAIL"
        per_task.append({
            "task_name": task,
            "change": change,
            "base_reward": round(rb, 4),
            "cand_reward": round(rc, 4),
            "reward_delta": round(rc - rb, 4),
            "base_pass": f"{pb}/{len(tb)}",
            "cand_pass": f"{pc}/{len(tc)}",
            "token_delta": int(round(tok_c - tok_b)),
            "exec_sec_delta": round(ex_c - ex_b, 1),
        })

    base_anom = set(base["anomaly_counts"].keys())
    cand_anom = set(cand["anomaly_counts"].keys())
    return {
        "baseline_job": base["job_name"],
        "candidate_job": cand["job_name"],
        "pass_rate_delta": round(cand["pass_rate"] - base["pass_rate"], 4),
        "mean_reward_delta": round(cand["mean_reward"] - base["mean_reward"], 4),
        "avg_tokens_delta": cand["avg_tokens"] - base["avg_tokens"],
        "avg_exec_sec_delta": round(cand["avg_exec_sec"] - base["avg_exec_sec"], 1),
        "projected_100_delta": cand["quota_projection"]["projected_100_tokens"] - base["quota_projection"]["projected_100_tokens"],
        "new_anomalies": sorted(cand_anom - base_anom),
        "resolved_anomalies": sorted(base_anom - cand_anom),
        "per_task": per_task,
    }


def format_job_text(report: dict[str, Any]) -> str:
    proj = report["quota_projection"]
    lines = [
        f"=== EVAL REPORT: {report['job_name']} ===",
        f"Version: {','.join(report['agent_versions']) or 'unknown'} | Started: {report['started_at'] or 'n/a'}",
        f"Outcome: {report['n_pass']}/{report['n_scored']} pass ({report['pass_rate']*100:.1f}%) | Mean reward: {report['mean_reward']:.4f}",
        f"Done:    {report['n_confirmed']}/{report['n_trials']} confirmed by files and database | exceptions {report['n_exceptions']}"
        f" | code {','.join(report['code_shas']) or 'n/a'}",
        f"Limits:  {report['rate_limit_errors']} rate-limit errors | avg wait {report['avg_rate_wait_sec']:.1f}s per task",
        f"Runtime: avg {report['avg_exec_sec']:.1f}s | Tokens: total {report['total_tokens']:,} (avg {report['avg_tokens']:,}/trial, cache_hit={report['cache_hit_ratio']*100:.2f}%)",
        f"Schema:  ATIF-v1.8 {report['atif_valid_count']}/{report['n_trials']} | Token parity {report['token_parity_ok_count']}/{report['token_parity_checked_count']}",
        f"Quota:   100-task proj = {proj['projected_100_tokens']:,} ({proj['pct_of_150m']:.1f}% of 150M, ~{proj['max_full_batches_in_150m']} batches)",
    ]
    if proj.get("imputed_buckets"):
        lines.append(f"         (imputed buckets from overall mean: {', '.join(proj['imputed_buckets'])})")
    if report["model_mix"]:
        mix_str = ", ".join(f"{m}: {v['total_tokens']:,}" for m, v in sorted(report["model_mix"].items()))
        lines.append(f"Models:  {mix_str}")
    if report["stage_latency_means_sec"]:
        st_str = ", ".join(f"{k}={v}s" for k, v in report["stage_latency_means_sec"].items())
        lines.append(f"Stages:  {st_str}")
    if report["anomaly_counts"]:
        an_str = ", ".join(f"{k}={v}" for k, v in report["anomaly_counts"].items())
        lines.append(f"Flags:   {an_str}")
    if report["primary_layer_counts"]:
        ly_str = ", ".join(f"{k}={v}" for k, v in report["primary_layer_counts"].items())
        lines.append(f"Layers:  {ly_str}")
    lines.append("")
    lines.append(f"{'Task':<34} {'Bkt':<8} {'Rew':>6} {'p/f/g':<11} {'Sec':>6} {'Tokens':>9} {'LogsKB':>7} {'ATIF':<5} {'Par':<4} {'Flags / Primary'}")
    lines.append("-" * 120)
    for t in report["trials"]:
        rew_s = f"{t['reward']:.3f}" if t["reward"] is not None else "n/a"
        pfg_s = f"{t['p']}/{t['f']}/{t['g']}"
        sec_s = f"{t['exec_sec']:.1f}" if t["exec_sec"] is not None else "n/a"
        atif_s = "OK" if t["atif_valid"] else "BAD"
        par_s = "OK" if t["token_parity_ok"] is True else ("FAIL" if t["token_parity_ok"] is False else "-")
        flags = list(t["anomalies"])
        if t["attribution"]:
            flags.append(f"L={''.join(t['attribution']['primary_layers'])}")
        lines.append(
            f"{t['task_name']:<34} {t['bucket']:<8} {rew_s:>6} {pfg_s:<11} {sec_s:>6} {t['total_tokens']:>9,} {t['logs_dir_bytes']/1024:>7.1f} {atif_s:<5} {par_s:<4} {','.join(flags)}"
        )
    lines += ["", f"{'Task':<34} {'Confirmed':<10} {'DB rows':>7} {'Solver@':>8} {'Submit@':>8} {'RateWait':>9}  Ended / outcome", "-" * 120]
    for t in report["trials"]:
        lines.append(
            f"{t['task_name']:<34} {'yes' if t['confirmed'] else 'NO':<10} "
            f"{'-' if t['db_changes'] is None else t['db_changes']:>7} "
            f"{'-' if t['first_solver_sec'] is None else int(t['first_solver_sec']):>8} "
            f"{'-' if t['first_submit_sec'] is None else int(t['first_submit_sec']):>8} "
            f"{t['rate_wait_sec']:>8.0f}s  {t['termination'] or t['status']} / {t['completion'] or '-'}"
        )
    return "\n".join(lines)


def format_diff_text(diff: dict[str, Any]) -> str:
    lines = [
        f"=== REGRESSION DIFF: {diff['baseline_job']} -> {diff['candidate_job']} ===",
        f"Pass rate delta:   {diff['pass_rate_delta']*100:+.1f} pp",
        f"Mean reward delta: {diff['mean_reward_delta']:+.4f}",
        f"Avg tokens delta:  {diff['avg_tokens_delta']:+,}",
        f"Avg exec delta:    {diff['avg_exec_sec_delta']:+.1f}s",
        f"Proj 100-task:     {diff['projected_100_delta']:+,} tokens",
        f"New anomalies:     {', '.join(diff['new_anomalies']) or 'none'}",
        f"Resolved anomalies:{', '.join(diff['resolved_anomalies']) or 'none'}",
        "",
        f"{'Task':<34} {'Change':<15} {'Base':>6} {'Cand':>6} {'Delta':>7} {'TokDelta':>10} {'SecDelta':>9}",
        "-" * 96,
    ]
    for row in diff["per_task"]:
        br = f"{row['base_reward']:.3f}" if "base_reward" in row and row["base_reward"] is not None else "-"
        cr = f"{row['cand_reward']:.3f}" if "cand_reward" in row and row["cand_reward"] is not None else "-"
        rd = f"{row['reward_delta']:+.3f}" if "reward_delta" in row else "-"
        td = f"{row['token_delta']:+,}" if "token_delta" in row else "-"
        sd = f"{row['exec_sec_delta']:+.1f}" if "exec_sec_delta" in row else "-"
        lines.append(f"{row['task_name']:<34} {row['change']:<15} {br:>6} {cr:>6} {rd:>7} {td:>10} {sd:>9}")
    return "\n".join(lines)


_LEDGER_HEADER = """# Evaluation Ledger

Tracks benchmark runs, ATIF-v1.8 schema health, token parity, failure attribution layers, and **100-task topology-weighted token burn** against the **150M shared team quota**.

- **Projection formula:** `38*CLI + 27*BIZ_1 + 12*BIZ_2 + 12*GUI_HTTP + 11*GUI_X11` (missing buckets imputed from the job's overall mean).
- **9-layer attribution:** `M` Model · `E` Env · `T` Tool · `C` Context · `L` Lifecycle · `O` Observability · `V` Verification/Gate · `G` Governance/Budget · `B` Benchmark.

| Date (UTC) | Job | Ver | Pass | Mean Rew | Avg Sec | Avg Tok | Total Tok | Proj 100 (M / %150M) | ATIF | Parity | Top Flags | Primary Layers |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
"""


def append_ledger_row(ledger_path: Path, report: dict[str, Any]) -> None:
    if not ledger_path.exists() or ledger_path.stat().st_size == 0:
        ledger_path.parent.mkdir(parents=True, exist_ok=True)
        ledger_path.write_text(_LEDGER_HEADER, encoding="utf-8")
    proj = report["quota_projection"]
    date_str = (report["started_at"] or "")[:16].replace("T", " ") or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
    ver_str = ",".join(report["agent_versions"]) or "unknown"
    flags_str = ", ".join(f"{k}:{v}" for k, v in list(report["anomaly_counts"].items())[:4]) or "-"
    layers_str = ", ".join(f"{k}:{v}" for k, v in list(report["primary_layer_counts"].items())[:4]) or "-"
    row = (
        f"| {date_str} | `{report['job_name']}` | {ver_str} "
        f"| {report['n_pass']}/{report['n_scored']} | {report['mean_reward']:.3f} "
        f"| {report['avg_exec_sec']:.1f}s | {report['avg_tokens']:,} | {report['total_tokens']:,} "
        f"| {proj['projected_100_tokens']/1_000_000:.2f}M ({proj['pct_of_150m']:.1f}%) "
        f"| {report['atif_valid_count']}/{report['n_trials']} "
        f"| {report['token_parity_ok_count']}/{report['token_parity_checked_count']} "
        f"| confirmed {report['n_confirmed']}/{report['n_trials']}, 429s {report['rate_limit_errors']}, "
        f"wait {report['avg_rate_wait_sec']:.0f}s, code {','.join(report['code_shas']) or 'n/a'}; {flags_str} | {layers_str} |\n"
    )
    with ledger_path.open("a", encoding="utf-8") as fh:
        fh.write(row)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline evaluation report & regression diff for Track 2 jobs.")
    parser.add_argument("job", nargs="?", help="Path to a single job directory (e.g. jobs/examples_v4_fix3_run1)")
    parser.add_argument("--baseline", help="Baseline job directory for regression diff")
    parser.add_argument("--candidate", help="Candidate job directory for regression diff")
    parser.add_argument("--append-ledger", help="Append markdown summary row to ledger file (e.g. ../EVAL_LEDGER.md)")
    parser.add_argument("--min-pass", type=int, help="Exit 3 unless at least this many graded tasks score 1.0")
    parser.add_argument("--min-confirmed", type=int, help="Exit 3 unless at least this many tasks are confirmed complete")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON output")
    args = parser.parse_args(argv)

    if args.baseline or args.candidate:
        if not (args.baseline and args.candidate):
            parser.error("Both --baseline and --candidate must be supplied together.")
        base_report = analyze_job(Path(args.baseline))
        cand_report = analyze_job(Path(args.candidate))
        diff = diff_jobs(base_report, cand_report)
        if args.append_ledger:
            append_ledger_row(Path(args.append_ledger), cand_report)
        if args.json:
            print(json.dumps({"baseline": base_report, "candidate": cand_report, "diff": diff}, indent=2, ensure_ascii=False))
        else:
            print(format_diff_text(diff))
        return 0

    if not args.job:
        parser.error("Provide a job directory or --baseline/--candidate.")

    report = analyze_job(Path(args.job))
    if args.append_ledger:
        append_ledger_row(Path(args.append_ledger), report)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(format_job_text(report))
    if args.min_pass is not None and report["n_pass"] < args.min_pass:
        print(f"\nGATE NOT MET: {report['n_pass']} passed, {args.min_pass} required.")
        return 3
    if args.min_confirmed is not None and report["n_confirmed"] < args.min_confirmed:
        print(f"\nGATE NOT MET: {report['n_confirmed']} confirmed, {args.min_confirmed} required.")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
