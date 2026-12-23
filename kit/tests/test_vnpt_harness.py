"""Unit tests for VNPT Track 2 Harness v2."""

from __future__ import annotations

import asyncio
import json
import py_compile
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import httpx
import openai
from harbor.models.agent.context import AgentContext
from harbor.models.trajectories import Trajectory

KIT_DIR = Path(__file__).resolve().parent.parent
if str(KIT_DIR) not in sys.path:
    sys.path.insert(0, str(KIT_DIR))

from track2 import pack  # noqa: E402
from vnpt_harness.agent import VNPTTrack2Agent  # noqa: E402
from vnpt_harness.control_plane.dispatcher import (  # noqa: E402
    ContextOverflowError,
    ModelDispatcher,
    ServiceUnavailableError,
)
from vnpt_harness.control_plane.governor import BudgetAndTimeGovernor  # noqa: E402
from vnpt_harness.control_plane.memory import MemoryAndLivelockPlane  # noqa: E402
from vnpt_harness.control_plane.trajectory import TrajectoryLogger  # noqa: E402
from vnpt_harness.stages import container_scripts  # noqa: E402
from vnpt_harness.stages.gate import PreCommitGate  # noqa: E402
from vnpt_harness.stages.gui_engine import GUIEngine, is_irreversible  # noqa: E402
from vnpt_harness.stages.post_audit import AuditReport, run_bounded_repair  # noqa: E402
from vnpt_harness.stages.prober import EnvManifest, select_skills  # noqa: E402


def _make_completion(
    *,
    content: str | None = "ok",
    reasoning_content: str | None = None,
    tool_calls: list | None = None,
    finish_reason: str = "stop",
    response_id: str = "chatcmpl-test-123",
    model: str = "vnptai-hackathon-2026/v-swift",
    prompt_tokens: int = 100,
    completion_tokens: int = 20,
) -> types.SimpleNamespace:
    msg = types.SimpleNamespace(
        role="assistant",
        content=content,
        reasoning_content=reasoning_content,
        tool_calls=tool_calls,
    )
    msg.model_dump = lambda exclude_none=True: {
        k: v
        for k, v in {
            "role": "assistant",
            "content": content,
            "reasoning_content": reasoning_content,
            "tool_calls": (
                [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {"name": tc.function.name, "arguments": tc.function.arguments},
                    }
                    for tc in tool_calls
                ]
                if tool_calls
                else None
            ),
        }.items()
        if not (exclude_none and v is None)
    }
    choice = types.SimpleNamespace(message=msg, finish_reason=finish_reason)
    usage = types.SimpleNamespace(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        prompt_tokens_details=types.SimpleNamespace(cached_tokens=0),
    )
    return types.SimpleNamespace(
        id=response_id,
        model=model,
        choices=[choice],
        usage=usage,
    )


def _make_tool_call(call_id: str, name: str, args: dict) -> types.SimpleNamespace:
    return types.SimpleNamespace(
        id=call_id,
        function=types.SimpleNamespace(name=name, arguments=json.dumps(args)),
    )


