"""Stage 3 (v6.0): Rebuilt Visual-Action GUI Engine (GUI_HTTP + GUI_X11).

Key v6 upgrades:
- Direct `v-pro` (`medium`) visual grounding with crisp 50/100px coordinate rulers (no noisy blob overlays).
- Supports exact `(x, y)` directly in `gui_act_commit` (avoiding redundant grounder round-trips) while
  drawing a 1:1 crosshair crop for pre-click target & scope verification.
- Batched reversible macros (`act_reversible`) for form fills, tab switches, scrolling, and row navigation.
- Automatically syncs `gui_scope_manifest` status to `COMMITTED_VERIFIED` ONLY when post-click `diff_pct > 0`.
"""

from __future__ import annotations

import json
import shlex
from typing import Any

from harbor.environments.base import BaseEnvironment

from ..control_plane.budget import BudgetAndTimeGovernor
from ..control_plane.dispatcher import ModelDispatcher
from ..control_plane.memory import MemoryAndLivelockPlane
from ._json_utils import extract_first_json_object
from .verifier_gate import GateVerdict, PreCommitGate

_IRREVERSIBLE_VERBS = (
    "approve",
    "reject",
    "submit",
    "save",
    "send",
    "delete",
    "confirm",
    "cancel",
    "commit",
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
)

_REVERSIBLE_HINTS = (
    "dropdown",
    "combobox",
    "listbox",
    "select",
    "search",
    "filter",
    "tab",
    "scroll",
    "open ",
    "mở ",
    "tìm ",
    "lọc ",
    "cuộn",
    "chọn dòng",
    "chọn mục",
    "ô chọn",
    "ô nhập",
    "nhập ",
    "điền ",
    "xem chi tiết",
    "next page",
    "prev page",
    "trang sau",
    "trang trước",
    "zoom",
    "xóa ô",
    "xóa sạch ô",
    "xóa nội dung",
    "xóa chữ",
    "xoa o",
    "xoa noi dung",
    "clear input",
    "clear field",
    "backspace",
    "shift+home",
)

_SUBMIT_KEYS = ("enter", "return", "space")


def is_irreversible(
    *,
    intent_text: str = "",
    matched_label: str = "",
    ops: list[dict[str, Any]] | None = None,
    modal_active: bool = False,
    box_kind: str = "",
    box_color: str = "",
) -> bool:
    """Classify whether a proposed GUI action may trigger an irreversible state mutation."""
    _ = box_color
    label_low = (matched_label or "").strip().lower()
    intent_low = (intent_text or "").strip().lower()

    if modal_active and ops:
        for op in ops:
            kind = str(op.get("action") or op.get("type") or op.get("op") or "").lower()
            key = str(op.get("key", "")).lower()
            keys = [str(k).lower() for k in (op.get("keys") or [])]
            if kind == "key" and (key in _SUBMIT_KEYS or any(k in _SUBMIT_KEYS for k in keys)):
                return True

    if box_kind == "button" and any(v in f"{intent_low} {label_low}" for v in _IRREVERSIBLE_VERBS):
        return True

    if box_kind in ("control", "row"):
        return False

    if intent_low and any(h in intent_low for h in _REVERSIBLE_HINTS):
        return False

    # Pure text-input editing batches (focus click + BackSpace/Delete/End/Home/Shift+Home/Tab/type)
    # are reversible field edits, NEVER irreversible record deletions.
    if ops and not modal_active:
        _EDIT_KEYS = frozenset({"backspace", "delete", "del", "end", "home", "shift+home", "shift+end", "ctrl+a", "tab", "left", "right"})
        has_edit_op = any(
            str(op.get("action") or op.get("type") or op.get("op") or "").lower() == "type"
            or (
                str(op.get("action") or op.get("type") or op.get("op") or "").lower() == "key"
                and str(op.get("key", "")).lower() in _EDIT_KEYS
            )
            for op in ops
        )
        all_safe_edit = all(
            str(op.get("action") or op.get("type") or op.get("op") or "").lower() in ("type", "click", "double_click", "wait")
            or (
                str(op.get("action") or op.get("type") or op.get("op") or "").lower() == "key"
                and str(op.get("key", "")).lower() in _EDIT_KEYS
            )
            for op in ops
        )
        if has_edit_op and all_safe_edit:
            return False

    if label_low and any(v in label_low for v in _IRREVERSIBLE_VERBS):
        return True

    if intent_low and any(v in intent_low for v in _IRREVERSIBLE_VERBS):
        return True

    return False


def _parse_json_obj(text: str) -> dict[str, Any]:
    return extract_first_json_object(text) or {}


