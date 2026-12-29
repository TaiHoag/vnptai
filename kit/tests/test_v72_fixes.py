"""Regression tests for faults found in the v7.1 example run and in the comparison with the team's v6.7.0 branch."""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from tests.test_v71_fixes import MSGS, FakeClock, _dispatcher, _error_429, _response, _result, _shell
from vnpt_harness.agent import VNPTTrack2Agent, _LoopState
from vnpt_harness.control_plane import container_io
from vnpt_harness.control_plane.budget import BudgetAndTimeGovernor
from vnpt_harness.control_plane.context_builder import _sort_policy_docs_chronological
from vnpt_harness.control_plane.dispatcher import ServiceUnavailableError
from vnpt_harness.control_plane.guards import check_offscreen_access
from vnpt_harness.control_plane.memory import MemoryAndLivelockPlane
from vnpt_harness.control_plane.rate_limiter import TEAM
from vnpt_harness.control_plane.router import RouteDecision
from vnpt_harness.stages.prober import EnvManifest
from vnpt_harness.stages.vision_batch import parse_pages


def _state(topology: str = "BIZ_HTTP", instruction: str = "Gửi thư xác nhận cho ứng viên.") -> _LoopState:
    return _LoopState(
        instruction=instruction, manifest=EnvManifest(topology=topology), route=RouteDecision(),
        input_write_re=re.compile("(?!)"), case_verify_checks=[],
    )


def _governor(elapsed: float) -> BudgetAndTimeGovernor:
    now = [0.0]
    gov = BudgetAndTimeGovernor(clock=lambda: now[0])
    now[0] = elapsed
    return gov


def _agent() -> VNPTTrack2Agent:
    return VNPTTrack2Agent(logs_dir=Path(tempfile.mkdtemp()), model_name="openai/v-pro")


class TestUnsentChanges(unittest.IsolatedAsyncioTestCase):
    """v7.1, d5.xep-lich-phong-van: files were right, the three emails were never sent."""

    async def _finish(self, ls: _LoopState, elapsed: float) -> str | None:
        return await _agent()._check_finish_allowed(
            env=SimpleNamespace(exec=AsyncMock(return_value=_shell("NONEMPTY"))), memory=MemoryAndLivelockPlane(),
            governor=_governor(elapsed), ls=ls,
        )

    async def test_finish_is_returned_once_when_nothing_changed(self) -> None:
        ls = _state()
        self.assertIn("NOTHING CHANGED", await self._finish(ls, 300.0) or "")
        self.assertIsNone(await self._finish(ls, 310.0), "a task that truly needs no change can still finish")

    async def test_finish_is_free_when_changed_read_only_or_late(self) -> None:
        done = _state()
        done.committed_changes = 1
        self.assertIsNone(await self._finish(done, 300.0))
        self.assertIsNone(await self._finish(_state(instruction="Chỉ tra cứu doanh số."), 300.0))
        self.assertIsNone(await self._finish(_state("CLI_DATA"), 300.0))
        self.assertIsNone(await self._finish(_state(), 580.0))

    def test_reminder_names_the_unsent_change(self) -> None:
        ls = _state()
        ls.milestones_sent |= {"solver", "submit"}
        self.assertIn("NOT been sent", VNPTTrack2Agent._milestone_notice(ls, _governor(425.0)) or "")
        self.assertIsNone(VNPTTrack2Agent._milestone_notice(ls, _governor(430.0)))

    async def test_wrap_up_asks_for_the_commit_and_leaves_time_for_it(self) -> None:
        self.assertEqual(_governor(505.0).phase(), "CONVERGE")
        self.assertEqual(_governor(511.0).phase(), "FINALIZE")
        notices: list[str] = []
        real = BudgetAndTimeGovernor

        class Disp:
            tier_collapse_warning = None
            models = {"v-pro": "v-pro"}

            def __init__(self, **_):
                pass

            async def complete(self, **kw):
                notices.append(kw["messages"][-1]["content"])
                return _result("done")

        def late(**kw):
            gov = real(**kw)
            gov.start_ts -= 515.0
            return gov

        env = SimpleNamespace(exec=AsyncMock(return_value=_shell("EMPTY")), upload_file=AsyncMock())
        from harbor.models.agent.context import AgentContext

        with (
            patch("vnpt_harness.agent.ModelDispatcher", Disp), patch("vnpt_harness.agent.BudgetAndTimeGovernor", late),
            patch("vnpt_harness.agent.run_prober", AsyncMock(return_value=EnvManifest(topology="BIZ_HTTP"))),
        ):
            await _agent().run("Gửi thư xác nhận.", env, AgentContext())
        self.assertIn("NOT been sent", notices[0])