class TestContainerScriptsSyntax(unittest.TestCase):
    def test_embedded_scripts_compile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for name, src in (
                ("probe.py", container_scripts.PROBE_SCRIPT),
                ("extract_helpers.py", container_scripts.EXTRACT_HELPERS_SCRIPT),
                ("gui_driver.py", container_scripts.GUI_DRIVER_SCRIPT),
                ("post_audit.py", container_scripts.POST_AUDIT_SCRIPT),
            ):
                p = Path(tmp) / name
                p.write_text(src, encoding="utf-8")
                py_compile.compile(str(p), doraise=True)

    def test_regex_guards_and_stdlib_xlsx_audit(self) -> None:
        from vnpt_harness.agent import _INPUT_WRITE_RE, _OUTPUT_WRITE_RE
        # Reading / copying FROM /app/files to /tmp/work must be ALLOWED.
        self.assertIsNone(_INPUT_WRITE_RE.search("cp /app/files/data.xlsx /tmp/work/extracted/"))
        self.assertIsNone(
            _INPUT_WRITE_RE.search("open('/app/files/data.xlsx','rb') as f:\n    data=f.read()\nopen('/tmp/work/d.xlsx','wb')")
        )
        # Writing / deleting / copying INTO /app/files or overwriting .session must be BLOCKED.
        self.assertIsNotNone(_INPUT_WRITE_RE.search("rm -f /app/files/data.xlsx"))
        self.assertIsNotNone(_INPUT_WRITE_RE.search("cp /tmp/work/x /app/files/data.xlsx"))
        self.assertIsNotNone(_INPUT_WRITE_RE.search("open('/app/files/data.xlsx', 'w')"))
        self.assertIsNotNone(_INPUT_WRITE_RE.search("curl -s -c /app/.session -b /app/.session http://mail.local:8080/mail"))
        self.assertIsNone(_INPUT_WRITE_RE.search('curl -s -H "Cookie: $(cat /app/.session)" http://mail.local:8080/mail'))
        # Copying into /app/output must be caught by _OUTPUT_WRITE_RE.
        self.assertIsNotNone(_OUTPUT_WRITE_RE.search("cp /tmp/work/out.xlsx /app/output/data.xlsx"))
        # Stdlib XLSX sheet-name & formula-error helpers work without openpyxl.
        import zipfile
        ns: dict = {}
        exec(container_scripts.POST_AUDIT_SCRIPT.split('if __name__ == "__main__":')[0], ns)
        with tempfile.TemporaryDirectory() as tmp:
            xp = Path(tmp) / "bad.xlsx"
            with zipfile.ZipFile(xp, "w") as zf:
                zf.writestr(
                    "xl/workbook.xml",
                    '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheets><sheet name="output" sheetId="1"/></sheets></workbook>',
                )
                zf.writestr(
                    "xl/worksheets/sheet1.xml",
                    '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1"><c r="A1" t="e"><v>#REF!</v></c></row></sheetData></worksheet>',
                )
            self.assertEqual(ns["_xlsx_sheet_names_stdlib"](xp), ["output"])
            errs = ns["_xlsx_formula_errors_stdlib"](xp)
            self.assertEqual(len(errs), 1)
            self.assertIn("#REF!", errs[0])

    def test_stdlib_xlsx_dump_and_livelock_escalation(self) -> None:
        import zipfile

        probe_ns: dict = {}
        exec(container_scripts.PROBE_SCRIPT.split("files_items, files_hashes")[0], probe_ns)
        with tempfile.TemporaryDirectory() as tmp:
            xp = Path(tmp) / "sample.xlsx"
            with zipfile.ZipFile(xp, "w") as zf:
                zf.writestr(
                    "xl/workbook.xml",
                    '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                    '<sheets><sheet name="Lich" sheetId="1" r:id="rId1"/></sheets></workbook>',
                )
                zf.writestr(
                    "xl/_rels/workbook.xml.rels",
                    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
                )
                zf.writestr(
                    "xl/sharedStrings.xml",
                    '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                    '<si><r><t>Hello </t></r><r><t>World</t></r></si>'
                    '</sst>',
                )
                zf.writestr(
                    "xl/worksheets/sheet1.xml",
                    '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                    '<sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1"><v>42</v></c></row></sheetData></worksheet>',
                )
            dumped = probe_ns["dump_xlsx_stdlib"](xp)
            self.assertEqual(list(dumped["sheets"].keys()), ["Lich"])
            self.assertEqual(dumped["sheets"]["Lich"][0]["cells"]["A1"], "Hello World")
            self.assertEqual(dumped["sheets"]["Lich"][0]["cells"]["B1"], "42")

        with tempfile.TemporaryDirectory() as tmp:
            agent = VNPTTrack2Agent(
                logs_dir=Path(tmp),
                model_name="openai/vnptai-hackathon-2026/v-swift",
                base_url="https://example.invalid/v1",
                model_api_key_name="VNPTAI_API_KEY",
                model_api_format="openai_chat_completions",
            )
            tier, _, effort = agent._select_loop_tier(
                consecutive_errors=0, livelock_alert="LIVELOCK!", approx_prompt_chars=1000
            )
            self.assertEqual(tier, "v-pro")
            self.assertEqual(effort, "low")


