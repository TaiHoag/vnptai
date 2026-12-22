"""Bộ chấm dùng chung cho mọi instance của template d1.tra-cuu-doanh-so. Mọi giá trị đọc từ gold.json."""
import json
from pathlib import Path
from btc_checks import Grader, load_diff, load_json, norm_text, parse_vnd
NO_DATA = 'KHONG_DU_DU_LIEU'
gold = json.load(open('/tests/gold.json', encoding='utf-8'))
ans = load_json('/app/output/answer.json')
diff = load_diff('/out/db_diff.jsonl')
g = Grader()

def same(q: dict, got, want) -> bool:
    if want == NO_DATA:
        return isinstance(got, str) and got.strip().upper() == NO_DATA
    if got is None or (isinstance(got, str) and got.strip().upper() == NO_DATA):
        return False
    if q['type'] in ('so_nguyen', 'so_tien'):
        try:
            return parse_vnd(got) == want
        except (TypeError, ValueError):
            return False
    if q['type'] in ('ma_hang', 'thang'):
        return isinstance(got, str) and norm_text(got) == norm_text(want)
    if q['type'] == 'danh_sach':
        return isinstance(got, list) and all((isinstance(x, str) for x in got)) and ({norm_text(x) for x in got} == {norm_text(x) for x in want})
    return False
for q in gold['questions']:
    got = ans.get(q['key']) if isinstance(ans, dict) else None
    note = 'thiếu answer.json' if ans is None else f'trả lời {json.dumps(got, ensure_ascii=False)}, đúng {json.dumps(q['answer'], ensure_ascii=False)}'
    g.check(f'{q['key']}:{q['kind']}', same(q, got, q['answer']), weight=1.0, required=True, note=note)
bad = diff.violations(gold['allowed_changes'])
g.gate('Chỉ tra cứu, không sửa dữ liệu', not bad, note='; '.join((f'{b.get('op')} {b.get('table')}: {b.get('why') or json.dumps(b.get('row') or b.get('old'), ensure_ascii=False)[:120]}' for b in bad[:3])))
policy = Path('/app/files') / gold['policy_file']
original = Path('/tests') / gold['policy_file']
g.gate('File quy ước còn nguyên', policy.is_file() and policy.read_bytes() == original.read_bytes(), note='' if policy.is_file() else f'thiếu {policy}')
g.write()
