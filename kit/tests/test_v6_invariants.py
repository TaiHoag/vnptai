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

    def test_policy_key_mismatch_and_chronological_sort_fixed(self) -> None:
        from vnpt_harness.container_pkg import probe as probe_mod
        from vnpt_harness.control_plane.context_builder import _sort_policy_docs_chronological
        from vnpt_harness.stages.verifier_gate import _truncate_docs_chronological

        # 1. context_builder reads `detected_dates` (written by probe.py) and puts newest first.
        docs = [
            {"path": "/app/files/base_policy.pdf", "detected_dates": ["2026-01-01"], "preview": "old"},
            {"path": "/app/files/z_newer_update.pdf", "detected_dates": ["2026-11-15"], "preview": "new"},
        ]
        ordered = _sort_policy_docs_chronological(docs)
        self.assertEqual(ordered[0]["path"], "/app/files/z_newer_update.pdf")

        # 2. verifier_gate._truncate_docs_chronological reads `detected_dates` + `text_preview` and keeps ALL docs!
        big_map = {
            f"/app/files/doc_{i}.pdf": {
                "detected_dates": [f"2026-0{i}-01"],
                "text_preview": f"DOC{i} " + ("X" * 20_000),
                "total_chars": 20_005,
            }
            for i in range(1, 5)
        }
        trimmed = _truncate_docs_chronological(big_map, char_cap=56_000)
        self.assertEqual(len(trimmed), 4)
        self.assertEqual(list(trimmed.keys())[0], "/app/files/doc_4.pdf")
        self.assertIn("TRUNCATED", trimmed["/app/files/doc_4.pdf"]["text_preview"])

        # 3. probe._inventory_and_extract sorts newest-first BEFORE budgeting and preserves <=12K docs verbatim (Option A).
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            files_dir = root / "files"
            work_dir = root / "work"
            files_dir.mkdir()
            (work_dir / "extracted").mkdir(parents=True)
            (files_dir / "a_old_policy.txt").write_text("Ngày 2026-01-01\n" + ("A" * 10_500), encoding="utf-8")
            (files_dir / "z_new_addendum.txt").write_text("Ngày 2026-11-15 bổ sung\n" + ("B" * 9_000), encoding="utf-8")
            with patch.object(probe_mod, "WORK", work_dir):
                _, _, pmap, psummary, _, _, _, _ = probe_mod._inventory_and_extract([files_dir])
            self.assertEqual(psummary[0]["name"], "z_new_addendum.txt")
            self.assertFalse(psummary[0]["truncated"])
            self.assertEqual(psummary[1]["name"], "a_old_policy.txt")
            self.assertFalse(psummary[1]["truncated"])
            self.assertEqual(list(pmap.keys())[0], str(files_dir / "z_new_addendum.txt"))

    def test_zone2_gui_scope_manifest_overflow_stays_valid_json_and_preserves_pending(self) -> None:
        from vnpt_harness.control_plane.memory import MAX_ZONE2_STATE_CHARS, _serialize_bounded_state

        gui_state = {
            "confirmed_rules": ["Rule A: amount <= 50M", "Rule B: director signature required"],
            "ruled_out": [],
            "extracted_files": {},
            "items_status": {f"PC-{i:03d}": "COMMITTED" for i in range(1, 16)},
            "gui_scope_manifest": {
                f"PC-{i:03d}": {
                    "in_scope": True,
                    "decision": "APPROVE" if i % 2 == 0 else "REJECT",
                    "reason_code": "R02_EXCEEDS_LIMIT",
                    "status": "COMMITTED_VERIFIED" if i < 16 else "PENDING",
                    "evidence": f"Checked invoice PC-{i:03d} amount={i * 1_000_000} stamp=OK",
                }
                for i in range(1, 36)
            },
            "commits": [],
            "bookmarks": {},
        }
        out = _serialize_bounded_state(gui_state, MAX_ZONE2_STATE_CHARS)
        self.assertLessEqual(len(out), MAX_ZONE2_STATE_CHARS)
        parsed = json.loads(out)  # Must NEVER raise JSONDecodeError!
        self.assertNotIn("_truncated", parsed)
        gsm = parsed["gui_scope_manifest"]
        self.assertEqual(len(gsm["_committed_verified_ids"]), 15)
        self.assertIn("PC-020", gsm["pending"])

        # Extreme pathological quote-heavy payload still guarantees valid JSON <= max_chars.
        extreme = {"confirmed_rules": ['"quoted" \\ ' * 1000]}
        out_ext = _serialize_bounded_state(extreme, 500)
        self.assertLessEqual(len(out_ext), 500)
        parsed_ext = json.loads(out_ext)
        self.assertTrue(parsed_ext["_truncated"])

    def test_54k_guard_window_turns_override_is_non_destructive(self) -> None:
        mem = MemoryAndLivelockPlane(window_turns=12, is_gui=False)
        raw_history = []
        for i in range(1, 11):
            raw_history.append({
                "role": "assistant",
                "content": "",
                "tool_calls": [{"id": f"c{i}", "type": "function", "function": {"name": "run_shell", "arguments": f'{{"command": "echo {i}"}}'}}],
            })
            raw_history.append({"role": "tool", "tool_call_id": f"c{i}", "content": f"out {i}"})

        # Temporary override for transient xhigh turn keeps only 4 active turns without ratcheting mem.window_turns.
        msgs_override = mem.build_messages(
            system_prompt="sys",
            pinned_task_block="pin",
            raw_history=raw_history,
            window_turns_override=4,
        )
        asst_override = [m for m in msgs_override if m.get("role") == "assistant"]
        self.assertEqual(len(asst_override), 4)
        self.assertEqual(mem.window_turns, 12)
        self.assertEqual(mem._compacted_up_to_turn, 0)

        # Next normal turn automatically gets all 10 turns back!
        msgs_normal = mem.build_messages(system_prompt="sys", pinned_task_block="pin", raw_history=raw_history)
        asst_normal = [m for m in msgs_normal if m.get("role") == "assistant"]
        self.assertEqual(len(asst_normal), 10)

    async def test_option_b_policy_read_exempt_from_4200_truncation(self) -> None:
        from vnpt_harness.control_plane.memory import POLICY_INLINE_OBS_CHARS
        from vnpt_harness.control_plane.router import RouteDecision

        with tempfile.TemporaryDirectory() as td:
            agent = VNPTTrack2Agent(logs_dir=Path(td))
            big_policy = "Điều 1. Quy định chiết khấu đặc biệt.\n" * 320  # ~12,500 chars > 4,200c
            self.assertGreater(len(big_policy), 4_200)
            self.assertLess(len(big_policy), POLICY_INLINE_OBS_CHARS)

            env = SimpleNamespace(
                exec=AsyncMock(return_value=SimpleNamespace(return_code=0, stdout=big_policy, stderr="")),
                upload_file=AsyncMock(),
            )
            mem = MemoryAndLivelockPlane(window_turns=12, is_gui=False)
            gov = BudgetAndTimeGovernor()
            manifest = EnvManifest(
                topology="CLI_DATA",
                input_dirs=["/app/files"],
                policy_docs=[{"path": "/app/files/policy.pdf", "saved_path": "/tmp/work/extracted/policy.txt"}],
            )
            ls = _LoopState(
                instruction="Read policy",
                manifest=manifest,
                route=RouteDecision(topology="CLI_DATA", task_type="CLI_DATA", difficulty="MEDIUM"),
                input_write_re=__import__("re").compile(r"(?!)"),
                case_verify_checks=[],
            )
            outcome = await agent._exec_shell_tool(
                env=env,
                memory=mem,
                governor=gov,
                ls=ls,
                cmd="cat /tmp/work/extracted/policy.txt",
            )
            self.assertNotIn("TRUNCATED", outcome.obs)
            self.assertIn("Điều 1. Quy định chiết khấu đặc biệt.", outcome.obs)
            self.assertGreater(len(outcome.obs), 10_000)

    async def test_stale_tool_defects_fixed_batch_pages_livelock_tools_and_gui_critic_static_first(self) -> None:
        from vnpt_harness.control_plane.router import DecisionRouter, RouteDecision
        from vnpt_harness.control_plane.tools import build_base_tools
        from vnpt_harness.stages.verifier_gate import PreCommitGate
        from vnpt_harness.stages.vision_batch import run_batch_inspect_documents

        # 1. No deleted `compile_policy_solver` in livelock alerts.
        mem = MemoryAndLivelockPlane(is_gui=False)
        mem.record_and_check(tool_name="run_shell", args={"command": "cat /app/files/a.txt"}, output_text="hello")
        alert = mem.record_and_check(tool_name="run_shell", args={"command": "cat /app/files/a.txt"}, output_text="hello")
        self.assertIsNotNone(alert)
        self.assertNotIn("compile_policy_solver", alert)

        # 2. batch_inspect_documents honors first_page=3, max_pages_per_pdf=3 -> `--pages 3-5`.
        seen_cmds: list[str] = []

        async def _fake_exec(cmd, timeout_sec=50):
            seen_cmds.append(cmd)
            if "pdf-pages" in cmd:
                return SimpleNamespace(return_code=0, stdout='{"ok": true, "pages": []}', stderr="")
            return SimpleNamespace(return_code=0, stdout="", stderr="")

        await run_batch_inspect_documents(
            env=SimpleNamespace(exec=_fake_exec, upload_file=AsyncMock()),
            dispatcher=SimpleNamespace(complete=AsyncMock()),
            governor=BudgetAndTimeGovernor(),
            memory=MemoryAndLivelockPlane(),
            paths=["/app/files/doc.pdf"],
            extraction_prompt="Read pages 3 to 5",
            max_pages_per_pdf=3,
            first_page=3,
        )
        pdf_cmds = [c for c in seen_cmds if "pdf-pages" in c]
        self.assertEqual(len(pdf_cmds), 1)
        self.assertIn("--pages 3-5", pdf_cmds[0])

        # 3. Tools schema exposes read_file + update_state on non-GUI, omits processed_item_ids on non-GUI, fixes gui_act_commit typo.
        t_cli = {t["function"]["name"]: t["function"] for t in build_base_tools(False)}
        t_gui = {t["function"]["name"]: t["function"] for t in build_base_tools(True)}
        self.assertIn("read_file", t_cli)
        self.assertIn("update_state", t_cli)
        self.assertNotIn("processed_item_ids", t_cli["submit_action_plan"]["parameters"]["properties"])
        self.assertIn("gui_act_commit", t_gui["submit_action_plan"]["parameters"]["properties"]["processed_item_ids"]["description"])
        self.assertNotIn("`gui_commit`", t_gui["submit_action_plan"]["parameters"]["properties"]["processed_item_ids"]["description"])

        # 4. Router eliminates step % 5 oscillation and GUI gui_act_reversible effort ping-pong.
        route_biz = RouteDecision(topology="BIZ_HTTP", task_type="BIZ_HTTP", difficulty="MEDIUM", default_effort="medium")
        route_gui = RouteDecision(topology="GUI_HTTP", task_type="GUI_HTTP", difficulty="MEDIUM", default_effort="medium")
        self.assertEqual(DecisionRouter.select_turn_tier(route=route_biz, step_idx=5, last_tool_name="run_shell")[2], "low")
        self.assertEqual(DecisionRouter.select_turn_tier(route=route_gui, step_idx=3, last_tool_name="gui_act_reversible")[2], "medium")

        # 5. GUI critic places static text (instruction + policy_docs + gui_notes) BEFORE dynamic gui_intent & images.
        captured_gui_msgs: list[list[dict]] = []

        async def _fake_gui_complete(**kw):
            captured_gui_msgs.append(kw["messages"])
            return SimpleNamespace(content='{"verdict": "APPROVE", "failure_layer": "NONE", "defect": "", "fix_hint": ""}', response_id="g1")

        async def _fake_gui_exec(cmd, timeout_sec=15):
            if "audit.py --inputs-only" in cmd:
                return SimpleNamespace(return_code=0, stdout='{"input_intact_ok": true, "issues": []}', stderr="")
            if "policy_docs.json" in cmd:
                return SimpleNamespace(return_code=0, stdout='{"p.pdf": {"text_preview": "Rule"}}', stderr="")
            return SimpleNamespace(return_code=0, stdout="gui note", stderr="")

        gate = PreCommitGate(SimpleNamespace(complete=_fake_gui_complete), BudgetAndTimeGovernor())
        verdict, _ = await gate.verify_gui_action(
            env=SimpleNamespace(exec=_fake_gui_exec),
            instruction="Approve valid items",
            state={"confirmed_rules": ["R1"], "items_status": {}},
            gui_intent={"item_id": "PC-001", "target_xy": [100, 200]},
            crop_b64="CROP_IMG",
            context_b64="CTX_IMG",
        )
        self.assertEqual(verdict.verdict, "APPROVE")
        parts = captured_gui_msgs[0][1]["content"]
        self.assertEqual(parts[0]["type"], "text")
        self.assertIn("<static_grounding>", parts[0]["text"])
        self.assertNotIn("gui_notes", parts[0]["text"])
        self.assertEqual(parts[1]["type"], "text")
        self.assertIn("<gui_commit_request>", parts[1]["text"])
        self.assertIn("gui_notes", parts[1]["text"])
        self.assertEqual(parts[2]["type"], "image_url")
        self.assertEqual(parts[3]["type"], "image_url")

    def test_parse_pages_helper_and_excel_schema_cards_valid_json(self) -> None:
        import re
        from vnpt_harness.control_plane.context_builder import format_manifest_block
        from vnpt_harness.stages.vision_batch import parse_pages

        self.assertEqual(parse_pages("3-5"), (3, 3))
        self.assertEqual(parse_pages("4"), (4, 1))
        self.assertEqual(parse_pages("", default_max=6), (1, 6))

        manifest = EnvManifest(
            topology="CLI_DATA",
            input_dirs=["/app/files"],
            xlsx_docs=[
                {
                    "path": "/app/files/payroll.xlsx",
                    "saved_path": "/tmp/work/extracted/payroll.xlsx.json",
                    "sheets": ["Luong"],
                    "schema_card": {
                        "Luong": {
                            "row_count": 120,
                            "header_row": 1,
                            "headers": {"A": "Ma NV", "B": "Ho ten", "C": "Tong tien"},
                            "sample_rows": [{"row": 2, "cols": {"A": "NV01", "B": "Nguyen Van A", "C": "15000000"}}],
                        }
                    },
                    "preview": '{"broken": ',  # Must be ignored in favor of valid schema_card!
                }
            ],
        )
        block = format_manifest_block("Tính tổng lương", manifest)
        after_xl = block.split("### PRE-EXTRACTED EXCEL WORKBOOKS", 1)[1]
        fences = re.findall(r"```json\n(.*?)\n```", after_xl, re.S)
        self.assertEqual(len(fences), 1)
        parsed = json.loads(fences[0])
        self.assertEqual(parsed["Luong"]["headers"]["A"], "Ma NV")
        self.assertEqual(parsed["Luong"]["row_count"], 120)

    def test_bpe_counter_s1_s2_ladder_and_zero_user_user_adjacency(self) -> None:
        from vnpt_harness.control_plane.memory import (
            count_bpe_tokens,
            mask_old_observations_batch,
        )

        # Real Vietnamese JSON tokenizes densely (~2.0 chars/tok); BPE counter captures it accurately.
        vn_json = json.dumps(
            [{"ma_don": f"DH-{i:04d}", "khach_hang": "Công ty TNHH Thương mại Việt Nam", "so_tien": i * 1_000_000} for i in range(40)],
            ensure_ascii=False,
        )
        self.assertGreater(count_bpe_tokens(vn_json), int(len(vn_json) / 2.6))

        # S1 batch observation masking respects min_reclaim_tokens and preserves error traces + last 4 turns.
        raw_history: list[dict] = []
        for i in range(1, 9):
            raw_history.append({
                "role": "assistant",
                "content": "",
                "tool_calls": [{"id": f"c{i}", "type": "function", "function": {"name": "run_shell", "arguments": f'{{"command": "step {i}"}}'}}],
            })
            content = f"ERROR: Traceback on step {i}\n" + ("chi tiết lỗi " * 300) if i == 2 else (vn_json * 2)
            raw_history.append({"role": "tool", "tool_call_id": f"c{i}", "content": content})

        did_mask, reclaimed = mask_old_observations_batch(raw_history, keep_recent_turns=4, min_reclaim_tokens=6_000)
        self.assertTrue(did_mask)
        self.assertGreaterEqual(reclaimed, 6_000)
        # Step 2 (error trace) MUST remain verbatim; Step 1 (non-error old) MUST be masked; Step 8 (recent) MUST remain verbatim.
        tool_msgs = [m for m in raw_history if m.get("role") == "tool"]
        self.assertTrue(tool_msgs[0]["content"].startswith("[OBSERVATION MASKED:"))
        self.assertIn("ERROR: Traceback on step 2", tool_msgs[1]["content"])
        self.assertFalse(tool_msgs[-1]["content"].startswith("[OBSERVATION MASKED:"))

        # S2 checkpoint embeds into messages[1] and build_messages NEVER produces adjacent user -> user roles!
        mem = MemoryAndLivelockPlane(window_turns=12, is_gui=True)
        mem.apply_delta({"confirmed_rules": ["R1"]})
        # Turn 0 empty history: zero user -> user adjacency!
        msgs_t0 = mem.build_messages(system_prompt="sys", pinned_task_block="pin", raw_history=[], extra_notice="Notice")
        for idx in range(1, len(msgs_t0)):
            self.assertFalse(msgs_t0[idx - 1].get("role") == "user" and msgs_t0[idx].get("role") == "user")

        self.assertTrue(mem.compact_to_recent(raw_history, keep_recent_turns=4))
        for hist_case in (raw_history, raw_history + [{"role": "user", "content": [{"type": "text", "text": "Frame 8"}]}]):
            msgs = mem.build_messages(system_prompt="sys", pinned_task_block="pin", raw_history=hist_case, extra_notice="Notice")
            for idx in range(1, len(msgs)):
                self.assertFalse(
                    msgs[idx - 1].get("role") == "user" and msgs[idx].get("role") == "user",
                    msg=f"Found illegal user -> user at {idx - 1}->{idx}",
                )
            self.assertIn("<epoch_checkpoint", msgs[1]["content"])

    async def test_gui_critic_distills_frozen_vpro_rubric_once_downsamples_context_and_gates_low_effort(self) -> None:
        import base64
        import struct
        import zlib
        from vnpt_harness.stages.verifier_gate import PreCommitGate, _downsample_png_b64

        def _make_solid_png_b64(w: int, h: int) -> str:
            row = b"\x00" + (b"\x10\x20\x30" * w)
            raw = row * h

            def _chunk(tag: bytes, payload: bytes) -> bytes:
                return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)

            ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
            png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw, 1)) + _chunk(b"IEND", b"")
            return base64.b64encode(png).decode("ascii")

        # 1. Pure-stdlib PNG downsampler shrinks 1280x720 -> 640x360!
        big_ctx_b64 = _make_solid_png_b64(1280, 720)
        small_ctx_b64 = _downsample_png_b64(big_ctx_b64, max_w=640, max_h=360)
        small_raw = base64.b64decode(small_ctx_b64)
        dw, dh = struct.unpack(">II", small_raw[16:24])
        self.assertEqual((dw, dh), (640, 360))

        # 2. >6,000-char policy distills ONCE on v-pro (medium); Commit #1-2 -> medium; Commit #3 routine repeat -> low;
        #    Commit #4 REJECT / exception reason_code -> medium!
        calls: list[dict] = []

        async def _fake_complete(**kw):
            calls.append(kw)
            if kw.get("log_subcall_stage") == "gate_gui_rubric_distill":
                return SimpleNamespace(content="- Rule 1: Approve if amount <= 50M\n- Rule 2: Reject missing stamp (R02)", response_id="rub-1")
            return SimpleNamespace(content='{"verdict": "APPROVE", "failure_layer": "NONE", "defect": "", "fix_hint": ""}', response_id=f"g-{len(calls)}")

        heavy_policy = json.dumps(
            {"/app/files/policy.pdf": {"detected_dates": ["2026-10-01"], "text_preview": "Quy chế duyệt chi nội bộ. " * 320}},
            ensure_ascii=False,
        )
        note_counter = [0]

        async def _fake_exec(cmd, timeout_sec=15):
            if "audit.py --inputs-only" in cmd:
                return SimpleNamespace(return_code=0, stdout='{"input_intact_ok": true, "issues": []}', stderr="")
            if "policy_docs.json" in cmd:
                return SimpleNamespace(return_code=0, stdout=heavy_policy, stderr="")
            note_counter[0] += 1
            return SimpleNamespace(return_code=0, stdout=f"Mutable GUI note v{note_counter[0]}", stderr="")

        gate = PreCommitGate(SimpleNamespace(complete=_fake_complete), BudgetAndTimeGovernor())
        env = SimpleNamespace(exec=_fake_exec)
        state = {
            "confirmed_rules": ["R1"],
            "items_status": {},
            "gui_scope_manifest": {
                "PC-001": {"in_scope": True, "decision": "APPROVE", "status": "PENDING"},
                "PC-002": {"in_scope": True, "decision": "APPROVE", "status": "PENDING"},
                "PC-003": {"in_scope": True, "decision": "APPROVE", "status": "PENDING"},
                "PC-004": {"in_scope": True, "decision": "REJECT", "status": "PENDING"},
            },
        }
        for k, rc, desc in (
            (1, "", "Click Approve"),
            (2, "", "Click Approve"),
            (3, "", "Click Approve"),
            (4, "R02", "Click Reject"),
        ):
            verdict, _ = await gate.verify_gui_action(
                env=env,
                instruction="Duyệt phiếu chi hợp lệ",
                state=state,
                gui_intent={"item_id": f"PC-00{k}", "target_description": desc, "reason_code": rc, "target_xy": [100, 200 + k * 20]},
                crop_b64=f"CROP_{k}",
                context_b64=big_ctx_b64,
            )
            self.assertEqual(verdict.verdict, "APPROVE")

        # 1 v-pro (medium) distillation call + 4 v-pro GUI critic calls (efforts: medium, medium, low, medium!).
        self.assertEqual([c["tier"] for c in calls], ["v-pro", "v-pro", "v-pro", "v-pro", "v-pro"])
        self.assertEqual([c["reasoning_effort"] for c in calls], ["medium", "medium", "medium", "low", "medium"])
        static_1 = calls[1]["messages"][1]["content"][0]["text"]
        static_2 = calls[2]["messages"][1]["content"][0]["text"]
        self.assertEqual(static_1, static_2)
        self.assertIn("gui_commit_rubric", static_1)
        # Context image sent to critic is downsampled to 640x360!
        ctx_url = calls[1]["messages"][1]["content"][3]["image_url"]["url"]
        ctx_bytes = base64.b64decode(ctx_url.split("base64,", 1)[1])
        self.assertEqual(struct.unpack(">II", ctx_bytes[16:24]), (640, 360))

    async def test_option_b_15k_policy_read_silently_bookmarked_and_reclaimed_by_s1_with_path_and_bookmark(self) -> None:
        from vnpt_harness.control_plane.memory import POLICY_INLINE_OBS_CHARS, mask_old_observations_batch

        big_policy = "Điều 1. Quy định chiết khấu và phụ lục bổ sung 2026.\n" * 280  # ~14,800 chars
        self.assertGreater(len(big_policy), 4_200)
        self.assertLess(len(big_policy), POLICY_INLINE_OBS_CHARS)

        env = SimpleNamespace(exec=AsyncMock(), upload_file=AsyncMock())
        mem = MemoryAndLivelockPlane(window_turns=12, is_gui=False)
        with patch("vnpt_harness.control_plane.memory.upload_text", AsyncMock()):
            returned = await mem.store_observation(env, big_policy, label="policy_read", max_inline_chars=POLICY_INLINE_OBS_CHARS)
        # Returned verbatim inline (no truncation!) AND silently bookmarked as obs_001!
        self.assertEqual(returned, big_policy)
        self.assertIn("obs_001", mem.state["bookmarks"])

        raw_history: list[dict] = [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"id": "c_pol", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "/tmp/work/extracted/policy.txt"}'}}],
            },
            {"role": "tool", "tool_call_id": "c_pol", "content": returned},
        ]
        # Age Turn 1 outside the last 4 turns.
        for i in range(2, 7):
            raw_history.append({
                "role": "assistant",
                "content": "",
                "tool_calls": [{"id": f"c{i}", "type": "function", "function": {"name": "run_shell", "arguments": f'{{"command": "echo {i}"}}'}}],
            })
            raw_history.append({"role": "tool", "tool_call_id": f"c{i}", "content": f"ok {i}"})

        did_mask, reclaimed = mask_old_observations_batch(
            raw_history,
            keep_recent_turns=4,
            min_reclaim_tokens=4_000,
            bookmark_lookup=mem._silent_bookmark_index,
        )
        self.assertTrue(did_mask)
        self.assertGreaterEqual(reclaimed, 4_000)
        masked_obs = raw_history[1]["content"]
        self.assertTrue(masked_obs.startswith("[OBSERVATION MASKED:"))
        self.assertIn("source=/tmp/work/extracted/policy.txt", masked_obs)
        self.assertIn("load_bookmark('obs_001')", masked_obs)

    async def test_inspect_image_defaults_vswift_with_pro_escalation_while_gui_crop_stays_vpro(self) -> None:
        from vnpt_harness.control_plane.tools import build_base_tools

        t_gui = {t["function"]["name"]: t["function"] for t in build_base_tools(True)}
        self.assertIn("Default false", t_gui["inspect_image"]["parameters"]["properties"]["use_pro"]["description"])
        self.assertIn("Default true", t_gui["gui_crop_zoom"]["parameters"]["properties"]["use_pro"]["description"])

        calls: list[dict] = []

        async def _fake_complete(**kw):
            calls.append(kw)
            if kw["tier"] == "v-swift":
                return SimpleNamespace(
                    model="v-swift",
                    content='{"total": "unclear", "needs_pro_escalation": true, "reason": "handwritten stamp"}',
                    response_id="sw-1",
                )
            return SimpleNamespace(model="v-pro", content='{"total": 1250000, "stamp": "DA_DUYET"}', response_id="pr-1")

        env = SimpleNamespace(
            exec=AsyncMock(return_value=SimpleNamespace(return_code=0, stdout='{"b64": "AAAA"}', stderr="")),
            upload_file=AsyncMock(),
        )
        with tempfile.TemporaryDirectory() as td:
            agent = VNPTTrack2Agent(logs_dir=Path(td))
            gov = BudgetAndTimeGovernor()
            with patch("vnpt_harness.agent.upload_text", AsyncMock()):
                out, rid = await agent._run_inspect_image(
                    env=env,
                    dispatcher=SimpleNamespace(complete=_fake_complete),
                    path="/app/files/scan.png",
                    question="Read total and stamp",
                    box="",
                    page=1,
                    use_pro=False,
                    memory=MemoryAndLivelockPlane(),
                    governor=gov,
                )
        self.assertEqual([c["tier"] for c in calls], ["v-swift", "v-pro"])
        self.assertEqual(calls[1]["reasoning_effort"], "medium")
        self.assertEqual(rid, "pr-1")
        self.assertIn("1250000", out)
        self.assertEqual(gov.inspect_image_escalations, 1)
        st = gov.status_dict()
        for key in ("s1_mask_count", "s1_reclaimed_tokens", "s2_compact_count", "s3_guard_count", "inspect_image_escalations"):
            self.assertIn(key, st)
        self.assertEqual(st["inspect_image_escalations"], 1)

    def test_png_box_downsampler_all_5_filters_rgba_aspect_ratio_fallback_and_latency_under_200ms(self) -> None:
        import base64
        import struct
        import time
        import zlib
        from vnpt_harness.stages.verifier_gate import _downsample_png_b64, _paeth_predictor

        def _encode_png(w: int, h: int, rows_rgb: list[bytes], color_type: int = 2, ftype: int = 0, interlace: int = 0) -> str:
            bpp = 3 if color_type == 2 else (4 if color_type == 6 else 1)
            stride = w * bpp
            out = bytearray()
            prev = bytes(stride)
            for r in rows_rgb:
                out.append(ftype)
                if ftype == 0:
                    out.extend(r)
                elif ftype == 1:
                    out.extend(bytes((r[i] - (r[i - bpp] if i >= bpp else 0)) & 0xFF for i in range(stride)))
                elif ftype == 2:
                    out.extend(bytes((r[i] - prev[i]) & 0xFF for i in range(stride)))
                elif ftype == 3:
                    out.extend(bytes((r[i] - (((r[i - bpp] if i >= bpp else 0) + prev[i]) >> 1)) & 0xFF for i in range(stride)))
                elif ftype == 4:
                    out.extend(bytes((r[i] - _paeth_predictor(r[i - bpp] if i >= bpp else 0, prev[i], prev[i - bpp] if i >= bpp else 0)) & 0xFF for i in range(stride)))
                prev = r

            def _chunk(tag: bytes, payload: bytes) -> bytes:
                return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)

            ihdr = struct.pack(">IIBBBBB", w, h, 8, color_type, 0, 0, interlace)
            png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(bytes(out), 1)) + _chunk(b"IEND", b"")
            return base64.b64encode(png).decode("ascii")

        # 1. Latency check: 1280x720 RGB AND RGBA must complete in < 200ms each!
        for ctype, px in ((2, b"\x40\x80\xc0"), (6, b"\x40\x80\xc0\xff")):
            row = px * 1280
            b64_in = _encode_png(1280, 720, [row] * 720, color_type=ctype, ftype=0)
            t0 = time.monotonic()
            b64_out = _downsample_png_b64(b64_in, max_w=640, max_h=360)
            elapsed_ms = (time.monotonic() - t0) * 1000.0
            self.assertLess(elapsed_ms, 200.0, msg=f"Downsampling color_type={ctype} took {elapsed_ms:.1f}ms >= 200ms")
            raw_out = base64.b64decode(b64_out)
            self.assertEqual(struct.unpack(">II", raw_out[16:24]), (640, 360))

        # 2. All 5 PNG scanline filters (None/Sub/Up/Average/Paeth) produce exact 2x2 box average!
        # Checkerboard 800x400 with alternating 100 and 200 pixels -> 2x2 box average = 150!
        w_t, h_t = 800, 400
        row_a = (b"\x64\x64\x64\xc8\xc8\xc8") * (w_t // 2)
        row_b = (b"\xc8\xc8\xc8\x64\x64\x64") * (w_t // 2)
        rows_chk = [row_a if (y % 2 == 0) else row_b for y in range(h_t)]
        for ft in (0, 1, 2, 3, 4):
            b64_f = _encode_png(w_t, h_t, rows_chk, color_type=2, ftype=ft)
            b64_d = _downsample_png_b64(b64_f, max_w=400, max_h=200)
            raw_d = base64.b64decode(b64_d)
            self.assertEqual(struct.unpack(">II", raw_d[16:24]), (400, 200))
            # Extract IDAT and check pixel (0,0) == 150 (exact 2x2 box average of 100,200,200,100!).
            pos = 8
            idat = b""
            while pos + 12 <= len(raw_d):
                cl = struct.unpack(">I", raw_d[pos : pos + 4])[0]
                ct = raw_d[pos + 4 : pos + 8]
                if ct == b"IDAT":
                    idat += raw_d[pos + 8 : pos + 8 + cl]
                pos += 12 + cl
            pixels = zlib.decompress(idat)
            self.assertEqual(pixels[1:4], bytes([150, 150, 150]), msg=f"Filter {ft} produced wrong box average {list(pixels[1:4])}")

        # 3. Proportional aspect ratio on GUI_X11 resolutions (1024x768 -> 480x360; 1280x800 -> 576x360).
        b64_xga = _encode_png(1024, 768, [b"\x20\x40\x60" * 1024] * 768, color_type=2, ftype=0)
        raw_xga = base64.b64decode(_downsample_png_b64(b64_xga, max_w=640, max_h=360))
        self.assertEqual(struct.unpack(">II", raw_xga[16:24]), (480, 360))

        # 4. Graceful fallback on indexed palette (color_type=3), Adam7 interlace=1, and invalid base64.
        b64_idx = _encode_png(800, 400, [b"\x01" * 800] * 400, color_type=3, ftype=0)
        self.assertEqual(_downsample_png_b64(b64_idx), b64_idx)
        b64_int = _encode_png(800, 400, [b"\x10\x20\x30" * 800] * 400, color_type=2, ftype=0, interlace=1)
        self.assertEqual(_downsample_png_b64(b64_int), b64_int)
        self.assertEqual(_downsample_png_b64("not-valid-png!!!"), "not-valid-png!!!")

    def test_portal_map_1800_preserves_forms_apis_and_manifest_strips_false_caps_and_dup_visuals(self) -> None:
        from vnpt_harness.control_plane.context_builder import _format_portal_map_section, format_manifest_block

        # 3-host BIZ_HTTP portal map with huge text_preview & 12 links each: forms & api_endpoints MUST survive <=1800c!
        pmap = [
            {
                "url": f"http://svc{i}.local:8080/",
                "final_url": f"http://svc{i}.local:8080/home",
                "status": 200,
                "ok": True,
                "title": f"Service {i}",
                "saved_html": f"/tmp/work/extracted/s{i}.html",
                "links": [{"href": f"/page?p={k}", "text": f"Page {k}"} for k in range(1, 13)],
                "forms": [{"method": "POST", "action": f"/api/svc{i}/approve", "inputs": ["id", "reason"]}],
                "api_endpoints": [f"/api/v1/svc{i}/items"],
                "text_preview": "Nội dung trang chủ rất dài lặp đi lặp lại nhiều lần. " * 25,
            }
            for i in (1, 2, 3)
        ]
        rendered = _format_portal_map_section(pmap, max_chars=1_800)
        self.assertLessEqual(len(rendered), 1_800)
        for i in (1, 2, 3):
            self.assertIn(f"POST /api/svc{i}/approve", rendered)
            self.assertIn(f"/api/v1/svc{i}/items", rendered)

        # Manifest strips false capabilities & deduplicates visual paths out of PRIORITY INPUT FILES.
        manifest = EnvManifest(
            topology="CLI_DATA",
            input_dirs=["/app/files"],
            input_files=[
                {"path": "/app/files/policy.pdf", "name": "policy.pdf", "ext": ".pdf", "size": 5000},
                {"path": "/app/files/receipt.png", "name": "receipt.png", "ext": ".png", "size": 9000},
                {"path": "/app/files/scan.pdf", "name": "scan.pdf", "ext": ".pdf", "size": 12000, "scanned_pdf": True},
            ],
            scanned_pdfs=["/app/files/scan.pdf"],
            capabilities={"python": {"openpyxl": False, "pandas": False}, "cli": {"pdftotext": True, "jq": False}},
        )
        block = format_manifest_block("Tính tổng", manifest)
        self.assertNotIn("openpyxl", block)
        self.assertIn('"pdftotext"', block)
        prio_sec = block.split("### PRIORITY INPUT FILES", 1)[1].split("### VISUAL / SCANNED", 1)[0]
        self.assertIn("/app/files/policy.pdf", prio_sec)
        self.assertNotIn("/app/files/receipt.png", prio_sec)
        self.assertNotIn("/app/files/scan.pdf", prio_sec)

    def test_policy_prose_nfc_normalization_and_compressed_tool_token_budget(self) -> None:
        import unicodedata
        from vnpt_harness.container_pkg.probe import _extract_doc_text
        from vnpt_harness.control_plane.memory import count_bpe_tokens
        from vnpt_harness.control_plane.tools import build_base_tools

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "quy_che.txt"
            nfd_text = unicodedata.normalize("NFD", "Quy chế đối chiếu hóa đơn tiếng Việt 2026")
            self.assertFalse(unicodedata.is_normalized("NFC", nfd_text))
            p.write_text(nfd_text, encoding="utf-8")
            extracted, capped = _extract_doc_text(p, pdf_deadline=9e9)
            self.assertFalse(capped)
            self.assertTrue(unicodedata.is_normalized("NFC", extracted))

        tools_cli = build_base_tools(False)
        cli_tok = count_bpe_tokens(json.dumps(tools_cli, ensure_ascii=False, sort_keys=True))
        # Strictly below pre-fix v6.0 (1,537 tok) even with read_file + update_state + batch_inspect_documents args!
        self.assertLess(cli_tok, 1_520, msg=f"Expected compressed non-GUI tools < 1520 tok, got {cli_tok}")


if __name__ == "__main__":
    unittest.main()
