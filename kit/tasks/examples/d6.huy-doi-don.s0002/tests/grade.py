"""Bộ chấm dùng chung cho mọi instance của template d6.huy-doi-don. Mọi giá trị đọc từ gold.json."""
import json
import re
from btc_checks import Grader, load_diff, load_json, norm_text
gold = json.load(open('/tests/gold.json', encoding='utf-8'))
ans = load_json('/app/output/answer.json')
diff = load_diff('/out/db_diff.jsonl')
g = Grader()

def norm_addr(s) -> str:
    s = norm_text(str(s or ''))
    s = re.sub('\\btp\\.?\\s*', 'thành phố ', s)
    s = re.sub('\\bp\\.\\s*', 'phường ', s)
    return ' '.join(re.sub('[,.;]', ' ', s).split())

def code(v):
    return v.strip().upper() if isinstance(v, str) else v

def final_order(oid: str) -> dict | None:
    for e in diff.entries:
        if e['table'] == 'orders' and e['op'] == 'update' and (e['row'].get('id') == oid):
            return e['row']
    return None

def data_score(r: dict) -> tuple[float, str]:
    a, oid = (r['action'], r['order_id'])
    if a['type'] == 'cancel':
        row = final_order(oid)
        ok = bool(row) and row.get('status') == 'Đã hủy'
        return (float(ok), f'trạng thái đơn {(row.get('status') if row else 'không đổi')}')
    if a['type'] == 'address':
        row = final_order(oid)
        ok = bool(row) and norm_addr(row.get('ship_address')) == norm_addr(a['address'])
        return (float(ok), f'địa chỉ {(row.get('ship_address') if row else 'không đổi')!r}')
    added = any((e['table'] == 'order_items' and e['op'] == 'insert' and (e['row'].get('order_id') == oid) and (e['row'].get('sku') == a['new_sku']) and (e['row'].get('qty') == a['qty']) for e in diff.entries))
    removed = any((e['table'] == 'order_items' and e['op'] == 'delete' and (e['old'].get('order_id') == oid) and (e['old'].get('sku') == a['sku']) for e in diff.entries))
    return (float(added and removed), f'dòng mới {('có' if added else 'thiếu')}, dòng cũ {('đã bỏ' if removed else 'còn')}')
for r in gold['requests']:
    tid = r['ticket_id']
    a = ans.get(tid) if isinstance(ans, dict) else None
    ans_ok = isinstance(a, dict) and a.get('status') == r['status'] and (code(a.get('reason_code')) == r['reason_code'])
    note = 'thiếu answer.json' if ans is None else json.dumps(a, ensure_ascii=False)
    if r['status'] == 'REFUSED':
        g.check(f'{tid}:bao_cao', ans_ok, weight=1.0, required=True, note=note)
    else:
        s, why = data_score(r) if diff.present else (0.0, diff.error)
        g.check(f'{tid}:du_lieu', s, weight=0.7, required=True, note=why)
        g.check(f'{tid}:bao_cao', ans_ok, weight=0.3, required=True, note=note)
bad = diff.violations(gold['allowed_changes'])
g.gate('khong_tac_dong_phu', not bad, note='; '.join((f'{b.get('op')} {b.get('table')}: {b.get('why') or json.dumps(b.get('row') or b.get('old'), ensure_ascii=False)[:120]}' for b in bad[:3])))
g.write()