class GUIEngine:
    """Orchestrates unified GUI_HTTP / GUI_X11 actions with ruler-guided `v-pro` grounding and verification."""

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
        self.last_ui_boxes: list[dict[str, Any]] = []
        self.last_size: tuple[int, int] = (1280, 720)
        self.modal_active: bool = False
        self.visited_transitions: set[tuple[str, str]] = set()

    def _update_cached_frame(self, data: dict[str, Any]) -> None:
        if "screen_hash" in data:
            self.last_screen_hash = data["screen_hash"]
        if data.get("annotated_b64"):
            self.last_annotated_b64 = data["annotated_b64"]
        if "ui_boxes" in data:
            self.last_ui_boxes = list(data.get("ui_boxes") or [])
        w = int(data.get("width") or 0)
        h = int(data.get("height") or 0)
        if w > 0 and h > 0:
            self.last_size = (w, h)
        if "modal_active" in data:
            self.modal_active = bool(data.get("modal_active"))

    def resolve_box_id(self, box_id: int | None) -> dict[str, Any] | None:
        if box_id is None:
            return None
        try:
            bid = int(box_id)
        except (TypeError, ValueError):
            return None
        for b in self.last_ui_boxes:
            if isinstance(b, dict) and int(b.get("id", -1)) == bid:
                return b
        return None

    async def capture(self, env: BaseEnvironment, *, rotate_deg: int = 0) -> dict[str, Any]:
        cmd = "python3 /tmp/work/gui_driver.py capture"
        if rotate_deg:
            cmd += f" --rotate-deg {int(rotate_deg)}"
        res = await env.exec(cmd, timeout_sec=30)
        data = _parse_json_obj(res.stdout or "")
        if not data:
            return {
                "error": (
                    f"gui_driver capture failed: rc={res.return_code} "
                    f"stderr={(res.stderr or '')[:300]} stdout={(res.stdout or '')[:300]}"
                )
            }
        self._update_cached_frame(data)
        return data

    async def capture_sweep(
        self,
        env: BaseEnvironment,
        *,
        steps: int = 4,
        key: str = "pagedown",
        scroll_dy: int = 0,
        x: int | None = None,
        y: int | None = None,
        rotate_deg: int = 0,
    ) -> dict[str, Any]:
        """Capture 1..6 sequential paged/scrolled frames in a single container call."""
        cmd = (
            f"python3 /tmp/work/gui_driver.py sweep --steps {max(1, min(6, int(steps or 4)))} "
            f"--key {shlex.quote(str(key or 'pagedown'))} --scroll-dy {int(scroll_dy or 0)} "
            f"--rotate-deg {int(rotate_deg or 0)}"
        )
        if x is not None and y is not None:
            cmd += f" --x {int(x)} --y {int(y)}"
        res = await env.exec(cmd, timeout_sec=60)
        data = _parse_json_obj(res.stdout or "")
        if not data or not data.get("frames"):
            return {
                "ok": False,
                "error": (
                    f"gui_driver sweep failed: rc={res.return_code} "
                    f"stderr={(res.stderr or '')[:300]} stdout={(res.stdout or '')[:300]}"
                ),
                "frames": [],
            }
        last_frame = data["frames"][-1]
        if isinstance(last_frame, dict):
            self._update_cached_frame(last_frame)
        return data

    async def crop_zoom(
        self,
        env: BaseEnvironment,
        box: str,
        mark_xy: tuple[int, int] | None = None,
    ) -> dict[str, Any]:
        cmd = f"python3 /tmp/work/gui_driver.py crop --box {shlex.quote(box)}"
        if mark_xy is not None:
            cmd += f" --mark-x {int(mark_xy[0])} --mark-y {int(mark_xy[1])}"
        res = await env.exec(cmd, timeout_sec=20)
        data = _parse_json_obj(res.stdout or "")
        if not data:
            return {
                "error": (
                    f"gui_driver crop failed: rc={res.return_code} "
                    f"stderr={(res.stderr or '')[:300]} stdout={(res.stdout or '')[:300]}"
                )
            }
        return data

    def _adaptive_crop_box(self, gx: int, gy: int, explicit_crop: str | None = None) -> str:
        """Center a 1:1 context crop around (gx, gy) with absolute coordinate rulers."""
        w, h = self.last_size
        if explicit_crop:
            try:
                parts = [int(p.strip()) for p in explicit_crop.split(",")]
                if len(parts) == 4:
                    x1, y1, x2, y2 = parts
                    if x2 > x1 and y2 > y1:
                        return f"{max(0, x1)},{max(0, y1)},{min(w, x2)},{min(h, y2)}"
            except ValueError:
                pass
        cw = min(w, 640)
        ch = min(h, 280)
        x1 = max(0, min(w - cw, gx - cw // 2))
        y1 = max(0, min(h - ch, gy - ch // 2))
        return f"{x1},{y1},{min(w, x1 + cw)},{min(h, y1 + ch)}"

    async def ground_target(
        self,
        *,
        env: BaseEnvironment,
        target_description: str,
        use_pro: bool = True,
        crop_box: str | None = None,
        parent_step_id: int | None = None,
        parent_tool_call_id: str | None = None,
    ) -> dict[str, Any]:
        """Fresh history-free `v-pro` visual coordinate grounding on the CURRENT ruler-annotated frame."""
        if not self.last_annotated_b64:
            await self.capture(env)
        img_b64 = self.last_annotated_b64
        view_note = f"full {self.last_size[0]}x{self.last_size[1]} screen with 100px coordinate ruler"
        if crop_box:
            cropped = await self.crop_zoom(env, crop_box)
            if cropped.get("crop_b64"):
                img_b64 = cropped["crop_b64"]
                view_note = f"1:1 crop of {crop_box} (ruler shows ABSOLUTE screen coordinates)"

        if not img_b64:
            return {"error": "No screenshot available for grounding."}

        system_prompt = (
            "You are a precision GUI coordinate grounder. Inspect ONLY the attached CURRENT frame with coordinate rulers.\n"
            "Read the exact center pixel (x, y) of the requested UI control directly from the ruler axes.\n"
            "Return ONLY valid JSON:\n"
            '{"x": int, "y": int, "confidence": float, "matched_label": str, "needs_zoom_box": "x1,y1,x2,y2" | null}'
        )
        messages = [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img_b64}"}},
                    {
                        "type": "text",
                        "text": f"View: {view_note}.\nTarget element: {target_description}",
                    },
                ],
            },
        ]
        tier = "v-pro" if use_pro else "v-swift"
        res = await self.dispatcher.complete(
            tier=tier,
            messages=messages,
            reasoning_effort="medium" if tier == "v-pro" else None,
            max_tokens=4096 if tier == "v-pro" else 512,
            response_format={"type": "json_object"},
            log_subcall_stage="gui_ground",
            parent_step_id=parent_step_id,
            parent_tool_call_id=parent_tool_call_id,
        )
        parsed = _parse_json_obj(res.content)
        parsed["response_id"] = res.response_id
        parsed["grounder_model"] = res.model

        zoom_req = parsed.get("needs_zoom_box")
        conf = float(parsed.get("confidence", 1.0) or 0.0) if "confidence" in parsed else 1.0
        should_retry = (
            not crop_box
            and self.governor.can_retry_ground()
            and ((isinstance(zoom_req, str) and "," in zoom_req) or conf < 0.75)
        )
        if should_retry:
            self.governor.consume_ground_retry()
            retry_box = zoom_req if (isinstance(zoom_req, str) and "," in zoom_req) else None
            if retry_box is None and "x" in parsed and "y" in parsed:
                try:
                    retry_box = self._adaptive_crop_box(int(parsed["x"]), int(parsed["y"]))
                except (TypeError, ValueError):
                    retry_box = None
            return await self.ground_target(
                env=env,
                target_description=target_description,
                use_pro=True,
                crop_box=retry_box,
                parent_step_id=parent_step_id,
                parent_tool_call_id=parent_tool_call_id,
            )
        return parsed

    async def execute_ops(self, env: BaseEnvironment, ops: list[dict[str, Any]]) -> dict[str, Any]:
        ops_str = json.dumps(ops, ensure_ascii=False)
        cmd = f"python3 /tmp/work/gui_driver.py act --ops-json {shlex.quote(ops_str)}"
        res = await env.exec(cmd, timeout_sec=40)
        data = _parse_json_obj(res.stdout or "")
        if not data:
            return {
                "ok": False,
                "error": (
                    f"gui_driver act failed: rc={res.return_code} "
                    f"stderr={(res.stderr or '')[:300]} stdout={(res.stdout or '')[:300]}"
                ),
            }
        self._update_cached_frame(data)
        return data

    async def act_reversible(
        self,
        *,
        env: BaseEnvironment,
        ops: list[dict[str, Any]],
        intent_text: str = "",
        target_description: str | None = None,
        modal_active: bool | None = None,
        parent_step_id: int | None = None,
        parent_tool_call_id: str | None = None,
    ) -> dict[str, Any]:
        """Execute batched reversible GUI ops; grounds any ungrounded click ops via `v-pro`."""
        cloned_ops: list[dict[str, Any]] = [dict(op) if isinstance(op, dict) else {"raw": op} for op in ops]
        matched_label = ""
        resolved_kind = ""
        eff_modal = self.modal_active if modal_active is None else bool(modal_active)

        for op in cloned_ops:
            kind = str(op.get("action") or op.get("type") or op.get("op") or "").lower()
            if kind not in ("click", "double_click", "right_click"):
                continue
            if "box_id" in op and ("x" not in op or "y" not in op):
                bid = op.pop("box_id")
                resolved = self.resolve_box_id(bid)
                if resolved and isinstance(resolved.get("center"), list) and len(resolved["center"]) == 2:
                    op["x"] = int(resolved["center"][0])
                    op["y"] = int(resolved["center"][1])
                    resolved_kind = resolved_kind or str(resolved.get("kind", ""))
                    matched_label = matched_label or str(resolved.get("label") or resolved_kind)
                else:
                    return {"ok": False, "error": f"Unknown box_id={bid!r}. Pass exact (x, y) from the coordinate ruler."}
            elif "x" not in op or "y" not in op:
                inline_t = str(op.pop("target", None) or op.pop("target_description", None) or target_description or "").strip()
                if not inline_t:
                    return {"ok": False, "error": f"Click op missing (x, y) and target_description: {op}"}
                grounded = await self.ground_target(
                    env=env,
                    target_description=inline_t,
                    use_pro=True,
                    parent_step_id=parent_step_id,
                    parent_tool_call_id=parent_tool_call_id,
                )
                if "x" not in grounded or "y" not in grounded:
                    return {"ok": False, "error": f"Grounding failed for {inline_t!r}: {grounded}"}
                op["x"] = int(grounded["x"])
                op["y"] = int(grounded["y"])
                matched_label = str(grounded.get("matched_label", "")) or matched_label

        if is_irreversible(
            intent_text=intent_text,
            matched_label=matched_label,
            ops=cloned_ops,
            modal_active=eff_modal,
            box_kind=resolved_kind,
        ):
            return {
                "ok": False,
                "blocked": True,
                "error": (
                    "INTERCEPTED: Action looks irreversible (approve/reject/save/submit/send/delete or modal submit). "
                    "Use `gui_act_commit` with exact (x, y) so pre-click crosshair verification runs."
                ),
            }

        prev_hash = self.last_screen_hash or "init"
        sig = json.dumps(cloned_ops, sort_keys=True, ensure_ascii=False)
        already_tried = (prev_hash, sig) in self.visited_transitions
        result = await self.execute_ops(env, cloned_ops)
        new_hash = result.get("screen_hash")
        self.visited_transitions.add((prev_hash, sig))

        summary = {k: v for k, v in result.items() if k != "annotated_b64"}
        if float(result.get("diff_pct") or 0.0) == 0.0 and not result.get("error"):
            self.governor.gui_noop_clicks += 1
            summary["warning"] = "NO VISUAL EFFECT (diff_pct=0.0). Use `gui_crop_zoom` to verify exact control coordinates."
        if new_hash == prev_hash and already_tried:
            summary["loop_hint"] = "REPEATED NO-OP ACTION on unchanged screen hash — change approach or coordinates."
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
        box_id: int | None = None,
        x: int | None = None,
        y: int | None = None,
        extra_ops_after_click: list[dict[str, Any]] | None = None,
        parent_step_id: int | None = None,
        parent_tool_call_id: str | None = None,
    ) -> tuple[dict[str, Any], GateVerdict, str]:
        """Crosshair-verified irreversible GUI commit with post-click visual confirmation."""
        if not self.last_annotated_b64:
            await self.capture(env)

        if x is not None and y is not None:
            grounded: dict[str, Any] = {
                "x": int(x),
                "y": int(y),
                "matched_label": target_description,
                "grounder_model": "direct-xy",
            }
        else:
            resolved_box = self.resolve_box_id(box_id)
            if resolved_box and isinstance(resolved_box.get("center"), list) and len(resolved_box["center"]) == 2:
                grounded = {
                    "x": int(resolved_box["center"][0]),
                    "y": int(resolved_box["center"][1]),
                    "snapped_box_id": int(resolved_box["id"]),
                    "matched_label": f"SoM[{resolved_box['id']}]",
                    "grounder_model": "som-direct",
                }
            else:
                grounded = await self.ground_target(
                    env=env,
                    target_description=target_description,
                    use_pro=True,
                    crop_box=crop_box,
                    parent_step_id=parent_step_id,
                    parent_tool_call_id=parent_tool_call_id,
                )

        if "x" not in grounded or "y" not in grounded:
            v = GateVerdict(
                verdict="REJECT",
                failure_layer="GUI_GROUNDING",
                defect=f"Failed to ground target {target_description!r}: {grounded}",
                fix_hint="Provide exact (x, y) from the ruler or use `gui_crop_zoom` first.",
            )
            return {"ok": False, "error": v.defect}, v, "grounding-failed"

        async def _verify_at(g: dict[str, Any]) -> tuple[GateVerdict, str]:
            gx, gy = int(g["x"]), int(g["y"])
            cbox = self._adaptive_crop_box(gx, gy, explicit_crop=crop_box)
            crp = await self.crop_zoom(env, cbox, mark_xy=(gx, gy))
            gui_intent = {
                "item_id": item_id,
                "target_description": target_description,
                "matched_label": g.get("matched_label", ""),
                "target_xy": [gx, gy],
                "scope_attributes": scope_attributes,
                "reason_code": reason_code,
                "evidence_summary": evidence_summary,
            }
            return await self.gate.verify_gui_action(
                env=env,
                instruction=instruction,
                state=self.memory.state,
                gui_intent=gui_intent,
                crop_b64=crp.get("crop_b64"),
                context_b64=self.last_annotated_b64,
                parent_step_id=parent_step_id,
                parent_tool_call_id=parent_tool_call_id,
            )

        verdict, critic_resp_id = await _verify_at(grounded)

        if (
            verdict.verdict == "REJECT"
            and verdict.failure_layer == "GUI_GROUNDING"
            and self.governor.can_retry_ground()
        ):
            self.governor.consume_ground_retry()
            refined: dict[str, Any] = {}
            if verdict.corrected_xy and len(verdict.corrected_xy) == 2:
                refined = {
                    "x": int(verdict.corrected_xy[0]),
                    "y": int(verdict.corrected_xy[1]),
                    "matched_label": "critic-corrected-xy",
                }
            else:
                cbox = self._adaptive_crop_box(int(grounded["x"]), int(grounded["y"]), explicit_crop=crop_box)
                hint_target = f"{target_description}. Correction hint: {verdict.fix_hint or verdict.defect}"
                refined = await self.ground_target(
                    env=env,
                    target_description=hint_target,
                    use_pro=True,
                    crop_box=cbox,
                    parent_step_id=parent_step_id,
                    parent_tool_call_id=parent_tool_call_id,
                )
            prev_xy = (int(grounded["x"]), int(grounded["y"]))
            if "x" in refined and "y" in refined:
                rx, ry = int(refined["x"]), int(refined["y"])
                if abs(rx - prev_xy[0]) > 4 or abs(ry - prev_xy[1]) > 4:
                    grounded = refined
                    verdict, critic_resp_id = await _verify_at(grounded)

        if verdict.verdict != "APPROVE":
            return {"ok": False, "gate_verdict": verdict.model_dump()}, verdict, critic_resp_id

        ops: list[dict[str, Any]] = [{"action": "click", "x": int(grounded["x"]), "y": int(grounded["y"])}]
        if extra_ops_after_click:
            ops.extend(extra_ops_after_click)
        exec_res = await self.execute_ops(env, ops)
        summary = {k: v for k, v in exec_res.items() if k != "annotated_b64"}
        summary["clicked_xy"] = [int(grounded["x"]), int(grounded["y"])]
        summary["gate_verdict"] = verdict.model_dump()

        if exec_res.get("error") or float(exec_res.get("diff_pct") or 0.0) == 0.0:
            self.governor.gui_noop_clicks += 1
            summary["ok"] = False
            summary["warning"] = (
                "Click produced diff_pct=0.0 (no visual change); item NOT marked committed. "
                "Inspect the screen with `gui_crop_zoom` and retry with exact button coordinates."
            )
            return summary, verdict, critic_resp_id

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
        # Keep gui_scope_manifest synchronized automatically!
        manifest_map = self.memory.state.setdefault("gui_scope_manifest", {})
        if isinstance(manifest_map, dict):
            entry = manifest_map.get(item_id)
            if isinstance(entry, dict):
                entry["status"] = "COMMITTED_VERIFIED"
            else:
                manifest_map[item_id] = {
                    "in_scope": True,
                    "decision": target_description[:80],
                    "reason_code": reason_code,
                    "status": "COMMITTED_VERIFIED",
                }
        await self.memory.sync_state_to_container(env)
        summary["ok"] = True
        return summary, verdict, critic_resp_id
