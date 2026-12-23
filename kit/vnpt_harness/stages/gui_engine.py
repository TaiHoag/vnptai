"""Stage 4B: Unified GUI engine with decoupled current-frame grounding and inline Stage 5 intercept."""

from __future__ import annotations

import json
import re
import shlex
from typing import Any

from harbor.environments.base import BaseEnvironment

from ..control_plane.dispatcher import ModelDispatcher
from ..control_plane.governor import BudgetAndTimeGovernor
from ..control_plane.memory import MemoryAndLivelockPlane
from .gate import GateVerdict, PreCommitGate

_COMMIT_KEYWORDS = (
    "duyệt",
    "duyet",
    "từ chối",
    "tu choi",
    "xác nhận",
    "xac nhan",
    "lưu",
    "luu",
    "gửi",
    "gui",
    "xóa",
    "xoa",
    "hủy",
    "huy",
    "approve",
    "reject",
    "submit",
    "save",
    "send",
    "delete",
    "confirm",
    "cancel",
)


def is_irreversible(
    *,
    intent_text: str = "",
    matched_label: str = "",
    ops: list[dict[str, Any]] | None = None,
    modal_active: bool = False,
) -> bool:
    """Classify whether a proposed GUI action could trigger an irreversible side effect."""
    combined = f"{intent_text} {matched_label}".lower()
    if any(kw in combined for kw in _COMMIT_KEYWORDS):
        return True
    if modal_active and ops:
        for op in ops:
            kind = str(op.get("action") or op.get("type") or "").lower()
            key = str(op.get("key", "")).lower()
            if kind == "key" and key in ("enter", "return", "space"):
                return True
    return False


def _parse_json_obj(text: str) -> dict[str, Any]:
    s = (text or "").strip()
    m = re.search(r"\{.*\}", s, flags=re.S)
    if m:
        s = m.group(0)
    try:
        loaded = json.loads(s)
        return loaded if isinstance(loaded, dict) else {}
    except json.JSONDecodeError:
        return {}


