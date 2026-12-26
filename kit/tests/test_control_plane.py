"""Tier 0 unit tests for vnpt_harness.control_plane (budget, guards, dispatcher, trajectory, memory, tools, router)."""

from __future__ import annotations

import os
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import openai
from harbor.models.agent.context import AgentContext

from vnpt_harness.control_plane import (
    BudgetAndTimeGovernor,
    BudgetExceededError,
    DecisionRouter,
    MAX_MAIN_LOOP_PRO_RESCUES,
    MemoryAndLivelockPlane,
    ModelDispatcher,
    PRO_RESCUE_MAX_TOKENS,
    RecoveryDecision,
    RouteDecision,
    TrajectoryLogger,
    build_base_tools,
    build_input_write_re,
    build_system_prompt,
    check_file_patch,
    check_file_write,
    check_manual_xlsx_xml_hack,
    check_python_writes_to_prefix,
    check_shell_command,
    check_solver_readonly,
    estimate_prompt_tokens,
    format_manifest_block,
    is_staged_output_solver_write,
    truncate_newest_turn,
)
from vnpt_harness.control_plane.context_builder import _format_portal_map_section
from vnpt_harness.stages.prober import EnvManifest
from vnpt_harness.stages.verifier_gate import GateVerdict


def _make_response(content: str = "ok", *, model: str = "v-swift", finish_reason: str = "stop", tool_calls=None, prompt_tokens: int = 100, completion_tokens: int = 20):
    msg = SimpleNamespace(content=content, reasoning_content=None, tool_calls=tool_calls or [])
    usage = SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens, prompt_tokens_details=None)
    choice = SimpleNamespace(message=msg, finish_reason=finish_reason)
    return SimpleNamespace(id="resp-1", model=model, choices=[choice], usage=usage)


class TestBudgetAndGuards(unittest.TestCase):
    def test_budget_defaults_and_metadata_init_from_none(self) -> None:
        gov = BudgetAndTimeGovernor()
        self.assertEqual(gov.max_tokens_budget, 480_000)
        self.assertTrue(gov.can_call_gui_critic())
        ctx = AgentContext()
        ctx.metadata = None  # Harbor often initializes metadata as None
        gov.record_usage("v-swift", 340_000, 10_000)
        self.assertTrue(gov.token_soft_warn())
        self.assertFalse(gov.token_budget_exceeded())
        gov.sync_context(ctx)
        self.assertIsInstance(ctx.metadata, dict)
        self.assertIn("vnpt_telemetry", ctx.metadata)
        self.assertEqual(ctx.n_input_tokens, 340_000)

    def test_output_guard_no_false_positive_on_print(self) -> None:
        code = "print('Expected destination: /app/output/report.csv')\nopen('/tmp/work/staged_output/report.csv', 'w').write('ok')\n"
        self.assertFalse(check_python_writes_to_prefix(code, "/app/output"))
        self.assertIsNone(check_solver_readonly(code, input_dirs=["/app/files"]))

    def test_output_guard_blocks_real_writes_and_http_mutations(self) -> None:
        bad_write = "with open('/app/output/a.json', 'w') as f:\n    f.write('{}')\n"
        self.assertTrue(check_python_writes_to_prefix(bad_write, "/app/output"))
        self.assertIsNotNone(check_solver_readonly(bad_write, input_dirs=["/app/files"]))

        for bad_net in (
            "import urllib.request\nreq = urllib.request.Request('http://shop.local/x', data=b'{}')\n",
            "import requests\nrequests.post('http://mail.local:8080/mail/send', json={})\n",
            "import subprocess\nsubprocess.run(['curl', '-X', 'POST', 'http://shop.local/a'])\n",
        ):
            self.assertIsNotNone(check_solver_readonly(bad_net, input_dirs=["/app/files"]), msg=bad_net)

    def test_safe_output_only_allows_output_but_blocks_http_and_inputs(self) -> None:
        self.assertIsNone(check_shell_command("cp /tmp/work/staged_output/a.json /app/output/a.json", commit_mode="safe_output_only"))
        self.assertIsNotNone(check_shell_command("curl -X POST http://mail.local/mail/send -d '{}'", commit_mode="safe_output_only"))
        in_re = build_input_write_re(["/app/chia_se"])
        self.assertIsNotNone(check_shell_command("python3 -c \"import shutil; shutil.move('/app/chia_se/a', '/tmp/a')\"", commit_mode="full_commit", input_write_re=in_re))
        self.assertIsNotNone(check_shell_command("python3 -c \"import os; os.remove('/app/chia_se/a')\"", commit_mode="full_commit", input_write_re=in_re))

    def test_write_file_blocks_empty_content(self) -> None:
        err = check_file_write("/tmp/work/s.py", "   ", commit_mode="readonly")
        self.assertIsNotNone(err)
        self.assertIn("empty", err.lower())

    def test_budget_can_retry_gate_45s_floor(self) -> None:
        now = [0.0]
        gov = BudgetAndTimeGovernor(timeout_sec=600.0, clock=lambda: now[0])
        now[0] = 550.0  # 50s remaining -> allowed (v5.1 floor is 45.0s)
        self.assertTrue(gov.can_retry_gate())
        now[0] = 555.0  # exactly 45.0s remaining -> allowed
        self.assertTrue(gov.can_retry_gate())
        now[0] = 556.0  # 44.0s remaining -> blocked
        self.assertFalse(gov.can_retry_gate())
        now[0] = 100.0
        gov.consume_gate_retry()
        gov.consume_gate_retry()
        self.assertFalse(gov.can_retry_gate())


