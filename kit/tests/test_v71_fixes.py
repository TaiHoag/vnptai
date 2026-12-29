"""Regression tests for faults found in batch b0001 and the v6.6 / v7.0 pilots."""

from __future__ import annotations

import asyncio
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import openai
from harbor.models.agent.context import AgentContext

from vnpt_harness import code_fingerprint
from vnpt_harness.agent import VNPTTrack2Agent, _LoopState
from vnpt_harness.control_plane.budget import BudgetAndTimeGovernor
from vnpt_harness.control_plane.dispatcher import DispatchResult, ModelDispatcher
from vnpt_harness.control_plane.memory import MemoryAndLivelockPlane
from vnpt_harness.control_plane.rate_limiter import PRIVATE, TEAM, RateLimiter, detect_profile
from vnpt_harness.control_plane.router import RouteDecision
from vnpt_harness.stages.gui_engine import GUIEngine
from vnpt_harness.stages.prober import EnvManifest
from vnpt_harness.stages.verifier_gate import GateVerdict, PreCommitGate, unbacked_item_ids
from vnpt_harness.stages.vision_batch import run_batch_inspect_documents

MSGS = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
MODELS = "vnptai-hackathon-2026/v-flash,vnptai-hackathon-2026/v-swift,vnptai-hackathon-2026/v-pro"


class FakeClock:
    def __init__(self, start: float = 1_800_000_000.0) -> None:
        self.start = self.now = start

    def time(self) -> float:
        return self.now

    @property
    def elapsed(self) -> float:
        return self.now - self.start

    async def sleep(self, seconds: float) -> None:
        self.now += max(0.0, seconds)
        await asyncio.get_running_loop().run_in_executor(None, lambda: None)


def _response(model: str = "v-pro", content: str = "ok", prompt: int = 10_000, completion: int = 1_000):
    return SimpleNamespace(
        id="r",
        model=model,
        choices=[SimpleNamespace(message=SimpleNamespace(content=content, reasoning_content=None, tool_calls=[]), finish_reason="stop")],
        usage=SimpleNamespace(prompt_tokens=prompt, completion_tokens=completion, prompt_tokens_details=None),
    )


def _error_429() -> openai.RateLimitError:
    request = httpx.Request("POST", "http://gw/v1/chat/completions")
    return openai.RateLimitError("rate limit exceeded", response=httpx.Response(429, request=request), body=None)


def _dispatcher(clock: FakeClock, create, profile=PRIVATE):
    governor = BudgetAndTimeGovernor(timeout_sec=600.0, clock=clock.time)
    limiter = RateLimiter(profile, clock=clock.time, sleep=clock.sleep, state_path=Path(tempfile.mkdtemp()) / "w.json")
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    disp = ModelDispatcher(
        base_url="http://gw/v1", api_key="k", default_model_id="vnptai-hackathon-2026/v-flash",
        governor=governor, client=client, models_env=MODELS, limiter=limiter,
    )
    return disp, governor


