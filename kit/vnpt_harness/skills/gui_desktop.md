# Skill: Unified GUI Interaction (`gui.local:8000` & `DISPLAY=:99`)

- Never guess raw `(x, y)` coordinates from memory or prior screenshots. Always ground on the **current** screenshot via `gui_observe` (ruler grid + OCR SoM boxes).
- Use `gui_crop_zoom` at native 1:1 resolution whenever checking small buttons, stamps, signatures, dates, or dense tables.
- Group deterministic **reversible** operations into a single `gui_act_reversible` call (e.g., focus search box → type query → press Enter) to save turns and time inside the 600s budget.
- Inspect the returned `diff_pct` and `changed_bbox` after every action. If `diff_pct == 0`, your action had no visual effect — refine coordinates or check window focus instead of assuming success.
- **Irreversible actions** (`Duyệt`, `Từ chối`, `Xác nhận`, `Lưu`, `Gửi`, `Xóa`, `Hủy`, `Approve`, `Reject`, `Submit`, `Save`, `Send`, `Delete`) MUST go through `gui_act_commit` with explicit `item_id`, `scope_attributes` (department, week, etc.), `reason_code`, and evidence summary. Stage 5 Pre-Commit Gate checks scope & policy before clicking.
- Never touch items outside the requested scope (wrong department, wrong week). Already-processed vouchers often cannot be undone.
- Track every processed item ID in `update_state(items_status={...})` so nothing is skipped or double-clicked.
- Save final summary JSON cleanly to `/app/output/answer.json` matching exact required keys and integer/string types.
