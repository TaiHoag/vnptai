"""Tier 0 unit tests for stages (solver_compiler, verifier_gate, gui_engine, vision_batch, post_audit) + Critic Calibration."""

from __future__ import annotations

import os
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from vnpt_harness import __version__
from vnpt_harness.agent import VNPTAgentOptions, VNPTTrack2Agent
from vnpt_harness.control_plane.budget import BudgetAndTimeGovernor
from vnpt_harness.control_plane.context_builder import format_manifest_block
from vnpt_harness.control_plane.dispatcher import DispatchResult
from vnpt_harness.control_plane.memory import MemoryAndLivelockPlane
from vnpt_harness.control_plane.router import DecisionRouter, RouteDecision
from vnpt_harness.stages.gui_engine import GUIEngine, is_irreversible
from vnpt_harness.stages.post_audit import (
    AuditReport,
    promote_staged_outputs_if_needed,
    run_bounded_repair,
    run_post_audit,
)
from vnpt_harness.stages.prober import EnvManifest, run_prober
from vnpt_harness.stages.verifier_gate import (
    GateVerdict,
    PreCommitGate,
    _detect_sanity_warnings,
    _parse_verdict,
)
from vnpt_harness.stages.vision_batch import run_batch_inspect_documents


def _disp_result(content: str, model: str = "v-pro", resp_id: str = "r1") -> DispatchResult:
    return DispatchResult(
        content=content,
        reasoning_content=None,
        tool_calls=[],
        finish_reason="stop",
        response_id=resp_id,
        model=model,
        tier="v-pro",
        prompt_tokens=100,
        completion_tokens=20,
        cached_tokens=0,
    )