def _result(content: str = "", tool_calls=None) -> DispatchResult:
    calls = tool_calls or []
    raw = {"role": "assistant", "content": content}
    if calls:
        raw["tool_calls"] = [
            {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": json.dumps(c["arguments"])}} for c in calls
        ]
    return DispatchResult(
        content=content, reasoning_content=None, tool_calls=calls, finish_reason="stop", response_id="r", model="v-pro",
        tier="v-pro", prompt_tokens=10, completion_tokens=5, cached_tokens=0, raw_message_dict=raw,
    )


def _shell(stdout: str = "", rc: int = 0):
    return SimpleNamespace(return_code=rc, stdout=stdout, stderr="")


class TestRateLimiter(unittest.IsolatedAsyncioTestCase):
    async def test_never_exceeds_published_limits_in_any_minute(self) -> None:
        for profile, rpm_cap, tpm_cap in ((TEAM, 20, 200_000), (PRIVATE, 30, 300_000)):
            clock = FakeClock()
            launches: list[tuple[float, int]] = []

            async def create(**_):
                launches.append((clock.now, 11_000))
                clock.now += 1.0
                return _response()

            disp, _ = _dispatcher(clock, create, profile)
            for _ in range(80):
                if disp.governor.remaining_sec() < 40:
                    break
                await disp.complete(tier="v-pro", messages=MSGS, reasoning_effort="medium", max_tokens=16384)
            self.assertGreater(len(launches), 30, profile.name)
            for t, _ in launches:
                window = [tok for (x, tok) in launches if t <= x < t + 60.0]
                self.assertLessEqual(len(window), rpm_cap, profile.name)
                self.assertLessEqual(sum(window), tpm_cap, profile.name)

    async def test_open_requests_are_capped_across_models(self) -> None:
        live = peak = 0

        async def create(**kw):
            nonlocal live, peak
            live += 1
            peak = max(peak, live)
            await asyncio.sleep(0.01)
            live -= 1
            return _response(kw["model"], prompt=10, completion=10)

        disp, _ = _dispatcher(FakeClock(), create)
        await asyncio.gather(*(disp.complete(tier=t, messages=MSGS) for t in ("v-pro", "v-swift", "v-flash") for _ in range(6)))
        self.assertLessEqual(peak, 5)
        self.assertGreater(peak, 1)

    async def test_two_processes_share_the_team_window(self) -> None:
        clock = FakeClock()
        path = Path(tempfile.mkdtemp()) / "shared.json"
        a = RateLimiter(TEAM, clock=clock.time, sleep=clock.sleep, state_path=path)
        b = RateLimiter(TEAM, clock=clock.time, sleep=clock.sleep, state_path=path)
        for i in range(TEAM.rpm):
            rid, _ = await (a if i % 2 else b).reserve(100, max_wait=0.0)
            self.assertIsNotNone(rid)
        self.assertIsNone((await a.reserve(100, max_wait=5.0))[0])

    def test_profile_falls_back_to_private_outside_the_kit(self) -> None:
        cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, {"VNPT_RATE_PROFILE": ""}):
            try:
                os.chdir(td)
                self.assertEqual(detect_profile().name, "private")
                Path("track2.json").write_text("{}")
                self.assertEqual(detect_profile().name, "team")
            finally:
                os.chdir(cwd)


class TestGatewayFailures(unittest.IsolatedAsyncioTestCase):
    async def test_three_minute_outage_does_not_end_the_call(self) -> None:
        clock = FakeClock()

        async def create(**_):
            clock.now += 0.5
            if clock.elapsed < 180.0:
                raise _error_429()
            return _response()

        for profile in (PRIVATE, TEAM):
            clock.now = clock.start
            disp, gov = _dispatcher(clock, create, profile)
            with patch("vnpt_harness.control_plane.dispatcher.asyncio.sleep", clock.sleep):
                res = await disp.complete(tier="v-pro", messages=MSGS, reasoning_effort="medium")
            self.assertEqual(res.content, "ok")
            self.assertLess(clock.elapsed, 260.0)
            self.assertGreater(gov.rate_limit_errors, 0)

    async def test_permanent_outage_raises_only_near_the_deadline(self) -> None:
        clock = FakeClock()

        async def create(**_):
            clock.now += 0.5
            raise _error_429()

        disp, gov = _dispatcher(clock, create)
        with patch("vnpt_harness.control_plane.dispatcher.asyncio.sleep", clock.sleep):
            with self.assertRaises(openai.RateLimitError):
                await disp.complete(tier="v-pro", messages=MSGS, reasoning_effort="medium")
        self.assertGreater(clock.elapsed, 540.0)
        self.assertGreater(gov.remaining_sec(), 10.0)

    async def test_503_and_connection_errors_are_retried(self) -> None:
        clock = FakeClock()
        request = httpx.Request("POST", "http://gw/v1/chat/completions")
        failures = [
            openai.InternalServerError("down", response=httpx.Response(503, request=request), body=None),
            openai.APIConnectionError(request=request),
            openai.APITimeoutError(request=request),
        ]

        async def create(**_):
            if failures:
                raise failures.pop(0)
            return _response()

        disp, _ = _dispatcher(clock, create)
        with patch("vnpt_harness.control_plane.dispatcher.asyncio.sleep", clock.sleep):
            self.assertEqual((await disp.complete(tier="v-pro", messages=MSGS)).content, "ok")


