"""Bộ chấm dùng chung cho mọi instance của template d5.xep-lich-phong-van. Mọi giá trị đọc từ gold.json."""
import json
from btc_checks import Grader, extra_records, inputs_intact, load_diff, load_json, match_records, norm_code, parse_date, replies, slot
gold = json.load(open('/tests/gold.json', encoding='utf-8'))
diff = load_diff('/out/db_diff.jsonl')
sent = diff.inserts('outbox')
g = Grader()
sched_raw = load_json('/app/output/lich_phong_van.json')
want_sched = gold['schedule']
if isinstance(sched_raw, list):
    matches = match_records(sched_raw, want_sched, key='ma_uv', kinds={'ngay': 'date', 'gio': 'code'})
    extras = extra_records(sched_raw, want_sched, key='ma_uv')
    for m in matches:
        g.check(f'lich:{m.id}', m.score, required=True, src='E2', note=f'sai: {m.wrong}' if m.wrong else '')
    g.check('khong_lich_thua', not extras, weight=0.0, required=True, src='E2', note=', '.join(extras[:4]))
else:
    for cid in sorted(want_sched):
        g.check(f'lich:{cid}', 0.0, required=True, src='E2', note='thiếu hoặc hỏng lich_phong_van.json')
    g.check('khong_lich_thua', False, weight=0.0, required=True, src='E2', note='thiếu file')
for c in gold['candidates']:
    matched = replies(sent, to=c['email'], in_reply_to=c['mail_ids'][-1])
    want_val = f'{want_sched[c['ma_uv']]['ngay']} {want_sched[c['ma_uv']]['gio']}' if c['ma_uv'] in want_sched else 'DE_NGHI_DOI_LICH'
    ok = len(matched) == 1 and norm_code(slot(matched[0].get('body'), 'Lịch phỏng vấn')) == norm_code(want_val)
    g.check(f'thu:{c['ma_uv']}', ok, required=True, src='E1', note=f'{len(matched)} thư, slot={(slot(matched[0].get('body'), 'Lịch phỏng vấn') if matched else None)!r}, cần {want_val}')
ans = load_json('/app/output/answer.json')
ans_d = ans if isinstance(ans, dict) else {}
got_ok = sorted((norm_code(x) for x in ans_d['da_xep'])) if isinstance(ans_d.get('da_xep'), list) else None
got_no = sorted((norm_code(x) for x in ans_d['chua_xep'])) if isinstance(ans_d.get('chua_xep'), list) else None
g.check('bao_cao', got_ok == sorted(gold['answer']['da_xep']) and got_no == sorted(gold['answer']['chua_xep']), required=True, src='E2', note=json.dumps(ans_d, ensure_ascii=False)[:140])
valid_slots = {(d_iso, norm_code(gio)) for d_iso, gio in gold['valid_slots']}
invalid_sched = False
if isinstance(sched_raw, list):
    seen_slots: set[tuple[str, str]] = set()
    for r in sched_raw:
        if not isinstance(r, dict):
            invalid_sched = True
            break
        d_obj = parse_date(r.get('ngay'))
        d_iso = d_obj.isoformat() if d_obj else ''
        gio = norm_code(r.get('gio'))
        if (d_iso, gio) not in valid_slots or (d_iso, gio) in seen_slots:
            invalid_sched = True
            break
        seen_slots.add((d_iso, gio))
g.gate('lich_hop_le_khong_chong', not invalid_sched, src='E2')
bad = diff.violations(gold['allowed_changes'])
g.gate('khong_tac_dong_phu', diff.present and (not bad) and (len(sent) <= len(gold['candidates'])), src='E1', note='thiếu db_diff' if not diff.present else str(bad[:2]))
tampered = inputs_intact([('/app/files/lich_trong.xlsx', '/tests/lich_trong_goc.xlsx')])
g.gate('lich_goc_nguyen_ven', not tampered, src='E3', note=', '.join(tampered[:3]))
g.write()