class TestAgentContract(unittest.TestCase):
    def test_harbor_import_and_capabilities(self) -> None:
        self.assertIsNotNone(VNPTTrack2Agent.MODEL_CONNECTION)
        self.assertTrue(VNPTTrack2Agent.capabilities.base_url)
        self.assertTrue(VNPTTrack2Agent.capabilities.atif)
        self.assertEqual(VNPTTrack2Agent.name(), "vnpt-track2-harness")
        with tempfile.TemporaryDirectory() as tmp:
            agent = VNPTTrack2Agent(
                logs_dir=Path(tmp),
                model_name="openai/vnptai-hackathon-2026/v-swift",
                base_url="https://example.invalid/v1",
                model_api_key_name="VNPTAI_API_KEY",
                model_api_format="openai_chat_completions",
            )
            self.assertEqual(agent.version(), "2.0.0")


class TestGovernor(unittest.TestCase):
    def test_phases_and_retry_caps(self) -> None:
        now = [0.0]
        gov = BudgetAndTimeGovernor(timeout_sec=600.0, clock=lambda: now[0])
        self.assertEqual(gov.phase(), "NORMAL")
        self.assertTrue(gov.can_retry_gate())
        self.assertTrue(gov.can_retry_repair())

        now[0] = 430.0
        self.assertEqual(gov.phase(), "CONVERGE")
        gov.consume_gate_retry()
        gov.consume_gate_retry()
        self.assertFalse(gov.can_retry_gate())

        now[0] = 520.0
        self.assertEqual(gov.phase(), "FINALIZE")
        self.assertFalse(gov.can_retry_gate())  # remaining 80s < 90s
        self.assertTrue(gov.can_retry_repair())  # remaining 80s >= 45s

        now[0] = 575.0
        self.assertEqual(gov.phase(), "EMERGENCY_FLUSH")
        self.assertFalse(gov.can_retry_repair())


