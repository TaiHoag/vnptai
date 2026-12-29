"""v7.2 examples: d1 and d5 were wrong yet approved, because the reviewer only saw the first solver's own output."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from tests.test_v71_fixes import _result, _shell
from tests.test_v72_fixes import _agent, _governor, _state
from vnpt_harness.control_plane.memory import MemoryAndLivelockPlane
from vnpt_harness.stages import recheck
from vnpt_harness.stages.verifier_gate import PreCommitGate, _truncate_docs_chronological

GOOD = "```python\nprint('rows 3')\nprint('RECHECK: {\"q4\": 5}')\n```"


class TestBlindRecheck(unittest.IsolatedAsyncioTestCase):
    async def _run(self, replies: list[str], elapsed: float = 200.0) -> tuple[str, list]:
        files: dict[str, str] = {}
        sent: list = []
        it = iter(replies)

        async def _exec(cmd, timeout_sec=30, **_):
            if "policy_docs.json" in cmd:
                return _shell(json.dumps({"/app/files/qc.pdf": {"text_preview": "Điều 3. Khóa sổ ngày 05."}}))
            if "recheck.py" in cmd:
                r = subprocess.run([sys.executable, "-c", files[recheck.RECHECK_PATH]], capture_output=True, text=True)
                return SimpleNamespace(return_code=r.returncode, stdout=r.stdout, stderr=r.stderr)
            return _shell("- /tmp/work/extracted/nav_00.json")

        async def _upload(_env, path, text, **_):
            files[path] = text

        async def complete(**kw):
            sent.append(json.dumps(kw["messages"], ensure_ascii=False))
            return _result(next(it))

        with patch.object(recheck, "upload_text", _upload):
            out = await recheck.independent_recheck(
                env=SimpleNamespace(exec=_exec), dispatcher=SimpleNamespace(complete=complete), governor=_governor(elapsed), instruction="Tính q4."
            )
        return out, sent

    async def test_result_comes_from_policy_and_raw_files_after_a_repair(self) -> None:
        out, sent = await self._run(["```python\nraise ValueError('boom')\n```", GOOD])
        self.assertIn('RECHECK: {"q4": 5}', out)
        self.assertIn("Khóa sổ ngày 05", sent[0])
        self.assertIn("nav_00.json", sent[0])
        self.assertNotIn("solver.py", sent[0])
        self.assertIn("boom", sent[1])

    async def test_scripts_that_send_or_reply_without_code_are_dropped(self) -> None:
        for bad in ("no code", "```python\nimport requests\nrequests.post('http://shop.local/x')\nprint('RECHECK: 1')\n```"):
            self.assertEqual((await self._run([bad]))[0], "")

    async def test_failure_or_lack_of_time_is_silent(self) -> None:
        self.assertEqual((await self._run([]))[0], "")
        with patch.object(recheck, "_recheck", lambda *a: asyncio.sleep(30)):
            self.assertEqual((await self._run([GOOD], elapsed=495.0))[0], "")

    def test_index_lists_every_file_and_samples_text(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            for i in range(20):
                (Path(td) / f"p{i:02d}.json").write_text('{"ngay": "08/06/2026"}', encoding="utf-8")
            r = subprocess.run([sys.executable, "-c", recheck._INDEX_PY, td], capture_output=True, text=True, encoding="utf-8")
        self.assertIn("(20 files)", r.stdout)
        self.assertIn("08/06/2026", r.stdout)
        self.assertIn("to p19.json", r.stdout)

    async def test_starts_once_in_the_background_after_the_solver_works(self) -> None:
        started = 0

        async def fake(**_):
            nonlocal started
            started += 1
            return "RECHECK: {}"

        env = SimpleNamespace(exec=AsyncMock(return_value=_shell("ok")))
        with patch("vnpt_harness.agent.independent_recheck", fake):
            for topology, difficulty, elapsed, expected in (
                ("BIZ_HTTP", "HARD", 200.0, 1), ("BIZ_HTTP", "EASY", 200.0, 0), ("GUI_HTTP", "HARD", 200.0, 0), ("BIZ_HTTP", "HARD", 450.0, 0),
            ):
                started, ls = 0, _state(topology)
                ls.route.difficulty = difficulty
                for _ in range(2):
                    await _agent()._exec_shell_tool(
                        env=env, memory=MemoryAndLivelockPlane(), governor=_governor(elapsed), ls=ls,
                        dispatcher=SimpleNamespace(), cmd="python3 /tmp/work/solver.py",
                    )
                    await asyncio.sleep(0)
                self.assertEqual(started, expected, (topology, difficulty, elapsed))

    async def test_solver_is_recognised_however_it_is_started(self) -> None:
        # v7.3.0 examples: d1, d3 and d6 used a relative path, so the second calculation never started there.
        from vnpt_harness.agent import _is_cacheable_readonly_cmd, _work_script_path

        for cmd in (
            "python3 /tmp/work/solver.py", "cd /tmp/work && python3 solver.py 2>&1 | tail -60",
            "cd /tmp/work/extracted; cd /tmp/work && timeout 120 python3 -u solver.py; echo $?",
        ):
            self.assertEqual(_work_script_path(cmd), "/tmp/work/solver.py", cmd)
            self.assertFalse(_is_cacheable_readonly_cmd(cmd), cmd)
        self.assertEqual(_work_script_path("python3 -c 'print(1)'"), "")
        self.assertTrue(_is_cacheable_readonly_cmd("python3 /tmp/work/extract.py docx-text /app/files/a.docx"))
        starts = AsyncMock(return_value="")
        for out, expected in (("Traceback (most recent call last):\nKeyError: 1", 0), ("ANSWER 5", 1)):
            with patch("vnpt_harness.agent.independent_recheck", starts):
                await _agent()._exec_shell_tool(
                    env=SimpleNamespace(exec=AsyncMock(return_value=_shell(out))), memory=MemoryAndLivelockPlane(), governor=_governor(200.0),
                    ls=_state(), dispatcher=SimpleNamespace(), cmd="cd /tmp/work && python3 solver.py 2>&1 | tail -60",
                )
                await asyncio.sleep(0)
            self.assertEqual(starts.call_count, expected)

    async def test_reviewer_receives_both_results_and_rejects_softly_once(self) -> None:
        prompts: list = []

        async def complete(**kw):
            prompts.append(kw["messages"])
            return _result('{"verdict": "APPROVE"}')

        async def _exec(cmd, timeout_sec=30, **_):
            if "--inputs-only" in cmd:
                return _shell('{"input_intact_ok": true, "issues": []}')
            if "staged-inspect" in cmd:
                return _shell(json.dumps({"files": [{"rel": "answer.json", "preview": '{"q4": 6}', "size": 9}], "issues": []}))
            return _shell("{}" if "policy_docs" in cmd else "")

        gate = PreCommitGate(SimpleNamespace(complete=complete), _governor(200.0))
        for trace in (None, [{"defect": "q4 differs"}]):
            await gate.verify_batch_plan(
                env=SimpleNamespace(exec=_exec), instruction="Ghi `/app/output/answer.json`.", state={}, action_plan={"outputs": ["answer.json"]},
                correction_trace=trace, recheck_output='RECHECK: {"q4": 5}',
            )
        self.assertIn('\\"q4\\": 5', prompts[0][1]["content"])
        self.assertIn("cannot tell which is right", prompts[0][0]["content"])
        self.assertIn("REJECT again only if", prompts[1][0]["content"])

    def test_long_policies_are_really_shortened(self) -> None:
        docs = {f"d{i}": {"text_preview": "x" * 25_000, "detected_dates": [f"2026-0{i}-01"]} for i in range(1, 5)}
        out = _truncate_docs_chronological(docs)
        self.assertEqual(next(iter(out)), "d4")
        self.assertLess(len(json.dumps(out)), 62_000)


if __name__ == "__main__":
    unittest.main()
