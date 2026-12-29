"""v7.4.1 stratified run: approvals a site only asked to confirm, scan pages never read, scripts stopped by their own checks."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from tests.test_v71_fixes import _shell
from vnpt_harness import agent as agent_mod
from vnpt_harness.container_pkg import commit_exec, extract
from vnpt_harness.control_plane.memory import MemoryAndLivelockPlane
from vnpt_harness.stages import vision_batch

STYLE = "<style>" + "body{margin:0}" * 300 + "</style>"


def _confirm_page(sent: dict[str, str], action: str = "/pay/approve", extra: str = "<input type='hidden' name='sure' value='1'>") -> str:
    fields = "".join(f"<input type='hidden' name='{k}' value='{v}'>" for k, v in sent.items())
    return f"<html><head>{STYLE}</head><h1>Check</h1><form method='post' action='{action}'>{fields}{extra}<button>Yes</button></form></html>"


class TestConfirmationStep(unittest.TestCase):
    def _run(self, always_ask: bool = False) -> tuple[dict, list[dict[str, str]]]:
        saved: list[dict[str, str]] = []

        class _Site(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                form = dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode()))
                if "sure" in form and not always_ask:
                    saved.append(form)
                    self.send_response(303)
                    self.send_header("Location", "/pay")
                    self.end_headers()
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(_confirm_page({"id": form["id"]}).encode())

            def log_message(self, *_) -> None:
                pass

        srv = HTTPServer(("127.0.0.1", 0), _Site)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{srv.server_address[1]}/pay/approve"
            return commit_exec._send_http_mutation({"method": "POST", "url": url, "form": {"id": "P-1"}}, ""), saved
        finally:
            srv.shutdown()
            srv.server_close()

    def test_a_change_the_site_asks_to_confirm_is_confirmed_once(self) -> None:
        res, saved = self._run()
        self.assertTrue(res["ok"])
        self.assertIn("confirmed", res)
        self.assertEqual(saved, [{"id": "P-1", "sure": "1"}])

    def test_a_change_that_is_never_accepted_is_not_a_success(self) -> None:
        res, saved = self._run(always_ask=True)
        self.assertFalse(res["ok"])
        self.assertEqual(saved, [])

    def test_only_a_page_that_repeats_exactly_our_change_is_confirmed(self) -> None:
        url, sent = "http://a.local/pay/approve", {"id": "P-1"}
        self.assertEqual(commit_exec.confirmation_form(_confirm_page(sent), url, sent), {"id": "P-1", "sure": "1"})
        for page in (
            _confirm_page({"id": "P-2"}),  # another record
            _confirm_page(sent, action="/pay/delete"),  # another action
            _confirm_page(sent, extra=""),  # an ordinary button that repeats the same change
            _confirm_page(sent, extra="<input name='reason'>"),  # something still has to be filled in
            "<p>Saved</p>",
        ):
            self.assertIsNone(commit_exec.confirmation_form(page, url, sent), page[-200:])

    def test_the_reply_shows_the_text_of_the_page_and_not_its_style(self) -> None:
        self.assertEqual(commit_exec.visible_text(_confirm_page({"id": "P-1"})), "Check Yes")


class TestScanPages(unittest.IsolatedAsyncioTestCase):
    def test_asking_for_page_4_does_not_return_page_1_rendered_earlier(self) -> None:
        def _render(cmd, **_):
            first, last, prefix = int(cmd[cmd.index("-f") + 1]), int(cmd[cmd.index("-l") + 1]), cmd[-1]
            for n in range(first, last + 1):
                Path(f"{prefix}-{n}.png").write_bytes(b"x")

        def _pages(path: Path, pages: str) -> list[dict]:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                extract.cmd_pdf_pages(argparse.Namespace(path=str(path), out_dir=str(root / "out"), pages=pages, dpi=200))
            return json.loads(out.getvalue())["pages"]

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for folder in ("a", "b"):
                (root / folder).mkdir()
                (root / folder / "scan.pdf").write_bytes(b"%PDF")
            with (
                patch.object(extract.shutil, "which", lambda _: "/bin/tool"),
                patch.object(extract.subprocess, "check_output", lambda *a, **k: "Pages: 4\n"),
                patch.object(extract.subprocess, "check_call", _render),
                patch.object(extract, "_png_dimensions", lambda _: (1, 1)),
            ):
                self.assertEqual([p["page"] for p in _pages(root / "a/scan.pdf", "1-3")], [1, 2, 3])
                self.assertEqual([p["page"] for p in _pages(root / "a/scan.pdf", "4-4")], [4])
                same_name = _pages(root / "b/scan.pdf", "4-4")
                self.assertNotEqual(same_name[0]["path"], _pages(root / "a/scan.pdf", "4-4")[0]["path"])

    async def test_the_unread_page_of_a_partly_read_scan_is_read(self) -> None:
        known = {"documents": [{"source": "/d/s.pdf", "page": n, "ok": True, "tier": "v-flash", "extracted": {"transcript": "t"}, "page_count": 4} for n in (1, 2, 3)]}
        asked: list[str] = []

        async def _exec(cmd, timeout_sec=30, **_):
            if "ocr_index.json" in cmd:
                return _shell(json.dumps(known))
            if "pdf-pages" in cmd:
                asked.append(cmd)
                return _shell(json.dumps({"page_count": 4, "pages": [{"page": n, "path": f"/p{n}.png"} for n in (1, 2, 3, 4)]}))
            return _shell(json.dumps({"b64": "eA=="}) if " image " in cmd else "")

        reply = SimpleNamespace(content=json.dumps({"pages": [{"idx": 1, "transcript": "PAGE FOUR", "needs_pro_review": False}]}))
        model = SimpleNamespace(complete=AsyncMock(return_value=reply))
        with patch.object(vision_batch, "upload_text", AsyncMock()):
            out = await vision_batch.run_batch_inspect_documents(
                env=SimpleNamespace(exec=_exec), dispatcher=model, governor=SimpleNamespace(remaining_sec=lambda: 500.0),
                memory=SimpleNamespace(store_observation=AsyncMock(side_effect=lambda env, text, label: text)),
                paths=["/d/s.pdf"], extraction_prompt="all",
            )
        self.assertEqual(model.complete.await_count, 1)
        self.assertEqual(out["index"]["total_pages"], 4)
        self.assertIn("PAGE FOUR", out["summary"])
        self.assertEqual(len(asked), 1)

    def test_unread_pages_are_named(self) -> None:
        docs = [{"source": "a.pdf", "page": 1, "ok": True, "page_count": 3}, {"source": "a.pdf", "page": 2, "ok": False, "page_count": 3}, {"source": "b.png", "page": 1, "ok": True}]
        self.assertEqual(vision_batch.unread_pages(docs), {"a.pdf": [2, 3]})


class TestLostTime(unittest.IsolatedAsyncioTestCase):
    async def test_a_failed_check_in_the_script_does_not_hide_its_result(self) -> None:
        ran: list[str] = []

        async def _exec(cmd, timeout_sec=30, **_):
            ran.append(cmd)
            if "python3 -O" in cmd:
                return _shell("TOTAL 42")
            return _shell("Traceback (most recent call last):\nAssertionError: sum differs", 1)

        ls = agent_mod._LoopState.__new__(agent_mod._LoopState)
        ls.__dict__.update(
            manifest=SimpleNamespace(is_gui=False, input_dirs=["/app/files"]), commit_mode="readonly", input_write_re=None, step_idx=1,
            last_solver_output="", last_solver_path="", solver_started=False, recheck_task=object(), gate_approved=False, missing_page_hits=0,
            note_crash=lambda _: "",
        )
        a = agent_mod.VNPTTrack2Agent.__new__(agent_mod.VNPTTrack2Agent)
        with patch.object(agent_mod.VNPTTrack2Agent, "_fast_e3_check", AsyncMock(return_value=None)):
            out = await a._exec_shell_tool(
                env=SimpleNamespace(exec=_exec), memory=MemoryAndLivelockPlane(), ls=ls, cmd="python3 /tmp/work/solver.py",
                governor=SimpleNamespace(remaining_sec=lambda: 300.0, total_tool_ms=0, guard_block_count=0),
            )
        self.assertIn("TOTAL 42", out.obs)
        self.assertIn("sum differs", out.obs)
        self.assertTrue(ls.solver_started)
        self.assertEqual(sum("python3 -O" in c for c in ran), 1)

    def test_guessing_addresses_is_pointed_out_and_normal_output_is_not(self) -> None:
        ls = SimpleNamespace(missing_page_hits=0)
        note = lambda text: agent_mod._LoopState.note_missing_pages(ls, text)  # noqa: E731
        self.assertEqual(note("404 /a\n404 /b\n404 /c"), "")
        self.assertIn("GUESSED ADDRESSES", note("404 /d\n" * 6))
        self.assertEqual(note("amounts 1.404.000 and 40400, id X404Y"), "")

    def test_what_was_read_on_screen_stays_after_the_screenshot_is_gone(self) -> None:
        memory = MemoryAndLivelockPlane(is_gui=True)
        memory.add_screen_note("P-1: 15.000.000, receipt 9637, not cancelled")
        memory.add_screen_note("P-1: 15.000.000, receipt 9637, not cancelled")
        for n in range(40):
            memory.add_screen_note(f"filler {n} " + "x" * 300)
        self.assertLessEqual(sum(map(len, memory.screen_notes)), 4_000)
        memory.screen_notes = ["P-1: 15.000.000"]
        text = json.dumps(memory.build_messages(system_prompt="s", pinned_task_block="t", raw_history=[]), ensure_ascii=False)
        self.assertEqual(text.count("P-1: 15.000.000"), 1)

    def test_a_helper_script_does_not_silence_the_reminder_to_write_the_solver(self) -> None:
        ls = SimpleNamespace(
            gate_approved=False, solver_started=False, plan_submitted=False, milestones_sent={"solver"}, change_missing=lambda: False,
            manifest=SimpleNamespace(is_gui=False), committed_changes=0,
        )
        governor = SimpleNamespace(elapsed_sec=lambda: 260.0, timeout_sec=600.0)
        self.assertIn("still no", agent_mod.VNPTTrack2Agent._milestone_notice(ls, governor) or "")


if __name__ == "__main__":
    unittest.main()
