"""v7.5.0 rerun: a decision button pressed as a reversible step, commits forgotten, page marks that differ, folders left behind."""

from __future__ import annotations

import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from tests.test_v71_fixes import _shell
from vnpt_harness.control_plane.guards import extract_expected_output_dirs
from vnpt_harness.control_plane.memory import MemoryAndLivelockPlane
from vnpt_harness.control_plane.tools import build_base_tools
from vnpt_harness.stages import post_audit, vision_batch
from vnpt_harness.stages.gui_engine import GUIEngine, names_decision_button


class TestDecisionButtons(unittest.IsolatedAsyncioTestCase):
    async def _act(self, clicks_on: list[str]) -> tuple[dict, AsyncMock]:
        eng = GUIEngine.__new__(GUIEngine)
        eng.modal_active, eng.last_screen_hash, eng.visited_transitions = False, "h", set()
        eng.governor = SimpleNamespace(gui_noop_clicks=0)
        eng.execute_ops = AsyncMock(return_value={"ok": True, "diff_pct": 1.0, "screen_hash": "h2"})
        out = await eng.act_reversible(env=SimpleNamespace(), ops=[{"type": "click", "x": 5, "y": 6}], clicks_on=clicks_on)
        return out, eng.execute_ops

    async def test_a_decision_button_is_not_pressed_as_a_reversible_step(self) -> None:
        for label in ("Chấp thuận", "nút Chap thuan", "Không chấp thuận", "button 'Approve'", "Từ chối", "Lưu"):
            out, pressed = await self._act(["row A-1", label])
            self.assertTrue(out.get("blocked"), label)
            pressed.assert_not_awaited()

    async def test_ordinary_controls_still_work(self) -> None:
        labels = ["row PC-1 Nguyễn Quang Huy, Từ chối", "dropdown Mã lý do khi từ chối", "tab Chờ duyệt", "Tìm kiếm", "Lưu Văn Nam ô nhập", "option THIEU_CHUNG_TU"]
        out, pressed = await self._act(labels)
        self.assertTrue(out["ok"], names_decision_button(labels))
        pressed.assert_awaited_once()

    def test_the_agent_must_say_what_it_clicks(self) -> None:
        tool = next(t["function"] for t in build_base_tools(is_gui=True) if t["function"]["name"] == "gui_act_reversible")
        self.assertIn("clicks_on", tool["parameters"]["required"])


class TestRecordsAndFiles(unittest.IsolatedAsyncioTestCase):
    def test_a_recorded_commit_survives_the_agents_own_status(self) -> None:
        memory = MemoryAndLivelockPlane(is_gui=True)
        memory.record_commit("A-1", {"kind": "GUI_CLICK"})
        memory.apply_delta({"items_status": {"A-1": "COMMITTED_VERIFIED", "A-2": "PENDING"}})
        self.assertEqual(memory.state["items_status"], {"A-1": "COMMITTED", "A-2": "PENDING"})

    async def test_the_shown_page_marks_are_the_ones_in_the_saved_file(self) -> None:
        saved: dict[str, str] = {}

        async def _upload(env, path, text, **_):
            saved[path] = text

        reply = SimpleNamespace(content=json.dumps({"pages": [{"idx": 1, "transcript": "TEXT", "needs_pro_review": False}]}))
        env = SimpleNamespace(exec=AsyncMock(side_effect=lambda cmd, timeout_sec=30, **_: _shell(json.dumps({"b64": "eA=="}) if " image " in cmd else "")))
        with patch.object(vision_batch, "upload_text", _upload):
            out = await vision_batch.run_batch_inspect_documents(
                env=env, dispatcher=SimpleNamespace(complete=AsyncMock(return_value=reply)), governor=SimpleNamespace(remaining_sec=lambda: 500.0),
                memory=SimpleNamespace(store_observation=AsyncMock(side_effect=lambda env, text, label: text)), paths=["/d/a.png"], extraction_prompt="all",
            )
        marks = [line for line in out["summary"].splitlines() if "/d/a.png p1" in line]
        self.assertEqual(len(marks), 1)
        self.assertIn(marks[0], next(t for p, t in saved.items() if p.endswith("ocr_all.txt")).splitlines())

    async def test_files_in_a_folder_named_by_the_task_are_saved_at_the_deadline(self) -> None:
        text = "Copy into `/app/output/kept/<path>` and write `/app/output/answer.json`, see /app/output/other/file.txt."
        self.assertEqual(extract_expected_output_dirs(text), ["/app/output/kept/"])
        files = [{"rel": r, "ext": ".pdf", "sha256": r} for r in ("answer.json", "kept/a/1.pdf", "draft/2.pdf")]
        allowed: list[str] = []

        async def _exec(cmd, timeout_sec=30, **_):
            return _shell("EMPTY" if "EMPTY" in cmd else json.dumps({"files": files}) if "staged-inspect" in cmd else '{"promoted": []}')

        async def _upload(env, path, content, **_):
            allowed.extend(json.loads(content))

        with patch.object(post_audit, "upload_text", _upload):
            await post_audit.promote_staged_outputs_if_needed(
                SimpleNamespace(exec=_exec), allow_auto_promote=True, allowed_paths=["/app/output/answer.json", "/app/output/kept/"]
            )
        self.assertEqual(sorted(allowed), ["answer.json", "kept/a/1.pdf"])


if __name__ == "__main__":
    unittest.main()