class TestDispatcher(unittest.TestCase):
    def _make_dispatcher(self, client: object, clock_val: float = 590.0) -> ModelDispatcher:
        gov = BudgetAndTimeGovernor(timeout_sec=600.0, clock=lambda: 0.0 if clock_val == 590.0 else clock_val)
        return ModelDispatcher(
            base_url="https://gateway.invalid/v1",
            api_key="dummy-key",
            default_model_id="vnptai-hackathon-2026/v-swift",
            governor=gov,
            context=AgentContext(),
            models_env="vnptai-hackathon-2026/v-flash,vnptai-hackathon-2026/v-swift,vnptai-hackathon-2026/v-pro",
            client=client,
        )

    def test_param_rules(self) -> None:
        d = self._make_dispatcher(client=MagicMock())
        dummy_tools = [{"type": "function", "function": {"name": "x", "parameters": {"type": "object"}}}]

        kw_flash, _, think = d.build_request_kwargs(
            tier="v-flash",
            messages=[{"role": "user", "content": "hi"}],
            tools=dummy_tools,
            require_tool=True,
            enable_thinking=True,
            max_tokens=1024,
        )
        self.assertTrue(think)
        self.assertEqual(kw_flash["tool_choice"], "required")
        self.assertGreaterEqual(kw_flash["max_tokens"], 8192)
        self.assertEqual(kw_flash["extra_body"], {"chat_template_kwargs": {"enable_thinking": True}})
        self.assertFalse(kw_flash["stream"])

        kw_pro, eff, think_pro = d.build_request_kwargs(
            tier="v-pro",
            messages=[{"role": "user", "content": "hi"}],
            reasoning_effort="medium",
            max_tokens=512,
        )
        self.assertTrue(think_pro)
        self.assertEqual(eff, "medium")
        self.assertEqual(kw_pro["reasoning_effort"], "medium")
        self.assertGreaterEqual(kw_pro["max_tokens"], 8192)
        self.assertNotIn("extra_body", kw_pro)

        with self.assertRaises(ValueError):
            d.build_request_kwargs(tier="v-pro", messages=[], reasoning_effort="high")

    def test_infra_error_and_overflow_handling(self) -> None:
        req = httpx.Request("POST", "https://gateway.invalid/v1/chat/completions")
        # Context overflow -> ContextOverflowError
        resp_400 = httpx.Response(400, request=req, json={"error": {"message": "maximum context length exceeded"}})
        client_400 = types.SimpleNamespace(
            chat=types.SimpleNamespace(
                completions=types.SimpleNamespace(
                    create=AsyncMock(side_effect=openai.BadRequestError("ctx", response=resp_400, body=resp_400.json()))
                )
            )
        )
        d = self._make_dispatcher(client_400)
        with self.assertRaises(ContextOverflowError):
            asyncio.run(d.complete(tier="v-swift", messages=[{"role": "user", "content": "hi"}]))

        # 503 with low remaining time -> ServiceUnavailableError (exact Harbor INFRA_ERRORS name)
        resp_503 = httpx.Response(503, request=req, json={"error": {"message": "service unavailable"}})
        client_503 = types.SimpleNamespace(
            chat=types.SimpleNamespace(
                completions=types.SimpleNamespace(
                    create=AsyncMock(side_effect=openai.APIStatusError("down", response=resp_503, body=resp_503.json()))
                )
            )
        )
        gov_low = BudgetAndTimeGovernor(timeout_sec=600.0, clock=lambda: 580.0)
        d503 = ModelDispatcher(
            base_url="https://gateway.invalid/v1",
            api_key="dummy",
            default_model_id="vnptai-hackathon-2026/v-swift",
            governor=gov_low,
            models_env="vnptai-hackathon-2026/v-swift",
            client=client_503,
        )
        with self.assertRaises(ServiceUnavailableError) as ctx:
            asyncio.run(d503.complete(tier="v-swift", messages=[{"role": "user", "content": "hi"}]))
        self.assertEqual(type(ctx.exception).__name__, "ServiceUnavailableError")

        # RateLimitError propagates exact class name
        resp_429 = httpx.Response(429, request=req, json={"error": {"message": "rate limit"}})
        client_429 = types.SimpleNamespace(
            chat=types.SimpleNamespace(
                completions=types.SimpleNamespace(
                    create=AsyncMock(side_effect=openai.RateLimitError("rl", response=resp_429, body=resp_429.json()))
                )
            )
        )
        d429 = ModelDispatcher(
            base_url="https://gateway.invalid/v1",
            api_key="dummy",
            default_model_id="vnptai-hackathon-2026/v-swift",
            governor=gov_low,
            models_env="vnptai-hackathon-2026/v-swift",
            client=client_429,
        )
        with self.assertRaises(openai.RateLimitError):
            asyncio.run(d429.complete(tier="v-swift", messages=[{"role": "user", "content": "hi"}]))