class TestFewerRepairTurns(unittest.IsolatedAsyncioTestCase):
    async def _file(self, fn: str, args: dict, env) -> object:
        ls = _state("CLI_DATA")
        return await _agent()._exec_file_tool(
            env=env, memory=MemoryAndLivelockPlane(), governor=BudgetAndTimeGovernor(), ls=ls, fn_name=fn, args=args
        )

    async def test_patch_replaces_all_and_shows_nearby_text_on_a_miss(self) -> None:
        import shlex

        async def _exec(cmd, timeout_sec=30, **_):
            r = subprocess.run([sys.executable, *shlex.split(cmd)[1:]], capture_output=True, text=True, encoding="utf-8")
            return _shell(r.stdout, r.returncode)

        env = SimpleNamespace(exec=_exec)
        path = (Path(tempfile.mkdtemp()) / "s.py").as_posix()
        Path(path).write_text("for r, i, s in valid:\n    pass\nfor r, i, s in valid:\n    pass\n")
        miss = await self._file("patch_file", {"path": path, "old_str": "for r, i, x in valid:", "new_str": "y"}, env)
        self.assertTrue(miss.had_error)
        self.assertIn("for r, i, s in valid", miss.obs)
        out = await self._file(
            "patch_file", {"path": path, "old_str": "r, i, s in", "new_str": "r, i, s, _ in", "replace_all": True}, env
        )
        self.assertFalse(out.had_error, out.obs)
        self.assertEqual(Path(path).read_text().count("s, _ in"), 2)

    async def test_then_run_edits_and_runs_in_one_turn(self) -> None:
        from harbor.models.agent.context import AgentContext

        seen: list[str] = []
        tool_text: list[str] = []
        plan = iter([
            _result("", [{"id": "1", "name": "write_file", "arguments": {
                "path": "/tmp/work/solver.py", "content": "print(1)", "then_run": "python3 /tmp/work/solver.py"}}]),
            _result("", [{"id": "2", "name": "finish_task", "arguments": {"summary": "x"}}]),
        ])

        class Disp:
            tier_collapse_warning = None
            models = {"v-pro": "v-pro"}

            def __init__(self, **_):
                pass

            async def complete(self, **kw):
                tool_text.extend(m["content"] for m in kw["messages"] if m["role"] == "tool")
                return next(plan)

        async def _exec(cmd, timeout_sec=30, **_):
            seen.append(cmd)
            return _shell("SOLVER OK" if cmd == "python3 /tmp/work/solver.py" else "NONEMPTY")

        with (
            patch("vnpt_harness.agent.ModelDispatcher", Disp), patch("vnpt_harness.agent.upload_text", AsyncMock()),
            patch("vnpt_harness.agent.run_prober", AsyncMock(return_value=EnvManifest(topology="CLI_DATA"))),
        ):
            await _agent().run("Tính tổng.", SimpleNamespace(exec=_exec, upload_file=AsyncMock()), AgentContext())
        self.assertIn("python3 /tmp/work/solver.py", seen)
        self.assertTrue(any("Wrote" in t and "SOLVER OK" in t for t in tool_text))

    def test_same_crash_twice_asks_for_a_full_repair(self) -> None:
        ls = _state()
        crash = "Traceback (most recent call last):\nValueError: too many values to unpack (expected 3)"
        self.assertEqual(ls.note_crash(crash), "")
        self.assertIn("REPEATED CRASH", ls.note_crash(crash))
        self.assertEqual(ls.note_crash("all good"), "")
        self.assertEqual(ls.note_crash(crash), "")


class TestGuiScreenOnly(unittest.IsolatedAsyncioTestCase):
    """Organiser rule: GUI tasks are solved through the screen only. Commands below come from earlier pilots."""

    def test_side_channels_are_refused_and_local_work_is_not(self) -> None:
        for bad in (
            'curl -s -m 8 "http://erp.local:8000/dinh-kem?ten=quy_che.pdf" -o q.pdf',
            "TOKEN=$(cat /app/.gui_token); echo ok",
            "python3 /tmp/work/extract.py fetch-file http://erp.local:8080/tep/a.pdf --out /tmp/work/a.pdf",
            "python3 -c 'import urllib.request as u; u.urlopen(\"http://gui.local:8000/api/mails\")'",
            "export DISPLAY=:99; xdotool search --name x", "import -window root /tmp/work/a.png", "import requests\nrequests.get('x')",
        ):
            self.assertIn("SCREEN ONLY", check_offscreen_access(bad) or "", bad)
        for good in (
            "python3 -c 'print(12*3)'", "cat /app/files/ghi_chu.txt", "mkdir -p /tmp/work/staged_output",
            "import json\njson.dump({'url': 'http://erp.local:8080'}, open('/tmp/work/staged_output/a.json','w'))",
            "python3 /tmp/work/extract.py xlsx-dump /app/files/a.xlsx",
        ):
            self.assertIsNone(check_offscreen_access(good), good)

    async def test_agent_blocks_shell_file_and_plan_routes(self) -> None:
        env = SimpleNamespace(exec=AsyncMock(return_value=_shell("")))
        common = {"env": env, "memory": MemoryAndLivelockPlane(is_gui=True), "governor": BudgetAndTimeGovernor()}
        cmd = "curl -s http://gui.local:8000/api/mails"
        gui = _state("GUI_HTTP")
        a = _agent()
        shell = await a._exec_shell_tool(**common, ls=gui, cmd=cmd, timeout_sec=10)
        file = await a._exec_file_tool(**common, ls=gui, fn_name="write_file", args={"path": "/tmp/work/a.sh", "content": cmd})
        plan = await a._exec_submit_plan_tool(
            **common, ls=gui, gate=SimpleNamespace(), router=SimpleNamespace(),
            args={"external_mutations": [{"url": "http://erp.local/duyet", "method": "POST"}]},
        )
        self.assertTrue(shell.guard_blocked and file.guard_blocked and plan.guard_blocked)
        env.exec.assert_not_called()
        web = await a._exec_shell_tool(**common, ls=_state("BIZ_HTTP"), cmd=cmd, timeout_sec=10)
        self.assertFalse(web.guard_blocked)