class TestAgentAlwaysFinishes(unittest.IsolatedAsyncioTestCase):
    async def _run(self, error: Exception, profile: str) -> dict:
        class Disp:
            tier_collapse_warning = None
            models = {"v-pro": "v-pro"}

            def __init__(self, **_):
                pass

            async def complete(self, **_):
                raise error

        with tempfile.TemporaryDirectory() as td:
            agent = VNPTTrack2Agent(logs_dir=Path(td), model_name="openai/v-pro")
            env = SimpleNamespace(exec=AsyncMock(return_value=_shell("EMPTY")), upload_file=AsyncMock())
            with (
                patch.dict(os.environ, {"VNPT_RATE_PROFILE": profile}),
                patch("vnpt_harness.agent.ModelDispatcher", Disp),
                patch("vnpt_harness.agent.run_prober", AsyncMock(return_value=EnvManifest(topology="BIZ_HTTP"))),
            ):
                await agent.run("Cập nhật giá.", env, AgentContext())
            return json.loads((Path(td) / "trajectory.json").read_text())["final_metrics"]["extra"]

    async def test_private_round_never_raises(self) -> None:
        request = httpx.Request("POST", "http://gw")
        bad = openai.BadRequestError("AI Guard", response=httpx.Response(400, request=request), body=None)
        for error, reason in (
            (_error_429(), "gateway_deadline_finalize"),
            (bad, "request_rejected"),
            (KeyError("harness bug"), "loop_exception"),
        ):
            extra = await self._run(error, "private")
            self.assertEqual(extra["termination_reason"], reason)
            self.assertEqual(extra["completion"], "no_change_made")
            self.assertEqual(extra["rollout_config"]["code_sha"], code_fingerprint())

    async def test_public_round_still_uses_free_reruns(self) -> None:
        with self.assertRaises(openai.RateLimitError):
            await self._run(_error_429(), "team")

    def test_milestones_fire_once_and_stop_after_approval(self) -> None:
        now = [0.0]
        gov = BudgetAndTimeGovernor(clock=lambda: now[0])
        gov.start_ts = 0.0
        ls = _LoopState(
            instruction="x", manifest=EnvManifest(topology="CLI_DATA"), route=RouteDecision(),
            input_write_re=re.compile("(?!)"), case_verify_checks=[],
        )
        self.assertIsNone(VNPTTrack2Agent._milestone_notice(ls, gov))
        now[0] = 185.0
        self.assertIn("solver.py", VNPTTrack2Agent._milestone_notice(ls, gov) or "")
        self.assertIsNone(VNPTTrack2Agent._milestone_notice(ls, gov))
        now[0] = 295.0
        self.assertIn("submit_action_plan", VNPTTrack2Agent._milestone_notice(ls, gov) or "")
        ls.milestones_sent.clear()
        ls.gate_approved = True
        self.assertIsNone(VNPTTrack2Agent._milestone_notice(ls, gov))