class TestTrajectoryLogger(unittest.TestCase):
    def test_atif_validation_and_redaction(self) -> None:
        secret = "vnpt-SUPER-SECRET-KEY-987654"
        b64_img = "data:image/png;base64," + ("A" * 200)
        with tempfile.TemporaryDirectory() as tmp:
            tl = TrajectoryLogger(
                logs_dir=Path(tmp),
                agent_name="vnpt-track2-harness",
                agent_version="2.0.0",
                default_model="vnptai-hackathon-2026/v-swift",
                session_id="sess-1",
                api_key=secret,
            )
            tl.add_message_step(source="user", message=f"Solve task with key={secret}")
            tl.add_agent_step(
                message=f"Inspecting image {b64_img}",
                model_name="vnptai-hackathon-2026/v-swift",
                response_id="chatcmpl-abc",
                stage="extract_plan",
                tool_calls=[{"id": "c1", "name": "run_shell_readonly", "arguments": {"command": "ls"}}],
                observations=[("c1", f"leaked={secret} img={b64_img}")],
                prompt_tokens=50,
                completion_tokens=10,
            )
            traj_path = Path(tmp) / "trajectory.json"
            self.assertTrue(traj_path.is_file())
            raw_json = traj_path.read_text(encoding="utf-8")
            self.assertNotIn(secret, raw_json)
            self.assertNotIn("A" * 100, raw_json)
            self.assertIn("chatcmpl-abc", raw_json)
            self.assertIsNone(pack.find_secret(Path(tmp), [secret]))
            # Validate strictly against Harbor ATIF-v1.8 schema
            loaded = Trajectory.model_validate(json.loads(raw_json))
            self.assertEqual(loaded.schema_version, "ATIF-v1.8")
            self.assertEqual(len(loaded.steps), 2)
            self.assertEqual(loaded.steps[1].extra["response_id"], "chatcmpl-abc")


class TestMemoryAndLivelock(unittest.TestCase):
    def test_eviction_and_livelock(self) -> None:
        mem = MemoryAndLivelockPlane(window_turns=4)
        mem.apply_delta({"confirmed_rules": ["Tie breaker: higher revenue"], "items_status": {"PC-1": "PENDING"}})
        raw_history = [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,OLDIMAGE"}},
                    {"type": "text", "text": "old frame"},
                ],
            },
            {"role": "assistant", "content": "saw old"},
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,NEWIMAGE"}},
                    {"type": "text", "text": "new frame"},
                ],
            },
        ]
        msgs = mem.build_messages(system_prompt="SYS", pinned_task_block="TASK", raw_history=raw_history)
        self.assertEqual(msgs[0]["role"], "system")
        self.assertNotIn("OLDIMAGE", json.dumps(msgs))
        self.assertIn("NEWIMAGE", json.dumps(msgs))
        self.assertIn("Tie breaker: higher revenue", json.dumps(msgs))

        # Repeated identical read triggers livelock alert
        self.assertIsNone(mem.record_and_check(tool_name="run_shell_readonly", args={"command": "cat a.txt"}, output_text="line1\nline2"))
        alert = mem.record_and_check(tool_name="run_shell_readonly", args={"command": "cat a.txt"}, output_text="line1\nline2")
        self.assertIsNotNone(alert)
        self.assertIn("LIVELOCK", alert)

    def test_bookmark_store_and_load(self) -> None:
        mem = MemoryAndLivelockPlane()
        uploaded: list[tuple[str, bytes]] = []
        exec_cmds: list[str] = []

        async def fake_upload(src, dst):
            uploaded.append((dst, Path(src).read_bytes()))

        async def fake_exec(cmd, **kw):
            exec_cmds.append(cmd)
            return types.SimpleNamespace(stdout="1: fallback\n--- total_lines=100 ---", stderr="", return_code=0)

        env = types.SimpleNamespace(upload_file=fake_upload, exec=fake_exec)
        # >300 KB payload (exceeds Linux 128 KB MAX_ARG_STRLEN) must go via upload_file, never argv!
        lines = [f"line-{i:05d}: " + ("x" * 60) for i in range(4500)]
        big_text = "\n".join(lines)
        self.assertGreater(len(big_text.encode("utf-8")), 300_000)

        preview = asyncio.run(mem.store_observation(env, big_text, label="big_html"))
        self.assertIn("obs_001", preview)
        self.assertIn("load_bookmark", preview)
        self.assertIn("obs_001", mem.state["bookmarks"])
        self.assertEqual(len(uploaded), 1)
        self.assertEqual(uploaded[0][0], "/tmp/work/bookmarks/obs_001.txt")
        self.assertEqual(uploaded[0][1].decode("utf-8"), big_text)
        self.assertTrue(all(len(c) < 60_000 for c in exec_cmds))

        # Host-backed slice reads exact lines instantaneously without docker exec.
        loaded = asyncio.run(mem.load_bookmark(env, "obs_001", 1, 3))
        self.assertIn("1: line-00000:", loaded)
        self.assertIn("3: line-00002:", loaded)
        self.assertEqual(len(exec_cmds), 0)

    def test_exec_safe_offloads_large_command(self) -> None:
        from vnpt_harness.control_plane.container_io import exec_safe

        uploaded: list[tuple[str, bytes]] = []
        exec_cmds: list[str] = []

        async def fake_upload(src, dst):
            uploaded.append((dst, Path(src).read_bytes()))

        async def fake_exec(cmd, **kw):
            exec_cmds.append(cmd)
            return types.SimpleNamespace(stdout="ok", stderr="", return_code=0)

        env = types.SimpleNamespace(upload_file=fake_upload, exec=fake_exec)
        big_cmd = "echo " + ("a" * 70_000)
        res = asyncio.run(exec_safe(env, big_cmd, timeout_sec=10))
        self.assertEqual(res.return_code, 0)
        self.assertEqual(len(uploaded), 1)
        self.assertEqual(uploaded[0][0], "/tmp/work/_cmd.sh")
        self.assertEqual(exec_cmds, ["chmod +x /tmp/work/_cmd.sh", "bash /tmp/work/_cmd.sh"])


