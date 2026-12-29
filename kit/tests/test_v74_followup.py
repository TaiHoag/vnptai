"""v7.3.1 stratified run: an order stayed empty because later changes were refused, and a right plan was rejected on made-up numbers."""

from __future__ import annotations

import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from tests.test_v71_fixes import _shell
from tests.test_v72_fixes import _agent, _governor, _state
from vnpt_harness.control_plane.memory import MemoryAndLivelockPlane
from vnpt_harness.stages.grounding import new_changes, numbers_not_shown
from vnpt_harness.stages.verifier_gate import GateVerdict, PreCommitGate, _shown

BASE = "http://shop.local:8080/orders"
CREATE = {"idempotency_key": "a", "method": "POST", "url": BASE, "form": {"customer": "KH-1001"}}
LINE = {"idempotency_key": "a", "method": "POST", "url": f"{BASE}/X-1/items", "form": {"sku": "SKU-77", "qty": "3"}}


class TestFollowUp(unittest.IsolatedAsyncioTestCase):
    async def _submit(self, ls, changes: list[dict], verdict: str = "APPROVE") -> tuple:
        plans: list[dict] = []

        async def _exec(cmd, timeout_sec=30, **_):
            return _shell('{"ok": true, "ledger_committed_count": 1}')

        async def _verify(**kw):
            plans.append(kw["action_plan"])
            return GateVerdict(verdict, defect="wrong quantity"), "x"

        gate = SimpleNamespace(verify_batch_plan=_verify, last_staged_hashes={"answer.json": "h"})
        out = await _agent()._exec_submit_plan_tool(
            env=SimpleNamespace(exec=_exec, upload_file=AsyncMock()), gate=gate, router=SimpleNamespace(), governor=_governor(200.0),
            memory=MemoryAndLivelockPlane(), ls=ls, args={"external_mutations": changes, "outputs": []},
        )
        return out, plans

    def _ls(self):
        ls = _state()
        ls.seen_text = ["KH-1001 SKU-77"]
        return ls

    async def test_lines_can_be_added_after_the_order_exists(self) -> None:
        ls = self._ls()
        await self._submit(ls, [CREATE])
        out, plans = await self._submit(ls, [CREATE, LINE])
        self.assertIn("COMMIT SUCCEEDED", out.obs)
        self.assertEqual([m["url"] for m in plans[0]["external_mutations"]], [LINE["url"]])
        self.assertNotEqual(plans[0]["external_mutations"][0]["idempotency_key"], "a")
        self.assertEqual(plans[0]["already_sent"], [CREATE])
        self.assertEqual(ls.commit_mode, "readonly")

    async def test_a_repeat_is_never_sent(self) -> None:
        ls = self._ls()
        await self._submit(ls, [CREATE])
        out, plans = await self._submit(ls, [{**CREATE, "idempotency_key": "other"}])
        self.assertEqual(plans, [])
        self.assertIn("no new change", out.obs)

    async def test_a_refused_addition_leaves_the_first_plan_valid(self) -> None:
        ls = self._ls()
        await self._submit(ls, [CREATE])
        out, _ = await self._submit(ls, [LINE], verdict="REJECT")
        self.assertIn("NOT SENT", out.obs)
        self.assertTrue(ls.gate_approved)
        self.assertEqual((ls.rejected_staged_hashes, ls.commit_mode, ls.sent_changes), ({}, "readonly", [CREATE]))

    def test_new_changes_keeps_unrelated_keys(self) -> None:
        other = {**LINE, "idempotency_key": "b"}
        self.assertEqual(new_changes([other, "junk"], [CREATE]), [other])


class TestReviewerNumbers(unittest.IsolatedAsyncioTestCase):
    def test_a_cut_is_marked_and_short_text_is_untouched(self) -> None:
        self.assertEqual(_shown("print(1)", 100), "print(1)")
        cut = _shown("é" * 50, 100)  # the file is read by bytes, so the limit counts bytes
        self.assertTrue(cut.startswith("é" * 50) and "cut here only for this review" in cut)

    def test_numbers_match_whatever_the_separator(self) -> None:
        shown = '"price": 2300000, "total": "13.800.000", "x": 13490000.0, "id": "0000802"'
        self.assertEqual(numbers_not_shown("2,300,000 and 13,800,000, voucher 13,490,000, clause 4, 0000802", shown), [])
        self.assertEqual(numbers_not_shown("XML says 2,248,333", shown), ["2,248,333"])

    async def _review(self, replies: list, remaining: float = 90.0) -> tuple:
        dispatcher = SimpleNamespace(complete=AsyncMock(side_effect=replies))
        gate = PreCommitGate.__new__(PreCommitGate)
        gate.dispatcher, gate.governor = dispatcher, SimpleNamespace(remaining_sec=lambda: remaining)
        info = {"files": [{"rel": "answer.json", "preview": "13490000"}], "issues": []}
        mod = "vnpt_harness.stages.verifier_gate."
        with (
            patch.object(gate, "check_inputs_intact", AsyncMock(return_value=None)),
            patch.object(gate, "_inspect_staged_deliverables", AsyncMock(return_value=(info, None))),
            patch.object(gate, "_audit_staged_xlsx", AsyncMock(return_value=[])),
            patch.object(gate, "_load_text_preview", AsyncMock(return_value="")),
            patch(mod + "load_policy_docs", AsyncMock(return_value=([], None))),
            patch(mod + "_detect_sanity_warnings", AsyncMock(return_value=[])),
        ):
            v, _ = await gate.verify_batch_plan(env=None, instruction="Duyệt phiếu.", state={}, action_plan={"external_mutations": [LINE]})
        return v, dispatcher.complete

    @staticmethod
    def _reply(verdict: str, defect: str = "") -> SimpleNamespace:
        body = {"verdict": verdict, "failure_layer": "POLICY_SOLVER" if defect else "NONE", "defect": defect, "fix_hint": ""}
        return SimpleNamespace(content=json.dumps(body), response_id="r")

    async def test_a_rejection_on_an_unseen_number_is_asked_again(self) -> None:
        v, calls = await self._review([self._reply("REJECT", "XML price is 2,248,333"), self._reply("APPROVE")])
        self.assertEqual((v.verdict, calls.await_count), ("APPROVE", 2))
        self.assertIn("2,248,333", calls.await_args.kwargs["messages"][-1]["content"])

    async def test_a_grounded_rejection_stands_and_errors_never_approve(self) -> None:
        v, calls = await self._review([self._reply("REJECT", "13,490,000 breaks clause 4")])
        self.assertEqual((v.verdict, calls.await_count), ("REJECT", 1))
        v, _ = await self._review([self._reply("REJECT", "says 2,248,333"), RuntimeError("gateway")])
        self.assertEqual(v.verdict, "REJECT")
        v, calls = await self._review([self._reply("REJECT", "says 2,248,333")], remaining=30.0)
        self.assertEqual((v.verdict, calls.await_count), ("REJECT", 1))


if __name__ == "__main__":
    unittest.main()