class TestDispatcherAndTrajectory(unittest.IsolatedAsyncioTestCase):
    async def test_dispatcher_asserts_creds_and_detects_tier_collapse(self) -> None:
        gov = BudgetAndTimeGovernor()
        with self.assertRaises(ValueError):
            ModelDispatcher(base_url="", api_key="k", default_model_id="v-swift", governor=gov)
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=AsyncMock(return_value=_make_response()))))
        d = ModelDispatcher(base_url="http://example.invalid/v1", api_key="secret", default_model_id="v-swift", governor=gov, models_env="v-swift", client=client)
        self.assertIsNotNone(d.tier_collapse_warning)

    async def test_resolved_model_id_guards_and_sampling_defaults(self) -> None:
        gov = BudgetAndTimeGovernor()
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=AsyncMock(return_value=_make_response()))))
        d = ModelDispatcher(base_url="http://example.invalid/v1", api_key="secret", default_model_id="v-swift", governor=gov, models_env="org/v-flash,org/v-swift,org/v-pro", client=client)
        kw_pro, _, think_pro = d.build_request_kwargs(
            tier="v-pro",
            messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}],
            reasoning_effort="medium",
            enable_thinking=True,
        )
        self.assertTrue(think_pro)
        self.assertNotIn("extra_body", kw_pro)
        self.assertEqual(kw_pro["temperature"], 1.0)
        self.assertEqual(kw_pro["top_p"], 0.95)

        kw_swift, _, think_sw = d.build_request_kwargs(
            tier="v-swift",
            messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}],
            reasoning_effort="medium",
            enable_thinking=False,
        )
        self.assertFalse(think_sw)
        self.assertNotIn("reasoning_effort", kw_swift)
        self.assertEqual(kw_swift["temperature"], 0.2)
        self.assertEqual(kw_swift["top_p"], 1.0)

        kw_swift_think, _, think_sw_on = d.build_request_kwargs(
            tier="v-swift",
            messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}],
            enable_thinking=True,
        )
        self.assertTrue(think_sw_on)
        self.assertEqual(kw_swift_think["temperature"], 1.0)
        self.assertEqual(kw_swift_think["top_p"], 0.95)

        kw_swift_custom, _, _ = d.build_request_kwargs(
            tier="v-swift",
            messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}],
            enable_thinking=False,
            temperature=0.35,
        )
        self.assertEqual(kw_swift_custom["temperature"], 0.35)
        self.assertEqual(kw_swift_custom["top_p"], 1.0)

    async def test_dispatcher_v51_max_tokens_floors(self) -> None:
        gov = BudgetAndTimeGovernor()
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=AsyncMock(return_value=_make_response()))))
        d = ModelDispatcher(
            base_url="http://example.invalid/v1",
            api_key="secret",
            default_model_id="v-swift",
            governor=gov,
            models_env="org/v-flash,org/v-swift,org/v-pro",
            client=client,
        )
        msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}]

        # v-pro + reasoning_effort="low": must respect 2560 (NOT inflate to 8192!) and floor at 2048.
        kw_low_2560, eff_low, _ = d.build_request_kwargs(tier="v-pro", messages=msgs, reasoning_effort="low", max_tokens=2560)
        self.assertEqual(eff_low, "low")
        self.assertEqual(kw_low_2560["max_tokens"], 2560)

        kw_low_small, _, _ = d.build_request_kwargs(tier="v-pro", messages=msgs, reasoning_effort="low", max_tokens=1024)
        self.assertEqual(kw_low_small["max_tokens"], 2048)

        # v-pro + medium/xhigh: must still enforce >= 8192 floor and preserve higher caller caps (12288).
        kw_med, _, _ = d.build_request_kwargs(tier="v-pro", messages=msgs, reasoning_effort="medium", max_tokens=2560)
        self.assertEqual(kw_med["max_tokens"], 8192)
        kw_xhigh, _, _ = d.build_request_kwargs(tier="v-pro", messages=msgs, reasoning_effort="xhigh", max_tokens=4096)
        self.assertEqual(kw_xhigh["max_tokens"], 8192)
        kw_med_big, _, _ = d.build_request_kwargs(tier="v-pro", messages=msgs, reasoning_effort="medium", max_tokens=12288)
        self.assertEqual(kw_med_big["max_tokens"], 12288)

        # Non-pro + enable_thinking=True: floor is 4096 (NOT 8192!), preserving 6144.
        kw_sw_think_low, _, th_sw = d.build_request_kwargs(tier="v-swift", messages=msgs, enable_thinking=True, max_tokens=2048)
        self.assertTrue(th_sw)
        self.assertEqual(kw_sw_think_low["max_tokens"], 4096)
        kw_sw_think_6144, _, _ = d.build_request_kwargs(tier="v-swift", messages=msgs, enable_thinking=True, max_tokens=6144)
        self.assertEqual(kw_sw_think_6144["max_tokens"], 6144)

    async def test_permanent_429_raises_budget_exceeded_without_retry(self) -> None:
        gov = BudgetAndTimeGovernor()
        req = httpx.Request("POST", "http://example.invalid/v1/chat/completions")
        resp = httpx.Response(429, request=req, json={"error": {"message": "Total token quota exhausted"}})
        exc = openai.RateLimitError("quota exhausted", response=resp, body={"error": {"message": "Total token quota exhausted"}})
        mock_create = AsyncMock(side_effect=exc)
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=mock_create)))
        d = ModelDispatcher(base_url="http://example.invalid/v1", api_key="secret", default_model_id="v-swift", governor=gov, client=client)
        with self.assertRaises(BudgetExceededError):
            await d.complete(tier="v-swift", messages=[{"role": "system", "content": "s"}, {"role": "user", "content": "u"}])
        self.assertEqual(mock_create.call_count, 1)

    async def test_two_phase_trajectory_and_secret_scrubbing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            traj = TrajectoryLogger(logs_dir=Path(td), agent_name="vnpt", agent_version="5.0.0", api_key="sk-TEST-SECRET")
            traj.register_secret("tok-GUI-999")
            p_id = traj.begin_agent_step(
                message="calling tool",
                model_name="v-swift",
                response_id="r1",
                stage="extract_plan",
                tool_calls=[{"id": "c1", "name": "run_shell", "arguments": {"command": "echo hi"}}],
                prompt_tokens=100,
                completion_tokens=10,
            )
            c_id = traj.record_subcall_step(
                stage="vision_inspect",
                model_name="v-flash",
                response_id="r2",
                message="Authorization: Bearer tok-GUI-999 Cookie: session=abc123456 sk-TEST-SECRET",
                parent_step_id=p_id,
                parent_tool_call_id="c1",
                prompt_tokens=50,
                completion_tokens=5,
            )
            self.assertGreater(c_id, p_id)
            traj.append_step_observation(p_id, "c1", "ok", tool_latency_ms=12, exit_code=0)
            traj.finish_agent_step(p_id, cognitive={"phase": "NORMAL"})
            data = json.loads((Path(td) / "trajectory.json").read_text(encoding="utf-8"))
            raw = json.dumps(data)
            self.assertNotIn("sk-TEST-SECRET", raw)
            self.assertNotIn("tok-GUI-999", raw)
            self.assertIn("logs_dir_bytes", data["final_metrics"]["extra"])

    async def test_v53_dispatcher_strips_reasoning_content_from_raw_message_dict(self) -> None:
        gov = BudgetAndTimeGovernor()

        class _FakeMsg:
            content = "done"
            reasoning_content = "internal chain of thought"
            tool_calls = []

            def model_dump(self, exclude_none=True):
                return {
                    "role": "assistant",
                    "content": self.content,
                    "reasoning_content": self.reasoning_content,
                }

        fake_resp = SimpleNamespace(
            id="resp-r1",
            model="v-swift",
            choices=[SimpleNamespace(message=_FakeMsg(), finish_reason="stop")],
            usage=SimpleNamespace(prompt_tokens=50, completion_tokens=15, prompt_tokens_details=None),
        )
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=AsyncMock(return_value=fake_resp))))
        d = ModelDispatcher(base_url="http://example.invalid/v1", api_key="secret", default_model_id="v-swift", governor=gov, client=client)
        res = await d.complete(tier="v-swift", messages=[{"role": "system", "content": "s"}, {"role": "user", "content": "u"}])
        self.assertEqual(res.reasoning_content, "internal chain of thought")
        self.assertNotIn("reasoning_content", res.raw_message_dict)