class TestSkillsAndProber(unittest.TestCase):
    def test_skill_cap_at_two(self) -> None:
        m = EnvManifest(
            topology="GUI_HTTP",
            gui_http=True,
            hosts=["shop.local", "gui.local"],
            input_files=[{"ext": ".xlsx", "path": "/app/files/a.xlsx"}, {"ext": ".png", "path": "/app/files/b.png"}],
        )
        skills = select_skills(m, "Xử lý hóa đơn và bảng tính TCVN3 trên gui.local", max_skills=2)
        self.assertEqual(len(skills), 2)
        self.assertEqual(skills[0][0], "gui_desktop.md")


class TestGateAndGUI(unittest.TestCase):
    def test_irreversible_detection(self) -> None:
        self.assertTrue(is_irreversible(intent_text="Click nút Duyệt phiếu chi"))
        self.assertTrue(is_irreversible(matched_label="Từ chối"))
        self.assertTrue(is_irreversible(ops=[{"action": "key", "key": "Enter"}], modal_active=True))
        self.assertFalse(is_irreversible(intent_text="Search voucher PC-104", matched_label="Tìm kiếm"))

    def test_gui_decoupled_grounding_and_intercept(self) -> None:
        calls = []

        async def fake_create(**kwargs):
            calls.append(kwargs)
            content = kwargs["messages"][1]["content"]
            if isinstance(content, list) and any("Target element to locate" in p.get("text", "") for p in content if isinstance(p, dict)):
                return _make_completion(
                    content=json.dumps({"x": 840, "y": 610, "confidence": 0.95, "matched_label": "Duyệt", "needs_zoom_box": None}),
                    response_id="ground-1",
                )
            return _make_completion(
                content=json.dumps({"verdict": "REJECT", "failure_layer": "SCOPE_VIOLATION", "defect": "Wrong department", "fix_hint": "Skip PC-999"}),
                response_id="critic-1",
            )

        client = types.SimpleNamespace(chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=fake_create)))
        gov = BudgetAndTimeGovernor()
        disp = ModelDispatcher(
            base_url="https://gw.invalid/v1",
            api_key="k",
            default_model_id="vnptai-hackathon-2026/v-swift",
            governor=gov,
            models_env="vnptai-hackathon-2026/v-flash,vnptai-hackathon-2026/v-swift,vnptai-hackathon-2026/v-pro",
            client=client,
        )
        mem = MemoryAndLivelockPlane()
        gate = PreCommitGate(disp)
        gui = GUIEngine(dispatcher=disp, governor=gov, memory=mem, gate=gate)
        gui.last_annotated_b64 = "FAKEB64FRAME"
        gui.last_screen_hash = "h1"

        env = MagicMock()
        exec_calls = []

        async def fake_exec(cmd, **kw):
            exec_calls.append(cmd)
            if "post_audit.py --inputs-only" in cmd:
                return types.SimpleNamespace(stdout='{"passed": true, "input_intact_ok": true, "issues": []}', stderr="", return_code=0)
            if "gui_driver.py crop" in cmd:
                return types.SimpleNamespace(stdout='{"box":[0,0,10,10],"crop_b64":"CROPB64"}', stderr="", return_code=0)
            return types.SimpleNamespace(stdout='{"screen_hash":"h2","diff_pct":50.0}', stderr="", return_code=0)

        env.exec = fake_exec

        # 1. Grounder receives ONLY 2 messages (system + single current frame)
        g = asyncio.run(gui.ground_target(env=env, target_description="nút Duyệt"))
        self.assertEqual(g["x"], 840)
        self.assertEqual(len(calls[0]["messages"]), 2)

        # 2. Reversible tool blocks irreversible click
        blocked = asyncio.run(gui.act_reversible(env=env, ops=[{"action": "click", "x": 840, "y": 610}], intent_text="Duyệt phiếu"))
        self.assertTrue(blocked.get("blocked"))
        self.assertFalse(any("gui_driver.py act" in c for c in exec_calls))

        # 3. act_commit rejects via Stage 5 Critic and does NOT dispatch physical click
        res, verdict, _ = asyncio.run(
            gui.act_commit(
                env=env,
                instruction="Chỉ duyệt phiếu Phòng Kinh doanh",
                item_id="PC-999",
                target_description="nút Duyệt",
                scope_attributes={"department": "Phòng Hành chính"},
                evidence_summary="ok",
            )
        )
        self.assertFalse(res["ok"])
        self.assertEqual(verdict.failure_layer, "SCOPE_VIOLATION")
        self.assertFalse(any("gui_driver.py act" in c for c in exec_calls))

    def test_gate_symbolic_and_input_intact(self) -> None:
        disp = MagicMock()
        gate = PreCommitGate(disp)
        env = MagicMock()
        env.exec = AsyncMock(
            return_value=types.SimpleNamespace(
                stdout='{"passed": false, "input_intact_ok": false, "issues": ["INPUT_MODIFIED: /app/files/a.pdf"]}',
                stderr="",
                return_code=0,
            )
        )
        v, _ = asyncio.run(
            gate.verify_batch_plan(env=env, instruction="Chỉ tra cứu", state={}, action_plan={"outputs": [], "external_mutations": []})
        )
        self.assertEqual(v.verdict, "REJECT")
        self.assertEqual(v.failure_layer, "SCOPE_VIOLATION")

        env.exec = AsyncMock(
            return_value=types.SimpleNamespace(
                stdout='{"passed": true, "input_intact_ok": true, "issues": []}',
                stderr="",
                return_code=0,
            )
        )
        v2, _ = asyncio.run(
            gate.verify_batch_plan(
                env=env,
                instruction="Đây là việc tra cứu: không tạo, sửa, hủy hay xóa",
                state={},
                action_plan={"outputs": [{"path": "/app/output/answer.json"}], "external_mutations": [{"type": "POST"}]},
            )
        )
        self.assertEqual(v2.verdict, "REJECT")
        self.assertEqual(v2.failure_layer, "SCOPE_VIOLATION")

    def test_gate_passes_verbatim_policy_docs_and_solver(self) -> None:
        captured: list[dict] = []

        async def fake_create(**kwargs):
            captured.append(kwargs)
            return _make_completion(
                content=json.dumps({"verdict": "APPROVE", "failure_layer": "NONE", "defect": "", "fix_hint": ""}),
                response_id="critic-grounded-1",
            )

        client = types.SimpleNamespace(chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=fake_create)))
        gov = BudgetAndTimeGovernor()
        disp = ModelDispatcher(
            base_url="https://gw.invalid/v1",
            api_key="k",
            default_model_id="vnptai-hackathon-2026/v-pro",
            governor=gov,
            models_env="vnptai-hackathon-2026/v-pro",
            client=client,
        )
        gate = PreCommitGate(disp)
        env = MagicMock()

        async def fake_exec(cmd, **kw):
            if "post_audit.py --inputs-only" in cmd:
                return types.SimpleNamespace(stdout='{"passed": true, "input_intact_ok": true, "issues": []}', stderr="", return_code=0)
            return types.SimpleNamespace(
                stdout=json.dumps({
                    "policy_docs": {"/app/files/rule.pdf": {"saved_path": "/tmp/work/extracted/rule.txt", "total_chars": 40, "text": "Dieu 7: exact verbatim policy clause"}},
                    "policy_solver_code": "def solve(): return 512333000",
                }),
                stderr="",
                return_code=0,
            )

        env.exec = fake_exec
        v, rid = asyncio.run(
            gate.verify_batch_plan(
                env=env,
                instruction="Tinh doanh so thuan",
                state={"confirmed_rules": ["summary"]},
                action_plan={"outputs": [{"path": "/app/output/answer.json"}], "external_mutations": []},
            )
        )
        self.assertEqual(v.verdict, "APPROVE")
        self.assertEqual(rid, "critic-grounded-1")
        user_msg = captured[0]["messages"][1]["content"]
        self.assertIn("Dieu 7: exact verbatim policy clause", user_msg)
        self.assertIn("def solve(): return 512333000", user_msg)
        sys_msg = captured[0]["messages"][0]["content"]
        self.assertIn("GROUNDING RULE", sys_msg)


