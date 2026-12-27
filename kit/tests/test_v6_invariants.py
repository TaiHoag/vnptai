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

    def test_v66_aimd_pacer_backoff_and_recovery(self) -> None:
        from vnpt_harness.control_plane import dispatcher as disp_mod

        with tempfile.TemporaryDirectory() as td:
            state_p = Path(td) / "pacer.json"
            with patch.dict(os.environ, {"VNPT_PACER_STATE_FILE": str(state_p)}):
                g1 = disp_mod._record_cooldown_sync(1.0)
                self.assertGreater(g1, disp_mod._PACER_DEFAULT_GAP_SEC)
                g2 = disp_mod._record_cooldown_sync(1.0)
                self.assertGreater(g2, g1)
                self.assertLessEqual(g2, disp_mod._PACER_MAX_GAP_SEC)
                for _ in range(disp_mod._PACER_CLEAN_STREAK_TARGET):
                    g_rec = disp_mod._record_clean_call_sync()
                self.assertLess(g_rec, g2)

    async def test_v66_dispatcher_retries_429_down_to_10s_remaining(self) -> None:
        import httpx
        import openai
        from vnpt_harness.control_plane.dispatcher import ModelDispatcher

        now = [585.0]  # 15s remaining (> 10s floor!)
        gov = BudgetAndTimeGovernor(timeout_sec=600.0, clock=lambda: now[0])
        req = httpx.Request("POST", "http://example.invalid/v1/chat/completions")
        resp429 = httpx.Response(429, request=req, json={"error": {"message": "Rate limit exceeded"}})
        ok_resp = SimpleNamespace(
            id="r-ok",
            model="org/v-pro",
            choices=[SimpleNamespace(message=SimpleNamespace(content="ok", reasoning_content=None, tool_calls=[]), finish_reason="stop")],
            usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, prompt_tokens_details=None),
        )
        calls = 0

        async def _create(**kw):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise openai.RateLimitError("Rate limit exceeded", response=resp429, body={"error": {"message": "Rate limit exceeded"}})
            return ok_resp

        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=_create)))
        disp = ModelDispatcher(
            base_url="http://example.invalid/v1",
            api_key="k",
            default_model_id="org/v-pro",
            governor=gov,
            models_env="org/v-flash,org/v-swift,org/v-pro",
            client=client,
        )
        with patch("vnpt_harness.control_plane.dispatcher.asyncio.sleep", AsyncMock()):
            res = await disp.complete(tier="v-pro", messages=[{"role": "system", "content": "s"}, {"role": "user", "content": "u"}])
        self.assertEqual(calls, 2)
        self.assertEqual(res.content, "ok")

    async def test_v66_late_rate_limit_reraises_when_zero_work_exists(self) -> None:
        import httpx
        import openai
        from harbor.models.agent.context import AgentContext

        class _Late429Disp:
            tier_collapse_warning = None
            models = {"v-flash": "v-flash", "v-swift": "v-swift", "v-pro": "v-pro"}

            def __init__(self, *, governor, **kw):
                self._gov = governor

            async def complete(self, **kw):
                self._gov.start_ts -= 500.0
                req = httpx.Request("POST", "http://example.invalid/v1/chat/completions")
                resp = httpx.Response(429, request=req, json={"error": {"message": "Rate limit exceeded"}})
                raise openai.RateLimitError("Rate limit exceeded", response=resp, body=None)

            async def close(self):
                pass

        with tempfile.TemporaryDirectory() as td:
            agent = VNPTTrack2Agent(logs_dir=Path(td), model_name="openai/v-pro")
            ctx = AgentContext()
            env = SimpleNamespace(
                exec=AsyncMock(return_value=SimpleNamespace(return_code=0, stdout="EMPTY", stderr="")),
                upload_file=AsyncMock(),
            )
            with (
                patch("vnpt_harness.agent.ModelDispatcher", _Late429Disp),
                patch("vnpt_harness.agent.run_prober", AsyncMock(return_value=EnvManifest(topology="BIZ_HTTP", requires_output_files=True))),
            ):
                with self.assertRaises(openai.RateLimitError):
                    await agent.run("BIZ task", env, ctx)

    async def test_v66_stage4_promotes_gui_outputs_when_required(self) -> None:
        from harbor.models.agent.context import AgentContext
        from vnpt_harness.stages.post_audit import AuditReport

        class _DoneDisp:
            tier_collapse_warning = None
            models = {"v-flash": "v-flash", "v-swift": "v-swift", "v-pro": "v-pro"}

            def __init__(self, **kw):
                pass

            async def complete(self, **kw):
                from vnpt_harness.control_plane.dispatcher import DispatchResult
                return DispatchResult(
                    content="done",
                    reasoning_content=None,
                    tool_calls=[],
                    finish_reason="stop",
                    response_id="r1",
                    model="v-pro",
                    tier="v-pro",
                    prompt_tokens=10,
                    completion_tokens=5,
                    cached_tokens=0,
                    raw_message_dict={"role": "assistant", "content": "done"},
                )

            async def close(self):
                pass

        promote_flags: list[bool] = []

        async def _fake_promote(env, **kw):
            promote_flags.append(bool(kw.get("allow_auto_promote")))
            return []

        with tempfile.TemporaryDirectory() as td:
            agent = VNPTTrack2Agent(logs_dir=Path(td), model_name="openai/v-pro")
            ctx = AgentContext()
            env = SimpleNamespace(
                exec=AsyncMock(return_value=SimpleNamespace(return_code=0, stdout="", stderr="")),
                upload_file=AsyncMock(),
            )
            with (
                patch("vnpt_harness.agent.ModelDispatcher", _DoneDisp),
                patch("vnpt_harness.agent.run_prober", AsyncMock(return_value=EnvManifest(topology="GUI_HTTP", gui_http=True, requires_output_files=True))),
                patch("vnpt_harness.agent.promote_staged_outputs_if_needed", side_effect=_fake_promote),
                patch("vnpt_harness.agent.run_post_audit", AsyncMock(return_value=AuditReport(passed=True, input_intact_ok=True))),
                patch("vnpt_harness.agent.verify_post_commit_readback", AsyncMock(side_effect=lambda env, **kw: kw["audit_report"])),
            ):
                await agent.run("Ghi /app/output/answer.json", env, ctx)
        self.assertEqual(promote_flags, [True])

    def test_v66_create_xlsx_and_guard_allowlist(self) -> None:
        from vnpt_harness.container_pkg._ooxml import create_xlsx, dump_xlsx
        from vnpt_harness.control_plane.guards import check_manual_xlsx_xml_hack

        with tempfile.TemporaryDirectory() as td:
            dst = Path(td) / "bang_luong.xlsx"
            res = create_xlsx(
                dst,
                {
                    "Luong": [["Ma NV", "Luong", "Thuong"], ["NV01", 1000, 200], ["Tong", "=SUM(B2:B2)", "=SUM(C2:C2)"]],
                    "GhiChu": [{"A": "OK", "B": 42}],
                },
                recalc=False,
            )
            self.assertTrue(res["ok"], msg=res)
            self.assertEqual(res["sheets"], ["Luong", "GhiChu"])
            self.assertEqual(res["formula_cells"], 2)
            dumped = dump_xlsx(dst)
            self.assertIn("Luong", dumped["sheets"])
            self.assertEqual(dumped["sheets"]["Luong"][1]["cols"]["A"], "NV01")
            self.assertEqual(dumped["sheets"]["GhiChu"][0]["cols"]["B"], "42")

        good = "from _ooxml import create_xlsx\ncreate_xlsx('/tmp/work/staged_output/a.xlsx', {'S': [[1]]})\n"
        self.assertIsNone(check_manual_xlsx_xml_hack(good))
        good_cli = "subprocess.run(['python3', '/tmp/work/extract.py', 'xlsx-create', 'a.xlsx', '--spec-file', 's.json'])\n"
        self.assertIsNone(check_manual_xlsx_xml_hack(good_cli))

    def test_v66_probe_spa_ssr_nav_and_mail_inbox(self) -> None:
        from vnpt_harness.container_pkg import probe as probe_mod

        class _MockHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                routes = {
                    "/": (200, "text/html", '<html><head><title>SPA</title><script src="/app.js"></script></head><body><div id="app"></div><a href="/orders">Orders</a><a href="/mail">Mail</a></body></html>'),
                    "/app.js": (200, "application/javascript", 'fetch("/api/v1/me"); fetch("/api/v1/products"); fetch("/api/v1/products/update", {method: "POST"});'),
                    "/api/v1/me": (200, "application/json", '{"app": "Shop", "role": "admin"}'),
                    "/api/v1/products": (200, "application/json", '{"total": 2, "offset": 0, "nextOffset": null, "items": [{"sku": "SP1", "price": 10}]}'),
                    "/orders": (200, "text/html", '<html><head><title>Orders</title></head><body><table><tr><th>ID</th></tr><tr><td>DH-1</td></tr></table><form method="POST" action="/orders/save"><input name="status"></form></body></html>'),
                    "/mail": (200, "text/html", '<html><head><title>Inbox</title></head><body><a href="/mail/M-101">Order request</a></body></html>'),
                    "/mail/M-101": (200, "text/html", '<html><head><title>Thư M-101</title></head><body><p>Please process DH-1</p><a href="/files/po.pdf">PO</a></body></html>'),
                }
                status, ct, body = routes.get(self.path, (404, "text/plain", "not found"))
                self.send_response(status)
                self.send_header("Content-Type", ct)
                self.end_headers()
                self.wfile.write(body.encode("utf-8"))

            def log_message(self, format: str, *args) -> None:
                pass

        srv = HTTPServer(("127.0.0.1", 0), _MockHandler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                base = f"http://127.0.0.1:{port}"
                ext_dir = Path(td) / "extracted"
                fetched = [(f"{base}/", {"ok": True, "status": 200, "final_url": f"{base}/", "body": '<html><head><title>SPA</title><script src="/app.js"></script></head><body><div id="app"></div><a href="/orders">Orders</a></body></html>'})]
                spa = probe_mod._introspect_spa_apis(fetched, cookie_str="", secrets=[], save_dir=ext_dir, deadline=probe_mod.time.monotonic() + 5.0)
                self.assertIn("/api/v1/products", spa["routes"])
                self.assertIn("/api/v1/products/update", spa["mutating_routes"])
                self.assertTrue(any(c["route"] == "/api/v1/products" and c["total"] == 2 for c in spa["collections"]))

                # Also verify SSR nav crawl and mail inbox dump via local monkeypatch of .local host check.
                with patch.object(probe_mod, "WORK", Path(td)):
                    pmap_local = [{"links": [{"href": f"{base}/orders"}, {"href": f"{base}/mail"}]}]
                    orig_urlsplit = probe_mod.urllib.parse.urlsplit
                    fake_res = {
                        "ok": True,
                        "status": 200,
                        "final_url": f"{base}/mail",
                        "body": '<html><head><title>Inbox</title></head><body><a href="/mail/M-101">Req</a></body></html>',
                    }
                    with patch.object(probe_mod, "http_get", side_effect=lambda u, **kw: fake_res if u.endswith("/mail") else {"ok": True, "status": 200, "final_url": u, "body": '<html><head><title>M-101</title></head><body><p>Hello</p><a href="/files/po.pdf">PO</a></body></html>'}):
                        inbox = probe_mod._dump_mail_inbox(
                            ["shop.local"],
                            pmap_local,
                            cookie_str="",
                            secrets=[],
                            save_dir=ext_dir,
                            deadline=probe_mod.time.monotonic() + 5.0,
                        )
                    self.assertEqual(inbox["count"], 1)
                    self.assertEqual(inbox["messages"][0]["id"], "M-101")
                    _ = orig_urlsplit
        finally:
            srv.shutdown()
            srv.server_close()

    def test_v66_gui_rotate_sweep_and_single_frame_eviction(self) -> None:
        from vnpt_harness.container_pkg import gui_driver as gd

        # 2x3 RGB image -> rotate 90° clockwise becomes 3x2.
        rgb = bytearray([10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 110, 120, 130, 140, 150, 160, 170, 180])
        nw, nh, rot90 = gd._rotate_rgb(2, 3, rgb, 90)
        self.assertEqual((nw, nh), (3, 2))
        self.assertEqual(len(rot90), len(rgb))
        _, _, back = gd._rotate_rgb(nw, nh, rot90, 270)
        self.assertEqual(bytes(back), bytes(rgb))

        # do_sweep stops early when screen diff_pct < stop_diff_threshold.
        png1 = gd._png_encode_rgb(4, 4, bytearray([0] * 48))
        png2 = gd._png_encode_rgb(4, 4, bytearray([255] * 48))
        with tempfile.TemporaryDirectory() as td:
            with (
                patch.object(gd, "GUI_DIR", Path(td)),
                patch.object(gd, "META_FILE", Path(td) / "meta.json"),
                patch.object(gd, "_capture_raw_bytes", return_value=png1),
                patch.object(gd, "_settle_and_capture_bytes", side_effect=[(png2, 0.2), (png2, 0.2), (png2, 0.2)]),
                patch.object(gd, "_dispatch_http_op", return_value={"ok": True}),
            ):
                sw = gd.do_sweep("http", steps=5)
            self.assertTrue(sw["stopped_early"])
            self.assertEqual(sw["total_frames"], 3)

        # Single-frame eviction on GUI tasks (anti-"clicking the past").
        mem = MemoryAndLivelockPlane(is_gui=True)
        hist = [
            {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64,OLD"}}, {"type": "text", "text": "f1"}]},
            {"role": "assistant", "content": "ok1"},
            {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64,NEW"}}, {"type": "text", "text": "f2"}]},
        ]
        msgs = mem.build_messages(system_prompt="s", pinned_task_block="t", raw_history=hist)
        imgs_left = sum(
            1
            for m in msgs
            if isinstance(m.get("content"), list)
            and any(isinstance(p, dict) and p.get("type") == "image_url" for p in m["content"])
        )
        self.assertEqual(imgs_left, 1)

    async def test_v66_vision_batch_skips_native_text_pdf(self) -> None:
        from vnpt_harness.stages.vision_batch import run_batch_inspect_documents

        rich_text = "Dieu 1. Quy che chi tra cong tac phi ap dung tu 01/01/2026 cho toan bo nhan vien. " * 5

        async def _fake_exec(cmd, timeout_sec=30):
            if "pdftotext" in cmd:
                return SimpleNamespace(return_code=0, stdout=rich_text, stderr="")
            return SimpleNamespace(return_code=0, stdout="", stderr="")

        disp = SimpleNamespace(complete=AsyncMock())
        with patch("vnpt_harness.stages.vision_batch.upload_text", AsyncMock()):
            out = await run_batch_inspect_documents(
                env=SimpleNamespace(exec=_fake_exec),
                dispatcher=disp,
                governor=BudgetAndTimeGovernor(),
                memory=MemoryAndLivelockPlane(),
                paths=["/app/files/policy.pdf"],
                extraction_prompt="Read clauses",
            )
        self.assertTrue(out["ok"])
        disp.complete.assert_not_called()
        self.assertEqual(out["index"]["documents"][0]["tier"], "pdftotext")

    async def test_v66_gui_critic_fast_path_vswift_and_escalates_on_reject(self) -> None:
        from vnpt_harness.control_plane.dispatcher import DispatchResult

        calls: list[str] = []

        async def _complete_approve(**kw):
            calls.append(kw["tier"])
            return DispatchResult(
                content='{"verdict": "APPROVE", "failure_layer": "NONE", "defect": "", "fix_hint": ""}',
                reasoning_content=None,
                tool_calls=[],
                finish_reason="stop",
                response_id="sw-ok",
                model="v-swift",
                tier="v-swift",
                prompt_tokens=10,
                completion_tokens=10,
                cached_tokens=0,
            )

        env = SimpleNamespace(
            exec=AsyncMock(return_value=SimpleNamespace(return_code=0, stdout='{"input_intact_ok": true, "issues": []}', stderr=""))
        )
        gate = PreCommitGate(SimpleNamespace(complete=_complete_approve), BudgetAndTimeGovernor())
        state = {"gui_scope_manifest": {"NP-100": {"in_scope": True, "decision": "APPROVE", "status": "PENDING"}}}
        v, cid = await gate.verify_gui_action(env=env, instruction="Duyet NP-100", state=state, gui_intent={"item_id": "NP-100"})
        self.assertEqual(v.verdict, "APPROVE")
        self.assertEqual(cid, "sw-ok")
        self.assertEqual(calls, ["v-swift"])

        # Reject from v-swift escalates to v-pro!
        calls.clear()

        async def _complete_escalate(**kw):
            calls.append(kw["tier"])
            if kw["tier"] == "v-swift":
                txt = '{"verdict": "REJECT", "failure_layer": "GUI_GROUNDING", "defect": "off button", "fix_hint": "shift right"}'
            else:
                txt = '{"verdict": "APPROVE", "failure_layer": "NONE", "defect": "", "fix_hint": ""}'
            return DispatchResult(
                content=txt,
                reasoning_content=None,
                tool_calls=[],
                finish_reason="stop",
                response_id=f"{kw['tier']}-id",
                model=kw["tier"],
                tier=kw["tier"],
                prompt_tokens=10,
                completion_tokens=10,
                cached_tokens=0,
            )

        gate2 = PreCommitGate(SimpleNamespace(complete=_complete_escalate), BudgetAndTimeGovernor())
        v2, cid2 = await gate2.verify_gui_action(env=env, instruction="Duyet NP-100", state=state, gui_intent={"item_id": "NP-100"})
        self.assertEqual(v2.verdict, "APPROVE")
        self.assertEqual(cid2, "v-pro-id")
        self.assertEqual(calls, ["v-swift", "v-pro"])

    def test_v66_429_clock_minute_alignment(self) -> None:
        from vnpt_harness.control_plane.dispatcher import _compute_429_wait_sec

        # 1700000035 % 60 == 55 -> secs_to_next_min == 5.0
        w_end, s_end = _compute_429_wait_sec(1, 0.0, 200.0, now_epoch=1700000035.0)
        self.assertAlmostEqual(s_end, 5.0, places=3)
        self.assertGreaterEqual(w_end, 5.5)
        self.assertLessEqual(w_end, 7.1)

        # 1700000005 % 60 == 25 -> secs_to_next_min == 35.0
        w_mid1, s_mid1 = _compute_429_wait_sec(1, 0.0, 200.0, now_epoch=1700000005.0)
        self.assertAlmostEqual(s_mid1, 35.0, places=3)
        self.assertGreaterEqual(w_mid1, 3.0)
        self.assertLessEqual(w_mid1, 5.1)

        w_mid2, s_mid2 = _compute_429_wait_sec(2, 0.0, 200.0, now_epoch=1700000005.0)
        self.assertAlmostEqual(s_mid2, 35.0, places=3)
        self.assertGreaterEqual(w_mid2, 35.5)
        self.assertLessEqual(w_mid2, 37.3)

    async def test_v66_gate_late_clock_fastpath_and_vswift_fallback(self) -> None:
        from vnpt_harness.control_plane.dispatcher import DispatchResult

        async def _fake_exec(cmd, timeout_sec=30):
            if "audit.py --inputs-only" in cmd:
                return SimpleNamespace(return_code=0, stdout='{"input_intact_ok": true, "issues": []}', stderr="")
            if "staged-inspect" in cmd:
                return SimpleNamespace(
                    return_code=0,
                    stdout='{"ok": true, "files": [{"rel": "answer.json", "size": 30}], "issues": []}',
                    stderr="",
                )
            if "policy_docs.json" in cmd:
                return SimpleNamespace(return_code=0, stdout="{}", stderr="")
            return SimpleNamespace(return_code=0, stdout="", stderr="")

        env = SimpleNamespace(exec=_fake_exec)

        # 1. File-only plan with 35s remaining -> symbolic-finalize-fastpath (0 LLM calls).
        disp_fast = SimpleNamespace(complete=AsyncMock())
        now_fast = [0.0]
        gov_fast = BudgetAndTimeGovernor(timeout_sec=600.0, clock=lambda: now_fast[0])
        now_fast[0] = 565.0  # 35s remaining
        gate_fast = PreCommitGate(disp_fast, gov_fast)
        v_fast, cid_fast = await gate_fast.verify_batch_plan(
            env=env,
            instruction="Ghi kết quả vào `/app/output/answer.json`.",
            state={},
            action_plan={"outputs": [{"path": "/app/output/answer.json"}], "external_mutations": []},
        )
        self.assertEqual(v_fast.verdict, "APPROVE")
        self.assertEqual(cid_fast, "symbolic-finalize-fastpath")
        disp_fast.complete.assert_not_called()

        # 2. Mutating plan with 40s remaining -> uses fast v-swift critic (NOT slow v-pro).
        seen_tiers: list[str] = []

        async def _complete_sw(**kw):
            seen_tiers.append(kw["tier"])
            return DispatchResult(
                content='{"verdict": "APPROVE", "failure_layer": "NONE", "defect": "", "fix_hint": ""}',
                reasoning_content=None,
                tool_calls=[],
                finish_reason="stop",
                response_id="sw-gate-ok",
                model="v-swift",
                tier="v-swift",
                prompt_tokens=10,
                completion_tokens=10,
                cached_tokens=0,
            )

        now_sw = [0.0]
        gov_sw = BudgetAndTimeGovernor(timeout_sec=600.0, clock=lambda: now_sw[0])
        now_sw[0] = 560.0  # 40s remaining
        gate_sw = PreCommitGate(SimpleNamespace(complete=_complete_sw), gov_sw)
        v_sw, cid_sw = await gate_sw.verify_batch_plan(
            env=env,
            instruction="Cập nhật đơn trên cổng HTTP.",
            state={},
            action_plan={
                "outputs": [{"path": "/app/output/answer.json"}],
                "external_mutations": [{"method": "POST", "url": "http://shop.local:8080/api/orders/1"}],
            },
            is_biz_http=True,
        )
        self.assertEqual(v_sw.verdict, "APPROVE")
        self.assertEqual(cid_sw, "sw-gate-ok")
        self.assertEqual(seen_tiers, ["v-swift"])


if __name__ == "__main__":
    unittest.main()