class GUIEngine:
    """Orchestrates unified gui.local + X11 interaction, decoupled grounding, and Stage 5 hooks."""

    def __init__(
        self,
        *,
        dispatcher: ModelDispatcher,
        governor: BudgetAndTimeGovernor,
        memory: MemoryAndLivelockPlane,
        gate: PreCommitGate,
    ) -> None:
        self.dispatcher = dispatcher
        self.governor = governor
        self.memory = memory
        self.gate = gate
        self.last_screen_hash: str | None = None
        self.last_annotated_b64: str | None = None
        self.last_ocr_boxes: list[dict[str, Any]] = []
        self.visited_transitions: set[tuple[str, str]] = set()

    async def capture(self, env: BaseEnvironment) -> dict[str, Any]:
        res = await env.exec("python3 /tmp/work/gui_driver.py capture", timeout_sec=30)
        data = _parse_json_obj(res.stdout or "")
        if "screen_hash" in data:
            self.last_screen_hash = data["screen_hash"]
            self.last_annotated_b64 = data.get("annotated_b64")
            self.last_ocr_boxes = list(data.get("ocr_boxes") or [])
        return data

    async def crop_zoom(self, env: BaseEnvironment, box: str) -> dict[str, Any]:
        cmd = f"python3 /tmp/work/gui_driver.py crop --box {shlex.quote(box)}"
        res = await env.exec(cmd, timeout_sec=20)
        return _parse_json_obj(res.stdout or "")

    async def ground_target(
        self,
        *,
        env: BaseEnvironment,
        target_description: str,
        use_pro: bool = False,
        crop_box: str | None = None,
    ) -> dict[str, Any]:
        """Decoupled Grounding: fresh history-free call using ONLY the CURRENT frame."""
        if not self.last_annotated_b64:
            await self.capture(env)
        img_b64 = self.last_annotated_b64
        view_note = "full screen (100px coordinate ruler overlaid)"
        if crop_box:
            cropped = await self.crop_zoom(env, crop_box)
            if cropped.get("crop_b64"):
                img_b64 = cropped["crop_b64"]
                view_note = f"1:1 crop of box {crop_box} (ruler shows ABSOLUTE screen coordinates)"

        if not img_b64:
            return {"error": "No screenshot available for grounding."}

        ocr_hint = json.dumps(self.last_ocr_boxes[:40], ensure_ascii=False)
        system_prompt = (
            "You are a precision GUI coordinate grounder. Look ONLY at the attached CURRENT frame "
            "and read exact coordinates from the red (x) and blue (y) ruler overlays. "
            "Return ONLY valid JSON:\n"
            '{"x": int, "y": int, "confidence": float, "matched_label": str, "needs_zoom_box": "x1,y1,x2,y2" | null}'
        )
        # Fresh single-turn message — ZERO prior screenshots or conversation history!
        messages = [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": [
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{img_b64}"},
                    },
                    {
                        "type": "text",
                        "text": (
                            f"View: {view_note}.\n"
                            f"Target element to locate: {target_description}\n"
                            f"Optional OCR SoM candidates: {ocr_hint}"
                        ),
                    },
                ],
            },
        ]
        tier = "v-pro" if use_pro else "v-swift"
        res = await self.dispatcher.complete(
            tier=tier,
            messages=messages,
            reasoning_effort="low" if tier == "v-pro" else None,
            max_tokens=8192 if tier == "v-pro" else 512,
            response_format={"type": "json_object"},
        )
        parsed = _parse_json_obj(res.content)
        parsed["response_id"] = res.response_id
        parsed["grounder_model"] = res.model

        # Optional automatic 1:1 crop-zoom refinement if grounder asks for zoom and budget allows.
        zoom_req = parsed.get("needs_zoom_box")
        if (
            not crop_box
            and isinstance(zoom_req, str)
            and "," in zoom_req
            and self.governor.can_retry_ground()
        ):
            self.governor.consume_ground_retry()
            return await self.ground_target(
                env=env,
                target_description=target_description,
                use_pro=True,
                crop_box=zoom_req,
            )
        return parsed

    async def execute_ops(self, env: BaseEnvironment, ops: list[dict[str, Any]]) -> dict[str, Any]:
        ops_str = json.dumps(ops, ensure_ascii=False)
        cmd = f"python3 /tmp/work/gui_driver.py act --ops-json {shlex.quote(ops_str)}"
        res = await env.exec(cmd, timeout_sec=35)
        data = _parse_json_obj(res.stdout or "")
        if "screen_hash" in data:
            self.last_screen_hash = data["screen_hash"]
            self.last_annotated_b64 = data.get("annotated_b64")
            self.last_ocr_boxes = list(data.get("ocr_boxes") or [])
        return data

    async def act_reversible(
        self,
        *,
        env: BaseEnvironment,
        ops: list[dict[str, Any]],
        intent_text: str = "",
        target_description: str | None = None,
    ) -> dict[str, Any]:
        """Execute reversible GUI ops; auto-grounds if target_description is given and blocks irreversible ops."""
        matched_label = ""
        if target_description:
            grounded = await self.ground_target(env=env, target_description=target_description)
            if "x" not in grounded or "y" not in grounded:
                return {"ok": False, "error": f"Grounding failed: {grounded}"}
            matched_label = str(grounded.get("matched_label", ""))
            # Populate x/y on the first click op lacking coordinates.
            for op in ops:
                if op.get("action") in ("click", "double_click", "right_click") and "x" not in op:
                    op["x"] = int(grounded["x"])
                    op["y"] = int(grounded["y"])
                    break

        if is_irreversible(intent_text=intent_text, matched_label=matched_label, ops=ops):
            return {
                "ok": False,
                "blocked": True,
                "error": (
                    "INTERCEPTED: This action looks irreversible (commit/approve/reject/save/send/delete). "
                    "Use gui_act_commit with item_id, scope_attributes, reason_code, and evidence so Stage 5 can verify it first."
                ),
            }

        prev_hash = self.last_screen_hash or "init"
        sig = json.dumps(ops, sort_keys=True, ensure_ascii=False)
        result = await self.execute_ops(env, ops)
        new_hash = result.get("screen_hash")
        self.visited_transitions.add((prev_hash, sig))

        # Return metadata without dumping massive base64 into text history.
        summary = {
            k: v for k, v in result.items() if k != "annotated_b64"
        }
        if result.get("diff_pct") == 0.0:
            summary["warning"] = "NO VISUAL EFFECT (diff_pct=0.0). Refine coordinates or check window focus."
        if new_hash == prev_hash and (prev_hash, sig) in self.visited_transitions:
            summary["loop_hint"] = "Screen hash unchanged after action."
        return summary

    async def act_commit(
        self,
        *,
        env: BaseEnvironment,
        instruction: str,
        item_id: str,
        target_description: str,
        scope_attributes: dict[str, Any],
        evidence_summary: str,
        reason_code: str | None = None,
        crop_box: str | None = None,
        extra_ops_after_click: list[dict[str, Any]] | None = None,
    ) -> tuple[dict[str, Any], GateVerdict, str]:
        """Inline Stage 5 Pre-Commit Gate hook for irreversible GUI clicks."""
        grounded = await self.ground_target(
            env=env,
            target_description=target_description,
            use_pro=True,
            crop_box=crop_box,
        )
        if "x" not in grounded or "y" not in grounded:
            v = GateVerdict(
                verdict="REJECT",
                failure_layer="GUI_GROUNDING",
                defect=f"Failed to ground target {target_description!r}: {grounded}",
                fix_hint="Provide a clearer target_description or crop_box.",
            )
            return {"ok": False, "error": v.defect}, v, "grounding-failed"

        crop_b64 = None
        if crop_box:
            crp = await self.crop_zoom(env, crop_box)
            crop_b64 = crp.get("crop_b64")
        else:
            gx, gy = int(grounded["x"]), int(grounded["y"])
            auto_box = f"{max(0, gx-140)},{max(0, gy-80)},{gx+140},{gy+80}"
            crp = await self.crop_zoom(env, auto_box)
            crop_b64 = crp.get("crop_b64")

        gui_intent = {
            "item_id": item_id,
            "target_description": target_description,
            "matched_label": grounded.get("matched_label", ""),
            "target_xy": [int(grounded["x"]), int(grounded["y"])],
            "scope_attributes": scope_attributes,
            "reason_code": reason_code,
            "evidence_summary": evidence_summary,
        }
        verdict, critic_resp_id = await self.gate.verify_gui_action(
            env=env,
            instruction=instruction,
            state=self.memory.state,
            gui_intent=gui_intent,
            crop_b64=crop_b64,
        )
        if verdict.verdict != "APPROVE":
            return (
                {
                    "ok": False,
                    "gate_verdict": verdict.model_dump(),
                },
                verdict,
                critic_resp_id,
            )

        ops: list[dict[str, Any]] = [
            {"action": "click", "x": int(grounded["x"]), "y": int(grounded["y"])}
        ]
        if extra_ops_after_click:
            ops.extend(extra_ops_after_click)
        exec_res = await self.execute_ops(env, ops)
        self.memory.record_commit(
            item_id,
            {
                "kind": "GUI_CLICK",
                "target": target_description,
                "xy": [int(grounded["x"]), int(grounded["y"])],
                "reason_code": reason_code,
                "diff_pct": exec_res.get("diff_pct"),
            },
        )
        await self.memory.sync_state_to_container(env)
        summary = {k: v for k, v in exec_res.items() if k != "annotated_b64"}
        summary["ok"] = True
        summary["gate_verdict"] = verdict.model_dump()
        return summary, verdict, critic_resp_id