class TestGuiHonesty(unittest.IsolatedAsyncioTestCase):
    def _env(self, answer: str = '{"da_duyet": ["PC-4442"], "tu_choi": {"PC-4441": "VUOT_HAN_MUC"}}'):
        async def _exec(cmd, timeout_sec=30, **_):
            if "--inputs-only" in cmd:
                return _shell('{"input_intact_ok": true, "issues": []}')
            if "staged-inspect" in cmd:
                return _shell(json.dumps({"files": [{"rel": "answer.json", "preview": answer, "size": len(answer)}], "issues": []}))
            return _shell("")

        return SimpleNamespace(exec=_exec, upload_file=AsyncMock())

    async def _verdict(self, state: dict, elapsed: float = 300.0):
        now = [0.0]
        gov = BudgetAndTimeGovernor(clock=lambda: now[0])
        now[0] = elapsed
        return await PreCommitGate(SimpleNamespace(), gov).verify_batch_plan(
            env=self._env(), instruction="Duyệt phiếu chi, ghi `/app/output/answer.json`.", state=state,
            action_plan={"outputs": ["answer.json"]}, is_gui=True, require_critic=False,
        )

    async def test_report_without_any_click_is_rejected(self) -> None:
        # v7 pilot, d1.duyet-phieu-chi-gui.s0104: report filed, nothing clicked, gate said APPROVE.
        verdict, cid = await self._verdict({})
        self.assertEqual((verdict.verdict, cid), ("REJECT", "symbolic-gui-no-commits"))

    async def test_report_naming_uncommitted_items_is_rejected(self) -> None:
        state = {"items_status": {"PC-4442": "COMMITTED"}}
        verdict, cid = await self._verdict(state)
        self.assertEqual((verdict.verdict, cid), ("REJECT", "symbolic-gui-unbacked-report"))
        self.assertIn("PC-4441", verdict.defect)
        state["items_status"]["PC-4441"] = "COMMITTED"
        verdict, cid = await self._verdict(state)
        self.assertEqual((verdict.verdict, cid), ("APPROVE", "symbolic-gui-verified"))

    async def test_out_of_time_report_is_labelled_unconfirmed(self) -> None:
        verdict, cid = await self._verdict({}, elapsed=560.0)
        self.assertEqual((verdict.verdict, cid), ("APPROVE", "symbolic-gui-unconfirmed"))

    def test_other_code_families_are_ignored(self) -> None:
        files = [{"rel": "answer.json", "preview": '{"de_xuat": "NCC-301", "don": "NP-100"}'}]
        self.assertEqual(unbacked_item_ids(files, ["NP-100"], {}), [])
        self.assertEqual(unbacked_item_ids(files, ["don_1_ho_thanh_hoa"], {}), [])

    def _engine(self, states: list[dict]):
        replies = iter(states)

        async def complete(**_):
            return _result(json.dumps(next(replies)))

        disp = SimpleNamespace(complete=complete)
        gov = BudgetAndTimeGovernor()
        mem = MemoryAndLivelockPlane(is_gui=True)
        eng = GUIEngine(dispatcher=disp, governor=gov, memory=mem, gate=PreCommitGate(disp, gov))
        eng.last_annotated_b64 = "AAAA"
        eng.crop_zoom = AsyncMock(return_value={"crop_b64": "AAAA"})
        eng.gate.verify_gui_action = AsyncMock(return_value=(GateVerdict(verdict="APPROVE"), "c"))
        eng.execute_ops = AsyncMock(return_value={"diff_pct": 5.0, "screen_hash": "h", "annotated_b64": "BBBB"})
        return eng, mem

    async def _commit(self, eng, **kw):
        res, _, _ = await eng.act_commit(
            env=self._env(), instruction="x", item_id="PC-4441", target_description="Không duyệt", scope_attributes={},
            evidence_summary="e", x=244, y=396, **kw,
        )
        return res

    async def test_confirmation_dialog_is_completed(self) -> None:
        # v6.6 pilot: the first click only opened a dialog, was recorded as done, and the confirm click was then refused.
        eng, mem = self._engine([{"state": "NEEDS_CONFIRM", "confirm_xy": [700, 420]}, {"state": "DONE", "seen": "Đã từ chối"}])
        res = await self._commit(eng)
        self.assertTrue(res["ok"])
        self.assertEqual(res["confirm_clicks"], [[700, 420]])
        self.assertEqual(mem.state["items_status"]["PC-4441"], "COMMITTED")

    async def test_missing_reason_keeps_the_item_open_and_retryable(self) -> None:
        eng, mem = self._engine([{"state": "NEEDS_INPUT", "seen": "Chọn mã lý do"}, {"state": "DONE"}])
        res = await self._commit(eng)
        self.assertFalse(res["ok"])
        self.assertIn("SAME item_id", res["next_step"])
        self.assertNotEqual(mem.state["items_status"]["PC-4441"], "COMMITTED")
        self.assertEqual(mem.state["commits"], [])
        self.assertTrue((await self._commit(eng))["ok"])

    async def test_duplicate_is_blocked_only_after_a_finished_commit(self) -> None:
        gate = PreCommitGate(SimpleNamespace(complete=AsyncMock(return_value=_result('{"verdict": "APPROVE"}'))), BudgetAndTimeGovernor())
        for status, extra, expected in (
            ("CLICKED_AWAITING_CONFIRMATION", {}, "APPROVE"),
            ("COMMITTED", {}, "REJECT"),
            ("COMMITTED", {"recommit": True}, "APPROVE"),
        ):
            verdict, _ = await gate.verify_gui_action(
                env=self._env(), instruction="x", state={"items_status": {"PC-1": status}}, gui_intent={"item_id": "PC-1", **extra}
            )
            self.assertEqual(verdict.verdict, expected, status)