class TestMemoryToolsAndRouter(unittest.TestCase):
    def test_memory_token_est_truncation_and_dynamic_cache_invalidation(self) -> None:
        est = estimate_prompt_tokens([{"role": "user", "content": "x" * 2700}], tools=build_base_tools(False), max_tokens=1000)
        self.assertGreater(est, 2000)
        hist = [{"role": "tool", "tool_call_id": "c1", "content": "A" * 9000}]
        self.assertTrue(truncate_newest_turn(hist, max_chars=500))
        self.assertLess(len(hist[0]["content"]), 1000)

        mem = MemoryAndLivelockPlane()
        mem.store_read_cache("run_shell", "cat /app/chia_se/a.txt", 1, "hello", paths={"/app/chia_se/a.txt"})
        mem.invalidate_read_cache("/app/chia_se/a.txt", input_dirs=["/app/chia_se"])
        # Protected input dir should NOT be invalidated by unrelated write!
        self.assertIsNotNone(mem.lookup_read_cache("run_shell", "cat /app/chia_se/a.txt"))

    def test_static_tools_and_router_no_low_compiler_downgrade(self) -> None:
        t_cli = [t["function"]["name"] for t in build_base_tools(False)]
        self.assertIn("run_shell", t_cli)
        self.assertIn("batch_inspect_documents", t_cli)
        self.assertNotIn("gui_observe", t_cli)
        t_gui = [t["function"]["name"] for t in build_base_tools(True)]
        self.assertIn("gui_act_commit", t_gui)

        gov = BudgetAndTimeGovernor()
        router = DecisionRouter(governor=gov)
        manifest = EnvManifest(
            topology="BIZ_HTTP",
            hosts=["shop.local"],
            policy_docs=[{"path": "/app/files/quy_che.pdf", "text": "policy"}],
            input_dirs=["/app/files"],
        )
        route, cards = router.route_initial("Tính doanh số thuần tháng 9 và kiểm tra quy chế", manifest)
        self.assertEqual(route.compiler_effort, "medium")
        self.assertIn("http_portal", [c.id for c in cards])

    def test_router_v51_never_escalates_main_loop_to_vpro_and_nudges_policy_solver(self) -> None:
        gov = BudgetAndTimeGovernor()
        router = DecisionRouter(governor=gov)
        manifest = EnvManifest(
            topology="BIZ_HTTP",
            hosts=["shop.local"],
            policy_docs=[{"path": "/app/files/quy_che.pdf", "text": "policy"}],
            input_dirs=["/app/files"],
        )
        route, _ = router.route_initial("Đối chiếu quy chế doanh số", manifest)
        self.assertTrue(route.needs_upfront_policy)

        # 1. v5.4.0 capped main-loop v-pro rescue (cap=3, reasoning_effort="low") vs fallback to v-swift at cap.
        self.assertEqual(MAX_MAIN_LOOP_PRO_RESCUES, 3)
        self.assertEqual(PRO_RESCUE_MAX_TOKENS, 3072)
        for kwargs, expected in (
            ({"route": route, "livelock_alert": "STUCK"}, ("v-swift", True, None)),
            ({"route": route, "consecutive_semantic_errors": 3}, ("v-swift", False, None)),
            ({"route": route, "consecutive_errors": 4, "pro_rescue_turns": 0}, ("v-pro", False, "low")),
            ({"route": route, "consecutive_errors": 4, "pro_rescue_turns": 3}, ("v-swift", False, None)),
            ({"route": route, "livelock_count": 2, "pro_rescue_turns": 0}, ("v-pro", False, "low")),
            ({"route": route, "livelock_count": 2, "pro_rescue_turns": 3}, ("v-swift", False, None)),
            (
                {
                    "route": route,
                    "recovery_override": RecoveryDecision(
                        action="ESCALATE_TIER", target_tier="v-pro", enable_thinking=False, reasoning_effort="low"
                    ),
                    "pro_rescue_turns": 0,
                },
                ("v-pro", False, "low"),
            ),
            (
                {
                    "route": route,
                    "recovery_override": RecoveryDecision(
                        action="ESCALATE_TIER", target_tier="v-pro", enable_thinking=False, reasoning_effort="low"
                    ),
                    "pro_rescue_turns": 3,
                },
                ("v-swift", True, None),
            ),
        ):
            self.assertEqual(router.select_turn_tier(**kwargs), expected, msg=f"Unexpected tier for {kwargs}")

        # 2. decide_gate_recovery on POLICY_SOLVER uses capped v-pro rescue while available, then falls back to v-swift thinking.
        gate_rec_pro = router.decide_gate_recovery(
            GateVerdict(verdict="REJECT", failure_layer="POLICY_SOLVER", defect="wrong deduction"),
            manifest=manifest,
            can_retry=True,
            critic_id="c1",
        )
        self.assertEqual(gate_rec_pro.action, "REPLAN_POLICY")
        self.assertEqual(gate_rec_pro.target_tier, "v-pro")
        self.assertFalse(gate_rec_pro.enable_thinking)
        self.assertEqual(gate_rec_pro.reasoning_effort, "low")

        for _ in range(MAX_MAIN_LOOP_PRO_RESCUES):
            gov.consume_pro_rescue()
        gate_rec_fb = router.decide_gate_recovery(
            GateVerdict(verdict="REJECT", failure_layer="POLICY_SOLVER", defect="wrong deduction"),
            manifest=manifest,
            can_retry=True,
            critic_id="c2",
        )
        self.assertEqual(gate_rec_fb.action, "REPLAN_POLICY")
        self.assertEqual(gate_rec_fb.target_tier, "v-swift")
        self.assertTrue(gate_rec_fb.enable_thinking)
        self.assertIsNone(gate_rec_fb.reasoning_effort)

        # 3. decide_loop_recovery after pro rescue cap stays on v-swift with thinking enabled.
        for _ in range(3):
            lr = router.decide_loop_recovery(
                phase="NORMAL",
                livelock_alert="REPEAT",
                consecutive_errors=3,
                consecutive_semantic_errors=2,
                commit_unlocked=False,
                step_idx=5,
                max_steps=60,
                manifest=manifest,
                route=route,
                solver_compiled=False,
            )
            self.assertIsNotNone(lr)
            assert lr is not None
            self.assertEqual(lr.target_tier, "v-swift")
            self.assertTrue(lr.enable_thinking)
            self.assertIsNone(lr.reasoning_effort)
            if lr.action == "ESCALATE_TIER":
                gov.consume_loop_escalation()

        # 4. Proactive compile_policy_solver nudge starts at min(8, extract_turn_budget) every 4 turns (8, 12, 16, 20, ...).
        for step in (7, 9, 11, 13, 15):
            self.assertIsNone(
                router.decide_loop_recovery(
                    phase="NORMAL",
                    livelock_alert=None,
                    consecutive_errors=0,
                    consecutive_semantic_errors=0,
                    commit_unlocked=False,
                    step_idx=step,
                    max_steps=60,
                    manifest=manifest,
                    route=route,
                    solver_compiled=False,
                ),
                msg=f"Should not nudge at step_idx={step}",
            )
        for step in (8, 12, 16, 20):
            nudge = router.decide_loop_recovery(
                phase="NORMAL",
                livelock_alert=None,
                consecutive_errors=0,
                consecutive_semantic_errors=0,
                commit_unlocked=False,
                step_idx=step,
                max_steps=60,
                manifest=manifest,
                route=route,
                solver_compiled=False,
            )
            self.assertIsNotNone(nudge, msg=f"Expected nudge at step_idx={step}")
            assert nudge is not None
            self.assertEqual(nudge.action, "CONTINUE")
            self.assertIn("compile_policy_solver", nudge.notice)
            self.assertIn("/tmp/work/extracted/", nudge.notice)
            if step >= route.extract_turn_budget:
                self.assertIn(f"[extract_turn_budget={route.extract_turn_budget} exceeded]", nudge.notice)

        # Suppressed when solver_compiled=True, commit_unlocked=True, or manifest.is_gui=True.
        self.assertIsNone(
            router.decide_loop_recovery(
                phase="NORMAL", livelock_alert=None, consecutive_errors=0, consecutive_semantic_errors=0,
                commit_unlocked=False, step_idx=8, max_steps=60, manifest=manifest, route=route, solver_compiled=True,
            )
        )
        self.assertIsNone(
            router.decide_loop_recovery(
                phase="NORMAL", livelock_alert=None, consecutive_errors=0, consecutive_semantic_errors=0,
                commit_unlocked=True, step_idx=8, max_steps=60, manifest=manifest, route=route, solver_compiled=False,
            )
        )
        gui_manifest = EnvManifest(topology="GUI_HTTP")
        self.assertIsNone(
            router.decide_loop_recovery(
                phase="NORMAL", livelock_alert=None, consecutive_errors=0, consecutive_semantic_errors=0,
                commit_unlocked=False, step_idx=8, max_steps=60, manifest=gui_manifest, route=route, solver_compiled=False,
            )
        )

    def test_context_builder_portal_map_and_turn_latency_discipline(self) -> None:
        pmap = [
            {
                "url": "http://shop.local:8080/",
                "final_url": "http://shop.local:8080/dashboard",
                "status": 200,
                "ok": True,
                "title": "VNPT Shop Admin",
                "saved_html": "/tmp/work/extracted/portal_0.html",
                "links": [{"href": "http://shop.local:8080/orders", "text": "Orders"}],
                "forms": [{"action": "/orders/export", "method": "POST", "inputs": ["month:text"]}],
                "api_endpoints": ["/api/v1/orders"],
                "text_preview": "Monthly sales summary dashboard.",
            }
        ]
        manifest = EnvManifest(topology="BIZ_HTTP", hosts=["shop.local"], portal_map=pmap)
        block = format_manifest_block("Check shop orders", manifest)
        self.assertIn("### PRE-FETCHED PORTAL MAP (/tmp/work/portal_map.json)", block)
        self.assertIn("do NOT waste turns on `mkdir -p`, `cat /app/.session`, or re-fetching root pages", block)
        self.assertIn("saved_html: /tmp/work/extracted/portal_0.html", block)
        self.assertIn("VNPT Shop Admin", block)
        self.assertIn("http://shop.local:8080/orders", block)

        # Oversized portal_map stays strictly <= 2500 chars.
        huge_pmap = [
            {
                "url": f"http://svc{i}.local:8080/page",
                "final_url": f"http://svc{i}.local:8080/page",
                "status": 200,
                "ok": True,
                "title": f"Service {i} " + ("Title " * 10),
                "links": [{"href": f"http://svc{i}.local:8080/l/{j}", "text": f"Link {j}"} for j in range(25)],
                "forms": [{"action": f"/f/{j}", "method": "POST", "inputs": ["a:text", "b:text"]} for j in range(10)],
                "api_endpoints": [f"/api/v1/ep/{j}" for j in range(15)],
                "text_preview": "Detailed text content. " * 40,
            }
            for i in range(4)
        ]
        section = _format_portal_map_section(huge_pmap, max_chars=2500)
        self.assertLessEqual(len(section), 2500)

        # Empty portal_map omits the section.
        empty_block = format_manifest_block("Simple CLI", EnvManifest(topology="CLI_DATA"))
        self.assertNotIn("PRE-FETCHED PORTAL MAP", empty_block)

        # System prompt and run_shell tool include zero-chatter + 2-Step Inspect-DOM-Then-Batch + patch_file.
        sys_prompt = build_system_prompt([], manifest, route=RouteDecision(topology="BIZ_HTTP", needs_upfront_policy=True))
        self.assertIn("Turn-Latency Discipline", sys_prompt)
        self.assertIn("2-Step Inspect-DOM-Then-Batch", sys_prompt)
        self.assertIn("Emit tool calls directly with zero narrative prose before tool calls.", sys_prompt)
        self.assertIn("patch_file", sys_prompt)
        self.assertIn("compile_policy_solver", sys_prompt)
        run_shell_desc = [t["function"]["description"] for t in build_base_tools(False) if t["function"]["name"] == "run_shell"][0]
        self.assertLessEqual(len(run_shell_desc), 320)
        self.assertIn("Batch multi-URL/file reads into one Python script", run_shell_desc)
        self.assertIn("patch_file", run_shell_desc)
        self.assertIn("commit_mode", run_shell_desc)

        # v5.3 portal_map renders saved_json and attachments.
        pmap_v53 = [
            {
                **pmap[0],
                "saved_json": "/tmp/work/extracted/portal_0.json",
                "attachments": [{"url": "http://shop.local:8080/files/policy.pdf", "text": "Policy PDF"}],
            }
        ]
        sec_v53 = _format_portal_map_section(pmap_v53, max_chars=2500)
        self.assertIn("saved_json: /tmp/work/extracted/portal_0.json", sec_v53)
        self.assertIn("attachments:", sec_v53)
        self.assertIn("http://shop.local:8080/files/policy.pdf", sec_v53)

    def test_router_v52_needs_upfront_policy_only_with_policy_docs(self) -> None:
        gov = BudgetAndTimeGovernor()
        router = DecisionRouter(governor=gov)

        # 1. Policy-free EXCEL_CALC (like d2: xlsx/csv only, no PDF/DOCX/policy_docs) -> needs_upfront_policy=False.
        m_excel = EnvManifest(
            topology="CLI_DATA",
            input_dirs=["/app/files"],
            input_files=[
                {"path": "/app/files/bang_luong.xlsx", "name": "bang_luong.xlsx", "ext": ".xlsx", "size": 12000},
                {"path": "/app/files/cham_cong.csv", "name": "cham_cong.csv", "ext": ".csv", "size": 4000},
            ],
            xlsx_docs=[{"path": "/app/files/bang_luong.xlsx", "sheets": ["Sheet1"]}],
            policy_docs=[],
        )
        r_excel, _ = router.route_initial("Điền bảng tính Excel và xuất file xlsx kết quả", m_excel)
        self.assertEqual(r_excel.task_type, "EXCEL_CALC")
        self.assertFalse(r_excel.needs_upfront_policy)

        # 2. Policy-free XML-only task (no PDF/DOCX/policy_docs) -> needs_upfront_policy=False.
        m_xml = EnvManifest(
            topology="CLI_DATA",
            input_dirs=["/app/files"],
            input_files=[{"path": "/app/files/hd_01.xml", "name": "hd_01.xml", "ext": ".xml", "size": 3000}],
            policy_docs=[],
        )
        r_xml, _ = router.route_initial("Tổng hợp dữ liệu hóa đơn XML", m_xml)
        self.assertFalse(r_xml.needs_upfront_policy)

        # 3. Policy-free BIZ_HTTP task -> needs_upfront_policy=False.
        m_biz_nopol = EnvManifest(
            topology="BIZ_HTTP",
            hosts=["shop.local"],
            input_dirs=["/app/files"],
            input_files=[],
            policy_docs=[],
        )
        r_biz_nopol, _ = router.route_initial("Export all orders from http://shop.local:8080/orders", m_biz_nopol)
        self.assertFalse(r_biz_nopol.needs_upfront_policy)

        # 4. v5.4.0: pure local MEDIUM CLI .pdf/.docx without HTTP/XLSX/HARD -> needs_upfront_policy=False.
        for ext, fname in ((".pdf", "quy_che.pdf"), (".docx", "thong_bao.docx")):
            m_doc = EnvManifest(
                topology="CLI_DATA",
                input_dirs=["/app/files"],
                input_files=[{"path": f"/app/files/{fname}", "name": fname, "ext": ext, "size": 8000}],
                policy_docs=[],
            )
            r_doc, _ = router.route_initial("Compute net totals", m_doc)
            self.assertEqual(r_doc.difficulty, "MEDIUM")
            self.assertFalse(r_doc.needs_upfront_policy, msg=f"Expected needs_upfront_policy=False for local MEDIUM CLI {ext}")

        # 5. Non-GUI task with policy docs + (BIZ_HTTP OR XLSX OR HARD) -> needs_upfront_policy=True.
        m_pol_http = EnvManifest(
            topology="BIZ_HTTP",
            hosts=["shop.local"],
            input_dirs=["/app/files"],
            policy_docs=[{"path": "/app/files/policy.txt", "text": "rules"}],
        )
        r_pol_http, _ = router.route_initial("Apply policy", m_pol_http)
        self.assertTrue(r_pol_http.needs_upfront_policy)

        m_pol_xlsx = EnvManifest(
            topology="CLI_DATA",
            input_dirs=["/app/files"],
            input_files=[
                {"path": "/app/files/policy.pdf", "name": "policy.pdf", "ext": ".pdf", "size": 5000},
                {"path": "/app/files/table.xlsx", "name": "table.xlsx", "ext": ".xlsx", "size": 9000},
            ],
            xlsx_docs=[{"path": "/app/files/table.xlsx", "sheets": ["Sheet1"]}],
        )
        r_pol_xlsx, _ = router.route_initial("Apply policy to workbook", m_pol_xlsx)
        self.assertTrue(r_pol_xlsx.needs_upfront_policy)

        m_pol_hard = EnvManifest(
            topology="CLI_DATA",
            input_dirs=["/app/files"],
            policy_docs=[
                {"path": "/app/files/policy1.pdf", "text": "rules"},
                {"path": "/app/files/policy2.pdf", "text": "addendum"},
            ],
        )
        r_pol_hard, _ = router.route_initial("Apply policy", m_pol_hard)
        self.assertEqual(r_pol_hard.difficulty, "HARD")
        self.assertTrue(r_pol_hard.needs_upfront_policy)

        # 6. GUI task never sets needs_upfront_policy=True even when policy_docs exist.
        m_gui = EnvManifest(
            topology="GUI_HTTP",
            policy_docs=[{"path": "/app/files/quy_che.pdf", "text": "rules"}],
        )
        r_gui, _ = router.route_initial("Approve items on GUI", m_gui)
        self.assertFalse(r_gui.needs_upfront_policy)

    def test_v53_memory_strips_reasoning_collapses_run_shell_and_detects_cache_livelock_and_batch_nudge(self) -> None:
        mem = MemoryAndLivelockPlane(window_turns=14)
        long_cmd = "python3 -c '" + ("x = 1234567890\n" * 220) + "'"
        mid_cmd = "python3 -c '" + ("y = 123456\n" * 180) + "'"
        self.assertGreater(len(long_cmd), 3000)
        self.assertLessEqual(len(mid_cmd), 3000)
        raw_history = [
            {
                "role": "assistant",
                "content": "",
                "reasoning_content": "private chain of thought that must not re-enter prompt",
                "tool_calls": [
                    {"id": "c0", "type": "function", "function": {"name": "run_shell", "arguments": json.dumps({"command": long_cmd})}},
                    {"id": "c0b", "type": "function", "function": {"name": "run_shell", "arguments": json.dumps({"command": mid_cmd})}},
                ],
            },
            {"role": "tool", "tool_call_id": "c0", "content": "ok0"},
            {"role": "tool", "tool_call_id": "c0b", "content": "ok0b"},
            {
                "role": "assistant",
                "content": "",
                "reasoning_content": "second thought",
                "tool_calls": [
                    {"id": "c1", "type": "function", "function": {"name": "run_shell", "arguments": json.dumps({"command": long_cmd})}}
                ],
            },
            {"role": "tool", "tool_call_id": "c1", "content": "ok1"},
        ]
        # Add 5 more turns (7 total) so turn 0 is >= RECENT_FULL_WF_TURNS (6) old while turn 1 is still fresh.
        for i in range(2, 7):
            raw_history.extend([
                {
                    "role": "assistant",
                    "content": "",
                    "reasoning_content": f"thought {i}",
                    "tool_calls": [
                        {"id": f"c{i}", "type": "function", "function": {"name": "run_shell", "arguments": json.dumps({"command": f"ls /tmp/work/{i}"})}}
                    ],
                },
                {"role": "tool", "tool_call_id": f"c{i}", "content": f"ok{i}"},
            ])
        msgs = mem.build_messages(
            system_prompt="sys",
            pinned_task_block="task",
            raw_history=raw_history,
        )
        assistant_msgs = [m for m in msgs if m.get("role") == "assistant"]
        self.assertEqual(len(assistant_msgs), 7)
        for am in assistant_msgs:
            self.assertNotIn("reasoning_content", am)
        # Turn 0 is >= 6 turns old (full_wf_cutoff = 7 - 6 = 1): >3000c collapsed, <=3000c preserved.
        aged_long = json.loads(assistant_msgs[0]["tool_calls"][0]["function"]["arguments"])
        self.assertIn("[collapsed aged run_shell", aged_long["command"])
        aged_mid = json.loads(assistant_msgs[0]["tool_calls"][1]["function"]["arguments"])
        self.assertEqual(aged_mid["command"], mid_cmd)
        # Turn 1 is within RECENT_FULL_WF_TURNS=6: >3000c preserved.
        recent_long = json.loads(assistant_msgs[1]["tool_calls"][0]["function"]["arguments"])
        self.assertEqual(recent_long["command"], long_cmd)
        recent_args = json.loads(assistant_msgs[-1]["tool_calls"][0]["function"]["arguments"])
        self.assertEqual(recent_args["command"], "ls /tmp/work/6")

        # v5.3.1 load_bookmark tool description reflects <= 7K cap.
        bm_desc = [t["function"]["description"] for t in build_base_tools(False) if t["function"]["name"] == "load_bookmark"][0]
        self.assertIn("7K", bm_desc)

        # Consecutive identical-mutation LIVELOCK ALERT (e.g., repeated `cp` loop) without blocking distinct mutations.
        mem_mut = MemoryAndLivelockPlane()
        m1 = mem_mut.record_and_check(
            tool_name="run_shell",
            args={"command": "cp /tmp/work/staged_output/a.xlsx /app/output/a.xlsx"},
            output_text="EXIT=0\nSTDOUT:\n\nSTDERR:\n",
            is_mutation=True,
        )
        self.assertIsNone(m1)
        m2 = mem_mut.record_and_check(
            tool_name="run_shell",
            args={"command": "cp /tmp/work/staged_output/a.xlsx /app/output/a.xlsx"},
            output_text="EXIT=0\nSTDOUT:\n\nSTDERR:\n",
            is_mutation=True,
        )
        self.assertIsNotNone(m2)
        assert m2 is not None
        self.assertIn("LIVELOCK ALERT", m2)
        self.assertIn("Mutating call", m2)
        m3 = mem_mut.record_and_check(
            tool_name="run_shell",
            args={"command": "cp /tmp/work/staged_output/b.xlsx /app/output/b.xlsx"},
            output_text="EXIT=0\nSTDOUT:\n\nSTDERR:\n",
            is_mutation=True,
        )
        self.assertIsNone(m3)

        # Cache-hit livelock: >=2 [READ CACHE HIT]/[DEDUP CACHE HIT] within last 4 turns triggers LIVELOCK ALERT.
        mem_cache = MemoryAndLivelockPlane()
        a1 = mem_cache.record_and_check(
            tool_name="run_shell",
            args={"command": "cat /app/files/a.txt"},
            output_text="[READ CACHE HIT from step 1]\nalpha",
            is_mutation=False,
        )
        self.assertIsNone(a1)
        a2 = mem_cache.record_and_check(
            tool_name="run_shell",
            args={"command": "cat /app/files/b.txt"},
            output_text="[DEDUP CACHE HIT: identical 2000 chars already shown at turn T2]",
            is_mutation=False,
        )
        self.assertIsNotNone(a2)
        assert a2 is not None
        self.assertIn("LIVELOCK ALERT", a2)
        self.assertIn("[READ CACHE HIT]/[DEDUP CACHE HIT]", a2)

        # Micro-shell BATCHING NUDGE after 3 consecutive single-URL curl/html-fetch/micro-cat calls;
        # router must NOT enable thinking or escalate on BATCHING NUDGE.
        mem_micro = MemoryAndLivelockPlane()
        cmds = [
            "curl -s http://shop.local:8080/order/1",
            "python3 /tmp/work/extract.py html-fetch http://shop.local:8080/order/2",
            "cat /tmp/work/extracted/item3.json",
        ]
        alerts = [
            mem_micro.record_and_check(
                tool_name="run_shell",
                args={"command": cmd},
                output_text=f"unique output payload {idx}\nline_{idx}_b\nline_{idx}_c",
                is_mutation=False,
            )
            for idx, cmd in enumerate(cmds)
        ]
        self.assertIsNone(alerts[0])
        self.assertIsNone(alerts[1])
        self.assertIsNotNone(alerts[2])
        assert alerts[2] is not None
        self.assertTrue(alerts[2].startswith("BATCHING NUDGE"))

        gov = BudgetAndTimeGovernor()
        router = DecisionRouter(governor=gov)
        route = RouteDecision(topology="BIZ_HTTP", difficulty="MEDIUM")
        tier, thinking, effort = router.select_turn_tier(route=route, livelock_alert=alerts[2])
        self.assertEqual((tier, thinking, effort), ("v-swift", False, None))
        lr = router.decide_loop_recovery(
            phase="NORMAL",
            livelock_alert=alerts[2],
            consecutive_errors=0,
            consecutive_semantic_errors=0,
            commit_unlocked=False,
            step_idx=3,
            max_steps=60,
            manifest=EnvManifest(topology="BIZ_HTTP"),
            route=route,
            solver_compiled=False,
        )
        self.assertIsNone(lr)

    def test_v53_ast_check_solver_readonly_and_staged_output_helper(self) -> None:
        # Declarative JSON plan dict with POST method and /mail/send URL MUST be allowed!
        declarative_plan_solver = (
            "import json, urllib.request\n"
            "data = urllib.request.urlopen('http://shop.local:8080/orders').read()\n"
            "plan = [{'method': 'POST', 'url': 'http://mail.local:8080/mail/send', 'to': 'a@b.local', 'body': 'ok'}]\n"
            "with open('/tmp/work/staged_output/email_plan.json', 'w') as f:\n"
            "    json.dump(plan, f)\n"
        )
        self.assertIsNone(check_solver_readonly(declarative_plan_solver, input_dirs=["/app/files"]))

        # Real mutating calls across urllib, requests, httpx, http.client, subprocess, os.system MUST be blocked.
        for bad_code in (
            "import urllib.request\nurllib.request.Request('http://shop.local/x', method='POST')\n",
            "import urllib.request\nurllib.request.urlopen('http://shop.local/x', data=b'k=v')\n",
            "import httpx\nhttpx.delete('http://shop.local/items/1')\n",
            "def f(session):\n    return session.patch('http://shop.local/items/1', json={'a': 1})\n",
            "import http.client\nc = http.client.HTTPConnection('shop.local')\nc.request('PUT', '/x')\n",
            "import subprocess\nsubprocess.run(['curl', '-d', 'x=1', 'http://shop.local/x'])\n",
            "import os\nos.system('xdotool click 1')\n",
        ):
            self.assertIsNotNone(check_solver_readonly(bad_code, input_dirs=["/app/files"]), msg=bad_code)

        # is_staged_output_solver_write distinguishes deliverable/solver writes from extraction scripts.
        self.assertTrue(is_staged_output_solver_write("/tmp/work/staged_output/answer.json", '{"a": 1}'))
        self.assertTrue(is_staged_output_solver_write("/tmp/work/custom_policy_solver.py", "print(1)\n"))
        self.assertTrue(
            is_staged_output_solver_write(
                "/tmp/work/solve.py",
                "with open('/tmp/work/staged_output/out.json', 'w') as f:\n    f.write('{}')\n",
            )
        )
        self.assertFalse(
            is_staged_output_solver_write(
                "/tmp/work/fetch_all.py",
                "with open('/tmp/work/extracted/raw.json', 'w') as f:\n    f.write('{}')\n",
            )
        )

    def test_v53_router_vflash_offload_on_full_commit_and_easy_triage(self) -> None:
        gov = BudgetAndTimeGovernor()
        router = DecisionRouter(governor=gov)
        cli_route = RouteDecision(topology="CLI_DATA", difficulty="MEDIUM", allow_flash_triage=True)
        gui_route = RouteDecision(topology="GUI_HTTP", difficulty="HARD", allow_flash_triage=False)
        easy_route = RouteDecision(topology="CLI_DATA", difficulty="EASY", allow_flash_triage=True)

        # Non-GUI full_commit with no pending mutations -> v-flash offload.
        self.assertEqual(
            router.select_turn_tier(route=cli_route, step_idx=5, commit_mode="full_commit", has_pending_mutations=False),
            ("v-flash", False, None),
        )
        # Non-GUI full_commit WITH pending mutations -> stays v-swift.
        self.assertEqual(
            router.select_turn_tier(route=cli_route, step_idx=5, commit_mode="full_commit", has_pending_mutations=True),
            ("v-swift", False, None),
        )
        # GUI full_commit -> stays v-swift.
        self.assertEqual(
            router.select_turn_tier(route=gui_route, step_idx=5, commit_mode="full_commit", has_pending_mutations=False),
            ("v-swift", False, None),
        )
        # Step 0 EASY task triage -> v-flash; MEDIUM non-heavy-scan -> v-swift.
        self.assertEqual(
            router.select_turn_tier(route=easy_route, step_idx=0, commit_mode="readonly"),
            ("v-flash", False, None),
        )
        self.assertEqual(
            router.select_turn_tier(route=cli_route, step_idx=0, commit_mode="readonly"),
            ("v-swift", False, None),
        )

    def test_v540_memory_dedup_and_read_cache_expire_after_recent_window(self) -> None:
        mem = MemoryAndLivelockPlane(window_turns=14)
        big_obs = "LINE " + ("A" * 1500)
        # Dedup hits within RECENT_FULL_OBS_TURNS (8), expires once >= 8 turns old.
        self.assertIsNone(mem.check_active_dedup(big_obs, current_turn=1))
        hit = mem.check_active_dedup(big_obs, current_turn=4)
        self.assertIsNotNone(hit)
        assert hit is not None
        self.assertIn("DEDUP CACHE HIT", hit)
        self.assertIsNone(mem.check_active_dedup(big_obs, current_turn=10))

        # Read cache hits within 8 turns, expires once >= 8 turns old so aged content is never hidden.
        mem.store_read_cache("run_shell", "cat /app/files/a.txt", step_id=1, output_text="hello")
        self.assertIsNotNone(mem.lookup_read_cache("run_shell", "cat /app/files/a.txt", current_turn=4))
        self.assertIsNone(mem.lookup_read_cache("run_shell", "cat /app/files/a.txt", current_turn=9))

    def test_v540_budget_530s_finalize_pro_rescue_cap_and_xlsx_xml_hack_guard(self) -> None:
        now = [0.0]
        gov = BudgetAndTimeGovernor(timeout_sec=600.0, clock=lambda: now[0])
        now[0] = 529.0
        self.assertEqual(gov.phase(), "CONVERGE")
        now[0] = 530.0
        self.assertEqual(gov.phase(), "FINALIZE")

        self.assertEqual(gov.max_main_loop_pro_rescues, 3)
        for i in range(3):
            self.assertTrue(gov.can_pro_rescue(), msg=f"Should allow rescue #{i + 1}")
            gov.consume_pro_rescue()
        self.assertFalse(gov.can_pro_rescue())
        self.assertEqual(gov.status_dict()["pro_rescue_turns"], "3/3")

        # check_manual_xlsx_xml_hack blocks manual zipfile + XML writes on .xlsx while allowing xlsx-patch.
        bad_xlsx_hack = (
            "import zipfile, xml.etree.ElementTree as ET\n"
            "with zipfile.ZipFile('/tmp/work/staged_output/out.xlsx', 'w') as z:\n"
            "    z.writestr('xl/worksheets/sheet1.xml', '<worksheet/>')\n"
        )
        err = check_manual_xlsx_xml_hack(bad_xlsx_hack)
        self.assertIsNotNone(err)
        assert err is not None
        self.assertIn("xlsx-patch", err)

        good_xlsx_call = "subprocess.run(['python3', '/tmp/work/extract.py', 'xlsx-patch', 'a.xlsx', 'b.xlsx', '--updates-json', '@/tmp/work/u.json'])\n"
        self.assertIsNone(check_manual_xlsx_xml_hack(good_xlsx_call))


if __name__ == "__main__":
    unittest.main()