class TestPolicyPriority(unittest.TestCase):
    def test_amendment_is_not_cut_by_earlier_files(self) -> None:
        pkg = str(Path(__file__).resolve().parent.parent / "vnpt_harness" / "container_pkg")
        if pkg not in sys.path:
            sys.path.insert(0, pkg)
        import probe

        with tempfile.TemporaryDirectory() as td:
            root, work = Path(td) / "files", Path(td) / "work"
            (work / "extracted").mkdir(parents=True)
            root.mkdir()
            for i in range(5):
                (root / f"a{i}_quy_che.txt").write_text(f"Quy che ngay 2025-01-0{i + 1}\n" + "x " * 5_000, encoding="utf-8")
            (root / "z_phu_luc.txt").write_text("PHỤ LỤC ĐIỀU CHỈNH ngày 2026-05-01: hạn mức mới 7 triệu.", encoding="utf-8")
            with patch.object(probe, "WORK", work):
                out = probe._inventory_and_extract([root])
        summary = next(x for x in out if isinstance(x, list) and x and "preview" in x[0])
        self.assertIn("7 triệu", summary[0]["preview"])
        self.assertGreater(len(summary[1]["preview"]), 9_000)
        self.assertLessEqual(sum(len(d["preview"]) for d in summary), 24_000)
        self.assertTrue(summary[-1]["truncated"])

    def test_prompt_order_uses_the_dates_the_probe_writes(self) -> None:
        docs = [{"path": "a", "detected_dates": ["2024-01-01"]}, {"path": "b", "detected_dates": ["2026-01-01"]}]
        self.assertEqual([d["path"] for d in _sort_policy_docs_chronological(docs)], ["b", "a"])

    def test_page_ranges(self) -> None:
        self.assertEqual([parse_pages(p) for p in ("3-5", "4", "", None, "x")], [(3, 3), (4, 1), (1, 8), (1, 8), (1, 8)])


class TestInfrastructure(unittest.IsolatedAsyncioTestCase):
    async def test_a_refusal_pauses_only_the_refused_model(self) -> None:
        clock = FakeClock()
        calls: list[str] = []

        async def create(**kw):
            calls.append(kw["model"])
            if "v-pro" in kw["model"] and calls.count(kw["model"]) == 1:
                raise _error_429()
            return _response(kw["model"])

        disp, _ = _dispatcher(clock, create, TEAM)
        with patch("vnpt_harness.control_plane.dispatcher.asyncio.sleep", AsyncMock()):
            disp.limiter.block(40.0, tier="v-pro")
            self.assertIsNone((await disp.limiter.reserve(10, max_wait=5.0, tier="v-pro"))[0])
            before = clock.now
            await disp.complete(tier="v-flash", messages=MSGS)
            self.assertLess(clock.now - before, 1.0)
            await disp.complete(tier="v-pro", messages=MSGS)
        self.assertGreater(clock.now - before, 30.0)

    async def test_hung_docker_call_is_abandoned(self) -> None:
        alive = True

        async def _exec(cmd, timeout_sec=30, **_):
            if cmd == "true" and alive:
                return _shell("")
            await asyncio.sleep(30)

        env = SimpleNamespace(exec=_exec)
        with patch.object(container_io, "_HOST_GRACE_SEC", -4.9):
            t0 = time.monotonic()
            res = await container_io.exec_safe(env, "sleep 999", timeout_sec=5)
            self.assertEqual(res.return_code, 124)
            self.assertLess(time.monotonic() - t0, 3.0)
            alive = False
            with patch.object(container_io.asyncio, "wait_for", AsyncMock(side_effect=TimeoutError())):
                with self.assertRaises(ServiceUnavailableError):
                    await container_io.exec_safe(env, "sleep 999", timeout_sec=5)

    async def test_a_command_cannot_outlive_the_task(self) -> None:
        env = SimpleNamespace(exec=AsyncMock(return_value=_shell("")))
        await _agent()._exec_shell_tool(
            env=env, memory=MemoryAndLivelockPlane(), governor=_governor(540.0), ls=_state("CLI_DATA"), cmd="python3 x.py", timeout_sec=180
        )
        self.assertLessEqual(env.exec.call_args_list[0].kwargs["timeout_sec"], 35)


if __name__ == "__main__":
    unittest.main()