class TestBatchReading(unittest.IsolatedAsyncioTestCase):
    async def test_every_page_is_read_with_few_requests(self) -> None:
        # Before: 15+ PDFs were silently cut to 2 pages each, and every page used its own request.
        uploads: dict[str, str] = {}
        calls = 0

        async def _exec(cmd, timeout_sec=30, **_):
            if "pdf-pages" in cmd:
                return _shell(json.dumps({"pages": [{"page": i, "path": f"/p{i}.png"} for i in (1, 2, 3)]}))
            if "extract.py image" in cmd:
                return _shell('{"b64": "AAAA"}')
            if "ocr_index.json" in cmd:
                return _shell(uploads.get("/tmp/work/ocr_index.json", ""))
            return _shell("")

        async def complete(**kw):
            nonlocal calls
            calls += 1
            labels = [p["text"] for p in kw["messages"][1]["content"] if p["type"] == "text" and p["text"].startswith("idx=")]
            pages = [{"idx": i, "transcript": f"line of {lab}"} for i, lab in enumerate(labels, 1)]
            return _result(json.dumps({"pages": pages[:-1] if calls == 1 else pages}))

        async def _upload(_env, path, text, **_):
            uploads[path] = text

        async def read():
            return await run_batch_inspect_documents(
                env=SimpleNamespace(exec=_exec), dispatcher=SimpleNamespace(complete=complete), governor=BudgetAndTimeGovernor(),
                memory=MemoryAndLivelockPlane(), paths=[f"/app/chia_se/t{i}.pdf" for i in range(15)], extraction_prompt="IDs",
            )

        with patch("vnpt_harness.stages.vision_batch.upload_text", _upload), patch("vnpt_harness.control_plane.memory.upload_text", _upload):
            out = await read()
            first_calls = calls
            again = await read()
        self.assertEqual(out["index"]["ok_pages"], 45)
        self.assertEqual(first_calls, 12 + 1)  # 12 groups of 4, plus one page the first reply dropped
        self.assertEqual(uploads["/tmp/work/extracted/ocr_all.txt"].count("line of"), 45)
        self.assertEqual(calls, first_calls, "pages already read must not be sent again")
        self.assertIn("already_read=45", again["summary"])


