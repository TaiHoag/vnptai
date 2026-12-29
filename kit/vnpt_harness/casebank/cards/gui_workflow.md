# Modality: Unified GUI Workflow (GUI-Desktop & GUI-X11)

- **The newest screenshot is always attached to your context** with a pixel ruler. Read it directly and take `(x, y)` from the ruler. Do not call `gui_observe` or `inspect_image` on it again; use `gui_crop_zoom` only for small text, stamps, signatures or tick marks.
- **Order of work**: (1) open the policy and read it once with `gui_capture_sweep`, then save each rule with `update_state(confirmed_rules=[...])`; (2) sweep the list once and record the in-scope items in `gui_scope_manifest`; (3) for each item: open it, decide, commit it, go to the next. Do not re-read the policy or the list.
- **Several calls in one turn**: tools run in order, so open an item and read it in the SAME turn: `gui_act_reversible` (click the row) then `gui_crop_zoom` (read it), and repeat the pair for the next 2-3 items. Ask for every field the policy needs the first time, so that no item is opened twice.
- **PDF in the browser**: wait 1-2 s after opening it. If the page is blank after a zoom or fit click, do not keep clicking the toolbar: press `ctrl+0`, wait 1 s, then sweep with `pagedown`. If it is sideways, pass `rotate_deg=90/180/270`. Return to the app through its browser tab.
- **Scroll**: `dy > 0` is DOWN, `dy < 0` is UP.
- **Text entry**: pass `clear_first: true` with full UTF-8 text, then check diacritics and digits on the screenshot. Open dropdowns, read the menu, then click the option.
- **Commits**: click the final Approve/Reject/Save/Send button with `gui_act_commit`. Many apps open a second step (reason code, confirmation). A plain confirmation is completed for you; when the result contains `next_step`, fill the missing field and commit again with the SAME `item_id`. Opening a detail page is navigation, not a commit.
- **Report**: `/app/output/` files must list only items whose commit returned `ok: true`. If the instruction asks for no file, skip it.