class TestPostAuditRepairCap(unittest.TestCase):
    def test_repair_stops_at_max_two(self) -> None:
        client = types.SimpleNamespace(
            chat=types.SimpleNamespace(
                completions=types.SimpleNamespace(
                    create=AsyncMock(return_value=_make_completion(content="cannot fix", tool_calls=None))
                )
            )
        )
        gov = BudgetAndTimeGovernor(max_repair_retries=2)
        disp = ModelDispatcher(
            base_url="https://gw.invalid/v1",
            api_key="k",
            default_model_id="vnptai-hackathon-2026/v-pro",
            governor=gov,
            models_env="vnptai-hackathon-2026/v-pro",
            client=client,
        )
        env = MagicMock()
        env.exec = AsyncMock(
            return_value=types.SimpleNamespace(
                stdout='{"passed": false, "input_intact_ok": true, "issues": ["XLSX_FORMULA_ERROR: #REF!"], "output_files": []}',
                stderr="",
                return_code=0,
            )
        )
        with tempfile.TemporaryDirectory() as tmp:
            tl = TrajectoryLogger(
                logs_dir=Path(tmp),
                agent_name="vnpt-track2-harness",
                agent_version="2.0.0",
            )
            rep = asyncio.run(
                run_bounded_repair(
                    env=env,
                    instruction="fix xlsx",
                    report=AuditReport(passed=False, input_intact_ok=True, issues=["XLSX_FORMULA_ERROR: #REF!"]),
                    dispatcher=disp,
                    governor=gov,
                    trajectory=tl,
                )
            )
            self.assertFalse(rep.passed)
            self.assertEqual(gov.repair_retries, 2)


if __name__ == "__main__":
    unittest.main()
