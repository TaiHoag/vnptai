"""v7.3.1 stratified run: two screen tasks stalled until the limit, and a wrong amount was approved without the raw record."""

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

import openai

import vnpt_harness
from tests.test_v71_fixes import _shell
from vnpt_harness.control_plane import container_io
from vnpt_harness.control_plane.dispatcher import ModelDispatcher
from vnpt_harness.stages.gui_engine import GUIEngine
from vnpt_harness.stages.source_records import _COLLECT_PY, record_ids, source_records
from vnpt_harness.stages.verifier_gate import PreCommitGate

SLIP = "GIẤY ĐỀ NGHỊ\nSố: {n}\n 3 Vé đi lại 2.190.000 Vé điện tử số 737113\n 4 Taxi 180.000 Không có hóa đơn"


class TestStalls(unittest.IsolatedAsyncioTestCase):
    async def test_a_screen_action_that_never_returns_is_given_up(self) -> None:
        async def _exec(cmd, timeout_sec=30, **_):
            if cmd != "true":
                await asyncio.sleep(3600)
            return _shell("")

        with patch.object(container_io, "_HOST_GRACE_SEC", 0.05), patch.object(container_io, "_exec_watched", _short(container_io._exec_watched)):
            out = await asyncio.wait_for(
                GUIEngine.__new__(GUIEngine).execute_ops(SimpleNamespace(exec=_exec), [{"action": "click", "x": 1, "y": 2}]), timeout=5
            )
        self.assertFalse(out["ok"])
        self.assertIn("MAY already", out["error"])

    def test_no_docker_call_skips_the_watchdog(self) -> None:
        root = Path(vnpt_harness.__file__).parent
        found = [p.name for p in root.rglob("*.py") if p.name != "container_io.py" and "env.exec(" in p.read_text(encoding="utf-8")]
        self.assertEqual(found, [])

    async def test_a_model_call_has_a_limit_on_its_total_time(self) -> None:
        async def _never(**_):
            await asyncio.sleep(3600)

        d = ModelDispatcher.__new__(ModelDispatcher)
        d.base_url = "http://gateway.local/v1"
        d._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=_never)))
        with self.assertRaises(openai.APITimeoutError):
            await asyncio.wait_for(d._create({"timeout": -1.95}), timeout=5)

    async def test_a_click_check_is_not_started_without_time(self) -> None:
        gate = PreCommitGate.__new__(PreCommitGate)
        gate.governor = SimpleNamespace(remaining_sec=lambda: 12.0, can_call_gui_critic=lambda: True, consume_gui_critic_call=lambda: None)
        gate.dispatcher = SimpleNamespace(complete=AsyncMock())
        with (
            patch.object(gate, "check_inputs_intact", AsyncMock(return_value=None)),
            patch.object(gate, "_load_text_preview", AsyncMock(return_value="")),
            patch("vnpt_harness.stages.verifier_gate.load_policy_docs", AsyncMock(return_value=({}, None))),
        ):
            v, cid = await gate.verify_gui_action(env=None, instruction="Duyệt.", state={}, gui_intent={"item_id": "X-10"})
        self.assertEqual((v.verdict, cid), ("REJECT", "budget-gui-critic-time"))
        gate.dispatcher.complete.assert_not_called()


def _short(real):
    async def _run(env, command, timeout_sec):
        return await real(env, command, 0)

    return _run


class TestSourceRecords(unittest.IsolatedAsyncioTestCase):
    def test_ids_come_from_the_url_first(self) -> None:
        muts = [{"url": "http://e/admin/slips/AB-6278/ok", "form": {"approved_amount": "2900000", "ref": "ZZ-11"}}, "junk"]
        self.assertEqual(record_ids(muts), ["AB-6278", "ZZ-11"])

    def test_the_raw_text_of_each_record_is_collected_without_the_solver_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "att_6278.txt").write_text(SLIP.format(n="AB-6278"), encoding="utf-8")
            (root / "page.html").write_text("<p>AB-6278</p><script>var x</script><b>Ph&oacute; ph&ograve;ng</b>", encoding="utf-8")
            (root / "list.csv").write_text("\n".join(f"AB-{n};row {n}" for n in range(6000, 6999)), encoding="utf-8")
            (root / "other.txt").write_text("AB-62780 only", encoding="utf-8")
            (root / "solver.py").write_text("# AB-6278 no receipt", encoding="utf-8")
            (root / "mutations.json").write_text('["AB-6278"]', encoding="utf-8")
            run = subprocess.run(
                [sys.executable, "-c", _COLLECT_PY, json.dumps(["AB-6278"]), tmp], capture_output=True, env={"PYTHONIOENCODING": "utf-8"}
            )
            recs = json.loads(run.stdout.decode("utf-8"))["records"]
        by_name = {Path(r["file"]).name: r["text"] for r in recs}
        self.assertEqual(set(by_name), {"att_6278.txt", "page.html", "list.csv"})
        self.assertIn("Vé điện tử số 737113", by_name["att_6278.txt"])
        self.assertIn("Phó phòng", by_name["page.html"])
        self.assertLess(len(by_name["list.csv"]), 1000)

    async def test_a_failed_collection_never_blocks_the_review(self) -> None:
        env = SimpleNamespace(exec=AsyncMock(side_effect=OSError("gone")))
        self.assertEqual(await source_records(env, [{"url": "http://e/AB-6278"}], []), [])


if __name__ == "__main__":
    unittest.main()
