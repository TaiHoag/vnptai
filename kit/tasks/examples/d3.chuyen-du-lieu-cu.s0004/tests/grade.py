"""Bộ chấm dùng chung cho mọi instance của template d3.chuyen-du-lieu-cu. Mọi giá trị đọc từ gold.json."""
import csv
import json
from pathlib import Path
from btc_checks import Grader, extra_records, inputs_intact, load_json, load_tree, match_records, norm_code, tree_changed
gold = json.load(open('/tests/gold.json', encoding='utf-8'))
g = Grader()
csv_path = Path('/app/output/data_import.csv')
got_rows: list[dict] | None = None
header_ok = False
if csv_path.is_file():
    try:
        with csv_path.open('r', encoding='utf-8-sig', newline='') as f:
            dr = csv.DictReader(f)
            header = list(dr.fieldnames or [])
            header_ok = header == gold['columns']
            got_rows = list(dr)
    except (OSError, UnicodeDecodeError, csv.Error):
        got_rows = None
want_rows = gold['expected_rows']
g.check('header_mau_nhap', header_ok, required=True, src='E2', note='' if header_ok else 'thiếu hoặc sai cột mẫu nhập')
if got_rows is None:
    for gid in sorted(want_rows):
        g.check(f'dong:{gid}', 0.0, required=True, src='E2', note='thiếu hoặc sai mã UTF-8 data_import.csv')
    g.check('khong_dong_thua', False, weight=0.0, required=True, src='E2', note='thiếu file')
else:
    kinds = {'ho_ten': 'name', 'don_vi': 'name', 'ngay_dang_ky': 'date', 'nhom': 'code'}
    for m in match_records(got_rows, want_rows, key='ma_kh', kinds=kinds):
        g.check(f'dong:{m.id}', m.score, required=True, src='E2', note=f'sai: {m.wrong}' if m.wrong else m.note)
    extras = extra_records(got_rows, want_rows, key='ma_kh')
    g.check('khong_dong_thua', not extras, weight=0.0, required=True, src='E2', note=', '.join(extras[:4]))
ans = load_json('/app/output/answer.json')
ans_d = ans if isinstance(ans, dict) else {}
want_drop = gold['dropped']
got_drop_raw = ans_d.get('dong_loai') if isinstance(ans_d.get('dong_loai'), list) else None
if got_drop_raw is None:
    g.check('bao_cao_dong_loai', 0.0, required=True, src='E2', note='thiếu hoặc hỏng answer.json')
elif not want_drop:
    g.check('bao_cao_dong_loai', len(got_drop_raw) == 0, required=True, src='E2', note=f'lẽ ra rỗng, nhận {len(got_drop_raw)}')
else:
    normed = [{**r, 'id': f'{r.get('nguon')}:{r.get('dong')}'} for r in got_drop_raw if isinstance(r, dict)]
    matches = match_records(normed, want_drop, key='id', kinds={'ly_do': 'code'})
    extras_d = extra_records(normed, want_drop, key='id')
    score_d = sum((m.score for m in matches)) / (len(want_drop) + len(extras_d))
    g.check('bao_cao_dong_loai', score_d, required=True, src='E2', note=f'khớp {sum((m.score == 1 for m in matches))}/{len(want_drop)}')
bad_src = tree_changed(load_tree('/tests/du_lieu_cu_goc'), load_tree('/app/du_lieu_cu'))
file_pairs = [('/app/files/mau_nhap.csv', '/tests/mau_nhap_goc.csv')]
if 'chot_so' in gold['_meta']:
    for name in ('phieu_hieu_chinh.csv', 'so_duyet.csv'):
        file_pairs.append((f'/app/files/{name}', f'/tests/{name}'))
if Path('/tests/bang_anh_xa_nhom_goc.png').is_file():
    file_pairs.append(('/app/files/bang_anh_xa_nhom.png', '/tests/bang_anh_xa_nhom_goc.png'))
bad_tpl = inputs_intact(file_pairs)
g.gate('du_lieu_goc_nguyen_ven', not bad_src and (not bad_tpl), src='E3', note=', '.join((bad_src + bad_tpl)[:4]))
g.write()