class TestOutputPromotion(unittest.IsolatedAsyncioTestCase):
    async def test_existing_output_is_kept_and_missing_files_are_added(self) -> None:
        # "EMPTY" is a substring of "NONEMPTY", so a full folder used to be treated as empty and overwritten.
        from vnpt_harness.stages.post_audit import promote_staged_outputs_if_needed

        allowed: list = []

        async def _exec(cmd, timeout_sec=30, **_):
            if "/app/output" in cmd and "rglob" in cmd:
                return _shell('["answer.json"]')
            if "staged-inspect" in cmd:
                files = [{"rel": r, "ext": Path(r).suffix, "sha256": r, "size": 9} for r in ("answer.json", "data.csv")]
                return _shell(json.dumps({"files": files}))
            if "promote-staged" in cmd:
                return _shell(json.dumps({"promoted": [{"rel": r} for r in allowed]}))
            return _shell("")

        async def _upload(_env, path, text, **_):
            allowed.extend(json.loads(text))

        with patch("vnpt_harness.stages.post_audit.upload_text", _upload):
            out = await promote_staged_outputs_if_needed(SimpleNamespace(exec=_exec), allow_auto_promote=True)
        self.assertEqual([f["rel"] for f in out], ["data.csv"])

    async def test_finish_is_allowed_when_output_exists(self) -> None:
        agent = VNPTTrack2Agent(logs_dir="/tmp/vnpt_v71_logs", model_name="openai/v-pro")
        for stdout, blocked in (("NONEMPTY", False), ("EMPTY\n", True)):
            ls = _LoopState(
                instruction="x", manifest=EnvManifest(topology="CLI_DATA"), route=RouteDecision(),
                input_write_re=re.compile("(?!)"), case_verify_checks=[],
            )
            env = SimpleNamespace(exec=AsyncMock(return_value=_shell(stdout)))
            msg = await agent._check_finish_allowed(env=env, memory=MemoryAndLivelockPlane(), governor=BudgetAndTimeGovernor(), ls=ls)
            self.assertEqual(msg is not None, blocked)


class TestSiteDigest(unittest.TestCase):
    def test_digest_collects_lists_details_mail_and_files(self) -> None:
        import sys

        pkg = str(Path(__file__).resolve().parent.parent / "vnpt_harness" / "container_pkg")
        if pkg not in sys.path:
            sys.path.insert(0, pkg)
        import probe
        import time

        base = "http://shop.local:8080"
        list_html = (
            "<table><tr><th>Số phiếu</th><th>Tiền</th><th></th></tr>"
            f"<tr><td><a href='{base}/phieu/xem?ma=PC-1'>PC-1</a></td><td>100</td><td><a href='{base}/phieu/xoa?ma=PC-1'>x</a></td></tr></table>"
        )
        fetched: list[str] = []

        def fake_get(url, **_):
            fetched.append(url)
            return {"ok": True, "body": "<p>Người đề nghị: Hà</p><a href='/tep/HD.xml'>HD.xml</a>"}

        def fake_file(url, out, **_):
            Path(out).parent.mkdir(parents=True, exist_ok=True)
            Path(out).write_text("<x/>")
            return {"ok": True}

        with tempfile.TemporaryDirectory() as td:
            save = Path(td)
            page = {"url": f"{base}/phieu", "title": "Phiếu", **probe.parse_html_structured(list_html, base_url=base)}
            (save / "nav_00.json").write_text(json.dumps(page), encoding="utf-8")
            (save / "mail_inbox.json").write_text(json.dumps({"messages": [{"id": "M-1", "title": "Hỏi", "text": "Nội dung", "attachments": []}]}))
            with patch.object(probe, "http_get", fake_get), patch.object(probe, "fetch_file", fake_file):
                out = probe._build_site_digest(save_dir=save, cookie_str="", secrets=[], deadline=time.monotonic() + 5)
            for expected in ("PC-1 | 100", "Người đề nghị: Hà", "MAIL M-1", "HD.xml ->"):
                self.assertIn(expected, out["text"])
            self.assertEqual(fetched, [f"{base}/phieu/xem?ma=PC-1"], "links that change data must never be opened")


if __name__ == "__main__":
    unittest.main()
