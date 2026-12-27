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
            out, rid, used_pro = await agent._run_inspect_image(
                env=env,
                dispatcher=SimpleNamespace(complete=_fake_complete),
                path="/app/files/doc.png",
                question="Read total",
                box="",
                page=1,
                use_pro=True,
                escalation_reason="blurry invoice total",
                memory=mem,
            )
        self.assertEqual(calls, ["v-pro", "v-swift"])
        self.assertEqual(rid, "vis-fb")
        self.assertFalse(used_pro)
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

        # 4. v6.6 router: steady v-pro:medium on BIZ_HTTP (no step % 5 oscillation); v-swift on GUI reversible nav.
        route_biz = RouteDecision(topology="BIZ_HTTP", task_type="BIZ_HTTP", difficulty="MEDIUM", default_effort="medium")
        route_gui = RouteDecision(topology="GUI_HTTP", task_type="GUI_HTTP", difficulty="MEDIUM", default_effort="medium")
        self.assertEqual(DecisionRouter.select_turn_tier(route=route_biz, step_idx=5, last_tool_name="run_shell"), ("v-pro", False, "medium"))
        self.assertEqual(DecisionRouter.select_turn_tier(route=route_gui, step_idx=3, last_tool_name="gui_act_reversible"), ("v-swift", False, None))
        self.assertEqual(DecisionRouter.select_turn_tier(route=route_gui, step_idx=3, last_tool_name="gui_observe"), ("v-pro", False, "medium"))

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

        # 1 v-pro (medium) frozen rubric distillation + 4 v-swift fast-path GUI critic calls for pre-planned items.
        self.assertEqual([c["tier"] for c in calls], ["v-pro", "v-swift", "v-swift", "v-swift", "v-swift"])
        self.assertEqual(calls[0]["reasoning_effort"], "medium")
        self.assertEqual(calls[0]["log_subcall_stage"], "gate_gui_rubric_distill")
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
                out, rid, used_pro = await agent._run_inspect_image(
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
        self.assertTrue(used_pro)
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
        import httpx
        import openai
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

        # 1. File-only plan with 20s remaining (<25s) -> symbolic-finalize-fastpath (0 LLM calls).
        disp_fast = SimpleNamespace(complete=AsyncMock())
        now_fast = [0.0]
        gov_fast = BudgetAndTimeGovernor(timeout_sec=600.0, clock=lambda: now_fast[0])
        now_fast[0] = 580.0  # 20s remaining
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

        # 2. Both file-only and mutating plans at 35s remaining (25s <= rem < 40s) -> v-swift critic (max_tokens=2048).
        seen_calls: list[tuple[str, str | None, int]] = []

        async def _complete_ok(**kw):
            seen_calls.append((kw["tier"], kw.get("reasoning_effort"), kw.get("max_tokens", 0)))
            return DispatchResult(
                content='{"verdict": "APPROVE", "failure_layer": "NONE", "defect": "", "fix_hint": ""}',
                reasoning_content=None,
                tool_calls=[],
                finish_reason="stop",
                response_id=f"{kw['tier']}-gate-ok",
                model=kw["tier"],
                tier=kw["tier"],
                prompt_tokens=10,
                completion_tokens=10,
                cached_tokens=0,
            )

        for is_biz, ext_muts in ((False, []), (True, [{"method": "POST", "url": "http://shop.local:8080/api/orders/1"}])):
            now_sw = [0.0]
            gov_sw = BudgetAndTimeGovernor(timeout_sec=600.0, clock=lambda: now_sw[0])
            now_sw[0] = 565.0  # 35s remaining
            gate_sw = PreCommitGate(SimpleNamespace(complete=_complete_ok), gov_sw)
            v_sw, cid_sw = await gate_sw.verify_batch_plan(
                env=env,
                instruction="Cập nhật kết quả.",
                state={},
                action_plan={"outputs": [{"path": "/app/output/answer.json"}], "external_mutations": ext_muts},
                is_biz_http=is_biz,
            )
            self.assertEqual(v_sw.verdict, "APPROVE")
            self.assertEqual(cid_sw, "v-swift-gate-ok")
        self.assertEqual(seen_calls, [("v-swift", None, 2048), ("v-swift", None, 2048)])

        # 3. Plan with 45s remaining (>=40s) -> full v-pro (medium, max_tokens=8192) critic.
        seen_calls.clear()
        now_pr = [0.0]
        gov_pr = BudgetAndTimeGovernor(timeout_sec=600.0, clock=lambda: now_pr[0])
        now_pr[0] = 555.0  # 45s remaining
        gate_pr = PreCommitGate(SimpleNamespace(complete=_complete_ok), gov_pr)
        v_pr, cid_pr = await gate_pr.verify_batch_plan(
            env=env,
            instruction="Ghi kết quả vào `/app/output/answer.json`.",
            state={},
            action_plan={"outputs": [{"path": "/app/output/answer.json"}], "external_mutations": []},
        )
        self.assertEqual(v_pr.verdict, "APPROVE")
        self.assertEqual(cid_pr, "v-pro-gate-ok")
        self.assertEqual(seen_calls, [("v-pro", "medium", 8192)])

        # 4. Transient 429 at 30s remaining (<35s) -> symbolic-late-429-fallback.
        req = httpx.Request("POST", "https://example.invalid/v1/chat/completions")
        resp = httpx.Response(429, request=req, json={"error": {"message": "idg_00000429"}})

        async def _complete_429(**kw):
            raise openai.RateLimitError("idg_00000429", response=resp, body=None)

        now_rl = [0.0]
        gov_rl = BudgetAndTimeGovernor(timeout_sec=600.0, clock=lambda: now_rl[0])
        now_rl[0] = 570.0  # 30s remaining
        gate_rl = PreCommitGate(SimpleNamespace(complete=_complete_429), gov_rl)
        v_rl, cid_rl = await gate_rl.verify_batch_plan(
            env=env,
            instruction="Ghi kết quả vào `/app/output/answer.json`.",
            state={},
            action_plan={"outputs": [{"path": "/app/output/answer.json"}], "external_mutations": []},
        )
        self.assertEqual(v_rl.verdict, "APPROVE")
        self.assertEqual(cid_rl, "symbolic-late-429-fallback")

    def test_v67_budget_fences_390_510_575(self) -> None:
        now = [0.0]
        gov = BudgetAndTimeGovernor(timeout_sec=600.0, clock=lambda: now[0])
        for t, exp in (
            (0.0, "NORMAL"),
            (389.9, "NORMAL"),
            (390.0, "CONVERGE"),
            (509.9, "CONVERGE"),
            (510.0, "FINALIZE"),
            (574.9, "FINALIZE"),
            (575.0, "EMERGENCY_FLUSH"),
        ):
            now[0] = t
            self.assertEqual(gov.phase(), exp, msg=f"elapsed={t}")

        # Verify proportional scaling on non-600s timeout (300s -> 195 / 255 / 287.5).
        now_s = [0.0]
        gov_s = BudgetAndTimeGovernor(timeout_sec=300.0, clock=lambda: now_s[0])
        now_s[0] = 194.9
        self.assertEqual(gov_s.phase(), "NORMAL")
        now_s[0] = 195.0
        self.assertEqual(gov_s.phase(), "CONVERGE")
        now_s[0] = 255.0
        self.assertEqual(gov_s.phase(), "FINALIZE")
        now_s[0] = 287.5
        self.assertEqual(gov_s.phase(), "EMERGENCY_FLUSH")

    async def test_v67_vpro_serialized_and_429_headers_logged(self) -> None:
        import asyncio
        import httpx
        import openai
        from vnpt_harness.control_plane.dispatcher import (
            ModelDispatcher,
            _TIER_CONCURRENCY_LIMITS,
            _extract_rate_limit_headers,
        )

        self.assertEqual(_TIER_CONCURRENCY_LIMITS["v-pro"], 1)

        # Header allowlist normalizes mixed case and excludes Authorization / Set-Cookie.
        hdrs = _extract_rate_limit_headers(
            {
                "Retry-After": "4",
                "X-RateLimit-Remaining-Requests": "0",
                "X-Request-Id": "req-abc-123",
                "Date": "Sun, 27 Dec 2026 07:00:00 GMT",
                "Authorization": "Bearer super-secret-key",
                "Set-Cookie": "sid=secret",
            }
        )
        self.assertEqual(
            hdrs,
            {
                "retry-after": "4",
                "x-ratelimit-remaining-requests": "0",
                "x-request-id": "req-abc-123",
                "date": "Sun, 27 Dec 2026 07:00:00 GMT",
            },
        )
        self.assertNotIn("authorization", hdrs)
        self.assertNotIn("set-cookie", hdrs)

        # End-to-end 429 retry logs allowlisted headers in trajectory operational field and detail.
        req = httpx.Request("POST", "https://example.invalid/v1/chat/completions")
        resp_429 = httpx.Response(
            429,
            request=req,
            headers={
                "Retry-After": "1",
                "X-RateLimit-Limit-RPM": "12",
                "X-Request-Id": "rid-999",
                "Authorization": "Bearer NEVER_LOG",
            },
            json={"error": {"message": "idg_00000429 rate limited"}},
        )
        calls = 0

        async def _fake_create(**kw):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise openai.RateLimitError("idg_00000429", response=resp_429, body=None)
            return SimpleNamespace(
                id="ok-1",
                model="v-pro",
                choices=[
                    SimpleNamespace(
                        finish_reason="stop",
                        message=SimpleNamespace(content="ok", tool_calls=None),
                    )
                ],
                usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, prompt_tokens_details=None),
            )

        fake_client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=_fake_create)))
        logged_steps: list[dict] = []
        fake_traj = SimpleNamespace(
            register_secret=lambda s: None,
            add_message_step=lambda **kw: logged_steps.append(kw),
        )
        disp = ModelDispatcher(
            base_url="https://example.invalid/v1",
            api_key="dummy-key",
            default_model_id="v-pro",
            governor=BudgetAndTimeGovernor(timeout_sec=600.0),
            trajectory=fake_traj,
            client=fake_client,
        )
        with patch("vnpt_harness.control_plane.dispatcher.asyncio.sleep", AsyncMock()):
            res = await disp.complete(
                tier="v-pro",
                messages=[
                    {"role": "system", "content": "sys"},
                    {"role": "user", "content": "hi"},
                ],
                max_tokens=64,
            )
        self.assertEqual(res.content, "ok")
        self.assertEqual(len(logged_steps), 1)
        op = logged_steps[0]["extra"]["operational"]
        self.assertEqual(op["retry_reason"], "rate_limit_429")
        self.assertEqual(op["rate_limit_headers"]["retry-after"], "1")
        self.assertEqual(op["rate_limit_headers"]["x-ratelimit-limit-rpm"], "12")
        self.assertEqual(op["rate_limit_headers"]["x-request-id"], "rid-999")
        self.assertNotIn("NEVER_LOG", json.dumps(logged_steps[0]))

    async def test_v67_vision_guardrail_box_effort_escalation_reason_and_total_cap(self) -> None:
        from vnpt_harness.agent import VNPTTrack2Agent, _should_auto_escalate_vision
        from vnpt_harness.control_plane.memory import count_bpe_tokens
        from vnpt_harness.control_plane.tools import build_base_tools

        # 1. Non-GUI tool schema remains strictly < 1,520 BPE tokens with escalation_reason added.
        cli_tok = count_bpe_tokens(json.dumps(build_base_tools(is_gui=False), ensure_ascii=False, sort_keys=True))
        self.assertLess(cli_tok, 1_520, msg=f"Non-GUI tools exceeded 1520 tok: {cli_tok}")

        # 2. _should_auto_escalate_vision: non-invoice arithmetic_check=null does NOT falsely escalate;
        #    invoice arithmetic_check.match=false DOES escalate.
        self.assertFalse(
            _should_auto_escalate_vision(
                '{"fields": {"slot": "09:00"}, "all_fields_legible": true, "needs_pro_escalation": false, "line_items": null, "arithmetic_check": null}'
            )
        )
        self.assertTrue(
            _should_auto_escalate_vision(
                '{"fields": {"total": 1000}, "all_fields_legible": true, "needs_pro_escalation": false, "line_items": [{"amt": 600}, {"amt": 500}], "arithmetic_check": {"computed_sum": 1100, "printed_total": 1000, "match": false}}'
            )
        )

        # 3. _run_inspect_image:
        #    - box= alone does NOT inflate v-pro effort to medium (stays low)
        #    - use_pro=True with empty escalation_reason unconditionally downgrades to v-swift even on repeat paths
        #    - arithmetic_check.match=false auto-escalates v-swift -> v-pro (medium) with used_pro=True
        #    - cache hit returns used_pro=False (no double-counting)
        calls: list[dict] = []

        async def _fake_complete(**kw):
            calls.append(kw)
            q = kw["messages"][1]["content"][1]["text"]
            if kw["tier"] == "v-swift" and "mismatch" in q:
                return SimpleNamespace(
                    model="v-swift",
                    content='{"fields": {"total": 100}, "all_fields_legible": true, "needs_pro_escalation": false, "line_items": [{"amt": 60}, {"amt": 50}], "arithmetic_check": {"computed_sum": 110, "printed_total": 100, "match": false}}',
                    response_id="sw-mm",
                )
            return SimpleNamespace(
                model=kw["tier"],
                content='{"fields": {"total": 110}, "all_fields_legible": true, "needs_pro_escalation": false, "line_items": null, "arithmetic_check": null}',
                response_id=f"{kw['tier']}-{len(calls)}",
            )

        env = SimpleNamespace(
            exec=AsyncMock(return_value=SimpleNamespace(return_code=0, stdout='{"b64": "AAAA"}', stderr="")),
            upload_file=AsyncMock(),
        )
        with tempfile.TemporaryDirectory() as td:
            agent = VNPTTrack2Agent(logs_dir=Path(td))
            mem = MemoryAndLivelockPlane()
            gov = BudgetAndTimeGovernor()
            with patch("vnpt_harness.agent.upload_text", AsyncMock()):
                # (a) use_pro=True + box + valid escalation_reason + plain question -> v-pro with effort="low" (NOT medium!)
                _, rid_a, used_a = await agent._run_inspect_image(
                    env=env,
                    dispatcher=SimpleNamespace(complete=_fake_complete),
                    path="/app/files/inv.png",
                    question="Read printed total",
                    box="10,10,200,100",
                    page=1,
                    use_pro=True,
                    escalation_reason="total digit smudged",
                    memory=mem,
                    governor=gov,
                )
                self.assertTrue(used_a)
                self.assertEqual(calls[-1]["tier"], "v-pro")
                self.assertEqual(calls[-1]["reasoning_effort"], "low")

                # (b) Cache hit on exact same call returns used_pro=False (zero double counting).
                _, rid_cache, used_cache = await agent._run_inspect_image(
                    env=env,
                    dispatcher=SimpleNamespace(complete=_fake_complete),
                    path="/app/files/inv.png",
                    question="Read printed total",
                    box="10,10,200,100",
                    page=1,
                    use_pro=True,
                    escalation_reason="total digit smudged",
                    memory=mem,
                    governor=gov,
                )
                self.assertEqual(rid_cache, "vision-cache")
                self.assertFalse(used_cache)

                # (c) use_pro=True with EMPTY escalation_reason unconditionally downgrades to v-swift
                #     even on the same path /app/files/inv.png!
                _, _, used_c = await agent._run_inspect_image(
                    env=env,
                    dispatcher=SimpleNamespace(complete=_fake_complete),
                    path="/app/files/inv.png",
                    question="Read invoice number",
                    box="",
                    page=1,
                    use_pro=True,
                    escalation_reason="   ",
                    memory=mem,
                    governor=gov,
                )
                self.assertFalse(used_c)
                self.assertEqual(calls[-1]["tier"], "v-swift")

                # (d) v-swift arithmetic_check.match=false auto-escalates to v-pro (medium) with used_pro=True.
                _, _, used_d = await agent._run_inspect_image(
                    env=env,
                    dispatcher=SimpleNamespace(complete=_fake_complete),
                    path="/tmp/work/band1.png",
                    question="Check mismatch total",
                    box="",
                    page=1,
                    use_pro=False,
                    memory=mem,
                    governor=gov,
                )
                self.assertTrue(used_d)
                self.assertEqual(calls[-2]["tier"], "v-swift")
                self.assertEqual(calls[-1]["tier"], "v-pro")
                self.assertEqual(calls[-1]["reasoning_effort"], "medium")
                self.assertEqual(gov.inspect_image_escalations, 1)

        # 4. Total pro_vision_calls soft-cap triggers across distinct convert-generated /tmp/work/*.png paths
        #    AND _pre_inspect skips use_pro=True calls.
        from harbor.models.agent.context import AgentContext
        from vnpt_harness.control_plane.dispatcher import DispatchResult
        from vnpt_harness.stages.post_audit import AuditReport
        from vnpt_harness.stages.prober import EnvManifest

        seen_vision_obs: list[str] = []
        turn_idx = 0

        class _CapDispatcher:
            tier_collapse_warning = None
            models = {"v-flash": "v-flash", "v-swift": "v-swift", "v-pro": "v-pro"}

            def __init__(self, **kw):
                pass

            async def complete(self, **kw):
                nonlocal turn_idx
                if kw.get("log_subcall_stage", "").startswith("vision_inspect"):
                    return DispatchResult(
                        content='{"fields": {"v": 1}, "all_fields_legible": true, "needs_pro_escalation": false, "line_items": null, "arithmetic_check": null}',
                        reasoning_content=None,
                        tool_calls=[],
                        finish_reason="stop",
                        response_id="vis-cap",
                        model=kw["tier"],
                        tier=kw["tier"],
                        prompt_tokens=10,
                        completion_tokens=10,
                        cached_tokens=0,
                    )
                turn_idx += 1
                if turn_idx == 1:
                    # 4 distinct /tmp/work/band*.png use_pro=True calls on a 1-image task -> soft cap = max(3, 2*1) = 3
                    tcs = [
                        {
                            "id": f"c-{i}",
                            "name": "inspect_image",
                            "arguments": {
                                "path": f"/tmp/work/band{i}.png",
                                "question": f"Read row {i}",
                                "use_pro": True,
                                "escalation_reason": f"blurry row {i}",
                            },
                            "raw_arguments": "{}",
                            "parse_error": None,
                        }
                        for i in range(1, 5)
                    ]
                else:
                    for m in kw.get("messages") or []:
                        if m.get("role") == "tool":
                            seen_vision_obs.append(str(m.get("content") or ""))
                    tcs = [
                        {
                            "id": "c-fin",
                            "name": "finish_task",
                            "arguments": {"summary": "done"},
                            "raw_arguments": "{}",
                            "parse_error": None,
                        }
                    ]
                return DispatchResult(
                    content="",
                    reasoning_content=None,
                    tool_calls=tcs,
                    finish_reason="tool_calls",
                    response_id=f"main-{turn_idx}",
                    model="v-pro",
                    tier="v-pro",
                    prompt_tokens=100,
                    completion_tokens=20,
                    cached_tokens=0,
                    raw_message_dict={"role": "assistant", "content": ""},
                )

            async def close(self):
                pass

        fake_env = SimpleNamespace(
            exec=AsyncMock(return_value=SimpleNamespace(return_code=0, stdout='{"b64": "AAAA"}', stderr="")),
            upload_file=AsyncMock(),
        )
        fake_manifest = EnvManifest(
            topology="CLI_DATA",
            input_dirs=["/app/files"],
            input_files=[{"path": "/app/files/HD_5953.png", "ext": ".png"}],
            requires_output_files=False,
        )
        with tempfile.TemporaryDirectory() as td:
            agent = VNPTTrack2Agent(logs_dir=Path(td), model_name="openai/v-pro")
            with (
                patch("vnpt_harness.agent.ModelDispatcher", _CapDispatcher),
                patch("vnpt_harness.agent.run_prober", AsyncMock(return_value=fake_manifest)),
                patch("vnpt_harness.agent.upload_text", AsyncMock()),
                patch("vnpt_harness.agent.promote_staged_outputs_if_needed", AsyncMock(return_value=[])),
                patch("vnpt_harness.agent.run_post_audit", AsyncMock(return_value=AuditReport(passed=True, input_intact_ok=True))),
                patch("vnpt_harness.agent.verify_post_commit_readback", AsyncMock(side_effect=lambda env, **kw: kw["audit_report"])),
            ):
                await agent.run("Read invoice", fake_env, AgentContext())
        self.assertTrue(
            any("[VISION BUDGET NOTICE:" in obs for obs in seen_vision_obs),
            msg=f"Expected [VISION BUDGET NOTICE] on 4th distinct crop path, got: {seen_vision_obs}",
        )

    async def test_v67_exec_safe_outer_watchdog_liveness_probe_and_fail_fast(self) -> None:
        import asyncio
        from harbor.models.agent.context import AgentContext
        from vnpt_harness.agent import VNPTTrack2Agent
        from vnpt_harness.control_plane.dispatcher import DispatchResult, ServiceUnavailableError
        from vnpt_harness.stages.prober import EnvManifest

        # 1. Hung env.exec -> outer watchdog cancels, liveness probe `true` succeeds -> recovers rc=124.
        async def _hang_once_then_true(cmd, timeout_sec=90):
            if cmd == "true":
                return SimpleNamespace(return_code=0, stdout="", stderr="")
            await asyncio.sleep(60.0)

        env_recover = SimpleNamespace(exec=_hang_once_then_true)
        res = await exec_safe(
            env_recover,
            "python3 hung.py",
            timeout_sec=5,
            _host_timeout_override=0.05,
            _liveness_timeout_sec=0.5,
        )
        self.assertEqual(res.return_code, 124)
        self.assertIn("Host watchdog canceled hung exec", res.stderr)

        # 2. Second consecutive host hang on the SAME env fails fast with ServiceUnavailableError.
        with self.assertRaises(ServiceUnavailableError):
            await exec_safe(
                env_recover,
                "python3 hung2.py",
                timeout_sec=5,
                _host_timeout_override=0.05,
                _liveness_timeout_sec=0.5,
            )

        # 3. Dead liveness probe (`true` also hangs) fails fast immediately on the 1st hang.
        async def _hang_forever(cmd, timeout_sec=90):
            await asyncio.sleep(60.0)

        env_dead = SimpleNamespace(exec=_hang_forever)
        with self.assertRaises(ServiceUnavailableError):
            await exec_safe(
                env_dead,
                "python3 dead.py",
                timeout_sec=5,
                _host_timeout_override=0.05,
                _liveness_timeout_sec=0.05,
            )

        # 4. End-to-end: ServiceUnavailableError raised by exec_safe inside run_shell propagates out of
        #    VNPTTrack2Agent.run() (not swallowed) AND flushes ATIF trajectory with 0 token parity delta.
        class _OneShellDispatcher:
            tier_collapse_warning = None
            models = {"v-flash": "v-flash", "v-swift": "v-swift", "v-pro": "v-pro"}

            def __init__(self, **kw):
                self._gov = kw.get("governor")

            async def complete(self, **kw):
                if self._gov is not None:
                    self._gov.record_usage("v-pro", 120, 30, 0)
                return DispatchResult(
                    content="",
                    reasoning_content=None,
                    tool_calls=[
                        {
                            "id": "call-hang",
                            "name": "run_shell",
                            "arguments": {"command": "python3 stuck.py"},
                            "raw_arguments": "{}",
                            "parse_error": None,
                        }
                    ],
                    finish_reason="tool_calls",
                    response_id="r-hang",
                    model="v-pro",
                    tier="v-pro",
                    prompt_tokens=120,
                    completion_tokens=30,
                    cached_tokens=0,
                    raw_message_dict={"role": "assistant", "content": ""},
                )

            async def close(self):
                pass

        with tempfile.TemporaryDirectory() as td:
            agent = VNPTTrack2Agent(logs_dir=Path(td), model_name="openai/v-pro")
            ctx = AgentContext()
            fake_manifest = EnvManifest(topology="CLI_DATA", input_dirs=["/app/files"], requires_output_files=False)
            with (
                patch("vnpt_harness.agent.ModelDispatcher", _OneShellDispatcher),
                patch("vnpt_harness.agent.run_prober", AsyncMock(return_value=fake_manifest)),
                patch("vnpt_harness.agent.exec_safe", AsyncMock(side_effect=ServiceUnavailableError("wedged container"))),
            ):
                with self.assertRaises(ServiceUnavailableError):
                    await agent.run("Test hang propagation", SimpleNamespace(exec=AsyncMock()), ctx)
            tpath = Path(td) / "trajectory.json"
            self.assertTrue(tpath.is_file())
            traj = json.loads(tpath.read_text(encoding="utf-8"))
            self.assertEqual(traj["final_metrics"]["total_prompt_tokens"], 120)
            self.assertEqual(ctx.n_input_tokens, 120)
            self.assertEqual(traj["final_metrics"]["total_completion_tokens"], 30)
            self.assertEqual(ctx.n_output_tokens, 30)

    def test_v67_s1_12k_2500_thresholds(self) -> None:
        from vnpt_harness.control_plane.memory import S1_INPUT_THRESHOLD_TOK, S1_MIN_RECLAIM_TOK

        self.assertEqual(S1_INPUT_THRESHOLD_TOK, 12_000)
        self.assertEqual(S1_MIN_RECLAIM_TOK, 2_500)

    def test_v67_trajectory_preserves_16k_write_file_and_exp7_subcall_calibration(self) -> None:
        import importlib.util
        from vnpt_harness.control_plane.trajectory import TrajectoryLogger
        from vnpt_harness.stages.prober import EnvManifest

        # 1. TrajectoryLogger preserves up to 16,000 chars on write_file.content while still scrubbing secrets.
        big_solver = "# solver\n" + ("x = 12345\n" * 1_100) + "# Authorization: Bearer TOPSECRET123\n"
        self.assertGreater(len(big_solver), 10_000)
        self.assertLess(len(big_solver), 15_000)
        with tempfile.TemporaryDirectory() as td:
            tlog = TrajectoryLogger(logs_dir=td, agent_name="vnpt-track2", agent_version="6.7.0", default_model="v-pro")
            tlog.register_secret("TOPSECRET123")
            tlog.add_message_step(
                source="system",
                message="Stage 0 Probe & Route",
                extra={
                    "stage": "probe_and_route",
                    "portal_map": [
                        {
                            "url": "http://erp.local:8080/",
                            "final_url": "http://erp.local:8080/home",
                            "status": 200,
                            "ok": True,
                            "title": "Live ERP Portal",
                            "api_endpoints": ["/api/v1/sales"],
                        }
                    ],
                },
            )
            sid = tlog.begin_agent_step(
                message="Writing solver",
                model_name="v-pro",
                response_id="main-1",
                stage="extract_solve",
                tool_calls=[
                    {
                        "id": "wf-1",
                        "name": "write_file",
                        "arguments": {"path": "/tmp/work/solver.py", "content": big_solver},
                    }
                ],
                prompt_tokens=2000,
                completion_tokens=400,
                cached_tokens=0,
                contextual={"extra_notice": "Check closing day refunds."},
            )
            tlog.append_step_observation(sid, "wf-1", "OK written")
            tlog.finish_agent_step(sid, tool_status="completed")
            # Add a subcall step that must be passed through separately in Exp 7.
            tlog.record_subcall_step(
                stage="gate_batch_critic",
                model_name="v-pro",
                response_id="gate-1",
                message='{"verdict": "APPROVE"}',
                prompt_tokens=5000,
                completion_tokens=300,
                cached_tokens=0,
                parent_step_id=sid,
                parent_tool_call_id="wf-1",
            )
            tlog.flush()
            traj = json.loads((Path(td) / "trajectory.json").read_text(encoding="utf-8"))

        main_step = [s for s in traj["steps"] if s["source"] == "agent" and not (s.get("extra") or {}).get("subcall")][0]
        saved_content = main_step["tool_calls"][0]["arguments"]["content"]
        self.assertGreater(len(saved_content), 10_000)
        self.assertNotIn("TRUNCATED", saved_content)
        self.assertNotIn("TOPSECRET123", saved_content)
        self.assertIn("[REDACTED_SECRET]", saved_content)
        self.assertEqual(traj["final_metrics"]["total_prompt_tokens"], 7000)

        # 2. Exp 7 replay separates subcall steps and hydrates live portal_map from probe_and_route.
        spec = importlib.util.spec_from_file_location(
            "exp_ctx_v67",
            Path(__file__).resolve().parents[1] / "scripts" / "experiment_short_term_context.py",
        )
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        manifest = EnvManifest(topology="BIZ_HTTP", hosts=["erp.local"], input_dirs=["/app/files"])
        rep = mod.replay_single_trajectory_v67(
            traj,
            task_name="d1.tra-cuu-doanh-so.s0001",
            instruction="Compute sales",
            manifest=manifest,
        )
        self.assertTrue(rep["hydrated_live_probe"])
        self.assertEqual(rep["main_steps"], 1)
        self.assertEqual(rep["subcall_steps"], 1)
        self.assertEqual(rep["subcall_prompt_tokens"], 5000)
        self.assertEqual(rep["recorded_main_prompt_tokens"], 2000)
        self.assertEqual(manifest.portal_map[0]["title"], "Live ERP Portal")

    def test_v67_eval_report_guard_blocked_dict_not_false_positive(self) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "eval_report_v67",
            Path(__file__).resolve().parents[1] / "scripts" / "eval_report.py",
        )
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as td:
            trial_dir = Path(td) / "d1.sample__abc123"
            (trial_dir / "agent").mkdir(parents=True)
            (trial_dir / "verifier").mkdir(parents=True)
            (trial_dir / "verifier" / "reward.txt").write_text("1.0\n", encoding="utf-8")
            (trial_dir / "result.json").write_text(
                json.dumps(
                    {
                        "task_name": "d1.sample",
                        "agent_result": {"n_input_tokens": 200, "n_output_tokens": 40, "n_cache_tokens": 0},
                        "verifier_result": {"rewards": {"reward": 1.0}},
                    }
                ),
                encoding="utf-8",
            )
            traj = {
                "schema_version": "ATIF-v1.8",
                "session_id": "s1",
                "agent": {"name": "vnpt-track2", "version": "6.7.0", "model_name": "v-pro"},
                "steps": [
                    {
                        "step_id": 1,
                        "source": "agent",
                        "model_name": "v-pro",
                        "message": "step1",
                        "metrics": {"prompt_tokens": 100, "completion_tokens": 20, "cached_tokens": 0},
                        "extra": {"stage": "extract_solve", "operational": {"guard_blocked": {"c1": False}}},
                    },
                    {
                        "step_id": 2,
                        "source": "agent",
                        "model_name": "v-pro",
                        "message": "step2",
                        "metrics": {"prompt_tokens": 100, "completion_tokens": 20, "cached_tokens": 0},
                        "extra": {"stage": "extract_solve", "operational": {"guard_blocked": {"c2": False, "c3": True}}},
                    },
                ],
                "final_metrics": {"total_prompt_tokens": 200, "total_completion_tokens": 40, "total_cached_tokens": 0},
            }
            (trial_dir / "agent" / "trajectory.json").write_text(json.dumps(traj), encoding="utf-8")
            ev = mod.analyze_trial(trial_dir)
            self.assertIn("guard_blocks=1", ev["rubric"]["solver_safety"]["evidence"])
            # All-False dict must report guard_blocks=0 (no false positive from bool({"c1": False}) == True).
            traj["steps"][1]["extra"]["operational"]["guard_blocked"] = {"c2": False, "c3": False}
            (trial_dir / "agent" / "trajectory.json").write_text(json.dumps(traj), encoding="utf-8")
            ev0 = mod.analyze_trial(trial_dir)
            self.assertIn("guard_blocks=0", ev0["rubric"]["solver_safety"]["evidence"])
            self.assertEqual(ev0["rubric"]["solver_safety"]["status"], "pass")


if __name__ == "__main__":
    unittest.main()
