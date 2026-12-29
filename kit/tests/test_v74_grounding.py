"""v7.3.1, d6: the solver had the right address, but the plan carried one invented while retyping it, and it was sent."""

from __future__ import annotations

import json
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import vnpt_harness
from tests.test_v71_fixes import _shell
from tests.test_v72_fixes import _agent, _governor, _state
from vnpt_harness.control_plane.memory import MemoryAndLivelockPlane
from vnpt_harness.stages import recheck
from vnpt_harness.stages.grounding import _FIND_PY, values_to_check
from vnpt_harness.stages.verifier_gate import GateVerdict

RIGHT = "12 Lê Lợi, phường Bến Nghé, tỉnh An Giang"
WRONG = "99 Hai Bà Trưng, phường Ben Nghe, tỉnh An Giang"
URL = "http://shop.local:8080/admin/orders/A-1/address"


def _change(value: str) -> dict:
    return {"idempotency_key": "k1", "method": "POST", "url": URL, "form": {"ship_address": value}}


class TestGrounding(unittest.IsolatedAsyncioTestCase):
    async def _submit(self, ls, args: dict, missing: list[str] | None = None) -> tuple:
        cmds: list[str] = []

        async def _exec(cmd, timeout_sec=30, **_):
            cmds.append(cmd)
            if cmd.startswith("cat /tmp/work/mutations.json"):
                return _shell(ls.file_text)
            if "_grounding_values" in cmd:
                return _shell(json.dumps({"missing": missing or []}, ensure_ascii=False))
            return _shell('{"ok": true, "ledger_committed_count": 1}')

        gate = SimpleNamespace(verify_batch_plan=AsyncMock(return_value=(GateVerdict("APPROVE"), "x")), last_staged_hashes={})
        env = SimpleNamespace(exec=_exec, upload_file=AsyncMock())
        out = await _agent()._exec_submit_plan_tool(
            env=env, gate=gate, router=SimpleNamespace(), governor=_governor(200.0), memory=MemoryAndLivelockPlane(), ls=ls, args=args
        )
        return out, gate.verify_batch_plan, cmds

    async def test_an_invented_value_is_returned_once_and_then_shown_to_the_reviewer(self) -> None:
        ls = _state()
        ls.seen_text = [f"Đổi địa chỉ sang: {RIGHT}."]
        out, gate, cmds = await self._submit(ls, {"external_mutations": [_change(WRONG)]}, missing=[WRONG])
        self.assertIn("NOT SENT", out.obs)
        self.assertIn(WRONG, out.obs)
        gate.assert_not_called()
        self.assertFalse(any("commit_exec" in c for c in cmds))
        _, gate, _ = await self._submit(ls, {"external_mutations": [_change(WRONG)]}, missing=[WRONG])
        self.assertEqual(gate.call_args.kwargs["unseen_values"], [WRONG])

    async def test_a_value_from_the_data_passes_without_a_file_search(self) -> None:
        ls = _state()
        ls.seen_text = [f"sang:  {RIGHT.upper()}"]
        _, gate, cmds = await self._submit(ls, {"external_mutations": [_change(RIGHT)]})
        gate.assert_called_once()
        self.assertFalse(any("_grounding_values" in c for c in cmds))

    async def test_changes_are_read_from_the_file_the_solver_wrote(self) -> None:
        ls = _state()
        ls.seen_text, ls.file_text = [RIGHT], json.dumps([_change(RIGHT)])
        _, gate, _ = await self._submit(ls, {"external_mutations": [], "mutations_file": "/tmp/work/mutations.json"})
        self.assertEqual(gate.call_args.kwargs["action_plan"]["external_mutations"], [_change(RIGHT)])
        for broken in ("", "{}", "[1]"):
            ls = _state()
            ls.file_text = broken
            out, gate, _ = await self._submit(ls, {"mutations_file": "/tmp/work/mutations.json"})
            self.assertIn("must be a JSON list", out.obs)
            gate.assert_not_called()

    def test_text_the_agent_composes_is_not_checked(self) -> None:
        values = values_to_check([
            {"form": {"reason": "Duyệt theo Điều 5", "ghi_chu": "ok nhé", "sku": "JEAN-29"}, "subject": "Re: lịch", "to": "a@b.vn"},
            {"data": "sku=AO-01&new_sku=AO-02"},
            {"json": {"items": [{"code": "SP-77", "qty": 2}], "note": "tự viết"}},
        ])
        self.assertEqual(values, ["JEAN-29", "a@b.vn", "AO-01", "AO-02", "SP-77"])

    def test_file_search_reads_escaped_json_and_html(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "a.json").write_text(json.dumps({"text": f"sang: {RIGHT}."}), encoding="utf-8")  # \\u escapes
            (Path(td) / "b.html").write_text("<td>C&ocirc;ng ty Sao Mai</td>", encoding="utf-8")
            (Path(td) / "action_plan.json").write_text(json.dumps([WRONG]), encoding="utf-8")
            wanted = Path(td) / "_grounding_values.json"
            wanted.write_text(json.dumps([RIGHT, "Công ty Sao Mai", WRONG]), encoding="utf-8")
            r = subprocess.run([sys.executable, "-c", _FIND_PY, str(wanted), td], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(json.loads(r.stdout)["missing"], [WRONG], r.stderr)
        self.assertEqual(shlex.split(f"python3 -c {shlex.quote(_FIND_PY)}")[2], _FIND_PY)

    def test_recheck_sees_each_kind_of_file(self) -> None:
        # d6 kept orders, tickets and pages in one folder; only the first two files were shown to the second calculation.
        with tempfile.TemporaryDirectory() as td:
            for kind in ("order", "page", "ticket"):
                for i in range(8):
                    (Path(td) / f"{kind}_{i}.json").write_text(f'{{"kind": "{kind}-content"}}', encoding="utf-8")
            r = subprocess.run([sys.executable, "-c", recheck._INDEX_PY, td], capture_output=True, text=True, encoding="utf-8")
        for kind in ("order", "page", "ticket"):
            self.assertIn(f"{kind}-content", r.stdout)

    def test_the_development_copy_is_the_one_under_test(self) -> None:
        self.assertEqual(Path(vnpt_harness.__file__).parents[1], Path(__file__).parents[1])


if __name__ == "__main__":
    unittest.main()
