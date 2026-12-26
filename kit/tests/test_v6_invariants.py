"""Tier 0 unit & replay tests for VNPT Track 2 Harness v6.0 invariants (0 LLM tokens)."""

from __future__ import annotations

import os
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

import json
import re
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from vnpt_harness.agent import VNPTTrack2Agent, _LoopState
from vnpt_harness.container_pkg import commit_exec, load_bundle
from vnpt_harness.control_plane.budget import BudgetAndTimeGovernor
from vnpt_harness.control_plane.container_io import exec_safe, upload_text
from vnpt_harness.control_plane.guards import extract_expected_output_paths
from vnpt_harness.control_plane.memory import MemoryAndLivelockPlane
from vnpt_harness.control_plane.router import DecisionRouter, RouteDecision
from vnpt_harness.stages.prober import EnvManifest
from vnpt_harness.stages.verifier_gate import GateVerdict, PreCommitGate


class TestV6Invariants(unittest.IsolatedAsyncioTestCase):
    def test_bundle_includes_commit_exec(self) -> None:
        bundle = load_bundle()
        self.assertIn("commit_exec.py", bundle)
        self.assertIn("extract.py", bundle)
        self.assertIn("gui_driver.py", bundle)

    async def test_exec_safe_catches_timeout_without_crashing(self) -> None:
        env_rt = SimpleNamespace(exec=AsyncMock(side_effect=RuntimeError("Command timed out after 60 seconds")))
        res = await exec_safe(env_rt, "python3 slow.py", timeout_sec=60)
        self.assertEqual(res.return_code, 124)
        self.assertIn("COMMAND_TIMEOUT", res.stderr)

        env_to = SimpleNamespace(exec=AsyncMock(side_effect=TimeoutError("timed out")))
        res2 = await exec_safe(env_to, "python3 slow.py", timeout_sec=30)
        self.assertEqual(res2.return_code, 124)
        self.assertIn("COMMAND_TIMEOUT", res2.stderr)

    async def test_upload_text_falls_back_when_upload_file_hangs(self) -> None:
        import asyncio

        async def _hang_upload(*args, **kwargs):
            await asyncio.sleep(5.0)

        exec_mock = AsyncMock(return_value=SimpleNamespace(return_code=0, stdout="", stderr=""))
        env = SimpleNamespace(upload_file=_hang_upload, exec=exec_mock)
        await upload_text(env, "/tmp/work/solver.py", "print(42)\n", timeout_sec=0.1)
        self.assertGreaterEqual(exec_mock.call_count, 1)

    def test_extract_expected_output_paths_filters_wildcards(self) -> None:
        inst = (
            "Write report to `/app/output/answer.json` and `/app/output/lich_phong_van.json`. "
            "Copy files into `/app/output/han_che/<rel>` or `/app/output/...`."
        )
        paths = extract_expected_output_paths(inst)
        self.assertEqual(paths, ["/app/output/answer.json", "/app/output/lich_phong_van.json"])

    def test_commit_exec_idempotent_http_and_302_and_script(self) -> None:
        received: list[tuple[str, str, bytes]] = []

        class _Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length)
                received.append((self.path, self.headers.get("Cookie", ""), body))
                if self.path == "/redirect-ok":
                    self.send_response(302)
                    self.send_header("Location", "/done")
                    self.end_headers()
                else:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b'{"sent": true}')

            def log_message(self, format: str, *args) -> None:
                pass

        srv = HTTPServer(("127.0.0.1", 0), _Handler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                td_p = Path(td)
                staged = td_p / "staged_output"
                staged.mkdir()
                (staged / "answer.json").write_text('{"ok": 1}', encoding="utf-8")
                out_dir = td_p / "output"
                ledger = td_p / "commit_ledger.json"
                sess = td_p / ".session"
                sess.write_text("session=tok123", encoding="utf-8")
                script_counter = td_p / "script_runs.txt"
                cscript = td_p / "run_once.py"
                cscript.write_text(
                    f"from pathlib import Path\np = Path({str(script_counter)!r})\n"
                    "p.write_text((p.read_text() if p.exists() else '') + 'X')\n",
                    encoding="utf-8",
                )
                plan = {
                    "outputs": [{"path": "/app/output/answer.json"}],
                    "external_mutations": [
                        {
                            "idempotency_key": "mail:u1:M-1",
                            "method": "POST",
                            "url": f"http://127.0.0.1:{port}/mail/send",
                            "json": {"to": "u1@example.com", "in_reply_to": "M-1"},
                        },
                        {
                            "idempotency_key": "approve:101",
                            "method": "POST",
                            "url": f"http://127.0.0.1:{port}/redirect-ok",
                            "form": {"action": "approve"},
                        },
                    ],
                    "commit_script": str(cscript),
                }
                with (
                    patch.object(commit_exec, "LEDGER_PATH", ledger),
                    patch.object(commit_exec, "STAGED_DIR", staged),
                    patch.object(commit_exec, "OUTPUT_DIR", out_dir),
                    patch.object(commit_exec, "SESSION_FILE", sess),
                    patch.object(commit_exec, "check_inputs_intact", return_value=(True, [])),
                ):
                    r1 = commit_exec.execute_plan(plan)
                    self.assertTrue(r1["ok"], msg=r1)
                    self.assertEqual(len(received), 2)
                    self.assertEqual(received[0][1], "session=tok123")
                    self.assertEqual(script_counter.read_text(), "X")
                    self.assertTrue((out_dir / "answer.json").is_file())

                    # Running the EXACT same plan a 2nd time MUST send ZERO additional HTTP requests and run script ZERO times!
                    r2 = commit_exec.execute_plan(plan)
                    self.assertTrue(r2["ok"], msg=r2)
                    self.assertEqual(len(received), 2)
                    self.assertEqual(script_counter.read_text(), "X")
                    self.assertTrue(all(m.get("skipped") for m in r2["mutations"]))
                    self.assertTrue(r2["commit_script_result"]["skipped"])
        finally:
            srv.shutdown()
            srv.server_close()

    async def test_gate_blocks_missing_expected_output_and_readonly_mutation(self) -> None:
        disp = SimpleNamespace(complete=AsyncMock())
        gate = PreCommitGate(disp, BudgetAndTimeGovernor())

        async def _fake_exec(cmd, timeout_sec=30):
            if "audit.py --inputs-only" in cmd:
                return SimpleNamespace(return_code=0, stdout='{"input_intact_ok": true, "issues": []}', stderr="")
            if "staged-inspect" in cmd:
                return SimpleNamespace(
                    return_code=0,
                    stdout='{"ok": true, "files": [{"rel": "only_one.json", "size": 20}], "issues": []}',
                    stderr="",
                )
            return SimpleNamespace(return_code=0, stdout="", stderr="")

        env = SimpleNamespace(exec=_fake_exec)
        # 1. Missing required /app/output/answer.json rejected deterministically (0 LLM calls).
        v_miss, cid_miss = await gate.verify_batch_plan(
            env=env,
            instruction="Ghi kết quả vào `/app/output/answer.json`.",
            state={},
            action_plan={"outputs": [{"path": "/app/output/only_one.json"}], "external_mutations": []},
        )
        self.assertEqual(v_miss.verdict, "REJECT")
        self.assertEqual(cid_miss, "symbolic-missing-expected-output")
        disp.complete.assert_not_called()

        # 2. Read-only contract violated by external_mutations -> instant REJECT (0 LLM calls).
        v_ro, cid_ro = await gate.verify_batch_plan(
            env=env,
            instruction="Đây là việc tra cứu: không tạo, sửa, hủy hay xóa bất kỳ dữ liệu nào.",
            state={},
            action_plan={"outputs": [], "external_mutations": [{"method": "POST", "url": "http://shop.local/x"}]},
        )
        self.assertEqual(v_ro.verdict, "REJECT")
        self.assertEqual(cid_ro, "symbolic-readonly-contract")
        disp.complete.assert_not_called()

    async def test_gui_finish_gate_blocks_zero_commit_exit_and_pending_items(self) -> None:
        agent = VNPTTrack2Agent(logs_dir="/tmp/vnpt_v6_test_logs", model_name="openai/v-pro")
        mem = MemoryAndLivelockPlane(is_gui=True)
        gov = BudgetAndTimeGovernor()
        ls = _LoopState(
            instruction="Duyệt các phiếu chi của tuần 45 trên phần mềm Sổ quỹ.",
            manifest=EnvManifest(topology="GUI_X11", gui_x11=True, requires_output_files=True),
            route=RouteDecision(topology="GUI_X11", task_type="GUI_X11", difficulty="HARD"),
            input_write_re=re.compile(r"(?!)"),
            case_verify_checks=[],
        )
        env = SimpleNamespace(exec=AsyncMock(return_value=SimpleNamespace(return_code=0, stdout="NONEMPTY", stderr="")))

        # 1. Zero commits on mutating GUI task -> BLOCKED!
        blk = await agent._check_finish_allowed(env=env, memory=mem, governor=gov, ls=ls)
        self.assertIsNotNone(blk)
        self.assertIn("Zero `gui_act_commit`", blk or "")

        # 2. Pending in-scope item in gui_scope_manifest -> BLOCKED!
        ls.finish_warned = False
        mem.record_commit("PC-9002", {"kind": "GUI_CLICK"})
        mem.apply_delta({
            "gui_scope_manifest": {
                "PC-9002": {"in_scope": True, "status": "COMMITTED_VERIFIED"},
                "PC-9003": {"in_scope": True, "status": "PENDING"},
            }
        })
        blk2 = await agent._check_finish_allowed(env=env, memory=mem, governor=gov, ls=ls)
        self.assertIsNotNone(blk2)
        self.assertIn("PC-9003", blk2 or "")

        # 3. Once all in-scope items are committed -> ALLOWED!
        ls.finish_warned = False
        mem.record_commit("PC-9003", {"kind": "GUI_CLICK"})
        ok_fin = await agent._check_finish_allowed(env=env, memory=mem, governor=gov, ls=ls)
        self.assertIsNone(ok_fin)

    async def test_dispatcher_retries_truncated_empty_write_file_tool_call(self) -> None:
        from vnpt_harness.control_plane.dispatcher import ModelDispatcher

        calls: list[dict] = []
        tc_trunc = SimpleNamespace(
            id="c1",
            function=SimpleNamespace(name="write_file", arguments='{"path": "/tmp/work/solver.py"}'),
        )
        tc_ok = SimpleNamespace(
            id="c2",
            function=SimpleNamespace(name="write_file", arguments='{"path": "/tmp/work/solver.py", "content": "print(1)"}'),
        )
        r1 = SimpleNamespace(
            id="r1",
            model="org/v-pro",
            choices=[SimpleNamespace(message=SimpleNamespace(content="", reasoning_content=None, tool_calls=[tc_trunc]), finish_reason="length")],
            usage=SimpleNamespace(prompt_tokens=100, completion_tokens=12288, prompt_tokens_details=None),
        )
        r2 = SimpleNamespace(
            id="r2",
            model="org/v-pro",
            choices=[SimpleNamespace(message=SimpleNamespace(content="", reasoning_content=None, tool_calls=[tc_ok]), finish_reason="tool_calls")],
            usage=SimpleNamespace(prompt_tokens=100, completion_tokens=500, prompt_tokens_details=None),
        )

        async def _create(**kw):
            calls.append(kw)
            return r1 if len(calls) == 1 else r2

        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=_create)))
        disp = ModelDispatcher(
            base_url="http://example.invalid/v1",
            api_key="k",
            default_model_id="org/v-pro",
            governor=BudgetAndTimeGovernor(),
            models_env="org/v-flash,org/v-swift,org/v-pro",
            client=client,
        )
        res = await disp.complete(
            tier="v-pro",
            messages=[{"role": "system", "content": "s"}, {"role": "user", "content": "u"}],
            reasoning_effort="low",
            max_tokens=12288,
        )
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1]["max_tokens"], 20480)
        self.assertEqual(res.tool_calls[0]["arguments"]["content"], "print(1)")

    async def test_inspect_image_ai_guard_falls_back_to_vswift_without_crashing(self) -> None:
        import httpx
        import openai
        from vnpt_harness.control_plane.dispatcher import DispatchResult

        agent = VNPTTrack2Agent(logs_dir="/tmp/vnpt_v6_test_logs", model_name="openai/v-pro")
        calls: list[str] = []

        async def _fake_complete(**kw):
            calls.append(kw["tier"])
            if kw["tier"] == "v-pro":
                req = httpx.Request("POST", "http://example.invalid/v1/chat/completions")
                resp = httpx.Response(400, request=req, json={"error": {"message": "Request blocked by AI Guard"}})
                raise openai.BadRequestError("Request blocked by AI Guard", response=resp, body=None)
            return DispatchResult(
                content="Total: 500000 VND",
                reasoning_content=None,
                tool_calls=[],
                finish_reason="stop",
                response_id="vis-fb",
                model="v-swift",
                tier="v-swift",
                prompt_tokens=10,
                completion_tokens=5,
                cached_tokens=0,
            )

        env = SimpleNamespace(
            exec=AsyncMock(return_value=SimpleNamespace(return_code=0, stdout='{"b64": "AAAA"}', stderr="")),
            upload_file=AsyncMock(),
        )
        mem = MemoryAndLivelockPlane()
        with patch("vnpt_harness.agent.upload_text", AsyncMock()):
            out, rid = await agent._run_inspect_image(
                env=env,
                dispatcher=SimpleNamespace(complete=_fake_complete),
                path="/app/files/doc.png",
                question="Read total",
                box="",
                page=1,
                use_pro=True,
                memory=mem,
            )
        self.assertEqual(calls, ["v-pro", "v-swift"])
        self.assertEqual(rid, "vis-fb")
        self.assertIn("500000 VND", out)

    def test_gui_v6_irreversible_edit_guard_and_critic_budget(self) -> None:
        from vnpt_harness.stages.gui_engine import is_irreversible

        # Text-field clearing via BackSpace / "Xóa sạch ô" must NEVER be blocked as irreversible record delete!
        self.assertFalse(
            is_irreversible(
                intent_text="Xóa sạch ô 'Mức lương chính thức' bằng End + Backspace",
                ops=[
                    {"action": "click", "x": 1240, "y": 642},
                    {"action": "key", "key": "End"},
                    {"action": "key", "key": "BackSpace"},
                ],
            )
        )
        # Clicking a real Delete/Approve button IS still irreversible!
        self.assertTrue(
            is_irreversible(
                intent_text="Nhấn nút Duyệt phiếu PC-4442",
                ops=[{"action": "click", "x": 295, "y": 187}],
            )
        )
        # GUI critic allows commits down to 18s remaining and up to 24 calls.
        now = [0.0]
        gov = BudgetAndTimeGovernor(timeout_sec=600.0, clock=lambda: now[0])
        self.assertEqual(gov.max_gui_critic_calls, 24)
        now[0] = 580.0  # 20s remaining -> still allowed!
        self.assertTrue(gov.can_call_gui_critic())
        now[0] = 585.0  # 15s remaining -> blocked
        self.assertFalse(gov.can_call_gui_critic())

    async def test_late_trial_api_connection_error_finalizes_gracefully_instead_of_crashing(self) -> None:
        import httpx
        import openai
        from harbor.models.agent.context import AgentContext
        from vnpt_harness.stages.post_audit import AuditReport

        class _LateTimeoutDisp:
            tier_collapse_warning = None
            models = {"v-flash": "v-flash", "v-swift": "v-swift", "v-pro": "v-pro"}

            def __init__(self, *, governor, **kw):
                self._gov = governor

            async def complete(self, **kw):
                # Simulate late trial (>= 450s elapsed) when timeout/connection error hits.
                self._gov.start_ts -= 500.0
                raise openai.APIConnectionError(request=httpx.Request("POST", "http://example.invalid/v1/chat/completions"))

            async def close(self):
                pass

        with tempfile.TemporaryDirectory() as td:
            agent = VNPTTrack2Agent(logs_dir=Path(td), model_name="openai/v-pro")
            ctx = AgentContext()
            post_audit_called = []

            async def _fake_post_audit(*a, **kw):
                post_audit_called.append(True)
                return AuditReport(passed=True, input_intact_ok=True)

            with (
                patch("vnpt_harness.agent.ModelDispatcher", _LateTimeoutDisp),
                patch("vnpt_harness.agent.run_prober", AsyncMock(return_value=EnvManifest(topology="GUI_HTTP", requires_output_files=False))),
                patch("vnpt_harness.agent.promote_staged_outputs_if_needed", AsyncMock(return_value=[])),
                patch("vnpt_harness.agent.run_post_audit", side_effect=_fake_post_audit),
                patch("vnpt_harness.agent.verify_post_commit_readback", AsyncMock(side_effect=lambda env, **kw: kw["audit_report"])),
            ):
                # Must NOT raise APIConnectionError; must cleanly reach Stage 4 post-audit!
                await agent.run("GUI task", SimpleNamespace(exec=AsyncMock(return_value=SimpleNamespace(return_code=0, stdout="", stderr="")), upload_file=AsyncMock()), ctx)
            self.assertEqual(post_audit_called, [True])
            self.assertEqual(ctx.metadata["vnpt_telemetry"]["termination_reason"], "late_trial_timeout_finalize")

    async def test_vision_batch_blocks_late_trial_sweeps_below_160s(self) -> None:
        from vnpt_harness.stages.vision_batch import run_batch_inspect_documents

        now = [0.0]
        gov = BudgetAndTimeGovernor(timeout_sec=600.0, clock=lambda: now[0])
        now[0] = 460.0  # 140s remaining (<160s cap)
        disp = SimpleNamespace(complete=AsyncMock())
        out = await run_batch_inspect_documents(
            env=SimpleNamespace(exec=AsyncMock()),
            dispatcher=disp,
            governor=gov,
            memory=MemoryAndLivelockPlane(),
            paths=["/app/files/a.pdf"],
            extraction_prompt="Read",
        )
        self.assertFalse(out["ok"])
        self.assertIn("BATCH_OCR_TIME_CAP", out["error"])
        disp.complete.assert_not_called()


if __name__ == "__main__":
    unittest.main()