class TestStagesAndAgent(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.agent = VNPTTrack2Agent(logs_dir="/tmp/vnpt_test_logs", model_name="openai/v-swift")

    async def test_verifier_gate_passes_solver_output_and_fails_closed(self) -> None:
        captured: dict = {}

        async def _fake_complete(**kwargs):
            captured["messages"] = kwargs["messages"]
            return _disp_result('{"verdict": "REJECT", "failure_layer": "EXTRACTION", "defect": "Refunds found: 0"}')

        disp = SimpleNamespace(complete=_fake_complete)
        gov = BudgetAndTimeGovernor()
        gate = PreCommitGate(disp, gov)

        async def _fake_exec(cmd, timeout_sec=30):
            if "audit.py --inputs-only" in cmd:
                return SimpleNamespace(return_code=0, stdout='{"input_intact_ok": true, "issues": []}', stderr="")
            if "staged-inspect" in cmd:
                return SimpleNamespace(return_code=0, stdout='{"ok": true, "files": [{"rel": "answer.json", "size": 50}], "issues": []}', stderr="")
            if "policy_docs.json" in cmd:
                return SimpleNamespace(return_code=0, stdout='{"quy_che.pdf": {"text": "deduct refunds"}}', stderr="")
            return SimpleNamespace(return_code=0, stdout="", stderr="")

        env = SimpleNamespace(exec=_fake_exec)
        verdict, _ = await gate.verify_batch_plan(
            env=env,
            instruction="Compute net sales",
            state={},
            action_plan={"outputs": [{"path": "/app/output/answer.json"}], "external_mutations": []},
            solver_output="Refunds found: 0 (gross=515428000)",
        )
        self.assertEqual(verdict.verdict, "REJECT")
        self.assertIn("Refunds found: 0", captured["messages"][1]["content"])

        # Fail-closed when E3 check throws exception.
        env_fail = SimpleNamespace(exec=AsyncMock(side_effect=RuntimeError("boom")))
        v_fail = await gate.check_inputs_intact(env_fail)
        self.assertIsNotNone(v_fail)
        self.assertEqual(v_fail.verdict, "REJECT")

    def test_parse_verdict_non_greedy(self) -> None:
        raw = 'Preface {"note": "ignore"} {"verdict": "APPROVE", "failure_layer": "NONE", "defect": "", "fix_hint": ""} trailing {"x": 1}'
        v = _parse_verdict(raw)
        self.assertEqual(v.verdict, "APPROVE")
        self.assertEqual(v.failure_layer, "NONE")

    def test_is_irreversible_modal_active(self) -> None:
        self.assertTrue(is_irreversible(ops=[{"type": "key", "key": "return"}], modal_active=True))
        self.assertFalse(is_irreversible(ops=[{"type": "key", "key": "return"}], modal_active=False))

    async def test_gui_engine_grounds_all_ungrounded_clicks(self) -> None:
        disp = SimpleNamespace(complete=AsyncMock())
        gov = BudgetAndTimeGovernor()
        mem = MemoryAndLivelockPlane(is_gui=True)
        gate = PreCommitGate(disp, gov)
        eng = GUIEngine(dispatcher=disp, governor=gov, memory=mem, gate=gate)
        eng.ground_target = AsyncMock(side_effect=[{"x": 10, "y": 20, "matched_label": "tab"}, {"x": 30, "y": 40, "matched_label": "filter"}])
        eng.execute_ops = AsyncMock(return_value={"ok": True, "diff_pct": 1.2, "screen_hash": "h2"})
        res = await eng.act_reversible(
            env=SimpleNamespace(),
            ops=[{"type": "click", "target": "Open tab"}, {"type": "click", "target": "Open filter"}],
            intent_text="open navigation",
        )
        self.assertTrue(res["ok"])
        self.assertEqual(eng.ground_target.call_count, 2)

    async def test_batch_ocr_escalates_flagged_pages_to_pro(self) -> None:
        calls = []

        async def _fake_complete(**kwargs):
            calls.append(kwargs["tier"])
            if kwargs["tier"] == "v-flash":
                return _disp_result('{"summary": "handwritten total", "needs_pro_review": true, "review_reason": "handwriting"}', model="v-flash")
            return _disp_result('{"summary": "verified 250000 VND", "amounts": ["250000"]}', model="v-pro")

        disp = SimpleNamespace(complete=_fake_complete)
        gov = BudgetAndTimeGovernor()
        mem = MemoryAndLivelockPlane()

        async def _fake_exec(cmd, timeout_sec=30):
            if "pdf-pages" in cmd:
                return SimpleNamespace(return_code=0, stdout='{"ok": true, "pages": [{"page": 1, "path": "/tmp/work/ocr_pages/p1.png"}]}', stderr="")
            if "extract.py image" in cmd:
                return SimpleNamespace(return_code=0, stdout='{"b64": "AAAA"}', stderr="")
            return SimpleNamespace(return_code=0, stdout="", stderr="")

        env = SimpleNamespace(exec=_fake_exec, upload_file=AsyncMock())
        out = await run_batch_inspect_documents(
            env=env,
            dispatcher=disp,
            governor=gov,
            memory=mem,
            paths=["/app/files/scan.pdf"],
            extraction_prompt="Read invoice total",
        )
        self.assertTrue(out["ok"])
        self.assertEqual(out["index"]["pro_escalated"], 1)
        self.assertIn("v-flash", calls)
        self.assertIn("v-pro", calls)

    async def test_post_audit_tri_state_on_exec_failure(self) -> None:
        env = SimpleNamespace(exec=AsyncMock(return_value=SimpleNamespace(return_code=1, stdout="", stderr="boom")))
        rep = await run_post_audit(env)
        self.assertFalse(rep.passed)
        self.assertIsNone(rep.input_intact_ok)

    def test_agent_options_model_declared(self) -> None:
        self.assertIs(VNPTTrack2Agent.options_model, VNPTAgentOptions)
        self.assertTrue(VNPTTrack2Agent.capabilities.base_url)
        self.assertTrue(VNPTTrack2Agent.capabilities.atif)
        self.assertIsNotNone(VNPTTrack2Agent.MODEL_CONNECTION)
        opts = VNPTAgentOptions(debug_artifacts=True)
        self.assertTrue(opts.debug_artifacts)

    async def test_shell_read_cache_hit_returns_string_and_survives_livelock_check(self) -> None:
        import re
        from vnpt_harness.agent import _LoopState
        from vnpt_harness.control_plane.router import RouteDecision
        from vnpt_harness.stages.prober import EnvManifest

        agent = self.agent
        env = SimpleNamespace(
            exec=AsyncMock(return_value=SimpleNamespace(return_code=0, stdout="hello world\n", stderr="")),
            upload_file=AsyncMock(),
        )
        mem = MemoryAndLivelockPlane()
        gov = BudgetAndTimeGovernor()
        ls = _LoopState(
            instruction="read file",
            manifest=EnvManifest(topology="CLI_DATA", input_dirs=["/app/files"]),
            route=RouteDecision(),
            input_write_re=re.compile(r"(?!)"),
            case_verify_checks=[],
        )
        out1 = await agent._exec_shell_tool(env=env, memory=mem, governor=gov, ls=ls, cmd="cat /app/files/a.txt")
        self.assertIsInstance(out1.obs, str)
        mem.record_and_check(tool_name="run_shell", args={"command": "cat /app/files/a.txt"}, output_text=out1.obs, is_mutation=out1.is_mutation)
        # Second identical call MUST hit read cache and return a string (never a tuple!).
        out2 = await agent._exec_shell_tool(env=env, memory=mem, governor=gov, ls=ls, cmd="cat /app/files/a.txt")
        self.assertIsInstance(out2.obs, str)
        self.assertIn("READ CACHE HIT", out2.obs)
        self.assertEqual(env.exec.call_count, 1)
        mem.record_and_check(tool_name="run_shell", args={"command": "cat /app/files/a.txt"}, output_text=out2.obs, is_mutation=out2.is_mutation)

    async def test_shell_records_solver_path_and_output_for_gate(self) -> None:
        import re
        from vnpt_harness.agent import _LoopState
        from vnpt_harness.control_plane.router import RouteDecision
        from vnpt_harness.stages.prober import EnvManifest

        agent = self.agent
        env = SimpleNamespace(
            exec=AsyncMock(return_value=SimpleNamespace(return_code=0, stdout="total=512333000\n", stderr="")),
            upload_file=AsyncMock(),
        )
        mem = MemoryAndLivelockPlane()
        gov = BudgetAndTimeGovernor()
        ls = _LoopState(
            instruction="compute net sales",
            manifest=EnvManifest(topology="CLI_DATA", input_dirs=["/app/files"]),
            route=RouteDecision(),
            input_write_re=re.compile(r"(?!)"),
            case_verify_checks=[],
        )
        await agent._exec_shell_tool(env=env, memory=mem, governor=gov, ls=ls, cmd="python3 /tmp/work/my_solver.py")
        self.assertEqual(ls.last_solver_path, "/tmp/work/my_solver.py")
        self.assertIn("512333000", ls.last_solver_output)

    def test_critic_calibration_suite_schema(self) -> None:
        """Mocked oracle-positive vs seeded-negative verdicts verifying parser FRR/recall."""
        oracle_pos = [
            '{"verdict": "APPROVE", "failure_layer": "NONE", "defect": "", "fix_hint": ""}'
            for _ in range(6)
        ]
        seeded_neg = [
            f'{{"verdict": "REJECT", "failure_layer": "{layer}", "defect": "seeded bug", "fix_hint": "fix"}}'
            for layer in ("EXTRACTION", "POLICY_SOLVER", "GUI_GROUNDING", "FORMAT", "SCOPE_VIOLATION") * 3
        ]
        false_rejects = sum(1 for raw in oracle_pos if _parse_verdict(raw).verdict != "APPROVE")
        caught = sum(1 for raw in seeded_neg if _parse_verdict(raw).verdict == "REJECT")
        self.assertEqual(false_rejects, 0)
        self.assertEqual(caught, len(seeded_neg))

    def test_v6_version(self) -> None:
        self.assertEqual(__version__, "6.7.0")
        self.assertEqual(self.agent.version(), "6.7.0")

    async def test_prober_populates_portal_map_end_to_end(self) -> None:
        portal_entries = [
            {
                "url": "http://shop.local:8080/",
                "final_url": "http://shop.local:8080/orders",
                "status": 200,
                "ok": True,
                "title": "Orders Portal",
                "links": [{"href": "http://shop.local:8080/refunds", "text": "Refunds"}],
                "forms": [{"action": "/refunds/approve", "method": "POST", "inputs": ["id:text"]}],
                "api_endpoints": ["/api/orders"],
                "text_preview": "Order management home.",
            }
        ]
        probe_out = json.dumps({
            "topology": "BIZ_HTTP",
            "has_session_cookie": True,
            "hosts": ["shop.local"],
            "readiness": {"ok": True, "checked_count": 1},
            "portal_map": portal_entries,
        })
        env = SimpleNamespace(
            exec=AsyncMock(return_value=SimpleNamespace(return_code=0, stdout=probe_out + "\n", stderr="")),
            upload_file=AsyncMock(),
        )
        manifest = await run_prober(env, "Check http://shop.local:8080/")
        self.assertEqual(manifest.topology, "BIZ_HTTP")
        self.assertEqual(manifest.portal_map, portal_entries)
        rendered = format_manifest_block("Check http://shop.local:8080/", manifest)
        self.assertIn("PRE-FETCHED PORTAL MAP", rendered)
        self.assertIn("Orders Portal", rendered)
        self.assertIn("http://shop.local:8080/refunds", rendered)

    async def test_verifier_gate_v6_uses_vpro_medium_8192(self) -> None:
        batch_calls: list[dict] = []
        gui_calls: list[dict] = []

        async def _fake_complete(**kwargs):
            if kwargs.get("log_subcall_stage") == "gate_batch_critic":
                batch_calls.append(kwargs)
            elif kwargs.get("log_subcall_stage") == "gate_gui_critic":
                gui_calls.append(kwargs)
            return _disp_result('{"verdict": "APPROVE", "failure_layer": "NONE", "defect": "", "fix_hint": ""}')

        disp = SimpleNamespace(complete=_fake_complete)
        gov = BudgetAndTimeGovernor()
        gate = PreCommitGate(disp, gov)

        # 1. Policy-free, non-mutating, zero-warning plan STILL uses v-pro (reasoning_effort="low", max_tokens=3584).
        async def _fake_exec_simple(cmd, timeout_sec=30):
            if "audit.py --inputs-only" in cmd:
                return SimpleNamespace(return_code=0, stdout='{"input_intact_ok": true, "issues": []}', stderr="")
            if "staged-inspect" in cmd:
                return SimpleNamespace(return_code=0, stdout='{"ok": true, "files": [{"rel": "out.json", "size": 20, "sha256": "abc"}], "issues": []}', stderr="")
            if "policy_docs.json" in cmd:
                return SimpleNamespace(return_code=0, stdout="{}", stderr="")
            return SimpleNamespace(return_code=0, stdout="", stderr="")

        env_simple = SimpleNamespace(exec=_fake_exec_simple)
        v_simple, _ = await gate.verify_batch_plan(
            env=env_simple,
            instruction="Write answer",
            state={},
            action_plan={"outputs": [{"path": "/app/output/out.json"}], "external_mutations": []},
        )
        self.assertEqual(v_simple.verdict, "APPROVE")
        self.assertEqual(len(batch_calls), 1)
        self.assertEqual(batch_calls[0]["tier"], "v-pro")
        self.assertEqual(batch_calls[0]["reasoning_effort"], "medium")
        self.assertEqual(batch_calls[0]["max_tokens"], 8192)
        self.assertEqual(gate.last_staged_hashes, {"out.json": "abc"})
        sys_msg = batch_calls[0]["messages"][0]["content"]
        self.assertIn("POLICY CLAUSE-BY-CLAUSE", sys_msg)
        self.assertIn("sanity_warnings", sys_msg)
        user_payload = json.loads(batch_calls[0]["messages"][1]["content"])
        keys = list(user_payload.keys())
        # Static-first KV-cache ordering: instruction + policy_docs precede dynamic sanity_warnings.
        self.assertEqual(keys[0], "instruction")
        self.assertLess(keys.index("policy_docs"), keys.index("sanity_warnings"))

        # 2. Policy-governed plan uses v-pro with reasoning_effort="medium", max_tokens=8192, solver_code <= 16000c.
        async def _fake_exec_policy(cmd, timeout_sec=30):
            if "audit.py --inputs-only" in cmd:
                return SimpleNamespace(return_code=0, stdout='{"input_intact_ok": true, "issues": []}', stderr="")
            if "staged-inspect" in cmd:
                return SimpleNamespace(return_code=0, stdout='{"ok": true, "files": [{"rel": "out.json", "size": 20, "sha256": "def"}], "issues": []}', stderr="")
            if "policy_docs.json" in cmd:
                return SimpleNamespace(return_code=0, stdout='{"policy.pdf": {"text": "Rule 1"}}', stderr="")
            if "solver.py" in cmd:
                return SimpleNamespace(return_code=0, stdout="x = 1\n" * 3500, stderr="")
            return SimpleNamespace(return_code=0, stdout="", stderr="")

        v_policy, _ = await gate.verify_batch_plan(
            env=SimpleNamespace(exec=_fake_exec_policy),
            instruction="Apply policy",
            state={},
            action_plan={"outputs": [{"path": "/app/output/out.json"}], "external_mutations": []},
        )
        self.assertEqual(v_policy.verdict, "APPROVE")
        self.assertEqual(len(batch_calls), 2)
        self.assertEqual(batch_calls[1]["tier"], "v-pro")
        self.assertEqual(batch_calls[1]["reasoning_effort"], "medium")
        self.assertEqual(batch_calls[1]["max_tokens"], 8192)
        policy_payload = json.loads(batch_calls[1]["messages"][1]["content"])
        self.assertLessEqual(len(policy_payload["solver_code"]), 16000)

        # 3. GUI critic uses v-pro, reasoning_effort="medium", max_tokens=4096.
        v_gui, _ = await gate.verify_gui_action(
            env=env_simple,
            instruction="Approve row 1",
            state={},
            gui_intent={"item_id": "item-1", "target_description": "Approve button"},
        )
        self.assertEqual(v_gui.verdict, "APPROVE")
        self.assertEqual(len(gui_calls), 1)
        self.assertEqual(gui_calls[0]["max_tokens"], 4096)
        self.assertEqual(gui_calls[0]["reasoning_effort"], "medium")

    async def test_verifier_gate_v52_sanity_warnings_detection_and_injection(self) -> None:
        staged_json = json.dumps(
            {
                "ok_count": 42,
                "is_exempt": False,
                "refund_total": 0,
                "discount_pct": 0.0,
                "items": [],
                "meta": {},
                "note": "",
                "missing_field": None,
                "status": "KHONG_DU_DU_LIEU",
                "vendor": "N/A",
                "nested": {"err": "ERROR", "tag": "UNKNOWN"},
            },
            ensure_ascii=False,
        )
        staged_info = {
            "files": [
                {
                    "rel": "answer.json",
                    "path": "/tmp/work/staged_output/answer.json",
                    "ext": ".json",
                    "size": len(staged_json),
                    "preview": staged_json,
                    "preview_truncated": False,
                }
            ]
        }

        # 1. Empty /tmp/work/extracted/ -> zero sanity warnings.
        env_empty = SimpleNamespace(
            exec=AsyncMock(return_value=SimpleNamespace(return_code=0, stdout='{"files": 0, "bytes": 0}', stderr=""))
        )
        self.assertEqual(await _detect_sanity_warnings(staged_info, env_empty), [])

        # 2. Non-empty /tmp/work/extracted/ -> flags 0, 0.0, [], {}, "", None, and sentinels; ignores bool False & non-zero.
        env_nonempty = SimpleNamespace(
            exec=AsyncMock(return_value=SimpleNamespace(return_code=0, stdout='{"files": 2, "bytes": 4096}', stderr=""))
        )
        warnings = await _detect_sanity_warnings(staged_info, env_nonempty)
        joined = "\n".join(warnings)
        for expected_key in (
            "'refund_total'",
            "'discount_pct'",
            "'items'",
            "'meta'",
            "'note'",
            "'missing_field'",
            "'status'",
            "'vendor'",
            "'nested.err'",
            "'nested.tag'",
        ):
            self.assertIn(expected_key, joined, msg=f"Missing warning for {expected_key} in {warnings}")
        self.assertNotIn("'is_exempt'", joined)
        self.assertNotIn("'ok_count'", joined)

        # 3. verify_batch_plan passes non-empty sanity_warnings prominently at the top of user_payload.
        captured_payloads: list[dict] = []

        async def _fake_complete(**kwargs):
            captured_payloads.append(json.loads(kwargs["messages"][1]["content"]))
            return _disp_result('{"verdict": "REJECT", "failure_layer": "EXTRACTION", "defect": "zero refund"}')

        async def _fake_exec(cmd, timeout_sec=30):
            if "audit.py --inputs-only" in cmd:
                return SimpleNamespace(return_code=0, stdout='{"input_intact_ok": true, "issues": []}', stderr="")
            if "staged-inspect" in cmd:
                return SimpleNamespace(return_code=0, stdout=json.dumps({"ok": True, "files": staged_info["files"], "issues": []}), stderr="")
            if "policy_docs.json" in cmd:
                return SimpleNamespace(return_code=0, stdout="{}", stderr="")
            if "/tmp/work/extracted" in cmd:
                return SimpleNamespace(return_code=0, stdout='{"files": 2, "bytes": 4096}', stderr="")
            return SimpleNamespace(return_code=0, stdout="", stderr="")

        gate = PreCommitGate(SimpleNamespace(complete=_fake_complete), BudgetAndTimeGovernor())
        verdict, _ = await gate.verify_batch_plan(
            env=SimpleNamespace(exec=_fake_exec),
            instruction="Compute net sales",
            state={},
            action_plan={"outputs": [{"path": "/app/output/answer.json"}], "external_mutations": []},
        )
        self.assertEqual(verdict.verdict, "REJECT")
        self.assertEqual(len(captured_payloads), 1)
        keys = list(captured_payloads[0].keys())
        self.assertEqual(keys[0], "instruction")
        self.assertLess(keys.index("policy_docs"), keys.index("sanity_warnings"))
        self.assertGreaterEqual(len(captured_payloads[0]["sanity_warnings"]), 8)

    async def test_agent_v51_inspect_image_caps_and_submit_plan_keeps_medium_effort(self) -> None:
        import re
        from vnpt_harness.agent import _LoopState

        agent = self.agent
        vision_calls: list[dict] = []

        async def _fake_vision_complete(**kwargs):
            vision_calls.append(kwargs)
            return _disp_result('{"total": 100}', model=kwargs["tier"])

        disp = SimpleNamespace(complete=_fake_vision_complete)
        env = SimpleNamespace(
            exec=AsyncMock(return_value=SimpleNamespace(return_code=0, stdout='{"b64": "AAAA"}', stderr="")),
            upload_file=AsyncMock(),
        )
        mem = MemoryAndLivelockPlane()
        manifest = EnvManifest(topology="CLI_DATA", input_dirs=["/app/files"])

        _, _, used_pro_sw = await agent._run_inspect_image(
            env=env, dispatcher=disp, path="/app/files/a.png", question="Read total",
            box="", page=1, use_pro=False, memory=mem,
        )
        _, _, used_pro_pr = await agent._run_inspect_image(
            env=env, dispatcher=disp, path="/app/files/a.png", question="Read stamp",
            box="", page=1, use_pro=True, escalation_reason="red stamp illegible", memory=mem,
        )
        self.assertFalse(used_pro_sw)
        self.assertTrue(used_pro_pr)
        self.assertEqual(len(vision_calls), 2)
        self.assertEqual(vision_calls[0]["tier"], "v-swift")
        self.assertEqual(vision_calls[0]["max_tokens"], 1536)
        self.assertIn("concise structured extraction", vision_calls[0]["messages"][0]["content"])
        self.assertEqual(vision_calls[1]["tier"], "v-pro")
        self.assertEqual(vision_calls[1]["reasoning_effort"], "medium")
        self.assertEqual(vision_calls[1]["max_tokens"], 8192)

        gov = BudgetAndTimeGovernor()
        router = DecisionRouter(governor=gov)
        gate = SimpleNamespace(
            verify_batch_plan=AsyncMock(
                return_value=(
                    GateVerdict(verdict="REJECT", failure_layer="POLICY_SOLVER", defect="bad calc", fix_hint="fix"),
                    "critic-1",
                )
            )
        )
        ls = _LoopState(
            instruction="Compute net sales",
            manifest=manifest,
            route=RouteDecision(compiler_effort="medium"),
            input_write_re=re.compile(r"(?!)"),
            case_verify_checks=[],
        )
        outcome = await agent._exec_submit_plan_tool(
            env=env,
            gate=gate,
            router=router,
            governor=gov,
            memory=mem,
            ls=ls,
            args={"outputs": [{"path": "/app/output/a.json"}], "external_mutations": [], "verification_summary": "test"},
        )
        self.assertTrue(outcome.had_error)
        self.assertEqual(ls.commit_mode, "readonly")
        self.assertIsNotNone(ls.active_recovery)
        assert ls.active_recovery is not None
        self.assertEqual(ls.active_recovery.action, "REPLAN_POLICY")
        self.assertEqual(ls.active_recovery.target_tier, "v-pro")
        self.assertFalse(ls.active_recovery.enable_thinking)
        self.assertEqual(ls.active_recovery.reasoning_effort, "medium")

    async def test_agent_v51_main_loop_max_tokens_and_no_vpro(self) -> None:
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from harbor.models.agent.context import AgentContext
        from vnpt_harness.stages.post_audit import AuditReport

        loop_calls: list[dict] = []

        class _FakeDispatcher:
            tier_collapse_warning = None
            models = {"v-flash": "v-flash", "v-swift": "v-swift", "v-pro": "v-pro"}

            def __init__(self, **kwargs):
                pass

            async def complete(self, **kwargs):
                loop_calls.append(kwargs)
                if len(loop_calls) == 1:
                    tc = {
                        "id": "call-1",
                        "name": "submit_action_plan",
                        "arguments": {"outputs": [], "external_mutations": [], "verification_summary": "v1"},
                        "raw_arguments": "{}",
                        "parse_error": None,
                    }
                else:
                    tc = {
                        "id": "call-2",
                        "name": "finish_task",
                        "arguments": {"summary": "done"},
                        "raw_arguments": "{}",
                        "parse_error": None,
                    }
                return DispatchResult(
                    content="",
                    reasoning_content=None,
                    tool_calls=[tc],
                    finish_reason="tool_calls",
                    response_id=f"r-{len(loop_calls)}",
                    model="v-swift",
                    tier=kwargs["tier"],
                    prompt_tokens=100,
                    completion_tokens=20,
                    cached_tokens=0,
                    raw_message_dict={"role": "assistant", "content": ""},
                )

            async def close(self):
                pass

        fake_gate_inst = SimpleNamespace(
            verify_batch_plan=AsyncMock(
                return_value=(
                    GateVerdict(verdict="REJECT", failure_layer="POLICY_SOLVER", defect="recheck", fix_hint="use solver"),
                    "critic-1",
                )
            )
        )
        fake_env = SimpleNamespace(
            exec=AsyncMock(return_value=SimpleNamespace(return_code=0, stdout="", stderr="")),
            upload_file=AsyncMock(),
        )
        fake_manifest = EnvManifest(topology="CLI_DATA", input_dirs=["/app/files"], requires_output_files=False)

        with tempfile.TemporaryDirectory() as td:
            agent = VNPTTrack2Agent(logs_dir=Path(td), model_name="openai/v-swift")
            ctx = AgentContext()
            with (
                patch("vnpt_harness.agent.ModelDispatcher", _FakeDispatcher),
                patch("vnpt_harness.agent.run_prober", AsyncMock(return_value=fake_manifest)),
                patch("vnpt_harness.agent.PreCommitGate", return_value=fake_gate_inst),
                patch("vnpt_harness.agent.promote_staged_outputs_if_needed", AsyncMock(return_value=[])),
                patch("vnpt_harness.agent.run_post_audit", AsyncMock(return_value=AuditReport(passed=True, input_intact_ok=True))),
                patch("vnpt_harness.agent.verify_post_commit_readback", AsyncMock(side_effect=lambda env, **kw: kw["audit_report"])),
            ):
                await agent.run("Test instruction", fake_env, ctx)

        self.assertEqual(len(loop_calls), 2)
        # v6 Pro-First: Turn 1 and post-reject Turn 2 BOTH run on v-pro with medium reasoning!
        self.assertEqual(loop_calls[0]["tier"], "v-pro")
        self.assertFalse(loop_calls[0]["enable_thinking"])
        self.assertEqual(loop_calls[0]["reasoning_effort"], "medium")
        self.assertEqual(loop_calls[0]["max_tokens"], 16384)
        self.assertEqual(loop_calls[1]["tier"], "v-pro")
        self.assertFalse(loop_calls[1]["enable_thinking"])
        self.assertEqual(loop_calls[1]["reasoning_effort"], "medium")
        self.assertEqual(loop_calls[1]["max_tokens"], 16384)

    async def test_agent_v52_inspect_image_auto_persists_and_caches(self) -> None:
        from unittest.mock import patch

        agent = self.agent
        vision_calls: list[dict] = []
        uploaded: list[tuple[str, str]] = []

        async def _fake_vision_complete(**kwargs):
            vision_calls.append(kwargs)
            return _disp_result('{"invoice_no": "HD-2026-09", "total": 1250000}', model=kwargs["tier"], resp_id="vis-42")

        async def _fake_upload_text(env, remote_path, content, **kw):
            uploaded.append((remote_path, content))

        async def _fake_exec(cmd, timeout_sec=30):
            if "pdf-pages" in cmd:
                return SimpleNamespace(return_code=0, stdout='{"ok": true, "pages": [{"page": 2, "path": "/tmp/work/ocr_pages/p2.png"}]}', stderr="")
            if "extract.py image" in cmd:
                return SimpleNamespace(return_code=0, stdout='{"b64": "AAAA"}', stderr="")
            return SimpleNamespace(return_code=0, stdout="", stderr="")

        disp = SimpleNamespace(complete=_fake_vision_complete)
        env = SimpleNamespace(exec=_fake_exec, upload_file=AsyncMock())
        mem = MemoryAndLivelockPlane()
        manifest = EnvManifest(topology="CLI_DATA", input_dirs=["/app/files"])

        with patch("vnpt_harness.agent.upload_text", side_effect=_fake_upload_text):
            obs1, rid1, used_pro1 = await agent._run_inspect_image(
                env=env,
                dispatcher=disp,
                path="/app/files/scan 01 (final).pdf",
                question="Extract invoice total",
                box="",
                page=2,
                use_pro=False,
                memory=mem,
            )
            obs2, rid2, used_pro2 = await agent._run_inspect_image(
                env=env,
                dispatcher=disp,
                path="/app/files/scan 01 (final).pdf",
                question="Extract invoice total",
                box="",
                page=2,
                use_pro=False,
                memory=mem,
            )
        self.assertFalse(used_pro1)
        self.assertFalse(used_pro2)

        expected_saved = "/tmp/work/extracted/vision_scan_01_final_p2.txt"
        self.assertEqual(len(vision_calls), 1)
        self.assertEqual(uploaded, [(expected_saved, '{"invoice_no": "HD-2026-09", "total": 1250000}')])
        self.assertEqual(rid1, "vis-42")
        self.assertIn(f"saved={expected_saved}", obs1)
        self.assertIn("HD-2026-09", obs1)
        # Cached hit preserves exact saved=... string without re-calling LLM or re-uploading.
        self.assertEqual(rid2, "vision-cache")
        self.assertEqual(obs2, obs1)

    async def test_agent_v52_shell_captures_deliverable_stdout_for_gate(self) -> None:
        import re
        from vnpt_harness.agent import _LoopState

        agent = self.agent
        env = SimpleNamespace(
            exec=AsyncMock(return_value=SimpleNamespace(return_code=0, stdout="Wrote answer.json result=998877\n", stderr="")),
            upload_file=AsyncMock(),
        )
        mem = MemoryAndLivelockPlane()
        gov = BudgetAndTimeGovernor()
        ls = _LoopState(
            instruction="compute answer",
            manifest=EnvManifest(topology="CLI_DATA", input_dirs=["/app/files"]),
            route=RouteDecision(),
            input_write_re=re.compile(r"(?!)"),
            case_verify_checks=[],
        )
        await agent._exec_shell_tool(
            env=env,
            memory=mem,
            governor=gov,
            ls=ls,
            cmd="python3 -c \"print('Wrote answer.json result=998877')\"",
        )
        self.assertIn("998877", ls.last_solver_output)

    async def test_v6_unified_solver_writes_allowed_without_stage4_redirect(self) -> None:
        import re
        from unittest.mock import patch
        from vnpt_harness.agent import _LoopState

        agent = self.agent
        env = SimpleNamespace(
            exec=AsyncMock(return_value=SimpleNamespace(return_code=0, stdout="ok\n", stderr="")),
            upload_file=AsyncMock(),
        )
        mem = MemoryAndLivelockPlane()
        gov = BudgetAndTimeGovernor()
        ls = _LoopState(
            instruction="Apply policy rules",
            manifest=EnvManifest(topology="CLI_DATA", input_dirs=["/app/files"]),
            route=RouteDecision(),
            input_write_re=re.compile(r"(?!)"),
            case_verify_checks=[],
        )

        with patch("vnpt_harness.agent.upload_text", AsyncMock()):
            ok_solver = await agent._exec_file_tool(
                env=env, memory=mem, governor=gov, ls=ls, fn_name="write_file",
                args={
                    "path": "/tmp/work/solver.py",
                    "content": "with open('/tmp/work/staged_output/answer.json', 'w') as f:\n    f.write('{\"total\": 42}')\n",
                },
            )
            self.assertFalse(ok_solver.guard_blocked)
            self.assertFalse(ok_solver.had_error)
            self.assertEqual(ls.last_solver_path, "/tmp/work/solver.py")

    async def test_v53_vision_batch_returns_bounded_bookmarked_summary(self) -> None:
        from unittest.mock import patch

        async def _fake_complete(**kwargs):
            return _disp_result(json.dumps({"summary": "Detailed invoice record " + ("A" * 200), "needs_pro_review": False}), model="v-flash")

        async def _fake_exec(cmd, timeout_sec=30):
            if "extract.py image" in cmd:
                return SimpleNamespace(return_code=0, stdout='{"b64": "AAAA"}', stderr="")
            return SimpleNamespace(return_code=0, stdout="", stderr="")

        disp = SimpleNamespace(complete=_fake_complete)
        gov = BudgetAndTimeGovernor()
        mem = MemoryAndLivelockPlane()
        env = SimpleNamespace(exec=_fake_exec, upload_file=AsyncMock())
        paths = [f"/app/files/scan_{i:02d}.png" for i in range(25)]

        with patch("vnpt_harness.stages.vision_batch.upload_text", AsyncMock()):
            with patch("vnpt_harness.control_plane.memory.upload_text", AsyncMock()):
                out = await run_batch_inspect_documents(
                    env=env,
                    dispatcher=disp,
                    governor=gov,
                    memory=mem,
                    paths=paths,
                    extraction_prompt="Extract totals",
                    escalate_pro=False,
                )
        self.assertTrue(out["ok"])
        self.assertIn("bookmark 'obs_001'", out["summary"])
        self.assertIn("obs_001", mem.state["bookmarks"])
        self.assertLess(len(out["summary"]), 4000)

    async def test_v53_post_audit_rejects_stale_rejected_hashes_scratch_and_sentinels(self) -> None:
        from unittest.mock import patch

        uploaded_allowed: list[list[str]] = []

        async def _fake_upload(env, remote_path, content, **kw):
            if remote_path.endswith("_allowed_promote.json"):
                uploaded_allowed.append(json.loads(content))

        staged_files = [
            {"rel": "stale.json", "path": "/tmp/work/staged_output/stale.json", "ext": ".json", "size": 20, "sha256": "sha_rejected", "preview": '{"v": 1}'},
            {"rel": "fresh.json", "path": "/tmp/work/staged_output/fresh.json", "ext": ".json", "size": 20, "sha256": "sha_updated", "preview": '{"v": 2}'},
            {"rel": "email_responses.json", "path": "/tmp/work/staged_output/email_responses.json", "ext": ".json", "size": 20, "sha256": "sha_scr", "preview": '{"ok": true}'},
            {"rel": "sentinel.json", "path": "/tmp/work/staged_output/sentinel.json", "ext": ".json", "size": 30, "sha256": "sha_sent", "preview": '{"status": "KHONG_DU_DU_LIEU"}'},
        ]

        async def _fake_exec(cmd, timeout_sec=30):
            if "EMPTY" in cmd:
                return SimpleNamespace(return_code=0, stdout="EMPTY\n", stderr="")
            if "staged-inspect" in cmd:
                return SimpleNamespace(return_code=0, stdout=json.dumps({"ok": True, "files": staged_files, "issues": []}), stderr="")
            if "/tmp/work/extracted" in cmd:
                return SimpleNamespace(return_code=0, stdout='{"files": 2, "bytes": 1024}', stderr="")
            if "promote-staged" in cmd:
                return SimpleNamespace(return_code=0, stdout='{"ok": true, "promoted": [{"rel": "fresh.json"}]}', stderr="")
            return SimpleNamespace(return_code=0, stdout="", stderr="")

        env = SimpleNamespace(exec=_fake_exec, upload_file=AsyncMock())
        with patch("vnpt_harness.stages.post_audit.upload_text", side_effect=_fake_upload):
            promoted = await promote_staged_outputs_if_needed(
                env,
                allow_auto_promote=True,
                rejected_hashes={"stale.json": "sha_rejected", "fresh.json": "sha_old"},
            )
        self.assertEqual(uploaded_allowed, [["fresh.json"]])
        self.assertEqual(len(promoted), 1)

        # Fail-closed when rejected_hashes is non-empty and staged-inspect fails.
        async def _fake_exec_broken(cmd, timeout_sec=30):
            if "EMPTY" in cmd:
                return SimpleNamespace(return_code=0, stdout="EMPTY\n", stderr="")
            if "staged-inspect" in cmd:
                return SimpleNamespace(return_code=1, stdout="", stderr="err")
            return SimpleNamespace(return_code=0, stdout="", stderr="")

        promoted_fail = await promote_staged_outputs_if_needed(
            SimpleNamespace(exec=_fake_exec_broken),
            allow_auto_promote=True,
            rejected_hashes={"stale.json": "sha_rejected"},
        )
        self.assertEqual(promoted_fail, [])

    async def test_v6_post_audit_repair_uses_vpro_medium(self) -> None:
        calls: list[dict] = []

        async def _fake_complete(**kwargs):
            calls.append(kwargs)
            return _disp_result('{"command": "cp /tmp/work/staged_output/a.json /app/output/a.json", "summary": "copied"}', model="v-pro")

        async def _fake_exec(cmd, timeout_sec=30):
            if "/tmp/work/extracted" in cmd:
                return SimpleNamespace(return_code=0, stdout='[{"path": "/tmp/work/extracted/raw.json", "size": 100}]', stderr="")
            if "/tmp/work/staged_output" in cmd:
                return SimpleNamespace(return_code=0, stdout='[{"path": "/tmp/work/staged_output/a.json", "size": 50}]', stderr="")
            if "audit.py" in cmd:
                return SimpleNamespace(return_code=0, stdout='{"passed": true, "input_intact_ok": true, "issues": [], "output_files": [{"path": "/app/output/a.json"}]}', stderr="")
            return SimpleNamespace(return_code=0, stdout="ok", stderr="")

        disp = SimpleNamespace(complete=_fake_complete)
        gov = BudgetAndTimeGovernor()
        env = SimpleNamespace(exec=_fake_exec)
        report = AuditReport(passed=False, input_intact_ok=True, issues=["NO_OUTPUT_FILES"])
        ok, new_rep, note = await run_bounded_repair(
            env=env,
            dispatcher=disp,
            governor=gov,
            instruction="Output /app/output/a.json",
            audit_report=report,
            input_dirs=["/app/files"],
            capabilities={"python_modules": {"openpyxl": False}, "commands": {"pdftotext": True}},
        )
        self.assertTrue(ok)
        self.assertTrue(new_rep.passed)
        self.assertEqual(note, "copied")
        self.assertEqual([c["tier"] for c in calls], ["v-pro"])
        self.assertEqual(calls[0]["reasoning_effort"], "medium")
        self.assertEqual(calls[0]["max_tokens"], 4096)

    async def test_v531_shell_readonly_write_invalidates_tmp_read_cache_but_preserves_inputs(self) -> None:
        import re
        from vnpt_harness.agent import _LoopState

        agent = self.agent
        state = {"staged": "OLD_VALUE_1264116926\n", "input": "IMMUTABLE_INPUT\n"}
        exec_calls: list[str] = []

        async def _fake_exec(cmd, timeout_sec=30):
            exec_calls.append(cmd)
            if "fast-e3-stat" in cmd:
                return SimpleNamespace(return_code=0, stdout='{"input_intact_ok": true, "issues": []}', stderr="")
            if cmd.strip() == "cat /tmp/work/staged_output/ket_qua.csv":
                return SimpleNamespace(return_code=0, stdout=state["staged"], stderr="")
            if cmd.strip() == "cat /app/files/in.txt":
                return SimpleNamespace(return_code=0, stdout=state["input"], stderr="")
            if "update_staged.py" in cmd:
                state["staged"] = "NEW_VALUE_20\n"
                return SimpleNamespace(return_code=0, stdout="updated\n", stderr="")
            return SimpleNamespace(return_code=0, stdout="", stderr="")

        env = SimpleNamespace(exec=_fake_exec, upload_file=AsyncMock())
        mem = MemoryAndLivelockPlane()
        gov = BudgetAndTimeGovernor()
        ls = _LoopState(
            instruction="Compute totals",
            manifest=EnvManifest(topology="CLI_DATA", input_dirs=["/app/files"]),
            route=RouteDecision(needs_upfront_policy=False),
            input_write_re=re.compile(r"(?!)"),
            case_verify_checks=[],
        )

        # Populate read cache for both protected input and mutable /tmp/work/ staged output.
        r_in1 = await agent._exec_shell_tool(env=env, memory=mem, governor=gov, ls=ls, cmd="cat /app/files/in.txt")
        self.assertIn("IMMUTABLE_INPUT", r_in1.obs)
        r_st1 = await agent._exec_shell_tool(env=env, memory=mem, governor=gov, ls=ls, cmd="cat /tmp/work/staged_output/ket_qua.csv")
        self.assertIn("OLD_VALUE_1264116926", r_st1.obs)

        # Non-cacheable readonly script write under /tmp/work/ must invalidate /tmp/work/ read cache.
        await agent._exec_shell_tool(env=env, memory=mem, governor=gov, ls=ls, cmd="python3 /tmp/work/update_staged.py")

        # Re-reading /tmp/work/staged_output/ket_qua.csv MUST NOT return stale cache hit.
        r_st2 = await agent._exec_shell_tool(env=env, memory=mem, governor=gov, ls=ls, cmd="cat /tmp/work/staged_output/ket_qua.csv")
        self.assertNotIn("READ CACHE HIT", r_st2.obs)
        self.assertIn("NEW_VALUE_20", r_st2.obs)

        # Protected /app/files/in.txt read cache MUST remain intact.
        r_in2 = await agent._exec_shell_tool(env=env, memory=mem, governor=gov, ls=ls, cmd="cat /app/files/in.txt")
        self.assertIn("READ CACHE HIT", r_in2.obs)

    async def test_v540_prober_mkdir_before_bootstrap_and_verifier_gate_checks_8_9(self) -> None:
        from unittest.mock import patch

        events: list[str] = []

        async def _fake_exec(cmd, timeout_sec=30):
            events.append(f"exec:{cmd}")
            if "probe.py" in cmd:
                return SimpleNamespace(return_code=0, stdout='{"topology": "CLI_DATA"}\n', stderr="")
            return SimpleNamespace(return_code=0, stdout="", stderr="")

        async def _fake_upload(env, remote_path, content, **kw):
            events.append(f"upload:{remote_path}")

        env = SimpleNamespace(exec=_fake_exec, upload_file=AsyncMock())
        with patch("vnpt_harness.stages.prober.upload_text", side_effect=_fake_upload):
            await run_prober(env, "Check files")
        self.assertGreaterEqual(len(events), 2)
        self.assertIn("mkdir -p /tmp/work", events[0])
        self.assertEqual(events[1], "upload:/tmp/work/_bootstrap.py")

        # Verify Gate critic system prompt includes general checks #8 (ZERO-PROCESSED) and #9 (TRUNCATED-SOURCE).
        captured_sys: list[str] = []

        async def _fake_complete(**kwargs):
            captured_sys.append(kwargs["messages"][0]["content"])
            return _disp_result('{"verdict": "APPROVE", "failure_layer": "NONE", "defect": "", "fix_hint": ""}')

        async def _fake_gate_exec(cmd, timeout_sec=30):
            if "audit.py --inputs-only" in cmd:
                return SimpleNamespace(return_code=0, stdout='{"input_intact_ok": true, "issues": []}', stderr="")
            if "staged-inspect" in cmd:
                return SimpleNamespace(return_code=0, stdout='{"ok": true, "files": [{"rel": "a.json", "size": 10}], "issues": []}', stderr="")
            if "policy_docs.json" in cmd:
                return SimpleNamespace(return_code=0, stdout="{}", stderr="")
            return SimpleNamespace(return_code=0, stdout="", stderr="")

        gate = PreCommitGate(SimpleNamespace(complete=_fake_complete), BudgetAndTimeGovernor())
        await gate.verify_batch_plan(
            env=SimpleNamespace(exec=_fake_gate_exec),
            instruction="Compute report",
            state={},
            action_plan={"outputs": [{"path": "/app/output/a.json"}], "external_mutations": []},
        )
        self.assertIn("POLICY CLAUSE-BY-CLAUSE", captured_sys[0])
        self.assertIn("DATA & PARSING INTEGRITY", captured_sys[0])

    async def test_v6_agent_xlsx_hack_guard_semantic_zero_warning_and_window_turns_12(self) -> None:
        import re
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from harbor.models.agent.context import AgentContext
        from vnpt_harness.agent import _LoopState

        agent = self.agent
        mem = MemoryAndLivelockPlane(window_turns=14)
        gov = BudgetAndTimeGovernor()
        ls = _LoopState(
            instruction="Update workbook",
            manifest=EnvManifest(topology="CLI_DATA", input_dirs=["/app/files"]),
            route=RouteDecision(needs_upfront_policy=False),
            input_write_re=re.compile(r"(?!)"),
            case_verify_checks=[],
        )
        env_zero = SimpleNamespace(
            exec=AsyncMock(return_value=SimpleNamespace(return_code=0, stdout="Corrections applied: 0\nDone\n", stderr="")),
            upload_file=AsyncMock(),
        )

        # 1. Manual zipfile/XML .xlsx hack blocked in both write_file and run_shell.
        bad_py = (
            "import zipfile, xml.etree.ElementTree as ET\n"
            "with zipfile.ZipFile('/tmp/work/staged_output/a.xlsx', 'w') as z:\n"
            "    z.writestr('xl/worksheets/sheet1.xml', '<worksheet/>')\n"
        )
        wf_blk = await agent._exec_file_tool(
            env=env_zero, memory=mem, governor=gov, ls=ls, fn_name="write_file",
            args={"path": "/tmp/work/hack.py", "content": bad_py},
        )
        self.assertTrue(wf_blk.guard_blocked)
        self.assertIn("xlsx-patch", wf_blk.obs)

        sh_blk = await agent._exec_shell_tool(
            env=env_zero, memory=mem, governor=gov, ls=ls,
            cmd="python3 -c \"import zipfile; z=zipfile.ZipFile('/tmp/work/a.xlsx','w'); z.writestr('xl/worksheets/sheet1.xml','x')\"",
        )
        self.assertTrue(sh_blk.guard_blocked)
        self.assertIn("xlsx-patch", sh_blk.obs)

        # 2. /tmp/work/*.py exiting 0 with "Corrections applied: 0" emits [SEMANTIC WARNING] and flags had_semantic_error.
        sem_out = await agent._exec_shell_tool(
            env=env_zero, memory=mem, governor=gov, ls=ls,
            cmd="python3 /tmp/work/my_solver.py",
        )
        self.assertTrue(sem_out.had_semantic_error)
        self.assertIn("[SEMANTIC WARNING:", sem_out.obs)

        # 3. Verify VNPTTrack2Agent.run initializes MemoryAndLivelockPlane with window_turns=14.
        seen_windows: list[int] = []
        orig_mem = MemoryAndLivelockPlane

        def _spy_mem(*args, **kwargs):
            seen_windows.append(kwargs.get("window_turns", -1))
            return orig_mem(*args, **kwargs)

        class _QuickDisp:
            tier_collapse_warning = None
            models = {"v-flash": "v-flash", "v-swift": "v-swift", "v-pro": "v-pro"}

            def __init__(self, **kw):
                pass

            async def complete(self, **kw):
                return DispatchResult(
                    content="", reasoning_content=None,
                    tool_calls=[{"id": "c1", "name": "finish_task", "arguments": {"summary": "done"}, "raw_arguments": "{}", "parse_error": None}],
                    finish_reason="tool_calls", response_id="r1", model="v-flash", tier=kw["tier"],
                    prompt_tokens=10, completion_tokens=5, cached_tokens=0,
                    raw_message_dict={"role": "assistant", "content": ""},
                )

            async def close(self):
                pass

        with tempfile.TemporaryDirectory() as td:
            a2 = VNPTTrack2Agent(logs_dir=Path(td), model_name="openai/v-swift")
            with (
                patch("vnpt_harness.agent.MemoryAndLivelockPlane", side_effect=_spy_mem),
                patch("vnpt_harness.agent.ModelDispatcher", _QuickDisp),
                patch("vnpt_harness.agent.run_prober", AsyncMock(return_value=EnvManifest(topology="CLI_DATA", requires_output_files=False))),
                patch("vnpt_harness.agent.promote_staged_outputs_if_needed", AsyncMock(return_value=[])),
                patch("vnpt_harness.agent.run_post_audit", AsyncMock(return_value=AuditReport(passed=True, input_intact_ok=True))),
                patch("vnpt_harness.agent.verify_post_commit_readback", AsyncMock(side_effect=lambda env, **kw: kw["audit_report"])),
            ):
                await a2.run("Simple task", SimpleNamespace(exec=AsyncMock(return_value=SimpleNamespace(return_code=0, stdout="", stderr="")), upload_file=AsyncMock()), AgentContext())
        self.assertEqual(seen_windows, [12])


if __name__ == "__main__":
    unittest.main()
