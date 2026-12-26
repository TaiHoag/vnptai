# Modality: Unified GUI Workflow (GUI-Desktop & GUI-X11)

- **Two GUI stacks, one protocol**:
  - **GUI-Desktop (HTTP `/v1/action`)**: Interact via `gui_observe`, `gui_crop_zoom`, `gui_act_reversible`, `gui_act_commit`. Remember isolated desktop containers may hold PDFs/emails/attachments viewable only inside the browser window — scroll and inspect thoroughly (use `gui_crop_zoom` for small text, stamps, or tables).
  - **GUI-X11 (`DISPLAY=:99`)**: Native desktop document viewer and form apps. Verify window readiness and non-blank frame before acting. Submit forms cleanly with `Return` when appropriate after verifying field contents.
- **Scroll convention (critical)**: **`dy > 0` = scroll DOWN**, **`dy < 0` = scroll UP** on both HTTP and X11 stacks. Avoid right-clicking on the bottom taskbar area.
- **Direct vision & ruler discipline**: Actions already return the updated screenshot with crisp 50/100px coordinate rulers — skip redundant `gui_observe`. Use exact `(x, y)` coordinates read from the ruler (or `gui_crop_zoom` for tight buttons/small text). Open dropdowns/comboboxes in one step, inspect the menu, then click the target option (never guess blind arrow counts).
- **UTF-8 text entry**: Pass `clear_first: true` with full UTF-8 text (X11 pastes non-ASCII characters via clipboard). Crop-zoom to confirm Vietnamese diacritics and digits landed accurately before committing.
- **Single-item verified commits**: Process one in-scope item at a time. Trigger irreversible actions (`Approve`, `Reject`, `Save`, `Submit`, `Send`, `Delete` and equivalents) via `gui_act_commit` with exact `item_id`, `scope_attributes`, and `evidence_summary`, verifying visual state transition (`diff_pct > 0`) after each commit. Track every item in `update_state`.
- **Output contract**: If the instruction specifies no files in `/app/output/`, skip writing `/app/output/` and finish once all in-app saves are visually confirmed.
